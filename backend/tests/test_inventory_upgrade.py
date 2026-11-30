from datetime import date, timedelta

import pytest

from stockwise.csv_data import preview
from stockwise.inventory_diagnostics import inspect_inventory
from stockwise.inventory_risk import evaluate
from stockwise.replenishment import product_policy
from tests.test_ingestion import activate, client, settings, upload, validate  # noqa: F401
from tests.test_inventory_risk import AS_OF, holdout, observed


def test_active_inventory_trace_across_mapping_and_dataset_changes(client, settings):
    draft = upload(client, b"date,sku,store,units,closing_stock\n2025-01-01,A,N,7,42\n2025-01-01,B,N,2,0\n")
    mapping = draft["preview"]["suggested_mapping"]
    reviewed = validate(client, draft, mapping)
    assert activate(client, reviewed).status_code == 200
    report = inspect_inventory(settings)
    assert (report["active_dataset_id"], report["mapped_inventory_column"]) == (draft["id"], "closing_stock")
    assert report["mapping_persisted"] and report["normalized_inventory_dtypes"] == {"float": 2}
    assert report["series_with_observed_stock"] == 2 and report["sample_valid_stock"] == "redacted"
    assert inspect_inventory(settings, show_samples=True)["sample_valid_stock"] == [42.0, 0.0]
    risk = client.post("/api/inventory-risk", json={}).json()
    plan = client.post("/api/replenishment", json={"version": draft["version"], "lead_days": 7,
                       "review_days": 7, "service_level": .95}).json()
    assert risk["dataset"] == plan["dataset"]
    assert [row["stock"]["units"] for row in risk["rows"]] == [42, 0]
    assert [row["stock"]["units"] for row in plan["rows"]] == [42, 0]

    sales = upload(client, b"date,sku,store,units\n2025-01-01,A,N,7\n")
    assert activate(client, validate(client, sales, sales["preview"]["suggested_mapping"])).status_code == 200
    assert client.post("/api/replenishment", json={"version": draft["version"], "lead_days": 7,
                       "review_days": 7, "service_level": .95}).status_code == 409
    risk = client.post("/api/inventory-risk", json={}).json()
    assert risk["dataset"]["id"] == sales["id"] and risk["rows"][0]["stock"]["units"] is None
    report = inspect_inventory(settings)
    assert report["active_dataset_id"] == sales["id"] and report["source_columns"] == ["date", "sku", "store", "units"]
    assert report["mapping_persisted"] is False and report["canonical_inventory_keys"] == 0


@pytest.mark.parametrize("header", [
    "stock", "inventory", "inventory_quantity", "on_hand", "on_hand_stock", "stock_quantity",
    "available_stock", "current_stock", "units_in_stock", "inventory_level", "closing_stock", "EndingInventory",
])
def test_inventory_header_detection(tmp_path, header):
    path = tmp_path / "retail.csv"
    path.write_text(f"date,sku,quantity,{header}\n2025-01-01,A,9,30\n")
    detected = preview(path)
    assert detected["suggested_mapping"]["inventory"] == header
    assert detected["inventory_candidates"] == [{"column": header, "confidence": 1.0}]


def test_remap_preserves_active_version_and_validates_stock(client):
    draft = upload(client, b"date,sku,quantity,balance\n2025-01-01,A,4,20\n2025-01-01,A,1,19\n"
                   b"2025-01-02,A,4,NaN\n2025-01-02,B,4,-1\n2025-01-02,C,4,0\n")
    suggestion = draft["preview"]
    assert "inventory" not in suggestion["suggested_mapping"]
    assert suggestion["inventory_candidates"] == [{"column": "balance", "confidence": .65}]
    assert activate(client, validate(client, draft, suggestion["suggested_mapping"])).status_code == 200
    assert client.post("/api/inventory-risk", json={}).json()["dataset"]["inventory_mapped"] is False
    remap = client.post(f"/api/datasets/{draft['id']}/remap")
    assert remap.status_code == 201
    copied = remap.json()
    assert copied["sha256"] == draft["sha256"] and copied["version"] > draft["version"]
    assert client.get("/api/datasets").json()["active"]["id"] == draft["id"]
    report = validate(client, copied, {**copied["preview"]["suggested_mapping"], "inventory": "balance"})
    assert {issue["code"] for issue in report["report"]["issues"]} >= {
        "conflicting_inventory", "negative_inventory", "invalid_inventory",
    }
    assert activate(client, report).status_code == 200
    rows = {row["product"]: row for row in client.post("/api/inventory-risk", json={}).json()["rows"]}
    assert rows["C"]["stock"]["units"] == 0
    assert rows["A"]["stock"]["units"] is None and rows["B"]["stock"]["units"] is None


def test_planning_forecast_overrides_model_lab_for_exact_series(client):
    first = date(2025, 1, 1)
    source = ("date,sku,store,units,closing_stock\n" +
              "".join(f"{first + timedelta(days=i)},A,N,{10 + i % 7},40\n" for i in range(35)) +
              "2025-02-04,A,S,3,11\n")
    draft = upload(client, source.encode())
    assert activate(client, validate(client, draft, draft["preview"]["suggested_mapping"])).status_code == 200
    payload = {"version": draft["version"], "product": "A", "store": "N"}
    run = client.post("/api/models/runs", json=payload)
    assert run.status_code == 202
    models = client.post("/api/forecasts/models", json=payload).json()["models"]
    naive = next(model for model in models if model["model"] == "naive")
    save = {**payload, "run_id": naive["run_id"], "model": naive["model"], "horizon": 7}
    assert client.post("/api/forecasts/save", json={**save, "store": "S"}).status_code == 404
    assert client.post("/api/forecasts/save", json=save).json() == {"saved": True}
    north, south = client.post("/api/inventory-risk", json={"horizon": 14}).json()["rows"]
    assert north["forecast_demand"] == 224
    assert north["forecast_model"]["source"] == "forecast_studio"
    assert north["forecast_model"]["version"] == naive["artifact_version"]
    assert north["forecast_model"]["origin"] == "2025-02-04"
    assert "Extended the saved horizon" in north["forecast_note"]
    assert south["forecast_model"] is None and south["stock"]["units"] == 11
    plan = client.post("/api/replenishment", json={"version": draft["version"], "lead_days": 7,
                       "review_days": 7, "service_level": .95, "items": [
                           {"product": "A", "store": "N", "safety_stock": 5, "pack_size": 10},
                       ]}).json()["rows"][0]
    assert plan["lead_time_demand"] == 112 and plan["suggested_units"] == 120
    assert plan["forecast_model"]["version"] == naive["artifact_version"]


def test_stale_series_forecast_is_disclosed_and_excluded(client):
    first = date(2025, 1, 1)
    source = ("date,sku,store,units,stock\n" +
              "".join(f"{first + timedelta(days=i)},A,N,{10 + i % 7},40\n" for i in range(35)) +
              "2025-04-04,A,S,3,11\n")
    draft = upload(client, source.encode())
    assert activate(client, validate(client, draft, draft["preview"]["suggested_mapping"])).status_code == 200
    assert client.post("/api/models/runs", json={"version": draft["version"], "product": "A", "store": "N"}).status_code == 202
    row = client.post("/api/inventory-risk", json={}).json()["rows"][0]
    assert row["forecast_model"]["status"] == "stale" and row["forecast_demand"] is None


def test_medium_risk_and_inbound_timing():
    forecast = [10.] * 30
    initial = evaluate(observed(100), forecast, holdout(), AS_OF, 7, .95, horizon=14)
    assert initial["forecast_demand"] == 140
    assert evaluate(observed(initial["reorder_point"] + 5), forecast, holdout(), AS_OF, 7, .95)["risk"] == "near_reorder"
    policy = {"safety_stock": 5, "inbound_units": 30, "pack_size": 10, "minimum_order": 20}
    cost = {"cents": 250}
    early = product_policy(observed(0), forecast, [], 3, 2, .95, {**policy, "inbound_day": 1}, cost)
    late = product_policy(observed(0), forecast, [], 3, 2, .95, {**policy, "inbound_day": 3}, cost)
    assert early["prearrival_shortfall"] == 0 and early["suggested_units"] == 30
    assert late["prearrival_shortfall"] == 20 and late["needed_units"] == 5 and late["suggested_units"] == 20
