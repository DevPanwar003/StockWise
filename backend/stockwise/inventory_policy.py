"""Advisory inventory policy grounded in exact-series evidence."""
from typing import Annotated

from pydantic import BaseModel, Field

from .inventory_timeline import valid_units
from .replenishment import ORDER_LIMIT, supplier_order_bounds

ReviewDays = Annotated[int, Field(ge=1, le=30)]
Service = Annotated[float, Field(ge=.5, le=.999)]


class PolicyDefaults(BaseModel):
    a_review: ReviewDays = 3
    b_review: ReviewDays = 7
    c_review: ReviewDays = 14
    a_service: Service = .98
    b_service: Service = .95
    c_service: Service = .90
    exception_review: ReviewDays = 2


def review_days(row, defaults, drift):
    grade = row["abc"]
    normal = getattr(defaults, f"{grade.lower()}_review") if grade else defaults.b_review
    return min(normal, defaults.exception_review) if drift or row["xyz"] == "Z" else normal


def recommend_policy(row, profile, defaults, forecasts, model, drift, lead, settings):
    cadence = review_days(row, defaults, drift)
    abc, xyz = row["abc"], row["xyz"]
    warnings = []
    if row["value"] is None:
        warnings.append("Valuation is incomplete. Review recorded prices or enter an actual purchase quote.")
    elif abc is None:
        warnings.append("This series has no positive valued contribution in the selected population.")
    if settings.get("unit_cost") is None:
        warnings.append("Supplier purchase cost is unconfigured. Verify the quote before evaluating a purchasing budget.")
    if row["xyz_reason"] == "insufficient_history":
        warnings.append("Observed dates or calendar coverage are below the classification thresholds.")
    if row["xyz_reason"] == "zero_demand":
        warnings.append("Only zero demand was observed. Check availability and assortment before increasing stock.")
    if drift:
        warnings.append("Demand, intermittency, or error monitoring flags a change. Review forecast and buffer evidence.")
    if lead is None:
        warnings.append("Supplier lead time is unconfigured. Protection-period coverage cannot be verified.")

    pack = settings.get("pack_size", 1)
    lower, upper = supplier_order_bounds(pack, settings.get("minimum_order"), settings.get("max_order"))
    blocked = lower > upper
    if blocked:
        warnings.append("The configured pack and minimum exceed the maximum order. Review supplier terms.")
    elif settings.get("max_order") is not None and upper < ORDER_LIMIT:
        # Periodic review orders typically cover one review interval, not total lead-plus-review demand.
        during_review = forecasts[lead:lead + cadence] if lead is not None else []
        if len(during_review) == cadence and all(valid_units(value) for value in during_review) and sum(during_review) > upper:
            warnings.append("Forecast demand during a review cycle exceeds the supplier's feasible order cap.")

    requested = (lead or 0) + cadence
    complete = (model is not None and model["status"] == "ready" and len(forecasts) >= requested
                and all(valid_units(value) for value in forecasts[:requested]))
    if not complete:
        warnings.append("A verified forecast does not cover the proposed review and configured lead time.")
    if blocked:
        strategy = "Review supplier constraints"
    elif drift or xyz is None or not complete or lead is None:
        strategy = "Manual exception review"
    elif row["xyz_reason"] == "intermittent":
        strategy = "Periodic review with intermittent-demand forecast checks"
    else:
        strategy = "Periodic review with forecast-based order-up-to planning"

    target = (getattr(defaults, f"{abc.lower()}_service") if abc and xyz and complete
              and lead is not None and not blocked and not drift else None)
    priority = ("High" if drift or blocked or abc == "A" or xyz == "Z" else
                "Evidence review" if not abc or not xyz or not complete or lead is None else
                "Standard" if abc == "B" or xyz == "Y" else "Routine")
    return {"review_days": cadence, "service_target": target, "strategy": strategy, "monitoring_priority": priority,
            "warnings": warnings, "evidence": {"abc": abc, "xyz": xyz, "xyz_reason": row["xyz_reason"],
            "value_contribution": row["contribution"], "cv": row["cv"], "observed_days": row["observed_days"],
            "coverage": row["coverage"], "profile": profile, "forecast": model, "forecast_complete": complete,
            "lead_days": lead, "drift_signals": drift, "supplier_minimum": lower, "supplier_maximum": upper}}
