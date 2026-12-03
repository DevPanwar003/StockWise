from datetime import date, timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from stockwise.db import ScenarioRun, database_engine
from stockwise.scenarios import run as legacy_run
from tests.test_goods_receipts import draft, payload, post
from tests.test_inventory_ledger import certify, issue, opening  # noqa: F401

from stockwise.multi_supplier_allocation import Offer
from stockwise.scenario_api import Policy, Transfers
from stockwise.scenario_timeline import daily_inventory, side
from tests.test_ingestion import client, settings  # noqa: F401
from tests.test_replenishment_export import calculate, export, trained  # noqa: F401

AS_OF = date(2025, 1, 1).toordinal()
COSTS = SimpleNamespace(holding=0.25, shortage=2)
BASE = {"lead_days": 2, "review_days": 5, "safety_policy": "manual", "manual_safety": 0}
SOUTH = ("A", "South")
NORTH = ("A", "North")


def entity(stock, forecast, inbound, reserve):
    return {"stock": {"units": stock, "source_kind": "ledger"}, "settings": {"safety_stock": reserve},
            "as_of": AS_OF, "forecast": forecast, "receipts": inbound, "calibration": {}, "selling_price": None,
            "cost": {"cents": 300, "source": "configured"}, "blocked": None, "warning": None, "mapping": True}


def portfolio():
    return {NORTH: entity(30, [2] * 7, {}, 5), SOUTH: entity(0, [4] * 7, {3: 4}, 0)}


def test_daily_inventory_partial_receipts_transfer_dispatch_and_zero_demand():
    _, rows = daily_inventory(9, [4, 4, 0], {2: 3}, {3: 5}, {2: 2}, 2, AS_OF)
    assert [(x["opening"], x["confirmed"], x["purchased"], x["transfer_in"], x["transfer_out"],
             x["fulfilled"], x["unmet"], x["closing"]) for x in rows] == [
                (9, 0, 0, 0, 2, 4, 0, 3), (3, 3, 0, 2, 0, 4, 0, 4), (4, 0, 5, 0, 0, 0, 0, 9)]
    assert all(row["opening"] + row["confirmed"] + row["purchased"] + row["transfer_in"] -
               row["transfer_out"] - row["fulfilled"] == row["closing"] for row in rows)
    zero = side({NORTH: entity(10, [0] * 7, {}, 0)}, Policy(**BASE, purchase_mode="none"), 7, COSTS)
    assert zero["metrics"]["fill_rate"]["value"] is None
    assert zero["metrics"]["holding_cost"]["value"] == 17.5
    assert zero["metrics"]["shortage_cost"]["value"] == 0


def test_four_way_holdout_benchmark_dated_inbound_and_donor_safety():
    entities = portfolio()
    transfers = Transfers(product="A", confirms_same_each=True, routes=[
        {"donor": "North", "recipient": "South", "transit_days": 2, "capacity": 8, "minimum": 1,
         "transfer_unit_cost": ".50"}])
    opts = (SOUTH, [Offer("fast", 2, 1, 2, 300, 2), Offer("slow", 2, 1, 5, 150, 5)], 2700, 100, 0, None)
    none = Policy(**BASE, purchase_mode="none")
    benchmark = [
        side(entities, none, 7, COSTS),
        side(entities, none, 7, COSTS, multi=opts),
        side(entities, none.model_copy(update={"transfers": transfers}), 7, COSTS),
        side(entities, none.model_copy(update={"transfers": transfers}), 7, COSTS, multi=opts),
    ]
    assert [case["metrics"]["missed_units"]["value"] for case in benchmark] == [24, 10, 16, 4]
    assert [case["metrics"]["purchase_cost"]["value"] for case in benchmark] == [0, 27, 0, 27]
    assert [case["metrics"]["transfer_cost"]["value"] for case in benchmark] == [0, 0, 4, 3]
    assert benchmark[-1]["metrics"]["fill_rate"]["value"] == pytest.approx(38 / 42)
    assert sum(row["units"] for row in benchmark[-1]["supplier_orders"]) == 14
    donor, recipient = benchmark[-1]["rows"]
    assert min(row["closing"] for row in donor["daily"]) >= 5
    assert donor["daily"][0]["transfer_out"] == recipient["daily"][1]["transfer_in"] == 6
    assert recipient["daily"][2]["confirmed"] == 4
    delayed = side(entities, none.model_copy(update={"supplier_delay_days": 2}), 7, COSTS)
    assert delayed["rows"][1]["daily"][2]["confirmed"] == 0
    assert delayed["rows"][1]["daily"][4]["confirmed"] == 4


def test_scenario_matches_replenishment_timeline_and_preserves_export(client, trained):
    inputs, _, _ = trained
    plan = calculate(client, inputs)
    policy = {**BASE, "lead_days": 7, "review_days": 7, "manual_safety": 5}
    body = {"version": inputs["version"], "horizon": 14, "baseline": policy, "modified": policy,
            "selection": {"kind": "pair", "product": "A", "store": "N"}, "items": inputs["items"]}
    response = client.post("/api/scenarios/simulate", json=body)
    assert response.status_code == 200, response.text
    result = response.json()["result"]
    scenario, = result["baseline"]["rows"]
    item, = plan["rows"]
    projection = item["planned_projection"]
    assert result["engine"] == "2" and scenario["daily"] == result["modified"]["rows"][0]["daily"]
    assert scenario["planned_order"] == item["planned_units"]
    assert scenario["daily"][6]["purchased"] == 0 and scenario["daily"][7]["purchased"] == item["planned_units"]
    assert sum(row["unmet"] for row in scenario["daily"][7:]) == projection["review_unmet_units"]
    assert scenario["ending_inventory"] == projection["ending_stock"]
    assert export(client, inputs, plan).status_code == 200
    assert calculate(client, inputs)["evidence"]["id"] == plan["evidence"]["id"]


def test_scenario_ledger_receipts_and_saved_legacy_results(client, settings, opening):
    scope, today, supplier, term = opening
    model_id = client.post("/api/models/runs", json=scope).json()["id"]
    assert client.post(f"/api/models/runs/{model_id}/selection", json={"model": "seasonal_naive"}).status_code == 200
    assert certify(client, scope, today, 20).status_code == 200
    url, order = issue(client, scope, supplier, term, "SCENARIO-PO", today + timedelta(days=2))
    partial = draft(client, url, payload(order, "SCENARIO-PARTIAL", 8))
    assert post(client, url, partial).status_code == 200
    policy = {**BASE, "purchase_mode": "none"}
    body = {"version": scope["version"], "horizon": 7, "baseline": policy,
            "modified": {**policy, "supplier_delay_days": 2}}
    path = "/api/scenarios/simulate"
    before = client.post(path, json=body).json()["result"]
    assert before["baseline"]["rows"][0]["daily"] == []
    assert certify(client, scope, today, 28).status_code == 200
    preview = client.post(path, json=body).json()
    result = preview["result"]
    baseline = result["baseline"]["rows"][0]["daily"]
    modified = result["modified"]["rows"][0]["daily"]
    assert baseline[0]["opening"] == modified[0]["opening"] == 28
    assert baseline[1]["confirmed"] == modified[3]["confirmed"] == 12
    assert sum(row["confirmed"] for row in baseline) == sum(row["confirmed"] for row in modified) == 12
    assert client.post(f'/api/scenarios/{preview["id"]}/save', json={"name": "Time phased"}).status_code == 200

    old = dict(BASE, budget=None, service_level=.95)
    legacy = legacy_run([{**entity(20, [4] * 30, {}, 0), "product": "A", "store": "N", "errors": [],
                          "model": None, "forecast_note": "Synthetic legacy", "price_date": None}], old, old, 0, 0, 0)
    legacy.update(engine="1", dataset=result["dataset"], assumptions={"baseline": old, "modified": old})
    legacy_id = str(uuid4())
    engine = database_engine(settings.database_url)
    try:
        with Session(engine) as session, session.begin():
            session.add(ScenarioRun(id=legacy_id, name="Legacy", dataset_version=scope["version"], scope="", result={
                **legacy, "sources": [{**legacy["sources"][0], "stock": {"units": 20, "provenance": "observed", "source_date": None}}]}))
        restored = client.get(f"/api/scenarios/{legacy_id}").json()["result"]
        assert restored["engine"] == "1" and restored["comparison"] == legacy["comparison"]
        compatible = client.post("/api/scenarios/compare", json={"baseline_id": legacy_id, "modified_id": legacy_id})
        assert compatible.status_code == 200 and compatible.json()["days"] == 30
        assert client.post("/api/scenarios/compare", json={"baseline_id": legacy_id, "modified_id": preview["id"]}).status_code == 422
    finally:
        engine.dispose()


def test_request_rejects_boolean_cost_and_wrong_exact_transfer_scope(client, trained):
    inputs, _, _ = trained
    body = {"version": inputs["version"], "baseline": BASE, "modified": BASE}
    assert client.post("/api/scenarios/simulate", json={**body, "shortage_cost_per_unit": True}).status_code == 422
    invalid = {**BASE, "transfers": {"product": "A", "confirms_same_each": True, "routes": [
        {"donor": "N", "recipient": "n", "transit_days": 1, "capacity": 10, "minimum": 1}]}}
    assert client.post("/api/scenarios/simulate", json={**body, "modified": invalid}).status_code == 422
