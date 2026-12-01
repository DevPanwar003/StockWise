from itertools import product
from random import Random
from types import SimpleNamespace

import pytest

from stockwise.purchase_allocation import Lot, allocate
from stockwise.replenishment import finalize, money_cents, product_policy, project_order


def item(need, cents=100, *, source="configured", product_id="A", forecast=None, stock=0, lead=1, **settings):
    row = product_policy({"units": stock}, forecast or [0, need], [], lead,
                         len(forecast or [0, need]) - lead, .95, {"safety_stock": 0, **settings},
                         {"cents": cents, "source": source})
    return {**row, "product": product_id, "store": "North"}


@pytest.mark.parametrize(("manual", "expected", "spent"), [
    (None, [6, 4, 0], 1000), (0, [0, 4, 5], 900), (2, [2, 4, 4], 1000), (9, [9, 1, 0], 1000),
])
def test_manual_commitments_reserve_or_release_budget(manual, expected, spent):
    rows = [item(6, product_id="A", **({"order_units": manual} if manual is not None else {})),
            item(4, product_id="B"), item(5, product_id="C")]
    rows[0]["priority"], rows[1]["priority"] = 100, 90
    summary = finalize(rows, 1000)
    assert [row["planned_units"] for row in rows] == expected
    assert summary["known_cost_cents"] == spent and summary["export_ready"]
    assert summary["budget_remaining_cents"] == 1000 - spent
    assert rows[0]["manual_units"] == manual
    assert rows[0]["automatic_units"] == (6 if manual is None else 0)


@pytest.mark.parametrize(("budget", "expected"), [(60_000, 60), (20_000, 0), (0, 0)])
def test_conditional_minimum_and_partial_lots(budget, expected):
    row = item(100, 1000, pack_size=12, minimum_order=24)
    summary = finalize([row], budget)
    assert row["suggested_units"] == 108 and row["automatic_units"] == expected
    assert summary["known_cost_cents"] == expected * 1000
    assert row["plan_status"] == ("Partial budget allocation" if expected else "Minimum lot exceeds available budget")


def test_pack_boundary_and_large_supplier_cap():
    assert item(12.000000000000002, pack_size=12)["suggested_units"] == 12
    assert item(12.00001, pack_size=12)["suggested_units"] == 24
    assert item(1_000_001, max_order=50_000)["suggested_units"] == 50_000
    assert item(1_000_001)["suggested_units"] == 1_000_000
    row = item(100, 1000, max_order=35, pack_size=12)
    finalize([row], 60_000)
    assert row["automatic_units"] == 24


def test_exact_minor_units_and_legitimate_free_orders():
    paid, free = item(1000, money_cents("0.10")), item(5, 0, product_id="B")
    result = finalize([paid, free], money_cents("100.00"))
    assert [paid["planned_units"], free["planned_units"]] == [1000, 5]
    assert result["known_cost_cents"] == 10000 and result["budget_remaining_cents"] == 0
    free = item(5, 0)
    assert finalize([free], 0)["export_ready"] and free["planned_units"] == 5


@pytest.mark.parametrize("bad", [None, -1, float("nan"), float("inf"), True, 100_000_001])
def test_invalid_or_unknown_cost_blocks_positive_commitment(bad):
    manual, other = item(6, bad, order_units=6), item(4, product_id="B")
    summary = finalize([manual, other], 500)
    assert manual["planned_units"] == 6 and manual["planned_cost_cents"] is None
    assert other["automatic_units"] == 0
    assert summary["budget_basis"] == "unverified" and not summary["export_ready"]


def test_overbudget_commitment_and_mixed_costs():
    manual, other = item(6, order_units=6), item(4, product_id="B")
    oversized = finalize([manual, other], 500)
    assert manual["planned_units"] == 6 and other["planned_units"] == 0
    assert oversized["over_budget"] and not oversized["export_ready"]
    manual, proxy = item(6, order_units=3), item(4, 50, source="selling_price_proxy", product_id="B")
    mixed = finalize([manual, proxy], 500)
    assert mixed["quoted_cost_cents"] == 300 and mixed["proxy_cost_cents"] == 200
    assert mixed["budget_basis"] == "estimated" and mixed["export_ready"]


def test_partial_early_stockout_cannot_be_recovered_by_late_receipts():
    row = item(0, stock=50, lead=5, forecast=[10] * 15, inbound_day=8, inbound_units=80)
    assert row["suggested_units"] == 20
    finalize([row], 1000)
    assert row["planned_units"] == 10 and row["planned_projection"]["review_unmet_units"] == 10


@pytest.mark.parametrize(("mode", "status", "expected"), [
    ("timeout", "feasible", {0: 2}), ("fractional", "not_solved", {}),
    ("overbudget", "not_solved", {}), ("infeasible", "not_solved", {}), ("missing", "not_solved", {}),
])
def test_solver_incumbent_must_pass_independent_verification(monkeypatch, mode, status, expected):
    result = {
        "timeout": (1, [2., 1., 4.]), "fractional": (1, [2.5, 1., 5.]),
        "overbudget": (0, [3., 1., 6.]), "infeasible": (2, [2., 1., 4.]), "missing": (1, None),
    }[mode]
    monkeypatch.setattr("stockwise.purchase_allocation.milp",
                        lambda *_a, **_k: SimpleNamespace(status=result[0], x=result[1]))
    assert allocate([Lot(0, 1, 1, 3, 100, 3, 0, 1)], 200) == (expected, status)


@pytest.mark.parametrize("seed", range(14))
def test_milp_matches_brute_force_using_dated_inventory_outcomes(seed):
    rng = Random(seed)
    rows, choices = [], []
    for i in range(3):
        pack = rng.randint(1, 3)
        maximum = pack * rng.randint(2, 4)
        minimum = rng.randint(1, maximum)
        cost = rng.choice([0, 1, 3, 8, None])
        forecast = [rng.randint(0, 6) for _ in range(5)]
        row = item(0, cost, product_id=str(i), forecast=forecast, stock=rng.randint(0, 10),
                   inbound_units=rng.randint(1, 7), inbound_day=rng.randint(1, 5),
                   pack_size=pack, minimum_order=minimum, max_order=maximum, safety_stock=rng.randint(0, 4))
        rows.append(row)
        choices.append([0] + [qty for qty in range(pack, (row["suggested_units"] or 0) + 1, pack)
                               if qty >= minimum and cost is not None])
    if seed % 4 == 0:
        fixed = choices[0][-1]
        choices[0] = [fixed]
        rows[0]["settings"]["order_units"] = fixed
    budget = (choices[0][0] * (rows[0]["cost"]["cents"] or 0) if seed % 4 == 0 else 0) + rng.randint(0, 38)
    baseline = [project_order(row["_projection"], 0) for row in rows]

    def evaluate(quantities):
        spent = sum(q * (row["cost"]["cents"] or 0) for q, row in zip(quantities, rows))
        loss = 0.
        for row, before, q in zip(rows, baseline, quantities):
            after = project_order(row["_projection"], q)
            loss += (1 + row["priority"] / 100) * (2 * after["review_unmet_units"] + after["safety_stock_deficit"])
            assert before["review_unmet_units"] >= after["review_unmet_units"]
        return loss, spent

    expected = min(evaluate(q) for q in product(*choices) if evaluate(q)[1] <= budget)
    # Keep independent simulation evidence after finalize removes private projections.
    evidence = [row.copy() for row in rows]
    summary = finalize(rows, budget)
    actual = [row["planned_units"] for row in rows]
    assert summary["optimization"] == "optimal"
    assert all(q in allowed for q, allowed in zip(actual, choices))
    assert summary["known_cost_cents"] <= budget
    rows = evidence
    assert evaluate(actual) == pytest.approx(expected)


def test_cost_timeout_keeps_verified_primary_and_scope_is_bounded(monkeypatch):
    lots = [Lot(0, 1, 1, 1, 3, 1, 0, 1), Lot(1, 1, 1, 1, 2, 1, 0, 1)]
    replies = iter([
        SimpleNamespace(status=0, x=[1., 1., 2., 0., 0., 0.], fun=-2.),
        SimpleNamespace(status=1, x=[0., 0., 0., 1., 1., 2.], fun=2.),
    ])
    monkeypatch.setattr("stockwise.purchase_allocation.milp", lambda *_a, **_k: next(replies))
    assert allocate(lots, 3) == ({0: 1}, "feasible")
    assert allocate(lots * 51, 3) == ({}, "not_solved")


def test_equal_outcomes_are_deterministic_and_cheapest():
    lots = [Lot(0, 1, 1, 1, 3, 1, 0, 1), Lot(1, 1, 1, 1, 2, 1, 0, 1),
            Lot(2, 1, 1, 1, 2, 1, 0, 1)]
    initial = allocate(lots, 3)
    assert initial in [({1: 1}, "optimal"), ({2: 1}, "optimal")]
    assert all(allocate(lots, 3) == initial for _ in range(3))
