"""Evaluate joint and sequential strategies on one frozen scenario basis."""
from math import fsum
from decimal import Decimal
from time import perf_counter

from .inventory_risk import MAX_FORECAST_AGE
from .inventory_timeline import valid_units
from .joint_network import MAX_STORES, Site, optimize
from .scenario_timeline import scaled_calibration, side
from .scenarios import adjusted


def compare_strategies(entities, request, costs, multi, today):
    policy = request.modified
    target = request.joint_service_target
    unavailable = {"status": "insufficient_evidence", "strategies": []}
    if (not policy.multi or not policy.transfers or not multi or costs.holding is None or costs.shortage is None
            or not request.currency):
        return {**unavailable, "reason": "Configure saved supplier quotes, exact transfer routes, currency and both cost rates."}
    key, offers, budget_minor, scale, _, reason = multi
    if reason:
        return {**unavailable, "reason": reason}
    if len(entities) > MAX_STORES or any(k[0] != policy.transfers.product or k[1] is None for k in entities):
        return {**unavailable, "reason": f"Choose one exact product and up to {MAX_STORES} mapped stores."}
    if any(route.transfer_unit_cost is None for route in policy.transfers.routes):
        return {**unavailable, "reason": "Every transfer route needs an explicit unit cost, including explicit zero."}
    if (any("inbound_day" in row["settings"] for row in entities.values()) or
            any(row["blocked"] or not row["mapping"] or row["stock"]["provenance"] != "observed"
                or row["stock"]["source_kind"] == "simulated" or not 0 <= today - row["as_of"] <= MAX_FORECAST_AGE
                or row.get("uncertain_inbound")
                for row in entities.values())):
        return {**unavailable, "reason": "Current observed stock and reconciled dated inbound are required for every store."}
    if len({row["as_of"] for row in entities.values()}) != 1 or not 2 <= len(entities):
        return {**unavailable, "reason": "Choose at least two stores with the same stock assessment date."}

    stores, donors = {}, {route.donor for route in policy.transfers.routes}
    multiplier = (1 + request.demand_pct / 100) * (1 + request.promotion_lift_pct / 100)
    for (_, store), entity in entities.items():
        reserve = entity["settings"].get("safety_stock", policy.manual_safety if policy.safety_policy == "manual" else None)
        if reserve is None:
            buffers = scaled_calibration(entity, policy, multiplier)
            reserve = buffers.get(policy.effective_lead + policy.review_days, {}).get("units")
        if store in donors and not valid_units(reserve):
            return {**unavailable, "reason": "Every potential donor needs verified or explicitly entered safety stock."}
        demand = adjusted(entity["forecast"], request.demand_pct, request.promotion_lift_pct)[:request.horizon]
        if len(demand) != request.horizon or not all(valid_units(value) for value in demand):
            return {**unavailable, "reason": "Every store needs a complete verified forecast for the comparison horizon."}
        receipts = {day + policy.supplier_delay_days: qty for day, qty in entity["receipts"].items()}
        stores[store] = Site(entity["stock"]["units"], demand, receipts, reserve or 0, entity["as_of"])

    budget = Decimal(budget_minor) / scale
    result = optimize(stores, key[1], offers, policy.transfers.routes, budget=budget, scale=scale,
                      carrying=request.holding_cost_per_unit_day, penalty=request.shortage_cost_per_unit, target=target)
    metrics = result.get("metrics")
    if result["status"] == "insufficient_evidence":
        return {**result, "strategies": []}
    fixed = [offer for offer in offers if offer.manual is not None]
    held = (key, fixed, budget_minor, scale, multi[4], None) if fixed else None
    no_purchase = policy.model_copy(update={"purchase_mode": "none", "transfers": None})
    variants = (
        ("baseline", no_purchase, held),
        ("purchase_only", policy.model_copy(update={"transfers": None}), multi),
        ("transfer_only", no_purchase.model_copy(update={"transfers": policy.transfers}), held),
        ("sequential", policy, multi),
    )
    strategies = []
    for name, strategy, inputs in variants:
        started = perf_counter()
        plan = side(entities, strategy, request.horizon, costs, demand_pct=request.demand_pct,
                    lift_pct=request.promotion_lift_pct, discount_pct=request.discount_pct,
                    multi=inputs, acquisition_budget=budget)
        status = plan["budget"]["optimization"]
        if status == "optimal":
            status = {"sequential": "sequential_feasible", "purchase_only": "purchase_feasible"}.get(name, "verified_strategy")
        values = {name: plan["metrics"][field]["value"] for name, field in (
            ("purchasing", "purchase_cost"), ("transfer", "transfer_cost"), ("holding", "holding_cost"),
            ("shortage", "shortage_cost"), ("unmet", "missed_units"), ("fill_rate", "fill_rate"),
            ("ending_inventory", "ending_inventory"))}
        monetary = ("purchasing", "transfer", "holding", "shortage")
        values["total"] = fsum(values[field] for field in monetary) if all(values[field] is not None for field in monetary) else None
        values["service_attained"] = values["fill_rate"] >= target - 1e-6 if values["fill_rate"] is not None else None
        strategies.append({"key": name, "status": status, "metrics": values,
                           "runtime_ms": round((perf_counter() - started) * 1000, 2)})
    sequential = strategies[-1]["metrics"]
    savings = (sequential["total"] - metrics["total"] if metrics and sequential["total"] is not None
               and sequential["service_attained"] is True and metrics["service_attained"] is True else None)
    strategies.append({"key": "joint", "status": result["status"], "metrics": metrics,
                       "runtime_ms": result["runtime_ms"]})
    return {**result, "strategies": strategies, "estimated_savings": savings, "currency": request.currency,
            "service_target": target, "budget": float(budget)}
