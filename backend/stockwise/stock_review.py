"""Describe excess inventory without projecting missing observations or valuations."""
from decimal import Decimal
from math import fsum, isfinite

from pydantic import BaseModel, Field

from .inventory_timeline import valid_units
from .replenishment import total_if_complete


class StockThresholds(BaseModel):
    dead_days: int = Field(60, ge=1, le=365)
    slow_daily_units: float = Field(.25, gt=0, le=1_000_000)
    min_coverage: float = Field(.8, gt=0, le=1)
    forecast_days: int = Field(30, ge=7, le=60)


def assess_stock(stock, observed, as_of, lookback, thresholds, forecast, model, quote):
    """Observed is a calendar-keyed map. Explicit zero and absent dates have different meanings."""
    count = len(observed)
    coverage = count / lookback
    units = fsum(observed.values())
    daily = units / count if count else None
    zero_streak = 0
    for day in range(as_of, as_of - min(lookback, thresholds.dead_days), -1):
        if observed.get(day) != 0:
            break
        zero_streak += 1
    history_ready = coverage >= thresholds.min_coverage
    forecast_total = (total_if_complete(forecast[:thresholds.forecast_days], thresholds.forecast_days)
                      if model and model["status"] == "ready" else None)
    current = stock["units"]
    current = current if stock["provenance"] == "observed" and valid_units(current) else None
    stale = bool(stock.get("source_age_days")) and current is None
    flags, notes, actions = [], [], []
    if current is None:
        notes.append(stock["reason"])
        actions.append("Refresh and reconcile the stock count before interpreting inventory exposure.")
    if not history_ready or (units == 0 and zero_streak < thresholds.dead_days):
        notes.append("Sales evidence is insufficient for a dead-stock conclusion. Missing observations remain unknown.")
    if current is not None and current > 0:
        if zero_streak == thresholds.dead_days:
            flags.append("dead_stock")
            actions.append("Review availability and assortment before considering transfer, markdown or delisting.")
        elif history_ready and daily is not None and 0 < daily <= thresholds.slow_daily_units:
            flags.append("slow_moving")
            actions.append("Check recent sales and sell-through before placing another order.")

    excess = None
    if forecast_total is None:
        notes.append("A verified forecast does not cover the full overstock horizon.")
        actions.append("Review forecast freshness and coverage before making an overstock decision.")
    elif current is not None:
        excess = max(0., current - forecast_total)
        if excess > 0:
            flags.append("overstock")
            actions.append("Review incoming commitments and investigate transfers or deferring future orders.")
    if "dead_stock" in flags and forecast_total is not None and forecast_total > 0:
        notes.append("The forecast indicates future demand despite the observed zero-sales streak.")

    rate = forecast_total / thresholds.forecast_days if forecast_total is not None else daily if history_ready else None
    days = current / rate if current is not None and rate is not None and rate > 0 else None
    if days is not None and not isfinite(days):
        days = None
    blocked = (float(Decimal(str(excess)) * quote) if excess is not None and quote is not None else None)
    if excess and quote is None:
        notes.append("Blocked capital is unavailable without an explicit purchase unit cost.")
    if stock.get("source_kind") == "simulated":
        notes.append("Stock counts are simulated. Exposure is illustrative.")
    return {"flags": flags, "stock": stock, "stale_stock": stale, "observed_days": count,
            "missing_days": lookback - count, "observed_units": units, "daily_units": daily,
            "zero_streak": zero_streak, "forecast_units": forecast_total, "forecast_status": model["status"] if model else "unavailable",
            "forecast": model, "excess_units": excess, "days_coverage": days,
            "coverage_basis": "forecast" if forecast_total is not None else "observed_sales" if history_ready else None,
            "coverage_status": "zero_rate" if current is not None and rate == 0 else "available" if days is not None else "unavailable",
            "unit_cost": float(quote) if quote is not None else None, "blocked_capital": blocked,
            "notes": notes, "actions": actions}
