"""Opt-in integration check for an empty, uniquely named loopback test database."""
import os

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import URL, make_url, text
from sqlalchemy.exc import DBAPIError

from stockwise.db import database_engine
from stockwise.tenant_models import LEGACY_TENANT
from stockwise.tenant_runtime import verify_database
from tests.isolation import BACKEND
from tests.test_tenants import OTHER


def test_postgres_migration_runtime_role_and_rls(monkeypatch):
    dsn = os.environ.get("STOCKWISE_TENANT_TEST_OWNER_DSN")
    password = os.environ.get("STOCKWISE_TENANT_TEST_RUNTIME_PASSWORD")
    if not dsn or not password:
        pytest.skip("Requires a disposable loopback PostgreSQL database and its dedicated runtime role.")
    url = make_url(dsn)
    if (url.drivername != "postgresql+psycopg" or url.host != "127.0.0.1" or not url.port
            or not (url.database or "").startswith("swtest_") or url.query):
        pytest.fail("Refusing PostgreSQL verification outside an explicitly named disposable database.")
    role = "stockwise_runtime"
    monkeypatch.setenv("STOCKWISE_DB_RUNTIME_ROLE", role)
    owner = database_engine(url)
    runtime = database_engine(URL.create(url.drivername, username=role, password=password, host=url.host,
                                         port=url.port, database=url.database))
    cfg = Config(str(BACKEND / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND / "migrations").replace("%", "%%"))
    try:
        with owner.begin() as connection:
            assert connection.scalar(text("SELECT to_regclass('public.alembic_version')")) is None
            cfg.attributes["connection"] = connection
            command.upgrade(cfg, "0017_application_sessions")
            connection.execute(text("INSERT INTO workspace_dataset (id) VALUES (91)"))
        with owner.begin() as connection:
            cfg.attributes["connection"] = connection
            command.upgrade(cfg, "0018_tenant_isolation")
            connection.execute(text("""
                INSERT INTO tenant_memberships (issuer, subject, tenant_id, enabled)
                VALUES ('fixture', 'legacy-member', :id, true)
            """), {"id": LEGACY_TENANT})
        with owner.begin() as connection:
            cfg.attributes["connection"] = connection
            command.upgrade(cfg, "0019_workspace_rbac")
        with owner.begin() as connection:
            cfg.attributes["connection"] = connection
            command.upgrade(cfg, "0020_business_onboarding")
        verify_database(runtime, LEGACY_TENANT)
        with pytest.raises(RuntimeError):
            verify_database(runtime, OTHER)
        with pytest.raises(RuntimeError):
            verify_database(owner, LEGACY_TENANT)
        with runtime.begin() as connection:
            assert connection.scalar(text("SELECT tenant_id FROM workspace_dataset WHERE id = 91")) == LEGACY_TENANT
            connection.execute(text("INSERT INTO workspace_dataset (id) VALUES (92)"))
            assert connection.execute(text("SELECT subject, role, revision FROM tenant_memberships")).one() == (
                "legacy-member", "manager", 1,
            )
        for query in (
            "ALTER TABLE workspace_dataset DISABLE ROW LEVEL SECURITY",
            "UPDATE tenant_memberships SET enabled = false",
            "UPDATE workspace_dataset SET tenant_id = :other WHERE id = 92",
            "INSERT INTO workspace_dataset (id, tenant_id) VALUES (93, :other)",
            "DELETE FROM workspace_identity",
            "UPDATE tenant_businesses SET name='forged'",
            "DELETE FROM tenant_invitations",
            "DELETE FROM workspace_access_audit",
            "UPDATE workspace_access_audit SET actor = 'forged'",
        ):
            with pytest.raises(DBAPIError), runtime.begin() as connection:
                connection.execute(text(query), {"other": OTHER})
    finally:
        owner.dispose()
        runtime.dispose()
