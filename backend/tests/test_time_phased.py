from datetime import date
from itertools import product

import pytest

from stockwise.inventory_risk import evaluate
from stockwise.inventory_timeline import simulate_inventory, snapshot_receipt, stock_events
from stockwise.replenishment import finalize, product_policy
from tests.test_inventory_snapshots import API as SNAPSHOTS, activate_sales, selection  # noqa: F401
from tests.test_ingestion import client, settings  # noqa: F401

COST = {"cents": 100, "source": "configured"}
AS_OF = date(2025, 1, 1).toordinal()


def policy(stock, forecast, lead, review, **settings):
    return product_policy({"units": stock}, forecast, [], lead, review, .95,
                          {"safety_stock": 0, **settings}, COST)


@pytest.mark.parametrize(("arrival", "buffer", "maximum", "need", "suggested", "missed", "ending"), [
    (8, 0, None, 20, 20, 0, 0),
    (15, 0, None, 90, 90, 0, 70),
    (8, 15, None, 35, 35, 0, 15),
    (8, 0, 10, 20, 10, 10, 0),
])
def test_mandatory_time_phased_scenarios(arrival, buffer, maximum, need, suggested, missed, ending):
    limits = {"max_order": maximum} if maximum is not None else {}
    row = policy(50, [10]*15, 5, 10, inbound_day=arrival, inbound_units=80, safety_stock=buffer, **limits)
    assert row["needed_units"] == need and row["suggested_units"] == suggested
    assert row["prearrival_shortfall"] == 0 and row["review_inbound"] == 80
    assert row["suggested_projection"] == {
        "review_unmet_units": missed, "ending_stock": ending, "safety_stock_deficit": 0,
    }
    assert row["purchase_feasibility"] == ("supplier_limited" if maximum is not None else "feasible")
    finalize([row], None)
    assert row["planned_projection"] == row["suggested_projection"]


@pytest.mark.parametrize(("arrival", "by_receipt", "in_review", "needed"), [
    (1, 3, 0, 2), (2, 3, 0, 2), (3, 0, 3, 2), (4, 0, 3, 3), (5, 0, 0, 5),
])
def test_inbound_boundaries(arrival, by_receipt, in_review, needed):
    row = policy(4, [2, 2, 3, 2], 2, 2, inbound_day=arrival, inbound_units=3)
    assert (row["eligible_inbound"], row["review_inbound"], row["needed_units"]) == (by_receipt, in_review, needed)


def test_existing_no_inbound_and_actual_allocations():
    row = policy(20, [10]*8, 3, 5, safety_stock=5, pack_size=12, minimum_order=42, order_units=48)
    assert (row["lead_time_demand"], row["review_demand"], row["prearrival_shortfall"],
            row["projected_before_receipt"], row["needed_units"], row["suggested_units"]) == (30, 50, 10, 0, 55, 60)
    finalize([row], None)
    assert row["planned_projection"] == {"review_unmet_units": 2, "ending_stock": 0, "safety_stock_deficit": 5}
    excluded = policy(50, [10]*15, 5, 10, inbound_day=8, inbound_units=80)
    finalize([excluded], 1999)
    assert excluded["planned_units"] == 19
    assert excluded["planned_projection"]["review_unmet_units"] == 1


@pytest.mark.parametrize(("stock", "forecast", "empty", "depletion", "unmet"), [
    (10, [10, 5], False, 1, 2), (0, [0, 5], True, None, 2), (0, [0, 0], True, None, None),
    (10, [10, None], False, 1, None), (None, [10, 5], None, None, None),
])
def test_depletion_and_unmet_day_are_consistent(stock, forecast, empty, depletion, unmet):
    plan = policy(stock, forecast, 1, 1)
    risk = evaluate({"units": stock, "reason": "fixture"}, forecast, [], AS_OF, 1, .95, 2)
    assert (plan["current_out_of_stock"], plan["first_depletion_day"], plan["first_unmet_day"]) == (empty, depletion, unmet)
    assert risk["current_out_of_stock"] == empty
    assert risk["first_depletion_date"] == (date.fromordinal(AS_OF + depletion).isoformat() if depletion else None)
    assert risk["first_unmet_date"] == (date.fromordinal(AS_OF + unmet).isoformat() if unmet else None)
    if depletion == 1:
        assert plan["prearrival_shortfall"] == 0


def test_confirmed_receipt_restores_service_without_recovering_lost_sales():
    days = simulate_inventory(0, [4, 3, 0], inbound_day=2, inbound_units=5)
    assert [(day.fulfilled, day.unmet, day.ending) for day in days] == [(0, 4, 0), (3, 0, 2), (0, 0, 2)]
    assert stock_events(days) == (None, 1, True)


@pytest.mark.parametrize(("quantity", "arrival", "message"), [
    (5, None, "no arrival"), (5, "2025-01-01", "overdue"), (5, "2024-12-31", "overdue"),
    (5, "2025-01-05", "outside"), (True, "2025-01-02", "invalid"), (5, "invalid", "invalid"),
])
def test_excluded_snapshot_inbound_has_reason(quantity, arrival, message):
    day, note = snapshot_receipt({"inbound_units": quantity, "arrival_date": arrival}, AS_OF, 3)
    assert day is None and message in note


def test_exhaustive_small_integer_requirements_are_minimal():
    for stock, forecast, arrival, inbound, buffer in product(
            range(3), product(range(3), repeat=3), (1, 2, 3, 4), range(3), range(3)):
        receipt = {"inbound_day": arrival, "inbound_units": inbound} if inbound else {}
        row = policy(stock, list(forecast), 1, 2, safety_stock=buffer, **receipt)
        needed = int(row["needed_units"])

        def independent(quantity):
            balance, review_missed = stock, 0
            for day, demand in enumerate(forecast, 1):
                balance += inbound if day == arrival else 0
                balance += quantity if day == 2 else 0
                review_missed += max(0, demand - balance) if day >= 2 else 0
                balance = max(0, balance - demand)
            return review_missed, balance

        missed, ending = independent(needed)
        assert missed == 0 and ending >= buffer
        if needed:
            missed, ending = independent(needed - 1)
            assert missed > 0 or ending < buffer


def test_snapshot_and_planner_override_in_api(client, monkeypatch):
    sales = activate_sales(client, "date,sku,store,units\n2025-01-01,A,N,10\n")
    version = sales["version"]
    snapshot = client.post(SNAPSHOTS, json={"version": version, "source": "manual", "rows": [
        {"product": "A", "store": "N", "units": 50, "inbound": 80, "arrival": "2025-01-09"},
    ]}).json()
    assert selection(client, version, snapshot["id"]).status_code == 200
    monkeypatch.setattr("stockwise.replenishment_api.forecast_evidence", lambda *args: ([10]*15, [], None, "fixture"))
    monkeypatch.setattr("stockwise.inventory_risk_api.forecast_evidence", lambda *args: ([10]*15, [], None, "fixture"))
    item = {"product": "A", "store": "N", "safety_stock": 0}
    body = {"version": version, "lead_days": 5, "review_days": 10, "service_level": .95, "items": [item]}
    row = client.post("/api/replenishment", json=body).json()["rows"][0]
    assert row["suggested_units"] == 20 and row["review_inbound"] == 80 and row["inbound_source"] == "manual"
    risk = client.post("/api/inventory-risk", json={"horizon": 14, "lead_days": 5}).json()["rows"][0]
    assert risk["first_depletion_date"] == "2025-01-06" and risk["first_unmet_date"] == "2025-01-07"
    assert risk["temporary_shortage"] is True
    override = {**item, "inbound_day": 6, "inbound_units": 100}
    row = client.post("/api/replenishment", json={**body, "items": [override]}).json()["rows"][0]
    assert row["suggested_units"] == 0 and row["review_inbound"] == 100 and row["inbound_source"] == "planner"
    assert "replaces" in row["inbound_note"]
