from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import make_url, text

from stockwise.db import database_engine
from stockwise.gateway_config import Gateway
from stockwise.tenant_models import LEGACY_TENANT
from tests.isolation import BACKEND, PREFIX, create_app, isolated_settings, migrate_test_database
from tests.test_ingestion import activate, validate
from tests.test_replenishment_export import assert_stale, calculate, export
from tests.test_sessions import ORIGIN, assertion, login, enroll

OTHER = "00000000-0000-4000-8000-000000000002"
SHARED = "ecad7397-8a55-4fac-abfa-9d7a7ea86d50"


def postgres_workspace(root, owner_dsn, runtime_dsn, tenant, monkeypatch):
    owner, runtime = make_url(owner_dsn), make_url(runtime_dsn)
    for url in (owner, runtime):
        assert url.drivername == "postgresql+psycopg" and url.host == "127.0.0.1" and url.port
        assert url.database.startswith("swtest_") and not url.query
    assert (owner.database, owner.port) == (runtime.database, runtime.port)
    assert owner.username != runtime.username
    config = Config(str(BACKEND / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND / "migrations").replace("%", "%%"))
    config.attributes["workspace_id"] = tenant
    engine = database_engine(owner)
    try:
        with monkeypatch.context() as env:
            env.setenv("STOCKWISE_DB_RUNTIME_ROLE", runtime.username)
            with engine.begin() as connection:
                assert connection.scalar(text("SELECT to_regclass('public.alembic_version')")) is None
                config.attributes["connection"] = connection
                command.upgrade(config, "head")
    finally:
        engine.dispose()
    return replace(isolated_settings(root), database_url=runtime_dsn)


@pytest.mark.parametrize("database", ["sqlite", "postgresql"])
def test_two_workspaces_keep_requests_artifacts_and_workers_separate(monkeypatch, database):
    with TemporaryDirectory(prefix=PREFIX) as left, TemporaryDirectory(prefix=PREFIX) as right:
        if database == "postgresql":
            settings = [
                (os.getenv(f"STOCKWISE_TENANT_TEST_{side}_OWNER"), os.getenv(f"STOCKWISE_TENANT_TEST_{side}_RUNTIME"))
                for side in ("LEFT", "RIGHT")
            ]
            if not all(owner and runtime for owner, runtime in settings):
                pytest.skip("Requires two disposable PostgreSQL databases and restricted runtime roles.")
            first = postgres_workspace(Path(left), *settings[0], LEGACY_TENANT, monkeypatch)
            second = postgres_workspace(Path(right), *settings[1], OTHER, monkeypatch)
            catalog_url = settings[0][0]
        else:
            first = migrate_test_database(Path(left))
            second = migrate_test_database(Path(right), workspace_id=OTHER)
            catalog_url = first.database_url
        gateway = Gateway("test-issuer", "test-workspace", ORIGIN, b"test-only-key-for-two-tenant-checks")
        first, second = replace(first, gateway=gateway), replace(second, gateway=gateway)
        catalog = replace(first, database_url=catalog_url)
        enroll(catalog, gateway, "first")
        enroll(catalog, gateway, "second", OTHER)
        # Import the API through the fixture to avoid reading ambient StockWise configuration.
        create_app(first, secure=True)
        from stockwise import api
        from stockwise.tenant_runtime import tenant_app

        worker_databases = []
        async def worker(stop, engine, processed, artifacts, runner=None):
            worker_databases.append((str(engine.url), processed.parent, artifacts.parent))
            await stop.wait()

        monkeypatch.setattr(api, "monitor_until_stopped", worker)
        monkeypatch.setattr(api, "uuid4", lambda: UUID(SHARED))
        origin = {"Origin": ORIGIN, "X-Tenant-ID": OTHER}
        app = tenant_app(first, api._workspace_app, test_workspaces={OTHER: second})
        with TestClient(app, base_url=ORIGIN, headers={"Origin": ORIGIN}) as one:
            two = TestClient(app, base_url=ORIGIN, headers={"Origin": ORIGIN})
            assert login(one, assertion(gateway, sub="first")).status_code == 200
            assert login(two, assertion(gateway, sub="second")).status_code == 200
            def upload(browser, units):
                return browser.post("/api/datasets", headers={**origin, "Content-Type": "text/csv", "X-Filename": "synthetic.csv"},
                                    content=f"date,sku,units\n2026-01-01,0001,{units}\n")

            first_upload = upload(one, 5)
            assert first_upload.status_code == 201, first_upload.text
            assert first_upload.json()["id"] == SHARED
            original = f"/api/datasets/{SHARED}/original"
            assert two.get(original).status_code == 404
            assert two.post(f"/api/datasets/{SHARED}/remap", headers=origin).status_code == 404
            second_upload = upload(two, 23)
            assert second_upload.status_code == 201, second_upload.text
            assert second_upload.json()["id"] == SHARED
            with ThreadPoolExecutor(max_workers=2) as pool:
                first_file = pool.submit(one.get, original)
                second_file = pool.submit(two.get, original)
                assert first_file.result().text.endswith(",5\n")
                assert second_file.result().text.endswith(",23\n")
            for settings in (first, second):
                assert (settings.storage / "raw" / f"{SHARED}.csv").is_file()
            for browser, uploaded in ((one, first_upload), (two, second_upload)):
                draft = uploaded.json()
                reviewed = validate(browser, draft, draft["preview"]["suggested_mapping"])
                assert activate(browser, reviewed).status_code == 200
            for browser, units in ((one, 5), (two, 23), (one, 5)):
                report = browser.post("/api/analytics/demand", json={"version": 1})
                assert report.status_code == 200, report.text
                assert report.json()["report"]["summary"]["units"] == units
            inputs = {"version": 1, "lead_days": 7, "review_days": 7, "service_level": .95}
            plan = calculate(one, inputs)
            assert plan["evidence"] is not None
            assert_stale(export(two, inputs, plan), "unverifiable")

            assert one.post("/api/monitoring/run").status_code == 202
            assert one.get("/api/monitoring").json()["history"]
            assert two.get("/api/monitoring").json()["history"] == []
            engine = database_engine(catalog_url)
            with engine.begin() as connection:
                connection.execute(text("UPDATE tenant_memberships SET tenant_id = :tenant WHERE subject = 'first'"),
                                   {"tenant": OTHER})
            engine.dispose()
            assert one.get(original).status_code == 401
            assert two.get(original).status_code == 200
            two.close()

        assert {location for _, location, _ in worker_databases} == {first.storage, second.storage}
        assert len({database for database, _, _ in worker_databases}) == 2
        assert all(processed == artifacts for _, processed, artifacts in worker_databases)
        with TestClient(create_app(first, secure=True), base_url=ORIGIN) as production:
            assert login(production, assertion(gateway, sub="second")).status_code == 403
            assert login(production, assertion(gateway, sub="unregistered")).status_code == 403
