from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import os
from pathlib import Path
import secrets
from tempfile import TemporaryDirectory

import pytest
from fastapi.testclient import TestClient

from stockwise.artifact_paths import open_artifact, uuid_path
from stockwise.gateway_config import Gateway
from stockwise.security_limits import Limits
from tests.isolation import PREFIX, LoopbackClient, create_app, migrate_test_database
from tests.test_ingestion import HEADERS, settings  # noqa: F401
from tests.test_sessions import ORIGIN, assertion, enroll, login
from tests.test_tenants import OTHER

CSV = b"date,sku,units\n2025-01-01,A,3\n"
DATASETS = "/api/datasets"


def test_postgres_only_runtime_rejects_sqlite_configuration(monkeypatch):
    from stockwise import config

    monkeypatch.delenv("STOCKWISE_DB_HOST", raising=False)
    monkeypatch.delenv("STOCKWISE_DATABASE_URL", raising=False)
    monkeypatch.setattr(config, "find_spec", lambda _: object())
    assert config.database_url(Path("unused-storage")).startswith("sqlite:///")

    monkeypatch.setattr(config, "find_spec", lambda _: None)
    with pytest.raises(ValueError, match="requires PostgreSQL"):
        config.database_url(Path("unused-storage"))
    monkeypatch.setenv("STOCKWISE_DATABASE_URL", "sqlite+pysqlite:///:memory:")
    with pytest.raises(ValueError, match="requires PostgreSQL"):
        config.database_url(Path("unused-storage"))
    pg = "postgresql+psycopg://localhost/stockwise"
    monkeypatch.setenv("STOCKWISE_DATABASE_URL", pg)
    assert config.database_url(Path("unused-storage")) == pg


def test_rejects_invalid_csv_tail_encoding_and_linked_artifacts(settings):
    with LoopbackClient(create_app(settings)) as browser:
        for tail in (b"2025-01-01,A,\x00\n", b"2025-01-01,A,\xff\n", b"\xe2\x82"):
            assert browser.post(DATASETS, content=CSV * 10 + tail, headers=HEADERS).status_code == 422
        assert browser.post(DATASETS, content=CSV, headers={**HEADERS, "Content-Encoding": "gzip"}).status_code == 415
        uploaded = browser.post(DATASETS, content=CSV, headers={**HEADERS, "X-Filename": "..%2F..%2Fsynthetic.csv"})
        assert uploaded.status_code == 201
        assert uploaded.json()["filename"] == "synthetic.csv"
        identifier = uploaded.json()["id"]
        artifact = settings.storage / "raw" / f"{identifier}.csv"
        artifact.unlink()
        extra = settings.storage / "isolated-test-marker"
        extra.write_bytes(b"not a workspace artifact")
        os.link(extra, artifact)
        assert browser.get(f"{DATASETS}/{identifier}/original").status_code == 404
        with pytest.raises(FileNotFoundError):
            open_artifact(artifact)
        with pytest.raises(FileNotFoundError):
            uuid_path(settings.storage, "../escape", ".jsonl")
        assert extra.read_bytes() == b"not a workspace artifact"


def test_storage_quota_serializes_parallel_uploads(settings):
    settings = replace(settings, limits=Limits(dataset_bytes=len(CSV), dataset_versions=10))
    with LoopbackClient(create_app(settings)) as browser:
        with ThreadPoolExecutor(max_workers=2) as pool:
            pending = [pool.submit(browser.post, DATASETS, content=body, headers=HEADERS) for body in (CSV, CSV.replace(b",3", b",4"))]
            assert sorted(result.result().status_code for result in pending) == [201, 413]
        assert len(browser.get(DATASETS).json()["versions"]) == 1
        assert len(list((settings.storage / "raw").iterdir())) == 1
        draft = browser.get(DATASETS).json()["versions"][0]
        assert browser.post(f"{DATASETS}/{draft['id']}/remap").status_code == 413


def test_auth_limit_cors_and_rotation_redaction(settings, caplog):
    gateway = Gateway("fixture", "stockwise-test", ORIGIN, secrets.token_bytes(32))
    principal = "synthetic-secret-principal"
    enroll(settings, gateway, principal)
    secure = replace(settings, gateway=gateway)
    token = assertion(gateway, sub=principal)
    with caplog.at_level("INFO", logger="uvicorn.error.stockwise_security"):
        with TestClient(create_app(secure, secure=True), base_url=ORIGIN) as browser:
            login_response = login(browser, token)
            assert login_response.status_code == 200
            cookie = browser.cookies.get("__Host-stockwise_session")
            audit_id = login_response.headers["x-request-id"]
            assert login_response.headers["strict-transport-security"] == "max-age=31536000"
            assert login_response.headers["referrer-policy"] == "no-referrer"
            assert login_response.headers["x-frame-options"] == "DENY"
            assert browser.post("/api/auth/login", headers={"Origin": ORIGIN}, content=b"x" * 4097).status_code == 413
            for method in ("GET", "OPTIONS"):
                response = browser.request(method, DATASETS, headers={
                    "Origin": "https://other.example", "Access-Control-Request-Method": "GET"})
                assert response.status_code == 403 and "access-control-allow-origin" not in response.headers
        rotated = replace(gateway, assertion_key=secrets.token_bytes(32))
        rotated_settings = replace(secure, gateway=rotated)
        with TestClient(create_app(rotated_settings, secure=True), base_url=ORIGIN) as browser:
            assert browser.get(DATASETS, headers={"Cookie": "__Host-stockwise_session=" + cookie}).status_code == 401
            assert login(browser, token).status_code == 401
            signed = assertion(rotated, sub=principal)
            assert login(browser, signed).status_code == 200
            assert login(browser, signed).status_code == 401
        limited = replace(rotated_settings, limits=Limits(auth_per_minute=2))
        with TestClient(create_app(limited, secure=True), base_url=ORIGIN) as browser:
            for _ in range(2):
                assert browser.post("/api/auth/login", headers={"Origin": ORIGIN}).status_code == 401
            response = browser.post("/api/auth/login", headers={"Origin": ORIGIN, "X-Forwarded-For": "192.0.2.5"})
            assert response.status_code == 429 and int(response.headers["retry-after"]) >= 1
        assert audit_id in caplog.text and "security_event=session_started" in caplog.text
        assert not any(secret in caplog.text for secret in (principal, cookie, token))


def test_workspace_traffic_quotas_are_independent():
    gateway = Gateway("fixture", "stockwise-test", ORIGIN, secrets.token_bytes(32))
    with TemporaryDirectory(prefix=PREFIX) as first_root, TemporaryDirectory(prefix=PREFIX) as second_root:
        first = replace(migrate_test_database(Path(first_root)), gateway=gateway, limits=Limits(tenant_per_minute=2))
        second = replace(migrate_test_database(Path(second_root), workspace_id=OTHER), gateway=gateway)
        enroll(first, gateway, "first")
        enroll(first, gateway, "second", OTHER)
        create_app(first, secure=True)  # Import API inside the isolated environment.
        from stockwise.api import _workspace_app
        from stockwise.tenant_runtime import tenant_app

        app = tenant_app(first, _workspace_app, test_workspaces={OTHER: second})
        with TestClient(app, base_url=ORIGIN) as one:
            two = TestClient(app, base_url=ORIGIN)
            try:
                assert login(one, assertion(gateway, sub="first")).status_code == 200
                assert login(two, assertion(gateway, sub="second")).status_code == 200
                assert [one.get(DATASETS).status_code for _ in range(3)] == [200, 200, 429]
                assert two.get(DATASETS, headers={"X-Tenant-ID": "forged"}).status_code == 200
            finally:
                two.close()


def test_write_slots_release_and_isolate_workspaces():
    from stockwise.security_limits import TrafficGate

    gate = TrafficGate(Limits(concurrent_writes=1))
    assert gate.start_write("first")
    assert not gate.start_write("first")
    assert gate.start_write("second")
    gate.finish_write("first")
    assert gate.start_write("first")
    gate.finish_write("first")
    gate.finish_write("second")
    assert not gate.active
