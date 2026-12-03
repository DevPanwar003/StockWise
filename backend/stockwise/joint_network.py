"""Bounded purchase and transfer MILP, checked against the scenario replay."""
from dataclasses import dataclass
from decimal import Decimal
import logging
from math import fsum, isfinite
from time import perf_counter

import numpy as np
from scipy.optimize import Bounds, LinearConstraint
from scipy.sparse import coo_matrix

from .inventory_timeline import valid_units
from .purchase_allocation import INTEGER_TOLERANCE, solve_milp
from .scenario_timeline import daily_inventory

logger = logging.getLogger(__name__)
MAX_STORES = 8
MAX_ACTIONS = 20
MAX_UNITS = 1_000_000
TOLERANCE = 1e-6


@dataclass(frozen=True)
class Site:
    stock: float
    demand: list
    confirmed: dict
    reserve: float
    as_of: int


class NetworkMatrix:
    def __init__(self):
        self.start, self.stop, self.cost, self.integer = [], [], [], []
        self.r, self.c, self.v, self.low, self.high = [], [], [], [], []

    def variable(self, upper, *, lower=0., cost=0., integer=False):
        index = len(self.stop)
        self.start.append(lower)
        self.stop.append(upper)
        self.cost.append(float(cost))
        self.integer.append(int(integer))
        return index

    def constrain(self, values, low=-np.inf, high=np.inf):
        self.r.extend([len(self.low)] * len(values))
        self.c.extend(values)
        self.v.extend(values.values())
        self.low.append(low)
        self.high.append(high)

    def solve(self):
        matrix = coo_matrix((self.v, (self.r, self.c)), shape=(len(self.low), len(self.stop))).tocsc()
        return solve_milp(np.asarray(self.cost), np.asarray(self.integer), Bounds(self.start, self.stop),
                          LinearConstraint(matrix, self.low, self.high))


def components(purchasing, transfer, holding, shortage, daily, target):
    demand = fsum(row["demand"] for row in daily)
    unmet = fsum(row["unmet"] for row in daily)
    fill = 1 - unmet / demand if demand else None
    balance = fsum(row["closing"] for row in daily)
    return {"purchasing": float(purchasing), "transfer": float(transfer),
            "holding": float(holding), "shortage": float(shortage), "total": float(purchasing + transfer + holding + shortage),
            "unmet": unmet, "fill_rate": fill, "ending_inventory": balance,
            "service_attained": fill >= target - TOLERANCE if fill is not None else None}


def optimize(sites, destination, offers, routes, *, budget, scale, carrying, penalty, target):
    started = perf_counter()

    def output(status, reason=None, **fields):
        return {"status": status, "reason": reason, "runtime_ms": round((perf_counter() - started) * 1000, 2), **fields}

    if not sites or destination not in sites or not offers or not routes:
        return output("insufficient_evidence", "Verified stock, supplier terms and configured transfers are required.")
    days = len(sites[destination].demand)
    if (not 2 <= len(sites) <= MAX_STORES or not 1 <= days <= 30 or len(offers) > MAX_ACTIONS
            or len(routes) > MAX_ACTIONS or not valid_units(target, 1) or not 1 <= scale <= 1000
            or any(value is None or not value.is_finite() or value < 0 for value in (budget, carrying, penalty))):
        return output("insufficient_evidence", "Evidence exceeds the modeled limits or has missing costs.")
    if (len({site.as_of for site in sites.values()}) != 1 or
            any(not valid_units(site.stock, MAX_UNITS) or not valid_units(site.reserve, MAX_UNITS)
                or len(site.demand) != days or not all(valid_units(qty, MAX_UNITS) for qty in site.demand)
                or any(type(day) is not int or day < 1 or not valid_units(qty, MAX_UNITS)
                       for day, qty in site.confirmed.items()) for site in sites.values())):
        return output("insufficient_evidence", "Same-date inventory and complete bounded forecasts are required.")
    if (len({offer.key for offer in offers}) != len(offers) or
            any(type(offer.pack) is not int or offer.pack <= 0 or not 1 <= offer.arrival <= days
                or not 1 <= offer.minimum_packs <= offer.maximum_packs or offer.maximum_packs * offer.pack > MAX_UNITS
                or type(offer.unit_price) is not int or offer.unit_price < 0 for offer in offers)):
        return output("insufficient_evidence", "Some supplier terms or arrivals cannot be modeled.")
    if (len({(r.donor, r.recipient) for r in routes}) != len(routes) or
            any(r.donor not in sites or r.recipient not in sites or r.donor == r.recipient
                or not 1 <= r.transit_days <= days or not 1 <= r.minimum <= r.capacity <= MAX_UNITS
                or r.transfer_unit_cost is None or not r.transfer_unit_cost.is_finite()
                or r.transfer_unit_cost < 0 for r in routes)):
        return output("insufficient_evidence", "Transfer routes need exact identities, within-horizon arrivals and explicit costs.")
    prices = [Decimal(x.unit_price) / scale for x in offers]
    if (any(not x.permits(x.manual or 0) for x in offers)
            or sum(price * (x.manual or 0) for price, x in zip(prices, offers)) > budget):
        return output("infeasible", "Existing manual commitments exceed supplier terms or the acquisition budget.")

    model = NetworkMatrix()
    acquisition, purchases, shipments = {}, [], []
    donor = {key: model.variable(1, integer=True) for key in sites}
    for offer, price in zip(offers, prices, strict=True):
        maximum = offer.maximum_packs if offer.manual is None else offer.manual // offer.pack
        fixed = 0 if offer.manual is None else maximum
        packs = model.variable(maximum, lower=fixed, cost=offer.pack * price, integer=True)
        used = model.variable(1, integer=True)
        model.constrain({packs: 1, used: -maximum}, high=0)
        model.constrain({packs: -1, used: offer.minimum_packs}, high=0)
        acquisition[packs] = float(offer.pack * price)
        purchases.append(packs)
    for route in routes:
        moved = model.variable(route.capacity, cost=route.transfer_unit_cost, integer=True)
        selected = model.variable(1, integer=True)
        model.constrain({moved: 1, selected: -route.capacity}, high=0)
        model.constrain({moved: -1, selected: route.minimum}, high=0)
        model.constrain({selected: 1, donor[route.donor]: -1}, high=0)
        model.constrain({selected: 1, donor[route.recipient]: 1}, high=1)
        acquisition[moved] = float(route.transfer_unit_cost)
        shipments.append(moved)
    model.constrain(acquisition, high=float(budget))
    unmet = {}
    total_demand = fsum(qty for site in sites.values() for qty in site.demand)
    for store, site in sites.items():
        outgoing = {idx: 1 for idx, route in zip(shipments, routes) if store == route.donor}
        model.constrain({**outgoing, donor[store]: site.reserve}, high=site.stock)
        stock_bound = site.stock + fsum(site.confirmed.values())
        stock_bound += sum(r.capacity for r in routes if r.recipient == store)
        if store == destination:
            stock_bound += sum(offer.pack * offer.maximum_packs for offer in offers)
        previous = None
        for day, demand in enumerate(site.demand, start=1):
            end = model.variable(stock_bound, cost=carrying)
            lost = model.variable(demand, cost=penalty)
            empty = model.variable(1, integer=True)
            unmet[lost] = 1
            model.constrain({end: 1, empty: stock_bound}, high=stock_bound)
            model.constrain({lost: 1, empty: -demand}, high=0)
            model.constrain({end: 1, donor[store]: -site.reserve}, low=0)
            model.constrain({lost: 1, donor[store]: demand}, high=demand)
            flow = {end: 1, lost: -1}
            rhs = site.confirmed.get(day, 0) - demand
            if previous is None:
                rhs += site.stock
                flow.update(outgoing)
            else:
                flow[previous] = -1
            flow.update({idx: -1 for idx, route in zip(shipments, routes)
                         if store == route.recipient and day == route.transit_days})
            if store == destination:
                flow.update({idx: -offer.pack for idx, offer in zip(purchases, offers) if day == offer.arrival})
            model.constrain(flow, low=rhs, high=rhs)
            previous = end
    model.constrain(unmet, high=(1 - target) * total_demand)

    try:
        result = model.solve()
    except (ValueError, RuntimeError, ArithmeticError):
        logger.exception("Joint network solver failed")
        return output("not_verified", "The solver did not return a verifiable result.")
    if result.status == 2:
        return output("infeasible", "No allocation satisfies the modeled budget, service and stock constraints.")
    if result.status not in (0, 1) or result.x is None:
        return output("timeout" if result.status == 1 else "not_verified", "No verified incumbent was returned.")
    if len(result.x) != len(model.stop) or not np.isfinite(result.x).all():
        return output("not_verified", "The solver output could not be validated.")
    raw = [result.x[i] for i in (*purchases, *shipments)]
    if any(abs(value - round(value)) > INTEGER_TOLERANCE for value in raw):
        return output("not_verified", "The solver output contains non-integral quantities.")
    counts = [int(round(result.x[i])) * offer.pack for i, offer in zip(purchases, offers)]
    moved = [int(round(result.x[i])) for i in shipments]
    if (any(not x.permits(qty) for x, qty in zip(offers, counts))
            or any(not 0 <= qty <= route.capacity or (qty and qty < route.minimum)
                   for route, qty in zip(routes, moved))):
        return output("not_verified", "The proposed quantities violate supplier or transfer constraints.")

    acquisitions = sum(price * qty for price, qty in zip(prices, counts))
    freight = sum(route.transfer_unit_cost * qty for route, qty in zip(routes, moved))
    outgoing_stores = {r.donor for r, qty in zip(routes, moved) if qty}
    incoming_stores = {r.recipient for r, qty in zip(routes, moved) if qty}
    if acquisitions + freight > budget or outgoing_stores & incoming_stores:
        return output("not_verified", "The proposed solution violates budget or transfer-role constraints.")

    daily = {}
    for store, site in sites.items():
        purchased, incoming = {}, {}
        outgoing = 0
        for route, qty in zip(routes, moved):
            if route.recipient == store and qty:
                incoming[route.transit_days] = incoming.get(route.transit_days, 0) + qty
            if route.donor == store:
                outgoing += qty
        if store == destination:
            for offer, qty in zip(offers, counts):
                if qty:
                    purchased[offer.arrival] = purchased.get(offer.arrival, 0) + qty
        _, rows = daily_inventory(site.stock, site.demand, site.confirmed, purchased, incoming, outgoing, site.as_of)
        if (not rows or (outgoing and (site.stock - outgoing < site.reserve - TOLERANCE or
                         any(row["unmet"] > TOLERANCE or row["closing"] < site.reserve - TOLERANCE for row in rows)))):
            return output("not_verified", "Replay could not preserve donor stock and reserves.")
        daily[store] = rows

    balances = [row for rows in daily.values() for row in rows]
    holding = carrying * Decimal(str(fsum(row["closing"] for row in balances)))
    shortage = penalty * Decimal(str(fsum(row["unmet"] for row in balances)))
    metrics = components(acquisitions, freight, holding, shortage, balances, target)
    metrics["ending_inventory"] = fsum(rows[-1]["closing"] for rows in daily.values())
    if metrics["service_attained"] is False:
        return output("not_verified", "Independent replay missed the service target.")
    certified = result.status == 0 and result.fun is not None and isfinite(result.fun) and abs(
        metrics["total"] - result.fun) <= max(TOLERANCE, abs(result.fun) * 1e-9)
    status = "optimal" if certified else "feasible_timeout" if result.status == 1 else "feasible"
    return output(status, metrics=metrics, daily=daily, remaining_budget=float(budget - acquisitions - freight),
                  orders=[{"supplier": x.supplier_name, "term_id": x.key, "quantity": qty,
                           "manual": x.manual is not None, "arrival_day": x.arrival}
                          for x, qty in zip(offers, counts) if qty],
                  transfers=[{"donor": x.donor, "recipient": x.recipient, "quantity": qty,
                              "arrival_day": x.transit_days} for x, qty in zip(routes, moved) if qty])
