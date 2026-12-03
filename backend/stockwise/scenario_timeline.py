"""Versioned comparison over the shared time-phased inventory engine."""
from collections import defaultdict
from datetime import date
from decimal import Decimal
from math import fsum

from .forecasting import day_string
from .inventory_timeline import simulate_inventory, stock_events, valid_units
from .multi_supplier_allocation import allocate_suppliers
from .purchase_invoices import CURRENCY_SCALES
from .replenishment import finalize, money_cents, product_policy, total_if_complete
from .scenarios import METRICS, adjusted
from .stock_transfers import TransferSite, advise

ENGINE = "2"
MEASURES = METRICS + (
    ("fill_rate", "Unit fill rate", "ratio"),
    ("transfer_cost", "Transfer cost estimate", "currency"),
    ("holding_cost", "Holding cost estimate", "currency"),
    ("shortage_cost", "Shortage cost estimate", "currency"),
)


def scaled_calibration(entity, policy, multiplier):
    records = entity["calibration"].get((policy.effective_lead, policy.review_days, policy.service_level), {})
    return {days: {**value, "units": value["units"] * multiplier if value["units"] is not None else None}
            for days, value in records.items()}


def daily_inventory(stock, demand, confirmed, purchased, incoming, outgoing, as_of):
    receipts = defaultdict(int, confirmed)
    for schedule in (purchased, incoming):
        for day, qty in schedule.items():
            receipts[day] += qty
    timeline = simulate_inventory(stock - outgoing, demand, receipts=receipts)
    if len(timeline) != len(demand):
        return [], []
    opening = stock
    rows = []
    for point, quantity in zip(timeline, demand, strict=True):
        rows.append({"date": day_string(as_of + point.day), "opening": opening,
                     "confirmed": confirmed.get(point.day, 0), "purchased": purchased.get(point.day, 0),
                     "transfer_in": incoming.get(point.day, 0), "transfer_out": outgoing if point.day == 1 else 0,
                     "demand": quantity, "fulfilled": point.fulfilled, "unmet": point.unmet, "closing": point.ending})
        opening = point.ending
    return timeline, rows


def summarize(rows):
    output = {}
    for key, _, _ in MEASURES:
        values = [row[key] for row in rows if row[key] is not None]
        total = fsum(values) if len(values) == len(rows) and values else None
        if key == "fill_rate":
            covered = [row for row in rows if row["fulfilled_units"] is not None]
            demand = fsum(row["forecast_units"] for row in covered)
            total = fsum(row["fulfilled_units"] for row in covered) / demand if len(covered) == len(rows) and demand else None
            values = covered
        output[key] = {"value": total, "covered": len(values)}
    return output


def compare(left, right):
    return [{"key": key, "label": label, "unit": unit, "baseline": left["metrics"][key], "modified": right["metrics"][key],
             "difference": (right["metrics"][key]["value"] - left["metrics"][key]["value"]
                            if left["metrics"][key]["value"] is not None and right["metrics"][key]["value"] is not None else None)}
            for key, label, unit in MEASURES]


def side(entities, policy, days, costs, *, demand_pct=0., lift_pct=0., discount_pct=0., multi=None, acquisition_budget=None):
    multiplier = (1 + demand_pct / 100) * (1 + lift_pct / 100)
    plans, points, confirmed = {}, {}, {}
    for key, entity in entities.items():
        settings = dict(entity["settings"])
        settings.pop("unit_cost", None)
        settings.pop("inbound_units", None)
        settings.pop("inbound_day", None)
        if policy.safety_policy == "manual":
            settings.setdefault("safety_stock", policy.manual_safety)
        if policy.purchase_mode != "replenishment":
            settings.setdefault("order_units", 0)
        demand = adjusted(entity["forecast"], demand_pct, lift_pct)
        points[key] = demand
        confirmed[key] = {day + policy.supplier_delay_days: qty for day, qty in entity["receipts"].items()}
        plans[key] = {**product_policy(entity["stock"], demand, [], policy.effective_lead, policy.review_days,
                                       policy.service_level, settings, entity["cost"],
                                       calibration=scaled_calibration(entity, policy, multiplier),
                                       inbound_schedule=confirmed[key]), "product": key[0], "store": key[1]}

    summary = finalize(list(plans.values()), money_cents(policy.budget) if policy.budget is not None else None)
    purchased, spent, unavailable = {}, {}, set()
    for key, plan in plans.items():
        qty = plan["planned_units"]
        purchased[key] = {policy.effective_lead + 1: qty} if qty else {}
        spent[key] = Decimal(plan["planned_cost_cents"]) / 100 if plan["planned_cost_cents"] is not None else None
        if (plan["edit_error"] or (policy.purchase_mode == "replenishment" and plan["suggested_units"] is None)
                or summary["optimization"] in ("not_solved", "commitment_blocked")):
            unavailable.add(key)
    offers_used = []
    if multi:
        key, offers, budget, scale, reserve, reason = multi
        if reason or entities[key]["blocked"] or len(points[key][:days]) != days:
            quantities, status = None, "unavailable"
        else:
            quantities, status = allocate_suppliers(entities[key]["stock"]["units"], points[key][:days],
                                                  confirmed[key], offers, budget,
                                                  plans[key]["safety_stock"] if plans[key]["safety_stock"] is not None else reserve)
        summary["optimization"] = status
        if quantities is None:
            unavailable.add(key)
            plans[key]["reason"] = reason or "No verified hypothetical supplier allocation is available."
        else:
            spent[key] = 0
            for offer, units in zip(offers, quantities, strict=True):
                if units:
                    purchased[key][offer.arrival] = purchased[key].get(offer.arrival, 0) + units
                    spend = Decimal(offer.unit_price * units) / scale
                    spent[key] += spend
                    offers_used.append({"term_id": offer.key, "supplier": offer.supplier_name, "units": units, "cost": float(spend),
                                        "manual": offer.manual is not None,
                                        "date": day_string(entities[key]["as_of"] + offer.arrival)})

    transfers, arrivals, dispatch, transfer_spend = [], defaultdict(dict), defaultdict(int), {}
    transfer_note = None
    if policy.transfers:
        target = policy.transfers.product
        sites = {}
        for key, entity in entities.items():
            plan = plans[key]
            demand = points[key][:days]
            if (key[0] != target or key[1] is None or not entity["mapping"] or entity["blocked"]
                    or entity["stock"]["source_kind"] == "simulated" or key in unavailable
                    or len(demand) != days or not valid_units(plan["safety_stock"])):
                continue
            inbound = dict(confirmed[key])
            for day, qty in purchased[key].items():
                inbound[day] = inbound.get(day, 0) + qty
            sites[key[1]] = TransferSite(entity["stock"]["units"], demand, inbound, plan["safety_stock"])
        routes = [route for route in policy.transfers.routes if route.donor in sites and route.recipient in sites
                  and entities[(target, route.donor)]["as_of"] == entities[(target, route.recipient)]["as_of"]]
        if len(routes) < len(policy.transfers.routes):
            transfer_note = "Some routes lack exact mappings, matching dates, reserves or current simulation inputs."
        transfer_budget = None
        if acquisition_budget is not None:
            if any(cost is None for cost in spent.values()):
                routes = []
                transfer_note = "Purchase costs are incomplete. Transfer budget cannot be verified."
            else:
                transfer_budget = max(Decimal(0), acquisition_budget - sum(spent.values()))
        transfers = advise(sites, routes, budget=transfer_budget)
        for row in transfers:
            donor, recipient = (target, row["donor"]), (target, row["recipient"])
            dispatch[donor] += row["quantity"]
            day = row["transit_days"]
            arrivals[recipient][day] = arrivals[recipient].get(day, 0) + row["quantity"]
            prior = transfer_spend.get(recipient, 0)
            cost = row["transfer_cost"]
            transfer_spend[recipient] = prior + float(cost) if prior is not None and cost is not None else None
            row["arrival_date"] = day_string(entities[recipient]["as_of"] + day)
            for field in ("transfer_cost", "purchase_cost", "estimated_savings"):
                if row[field] is not None:
                    row[field] = str(row[field])

    rows = []
    for key, entity in entities.items():
        plan = plans[key]
        demand = points[key][:days]
        total = total_if_complete(demand, days)
        timeline, daily = [], []
        if not entity["blocked"] and key not in unavailable and total is not None:
            timeline, daily = daily_inventory(entity["stock"]["units"], demand, confirmed[key], purchased[key],
                                              arrivals[key], dispatch[key], entity["as_of"])
        missed = fsum(point.unmet for point in timeline) if daily else None
        fulfilled = fsum(point.fulfilled for point in timeline) if daily else None
        _, first, _ = stock_events(timeline)
        price = entity["selling_price"]
        discount_price = price * (1 - discount_pct / 100) if price is not None else None
        rows.append({**plan, "forecast_units": total, "planned_order": sum(purchased[key].values()) if daily else None,
                     "suggested_order": plan["suggested_units"] if policy.purchase_mode == "replenishment" else None,
                     "purchase_cost": float(spent[key]) if daily and spent[key] is not None else None,
                     "transfer_cost": transfer_spend.get(key, 0) if daily else None,
                     "holding_cost": fsum(point.ending for point in timeline) * costs.holding if daily and costs.holding is not None else None,
                     "shortage_cost": missed * costs.shortage if missed is not None and costs.shortage is not None else None,
                     "ending_inventory": timeline[-1].ending if daily else None, "missed_units": missed,
                     "fulfilled_units": fulfilled, "fill_rate": fulfilled / total if daily and total else None,
                     "first_unmet_day": first, "stockout_series": int(first is not None) if daily else None,
                     "potential_revenue": fulfilled * discount_price if daily and discount_price is not None else None,
                     "daily": daily, "simulation_note": entity["blocked"] or (plan["reason"] if not daily else entity["warning"])})
    return {"rows": rows, "metrics": summarize(rows), "budget": summary, "transfers": transfers,
            "transfer_note": transfer_note, "supplier_orders": offers_used}
