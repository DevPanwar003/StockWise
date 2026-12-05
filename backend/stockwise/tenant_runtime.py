"""Resolve verified membership before entering a tenant's application and worker."""
from contextlib import AsyncExitStack, asynccontextmanager

from fastapi import FastAPI
from sqlalchemy import inspect, make_url, text

from .db import database_engine
from .release import configure_release
from .tenant_models import LEGACY_TENANT

CATALOG = {"alembic_version", "application_sessions", "tenants", "tenant_memberships", "workspace_identity", "tenant_businesses", "tenant_invitations"}


def verify_database(engine, tenant_id):
    with engine.connect() as connection:
        if connection.scalar(text("""
            SELECT w.tenant_id FROM workspace_identity w JOIN tenants t ON t.id = w.tenant_id
             WHERE w.singleton = 1 AND t.enabled
        """)) != tenant_id:
            raise RuntimeError("Workspace database is missing its enabled tenant identity.")
        if engine.dialect.name != "postgresql":
            return
        owner_or_bypass = connection.scalar(text("""
            SELECT rolsuper OR rolbypassrls OR rolcreaterole OR rolcreatedb
              FROM pg_roles WHERE rolname = current_user
        """))
        if owner_or_bypass is not False or connection.scalar(text("""
            SELECT has_schema_privilege(current_user, 'public', 'CREATE')
                OR EXISTS (SELECT 1 FROM pg_database
                            WHERE datname = current_database() AND pg_has_role(current_user, datdba, 'MEMBER'))
        """)):
            raise RuntimeError("Workspace API requires a restricted PostgreSQL runtime role.")
        protected = set(inspect(connection).get_table_names()) - CATALOG
        secure = set(connection.scalars(text("""
            SELECT c.relname FROM pg_class c JOIN pg_namespace n ON c.relnamespace = n.oid
             WHERE n.nspname = 'public' AND c.relrowsecurity AND c.relforcerowsecurity
               AND NOT pg_has_role(current_user, c.relowner, 'MEMBER')
        """)))
        if not protected or not protected <= secure:
            raise RuntimeError("Workspace business tables require forced RLS and a separate owner.")
        if connection.scalar(text("""
            SELECT has_table_privilege(current_user, 'tenants', 'INSERT,UPDATE,DELETE,TRUNCATE')
                OR has_table_privilege(current_user, 'tenant_memberships', 'INSERT,UPDATE,DELETE,TRUNCATE')
                OR has_table_privilege(current_user, 'workspace_identity', 'INSERT,UPDATE,DELETE,TRUNCATE')
                OR has_table_privilege(current_user, 'tenant_businesses', 'INSERT,UPDATE,DELETE,TRUNCATE')
                OR has_table_privilege(current_user, 'tenant_invitations', 'INSERT,UPDATE,DELETE,TRUNCATE')
        """)):
            raise RuntimeError("The runtime role must not modify tenant membership.")


def tenant_app(settings, build_workspace, *, test_workspaces=None):
    # The production entry point binds only the legacy workspace. Extra workspaces are
    # injected by the isolated test harness, never by environment variables or requests.
    workspaces = {LEGACY_TENANT: settings, **(test_workspaces or {})}
    urls = [make_url(item.database_url).set(username=None, password=None) for item in workspaces.values()]
    locations = [item.storage.resolve() for item in workspaces.values()]
    for index, location in enumerate(locations):
        if any(location == other or location in other.parents or other in location.parents
               for other in locations[:index]):
            raise ValueError("Tenant artifact roots must be disjoint.")
    database_names = [(url.get_backend_name(), url.host, url.port or 5432, url.database) for url in urls]
    if len(set(database_names)) != len(database_names):
        raise ValueError("Each tenant requires a dedicated database.")
    catalog = database_engine(settings.database_url)
    children = {tenant_id: build_workspace(item, tenant_id=tenant_id, catalog=catalog)
                for tenant_id, item in workspaces.items()}

    @asynccontextmanager
    async def lifespan(_):
        try:
            async with AsyncExitStack() as stack:
                if settings.gateway is not None:
                    for tenant_id, child in children.items():
                        await stack.enter_async_context(child.router.lifespan_context(child))
                yield
        finally:
            catalog.dispose()

    api = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    configure_release(api, catalog, settings.storage, settings.read_only, settings.gateway, False,
                      allowed_tenants=frozenset(children), limits=settings.limits)

    async def dispatch(scope, receive, send):
        state = scope.get("state", {})
        child = children.get(state.get("tenant_id"))
        if child is None:
            from .sessions import deny
            await deny(403, "Workspace membership is unavailable.")(scope, receive, send)
            return
        await child(scope, receive, send)

    api.mount("/", dispatch)
    return api
