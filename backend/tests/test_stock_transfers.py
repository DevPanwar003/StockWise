from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest

from stockwise.db import utc_now
from stockwise.stock_transfer_api import Route
from stockwise.stock_transfers import TransferSite, advise
from tests.isolation import PREFIX, migrate_test_database
from tests.test_ingestion import client  # noqa: F401
from tests.test_inventory_snapshots import API as SNAPSHOTS, activate_sales, selection
from tests.test_replenishment_export import calculate, export
from tests.test_supplier_management import mapping


@pytest.fixture
def settings():
    with TemporaryDirectory(prefix=PREFIX) as root:
        yield migrate_test_database(Path(root))


def route(donor="North", recipient="South", **fields):
    values = dict(donor=donor, recipient=recipient, transit_days=2, capacity=20, minimum=1)
    return Route(**{**values, **fields})


def test_transfer_conserves_units_and_compares_identical_purchase_quantity():
    sites = {"North": TransferSite(50, [4] * 7, {}, 10), "South": TransferSite(0, [4] * 7, {}, 0)}
    row, = advise(sites, [route(purchase_days=6, transfer_unit_cost=".25", purchase_unit_cost="2.50")])
    assert row["quantity"] == 12
    assert row["donor_after_dispatch"] == 38 and row["donor_minimum_balance"] == 10
    assert row["recipient_unmet_after"] == 16 and row["purchase_unmet"] == 20
    transfer = sites["South"].timeline(arrival=2, quantity=12)
    donor = sites["North"].timeline(remove=12)
    assert sum(day.fulfilled for day in (*transfer, *donor)) + transfer[-1].ending + donor[-1].ending == 50
    assert row["transfer_cost"] == Decimal("3.00") and row["purchase_cost"] == Decimal("30.00")
    assert row["estimated_savings"] == Decimal("27.00")
    assert sites["North"].stock == 50 and sites["South"].receipts == {}
    assert advise(sites, [route(purchase_days=1, transfer_unit_cost="3", purchase_unit_cost="2.50")]) == []


def test_purchase_only_benchmark_with_existing_inbound():
    sites = {"North": TransferSite(50, [4] * 7, {}, 10),
             "South": TransferSite(0, [4] * 7, {2: 8}, 0)}
    shipment, = advise(sites, [route(transit_days=3, purchase_days=7,
                                      transfer_unit_cost=".25", purchase_unit_cost="2.50")])
    assert shipment["quantity"] == 12
    assert shipment["recipient_unmet_after"] == 8 and shipment["purchase_unmet"] == 16
    assert shipment["estimated_savings"] == Decimal("27.00")


def test_multiple_recipients_no_cycles_late_routes_and_missing_costs():
    sites = {"North": TransferSite(52, [4] * 7, {4: 4}, 12),
             "South": TransferSite(0, [4] * 7, {1: 27}, 0),
             "East": TransferSite(0, [4] * 7, {}, 0)}
    rows = advise(sites, [route(capacity=8), route(recipient="East", capacity=20),
                         route(donor="East", recipient="North"), route(donor="South", recipient="East")])
    assert [(r["donor"], r["recipient"], r["quantity"]) for r in rows] == [("North", "East", 16)]
    assert rows[0]["donor_minimum_balance"] >= 12
    assert rows[0]["estimated_savings"] is None and rows[0]["transfer_cost"] is None
    sites["South"].receipts = {}
    rows = advise(sites, [route(capacity=8), route(recipient="East", capacity=8)])
    assert [r["quantity"] for r in rows] == [8, 8]
    assert sum(r["quantity"] for r in rows) == 16
    assert advise(sites, [route(transit_days=8), route(minimum=17)]) == []
    sites["North"].stock = 5
    assert advise(sites, [route()]) == []


def test_transfer_api_exact_identifiers_staleness_and_unchanged_export(client, monkeypatch):
    from stockwise import stock_transfer_api

    now = utc_now()
    today = now.date()
    first = today - timedelta(days=34)
    version = activate_sales(client, "date,sku,store,units\n" + "".join(
        f"{first + timedelta(days=n)},0001,{store},4\n" for n in range(35) for store in ("North", "South")))["version"]
    for store in ("North", "South"):
        assert mapping(client, version, "0001", store, "test-" + store).status_code == 201
        scope = {"version": version, "product": "0001", "store": store}
        run = client.post("/api/models/runs", json=scope).json()["id"]
        assert client.post(f"/api/models/runs/{run}/selection", json={"model": "seasonal_naive"}).status_code == 200
    snapshot = client.post(SNAPSHOTS, json={"version": version, "source": "manual", "snapshot_date": today.isoformat(),
        "rows": [{"product": "0001", "store": "North", "units": 50}, {"product": "0001", "store": "South", "units": 0}]})
    assert snapshot.status_code == 201, snapshot.text
    assert selection(client, version, snapshot.json()["id"]).status_code == 200
    inputs = {"version": version, "lead_days": 3, "review_days": 4, "service_level": .95,
              "selection": {"kind": "pair", "product": "0001", "store": "South"},
              "items": [{"product": "0001", "store": "South", "safety_stock": 0, "unit_cost": "2.50"}]}
    plan = calculate(client, inputs)
    body = {"version": version, "product": "0001", "horizon": 7, "confirms_same_each": True, "currency": "USD",
            "reserves": {"North": 10, "South": 0},
            "routes": [route(purchase_days=6, transfer_unit_cost=".25", purchase_unit_cost="2.50").model_dump(mode="json")]}
    response = client.post("/api/stock-transfers", json=body)
    assert response.status_code == 200, response.text
    row, = response.json()["rows"]
    assert row["quantity"] == 12 and row["arrival_date"] == (today + timedelta(days=2)).isoformat()
    assert row["estimated_savings"] == "27.00"
    assert client.post("/api/stock-transfers", json={**body, "product": "1"}).json()["rows"] == []
    mismatched = {**body, "routes": [{**body["routes"][0], "recipient": "south"}], "reserves": {"North": 10, "south": 0}}
    assert client.post("/api/stock-transfers", json=mismatched).json()["rows"] == []
    assert client.post("/api/stock-transfers", json={**body, "routes": body["routes"] * 2}).status_code == 422
    assert client.post("/api/stock-transfers", json={**body, "confirms_same_each": False}).status_code == 422
    assert calculate(client, inputs)["evidence"]["id"] == plan["evidence"]["id"]
    assert export(client, inputs, plan).status_code == 200
    assert client.get(SNAPSHOTS).json()["active"]["id"] == snapshot.json()["id"]
    monkeypatch.setattr(stock_transfer_api, "utc_now", lambda: now + timedelta(days=31))
    stale = client.post("/api/stock-transfers", json=body).json()
    assert stale["rows"] == [] and all("stale" in site["reason"] for site in stale["sites"])
