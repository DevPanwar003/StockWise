"""Periodic-review order recommendations and budget-constrained purchase plans."""
import math
from decimal import Decimal, ROUND_HALF_UP

import numpy as np
from scipy.optimize import Bounds, LinearConstraint, milp

from .inventory_risk import safety_buffer

ORDER_LIMIT = 1_000_000


def money_cents(value) -> int:
    return int((Decimal(str(value)) * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def total_if_complete(values, expected: int):
    return math.fsum(values) if len(values) == expected and all(value is not None for value in values) else None


def product_policy(stock, forecast, errors, lead, review, service, settings, cost):
    lead_demand = total_if_complete(forecast[:lead], lead)
    review_demand = total_if_complete(forecast[lead:lead + review], review)
    protection = lead + review
    manual_buffer = settings.get("safety_stock")
    if manual_buffer is not None:
        lead_buffer = buffer = manual_buffer
        buffer_note = "Planner-entered safety stock applied to both windows."
    else:
        lead_buffer, _, _ = safety_buffer(errors, lead, service)
        buffer, _, buffer_note = safety_buffer(errors, protection, service)
    reorder = lead_demand + lead_buffer if lead_demand is not None and lead_buffer is not None else None
    receipt_target = review_demand + buffer if review_demand is not None and buffer is not None else None
    target = lead_demand + receipt_target if lead_demand is not None and receipt_target is not None else None
    amount = stock["units"]
    inbound_day = settings.get("inbound_day")
    inbound_units = settings.get("inbound_units") or 0
    eligible_inbound = inbound_units if inbound_day is not None and inbound_day <= lead else 0
    before = None
    missed = None
    stockout_days = None
    if amount is not None:
        balance = amount
        lost = 0.
        for day, value in enumerate(forecast, start=1):
            if value is None:
                break
            if eligible_inbound and day == inbound_day:
                balance += eligible_inbound
            if stockout_days is None and value > 0 and value >= balance:
                stockout_days = day
            lost += max(0., value - balance)
            balance = max(0., balance - value)
            if day == lead:
                before, missed = balance, lost
    importance = settings.get("importance") or 3
    shortage_points = 50 * missed / lead_demand if missed and lead_demand else 0.
    time_points = 30 * max(0, (lead + 1 - stockout_days) / (lead + 1)) if stockout_days is not None else 0.
    importance_points = 4 * importance
    score = shortage_points + time_points + importance_points if before is not None else None

    pack = settings.get("pack_size") or 1
    minimum = settings.get("minimum_order")
    maximum = settings.get("max_order")
    need = max(0., receipt_target - before) if receipt_target is not None and before is not None and lead_demand is not None else None
    suggestion = None
    reason = None
    if amount is None:
        reason = "Current stock is unavailable."
    elif lead_demand is None or review_demand is None:
        reason = "The forecast does not cover every lead and review day."
    elif buffer is None:
        reason = "Safety stock is unavailable. Supply an explicit buffer or improve holdout evidence."
    elif need == 0:
        suggestion = 0
        reason = "Projected stock at receipt already meets the receipt target."
    elif need > ORDER_LIMIT:
        reason = "The target deficit exceeds the supported planning limit of one million units."
    else:
        lower = math.ceil((minimum or 1) / pack) * pack
        upper = ((maximum if maximum is not None else ORDER_LIMIT) // pack) * pack
        if lower > upper:
            reason = "Minimum order and pack requirements exceed the maximum feasible order."
        else:
            ideal = max(lower, math.ceil(need / pack) * pack)
            suggestion = min(upper, ideal)
            reason = ("The configured maximum limits coverage of the receipt target." if suggestion < ideal
                      else "Order closes the projected deficit at receipt, subject to configured pack and minimum quantities.")
    if suggestion is None:
        urgency = "Needs input"
    elif suggestion == 0:
        urgency = "No order"
    elif stockout_days is not None and stockout_days <= lead:
        urgency = "Expedite review"
    elif reorder is not None and amount + eligible_inbound <= reorder:
        urgency = "Reorder now"
    else:
        urgency = "At review"

    return {
        "lead_time_demand": lead_demand, "review_demand": review_demand, "lead_safety_stock": lead_buffer,
        "safety_stock": buffer, "buffer_note": buffer_note, "reorder_point": reorder, "target_inventory": target,
        "target_at_receipt": receipt_target, "projected_before_receipt": before, "prearrival_shortfall": missed,
        "stockout_days": stockout_days, "needed_units": need, "suggested_units": suggestion,
        "eligible_inbound": eligible_inbound,
        "estimated_suggested_cost_cents": suggestion * cost["cents"] if suggestion is not None and cost["cents"] is not None else None,
        "cost": cost, "urgency": urgency, "reason": reason, "priority": score,
        "priority_parts": {"lead_shortage": shortage_points, "time_to_depletion": time_points, "importance": importance_points},
        "importance": importance, "settings": settings, "effective_pack": pack,
    }


def apply_budget(rows, budget: int | None):
    eligible = [index for index, row in enumerate(rows) if row["suggested_units"]]
    if budget is None:
        return set(eligible), "not_set"
    candidates = [index for index in eligible if rows[index]["estimated_suggested_cost_cents"] is not None
                  and rows[index]["estimated_suggested_cost_cents"] <= budget]
    if not candidates:
        return set(), "optimal"
    costs = np.asarray([rows[index]["estimated_suggested_cost_cents"] for index in candidates], dtype=float)
    utility = np.asarray([
        min(rows[index]["needed_units"], rows[index]["suggested_units"]) * (1 + rows[index]["priority"] / 100)
        for index in candidates
    ])
    result = milp(c=-utility / max(utility), integrality=np.ones(len(candidates)),
                  bounds=Bounds(0, 1), constraints=LinearConstraint(costs, 0, budget),
                  options={"time_limit": 5., "mip_rel_gap": 0.})
    if not result.success or result.x is None:
        return set(), "not_solved"
    chosen = {index for index, value in zip(candidates, result.x) if value >= .5}
    if sum(rows[index]["estimated_suggested_cost_cents"] for index in chosen) > budget:
        return set(), "not_solved"
    return chosen, "optimal"


def edit_problem(row, quantity):
    if quantity == 0:
        return None
    if row["suggested_units"] is None:
        return "Resolve the evidence or supplier constraints before adding an order."
    settings = row["settings"]
    if quantity % row["effective_pack"]:
        return "Order quantity must be a whole multiple of the pack size."
    if settings.get("minimum_order") is not None and quantity < settings["minimum_order"]:
        return "Order quantity is below the configured minimum."
    if settings.get("max_order") is not None and quantity > settings["max_order"]:
        return "Order quantity exceeds the configured maximum."
    return None


def finalize(rows, budget: int | None):
    chosen, state = apply_budget(rows, budget)
    subtotal = unpriced = edit_errors = 0
    for index, row in enumerate(rows):
        suggestion = row["suggested_units"]
        automatic = suggestion if index in chosen else 0
        edit = row["settings"].get("order_units")
        problem = edit_problem(row, edit) if edit is not None else None
        planned = edit if edit is not None and not problem else automatic
        cost = row["cost"]["cents"]
        before = row["projected_before_receipt"]
        line = planned * cost if planned and cost is not None else None if planned else 0
        unpriced += int(bool(planned and cost is None))
        subtotal += line or 0
        edit_errors += int(problem is not None)
        status = ("Manual edit" if edit is not None and problem is None else "Included" if planned else
                  "Needs price" if budget is not None and suggestion and cost is None else
                  "Outside budget plan" if budget is not None and suggestion else "No order")
        row.update(planned_units=planned, automatic_units=automatic, projected_after_order=before + planned if before is not None else None,
                   planned_cost_cents=line, edit_error=problem, plan_status=status)
    over_budget = budget is not None and subtotal > budget
    return {
        "budget_cents": budget, "known_cost_cents": subtotal, "unpriced_orders": unpriced, "edit_errors": edit_errors,
        "optimization": state, "over_budget": over_budget,
        "export_ready": not edit_errors and state != "not_solved" and not over_budget and not (budget is not None and unpriced),
    }


