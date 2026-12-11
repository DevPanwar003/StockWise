"""Opt-in capacity measurements against an empty disposable PostgreSQL workspace."""

import json
import os
import secrets
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from stockwise.db import database_engine, utc_now
from stockwise.gateway_config import Gateway
from stockwise.monitoring import claim, tick
from stockwise.monitoring_models import MonitoringRun
from stockwise.reporting import tick_report
from stockwise.tenant_models import LEGACY_TENANT
from tests.isolation import PREFIX, create_app
from tests.test_ingestion import HEADERS, activate, upload, validate
from tests.test_recovery import measure, memory_mib
from tests.test_sessions import ORIGIN, assertion, enroll, login
from tests.test_tenants import postgres_workspace


def synthetic_sales(rows):
    start = date.today() - timedelta(days=250)
    return ("date,sku,store,units,price\n" + "".join(
        f"{start + timedelta(days=day)},P{product:04},N,{3 + (day + product) % 14},20\n"
        for day in range(250) for product in range(rows // 250)
    )).encode()


def timed(call):
    start = perf_counter()
    result = call()
    return result, round(perf_counter() - start, 3)


def test_pilot_postgres_capacity_and_operations(monkeypatch):
    owner = os.getenv("STOCKWISE_PILOT_TEST_OWNER")
    runtime = os.getenv("STOCKWISE_PILOT_TEST_RUNTIME")
    if not owner or not runtime:
        pytest.skip("Requires a uniquely named disposable loopback PostgreSQL database.")
    with TemporaryDirectory(prefix=PREFIX) as root:
        settings = postgres_workspace(Path(root), owner, runtime, LEGACY_TENANT, monkeypatch)
        gateway = Gateway("pilot-fixture", "stockwise", ORIGIN, secrets.token_bytes(32))
        settings = replace(settings, gateway=gateway)
        monkeypatch.setenv("STOCKWISE_OPERATIONS_SUBJECT", "operator")
        enroll(replace(settings, database_url=owner), gateway, "operator")
        enroll(replace(settings, database_url=owner), gateway, "other-owner")
        create_app(settings, secure=True)
        from stockwise import api

        async def idle(stop, *args, **kwargs):
            await stop.wait()

        monkeypatch.setattr(api, "monitor_until_stopped", idle)
        engine = database_engine(settings.database_url)
        try:
            with TestClient(create_app(settings, secure=True), base_url=ORIGIN, headers={"Origin": ORIGIN}) as browser:
                assert login(browser, assertion(gateway, sub="other-owner")).status_code == 200
                assert browser.get("/api/system-operations").status_code == 403
                assert login(browser, assertion(gateway, sub="operator")).status_code == 200
                for count in (10_000, 100_000, 250_000):
                    sample = synthetic_sales(count)
                    _, result = benchmark_size(browser, engine, settings.storage, sample, count)
                    print("PILOT " + json.dumps(result, sort_keys=True))
                verify_expired_lease(browser, engine)
        finally:
            engine.dispose()


def benchmark_size(browser, engine, storage, sample, count):
    draft, upload_seconds = timed(lambda: upload(browser, sample))
    reviewed, validation = timed(lambda: validate(browser, draft, draft["preview"]["suggested_mapping"]))
    assert reviewed["report"]["usable_rows"] == count
    active, activation = timed(lambda: activate(browser, reviewed))
    assert active.status_code == 200
    scope = {"product": "P0000", "store": "N"}
    path = "/api/analytics/demand"
    first, cold = timed(lambda: browser.post(path, json=scope))
    assert first.status_code == 200 and first.json()["dataset"]["version"] == draft["version"]
    p50, p95 = measure(browser, path, body=scope, concurrency=4)
    assert browser.put("/api/monitoring", json=scope).status_code == 200
    assert browser.put("/api/reports/schedules/daily", json=scope).status_code == 200
    assert browser.post("/api/monitoring/run").status_code == 202
    assert browser.post("/api/reports/schedules/daily/run").status_code == 202
    paths = (engine, storage / "processed", storage / "models")
    with ThreadPoolExecutor(max_workers=4) as pool:
        training = pool.submit(timed, lambda: browser.post("/api/models/runs", json={**scope, "version": draft["version"]}))
        report = pool.submit(timed, lambda: tick_report(*paths, cadence="daily"))
        monitoring = pool.submit(timed, lambda: tick(*paths))
        replay = pool.submit(browser.post, "/api/datasets", content=sample, headers=HEADERS)
        trained, training_seconds = training.result()
        report_seconds = report.result()[1]
        monitoring_seconds = monitoring.result()[1]
        assert replay.result().status_code == 200
    assert trained.status_code == 202, trained.text
    result = browser.get(f"/api/models/runs/{trained.json()['id']}").json()
    assert result["status"] == "completed", result.get("error")
    assert browser.get("/api/reports").json()["rows"][0]["status"] in {"succeeded", "partial"}
    assert browser.get("/api/monitoring").json()["history"][0]["status"] in {"succeeded", "partial"}
    assert browser.post("/api/monitoring/run").status_code == 202
    assert browser.post("/api/reports/schedules/daily/run").status_code == 202
    forecast_body = {**scope, "version": draft["version"], "run_id": trained.json()["id"],
                     "model": "seasonal_naive", "horizon": 7}
    with ThreadPoolExecutor(max_workers=4) as pool:
        prediction = pool.submit(timed, lambda: browser.post("/api/forecasts", json=forecast_body))
        jobs = (pool.submit(tick_report, *paths, cadence="daily"), pool.submit(tick, *paths))
        replay = pool.submit(browser.post, "/api/datasets", content=sample, headers=HEADERS)
        forecast, prediction_seconds = prediction.result()
        for job in jobs:
            job.result()
        assert replay.result().status_code == 200
    assert forecast.status_code == 200 and len(forecast.json()["points"]) == 7
    assert browser.get("/api/reports").json()["rows"][0]["status"] in {"succeeded", "partial"}
    assert browser.get("/api/monitoring").json()["history"][0]["status"] in {"succeeded", "partial"}
    return draft["version"], {"rows": count, "forecast_s": prediction_seconds, "bytes": len(sample), "upload_s": upload_seconds,
        "validation_s": validation, "activation_s": activation, "cold_ms": round(cold * 1000, 1),
        "warm_p50_ms": p50, "warm_p95_ms": p95, "training_s": training_seconds,
        "report_s": report_seconds, "monitoring_s": monitoring_seconds, "peak_mib": round(memory_mib(), 1)}


def verify_expired_lease(browser, engine):
    assert browser.post("/api/monitoring/run").status_code == 202
    identifier, token, _ = claim(engine, utc_now())
    with Session(engine) as session, session.begin():
        session.get(MonitoringRun, identifier).leased_until = utc_now() - timedelta(seconds=1)
    health = browser.get("/api/system-operations").json()
    assert health["datasets"]["versions"] == 3
    assert next(job for job in health["jobs"] if job["id"] == identifier)["lease_expired"]
    path = f"/api/system-operations/jobs/{identifier}/release"
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(lambda _: browser.post(path).status_code, range(2))) == [200, 409]
    with Session(engine) as session:
        run = session.get(MonitoringRun, identifier)
        assert run.status == "retrying" and run.lease != token
    reclaimed, renewed_token, _ = claim(engine, utc_now() + timedelta(seconds=31))
    assert reclaimed == identifier and renewed_token != token
    assert any(event["action"] == f"release expired job lease {identifier}"
               for event in browser.get("/api/security/audit").json()["events"])


def test_backup_receipt_visibility_and_freshness():
    from stockwise.system_operations import BACKUP_STATUS, backup_status

    with TemporaryDirectory(prefix=PREFIX) as root:
        storage = Path(root)
        now = utc_now()
        assert backup_status(storage, LEGACY_TENANT, now)["state"] == "unavailable"
        state = {"tenant": LEGACY_TENANT, "checked_at": now.isoformat(),
                 "latest_verified_at": (now - timedelta(hours=1)).isoformat(), "healthy": True}
        path = storage / BACKUP_STATUS
        path.write_text(json.dumps(state), encoding="utf8")
        assert backup_status(storage, LEGACY_TENANT, now)["state"] == "verified"
        assert backup_status(storage, "wrong-tenant", now)["state"] == "unavailable"
        assert backup_status(storage, LEGACY_TENANT, now + timedelta(hours=25))["state"] == "check_due"
        state["latest_verified_at"] = (now - timedelta(hours=48)).isoformat()
        path.write_text(json.dumps(state), encoding="utf8")
        assert backup_status(storage, LEGACY_TENANT, now)["state"] == "stale"
