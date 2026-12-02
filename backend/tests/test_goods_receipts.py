from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from uuid import uuid4

from sqlalchemy import select

from stockwise.db import database_engine, utc_now
from stockwise.receipt_models import InventoryMovement
from sqlalchemy.orm import Session
from tests.test_ingestion import client, settings  # noqa: F401
from tests.test_purchase_orders import API, change, manual, setup
from tests.test_replenishment_export import calculate, export, trained  # noqa: F401


def issued(client, version, *, number="PO-RECEIVE"):
    supplier, term = setup(client, version)
    response = client.post(API, json=manual(version, supplier, term, order_number=number))
    assert response.status_code == 201, response.text
    url = API + "/" + response.json()["id"]
    response = client.post(url + "/transition", json=change(1, action="issue"))
    assert response.status_code == 200, response.text
    return url, response.json()


def payload(order, reference, quantity, **updates):
    return {"request_id": str(uuid4()), "delivery_reference": reference, "actual_date": utc_now().date().isoformat(),
            "lines": [{"order_line_id": order["lines"][0]["id"], "quantity": quantity}], **updates}


def draft(client, url, body):
    response = client.post(url + "/receipts", json=body)
    assert response.status_code == 201, response.text
    return response.json()


def post(client, url, receipt, request=None):
    return client.post(url + "/receipts/" + receipt["id"] + "/post",
                       json=request or change(receipt["revision"]))


def test_partial_complete_and_correction_preserve_planning_and_export(client, trained, settings):
    inputs, _, _ = trained
    old_plan = calculate(client, inputs)
    url, order = issued(client, inputs["version"])
    body = payload(order, "Delivery-001", 9)
    first = draft(client, url, body)
    assert draft(client, url, body) == first
    assert client.post(url + "/receipts", json={**body, "request_id": str(uuid4())}).status_code == 409
    assert client.post(url + "/receipts", json={**body, "actual_date": "2001-01-01", "request_id": str(uuid4())}).status_code == 422
    edited = client.put(url + "/receipts/" + first["id"], json={
        **payload(order, "Delivery-001", 8), "expected_revision": 1})
    assert edited.status_code == 200, edited.text
    first = edited.json()
    assert client.get(url).json()["lines"][0]["received_quantity"] == 0
    request = change(first["revision"])
    posted = post(client, url, first, request)
    assert posted.status_code == 200, posted.text
    assert post(client, url, first, request).json() == posted.json()
    assert post(client, url, first).status_code == 409
    assert client.put(url + "/receipts/" + first["id"], json={
        **payload(order, "Delivery-001", 1), "expected_revision": 3}).status_code == 409
    partial = client.get(url).json()
    assert partial["status"] == "partially_received"
    assert partial["lines"][0]["received_quantity"] == 8 and partial["lines"][0]["outstanding_quantity"] == 12
    assert client.get(API, params={"status": "partially_received"}).json()["rows"][0]["id"] == order["id"]
    assert client.post(url + "/receipts", json=payload(order, "Extra", 13)).status_code == 422
    second = draft(client, url, payload(order, "Delivery-002", 12))
    assert post(client, url, second).status_code == 200
    complete = client.get(url).json()
    assert complete["status"] == "received"
    assert client.post(url + "/transition", json=change(complete["revision"], action="cancel")).status_code == 409

    correct = url + "/receipts/" + first["id"] + "/correct"
    correction = payload(order, "Correction-001", 3, reason="Three units returned")
    response = client.post(correct, json=correction)
    assert response.status_code == 201, response.text
    assert client.post(correct, json=correction).json() == response.json()
    assert client.post(correct, json=payload(order, "Correction-002", 6, reason="Too many")).status_code == 422
    result = client.get(url).json()
    assert result["status"] == "partially_received" and result["lines"][0]["outstanding_quantity"] == 3
    assert calculate(client, inputs)["evidence"]["id"] == old_plan["evidence"]["id"]
    assert export(client, inputs, old_plan).status_code == 200

    engine = database_engine(settings.database_url)
    try:
        with Session(engine) as session:
            assert sorted(session.scalars(select(InventoryMovement.quantity_delta))) == [-3, 8, 12]
    finally:
        engine.dispose()


def test_concurrent_receipts_and_cancellation_protect_quantities(client, trained):
    inputs, _, _ = trained
    url, order = issued(client, inputs["version"])
    first = draft(client, url, payload(order, "A", 12))
    second = draft(client, url, payload(order, "B", 12))
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(lambda receipt: post(client, url, receipt), [first, second]))
    assert sorted(item.status_code for item in responses) == [200, 422]
    current = client.get(url).json()
    assert current["lines"][0]["received_quantity"] == 12
    cancelled = client.post(url + "/transition", json=change(current["revision"], action="cancel"))
    assert cancelled.status_code == 200, cancelled.text
    line = cancelled.json()["lines"][0]
    assert line["outstanding_quantity"] == 0 and line["cancelled_quantity"] == 8 and line["received_quantity"] == 12
    assert client.post(url + "/receipts", json=payload(order, "Later", 1)).status_code == 409
    posted = next(item.json() for item in responses if item.status_code == 200)
    correction = client.post(url + "/receipts/" + posted["id"] + "/correct",
                             json=payload(order, "Correction-after-cancel", 2, reason="Count correction"))
    assert correction.status_code == 201, correction.text
    order = client.get(url).json()
    assert order["status"] == "cancelled" and order["lines"][0]["outstanding_quantity"] == 0


def test_receipt_rejects_invalid_line_quantities_dates_and_cross_order_ids(client, trained):
    inputs, _, _ = trained
    url, order = issued(client, inputs["version"])
    for quantity in (True, 0, -2, 1.5):
        assert client.post(url + "/receipts", json=payload(order, "Invalid", quantity)).status_code == 422
    assert client.post(url + "/receipts", json=payload(order, "Future", 1,
        actual_date=(utc_now().date() + timedelta(days=1)).isoformat())).status_code == 422
    assert client.post(url + "/receipts", json=payload(order, "Wrong", 1,
        lines=[{"order_line_id": str(uuid4()), "quantity": 1}])).status_code == 422
