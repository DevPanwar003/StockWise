import csv
from datetime import date, timedelta
from io import StringIO

import pytest
from sqlalchemy.orm import Session

from stockwise.db import PlanningForecast, database_engine
from stockwise.planning_forecasts import series_id
from stockwise.replenishment_export import csv_cell
from tests.test_ingestion import client, settings  # noqa: F401
from tests.test_inventory_snapshots import API as SNAPSHOTS, activate_sales, selection

API = "/api/replenishment"


@pytest.fixture
def trained(client):
    first = date(2025, 1, 1)
    sales = activate_sales(client, "date,sku,store,units\n" + "".join(
        f"{first + timedelta(days=day)},A,N,{10 + day % 7}\n" for day in range(35)))
    scope = {"version": sales["version"], "product": "A", "store": "N"}
    run = client.post("/api/models/runs", json=scope).json()["id"]
    assert client.post(f"/api/models/runs/{run}/selection", json={"model": "seasonal_naive"}).status_code == 200
    body = {"version": sales["version"], "lead_days": 7, "review_days": 7, "service_level": .95,
            "items": [{"product": "A", "store": "N", "safety_stock": 5, "unit_cost": "2.00", "pack_size": 10}]}
    snapshot = inventory(client, sales["version"], 20)
    assert selection(client, sales["version"], snapshot).status_code == 200
    return body, snapshot, {**scope, "run_id": run, "model": "seasonal_naive", "horizon": 7}


def inventory(client, version, units):
    response = client.post(SNAPSHOTS, json={"version": version, "source": "manual", "rows": [
        {"product": "A", "store": "N", "units": units},
    ]})
    assert response.status_code == 201
    return response.json()["id"]


def calculate(client, body):
    response = client.post(API, json=body)
    assert response.status_code == 200, response.text
    return response.json()


def export(client, body, plan):
    return client.post(API + "/export", json={"inputs": body, "evidence": plan["evidence"]})


def assert_stale(response, code):
    assert response.status_code == 409, response.text
    assert response.json()["detail"]["code"] == code
    assert not response.headers.get("content-disposition")


def test_unchanged_plan_exports_its_exact_quantities_cost_and_timing(client, trained):
    body, snapshot, _ = trained
    plan = calculate(client, body)
    assert calculate(client, body)["evidence"]["id"] == plan["evidence"]["id"]
    inventory(client, body["version"], 123)  # An inactive draft is irrelevant.
    response = export(client, body, plan)
    assert response.status_code == 200
    rows = list(csv.DictReader(StringIO(response.text)))
    assert len(rows) == 1
    row, expected = rows[0], plan["rows"][0]
    assert int(row["order_units"]) == expected["planned_units"]
    assert float(row["order_cost"]) == expected["planned_cost_cents"] / 100
    assert float(row["planned_review_unmet_units"]) == expected["planned_projection"]["review_unmet_units"]
    assert row["inventory_snapshot_id"] == snapshot
    assert row["plan_evidence_id"] == plan["evidence"]["id"]
    assert row["calculated_at"] == plan["evidence"]["calculated_at"]
    assert row["forecast_run_id"] == expected["forecast_model"]["run_id"]


@pytest.mark.parametrize("replace", [True, False])
def test_snapshot_changes_within_same_sales_version(client, trained, replace):
    body, previous, _ = trained
    plan = calculate(client, body)
    active = inventory(client, body["version"], 200) if replace else None
    assert selection(client, body["version"], active, previous).status_code == 200
    assert_stale(export(client, body, plan), "inventory_changed")
    refreshed = calculate(client, body)
    assert refreshed["rows"][0]["stock"]["units"] == (200 if replace else None)
    assert refreshed["evidence"]["id"] != plan["evidence"]["id"]


def test_dataset_and_model_selection_changes(client, trained):
    body, _, forecast = trained
    plan = calculate(client, body)
    assert client.post(f"/api/models/runs/{forecast['run_id']}/selection", json={"model": "naive"}).status_code == 200
    assert_stale(export(client, body, plan), "model_changed")
    updated = calculate(client, body)
    activate_sales(client, "date,sku,store,units\n2025-01-01,A,N,12\n")
    assert_stale(export(client, body, updated), "dataset_changed")


def test_saved_forecast_replacement_and_content_changes(client, settings, trained):
    body, _, forecast = trained
    assert client.post("/api/forecasts/save", json=forecast).status_code == 200
    plan = calculate(client, body)
    assert client.post("/api/forecasts/save", json={**forecast, "horizon": 14}).status_code == 200
    assert_stale(export(client, body, plan), "forecast_changed")
    updated = calculate(client, body)
    engine = database_engine(settings.database_url)
    try:
        with Session(engine) as session:
            saved = session.get(PlanningForecast, series_id(body["version"], ("A", "N")))
            saved.values = [saved.values[0] + 1, *saved.values[1:]]
            session.commit()
    finally:
        engine.dispose()
    assert_stale(export(client, body, updated), "forecast_changed")


def test_budget_reallocation_changes_signed_inputs_and_csv(client, trained):
    base, _, _ = trained
    body = {**base, "budget": "150"}
    original = calculate(client, body)
    changed = {**body, "items": [{**body["items"][0], "order_units": 60}]}
    revised = calculate(client, changed)
    assert original["evidence"]["id"] != revised["evidence"]["id"]
    assert_stale(export(client, changed, original), "inputs_changed")
    response = export(client, changed, revised)
    assert response.status_code == 200, response.text
    row = next(csv.DictReader(StringIO(response.text)))
    assert row["manual_units"] == row["order_units"] == "60"
    assert row["automatic_units"] == "0" and row["budget_basis"] == "quoted"
    assert row["budget_remaining_cents"] == "3000"


def test_unverifiable_artifact_blocks_csv(client, settings, trained):
    body, _, forecast = trained
    plan = calculate(client, body)
    path = settings.storage / "models" / forecast["run_id"] / "seasonal_naive.json"
    path.write_text("corrupt fixture", encoding="utf-8")
    assert_stale(export(client, body, plan), "model_changed")


def test_inputs_and_receipt_are_bound_and_client_totals_are_rejected(client, trained):
    body, _, _ = trained
    plan = calculate(client, body)
    assert_stale(export(client, {**body, "items": [{**body["items"][0], "order_units": 20}]}, plan), "inputs_changed")
    tampered = {"evidence": {**plan["evidence"], "calculated_at": "fabricated"}}
    assert_stale(export(client, body, tampered), "unverifiable")
    assert client.post(API + "/export", json={"inputs": body, "evidence": plan["evidence"], "total": 0}).status_code == 422
    assert client.post(API + "/export", json={"inputs": body, "evidence": {"id": "broken"}}).status_code == 422


@pytest.mark.parametrize(("changes", "budget"), [
    ({"order_units": 21}, None), ({"order_units": 20}, "10"), ({"order_units": 20, "unit_cost": None}, "100"),
])
def test_even_valid_receipts_cannot_export_blocked_orders(client, trained, changes, budget):
    base, _, _ = trained
    body = {**base, "budget": budget, "items": [{**base["items"][0], **changes}]}
    plan = calculate(client, body)
    assert not plan["summary"]["export_ready"]
    response = export(client, body, plan)
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "export_blocked"
    assert not response.headers.get("content-disposition")


@pytest.mark.parametrize("value", ["=1+1", "  @SUM(1)", "＋1", "\ttext", "\rtext", '-"a,b"'])
def test_csv_escapes_spreadsheet_prefixes(value):
    assert next(csv.reader(StringIO(csv_cell(value)))) == ["'" + value]



def test_first_available_forecast_invalidates_prior_evidence(client):
    first = date(2025, 1, 1)
    sales = activate_sales(client, "date,sku,store,units,inventory\n" + "".join(
        f"{first + timedelta(days=day)},A,N,10,0\n" for day in range(35)))
    body = {"version": sales["version"], "lead_days": 7, "review_days": 7, "service_level": .95,
            "items": [{"product": "A", "store": "N", "safety_stock": 0}]}
    empty = calculate(client, body)
    assert empty["rows"][0]["forecast_model"] is None
    run = client.post("/api/models/runs", json={"version": sales["version"], "product": "A", "store": "N"})
    assert run.status_code == 202
    assert client.post("/api/models/runs/" + run.json()["id"] + "/selection",
                       json={"model": "naive"}).status_code == 200
    assert_stale(export(client, body, empty), "model_changed")
    assert export(client, body, calculate(client, body)).status_code == 200


def test_reader_keeps_consistent_sqlite_snapshot_across_other_session_commit(client, settings, trained):
    from stockwise.demand_api import get_active
    from stockwise.inventory_snapshots import active_snapshot
    from stockwise.replenishment_api import evidence_reader

    body, before, _ = trained
    version = body["version"]
    after = inventory(client, version, 200)
    engine = database_engine(settings.database_url)
    try:
        with engine.connect() as connection:
            assert connection.exec_driver_sql("PRAGMA journal_mode=WAL").scalar() == "wal"
        with evidence_reader(engine) as reader:
            assert get_active(engine, reader=reader).version == version
            assert active_snapshot(engine, version, reader=reader).id == before
            assert selection(client, version, after, before).status_code == 200
            assert active_snapshot(engine, version, reader=reader).id == before
        assert active_snapshot(engine, version).id == after
    finally:
        engine.dispose()
