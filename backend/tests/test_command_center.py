from datetime import timedelta

from stockwise.command_center import total
from stockwise.db import utc_now
from tests.test_ingestion import client, settings  # noqa: F401
from tests.test_inventory_ledger import certify, issue, opening  # noqa: F401
from tests.test_inventory_snapshots import activate_sales


def test_incomplete_totals_keep_unknown_distinct_from_zero():
    assert total([0, 8]) == {"value": 8, "covered": 2, "series": 2}
    assert total([None, 8]) == {"value": None, "covered": 1, "series": 2}


def test_exact_filters_dates_currency_and_unavailable_costs(client):
    latest = utc_now().date()
    earlier = latest - timedelta(days=1)
    activate_sales(client, "date,sku,store,units,price,inventory\n" +
                   f"{earlier},0001,N,2,3,10\n{latest},0001,N,4,3,8\n{latest},0001,n,7,3,9\n")
    path = "/api/command-center"
    body = {"product": "0001", "store": "N", "start": latest.isoformat(), "end": latest.isoformat(),
            "currency": "USD", "confirmed_sales_currency": True}
    data = client.post(path, json=body).json()
    assert data["sales_coverage"] == {
        "start": earlier.isoformat(), "end": latest.isoformat(), "records": 3, "observed_days": 2,
    }
    assert data["series"] == 1 and data["rows"][0]["stock"] == 8
    assert data["metrics"]["recorded_revenue"]["value"] == 12
    assert data["purchasing"]["outstanding_costs"] is None
    assert data["metrics"]["inventory_value"]["value"] is None
    assert data["metrics"]["stockout_exposure"]["value"] is None
    assert client.post(path, json={**body, "store": "n"}).json()["metrics"]["recorded_revenue"]["value"] == 21
    assert client.post(path, json={**body, "product": "1"}).json()["series"] == 0
    assert client.post(path, json={**body, "confirmed_sales_currency": False}).json()["metrics"]["recorded_revenue"]["value"] is None


def test_pending_orders_are_scoped_and_ledger_stock_is_used(client, opening):
    scope, today, supplier, term = opening
    assert certify(client, scope, today, 20).status_code == 200
    url, order = issue(client, scope, supplier, term, "CENTER-1", today + timedelta(days=2))
    data = client.post("/api/command-center", json={"product": "A", "store": "N"}).json()
    assert data["purchasing"]["orders"] == 1 and data["purchasing"]["overdue"] == 0
    assert data["rows"][0]["stock_source"] == "ledger" and data["rows"][0]["stock"] == 20
    from decimal import Decimal
    from tests.test_goods_receipts import draft, payload, post

    line = order["lines"][0]
    assert Decimal(data["purchasing"]["outstanding_costs"]["USD"]) == 20 * Decimal(line["unit_cost"])
    receipt = draft(client, url, payload(order, "CENTER-PARTIAL", 8))
    assert post(client, url, receipt).status_code == 200
    updated = client.post("/api/command-center", json={"product": "A", "store": "N"}).json()
    assert Decimal(updated["purchasing"]["outstanding_costs"]["USD"]) == 12 * Decimal(line["unit_cost"])


def test_snapshot_inbound_evidence_and_purchase_orders():
    from datetime import date
    from stockwise.command_center import exposure_receipts

    today = date(2026, 12, 11).toordinal()
    stock = {"source_kind": "manual", "inbound_units": None, "arrival_date": None}
    shipment = {"date": "2026-12-13", "units": 20}
    assert exposure_receipts(stock, [], today, today) == ({}, None, False)
    assert exposure_receipts(stock, [shipment], today, today) == ({2: 20}, None, False)
    assert exposure_receipts({**stock, "inbound_units": 0}, [shipment], today, today) == ({2: 20}, None, False)
    dated = {**stock, "inbound_units": 20, "arrival_date": shipment["date"]}
    assert exposure_receipts(dated, [], today, today) == ({2: 20}, None, False)
    receipts, note, overlap = exposure_receipts(dated, [shipment], today, today)
    assert receipts is None and "cannot be reconciled" in note and overlap
    for invalid in ({**stock, "arrival_date": shipment["date"]}, {**stock, "inbound_units": 20}):
        assert exposure_receipts(invalid, [shipment], today, today)[0] is None
    assert exposure_receipts(stock, [{**shipment, "units": None}], today, today)[0] is None
    assert exposure_receipts(stock, [{**shipment, "date": "2026-12-11"}], today, today)[0] is None


def test_portfolio_exposure_uses_open_orders_once_and_preserves_conflicts(client, opening, monkeypatch):
    from stockwise import command_center
    from tests.test_inventory_snapshots import API, selection

    scope, today, supplier, term = opening
    issue(client, scope, supplier, term, "CENTER-2", today + timedelta(days=2))
    monkeypatch.setattr(command_center, "forecast_evidence", lambda *args: ([4] * 30, [], {"status": "ready", "origin": str(today)}, None))
    path = "/api/command-center"
    first = client.post(path, json={}).json()
    assert first["metrics"]["stockout_exposure"] == {"value": None, "covered": 0, "series": 1}
    assert first["rows"][0]["purchasing_overlap"] is True
    previous = client.get(API).json()["active"]["id"]
    for value in (None, 0):
        new = client.post(API, json={"source": "manual", "version": scope["version"],
            "snapshot_date": (today - timedelta(days=1)).isoformat(),
            "rows": [{"product": "A", "store": "N", "units": 20, "inbound": value}]}).json()
        assert selection(client, scope["version"], new["id"], expected=previous).status_code == 200
        previous = new["id"]
        report = client.post(path, json={}).json()
        assert report["rows"][0]["purchasing_overlap"] is False
        # 30 daily forecasts x 4 minus 20 opening units and one 20-unit receipt.
        assert report["metrics"]["stockout_exposure"] == {"value": 80, "covered": 1, "series": 1}
