from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from stockwise.db import database_engine, utc_now
from stockwise.receipt_models import InventoryMovement
from tests.test_goods_receipts import draft, issued, payload, post
from tests.test_ingestion import client, settings  # noqa: F401
from tests.test_purchase_orders import change
from tests.test_replenishment_export import calculate, export, trained  # noqa: F401


def delivered(client, version, quantity=12):
    order_url, order = issued(client, version)
    receipt = draft(client, order_url, payload(order, "Delivery-INV", quantity))
    response = post(client, order_url, receipt)
    assert response.status_code == 200, response.text
    return order_url, order, response.json()


def invoice(receipt, number, units, **changes):
    return {"request_id": str(uuid4()), "invoice_number": number, "invoice_date": utc_now().date().isoformat(),
            "currency": "USD", "lines": [{"receipt_line_id": receipt["lines"][0]["id"], "quantity": units,
                                          "unit_cost": "2.00", "tax": ".02", "discount": ".01", **changes}]}


def create(client, path, body):
    response = client.post(path, json=body)
    assert response.status_code == 201, response.text
    return response.json()


def credit(document, number, quantity):
    return {"request_id": str(uuid4()), "invoice_number": number, "invoice_date": utc_now().date().isoformat(),
            "reason": "Supplier credit", "lines": [{"original_line_id": document["lines"][0]["id"], "quantity": quantity}]}


def movements(settings):
    engine = database_engine(settings.database_url)
    try:
        with Session(engine) as session:
            return session.scalar(select(func.count()).select_from(InventoryMovement))
    finally:
        engine.dispose()


def test_matching_partial_invoices_and_inventory_isolation(client, trained, settings):
    inputs, _, _ = trained
    order_url, _, receipt = delivered(client, inputs["version"])
    path = order_url + "/invoices"
    plan = calculate(client, inputs)
    wrong = invoice(receipt, "INV-001", 8, unit_cost="3.00")
    draft = create(client, path, wrong)
    assert draft["matching_status"] == "discrepancy" and draft["lines"][0]["agreed_unit_cost"] == "2.00"
    url = path + "/" + draft["id"]
    assert client.post(url + "/post", json=change(1)).status_code == 422
    corrected = {**invoice(receipt, "INV-001", 8), "expected_revision": 1}
    assert client.put(url, json=corrected).json()["matching_status"] == "matched"
    token = change(2)
    response = client.post(url + "/post", json=token)
    assert response.status_code == 200, response.text
    billed = response.json()
    assert billed["totals"] == {"subtotal": "16.00", "tax": "0.02", "discount": "0.01", "total": "16.01"}
    assert client.post(url + "/post", json=token).json() == billed
    assert client.put(url, json={**corrected, "request_id": str(uuid4())}).status_code == 409
    assert client.post(path, json=invoice(receipt, "INV-001", 1)).status_code == 409
    assert client.post(path, json=invoice(receipt, "Too-many", 5)).status_code == 422
    second = create(client, path, invoice(receipt, "INV-002", 4))
    assert client.post(path + "/" + second["id"] + "/post", json=change(1)).status_code == 200
    assert client.get(path).json()["billable"][0]["billable_quantity"] == 0
    assert movements(settings) == 1
    assert calculate(client, inputs)["evidence"]["id"] == plan["evidence"]["id"]
    assert export(client, inputs, plan).status_code == 200


def test_credits_reconcile_minor_units_and_allow_bounded_receipt_correction(client, trained, settings):
    inputs, _, _ = trained
    url, order, receipt = delivered(client, inputs["version"], 3)
    path = url + "/invoices"
    document = create(client, path, invoice(receipt, "INV", 3))
    original = path + "/" + document["id"]
    assert client.post(original + "/post", json=change(1)).status_code == 200
    correction = url + "/receipts/" + receipt["id"] + "/correct"
    body = payload(order, "REC-COR", 1, reason="Supplier return")
    assert client.post(correction, json=body).status_code == 409
    note = credit(document, "CR-001", 1)
    first = create(client, original + "/credit", note)
    assert create(client, original + "/credit", note) == first
    assert first["totals"]["total"] == "-2.01"
    assert movements(settings) == 1
    assert client.post(correction, json=body).status_code == 201
    assert client.post(original + "/credit", json=credit(document, "Too much", 3)).status_code == 422
    last = create(client, original + "/credit", credit(document, "CR-002", 2))
    assert last["totals"]["total"] == "-4.00"
    assert client.get(path).json()["billable"][0]["billable_quantity"] == 2


def test_invoice_currency_precision_and_unposted_receipt_rejected(client, trained):
    url, order = issued(client, trained[0]["version"])
    receipt = draft(client, url, payload(order, "Open receipt", 10))
    path = url + "/invoices"
    assert client.post(path, json=invoice(receipt, "D", 2)).status_code == 422
    assert post(client, url, receipt).status_code == 200
    for changes in ({"unit_cost": "2.001"}, {"tax": True}, {"discount": "4.01"}, {"quantity": False}):
        assert client.post(path, json=invoice(receipt, "D", 2, **changes)).status_code == 422
    assert client.post(path, json={**invoice(receipt, "D", 2), "currency": "JPY"}).status_code == 422


def test_concurrent_invoice_post_and_credit_serialize(client, trained):
    url, _, receipt = delivered(client, trained[0]["version"])
    path = url + "/invoices"
    invoices = [create(client, path, invoice(receipt, f"INV-{n}", 8)) for n in range(2)]
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda item: client.post(path + "/" + item["id"] + "/post", json=change(1)), invoices))
    assert sorted(item.status_code for item in results) == [200, 422]
    billed = next(item.json() for item in results if item.status_code == 200)
    notes = [credit(billed, f"CR-{n}", 6) for n in range(2)]
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda note: client.post(path + "/" + billed["id"] + "/credit", json=note), notes))
    assert sorted(item.status_code for item in results) == [201, 422]


def test_currency_minor_units_and_unsupported_scales():
    from decimal import Decimal

    import pytest
    from fastapi import HTTPException
    from stockwise.purchase_invoices import currency_quantum, currency_round

    assert currency_round(Decimal("2.5"), currency_quantum("JPY")) == Decimal("3")
    assert currency_round(Decimal("2.3455"), currency_quantum("KWD")) == Decimal("2.346")
    with pytest.raises(HTTPException, match="minor-unit"):
        currency_quantum("ZZZ")
