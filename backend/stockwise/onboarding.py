"""Workspace onboarding progress and invitations scoped to verified identities."""
import hashlib
import secrets
from datetime import timedelta
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import JSON, DateTime, bindparam, text

from .db import utc_now

INVITE_SECONDS = 24 * 60 * 60


class InviteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    subject: str = Field(min_length=1, max_length=255)
    role: Literal["manager", "analyst", "viewer"]


def _digest(code):
    return hashlib.sha256(code.encode("ascii")).hexdigest()


def _lock_sqlite(connection):
    if connection.dialect.name == "sqlite":
        connection.exec_driver_sql("BEGIN IMMEDIATE")


def accept_invitation(connection, code, issuer, subject, allowed_tenants):
    digest = _digest(code)
    _lock_sqlite(connection)
    tenant = connection.scalar(text("SELECT tenant_id FROM tenant_invitations WHERE digest=:digest"), {"digest": digest})
    if tenant not in allowed_tenants:
        return None
    args = {"tenant": tenant, "issuer": issuer, "subject": subject, "digest": digest, "now": utc_now()}
    if connection.dialect.name == "postgresql":
        return tenant if connection.scalar(text(
            "SELECT public.stockwise_accept_invite(:tenant,:issuer,:subject,:digest)"), args) else None
    exists = connection.scalar(text("""SELECT 1 FROM tenant_memberships
        WHERE tenant_id=:tenant AND issuer=:issuer AND subject=:subject"""), args)
    if exists:
        return None
    role = connection.scalar(text("""UPDATE tenant_invitations SET consumed_at=:now
        WHERE digest=:digest AND tenant_id=:tenant AND issuer=:issuer AND subject=:subject
          AND consumed_at IS NULL AND expires_at>:now
          AND EXISTS (SELECT 1 FROM tenants WHERE id=:tenant AND enabled)
          AND EXISTS (SELECT 1 FROM tenant_memberships WHERE tenant_id=:tenant AND issuer=:issuer
                      AND subject=tenant_invitations.created_by AND role='owner' AND enabled)
        RETURNING role""").bindparams(bindparam("now", type_=DateTime(timezone=True))), args)
    if role is None:
        return None
    connection.execute(text("""INSERT INTO tenant_memberships (tenant_id,issuer,subject,role,enabled,revision)
        VALUES (:tenant,:issuer,:subject,:role,true,1)"""), {**args, "role": role})
    return tenant


def create_invitation(catalog, state, invite):
    if not invite.subject.strip() or not invite.subject.isprintable():
        raise HTTPException(422, "Enter the verified gateway subject exactly as issued.")
    code = secrets.token_urlsafe(32)
    expires = utc_now() + timedelta(seconds=INVITE_SECONDS)
    args = {"tenant": state.tenant_id, "issuer": state.issuer, "actor": state.subject,
            "revision": state.membership_revision, "subject": invite.subject, "role": invite.role,
            "digest": _digest(code), "expires": expires}
    with catalog.begin() as connection:
        if connection.dialect.name == "postgresql":
            allowed = connection.scalar(text("""SELECT public.stockwise_create_invite(
                :tenant,:issuer,:actor,:revision,:subject,:role,:digest,:expires)"""), args)
        else:
            _lock_sqlite(connection)
            allowed = connection.execute(text("""INSERT INTO tenant_invitations
                (digest,tenant_id,issuer,subject,role,created_by,expires_at)
                SELECT :digest,:tenant,:issuer,:subject,:role,:actor,:expires
                WHERE EXISTS (SELECT 1 FROM tenant_memberships m JOIN tenants t ON t.id=m.tenant_id
                   WHERE m.tenant_id=:tenant AND m.issuer=:issuer AND m.subject=:actor AND m.revision=:revision
                     AND m.role='owner' AND m.enabled AND t.enabled)
                AND NOT EXISTS (SELECT 1 FROM tenant_memberships
                   WHERE tenant_id=:tenant AND issuer=:issuer AND subject=:subject)
            """).bindparams(bindparam("expires", type_=DateTime(timezone=True))), args).rowcount == 1
        if not allowed:
            raise HTTPException(409, "The invitation could not be issued. Check membership and owner access.")
    return {"code": code, "expires_at": expires}


def onboarding_router(catalog, workspace):
    router = APIRouter(prefix="/api/onboarding", tags=["Business onboarding"])

    @router.get("")
    def progress(request: Request):
        tenant = request.state.tenant_id
        with catalog.connect() as connection:
            profile = connection.execute(text("""SELECT name,industry,currency,timezone,locale,region
                FROM tenant_businesses WHERE tenant_id=:tenant AND status='ready'"""), {"tenant": tenant}).mappings().first()
        with workspace.connect() as connection:
            sales = connection.execute(text("""SELECT d.version, d.mapping FROM workspace_dataset w
                JOIN dataset_versions d ON d.version=w.active_version WHERE w.id=1
            """).columns(mapping=JSON)).mappings().first()
            snapshot = sales is not None and connection.scalar(text("""SELECT snapshot_id
                FROM active_inventory WHERE dataset_version=:version"""), {"version": sales["version"]}) is not None
        return {"business": dict(profile) if profile else None, "sales_active": sales is not None,
                "inventory_configured": snapshot or bool(sales and "inventory" in (sales["mapping"] or {}))}

    @router.post("/invitations", status_code=201)
    def invite(request: Request, body: InviteRequest):
        return create_invitation(catalog, request.state, body)

    return router
