"""Integrated Phase 6 release fixture, usable on disposable SQLite and PostgreSQL."""
from datetime import timedelta
from uuid import uuid4

from sqlalchemy.orm import Session

from stockwise.db import database_engine, utc_now
from stockwise.monitoring import tick
from stockwise.monitoring_models import MonitoringSchedule
from stockwise.reporting import tick_report
from tests.test_decisions import review_body
from tests.test_goods_receipts import draft, issued, payload, post
from tests.test_ingestion import client, settings  # noqa: F401
from tests.test_inventory_snapshots import activate_sales, selection
from tests.test_purchase_invoices import create, invoice
from tests.test_purchase_orders import change

KEY = {"product": "A", "store": "N"}


def successful(response, status=200):
    assert response.status_code == status, response.text
    return response.json()


def test_integrated_operational_workflow(client, settings):
    now = utc_now()
    last = now.date() - timedelta(days=1)
    sales = "date,sku,store,units,price,inventory\n" + "".join(
        f"{last - timedelta(days=offset)},A,N,10,3,0\n" for offset in range(21, -1, -1))
    version = activate_sales(client, sales)["version"]
    run = successful(client.post("/api/models/runs", json={"version": version, **KEY}), 202)
    forecast = {"version": version, **KEY, "run_id": run["id"], "model": "naive", "horizon": 30}
    assert successful(client.post("/api/forecasts/save", json=forecast))["saved"]
    initial = successful(client.post("/api/command-center", json=KEY))
    assert initial["metrics"]["stockout_exposure"]["value"] == 300
    assert initial["alerts"]["counts"]["critical"] == 0
    successful(client.put("/api/monitoring", json={"enabled": True, **KEY}))
    engine = database_engine(settings.database_url)
    processed, artifacts = settings.storage / "processed", settings.storage / "models"
    with Session(engine) as session, session.begin():
        session.get(MonitoringSchedule, 1).next_at = now - timedelta(minutes=1)
    tick(engine, processed, artifacts)
    job, = successful(client.get("/api/monitoring"))["history"]
    assert job["trigger"] == "scheduled" and job["result"]["alerts"]["opened"] >= 1
    alerts = successful(client.get("/api/alerts", params={**KEY, "category": "stockout"}))["rows"]
    assert len(alerts) == 1
    successful(client.post("/api/monitoring/run"), 202)
    tick(engine, processed, artifacts)
    assert successful(client.get("/api/monitoring"))["history"][0]["result"]["alerts"]["opened"] == 0

    def proposal():
        scope = {**KEY, "kind": "purchase"}
        evidence = successful(client.post("/api/decisions/preview", json=scope))
        assert evidence["monitoring_run"] is not None and evidence["evidence"]["criteria"]["alerts"]
        return successful(client.post("/api/decisions", json={
            "scope": scope, "revision": evidence["revision"], "request_key": str(uuid4()),
        }), 201)

    stale = proposal()
    stock = successful(client.post("/api/inventory-snapshots", json={
        "version": version, "source": "manual", "rows": [{**KEY, "units": 1}],
    }), 201)
    assert selection(client, version, stock["id"]).status_code == 200
    stale_result = successful(client.post(f"/api/decisions/{stale['id']}/review", json=review_body(stale)), 409)
    assert stale_result["decision"]["status"] == "superseded"
    pending = proposal()
    assert successful(client.post("/api/command-center", json=KEY))["pending_decisions"] == 1
    approved = successful(client.post(f"/api/decisions/{pending['id']}/review", json=review_body(pending)))
    assert approved["status"] == "approved" and not successful(client.get("/api/purchase-orders"))["rows"]
    endpoint = "/api/operations/outcomes/" + approved["id"]
    assert successful(client.get(endpoint))["outcome"] == "approved"
    order_url, order = issued(client, version)
    evidence = successful(client.post(endpoint, json={"order_number": order["order_number"], "reason": "Reviewed issued line"}))
    assert evidence["outcome"] == "executed"
    received = successful(post(client, order_url, draft(client, order_url, payload(order, "Phase 6 receipt", 8))))
    billed = create(client, order_url + "/invoices", invoice(received, "Phase-6-invoice", 6))
    successful(client.post(f"{order_url}/invoices/{billed['id']}/post", json=change(1)))
    observed = successful(client.get(endpoint))
    assert observed["outcome"] == "observed" and observed["evidence"]["net_received_units"] == 8
    assert observed["evidence"]["net_invoice_variance"] == "-0.01"

    successful(client.put("/api/reports/schedules/daily", json={
        **KEY, "currency": "USD", "confirmed_sales_currency": True,
    }))
    report = successful(client.post("/api/reports/schedules/daily/run"), 202)
    tick_report(engine, processed, artifacts, cadence="daily")
    report_url = f"/api/reports/{report['id']}"
    published = successful(client.get(report_url))
    assert next(row for row in published["metrics"] if row["metric"] == "recorded_revenue")["value"] == 30
    assert published["purchasing"]["orders"] == 1
    scoped = successful(client.get("/api/operations", params=KEY))
    assert {"alert", "monitoring", "decision", "procurement", "outcome", "report"} <= {row["category"] for row in scoped["rows"]}
    assert successful(client.get("/api/operations", params={**KEY, "store": "n"}))["rows"] == []
    activate_sales(client, sales.replace(",10,3,0", ",20,3,0"))
    assert successful(client.get(report_url)) == published
    engine.dispose()
