"""Bounded, outcome-based allocation of automatic purchase packs."""
import logging
import math
from dataclasses import dataclass

import numpy as np
from scipy.optimize import Bounds, LinearConstraint, milp

logger = logging.getLogger(__name__)
MAX_SERIES = 100
TIME_LIMIT = 2.5  # Per solve, with at most two solves.
OBJECTIVE_TOLERANCE = 1e-6
INTEGER_TOLERANCE = 1e-6


@dataclass(frozen=True)
class Lot:
    index: int
    pack: int
    minimum: int
    maximum: int
    cents: int
    unmet: float
    deficit: float
    weight: float

    def benefit(self, packs: int) -> float:
        units = packs * self.pack
        return self.weight * (2 * min(self.unmet, units) + min(self.deficit, max(0, units - self.unmet)))


def verified_counts(solution, lots: list[Lot], budget: int) -> list[int] | None:
    if solution is None or len(solution) != 3 * len(lots) or not np.isfinite(solution).all():
        return None
    counts = []
    for i, lot in enumerate(lots):
        raw, active = solution[3*i:3*i+2]
        count = round(raw)
        if (abs(raw - count) > INTEGER_TOLERANCE or abs(active - int(count > 0)) > INTEGER_TOLERANCE
                or count < 0 or count > lot.maximum or 0 < count < lot.minimum):
            return None
        counts.append(count)
    if sum(lot.cents * count for lot, count in zip(lots, counts)) > budget:
        return None
    return counts


def solve_milp(cost, integrality, bounds, constraints):
    return milp(cost, integrality=integrality, bounds=bounds, constraints=constraints,
                options={"time_limit": TIME_LIMIT, "mip_rel_gap": 0.})


def allocate(lots: list[Lot], budget: int) -> tuple[dict[int, int], str]:
    if not lots:
        return {}, "optimal"
    if len(lots) > MAX_SERIES:
        return {}, "not_solved"
    n = 3 * len(lots)
    matrix = np.zeros((5 * len(lots) + 1, n))
    upper = np.zeros(len(matrix))
    lower = np.full(len(matrix), -np.inf)
    limits = np.empty(n)
    integrality = np.tile([1, 1, 0], len(lots))
    objective = np.tile([0., 0., 1.], len(lots))
    for i, lot in enumerate(lots):
        # x = integer packs, y = order active, b = weighted inventory benefit.
        j, k = 5 * i, 3 * i
        limits[k:k+3] = [lot.maximum, 1, lot.benefit(lot.maximum)]
        matrix[j:j+5, k:k+3] = [
            [1, -lot.maximum, 0], [-1, lot.minimum, 0],
            [-2 * lot.pack * lot.weight, 0, 1], [-lot.pack * lot.weight, 0, 1], [0, 0, 1],
        ]
        # Avoid huge RHS when the baseline shortage exceeds any feasible purchase.
        upper[j+3] = lot.weight * min(lot.unmet, lot.maximum * lot.pack)
        upper[j+4] = lot.benefit(lot.maximum)
        matrix[-1, k] = lot.cents
    upper[-1] = budget
    bounds = Bounds(0, limits)

    def outcome(counts):
        return math.fsum(lot.benefit(count) for lot, count in zip(lots, counts))

    try:
        constraints = LinearConstraint(matrix, lower, upper)
        primary = solve_milp(-objective, integrality, bounds, constraints)
        counts = verified_counts(primary.x, lots, budget) if primary.status in (0, 1) else None
        if counts is None:
            return {}, "not_solved"
        state = "feasible"
        if primary.status == 0:
            target = outcome(counts)
            certified = abs(target + primary.fun) <= OBJECTIVE_TOLERANCE
            if certified and not matrix[-1].any():
                state = "optimal"
            elif certified:
                cost = matrix[-1]
                secondary = solve_milp(cost, integrality, bounds,
                                       [constraints, LinearConstraint(objective, target - OBJECTIVE_TOLERANCE, np.inf)])
                # Keep the verified primary result when the cost solve times out.
                alternate = verified_counts(secondary.x, lots, budget) if secondary.status == 0 else None
                if (alternate is not None and outcome(alternate) >= target - OBJECTIVE_TOLERANCE
                        and np.dot(cost[::3], alternate) <= np.dot(cost[::3], counts)):
                    counts = alternate
                    if abs(np.dot(cost[::3], counts) - secondary.fun) < .5:
                        state = "optimal"
    except (ValueError, RuntimeError, ArithmeticError):
        logger.exception("Purchase allocation solver could not verify a result")
        return {}, "not_solved"
    return {lot.index: lot.pack * count for lot, count in zip(lots, counts) if count}, state
