from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import os
from pathlib import Path
import secrets
from tempfile import TemporaryDirectory

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from stockwise.db import database_engine
from stockwise.gateway_config import Gateway
from stockwise.permissions import POLICY
from stockwise.tenant_models import LEGACY_TENANT
from tests.isolation import PREFIX, create_app, migrate_test_database
from tests.test_sessions import ORIGIN, assertion, enroll, login
from tests.test_tenants import OTHER, postgres_workspace


@pytest.fixture(params=["sqlite", "postgresql"])
def rbac(request, monkeypatch):
    with TemporaryDirectory(prefix=PREFIX) as root:
        if request.param == "postgresql":
            key = request.node.originalname.upper()
            owner = os.getenv(f"STOCKWISE_RBAC_TEST_{key}_OWNER")
            runtime = os.getenv(f"STOCKWISE_RBAC_TEST_{key}_RUNTIME")
            if not owner or not runtime:
                pytest.skip("Requires an isolated PostgreSQL database for role verification.")
            settings = postgres_workspace(Path(root), owner, runtime, LEGACY_TENANT, monkeypatch)
            catalog = replace(settings, database_url=owner)
        else:
            settings = catalog = migrate_test_database(Path(root))

        gateway = Gateway("test-issuer", "test-workspace", ORIGIN, secrets.token_bytes(32))
        for subject, role in (("first", "owner"), ("second", "owner"), ("ops", "manager"),
                              ("planner", "analyst"), ("reader", "viewer")):
            enroll(catalog, gateway, subject, role=role)
        enroll(catalog, gateway, "outside", OTHER, role="viewer")
        app = create_app(replace(settings, gateway=gateway), secure=True)
        with TestClient(app, base_url=ORIGIN):
            yield app, gateway, catalog.database_url


def actor(app, gateway, subject):
    browser = TestClient(app, base_url=ORIGIN, headers={"Origin": ORIGIN})
    result = login(browser, assertion(gateway, sub=subject))
    assert result.status_code == 200, result.text
    return browser


def update(browser, subject, role, enabled=True):
    return browser.put("/api/security/memberships", json={"subject": subject, "role": role, "enabled": enabled})


def test_business_route_permissions_are_explicit(rbac):
    app, gateway, _ = rbac
    from stockwise.api import _workspace_app
    from stockwise.config import Settings
    child = _workspace_app(Settings(Path("ignored"), "sqlite://", 1000, gateway=gateway), catalog=object())
    outer_only = {"/api/auth/session", "/api/auth/login", "/api/auth/logout", "/api/auth/switch",
                  "/api/capabilities", "/api/health/live", "/api/health/ready"}
    routes = {(method.upper(), path) for path, definition in child.openapi()["paths"].items()
              for method in definition if path not in outer_only}
    assert not routes - POLICY.keys()


def test_roles_audit_and_direct_bypass(rbac):
    app, gateway, _ = rbac
    viewer, analyst, manager, owner = [actor(app, gateway, subject)
                                       for subject in ("reader", "planner", "ops", "first")]
    assert viewer.get("/api/datasets").status_code == 200
    for method, path in (
        ("POST", "/api/models/runs"), ("POST", "/api/forecasts/save"),
        ("GET", "/api/reports/00000000-0000-0000-0000-000000000000/csv"),
        ("GET", "/api/datasets/00000000-0000-0000-0000-000000000000/original"),
        ("POST", "/api/replenishment/export"), ("POST", "/api/monitoring/run"),
    ):
        assert viewer.request(method, path, headers={"X-Workspace-Role": "owner", "X-User": "first"}).status_code == 403
    assert analyst.get("/api/operations/csv").status_code == 200
    assert analyst.post("/api/models/runs", json={}).status_code == 422
    for path in ("/api/purchase-orders", "/api/inventory-ledger/movements",
                 "/api/decisions/00000000-0000-0000-0000-000000000000/review"):
        assert analyst.post(path, json={}).status_code == 403
    assert update(manager, "ops", "owner").status_code == 403
    assert update(owner, "outside", "owner").status_code == 404
    assert "outside" not in owner.get("/api/security/memberships").text
    request = manager.post("/api/monitoring/run")
    assert request.status_code == 202, request.text
    rows = owner.get("/api/security/audit").json()["events"]
    assert any(row["actor"] == "ops" and row["action"] == "POST /api/monitoring/run"
               and row["request_id"] == request.headers["x-request-id"] for row in rows)


def test_role_change_revocation_and_replay(rbac):
    app, gateway, _ = rbac
    owner = actor(app, gateway, "first")
    member = TestClient(app, base_url=ORIGIN, headers={"Origin": ORIGIN})
    token = assertion(gateway, sub="planner")
    assert login(member, token).status_code == 200
    assert update(owner, "planner", "viewer").status_code == 200
    assert member.get("/api/datasets").status_code == 401
    assert login(member, token).status_code == 401
    assert login(member, assertion(gateway, sub="planner")).json()["role"] == "viewer"
    assert member.post("/api/models/runs").status_code == 403
    assert update(owner, "planner", "viewer", False).status_code == 200
    assert member.get("/api/datasets").status_code == 401
    assert login(member, assertion(gateway, sub="planner")).status_code == 403


def test_concurrent_owner_changes_leave_one_enabled_owner(rbac):
    app, gateway, url = rbac
    first, second = (actor(app, gateway, name) for name in ("first", "second"))
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = [pool.submit(update, first, "second", "viewer"),
                   pool.submit(update, second, "first", "viewer")]
        assert sorted(result.result().status_code for result in results) in ([200, 401], [200, 403])
    engine = database_engine(url)
    with engine.connect() as connection:
        owner = connection.scalar(text("SELECT subject FROM tenant_memberships WHERE role='owner' AND enabled"))
    engine.dispose()
    winner = actor(app, gateway, owner)
    assert update(winner, owner, "viewer", False).status_code == 409
