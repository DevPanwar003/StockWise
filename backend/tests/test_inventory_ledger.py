from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from uuid import uuid4

import pytest

from stockwise.db import utc_now
from tests.test_goods_receipts import draft, payload, post
from tests.test_ingestion import client, settings  # noqa: F401
from tests.test_inventory_snapshots import API as SNAPSHOTS, activate_sales, selection
from tests.test_purchase_invoices import create, credit, invoice
from tests.test_purchase_orders import API as ORDERS, change, manual, setup
from tests.test_replenishment_export import assert_stale, calculate, export

API = "/api/inventory-ledger"


@pytest.fixture
def opening(client):
    today = utc_now().date()
    first = today - timedelta(days=35)
    version = activate_sales(client, "date,sku,store,units\n" + "".join(
        f"{first + timedelta(days=i)},A,N,{10 + i % 7}\n" for i in range(35)))["version"]
    scope = {"version": version, "product": "A", "store": "N"}
    supplier, term = setup(client, version)
    snapshot = create(client, SNAPSHOTS, {"version": version, "source": "manual",
        "snapshot_date": (today - timedelta(days=1)).isoformat(), "rows": [
            {"product": "A", "store": "N", "units": 20, "inbound": 9,
             "arrival": (today + timedelta(days=1)).isoformat()}]})
    assert selection(client, version, snapshot["id"]).status_code == 200
    body = {**scope, "snapshot_id": snapshot["id"], "cutoff_at": f"{today}T00:00:00Z"}
    assert create(client, API + "/open", body)["enabled"] is False
    return scope, today, supplier, term


def certify(client, scope, today, count, **changes):
    return client.post(API + "/reconcile", json={**scope, "request_id": str(uuid4()),
        "verified_through": today.isoformat(), "counted_units": count, "evidence_reference": "Physical count sheet 1",
        "complete_external_movements": True, "confirm": True, **changes})


def move(scope, today, quantity, **changes):
    return {**scope, "source_reference": str(uuid4()), "kind": "sale", "effective_date": today.isoformat(),
            "quantity_delta": quantity, **changes}


def issue(client, scope, supplier, term, number, promised):
    order = create(client, ORDERS, manual(scope["version"], supplier, term, order_number=number,
        lines=[{"term_id": term["id"], "quantity": 20, "promised_date": promised.isoformat()}]))
    url = ORDERS + "/" + order["id"]
    result = client.post(url + "/transition", json=change(1, action="issue"))
    assert result.status_code == 200, result.text
    return url, result.json()


def test_reconciliation_scope_corrections_and_payload_idempotency(client, opening):
    scope, today, _, _ = opening
    assert client.get(API, params={**scope, "store": "n"}).status_code == 404
    assert client.get(API, params={**scope, "product": ""}).status_code == 422
    assert certify(client, scope, today, 20, confirm=False).status_code == 422
    assert certify(client, scope, today, 21).status_code == 409
    assert certify(client, scope, today, 20).status_code == 200
    body = move(scope, today, -3)
    sale = create(client, API + "/movements", body)
    assert create(client, API + "/movements", body) == sale
    assert client.post(API + "/movements", json={**body, "quantity_delta": -2}).status_code == 409
    account = client.get(API, params=scope).json()["account"]
    assert account["journal_units"] == 17 and account["verified_through"] is None
    assert client.post(API + "/movements", json=move(scope, today, -18)).status_code == 422
    correction = move(scope, today, 3, kind="correction", reverses_id=sale["id"])
    create(client, API + "/movements", correction)
    assert client.post(API + "/movements", json={**correction, "source_reference": "second"}).status_code == 409
    assert client.post(API + "/movements", json=move(scope, today - timedelta(days=1), -1)).status_code == 422
    assert certify(client, scope, today, 20).status_code == 200
    report = client.get(API, params=scope).json()
    assert report["account"]["verified_through"] == today.isoformat()
    assert len(report["reconciliations"]) == 2 and len(report["movements"]) == 2


def test_concurrent_movements_cannot_overdraw(client, opening):
    scope, today, _, _ = opening
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(lambda _: client.post(API + "/movements", json=move(scope, today, -15)), range(2)))
    assert sorted(response.status_code for response in responses) == [201, 422]
    assert client.get(API, params=scope).json()["account"]["journal_units"] == 5


def test_dated_inbound_receipt_and_invoice_credit_invalidate_only_relevant_evidence(client, opening):
    scope, today, supplier, term = opening
    inputs = {"version": scope["version"], "selection": {"kind": "pair", "product": "A", "store": "N"}, "lead_days": 3, "review_days": 4,
        "service_level": .95, "items": [{"product": "A", "store": "N", "safety_stock": 3, "unit_cost": "2.00"}]}
    model = client.post("/api/models/runs", json=scope)
    assert model.status_code == 202, model.text
    run = model.json()["id"]
    assert client.post(f"/api/models/runs/{run}/selection", json={"model": "seasonal_naive"}).status_code == 200
    old_plan = calculate(client, inputs)
    assert old_plan["rows"][0]["stock"]["source_kind"] == "manual"
    assert certify(client, scope, today, 20).status_code == 200
    assert_stale(export(client, inputs, old_plan), "inventory_changed")
    url, order = issue(client, scope, supplier, term, "LEDGER-FIRST", today + timedelta(days=2))
    plan = calculate(client, inputs)
    assert plan["rows"][0]["stock"]["units"] == 20
    assert plan["rows"][0]["eligible_inbound"] == 20, plan["rows"][0]
    issue(client, scope, supplier, term, "LEDGER-SECOND", today + timedelta(days=5))
    assert_stale(export(client, inputs, plan), "inventory_changed")
    receipt = draft(client, url, payload(order, "Receipt evidence 1", 8))
    posted = post(client, url, receipt)
    assert posted.status_code == 200, posted.text
    assert calculate(client, inputs)["rows"][0]["stock"]["units"] is None
    assert certify(client, scope, today, 28).status_code == 200
    plan = calculate(client, inputs)
    row = plan["rows"][0]
    assert row["stock"]["units"] == 28
    assert [(entry["date"], entry["units"]) for entry in row["stock"]["ledger_receipts"]] == [
        ((today + timedelta(days=2)).isoformat(), 12), ((today + timedelta(days=5)).isoformat(), 20)]
    assert row["eligible_inbound"] == 12
    risk = client.post("/api/inventory-risk", json={"version": scope["version"], "horizon": 7})
    assert risk.status_code == 200, risk.text
    assert risk.json()["rows"][0]["stock"]["units"] == 28
    manual_inputs = {**inputs, "items": [{**inputs["items"][0], "inbound_units": 4, "inbound_day": 1}]}
    override = calculate(client, manual_inputs)["rows"][0]
    assert override["eligible_inbound"] == 4 and override["inbound_source"] == "planner"

    path = url + "/invoices"
    doc = create(client, path, invoice(posted.json(), "LEDGER-INV", 8))
    invoice_url = path + "/" + doc["id"]
    posted_invoice = client.post(invoice_url + "/post", json=change(1))
    assert posted_invoice.status_code == 200, posted_invoice.text
    create(client, invoice_url + "/credit", credit(posted_invoice.json(), "LEDGER-CREDIT", 2))
    financial = {**scope, "currency": "USD", "currency_matched": True, "lookback": 90, "forecast_days": 7}
    response = client.post("/api/insights/financial", json=financial)
    assert response.status_code == 200, response.text
    report = response.json()
    assert report["acquisition"]["net_units"] == 6 and report["acquisition"]["credited_units"] == 2
    assert report["acquisition"]["net_purchase_cost"] == "11.99"
    assert report["valuation_source"] == "net_historical_invoice_average"
    assert report["stock"]["units"] == 28 and report["accounting_status"] == "unavailable"
    assert report["inventory_days"] == 1
    assert client.post("/api/insights/financial", json={**financial, "currency": "EUR"}).json()["acquisition"] is None
    assert calculate(client, inputs)["evidence"]["id"] == plan["evidence"]["id"]
    exported = export(client, inputs, plan)
    assert exported.status_code == 200
    assert "Reconciled inventory ledger" in exported.text and "ledger_revision" in exported.text
