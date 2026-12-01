from decimal import Decimal

import pytest

from stockwise.stock_review import StockThresholds, assess_stock
from tests.test_ingestion import client, settings  # noqa: F401
from tests.test_inventory_snapshots import activate_sales, selection
from tests.test_replenishment_export import inventory, trained  # noqa: F401

READY = {"status": "ready"}


def assess(observed, forecasts=(), *, quote=None, units=20, model=READY, stale=False):
    stock = {"units": units, "provenance": "unavailable" if stale else "observed",
             "source_age_days": 1 if stale else 0, "reason": "Snapshot is stale." if stale else None}
    return assess_stock(stock, observed, 10, 10, StockThresholds(dead_days=4, forecast_days=7),
                        forecasts, model, quote)


def test_confirmed_zero_streak_requires_every_trailing_observation():
    observed = {day: 0 for day in range(1, 11)}
    result = assess(observed, [0] * 7, quote=Decimal("2.25"))
    assert result["flags"] == ["dead_stock", "overstock"]
    assert result["excess_units"] == 20 and result["blocked_capital"] == 45
    assert result["days_coverage"] is None and result["coverage_status"] == "zero_rate"

    del observed[9]
    missing = assess(observed, model=None)
    assert missing["flags"] == [] and missing["zero_streak"] == 1 and missing["missing_days"] == 1
    assert missing["excess_units"] is None and missing["blocked_capital"] is None


def test_slow_movement_boundary_and_historical_coverage():
    observed = {day: int(day <= 2) for day in range(3, 11)}
    observed.update({2: 2})
    result = assess(observed, model=None)
    assert result["daily_units"] == pytest.approx(2 / 9)
    assert result["flags"] == ["dead_stock"]  # The more specific observed zero-sales streak takes precedence.
    observed[2] = 1
    observed[10] = 1
    result = assess(observed, model=None)
    assert result["flags"] == ["slow_moving"]
    assert result["days_coverage"] == 90 and result["coverage_basis"] == "observed_sales"
    exact = {day: int(day in (2, 10)) for day in range(2, 11) if day != 4}
    assert assess(exact)["daily_units"] == .25 and assess(exact)["flags"] == ["slow_moving"]
    del exact[3]
    assert assess(exact)["flags"] == []


def test_forecast_boundary_partial_evidence_and_missing_purchase_cost():
    observed = {day: 2 for day in range(1, 11)}
    exact = assess(observed, [2] * 7, units=14)
    assert exact["flags"] == [] and exact["excess_units"] == 0 and exact["days_coverage"] == 7
    excess = assess(observed, [2] * 7)
    assert excess["flags"] == ["overstock"] and excess["excess_units"] == 6
    assert excess["blocked_capital"] is None and any("purchase unit cost" in note for note in excess["notes"])
    assert assess(observed, [2] * 7, quote=Decimal(0))["blocked_capital"] == 0
    assert assess(observed, [2] * 6 + [None])["excess_units"] is None
    assert assess(observed, [2] * 7, stale=True)["excess_units"] is None
    assert assess(observed, [2] * 7, stale=True)["stale_stock"] is True


def test_stock_review_exact_scope_and_stale_inventory(client):
    csv = ("date,sku,store,units,inventory,category,price\n"
           "2025-01-01,A,N,1,50,Food,2\n2025-01-02,A,N,1,,Home,4\n2025-01-02,A,S,0,20,Food,9\n")
    dataset = activate_sales(client, csv)
    base = {"version": dataset["version"], "product": "A", "store": "N", "category": "Food"}
    answer = client.post("/api/insights/stock-review", json=base)
    assert answer.status_code == 200, answer.text
    result = answer.json()
    assert result["total_series"] == 1
    row = result["rows"][0]
    assert row["store"] == "N" and row["stale_stock"]
    assert row["observed_units"] == 2  # A shared stock balance uses all categories' demand.
    assert row["blocked_capital"] is None
    assert client.post("/api/insights/stock-review", json={**base, "store": "n"}).json()["rows"] == []


def test_stock_review_uses_active_snapshot_and_verified_forecast_without_changing_plan(client, trained):
    from tests.test_replenishment_export import calculate, export

    body, previous, forecast = trained
    assert client.post("/api/forecasts/save", json=forecast).status_code == 200
    snapshot = inventory(client, body["version"], 200)
    assert selection(client, body["version"], snapshot, expected=previous).status_code == 200
    body = {**body, "items": [{**body["items"][0], "order_units": 10}]}
    plan = calculate(client, body)
    response = client.post("/api/insights/stock-review", json={
        "version": body["version"], "product": "A", "store": "N", "thresholds": {"forecast_days": 7},
        "costs": [{"product": "A", "store": "N", "unit_cost": "2.00"}],
    })
    assert response.status_code == 200, response.text
    row = response.json()["rows"][0]
    assert row["forecast"]["source"] == "forecast_studio"
    assert row["stock"]["units"] == 200 and row["forecast_units"] == 91
    assert row["excess_units"] == 109 and row["blocked_capital"] == 218
    assert row["days_coverage"] == pytest.approx(200 / 13)
    assert calculate(client, body)["evidence"]["id"] == plan["evidence"]["id"]
    assert export(client, body, plan).status_code == 200
