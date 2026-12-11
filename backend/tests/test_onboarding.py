from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
import os
import secrets
from tempfile import TemporaryDirectory

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import URL

from stockwise import provisioning
from stockwise.db import database_engine
from stockwise.gateway_config import Gateway
from stockwise.provisioning import Registration, provision
from stockwise.tenant_models import LEGACY_TENANT
from tests.isolation import PREFIX, create_app, migrate_test_database
from tests.test_ingestion import activate, upload, validate
from tests.test_sessions import ORIGIN, assertion, enroll, login
from tests.test_tenants import OTHER, postgres_workspace

PROFILE = Registration(name="Synthetic Retail", industry="Grocery", currency="INR", timezone="Asia/Kolkata",
                       locale="en-IN", region="IN", owner_issuer="fixture", owner_subject="owner")
HEADERS = {"Origin": ORIGIN}


@pytest.fixture(params=["sqlite", "postgresql"])
def resources(request, monkeypatch):
    with TemporaryDirectory(prefix=PREFIX) as left, TemporaryDirectory(prefix=PREFIX) as right:
        root = Path(right) / "artifacts"
        if request.param == "postgresql":
            owner = os.getenv("STOCKWISE_ONBOARDING_CATALOG_OWNER")
            runtime = os.getenv("STOCKWISE_ONBOARDING_CATALOG_RUNTIME")
            target_owner = os.getenv("STOCKWISE_ONBOARDING_TARGET_OWNER")
            target_runtime = os.getenv("STOCKWISE_ONBOARDING_TARGET_RUNTIME")
            if not all((owner, runtime, target_owner, target_runtime)):
                pytest.skip("Requires two disposable PostgreSQL databases with separate runtime roles.")
            catalog = postgres_workspace(Path(left), owner, runtime, LEGACY_TENANT, monkeypatch)
        else:
            catalog = migrate_test_database(Path(left))
            owner = catalog.database_url
            target_owner = target_runtime = URL.create("sqlite", database=(Path(right) / "test.sqlite3").as_posix())
        yield replace(catalog, database_url=owner), catalog, target_owner, target_runtime, root


def test_onboarding_provisioning_invites_and_switching(resources, monkeypatch):
    admin, catalog, owner_url, runtime_url, root = resources
    gateway = Gateway("fixture", "stockwise-test", ORIGIN, secrets.token_bytes(32))
    enroll(admin, gateway, "owner")
    original = provisioning.prepare_database

    def failed_once(*args):
        original(*args)
        raise RuntimeError("test failure after dedicated database initialization")

    args = (admin, OTHER, PROFILE, owner_url, runtime_url, root)
    with monkeypatch.context() as injected:
        injected.setattr(provisioning, "prepare_database", failed_once)
        with pytest.raises(RuntimeError, match="test failure"):
            provision(*args)
    engine = database_engine(admin.database_url)
    with engine.connect() as connection:
        assert connection.scalar(text("SELECT status FROM tenant_businesses WHERE tenant_id=:id"), {"id": OTHER}) == "approved"
        assert not connection.scalar(text("SELECT enabled FROM tenants WHERE id=:id"), {"id": OTHER})
    with ThreadPoolExecutor(max_workers=2) as pool:
        attempts = [pool.submit(provision, *args) for _ in range(2)]
        assert [future.result() for future in attempts] == ["ready", "ready"]
    with pytest.raises(ValueError, match="different approved inputs"):
        provision(admin, OTHER, PROFILE.model_copy(update={"name": "Different"}), owner_url, runtime_url, root)

    settings = replace(catalog, gateway=gateway)
    with TestClient(create_app(settings, secure=True), base_url=ORIGIN) as production:
        assert login(production, assertion(gateway, sub="owner")).status_code == 200
        assert production.post("/api/auth/switch", headers=HEADERS, json={"tenant_id": OTHER}).status_code == 403

    with engine.begin() as connection:
        connection.execute(text("UPDATE tenants SET enabled=true WHERE id=:id"), {"id": OTHER})
    from stockwise.api import _workspace_app
    from stockwise.tenant_runtime import tenant_app

    target = replace(settings, storage=root, database_url=runtime_url)
    app = tenant_app(settings, _workspace_app, test_workspaces={OTHER: target})
    claims = lambda subject: {"X-StockWise-Assertion": assertion(gateway, sub=subject), **HEADERS}
    with TestClient(app, base_url=ORIGIN, headers=HEADERS) as browser:
        assert login(browser, assertion(gateway, sub="owner")).json()["tenant_id"] == LEGACY_TENANT
        assert len(browser.get("/api/auth/session").json()["workspaces"]) == 2
        draft = upload(browser, b"date,sku,units,inventory\n2026-01-01,A,3,8\n")
        checked = validate(browser, draft, draft["preview"]["suggested_mapping"])
        assert activate(browser, checked).status_code == 200
        progress = browser.get("/api/onboarding").json()
        assert progress["sales_active"] and progress["inventory_configured"]
        assert browser.get("/api/onboarding/readiness").json()["series"] == 1

        old_cookie = browser.cookies.get("__Host-stockwise_session")
        assert browser.post("/api/auth/switch", json={"tenant_id": OTHER}).status_code == 200
        assert browser.cookies.get("__Host-stockwise_session") != old_cookie
        with TestClient(app, base_url=ORIGIN) as stale:
            assert stale.get("/api/datasets", headers={"Cookie": "__Host-stockwise_session=" + old_cookie}).status_code == 401
        progress = browser.get("/api/onboarding").json()
        assert progress["business"]["currency"] == "INR" and not progress["sales_active"]
        assert browser.get(f"/api/datasets/{draft['id']}/original").status_code == 404
        readiness = "/api/onboarding/readiness"
        assert browser.get(readiness).json()["status"] == "sales_required"
        sale = b"date,sku,store,units,price\n2026-01-01,001,BLR-01,3,149\n"
        regional = upload(browser, sale)
        reviewed = validate(browser, regional, regional["preview"]["suggested_mapping"])
        assert activate(browser, reviewed).status_code == 200
        assert browser.get(readiness, params={"store": "blr-01"}).json()["series"] == 0
        coverage = browser.get(readiness, params={"product": "001", "store": "BLR-01"}).json()
        assert coverage["series"] == 1 and coverage["stores"] == ["BLR-01"]
        assert coverage["forecast_ready"] == coverage["stock_available"] == 0
        def revenue(body):
            response = browser.post("/api/command-center", json=body)
            assert response.status_code == 200, response.text
            report = response.json()
            return report["currency"], report["metrics"]["recorded_revenue"]["value"]
        assert revenue({}) == (None, None)
        assert revenue({"currency": "INR", "confirmed_sales_currency": True}) == ("INR", 447)

        path = "/api/onboarding/invitations"
        assert browser.post(path, json={"subject": "employee", "role": "owner"}).status_code == 422

        def invite(subject):
            response = browser.post(path, json={"subject": subject, "role": "analyst"})
            assert response.status_code == 201, response.text
            return response.json()["code"]

        code = invite("employee")
        expired = invite("late")
        with engine.begin() as connection:
            connection.execute(text("UPDATE tenant_invitations SET expires_at='2000-01-01 00:00:00' WHERE subject='late'"))
        assert browser.post("/api/auth/login", headers=claims("late"), json={"invitation": expired}).status_code == 403
        assert browser.post("/api/auth/login", headers=claims("wrong"), json={"invitation": code}).status_code == 403

        def redeem():
            employee = TestClient(app, base_url=ORIGIN, headers=HEADERS)
            try:
                accepted = employee.post("/api/auth/login", headers=claims("employee"), json={"invitation": code})
                if accepted.status_code == 200:
                    assert accepted.json()["role"] == "analyst" and accepted.json()["tenant_id"] == OTHER
                    assert employee.post(path, json={"subject": "another", "role": "manager"}).status_code == 403
                    assert employee.post("/api/datasets", content=sale, headers={"Content-Type": "text/csv"}).status_code == 403
                    assert employee.post("/api/auth/switch", json={"tenant_id": LEGACY_TENANT}).status_code == 403
                return accepted.status_code
            finally:
                employee.close()

        with ThreadPoolExecutor(max_workers=2) as pool:
            assert sorted(pool.map(lambda _: redeem(), range(2))) == [200, 403]
        assert redeem() == 403
    engine.dispose()
