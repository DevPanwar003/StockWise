"""Time-phased, lexicographic supplier pack allocation for one stock series."""
from dataclasses import dataclass
from math import fsum
import logging

import numpy as np
from scipy.optimize import Bounds, LinearConstraint

from .inventory_timeline import simulate_inventory, valid_units
from .purchase_allocation import INTEGER_TOLERANCE, OBJECTIVE_TOLERANCE, solve_milp

logger = logging.getLogger(__name__)
MAX_SUPPLIERS = 20


@dataclass(frozen=True)
class Offer:
    key: str
    pack: int
    minimum_packs: int
    maximum_packs: int
    unit_price: int
    arrival: int
    manual: int | None = None
    supplier_name: str | None = None

    def permits(self, units):
        return (type(units) is int and 0 <= units <= self.maximum_packs * self.pack
                and units % self.pack == 0 and (not units or units >= self.minimum_packs * self.pack)
                and (self.manual is None or units == self.manual))


def replay(stock, demand, inbound, offers, quantities):
    receipts = dict(inbound)
    for offer, units in zip(offers, quantities, strict=True):
        if units:
            receipts[offer.arrival] = receipts.get(offer.arrival, 0) + units
    return simulate_inventory(stock, demand, receipts=receipts)


def outcome(timeline):
    return fsum(day.unmet for day in timeline)


def allocate_suppliers(stock, demand, inbound, offers, budget, reserve=0):
    """Maximize filled demand, then minimize quote spend and purchased units."""
    if (not 1 <= len(demand) <= 30 or not 1 <= len(offers) <= MAX_SUPPLIERS
            or not valid_units(stock) or not valid_units(reserve) or type(budget) is not int or budget < 0
            or not all(valid_units(value) for value in demand)
            or not all(type(day) is int and day >= 1 and valid_units(qty) for day, qty in inbound.items())
            or len({x.key for x in offers}) != len(offers)
            or any(type(x.pack) is not int or x.pack <= 0 or type(x.arrival) is not int or x.arrival <= 0
                   or type(x.minimum_packs) is not int or not 1 <= x.minimum_packs <= x.maximum_packs
                   or type(x.maximum_packs) is not int or type(x.unit_price) is not int or x.unit_price < 0 for x in offers)):
        return None, "unavailable"
    manual = [offer.manual or 0 for offer in offers]
    if any(not offer.permits(qty) or (qty and offer.arrival > len(demand)) for offer, qty in zip(offers, manual)):
        return None, "manual_infeasible"
    manual_cost = sum(offer.unit_price * qty for offer, qty in zip(offers, manual))
    if manual_cost > budget:
        return None, "manual_infeasible"
    manual_timeline = replay(stock, demand, inbound, offers, manual)
    if len(manual_timeline) != len(demand):
        return None, "unavailable"
    end_cap = max(reserve, manual_timeline[-1].ending)
    n, days = len(offers), len(demand)
    columns = 2 * n + days
    lower, upper = np.zeros(columns), np.ones(columns)
    upper[2*n:] = demand
    binary_integer = np.r_[np.ones(2*n, dtype=int), np.zeros(days, dtype=int)]
    cost, quantities, service = np.zeros(columns), np.zeros(columns), np.zeros(columns)
    service[2*n:] = 1
    matrix = np.zeros((2*n + days + 2, columns))
    limits = np.zeros(len(matrix))
    for i, offer in enumerate(offers):
        available_packs = offer.maximum_packs if 1 <= offer.arrival <= days else 0
        if offer.manual is not None:
            available_packs = lower[2*i] = offer.manual // offer.pack
        upper[2*i] = available_packs
        matrix[2*i, 2*i:2*i+2] = [1, -available_packs]
        matrix[2*i+1, 2*i:2*i+2] = [-1, offer.minimum_packs]
        quantities[2*i] = offer.pack
        cost[2*i] = offer.pack * offer.unit_price
    current = stock
    for day in range(1, days + 1):
        current += inbound.get(day, 0)
        idx = 2*n + day - 1
        limits[idx] = current
        matrix[idx, 2*n:idx+1] = 1
        for i, offer in enumerate(offers):
            if offer.arrival <= day:
                matrix[idx, 2*i] = -offer.pack
    matrix[-2], limits[-2] = cost, budget
    matrix[-1] = -matrix[-3]
    limits[-1] = end_cap - current
    constraints = LinearConstraint(matrix, -np.inf, limits)
    bounds = Bounds(lower, upper)

    def verify(response):
        if response.status not in (0, 1) or response.x is None or len(response.x) != columns:
            return None
        if not np.isfinite(response.x).all():
            return None
        counts = []
        for i, offer in enumerate(offers):
            packs, active = response.x[2*i:2*i+2]
            rounded = round(packs)
            units = int(rounded * offer.pack)
            if (abs(packs - rounded) > INTEGER_TOLERANCE or abs(active - int(units > 0)) > INTEGER_TOLERANCE
                    or not offer.permits(units) or (units and offer.manual is None and not 1 <= offer.arrival <= days)):
                return None
            counts.append(units)
        spend = sum(units * offer.unit_price for units, offer in zip(counts, offers))
        timeline = replay(stock, demand, inbound, offers, counts)
        if (spend > budget or len(timeline) != days or timeline[-1].ending > end_cap + OBJECTIVE_TOLERANCE
                or outcome(timeline) > outcome(manual_timeline) + OBJECTIVE_TOLERANCE):
            return None
        return counts, spend, fsum(day.fulfilled for day in timeline)

    try:
        primary = solve_milp(-service, binary_integer, bounds, constraints)
        best = verify(primary)
        if best is None:
            return None, {1: "timeout", 2: "infeasible"}.get(primary.status, "not_verified")
        if primary.status == 1:
            return best[0], "feasible_timeout"
        if not abs(best[2] + primary.fun) <= OBJECTIVE_TOLERANCE:
            return best[0], "feasible"
        fixed_service = LinearConstraint(service, best[2] - OBJECTIVE_TOLERANCE, np.inf)
        secondary = solve_milp(cost, binary_integer, bounds, [constraints, fixed_service])
        cheaper = verify(secondary)
        if (cheaper is None or cheaper[2] < best[2] - OBJECTIVE_TOLERANCE or cheaper[1] > best[1]
                or secondary.status != 0 or not abs(cheaper[1] - secondary.fun) < .5):
            return best[0], "feasible_timeout" if secondary.status == 1 else "feasible"
        fixed_cost = LinearConstraint(cost, -np.inf, cheaper[1])
        tertiary = solve_milp(quantities, binary_integer, bounds, [constraints, fixed_service, fixed_cost])
        trimmed = verify(tertiary)
        if (trimmed is None or trimmed[2] < best[2] - OBJECTIVE_TOLERANCE or trimmed[1] != cheaper[1]
                or sum(trimmed[0]) > sum(cheaper[0]) or tertiary.status != 0
                or not abs(sum(trimmed[0]) - tertiary.fun) < .5):
            return cheaper[0], "feasible_timeout" if tertiary.status == 1 else "feasible"
        return trimmed[0], "optimal"
    except (ValueError, RuntimeError, ArithmeticError):
        logger.exception("Multi-supplier purchase allocation could not be verified")
        return None, "not_verified"
