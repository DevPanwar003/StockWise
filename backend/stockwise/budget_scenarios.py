"""Read-only budget comparisons over the same planning evidence and constraints."""
from math import fsum

from .inventory_timeline import simulate_inventory
from .replenishment import finalize

MAX_BUDGET_CENTS = 100_000_000_000
STRESS_MULTIPLIERS = (.8, 1., 1.2)


def summarize_paths(rows, orders, multiplier):
    demand, unmet, excess, value = [], [], [], []
    stockout_days = 0
    for row, order in zip(rows, orders, strict=True):
        projection = row["_projection"]
        if projection is None:
            return None
        stock, forecast, lead, receipts, buffer = projection
        path = simulate_inventory(stock, [day * multiplier for day in forecast],
                                  receipts=receipts, order_day=lead + 1, order=order)
        if len(path) != len(forecast):
            return None
        demand.extend(day.fulfilled + day.unmet for day in path)
        unmet.extend(day.unmet for day in path)
        stockout_days += sum(day.unmet > 0 for day in path)
        excess.append(max(0., path[-1].ending - buffer) if buffer is not None else None)
        unit_cost = row["cost"]["cents"]
        value.append((fsum(day.ending for day in path) / len(path)) * unit_cost
                     if unit_cost is not None else None)
    total = fsum(demand)
    missing = fsum(unmet)
    return {"fill_rate": 1 - missing / total if total else None, "unmet_units": missing,
            "stockout_series_days": stockout_days,
            "ending_excess_units": fsum(excess) if all(x is not None for x in excess) else None,
            "average_stock_value_cents": fsum(value) if all(x is not None for x in value) else None}


def compare_budgets(rows, current, custom, target):
    points = [
        ("current", current),
        ("plus_25", min(MAX_BUDGET_CENTS, current * 125 // 100)),
        ("plus_50", min(MAX_BUDGET_CENTS, current * 150 // 100)),
    ]
    if custom is not None:
        points.append(("custom", custom))

    # The no-budget plan uses the same replenishment policy and constraints and
    # supplies one additional spending bound. It is not a service optimizer.
    solver_cache = {}

    def allocate(budget):
        if budget not in solver_cache:
            copies = [dict(row) for row in rows]
            solver_cache[budget] = finalize(copies, budget), copies
        return solver_cache[budget]

    ceiling, _ = allocate(None)
    if ceiling["export_ready"] and not ceiling["unpriced_orders"]:
        upper = ceiling["known_cost_cents"]
        if current < upper <= MAX_BUDGET_CENTS and upper not in {cap for _, cap in points}:
            points.append(("policy_bound", upper))

    scenarios = []
    for label, budget in points:
        summary, allocated = allocate(budget)
        orders = [row["planned_units"] for row in allocated]
        incomplete = not rows or any(row["purchase_feasibility"] == "needs_input"
                                    or (row["suggested_units"] and row["cost"]["cents"] is None)
                                    for row in rows)
        valid = summary["export_ready"] and not incomplete
        paths = [summarize_paths(rows, orders, factor) for factor in STRESS_MULTIPLIERS] if valid else [None] * 3
        central = paths[1]
        scenarios.append({"id": label, "budget_cents": budget, "outcome": central,
                          "purchase_cost_cents": summary["known_cost_cents"] if central is not None else None,
                          "lower_demand_fill": paths[0]["fill_rate"] if paths[0] else None,
                          "higher_demand_fill": paths[2]["fill_rate"] if paths[2] else None,
                          "allocation_status": "incomplete_evidence" if incomplete else summary["optimization"]})

    requirements = []
    for level in sorted({.8, .9, .95, .99, target}):
        qualified = [row for row in scenarios if row["outcome"] and row["outcome"]["fill_rate"] is not None
                     and row["outcome"]["fill_rate"] + 1e-12 >= level]
        best = min(qualified, key=lambda row: (row["budget_cents"], row["purchase_cost_cents"]), default=None)
        requirements.append({"target": level, "budget_cents": best["budget_cents"] if best else None,
                             "purchase_cost_cents": best["purchase_cost_cents"] if best else None})
    return {"scenarios": scenarios, "requirements": requirements,
            "uses_simulated_stock": any(row.get("stock", {}).get("source_kind") == "simulated" for row in rows),
            "uses_estimated_stock": any(row.get("stock", {}).get("provenance") == "estimated" for row in rows),
            "uses_estimated_costs": any(row["cost"].get("source") == "selling_price_proxy" for row in rows)}
