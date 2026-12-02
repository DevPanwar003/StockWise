from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from uuid import uuid4

from stockwise.db import utc_now
from tests.test_ingestion import client, settings  # noqa: F401
from tests.test_replenishment_export import calculate, export, inventory, selection, trained  # noqa: F401
from tests.test_supplier_management import create_supplier, mapping, quote

API = "/api/purchase-orders"


def setup(client, version, **changes):
    s = create_supplier(client)
    assert mapping(client, version, "A", "N", "A-N").status_code == 201
    response = client.post(f"/api/suppliers/{s['id']}/items", json=quote(
        "A-N", **{"pack_size": 10, "minimum_order": 10, "max_order": 1000, "unit_cost": "2.00", **changes}))
    assert response.status_code == 201, response.text
    return s, response.json()


def manual(version, s, term, **overrides):
    return {"request_id": str(uuid4()), "version": version, "supplier_id": s["id"], "currency": "USD",
            "order_number": "000009", "lines": [{**line(term), "quantity": 20}], **overrides}


def line(term):
    return {"term_id": term["id"], "promised_date": (utc_now().date() + timedelta(days=10)).isoformat()}


def change(revision, **overrides):
    return {"request_id": str(uuid4()), "expected_revision": revision, **overrides}


def test_draft_lifecycle_idempotency_and_frozen_terms(client, trained):
    inputs, _, _ = trained
    supplier, term = setup(client, inputs["version"])
    draft = manual(inputs["version"], supplier, term)
    first = client.post(API, json=draft)
    assert first.status_code == 201, first.text
    order = first.json()
    assert order["status"] == "draft" and order["total"] == "40.00"
    assert client.post(API, json=draft).json() == order
    assert client.post(API, json={**draft, "order_number": "Different"}).status_code == 409
    assert client.post(API, json={**draft, "request_id": str(uuid4())}).status_code == 409
    assert client.get(API, params={"status": "draft"}).json()["rows"][0]["order_number"] == "000009"
    t = client.put(f"/api/suppliers/{supplier['id']}/items/{term['id']}", json=quote("A-N", unit_cost="17.00"))
    assert t.status_code == 200
    url = API + "/" + order["id"]
    edited = client.put(url, json=change(1, lines=[{**line(term), "quantity": 30}])).json()
    assert edited["total"] == "60.00" and edited["lines"][0]["quoted_unit_cost"] == "2.00"
    issued = client.post(url + "/transition", json=change(2, action="issue"))
    assert issued.status_code == 200, issued.text
    assert client.put(url, json=change(3, lines=draft["lines"])).status_code == 409
    cancelled = client.post(url + "/transition", json=change(3, action="cancel"))
    assert cancelled.json()["status"] == "cancelled"
    assert [event["kind"] for event in client.get(url).json()["events"]] == ["created", "edited", "issued", "cancelled"]


def test_cost_quantity_scope_currency_and_promised_date_validation(client, trained):
    inputs, _, _ = trained
    supplier, term = setup(client, inputs["version"])
    body = manual(inputs["version"], supplier, term)
    for patch in ({"quantity": True}, {"quantity": 11}, {"unit_cost": True}, {"unit_cost": "2.005"}, {"promised_date": 100}):
        assert client.post(API, json={**body, "lines": [{**body["lines"][0], **patch}]}).status_code == 422
    assert client.post(API, json={**body, "currency": "EUR"}).status_code == 422
    assert client.post(API, json={**body, "lines": body["lines"] * 2}).status_code == 422
    old = client.post(API, json={**body, "lines": [{**body["lines"][0], "promised_date": "2000-01-01"}]}).json()
    assert client.post(API + "/" + old["id"] + "/transition", json=change(1, action="issue")).status_code == 422


def test_conversion_revalidates_receipt_and_prevents_duplicate_purchase(client, trained):
    inputs, snapshot, _ = trained
    supplier, term = setup(client, inputs["version"])
    plan = calculate(client, inputs)
    purchase = {key: value for key, value in manual(inputs["version"], supplier, term).items() if key != "version"}
    purchase["lines"] = [line(term)]
    payload = {"inputs": inputs, "evidence": plan["evidence"], "purchase": purchase}
    url = "/api/replenishment/convert"
    assert client.post(url, json={**payload, "evidence": {**plan["evidence"], "signature": "a" * 64}}).status_code == 409
    newer = inventory(client, inputs["version"], 22)
    assert selection(client, inputs["version"], newer, expected=snapshot).status_code == 200
    assert client.post(url, json=payload).json()["detail"]["code"] == "inventory_changed"
    plan = calculate(client, inputs)
    payload["evidence"] = plan["evidence"]
    submissions = [{**payload, "purchase": {**purchase, "request_id": str(uuid4()), "order_number": f"CONV-{n}"}}
                   for n in range(2)]
    with ThreadPoolExecutor(max_workers=2) as workers:
        attempts = list(workers.map(lambda request: client.post(url, json=request), submissions))
    assert sorted(reply.status_code for reply in attempts) == [201, 409], [reply.text for reply in attempts]
    winner = next(index for index, reply in enumerate(attempts) if reply.status_code == 201)
    order = attempts[winner].json()
    assert client.post(url, json=submissions[winner]).json() == order
    altered = {**submissions[winner], "inputs": {**inputs, "review_days": inputs["review_days"] + 1}}
    assert client.post(url, json=altered).status_code == 409
    assert order["lines"][0]["quantity"] == plan["rows"][0]["planned_units"]
    assert order["source_plan_id"] == plan["evidence"]["id"]
    events = client.get(API + "/" + order["id"]).json()["events"]
    assert [item["kind"] for item in events] == ["converted"]
    assert calculate(client, inputs)["evidence"]["id"] == plan["evidence"]["id"]
    assert export(client, inputs, plan).status_code == 200


def test_concurrent_issuance_records_one_transition(client, trained):
    inputs, _, _ = trained
    supplier, term = setup(client, inputs["version"])
    result = client.post(API, json=manual(inputs["version"], supplier, term))
    assert result.status_code == 201, result.text
    url = API + "/" + result.json()["id"]
    with ThreadPoolExecutor(max_workers=2) as workers:
        responses = list(workers.map(lambda _: client.post(url + "/transition", json=change(1, action="issue")), range(2)))
    assert sorted(response.status_code for response in responses) == [200, 409]
    assert [event["kind"] for event in client.get(url).json()["events"]] == ["created", "issued"]
