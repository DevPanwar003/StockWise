"""Isolated subscription and manual billing regressions."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import timedelta
import os
from pathlib import Path
import secrets
from tempfile import TemporaryDirectory

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import inspect, text

from sqlalchemy.exc import DBAPIError
from stockwise.db import database_engine, utc_now
from stockwise.entitlements import PLANS
from stockwise.gateway_config import Gateway
from stockwise.tenant_models import LEGACY_TENANT
from tests.isolation import PREFIX, create_app, migrate_test_database
from tests.test_ingestion import HEADERS, activate, upload, validate
from tests.test_sessions import ORIGIN, assertion, enroll, login
from tests.test_tenants import OTHER, postgres_workspace

SUB = "/api/subscription"
BILLS = SUB + "/billing"
ORIGIN_HEADER = {"Origin": ORIGIN}


@pytest.fixture(params=["sqlite", "postgresql"])
def workspace(request, monkeypatch):
    with TemporaryDirectory(prefix=PREFIX) as folder:
        root = Path(folder)
        if request.param == "postgresql":
            owner = os.getenv("STOCKWISE_SUBSCRIPTION_TEST_OWNER")
            runtime = os.getenv("STOCKWISE_SUBSCRIPTION_TEST_RUNTIME")
            if not all((owner, runtime)):
                pytest.skip("Requires a freshly named disposable PostgreSQL database.")
            app_settings = postgres_workspace(root, owner, runtime, LEGACY_TENANT, monkeypatch)
        else:
            app_settings = migrate_test_database(root)
            owner = app_settings.database_url
        monkeypatch.setenv("STOCKWISE_OPERATIONS_SUBJECT", "operator")
        monkeypatch.setitem(PLANS, "starter", PLANS["starter"].model_copy(update={
            "users": 3, "products": 1, "stores": 1, "dataset_rows": 50, "training_jobs": 0,
            "storage_bytes": 100_000, "scheduled_reports": 1, "planning": False}))
        gateway = Gateway("fixture", "subscription", ORIGIN, secrets.token_bytes(32))
        for subject, role in (("operator", "owner"), ("other-owner", "owner"), ("viewer", "viewer")):
            enroll(replace(app_settings, database_url=owner), gateway, subject, role=role)
        app_settings = replace(app_settings, gateway=gateway)
        create_app(app_settings, secure=True)
        from stockwise import api

        async def idle(stop, *args, **kwargs):
            await stop.wait()

        monkeypatch.setattr(api, "monitor_until_stopped", idle)
        with TestClient(create_app(app_settings, secure=True), base_url=ORIGIN, headers=ORIGIN_HEADER) as browser:
            yield browser, gateway, owner, app_settings


def change(browser, revision=0, **kwargs):
    return browser.put(SUB, json={"expected_revision": revision, "plan": "starter", "state": "active",
                                 "valid_until": (utc_now().date() + timedelta(days=30)).isoformat(), **kwargs})


def submit(browser, csv):
    draft = upload(browser, csv)
    response = browser.post(f"/api/datasets/{draft['id']}/validate",
                            json={"mapping": draft["preview"]["suggested_mapping"]})
    assert response.status_code == 409 and "Plan limit reached" in response.text


def test_subscription_policy_and_billing(workspace, monkeypatch):
    browser, gateway, owner, _ = workspace
    assert browser.get(SUB).status_code == 401
    assert login(browser, assertion(gateway, sub="other-owner")).status_code == 200
    assert change(browser).status_code == 403
    assert login(browser, assertion(gateway, sub="operator")).status_code == 200
    assert browser.get(SUB).json()["subscription"]["state"] == "unassigned"

    base = "date,sku,store,units\n"
    today = utc_now().date()
    original = upload(browser, (base + "".join(f"{today - timedelta(days=i)},A,N,1\n" for i in range(35))).encode())
    reviewed = validate(browser, original, original["preview"]["suggested_mapping"])
    assert activate(browser, reviewed).status_code == 200
    assert change(browser, plan="professional", state="trial").status_code == 200
    assert change(browser, revision=1).json()["revision"] == 2
    assert change(browser, revision=1).status_code == 409
    assert browser.post("/api/replenishment", json={}).status_code == 403
    assert browser.post("/api/models/runs", json={"version": original["version"], "product": "A", "store": "N"}).status_code == 409
    submit(browser, (base + f"{today},A,N,1\n{today},B,N,1\n").encode())
    submit(browser, (base + f"{today},A,N,1\n{today},A,S,1\n").encode())
    submit(browser, (base + "".join(f"{today - timedelta(days=i)},A,N,1\n" for i in range(51))).encode())

    used = browser.get(SUB).json()["usage"]["storage_bytes"]
    monkeypatch.setitem(PLANS, "starter", PLANS["starter"].model_copy(update={"storage_bytes": used}))
    assert browser.post("/api/datasets", content=(base + f"{today},B,N,2\n").encode(), headers=HEADERS).status_code == 409

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda cadence: browser.put(f"/api/reports/schedules/{cadence}", json={"enabled": True}),
                                ("daily", "weekly")))
    assert sorted(response.status_code for response in results) == [200, 409]
    assert browser.get(SUB).json()["usage"]["scheduled_reports"] == 1

    invitation = browser.post("/api/onboarding/invitations", json={"subject": "extra", "role": "viewer"})
    assert invitation.status_code == 201
    assert browser.post("/api/auth/login", json={"invitation": invitation.json()["code"]},
        headers={"X-StockWise-Assertion": assertion(gateway, sub="extra")}).status_code == 409

    monkeypatch.setitem(PLANS, "starter", PLANS["starter"].model_copy(update={"users": 4}))
    invites = {}
    for subject in ("candidate-one", "candidate-two"):
        issued = browser.post("/api/onboarding/invitations", json={"subject": subject, "role": "viewer"})
        assert issued.status_code == 201
        invites[subject] = issued.json()["code"]

    def redeem(subject):
        # The fixture already owns the app lifespan. Only give each worker a separate cookie jar.
        candidate = TestClient(browser.app, base_url=ORIGIN, headers=ORIGIN_HEADER)
        try:
            return candidate.post("/api/auth/login", json={"invitation": invites[subject]},
                headers={"X-StockWise-Assertion": assertion(gateway, sub=subject)}).status_code
        finally:
            candidate.close()

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(redeem, invites)) == [200, 409]
    assert browser.get(SUB).json()["usage"]["users"] == 4

    bill = {"reference": "PILOT-001", "amount": "125.50", "currency": "INR",
            "period_start": "2026-12-01", "period_end": "2026-12-31"}
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: browser.post(BILLS, json=bill), range(2)))
    assert sorted(response.status_code for response in results) == [200, 201]
    identifier = results[0].json()["id"]
    assert results[1].json()["id"] == identifier
    assert browser.post(BILLS, json={**bill, "amount": "126"}).status_code == 409
    assert browser.post(BILLS, json={**bill, "reference": "INVALID", "amount": "1.001"}).status_code == 422
    confirmed = browser.put(f"{BILLS}/{identifier}/confirm").json()
    assert confirmed["payment_status"] == "operator_confirmed"
    assert browser.put(f"{BILLS}/{identifier}/confirm").json() == confirmed
    assert confirmed["amount"] == "125.50" and confirmed["currency"] == "INR"

    assert browser.post("/api/reports/schedules/daily/run").status_code == 202
    # Simulate the UTC boundary without advancing a wall clock or doing an operator renewal.
    engine = database_engine(owner)
    try:
        with engine.begin() as connection:
            connection.execute(text("UPDATE workspace_subscriptions SET valid_until='2000-01-01'"))
            if engine.dialect.name == "postgresql":
                assert connection.scalar(text("""SELECT relrowsecurity AND relforcerowsecurity
                    FROM pg_class WHERE oid='manual_billing_records'::regclass"""))
                with pytest.raises(DBAPIError, match="violates"):
                    with connection.begin_nested():
                        connection.execute(text("UPDATE manual_billing_records SET tenant_id=:tenant"), {"tenant": OTHER})
    finally:
        engine.dispose()
    assert browser.get(SUB).json()["subscription"]["state"] == "expired"
    from stockwise.entitlements import can_start_report
    from stockwise.monitoring import claim
    from stockwise.reporting import ReportSchedule

    engine = database_engine(owner)
    try:
        assert claim(engine, utc_now(), job_id=2, config_class=ReportSchedule, admission=can_start_report) is None
    finally:
        engine.dispose()
    assert browser.post("/api/datasets", content=base.encode(), headers=HEADERS).status_code == 403
    assert browser.get(f"/api/datasets/{original['id']}/original").status_code == 200
    assert browser.get("/api/datasets").json()["active"]["id"] == original["id"]
    assert change(browser, revision=2, state="suspended").status_code == 200
    assert change(browser, revision=3, plan="enterprise").status_code == 200
    assert login(browser, assertion(gateway, sub="viewer")).status_code == 200
    assert not browser.get(SUB).json()["billing"]
    assert browser.post(BILLS, json=bill).status_code == 403


@pytest.mark.parametrize("backend", ["sqlite", "postgresql"])
def test_additive_subscription_migration_preserves_legacy_records(backend, monkeypatch):
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import URL, make_url

    from tests.isolation import BACKEND

    with TemporaryDirectory(prefix=PREFIX) as directory:
        if backend == "postgresql":
            value = os.getenv("STOCKWISE_SUBSCRIPTION_MIGRATION_TEST_OWNER")
            runtime = os.getenv("STOCKWISE_SUBSCRIPTION_MIGRATION_TEST_RUNTIME")
            if not value or not runtime:
                pytest.skip("Requires a separate disposable migration database.")
            url, runtime_url = make_url(value), make_url(runtime)
            assert url.drivername == runtime_url.drivername == "postgresql+psycopg"
            assert url.host == runtime_url.host == "127.0.0.1" and url.port == runtime_url.port and url.port
            assert url.database == runtime_url.database and url.database.startswith("swtest_")
            assert url.username != runtime_url.username and not url.query and not runtime_url.query
            monkeypatch.setenv("STOCKWISE_DB_RUNTIME_ROLE", runtime_url.username)
        else:
            url = URL.create("sqlite", database=(Path(directory) / "legacy.sqlite3").as_posix())
        config = Config(str(BACKEND / "alembic.ini"))
        config.set_main_option("script_location", str(BACKEND / "migrations").replace("%", "%%"))
        engine = database_engine(url)
        try:
            with engine.begin() as connection:
                assert not inspect(connection).get_table_names()
                config.attributes["connection"] = connection
                command.upgrade(config, "0020_business_onboarding")
                connection.execute(text("UPDATE tenant_businesses SET name='Synthetic legacy shop'"))
                connection.execute(text("INSERT INTO workspace_dataset (id) VALUES (71)"))
                command.upgrade(config, "head")
                assert connection.scalar(text("SELECT name FROM tenant_businesses")) == "Synthetic legacy shop"
                assert connection.scalar(text("SELECT id FROM workspace_dataset WHERE id=71")) == 71
                assert connection.scalar(text("SELECT COUNT(*) FROM workspace_subscriptions")) == 0
        finally:
            engine.dispose()
