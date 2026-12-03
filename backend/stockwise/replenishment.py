"""Periodic-review order recommendations and budget-constrained purchase plans."""
import math
from decimal import Decimal, ROUND_HALF_UP

import numpy as np
from scipy.optimize import Bounds, LinearConstraint, milp

from .inventory_risk import safety_buffer
from .inventory_timeline import simulate_inventory, stock_events, valid_units
from .safety_calibration import result as calibration_result
from .purchase_allocation import Lot, allocate

ORDER_LIMIT = 1_000_000
MAX_UNIT_COST = 100_000


def money_cents(value) -> int:
    return int((Decimal(str(value)) * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def total_if_complete(values, expected: int):
    if len(values) != expected or not all(valid_units(value) for value in values):
        return None
    total = math.fsum(values)
    return total if valid_units(total) else None


def required_packs(units: float, pack: int) -> int:
    ratio = units / pack
    nearest = round(ratio)
    if nearest > 0 and abs(ratio - nearest) <= 2 * math.ulp(ratio):
        return nearest
    return math.ceil(ratio)


def supplier_order_bounds(pack, minimum, maximum):
    lower = ((minimum or 1) + pack - 1) // pack * pack
    upper = ((maximum if maximum is not None else ORDER_LIMIT) // pack) * pack
    return lower, upper


def product_policy(stock, forecast, errors, lead, review, service, settings, cost, *, calibration=None, inbound_schedule=None):
    if (type(lead) is not int or type(review) is not int or not 1 <= lead <= 30 or not 1 <= review <= 30
            or not valid_units(service) or not .5 <= service <= .999):
        raise ValueError("Invalid replenishment planning window or service target.")
    for field, (minimum, maximum) in {
        "pack_size": (1, ORDER_LIMIT), "minimum_order": (1, ORDER_LIMIT), "max_order": (0, ORDER_LIMIT),
        "importance": (1, 5), "order_units": (0, ORDER_LIMIT), "inbound_units": (1, ORDER_LIMIT),
        "inbound_day": (1, 60),
    }.items():
        if field in settings and (type(settings[field]) is not int or not minimum <= settings[field] <= maximum):
            raise ValueError(f"Invalid planning setting: {field}.")
    if ("inbound_units" in settings) != ("inbound_day" in settings):
        raise ValueError("Inbound quantity and arrival day must be supplied together.")
    lead_demand = total_if_complete(forecast[:lead], lead)
    review_demand = total_if_complete(forecast[lead:lead + review], review)
    protection = lead + review
    manual_buffer = settings.get("safety_stock")
    lead_calibration, protection_calibration = None, None
    if manual_buffer is not None and not valid_units(manual_buffer, ORDER_LIMIT):
        lead_buffer = buffer = None
        buffer_note = "The planner-entered safety stock is invalid."
    elif manual_buffer is not None:
        lead_buffer = buffer = manual_buffer
        buffer_note = "Planner-entered safety stock applied to both windows. The nominal target does not determine this amount."
        lead_calibration, protection_calibration = (
            calibration_result(days, service, buffer_note, method="manual", units=manual_buffer, source="planner")
            for days in (lead, protection)
        )
    elif calibration is not None:
        lead_calibration, protection_calibration = (
            calibration[days] if days in calibration else calibration_result(
                days, service, "A compatible current forecast is required for calibration.")
            for days in (lead, protection)
        )
        lead_buffer, buffer = lead_calibration["units"], protection_calibration["units"]
        buffer_note = protection_calibration["reason"]
    else:
        lead_buffer, _, _ = safety_buffer(errors, lead, service)
        buffer, _, buffer_note = safety_buffer(errors, protection, service)
    reorder = lead_demand + lead_buffer if lead_demand is not None and lead_buffer is not None else None
    receipt_target = review_demand + buffer if review_demand is not None and buffer is not None else None
    target = lead_demand + receipt_target if lead_demand is not None and receipt_target is not None else None
    unsafe_target = any(value is not None and not valid_units(value) for value in (reorder, receipt_target, target))
    reorder, receipt_target, target = (value if valid_units(value) else None for value in (reorder, receipt_target, target))
    raw_amount = stock.get("units")
    amount = raw_amount if valid_units(raw_amount) else None
    cents = cost["cents"]
    if cents is not None and (type(cents) is not int or not 0 <= cents <= MAX_UNIT_COST * 100
                              or cost.get("source") not in ("configured", "selling_price_proxy")
                              or (cents == 0 and cost.get("source") != "configured")):
        cost = {**cost, "cents": None, "source": "unavailable", "date": None}
    inbound_day = settings.get("inbound_day")
    inbound_units = settings.get("inbound_units") or 0
    receipts = inbound_schedule if inbound_schedule is not None else ({inbound_day: inbound_units} if inbound_day is not None else {})
    eligible_inbound = sum(units for day, units in receipts.items() if day <= lead)
    review_inbound = sum(units for day, units in receipts.items() if lead < day <= protection)
    window = forecast[:protection]
    baseline = simulate_inventory(amount, window, receipts=receipts)
    if stock.get("invalid_inbound"):
        baseline = []
    unsafe_balance = (amount is not None and not stock.get("invalid_inbound") and
                      len(baseline) < len(window) and valid_units(window[len(baseline)]))
    before = baseline[lead - 1].ending if len(baseline) >= lead and lead_demand is not None else None
    missed = math.fsum(day.unmet for day in baseline[:lead]) if before is not None else None
    depletion, first_unmet, temporary = stock_events(baseline)
    stockout_days = min((day for day in (depletion, first_unmet) if day is not None), default=None)
    importance = settings.get("importance") or 3
    shortage_points = 50 * missed / lead_demand if missed and lead_demand else 0.
    time_points = 30 * max(0, (lead + 1 - stockout_days) / (lead + 1)) if stockout_days is not None else 0.
    importance_points = 4 * importance
    score = shortage_points + time_points + importance_points if before is not None else None

    pack = settings.get("pack_size") or 1
    minimum = settings.get("minimum_order")
    maximum = settings.get("max_order")
    need = None
    if receipt_target is not None and before is not None and len(baseline) == protection and not unsafe_target:
        peak = max(
            math.fsum(window[lead:day]) - sum(qty for arrival, qty in receipts.items() if lead < arrival <= day) - before
            for day in range(lead + 1, protection + 1)
        )
        need = max(0., peak, receipt_target - review_inbound - before)
    projection = (amount, window, lead, receipts, buffer) if len(baseline) == protection else None
    suggestion = None
    feasibility = "needs_input"
    if amount is None:
        reason = ("Current stock evidence is invalid." if raw_amount is not None or stock.get("invalid_stock")
                  else "Current stock is unavailable.")
    elif unsafe_balance or stock.get("invalid_inbound"):
        reason = "Inbound evidence or the resulting stock balance is outside the supported range."
    elif lead_demand is None or review_demand is None:
        invalid = any(value is not None and not valid_units(value) for value in forecast[:protection])
        full = len(forecast) >= protection and all(value is not None for value in forecast[:protection])
        reason = ("Forecast evidence is invalid or outside the supported range." if invalid or full
                  else "The forecast does not cover every lead and review day.")
    elif unsafe_target:
        reason = "The calculated inventory target is outside the supported range."
    elif buffer is None:
        reason = "Safety stock is unavailable. Supply an explicit buffer or review the model’s calibration evidence."
    elif need == 0:
        feasibility = "not_needed"
        suggestion = 0
        reason = ("Projected stock and confirmed receipts meet review demand and ending safety stock."
                  if review_inbound else "Projected stock at receipt already meets the receipt target.")
    else:
        lower, upper = supplier_order_bounds(pack, minimum, maximum)
        if lower > upper:
            feasibility = "supplier_restricted"
            reason = ("The supplier maximum prohibits orders." if maximum == 0 else
                      "Minimum order and pack requirements exceed the maximum feasible order.")
        else:
            ideal = max(lower, required_packs(need, pack) * pack)
            suggestion = min(upper, ideal)
            if suggestion < ideal:
                feasibility = "supplier_limited" if maximum is not None else "planning_limit"
            reason = ("The order limit leaves part of the protection requirement uncovered." if suggestion < ideal
                      else "Order covers projected review demand and ending safety stock under the receipt schedule.")
    suggested_projection = project_order(projection, suggestion)
    if suggestion and (not valid_units(before + suggestion) or suggested_projection is None):
        suggestion = None
        feasibility = "planning_limit"
        reason = "Projected inventory after ordering is outside the supported range."
    if suggestion is not None and suggestion > 0 and feasibility == "needs_input":
        feasibility = "feasible"
    if missed is not None and missed > 0:
        urgency = "Expedite review"
    elif suggestion is None:
        urgency = "Unavailable"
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
        "lead_calibration": lead_calibration, "protection_calibration": protection_calibration,
        "target_at_receipt": receipt_target, "projected_before_receipt": before, "prearrival_shortfall": missed,
        "stockout_days": stockout_days, "needed_units": need, "suggested_units": suggestion,
        "eligible_inbound": eligible_inbound, "review_inbound": review_inbound,
        "current_out_of_stock": amount == 0 if amount is not None else None,
        "first_depletion_day": depletion, "first_unmet_day": first_unmet,
        "stock_timeline_complete": projection is not None,
        "temporary_shortage": True if temporary else False if projection is not None else None,
        "suggested_projection": suggested_projection if suggestion is not None else None,
        "_projection": projection,
        "estimated_suggested_cost_cents": suggestion * cost["cents"] if suggestion is not None and cost["cents"] is not None else None,
        "cost": cost, "urgency": urgency, "reason": reason, "priority": score, "purchase_feasibility": feasibility,
        "priority_parts": {"lead_shortage": shortage_points, "time_to_depletion": time_points, "importance": importance_points},
        "importance": importance, "settings": settings, "effective_pack": pack,
    }


def project_order(projection, quantity):
    if projection is None or quantity is None:
        return None
    amount, forecast, lead, receipts, buffer = projection
    days = simulate_inventory(amount, forecast, receipts=receipts,
                              order_day=lead + 1, order=quantity)
    if len(days) != len(forecast):
        return None
    review_unmet = math.fsum(day.unmet for day in days[lead:])
    if not valid_units(review_unmet):
        return None
    ending = days[-1].ending
    return {
        "review_unmet_units": review_unmet,
        "ending_stock": ending,
        "safety_stock_deficit": max(0., buffer - ending) if buffer is not None else None,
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
    if type(quantity) is not int or not 0 <= quantity <= ORDER_LIMIT:
        return "Enter a supported whole-unit order quantity."
    if quantity == 0:
        return None
    if row["suggested_units"] is None:
        return "Resolve the evidence or supplier constraints before adding an order."
    if not valid_units(row["projected_before_receipt"] + quantity):
        return "Projected inventory after ordering is outside the supported range."
    if row.get("_projection") is not None and project_order(row["_projection"], quantity) is None:
        return "The planned stock balance is outside the supported range."
    settings = row["settings"]
    if quantity % row["effective_pack"]:
        return "Order quantity must be a whole multiple of the pack size."
    if settings.get("minimum_order") is not None and quantity < settings["minimum_order"]:
        return "Order quantity is below the configured minimum."
    if settings.get("max_order") is not None and quantity > settings["max_order"]:
        return "Order quantity exceeds the configured maximum."
    return None


def automatic_orders(rows, budget, edits, *, partial):
    if not partial:
        chosen, state = apply_budget(rows, budget)
        return {i: rows[i]["suggested_units"] for i in chosen}, state, {}
    candidates = sorted((i for i, row in enumerate(rows) if edits[i] is None and row["suggested_units"]),
                        key=lambda i: (rows[i].get("product", ""), rows[i].get("store") or ""))
    if budget is None:
        return {i: rows[i]["suggested_units"] for i in candidates}, "not_set", {}
    lots, excluded = [], {}
    for i in candidates:
        row = rows[i]
        price = row["cost"]["cents"]
        if price is None:
            excluded[i] = "Needs price"
            continue
        pack = row["effective_pack"]
        minimum = ((row["settings"].get("minimum_order") or 1) + pack - 1) // pack
        maximum = row["suggested_units"] // pack
        if price > 0:
            maximum = min(maximum, budget // (price * pack))
        if maximum < minimum:
            excluded[i] = "Minimum lot exceeds available budget"
            continue
        baseline = project_order(row["_projection"], 0)
        if baseline is None or baseline["safety_stock_deficit"] is None:
            return {}, "not_solved", excluded
        lots.append(Lot(i, pack, minimum, maximum, price * pack, baseline["review_unmet_units"],
                        baseline["safety_stock_deficit"], 1 + (row["priority"] or 0) / 100))
    allocated, state = allocate(lots, budget)
    if any(edit_problem(rows[i], qty) for i, qty in allocated.items()):
        return {}, "not_solved", excluded
    return allocated, state, excluded


def finalize(rows, budget: int | None, *, partial=True):
    edits = [row["settings"].get("order_units") for row in rows]
    problems = [edit_problem(row, edit) if edit is not None else None for row, edit in zip(rows, edits)]
    commitments = [(edit, row["cost"]["cents"]) for row, edit, problem in zip(rows, edits, problems)
                   if edit and problem is None]
    reserved = sum(qty * cost for qty, cost in commitments if cost is not None)
    unknown_commitment = any(cost is None for _, cost in commitments)
    residual = budget - reserved if budget is not None else None
    if partial and residual is not None and (residual < 0 or unknown_commitment):
        allocated, state, excluded = {}, "commitment_blocked", {}
    else:
        allocated, state, excluded = automatic_orders(rows, residual if partial else budget, edits, partial=partial)
    subtotal = unpriced = edit_errors = quoted = proxy = 0
    for index, row in enumerate(rows):
        suggestion = row["suggested_units"]
        automatic = allocated.get(index, 0)
        edit, problem = edits[index], problems[index]
        planned = edit if edit is not None and not problem else automatic
        cost = row["cost"]["cents"]
        before = row["projected_before_receipt"]
        line = planned * cost if planned and cost is not None else None if planned else 0
        unpriced += int(bool(planned and cost is None))
        subtotal += line or 0
        if row["cost"].get("source") == "selling_price_proxy":
            proxy += line or 0
        else:
            quoted += line or 0
        edit_errors += int(problem is not None)
        status = ("Invalid manual quantity" if partial and problem is not None else
                  "Manual edit" if edit is not None and problem is None else
                  "Partial budget allocation" if partial and automatic and automatic < suggestion else
                  "Included" if planned else
                  excluded.get(index) or ("Needs price" if budget is not None and suggestion and cost is None else
                  "Budget allocation unavailable" if partial and suggestion and state in ("not_solved", "commitment_blocked") else
                  "Outside budget plan" if budget is not None and suggestion else
                  "Supplier restricted" if row["purchase_feasibility"] == "supplier_restricted" else
                  "Needs input" if suggestion is None else "No order"))
        row["planned_projection"] = project_order(row.pop("_projection", None), planned)
        row.update(planned_units=planned, automatic_units=automatic, manual_units=edit if problem is None else None,
                   budget_shortfall_units=max(0, suggestion - automatic) if budget is not None and edit is None and suggestion is not None else None,
                   projected_after_order=before + planned if before is not None else None,
                   planned_cost_cents=line, edit_error=problem, plan_status=status)
    over_budget = budget is not None and subtotal > budget
    return {
        "budget_cents": budget, "known_cost_cents": subtotal, "unpriced_orders": unpriced,
        "quoted_cost_cents": quoted, "proxy_cost_cents": proxy, "manual_reserved_cents": reserved,
        "budget_remaining_cents": budget - subtotal if budget is not None and not unpriced else None,
        "budget_basis": "not_set" if budget is None else "unverified" if unpriced else "estimated" if proxy else "quoted", "edit_errors": edit_errors,
        "optimization": state, "over_budget": over_budget,
        "export_ready": not edit_errors and state not in ("not_solved", "commitment_blocked") and not over_budget and not (budget is not None and unpriced),
    }


