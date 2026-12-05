from dataclasses import replace

from tests.isolation import LoopbackClient as TestClient
from sqlalchemy import URL
from sqlalchemy.orm import Session

from tests.isolation import create_app
from stockwise.config import Settings
from stockwise.db import ScenarioRun, database_engine
from stockwise.release import MAX_JSON_BYTES
from tests.test_ingestion import activate, client, settings, upload, validate  # noqa: F401


def test_health_headers_and_validation_redaction(client):
    assert client.get("/api/health/live").json() == {"status": "alive"}
    ready = client.get("/api/health/ready")
    assert ready.status_code == 200 and ready.json()["status"] == "ready"
    assert ready.headers["cache-control"] == "no-store"
    assert ready.headers["x-content-type-options"] == "nosniff"
    assert len(ready.headers["x-request-id"]) == 32
    issue = client.post("/api/models/runs", json={"version": "DO_NOT_ECHO"})
    assert issue.status_code == 422
    assert "DO_NOT_ECHO" not in issue.text and set(issue.json()["detail"][0]) == {"loc", "msg", "type"}


def test_json_limit_checks_content_length_and_streaming(client):
    headers = {"Content-Type": "application/json"}
    large = b"x" * (MAX_JSON_BYTES + 1)
    assert client.post("/api/scenarios/simulate", headers=headers, content=large).status_code == 413
    chunks = iter([b"x" * MAX_JSON_BYTES, b"x"])
    assert client.post("/api/scenarios/simulate", headers=headers, content=chunks).status_code == 413


def test_public_mode_preserves_read_routes_and_does_not_persist_previews(client, settings):
    draft = upload(client, b"date,sku,units\n2025-01-01,A,2\n")
    reviewed = validate(client, draft, draft["preview"]["suggested_mapping"])
    assert activate(client, reviewed).status_code == 200
    with TestClient(create_app(replace(settings, read_only=True))) as public:
        assert public.get("/api/health/ready").status_code == 200
        assert public.get("/api/capabilities").json() == {"read_only": True}
        assert public.get("/openapi.json").status_code == 404
        for path in ("/api/alerts", "/api/monitoring", "/api/decisions", "/api/reports",
                     "/api/reports/schedules", "/api/operations", "/api/operations/csv"):
            assert public.get(path).status_code == 403
        assert public.get(f"/api/datasets/{draft['id']}/original").status_code == 403
        for path in [
            "/api/command-center", "/api/alerts/evaluate", "/api/monitoring/run", "/api/decisions",
            "/api/reports/schedules/daily/run", f"/api/operations/outcomes/{draft['id']}",
            "/api/datasets", f"/api/datasets/{draft['id']}/activate", "/api/models/runs",
            f"/api/datasets/{draft['id']}/remap", "/api/forecasts/save",
            f"/api/models/runs/{draft['id']}/selection", f"/api/scenarios/{draft['id']}/save",
        ]:
            assert public.post(path, json={}).status_code == 403
        assert public.post("/api/analytics/demand", json={}).status_code == 200
        request = {"version": 1, "baseline": {"lead_days": 7, "review_days": 7},
                   "modified": {"lead_days": 8, "review_days": 7}}
        snapshot = public.post("/api/scenarios/simulate", json=request)
        assert snapshot.status_code == 200 and snapshot.json()["result"]["days"] == 30
        assert public.get("/api/scenarios").json()["saved"] == []
    engine = database_engine(settings.database_url)
    with Session(engine) as session:
        assert session.get(ScenarioRun, snapshot.json()["id"]) is None
    engine.dispose()


def test_postgres_secret_parsing_and_configuration_validation(tmp_path, monkeypatch):
    monkeypatch.delenv("STOCKWISE_DATABASE_URL", raising=False)
    secret = tmp_path / "secret"
    secret.write_text("test-%:@/?#-fixture\n", encoding="utf-8")
    monkeypatch.setenv("STOCKWISE_DB_HOST", "db")
    monkeypatch.setenv("STOCKWISE_DB_PASSWORD_FILE", str(secret))
    from sqlalchemy.engine import make_url
    parsed: URL = make_url(Settings.from_environment().database_url)
    assert parsed.password == "test-%:@/?#-fixture" and parsed.host == "db"
    monkeypatch.setenv("STOCKWISE_READ_ONLY", "typo")
    import pytest
    with pytest.raises(ValueError, match="STOCKWISE_READ_ONLY"):
        Settings.from_environment()
