"""Integrated release regression with synthetic sales, training, and dated stock."""
import csv
from datetime import date, timedelta
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest

from stockwise.replenishment import product_policy
from tests.isolation import PREFIX, migrate_test_database
from tests.test_ingestion import client  # noqa: F401
from tests.test_inventory_snapshots import activate_sales, selection


def test_dated_receipt_budget_and_stale_export_with_trained_forecast(client):
    first = date(2025, 1, 1)
    days = 35
    data = activate_sales(client, "date,sku,store,units\n" + "".join(
        f"{first + timedelta(days=i)},R-TEST,North,10\n" for i in range(days)))
    key = {"product": "R-TEST", "store": "North"}
    version = data["version"]
    run = client.post("/api/models/runs", json={"version": version, **key})
    assert run.status_code == 202
    run_id = run.json()["id"]
    assert client.post(f"/api/models/runs/{run_id}/selection", json={"model": "naive"}).status_code == 200
    forecast = client.post("/api/forecasts", json={"version": version, **key, "run_id": run_id,
                                                  "model": "naive", "horizon": 7})
    assert forecast.status_code == 200
    assert [point["forecast"] for point in forecast.json()["points"]] == [10.] * 7

    def stock(units, expected=None):
        snap = client.post("/api/inventory-snapshots", json={
            "version": version, "source": "manual",
            "rows": [{**key, "units": units, "inbound": 80, "arrival": (first + timedelta(days=42)).isoformat()}],
        })
        assert snap.status_code == 201, snap.text
        snapshot = snap.json()["id"]
        assert selection(client, version, snapshot, expected).status_code == 200
        return snapshot

    snapshot = stock(50)
    inputs = {"version": version, "selection": {"kind": "pair", **key}, "lead_days": 5,
              "review_days": 10, "service_level": .95, "budget": "10.00"}
    response = client.post("/api/replenishment", json={**inputs, "items": [{**key, "unit_cost": "1.00"}]})
    assert response.status_code == 200
    assert response.json()["rows"][0]["protection_calibration"]["method"] == "unavailable"
    inputs["items"] = [{**key, "safety_stock": 0, "unit_cost": "1.00", "pack_size": 5, "minimum_order": 10}]

    def plan():
        response = client.post("/api/replenishment", json=inputs)
        assert response.status_code == 200, response.text
        return response.json()

    def export(receipt):
        return client.post("/api/replenishment/export", json={"inputs": inputs, "evidence": receipt})

    result = plan()
    row = result["rows"][0]
    assert (row["lead_time_demand"], row["review_demand"], row["safety_stock"]) == (50, 100, 0)
    assert (row["review_inbound"], row["needed_units"], row["suggested_units"], row["planned_units"]) == (80, 20, 20, 10)
    assert row["planned_projection"] == {"review_unmet_units": 10, "ending_stock": 0, "safety_stock_deficit": 0}
    assert result["summary"]["known_cost_cents"] == 1000
    exported = export(result["evidence"])
    assert exported.status_code == 200
    csv_row = next(csv.DictReader(StringIO(exported.text)))
    assert csv_row["order_units"] == "10" and csv_row["planned_review_unmet_units"] == "10"
    stock(55, snapshot)
    stale = export(result["evidence"])
    assert stale.status_code == 409 and stale.json()["detail"]["code"] == "inventory_changed"
    new = plan()
    assert new["rows"][0]["planned_projection"]["review_unmet_units"] == 5
    assert export(new["evidence"]).status_code == 200


def test_historical_arithmetic_with_labelled_synthetic_demand_and_manual_buffer():
    row = product_policy({"units": 24}, [50.] * 14 + [1516.1482 / 30] * 30, [], 14, 30,
                         .95, {"safety_stock": 87.6704}, {"cents": 4500, "source": "selling_price_proxy"})
    assert row["projected_before_receipt"] == 0
    assert row["needed_units"] == pytest.approx(1603.8186)
    assert row["suggested_units"] == 1604
    assert row["estimated_suggested_cost_cents"] == 7_218_000


def test_distinct_real_forecasts_and_corrupt_series_isolation(client, monkeypatch):
    first = date(2025, 1, 1)
    data = activate_sales(client, "date,sku,store,units,inventory\n" + "".join(
        f"{first + timedelta(days=i)},{product},{store},{daily},20\n"
        for i in range(35) for product, store, daily in (("00123", "N|W", 4), ("123", "S W", 9))))
    version = data["version"]
    first_key = {"product": "00123", "store": "N|W"}
    second_key = {"product": "123", "store": "S W"}
    for key in (first_key, second_key):
        run = client.post("/api/models/runs", json={"version": version, **key})
        assert run.status_code == 202
        assert client.post(f'/api/models/runs/{run.json()["id"]}/selection', json={"model": "naive"}).status_code == 200
    base = {"version": version, "service_level": .95, "review_days": 2}
    first_item = {**first_key, "safety_stock": 0, "pack_size": 2, "unit_cost": "1.00", "order_units": 2}
    second_item = {**second_key, "safety_stock": 0, "pack_size": 5, "unit_cost": "2.00"}
    for key, item, lead, demand, planned in ((first_key, first_item, 1, 4, 2), (second_key, second_item, 2, 18, 20)):
        result = client.post("/api/replenishment", json={**base, "lead_days": lead,
                             "selection": {"kind": "pair", **key}, "items": [item]})
        assert result.status_code == 200, result.text
        row, = result.json()["rows"]
        assert (row["product"], row["store"], row["lead_time_demand"], row["planned_units"]) == (
            key["product"], key["store"], demand, planned)

    from stockwise.replenishment_api import forecast_evidence

    def corrupted(*args):
        if args[1] == (first_key["product"], first_key["store"]):
            return [4, 4, float("inf"), float("nan")], [], None, "Malformed synthetic test evidence"
        return forecast_evidence(*args)

    monkeypatch.setattr("stockwise.replenishment_api.forecast_evidence", corrupted)
    request = {**base, "lead_days": 2, "items": [{**first_item, "order_units": None}, second_item]}
    result = client.post("/api/replenishment", json=request)
    assert result.status_code == 200
    rows = {row["product"]: row for row in result.json()["rows"]}
    assert rows["00123"]["review_demand"] is None and rows["00123"]["suggested_units"] is None
    assert rows["123"]["planned_units"] == 20
    for budget in (-1, True, 1_000_000_001):
        assert client.post("/api/replenishment", json={**request, "budget": budget}).status_code == 422


@pytest.fixture
def settings():
    with TemporaryDirectory(prefix=PREFIX) as root:
        yield migrate_test_database(Path(root))
