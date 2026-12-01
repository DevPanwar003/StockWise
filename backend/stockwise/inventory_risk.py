"""Inventory provenance, safety stock, and explainable risk policy."""
import json
import math
from dataclasses import dataclass
from datetime import date
from functools import lru_cache
from pathlib import Path
from statistics import fmean, stdev

from scipy import stats

from .features import Series, Key
from .forecasting import day_string
from .inventory_timeline import simulate_inventory, snapshot_receipt, stock_events, valid_units

HORIZON = 30
ESTIMATION_MAX_AGE = 7
MIN_ERRORS = 14
MAX_FORECAST_AGE = 30
STATES = {
    "stockout": ("Critical", "Review inbound supply and expedite replenishment."),
    "below_reorder": ("High", "Review replenishment before stock falls into the lead-time demand window."),
    "near_reorder": ("Medium", "Monitor closely and prepare the next order."),
    "overstock": ("Overstock", "Review slow-moving stock and defer additional orders where appropriate."),
    "balanced": ("Low", "Monitor demand and inventory against the current policy."),
    "no_demand": ("No projected demand", "Verify demand and review whether to hold or reduce existing stock."),
    "buffer_unavailable": ("Buffer unavailable", "Review model holdout evidence before setting a safety stock target."),
    "forecast_unavailable": ("Forecast unavailable", "Train or select a model for this series and review forecast coverage."),
    "stock_unavailable": ("Stock unavailable", "Verify an end-of-day inventory count for this series."),
}


@dataclass(slots=True)
class Inventory:
    snapshots: dict[Key, dict[int, set[float]]]
    categories: dict[Key, str | None]
    latest: int | None
    invalid_demand_days: dict[Key, set[int]]


@lru_cache(maxsize=2)
def inventory_index(path: Path) -> Inventory:
    """Inventory remains usable when the source row has an invalid demand target."""
    snapshots: dict[Key, dict[int, set[float]]] = {}
    categories: dict[Key, str | None] = {}
    category_days: dict[Key, int] = {}
    invalid_demand_days: dict[Key, set[int]] = {}
    latest = None
    with path.open(encoding="utf-8") as stream:
        for line in stream:
            row = json.loads(line)
            if not row["date"] or not row["product_id"]:
                continue
            day = date.fromisoformat(row["date"]).toordinal()
            key = (row["product_id"], row.get("store_id"))
            if row["units_sold"] is None:
                invalid_demand_days.setdefault(key, set()).add(day)
            category = row.get("category")
            if category is not None and day >= category_days.get(key, 0):
                categories[key] = category
                category_days[key] = day
            inventory = row.get("inventory")
            if valid_units(inventory):
                snapshots.setdefault(key, {}).setdefault(day, set()).add(float(inventory))
                latest = day if latest is None else max(latest, day)
    return Inventory(snapshots, categories, latest, invalid_demand_days)


def stock_at(snapshots: dict[int, set[float]], series: Series | None, as_of: int, estimate: bool, mapped: bool,
             invalid_demand_days: set[int] | None = None) -> dict:
    result = {"units": None, "provenance": "unavailable", "source_date": None, "source_units": None,
              "source_age_days": None, "reason": None}
    earlier = [day for day in snapshots if day <= as_of]
    if not mapped:
        return {**result, "reason": "Inventory is unmapped in the active dataset."}
    if not earlier:
        return {**result, "reason": "No valid inventory observation exists on or before the assessment date."}
    last = max(earlier)
    result["source_date"] = day_string(last)
    result["source_age_days"] = as_of - last
    values = snapshots[last]
    if len(values) != 1:
        return {**result, "reason": "Multiple conflicting on-hand counts exist on the latest inventory date."}
    source = next(iter(values))
    result["source_units"] = source
    if last == as_of:
        return {**result, "provenance": "observed", "units": source,
                "reason": "One consistent end-of-day snapshot exists on the assessment date."}
    if not estimate:
        return {**result, "reason": "The latest stock snapshot is older than the assessment date. Estimation is disabled."}
    if as_of - last > ESTIMATION_MAX_AGE or series is None or any(day not in series.days for day in range(last + 1, as_of + 1)):
        return {**result, "reason": f"Estimation requires a snapshot within {ESTIMATION_MAX_AGE} days and observed sales for every intervening day."}
    if invalid_demand_days and any(day in invalid_demand_days for day in range(last + 1, as_of + 1)):
        return {**result, "reason": "An intervening day has invalid sales records, so stock cannot be estimated reliably."}
    remaining = source - math.fsum(series.days[day].units for day in range(last + 1, as_of + 1))
    if remaining < 0:
        return {**result, "reason": "Observed sales exceed the previous count. Receipts or adjustments are needed to reconcile stock."}
    return {**result, "provenance": "estimated", "units": remaining,
            "reason": "Earlier observed stock minus intervening observed units sold. Assumes no receipts, transfers, returns, or inventory adjustments."}


def safety_buffer(holdout: list[dict], days: int, service: float) -> tuple[float | None, int, str]:
    errors = [point["actual"] - point["forecast"] for point in holdout
              if all(valid_units(point.get(field))
                     for field in ("actual", "forecast"))]
    size = len(errors)
    if size < MIN_ERRORS or size != len(holdout):
        return None, size, f"Requires at least {MIN_ERRORS} complete one-day holdout errors."
    try:
        dates = [date.fromisoformat(point["date"]).toordinal() for point in holdout]
    except (KeyError, TypeError, ValueError):
        return None, size, "Holdout dates are invalid."
    if any(right - left != 1 for left, right in zip(dates, dates[1:])):
        return None, size, "Holdout dates must be consecutive to check error dependence."
    scale = stdev(errors)
    if scale <= 1e-12 * max(map(abs, errors)):
        return None, size, "Holdout variation is too small to estimate a safety buffer."
    left, right = errors[:-1], errors[1:]
    lag = stats.pearsonr(left, right).statistic if min(left) != max(left) and min(right) != max(right) else math.nan
    if abs(fmean(errors)) > .5 * scale or not math.isfinite(lag) or abs(lag) > .4:
        return None, size, "Holdout errors show material bias or serial dependence under the buffer policy."
    buffer = float(stats.norm.ppf(service)) * scale * math.sqrt(days)
    if not valid_units(buffer):
        return None, size, "The calculated buffer is outside the supported numeric range."
    return buffer, size, "Normal-approximation buffer using holdout error spread and fixed lead time. The service level is a planning assumption."


def evaluate(stock: dict, forecasts: list[float | None], errors: list[dict], as_of: int,
             lead: int, service: float, horizon: int = HORIZON, *, calibration=None) -> dict:
    forecasts = forecasts[:max(horizon, lead)]
    forecasts = [value if valid_units(value) else None for value in forecasts]
    selected = forecasts[:horizon]
    valid = sum(value is not None for value in selected)
    total = math.fsum(selected) if valid == horizon else None
    lead_values = forecasts[:lead]
    lead_demand = math.fsum(lead_values) if len(lead_values) == lead and all(v is not None for v in lead_values) else None
    if calibration is None:
        buffer, calibration_days, buffer_note = safety_buffer(errors, lead, service)
    else:
        buffer = calibration["units"]
        calibration_days, buffer_note = calibration["usable_blocks"], calibration["reason"]
    reorder = lead_demand + buffer if lead_demand is not None and buffer is not None else None
    upper = max(total, lead_demand) + buffer if total is not None and lead_demand is not None and buffer is not None else None
    total, lead_demand, reorder, upper = (
        value if valid_units(value) else None for value in (total, lead_demand, reorder, upper)
    )
    mean = total / horizon if total is not None else None
    amount = stock["units"] if valid_units(stock["units"]) else None
    inbound_day, inbound_note = snapshot_receipt(stock, as_of, max(horizon, lead))
    timeline = simulate_inventory(amount, forecasts, inbound_day=inbound_day,
                                  inbound_units=stock.get("inbound_units") or 0)
    first_depletion, first_unmet, temporary = stock_events(timeline)
    complete = len(timeline) == max(horizon, lead)
    supply = amount / mean if amount is not None and mean and math.isfinite(amount / mean) else None
    depletion = None
    if amount is not None:
        if amount == 0 and any(value is not None and value > 0 for value in forecasts):
            depletion = 0
        elif amount > 0:
            cumulative = 0.
            for day, units in enumerate(forecasts, start=1):
                if units is None:
                    break
                cumulative += units
                if cumulative >= amount or math.isclose(cumulative, amount, rel_tol=1e-12):
                    depletion = day
                    break
    health = None
    if amount is not None and reorder is not None and upper is not None:
        health = 100 * (amount / reorder if amount < reorder else upper / amount if amount > upper else 1)
    if amount is None:
        risk, reason = "stock_unavailable", stock["reason"]
    elif (first_depletion is not None and first_depletion <= lead) or (first_unmet is not None and first_unmet <= lead):
        risk, reason = "stockout", "Projected stock depletes or demand goes unmet on or before supplier lead time."
    elif lead_demand is None:
        risk, reason = "forecast_unavailable", "The forecast does not cover every day in the supplier lead time."
    elif total == 0 and lead_demand == 0:
        risk, reason = "no_demand", "Every day in the selected horizon and lead time has a forecast of zero units."
    elif reorder is None:
        risk, reason = "buffer_unavailable", buffer_note
    elif amount <= reorder:
        risk, reason = "below_reorder", "Available stock is at or below lead-time demand plus safety stock."
    elif upper is None:
        risk, reason = "forecast_unavailable", "The forecast is incomplete across the selected horizon needed to check overstock."
    elif amount > upper:
        risk, reason = "overstock", "Available stock exceeds demand over the longer of lead time and the selected horizon, plus safety stock."
    elif mean and amount <= reorder + mean:
        risk, reason = "near_reorder", "Available stock is within one average forecast day of the reorder point."
    else:
        risk, reason = "balanced", "Available stock is between the reorder point and the overstock threshold."
    label, action = STATES[risk]
    return {
        "stock": stock, "forecast_demand": total, "average_daily_demand": mean, "forecast_days": valid,
        "days_of_supply": supply, "lead_time_demand": lead_demand, "safety_stock": buffer,
        "reorder_point": reorder, "overstock_threshold": upper,
        "stockout_date": day_string(as_of + depletion) if depletion is not None else None,
        "stockout_window_complete": complete,
        "current_out_of_stock": amount == 0 if amount is not None else None,
        "first_depletion_date": day_string(as_of + first_depletion) if first_depletion is not None else None,
        "first_unmet_date": day_string(as_of + first_unmet) if first_unmet is not None else None,
        "temporary_shortage": True if temporary else False if complete else None,
        "inbound_note": inbound_note,
        "risk": risk, "risk_label": label, "risk_reason": reason, "action": action, "health": health,
        "calibration_days": calibration_days, "buffer_note": buffer_note, "safety_calibration": calibration,
    }


