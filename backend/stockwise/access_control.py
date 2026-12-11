"""Route authorization, attributable audit records, and owner membership administration."""
from typing import Literal
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, StrictBool
from sqlalchemy import DateTime, bindparam, text

from .db import timestamp, utc_now
from .entitlements import FEATURE_ROUTES, check_new_user, lock_usage, require_feature
from .permissions import AUDITED, PLAN, POLICY, ROLES


def workspace_authorization(engine):
    def authorize(request: Request):
        state = request.state
        route = request.scope.get("route")
        path = getattr(route, "path", None)
        permission = POLICY.get((request.method, path))
        if permission not in ROLES.get(getattr(state, "role", None), ()):
            raise HTTPException(403, "Your workspace role does not allow this action.")
        action = (request.method, path)
        if action in FEATURE_ROUTES:
            with engine.connect() as connection:
                require_feature(connection, FEATURE_ROUTES[action], state.tenant_id)
        if permission in AUDITED or permission == PLAN:
            record_access(engine, state, f"{request.method} {path}")
    return authorize


def record_access(engine, state, action):
    with engine.begin() as connection:
        record_access_in(connection, state, action)


def record_access_in(connection, state, action):
    connection.execute(text("""
            INSERT INTO workspace_access_audit (id, tenant_id, actor, issuer, action, created_at, request_id)
            VALUES (:id, :tenant, :actor, :issuer, :action, :created, :request)
        """).bindparams(bindparam("created", type_=DateTime(timezone=True))), {"id": str(uuid4()), "tenant": state.tenant_id, "actor": state.subject, "issuer": state.issuer,
               "action": action, "created": utc_now(), "request": state.request_id})


class MembershipChange(BaseModel):
    model_config = ConfigDict(extra="forbid")
    subject: str = Field(min_length=1, max_length=255)
    role: Literal["owner", "manager", "analyst", "viewer"]
    enabled: StrictBool


def change_membership(catalog, state, change):
    values = {"issuer": state.issuer, "actor": state.subject, "tenant": state.tenant_id,
              "revision": state.membership_revision, "subject": change.subject, "role": change.role, "enabled": change.enabled}
    with catalog.begin() as connection:
        lock_usage(connection)
        if change.enabled and connection.scalar(text("""SELECT enabled FROM tenant_memberships
            WHERE tenant_id=:tenant AND issuer=:issuer AND subject=:subject"""), values) is False:
            check_new_user(connection, state.tenant_id)
        if catalog.dialect.name == "postgresql":
            return connection.scalar(text("""
                SELECT public.stockwise_update_member(:issuer, :actor, :revision, :tenant, :subject, :role, :enabled)
            """), values)
        owner = connection.scalar(text("""
            SELECT 1 FROM tenant_memberships m JOIN tenants t ON t.id = m.tenant_id
            WHERE m.issuer = :issuer AND m.subject = :actor AND m.tenant_id = :tenant
              AND m.enabled AND m.role = 'owner' AND m.revision = :revision AND t.enabled
        """), values)
        if not owner:
            return "forbidden"
        previous = connection.execute(text("""
            SELECT role, enabled FROM tenant_memberships WHERE issuer = :issuer AND subject = :subject AND tenant_id = :tenant
        """), values).first()
        if previous is None:
            return "missing"
        if previous.role == "owner" and previous.enabled and (change.role != "owner" or not change.enabled):
            count = connection.scalar(text("""
                SELECT count(*) FROM tenant_memberships WHERE tenant_id = :tenant AND enabled AND role = 'owner'
            """), values)
            if count <= 1:
                return "last_owner"
        if (previous.role, previous.enabled) != (change.role, change.enabled):
            connection.execute(text("""
                UPDATE tenant_memberships SET role = :role, enabled = :enabled, revision = revision + 1
                 WHERE issuer = :issuer AND subject = :subject AND tenant_id = :tenant
            """), values)
        return "updated"


def security_router(catalog, workspace):
    router = APIRouter(prefix="/api/security", tags=["Workspace access"])

    @router.get("/memberships")
    def members(request: Request):
        with catalog.connect() as connection:
            rows = connection.execute(text("""
                SELECT subject, role, enabled FROM tenant_memberships
                WHERE issuer = :issuer AND tenant_id = :tenant ORDER BY subject LIMIT 200
            """), {"issuer": request.state.issuer, "tenant": request.state.tenant_id}).mappings()
            return {"memberships": [dict(row) for row in rows]}

    @router.put("/memberships")
    def change(request: Request, body: MembershipChange):
        result = change_membership(catalog, request.state, body)
        if result == "forbidden":
            raise HTTPException(403, "Current owner permission is required.")
        if result == "missing":
            raise HTTPException(404, "Workspace member was not found.")
        if result == "last_owner":
            raise HTTPException(409, "The workspace must retain an enabled owner.")
        if result != "updated":
            raise HTTPException(503, "Membership update could not be verified.")
        return body.model_dump()

    @router.get("/audit")
    def audit(request: Request):
        with workspace.connect() as connection:
            rows = connection.execute(text("""
                SELECT id, tenant_id, actor, issuer, action, created_at, request_id FROM workspace_access_audit
                WHERE tenant_id = :tenant ORDER BY created_at DESC, id DESC LIMIT 100
            """).columns(created_at=DateTime(timezone=True)), {"tenant": request.state.tenant_id}).mappings()
            return {"events": [{**row, "created_at": timestamp(row["created_at"])} for row in rows]}

    return router
