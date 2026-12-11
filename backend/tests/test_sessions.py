import base64
import hmac
import json
import secrets
from dataclasses import replace
from datetime import timedelta

import pytest
from sqlalchemy import text
from fastapi.testclient import TestClient

from stockwise import sessions
from stockwise.gateway_config import Gateway
from stockwise.db import database_engine
from stockwise.tenant_models import LEGACY_TENANT
from tests.isolation import create_app
from tests.test_ingestion import settings  # noqa: F401

ORIGIN = "https://stockwise.example"


def encode(value):
    return base64.urlsafe_b64encode(value).decode().rstrip("=")


def assertion(gateway, *, key=None, algorithm="HS256", **overrides):
    epoch = int(sessions.utc_now().timestamp())
    claims = dict(iss=gateway.issuer, aud=gateway.audience, sub="test-member",
                  jti=secrets.token_urlsafe(20), iat=epoch, exp=epoch + 60)
    claims.update(overrides)
    message = ".".join(encode(json.dumps(value).encode()) for value in (
        {"alg": algorithm, "typ": "JWT"}, claims,
    ))
    return message + "." + encode(hmac.digest(key or gateway.assertion_key, message.encode(), "sha256"))


def enroll(settings, gateway, subject, tenant=LEGACY_TENANT, role="owner"):
    engine = database_engine(settings.database_url)
    with engine.begin() as connection:
        if tenant != LEGACY_TENANT:
            connection.execute(text("INSERT INTO tenants (id, enabled) VALUES (:id, true)"), {"id": tenant})
        connection.execute(text("""INSERT INTO tenant_memberships (issuer, subject, tenant_id, enabled, role)
                                    VALUES (:issuer, :subject, :tenant, true, :role)"""),
                           {"issuer": gateway.issuer, "subject": subject, "tenant": tenant, "role": role})
    engine.dispose()


@pytest.fixture
def secured(settings):
    gateway = Gateway("fixture-issuer", "stockwise", ORIGIN, secrets.token_bytes(32))
    enroll(settings, gateway, "test-member")
    app = create_app(replace(settings, gateway=gateway), secure=True)
    with TestClient(app, base_url=ORIGIN) as browser:
        yield app, browser, gateway


def login(browser, token, origin=ORIGIN):
    headers = {"X-StockWise-Assertion": token}
    if origin is not None:
        headers["Origin"] = origin
    return browser.post("/api/auth/login", headers=headers)


def test_deny_by_default_and_forged_headers(secured):
    _, browser, gateway = secured
    headers = {"X-Forwarded-User": "admin", "X-StockWise-Assertion": assertion(gateway)}
    for path in ("/api/datasets", "/api/datasets/00000000-0000-0000-0000-000000000000/original",
                 "/api/reports/1/csv", "/api/operations/csv", "/openapi.json"):
        assert browser.get(path, headers=headers).status_code == 401
    assert browser.post("/api/command-center", headers={**headers, "Origin": ORIGIN}, json={}).status_code == 401
    assert login(browser, "forged.value.signature").status_code == 401
    for change in (dict(iss="wrong"), dict(aud="wrong"), dict(algorithm="none"),
                   dict(key=secrets.token_bytes(32)), dict(iat=1, exp=2), dict(nbf=9999999999)):
        assert login(browser, assertion(gateway, **change)).status_code == 401


def test_login_csrf_replay_and_logout(secured):
    app, browser, gateway = secured
    token = assertion(gateway)
    assert login(browser, token, None).status_code == 403
    assert login(browser, token, "https://sibling.example").status_code == 403
    response = login(browser, token)
    assert response.status_code == 200
    cookie = response.headers["set-cookie"]
    for attribute in ("__Host-stockwise_session=", "Secure", "HttpOnly", "SameSite=strict", "Path=/"):
        assert attribute in cookie
    assert response.headers["cache-control"] == "no-store"
    assert login(browser, token).status_code == 401
    assert browser.get("/api/datasets").status_code == 200
    assert browser.post("/api/command-center", json={}).status_code == 403
    assert browser.post("/api/auth/logout", headers={"Origin": "https://sibling.example"}).status_code == 403
    assert browser.post("/api/command-center", headers={"Origin": ORIGIN}, json={}).status_code == 200
    assert browser.post("/api/auth/logout", headers={"Origin": ORIGIN}).status_code == 204
    with TestClient(app, base_url=ORIGIN) as replay:
        assert replay.get("/api/datasets", headers={"Cookie": cookie.split(";")[0]}).status_code == 401


def test_database_session_expiry(secured, monkeypatch):
    _, browser, gateway = secured
    assert login(browser, assertion(gateway)).status_code == 200
    later = sessions.utc_now() + timedelta(seconds=gateway.session_seconds + 1)
    monkeypatch.setattr(sessions, "utc_now", lambda: later)
    assert browser.get("/api/datasets").status_code == 401
    assert browser.get("/api/auth/session").json()["authenticated"] is False


def test_missing_config_fails_closed_and_demo_requires_loopback(settings):
    with TestClient(create_app(settings, secure=True), base_url=ORIGIN) as browser:
        assert browser.get("/api/health/ready").status_code == 503
        assert browser.get("/api/datasets").status_code == 503
        assert browser.get("/api/auth/session").json()["configured"] is False
    demo = create_app(settings)
    with TestClient(demo, base_url="http://127.0.0.1", client=("203.0.113.4", 50000)) as remote:
        assert remote.get("/api/datasets", headers={"X-Forwarded-For": "127.0.0.1"}).status_code == 403
    with TestClient(demo, base_url="http://example.test", client=("127.0.0.1", 50000)) as local:
        assert local.get("/api/datasets").status_code == 403


def test_gateway_subject_binding_blocks_a_valid_cookie_from_another_identity(settings):
    gateway = Gateway("fixture-issuer", "stockwise", ORIGIN, secrets.token_bytes(32), bind_subject=True)
    enroll(settings, gateway, "test-member")
    with TestClient(create_app(replace(settings, gateway=gateway), secure=True), base_url=ORIGIN) as browser:
        assert login(browser, assertion(gateway, sub="test-member")).status_code == 200
        rightful = {"X-StockWise-Assertion": assertion(gateway, sub="test-member")}
        other = {"X-StockWise-Assertion": assertion(gateway, sub="other-member")}
        assert browser.get("/api/datasets", headers=rightful).status_code == 200
        assert browser.get("/api/datasets").status_code == 401
        assert browser.get("/api/datasets", headers=other).status_code == 401
        assert not browser.get("/api/auth/session", headers=other).json()["authenticated"]
        saved_cookie = browser.cookies.get("__Host-stockwise_session")
        assert browser.post("/api/auth/logout", headers={"Origin": ORIGIN, **other}).status_code == 204
        # Logout clears the browser cookie even when it cannot revoke the other subject's session.
        browser.cookies.set("__Host-stockwise_session", saved_cookie)
        assert browser.get("/api/datasets", headers=rightful).status_code == 200
        assert browser.post("/api/auth/logout", headers={"Origin": ORIGIN, **rightful}).status_code == 204
        assert browser.get("/api/datasets", headers=rightful).status_code == 401
