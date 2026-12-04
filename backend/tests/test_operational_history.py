from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from uuid import uuid4

from sqlalchemy.orm import Session

from stockwise.alert_models import Alert, AlertEvent
from stockwise.db import ModelRun, database_engine, utc_now
from stockwise.decision_models import Decision, DecisionEvent
from tests.test_goods_receipts import draft, issued, payload, post
from tests.test_ingestion import client, settings  # noqa: F401
from tests.test_inventory_snapshots import activate_sales
from tests.test_purchase_invoices import create, credit, invoice
from tests.test_purchase_orders import change

API = "/api/operations"


def seed_decision(engine, version, product="A", store="N", state="approved"):
    identifier = str(uuid4())
    now = utc_now()
    with Session(engine) as session, session.begin():
        session.add(Decision(id=identifier, identity=identifier, revision=identifier, version=version,
                             product=product, store=store, kind="purchase", status=state,
                             evidence={"impact": {"value": 15, "unit": "projected units"}},
                             created_at=now - timedelta(hours=2), expires_at=now + timedelta(hours=22)))
        session.flush()
        session.add(DecisionEvent(decision_id=identifier, status=state, reason="Evidence reviewed",
                                  created_at=now - timedelta(hours=1)))
    return identifier


def check_purchase_outcome(client, settings):
    version = activate_sales(client, "date,sku,store,units\n2025-01-01,A,N,4\n")["version"]
    engine = database_engine(settings.database_url)
    identifier = seed_decision(engine, version)
    endpoint = API + "/outcomes/" + identifier
    assert client.get(endpoint).json()["outcome"] == "approved"
    order_url, order = issued(client, version)
    body = {"order_number": order["order_number"], "reason": "Matched procurement evidence"}
    wrong_scope = seed_decision(engine, version, store="n")
    assert client.post(API + "/outcomes/" + wrong_scope, json=body).status_code == 409
    with ThreadPoolExecutor(max_workers=3) as workers:
        submissions = list(workers.map(lambda _: client.post(endpoint, json=body), range(3)))
    assert all(result.status_code == 200 for result in submissions), [result.text for result in submissions]
    assert all(result.json()["outcome"] == "executed" for result in submissions)
    duplicate = seed_decision(engine, version)
    assert client.post(API + "/outcomes/" + duplicate, json=body).status_code == 409
    receipt = draft(client, order_url, payload(order, "Operational partial", 8))
    posted = post(client, order_url, receipt)
    assert posted.status_code == 200, posted.text
    inv_path = order_url + "/invoices"
    document = create(client, inv_path, invoice(posted.json(), "Invoice-OPS", 6))
    document_url = inv_path + "/" + document["id"]
    assert client.post(document_url + "/post", json=change(1)).status_code == 200
    assert client.post(document_url + "/credit", json=credit(document, "Credit-OPS", 1)).status_code == 201
    result = client.get(endpoint).json()
    assert result["outcome"] == "observed"
    evidence = result["evidence"]
    assert evidence["net_received_units"] == 8 and evidence["committed_units"] == 20
    assert evidence["invoice_evidence"]["net_units"] == 5 and evidence["agreed_cost_for_invoiced_units"] == "10.00"
    assert evidence["net_invoice_variance"] == "-0.01"
    scoped = client.get(API, params={"category": "procurement", "product": "A", "store": "N"})
    assert scoped.status_code == 200, scoped.text
    assert {"issued", "receipt_posted", "invoice_posted", "invoice_credit"} <= {row["state"] for row in scoped.json()["rows"]}
    assert client.get(API, params={"category": "procurement", "product": "A", "store": "n"}).json()["rows"] == []
    engine.dispose()


def test_verified_outcome_link_and_observed_partial_receipt_and_credit(client, settings):
    check_purchase_outcome(client, settings)


def test_timeline_metrics_pagination_and_formula_safe_export(client, settings):
    version = activate_sales(client, "date,sku,units\n2025-01-01,A,4\n")["version"]
    engine = database_engine(settings.database_url)
    seed_decision(engine, version, product="=A", store=None)
    seed_decision(engine, version, product="=A", store=None, state="rejected")
    now = utc_now() - timedelta(days=1)
    with Session(engine) as session, session.begin():
        alert = Alert(id=str(uuid4()), identity="exact", occurrence=2, dataset_version=version,
                      product="=A", store=None, category="stockout", severity="high", status="resolved",
                      evidence={}, opened_at=now - timedelta(hours=3), last_seen=now)
        session.add(alert)
        session.flush()
        session.add_all([
            AlertEvent(alert_id=alert.id, state="open", actor="evaluation", reason="Detected",
                       evidence={}, created_at=alert.opened_at),
            AlertEvent(alert_id=alert.id, state="acknowledged", actor="local operator", reason="Seen",
                       evidence={}, created_at=now - timedelta(hours=2)),
            AlertEvent(alert_id=alert.id, state="resolved", actor="evaluation", reason="Cleared",
                       evidence={}, created_at=now),
        ])
        session.add_all(AlertEvent(alert_id=alert.id, state="resolved", actor="evaluation", reason="Repeated audit",
                                   evidence={}, created_at=now) for _ in range(50))
        session.add(ModelRun(id=str(uuid4()), dataset_version=version, product="=A", store=None, seed=1,
                             pipeline_version="fixture", status="completed", finished_at=now,
                             result={"recommended": "naive", "models": [{"model": "naive", "artifact_version": "verified",
                               "test_points": [{"date": "2025-01-01", "actual": 4, "forecast": 2}]}]}))
    response = client.get(API, params={"product": "=A"})
    assert response.status_code == 200, response.text
    history = response.json()
    assert len(history["rows"]) == 50 and history["next_offset"] == 50
    tail = client.get(API, params={"product": "=A", "offset": 50}).json()
    assert len(tail["rows"]) == 5 and tail["next_offset"] is None
    cohort = history["summary"]["alert_cohort"]
    assert cohort["recurrent"] == 1 and cohort["response"]["seconds"] == 3600
    assert cohort["resolution"]["seconds"] == 10800
    assert history["summary"]["approvals"]["rate"] == .5
    assert history["forecast"]["rows"][0]["mae"] == 2
    assert client.get(API, params={"product": "=a"}).json()["rows"] == []
    assert client.get(API, params={"start": "2025-01-01", "end": "2025-01-02"}).json()["rows"] == []
    assert '"\'=A"' in client.get(API + "/csv", params={"product": "=A"}).text
    engine.dispose()
