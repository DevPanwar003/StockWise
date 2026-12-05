from concurrent.futures import ThreadPoolExecutor
from datetime import date

from tests.isolation import LoopbackClient as TestClient

from stockwise import alert_api
from stockwise.alert_engine import AlertRules, observations
from stockwise.db import utc_now
from tests.test_ingestion import client, settings  # noqa: F401
from tests.test_inventory_snapshots import activate_sales
from tests.isolation import create_app

API = "/api/alerts"


def row(today, **updates):
    return {"product": "0001", "store": "North", "stock_date": today.isoformat(),
            "forecast_origin": today.isoformat(), "assessment_date": today.isoformat(),
            "stock_source": "ledger", "stock_observed": True, "forecast_ready": True,
            "unmet": 40, "excess": 0, "overdue_days": 8, "first_unmet_day": 2,
            "flags": [], "stock": 10, "monitoring": {}, "dead_evidence": True,
            "purchasing_overlap": False, **updates}


def test_severity_rules_and_unknown_signals():
    today = date(2025, 1, 1)
    values = row(today)
    findings = {name: (detected, severity, evidence)
                for name, detected, severity, evidence in observations(values, today, AlertRules())}
    assert findings["stockout"][:2] == (True, "critical")
    assert findings["supplier_delay"][:2] == (True, "high")
    assert findings["stockout"][2]["impact"]["estimated"]
    assert findings["demand_drift"][0] is None
    modified = AlertRules(critical_stockout_days=1, high_unmet_units=50, high_delay_days=10)
    assert next(observations(values, today, modified))[:3] == ("stockout", True, "medium")


def test_alert_history_scope_acknowledgement_recovery_and_recurrence(client, settings, monkeypatch):
    version = activate_sales(client, "date,sku,store,units\n2025-01-01,0001,North,4\n")["version"]
    state = row(utc_now().date(), overdue_days=0)
    monkeypatch.setattr(alert_api, "dashboard_report", lambda *args: {"dataset": {"version": version}, "rows": [state]})
    path = API + "/evaluate"
    with ThreadPoolExecutor(max_workers=2) as executor:
        responses = list(executor.map(lambda _: client.post(path, json={}), range(2)))
    assert sorted(item.json()["opened"] for item in responses) == [0, 1], [item.text for item in responses]
    selected, = client.get(API, params={"product": "0001", "store": "North", "severity": "critical"}).json()["rows"]
    assert not client.get(API, params={"store": "north"}).json()["rows"]
    path_id = API + "/" + selected["id"]
    transition = {"status": "acknowledged", "reason": "Reviewing"}
    for _ in range(2):
        assert client.post(path_id + "/transition", json=transition).status_code == 200
    state["unmet"] = None
    assert client.post(path, json={}).json()["resolved"] == 0
    assert client.get(path_id).json()["status"] == "acknowledged"
    state["unmet"] = 0
    assert client.post(path, json={}).json()["resolved"] == 1
    state["unmet"] = 40
    assert client.post(path, json={}).json()["opened"] == 1
    second, = client.get(API, params={"status": "open", "category": "stockout"}).json()["rows"]
    assert second["occurrence"] == 2 and second["id"] != selected["id"]
    assert client.post(API + "/" + second["id"] + "/transition",
                       json={"status": "dismissed", "reason": "Reviewed elsewhere"}).status_code == 200
    assert client.post(path, json={}).json()["opened"] == 0
    with TestClient(create_app(settings)) as reopened:
        history = reopened.get(path_id).json()["history"]
        assert [event["state"] for event in history] == ["open", "acknowledged", "resolved"]
        assert reopened.get(API + "/" + second["id"]).json()["status"] == "dismissed"


def test_live_evaluation_populates_command_center_without_mutating_stock(client):
    activate_sales(client, "date,sku,store,units,inventory\n2025-01-01,0001,North,4,12\n")
    before = client.get("/api/datasets").json()["active"]["sha256"]
    result = client.post(API + "/evaluate", json={"product": "0001", "store": "North"})
    assert result.status_code == 200 and result.json()["opened"] == 1, result.text
    data = client.post("/api/command-center", json={"product": "0001", "store": "North"}).json()
    assert data["alerts"]["counts"]["medium"] == 1
    assert data["alerts"]["priority"][0]["category"] == "stale_evidence"
    assert client.get("/api/datasets").json()["active"]["sha256"] == before
