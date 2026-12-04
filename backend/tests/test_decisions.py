from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from uuid import uuid4

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from stockwise import decision_api, decision_evidence
from stockwise.db import database_engine, utc_now
from stockwise.purchase_models import PurchaseOrder
from tests.test_alerts import row
from tests.test_ingestion import client, settings  # noqa: F401
from tests.test_inventory_snapshots import activate_sales

API = "/api/decisions"


@pytest.fixture
def source(client, monkeypatch):
    version = activate_sales(client, "date,sku,store,units\n2025-01-01,0001,North,4\n")["version"]
    today = utc_now().date()
    donor = row(today, stock=50, excess=25, unmet=0, supply_revision="north",
                monitoring={"demand": {"status": "detected"}})
    recipient = row(today, store="South", supply_revision="south")
    records = [donor, recipient]
    monkeypatch.setattr(decision_evidence, "dashboard_report", lambda *_: {
        "dataset": {"version": version}, "rows": records, "recommendations": [],
    })
    return donor, recipient


def proposal(client, kind="supplier", store="North", **extra):
    scope = {"kind": kind, "product": "0001", "store": store, **extra}
    result = client.post(API + "/preview", json=scope)
    assert result.status_code == 200, result.text
    return {"scope": scope, "revision": result.json()["revision"], "request_key": str(uuid4())}


def review_body(item, status="approved"):
    return {"status": status, "reason": "Evidence reviewed", "revision": item["revision"], "request_key": str(uuid4())}


@pytest.mark.parametrize(("kind", "store", "extra"), [
    ("supplier", "North", {}), ("purchase", "South", {}), ("excess_stock", "North", {}),
    ("transfer", "North", {"destination_store": "South"}), ("model_review", "North", {}),
])
def test_supported_proposals_and_exact_scope(client, source, kind, store, extra):
    body = proposal(client, kind, store, **extra)
    created = client.post(API, json=body)
    assert created.status_code == 201, created.text
    assert created.json()["scope"]["store"] == store
    assert created.json()["impact"] or kind == "model_review"
    assert client.post(API + "/preview", json={**body["scope"], "store": store.lower()}).status_code == 422
    assert client.post(API + "/preview", json={**body["scope"], "store": None}).status_code == 422
    assert len(client.get(API, params={"status": "pending", "store": store, "kind": kind}).json()["rows"]) == 1


def test_concurrent_creation_and_approval_are_idempotent(client, source, settings):
    body = proposal(client)
    with ThreadPoolExecutor(max_workers=4) as workers:
        created = list(workers.map(lambda _: client.post(API, json=body), range(4)))
    assert all(result.status_code == 201 for result in created), [result.text for result in created]
    item = created[0].json()
    assert all(result.json() == item for result in created)
    assert client.post(API, json={**body, "request_key": str(uuid4())}).status_code == 409
    path = API + "/" + item["id"]
    approval = review_body(item)
    with ThreadPoolExecutor(max_workers=4) as workers:
        responses = list(workers.map(lambda _: client.post(path + "/review", json=approval), range(4)))
    assert all(result.status_code == 200 for result in responses), [result.text for result in responses]
    assert client.post(path + "/review", json={**approval, "status": "rejected"}).status_code == 409
    assert [event["status"] for event in client.get(path).json()["history"]] == ["pending", "approved"]
    engine = database_engine(settings.database_url)
    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(PurchaseOrder)) == 0
    engine.dispose()


def test_stale_and_tampered_evidence_block_approval_and_allow_updated_proposal(client, source):
    body = proposal(client, "transfer", destination_store="South")
    assert client.post(API, json={**body, "revision": "0" * 64}).status_code == 409
    item = client.post(API, json=body).json()
    path = API + "/" + item["id"]
    assert client.post(path + "/review", json={**review_body(item), "revision": "0" * 64}).status_code == 409
    assert client.get(path).json()["status"] == "pending"
    source[1]["supply_revision"] = "changed-receipt"
    approve = review_body(item)
    for _ in range(2):
        response = client.post(path + "/review", json=approve)
        assert response.status_code == 409 and response.json()["decision"]["status"] == "superseded"
    assert [event["status"] for event in client.get(path).json()["history"]] == ["pending", "superseded"]
    updated = client.post(API, json=proposal(client, "transfer", destination_store="South")).json()
    assert updated["revision"] != item["revision"]
    assert client.post(API + "/" + updated["id"] + "/review", json=review_body(updated, "rejected")).json()["status"] == "rejected"


def test_expires_and_excludes_expired_from_pending_count(client, source, monkeypatch):
    now = utc_now()
    monkeypatch.setattr(decision_api, "utc_now", lambda: now)
    item = client.post(API, json=proposal(client)).json()
    assert client.post("/api/command-center", json={}).json()["pending_decisions"] == 1
    monkeypatch.setattr(decision_api, "utc_now", lambda: now + timedelta(hours=24))
    assert not client.get(API, params={"status": "pending"}).json()["rows"]
    assert len(client.get(API, params={"status": "expired"}).json()["rows"]) == 1
    path = API + "/" + item["id"]
    assert client.post(path + "/review", json=review_body(item)).json()["decision"]["status"] == "expired"
    assert client.post("/api/command-center", json={}).json()["pending_decisions"] == 0


def test_updated_proposal_supersedes_pending_and_concurrent_reviews_close_once(client, source):
    item = client.post(API, json=proposal(client)).json()
    source[0]["supply_revision"] = "new-order-revision"
    replacement = client.post(API, json=proposal(client)).json()
    assert client.get(API + "/" + item["id"]).json()["history"][-1]["status"] == "superseded"
    path = API + "/" + replacement["id"]
    reviews = [review_body(replacement, status) for status in ("approved", "rejected")]
    with ThreadPoolExecutor(max_workers=2) as workers:
        results = list(workers.map(lambda body: client.post(path + "/review", json=body), reviews))
    assert sorted(response.status_code for response in results) == [200, 409]
    assert len(client.get(path).json()["history"]) == 2


def test_saved_evidence_tampering_is_blocked(client, source, settings):
    from stockwise.decision_models import Decision

    item = client.post(API, json=proposal(client)).json()
    engine = database_engine(settings.database_url)
    with Session(engine) as session, session.begin():
        saved = session.get(Decision, item["id"])
        saved.evidence = {**saved.evidence, "action": "unverified quantity"}
    response = client.post(API + "/" + item["id"] + "/review", json=review_body(item))
    assert response.status_code == 409 and response.json()["decision"]["status"] == "superseded"
    engine.dispose()
