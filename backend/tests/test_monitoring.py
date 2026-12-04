from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

from sqlalchemy.orm import Session

from stockwise import monitoring
from stockwise.db import ModelRun, PlanningForecast, database_engine, utc_now
from stockwise.monitoring_models import MonitoringRun, MonitoringSchedule
from stockwise.monitoring_refresh import refresh_candidate
from stockwise.planning_forecasts import series_id
from tests.test_alerts import row
from tests.test_ingestion import client, settings  # noqa: F401
from tests.test_inventory_snapshots import activate_sales


def concurrent_claims(engine, now):
    with ThreadPoolExecutor(max_workers=6) as workers:
        claims = list(workers.map(lambda _: monitoring.claim(engine, now), range(6)))
    return [item for item in claims if item is not None]


def test_schedule_recovers_expired_lease_and_coalesces_missed_runs(settings):
    engine = database_engine(settings.database_url)
    now = utc_now()
    with Session(engine) as session, session.begin():
        schedule = session.get(MonitoringSchedule, 1)
        schedule.configuration = {"enabled": True, "interval_minutes": 1, "product": "0001"}
        schedule.next_at = now - timedelta(days=5)
    (identifier, token, config), = concurrent_claims(engine, now)
    assert config.product == "0001"
    expired = now + monitoring.LEASE
    assert monitoring.claim(engine, expired) is None
    assert monitoring.claim(engine, expired + timedelta(seconds=29)) is None
    (same_id, next_token, _), = concurrent_claims(engine, expired + timedelta(seconds=30))
    assert same_id == identifier and token != next_token
    with Session(engine) as session:
        run = session.get(MonitoringRun, identifier)
        assert run.attempts == 2
        assert not monitoring.owns(run, token, expired)
        assert monitoring.utc(session.get(MonitoringSchedule, 1).next_at) == now + timedelta(minutes=1)
    engine.dispose()


def test_run_now_duplicates_and_bounded_failure(client, settings, monkeypatch):
    engine = database_engine(settings.database_url)
    assert client.put("/api/monitoring", json={"interval_minutes": True}).status_code == 422
    assert client.put("/api/monitoring", json={"enabled": True, "interval_minutes": 15}).status_code == 200
    assert client.get("/api/monitoring").json()["next_at"]
    client.put("/api/monitoring", json={"enabled": False, "product": "0001"})
    assert client.get("/api/monitoring").json()["next_at"] is None
    with ThreadPoolExecutor(max_workers=4) as workers:
        responses = list(workers.map(lambda _: client.post("/api/monitoring/run"), range(4)))
    assert all(response.status_code == 202 for response in responses)
    assert len({response.json()["id"] for response in responses}) == 1

    def broken(*args):
        raise ValueError("private evidence stays out of public history")

    monkeypatch.setattr(monitoring, "dashboard_report", broken)
    now = utc_now()
    for seconds, expected in ((0, "retrying"), (30, "retrying"), (90, "failed")):
        monitoring.tick(engine, settings.storage / "processed", settings.storage / "models",
                        clock=lambda: now + timedelta(seconds=seconds))
        run, = client.get("/api/monitoring").json()["history"]
        assert run["status"] == expected and "private" not in run["error"]
    assert run["attempts"] == 3 and run["ended_at"]
    engine.dispose()


def test_monitor_publishes_alerts_once_per_occurrence_and_discloses_partial(client, settings, monkeypatch):
    version = activate_sales(client, "date,sku,store,units\n2025-01-01,0001,North,4\n")["version"]
    engine = database_engine(settings.database_url)
    checked = row(utc_now().date())
    report = {"dataset": {"version": version}, "rows": [checked]}
    monkeypatch.setattr(monitoring, "dashboard_report", lambda *args: report)
    for expected in (2, 0):
        client.post("/api/monitoring/run")
        monitoring.tick(engine, None, None)
        history = client.get("/api/monitoring").json()["history"][0]
        assert history["status"] == "partial"
        assert history["result"]["alerts"]["opened"] == expected
    report.update(rows=[], limited=True)
    client.post("/api/monitoring/run")
    monitoring.tick(engine, None, None)
    assert "20-series" in client.get("/api/monitoring").json()["history"][0]["result"]["message"]
    assert len(client.get("/api/alerts").json()["rows"]) == 2
    engine.dispose()


def test_live_demand_drift_without_forecast_uses_only_recent_observed_sales(client, settings):
    today = utc_now().date()
    start = today - timedelta(days=55)
    sales = "date,sku,units\n" + "".join(
        f"{start + timedelta(days=i)},X,{5 if i < 28 else 20}\n" for i in range(56)
    )
    activate_sales(client, sales)
    engine = database_engine(settings.database_url)
    client.post("/api/monitoring/run")
    monitoring.tick(engine, settings.storage / "processed", settings.storage / "models")
    drift, = client.get("/api/alerts", params={"category": "demand_drift"}).json()["rows"]
    assert drift["evidence"]["demand_observed_through"] == today.isoformat()
    assert drift["evidence"]["monitoring"]["demand"] == "detected"
    engine.dispose()


def test_refresh_requires_appended_exact_series_and_preserves_saved_forecast(client, settings):
    start = date(2025, 1, 1)

    def sales(days):
        return "date,sku,store,units\n" + "".join(
            f"{start + timedelta(days=i)},0001,North,{i + 4}\n" for i in range(days)
        )

    version = activate_sales(client, sales(20))["version"]
    engine = database_engine(settings.database_url)
    with Session(engine) as session, session.begin():
        run = ModelRun(id="fixture", dataset_version=version, product="0001", store="North",
                       seed=1, pipeline_version="fixture", status="completed", selected_model="naive")
        session.add(run)
        session.flush()
        session.add(PlanningForecast(series_id=series_id(version, ("0001", "North")), run_id=run.id,
                                     model="naive", artifact_version="fixture", origin=start.toordinal() + 19,
                                     values=[23] * 7))
    processed = settings.storage / "processed"
    newer = activate_sales(client, sales(21))["version"]
    with Session(engine) as session, session.begin():
        assert refresh_candidate(session, processed, version, "0001", "North")["status"] == "skipped"
        assert refresh_candidate(session, processed, newer, "0001", "north")["status"] == "skipped"
        candidate = refresh_candidate(session, processed, newer, "0001", "North")
        assert candidate["status"] == "advisory" and [point["units"] for point in candidate["points"]] == [24] * 7
        assert session.get(ModelRun, "fixture").selected_model == "naive"
        assert session.get(PlanningForecast, series_id(version, ("0001", "North"))).values == [23] * 7
        assert session.get(PlanningForecast, series_id(newer, ("0001", "North"))) is None
        now = utc_now()
        session.add(MonitoringRun(trigger="manual", status="partial", configuration={}, queued_at=now,
                                  due_at=now, attempts=1, result={"version": newer, "refresh": candidate}))
    with Session(engine) as session:
        assert refresh_candidate(session, processed, newer, "0001", "North")["status"] == "reused"
    engine.dispose()
