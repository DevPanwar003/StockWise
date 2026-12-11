"""Opaque, absolute-lifetime application sessions and their API boundary."""
import hashlib
import hmac
import re
import secrets
from datetime import datetime, timedelta, timezone
from uuid import UUID

from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import delete, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from .db import timestamp, utc_now
from .gateway_assertion import ASSERTION_HEADER, verify
from .session_models import ApplicationSession
from .permissions import ROLES
from .onboarding import accept_invitation
from .tenant_models import Membership, Tenant

COOKIE = "__Host-stockwise_session"
SAFE = frozenset(("GET", "HEAD", "OPTIONS"))
PUBLIC_READS = frozenset(("/api/health/live", "/api/health/ready", "/api/capabilities", "/api/auth/session"))
SESSION_ACTIONS = frozenset(("/api/auth/login", "/api/auth/logout"))
LOOPBACK_HOST = re.compile(r"^(?:127\.0\.0\.1|localhost|\[::1\])(?::[0-9]{1,5})?$")


def deny(status, detail):
    return JSONResponse({"detail": detail}, status_code=status)


def demo_peer(request):
    return (request.client is not None and request.client.host in ("127.0.0.1", "::1")
            and bool(LOOPBACK_HOST.fullmatch(request.headers.get("host", ""))))


def session_hash(request, gateway):
    value = request.cookies.get(COOKIE, "")
    if not re.fullmatch(r"[A-Za-z0-9_-]{43}", value):
        return None
    return token_hash(value, gateway)


def token_hash(value, gateway):
    context = "\0".join(("stockwise-session-v1", gateway.issuer, gateway.audience, gateway.origin, value))
    return hmac.digest(gateway.assertion_key, context.encode(), "sha256").hex()


def find_session(engine, digest, now, gateway, allowed_tenants):
    if digest is None:
        return None
    with Session(engine) as session:
        return session.execute(select(ApplicationSession, Membership.role).join(
            Membership, Membership.subject == ApplicationSession.subject)
          .join(Tenant, Tenant.id == Membership.tenant_id).where(
            Membership.issuer == gateway.issuer, Membership.enabled.is_(True), Tenant.enabled.is_(True),
            ApplicationSession.tenant_id == Tenant.id, Tenant.id.in_(allowed_tenants),
            ApplicationSession.membership_revision == Membership.revision,
            Membership.role.in_(ROLES),
            ApplicationSession.token_hash == digest, ApplicationSession.revoked_at.is_(None),
            ApplicationSession.expires_at > now,
        )).first()


def gateway_subject(request, gateway):
    assertions = request.headers.getlist(ASSERTION_HEADER)
    try:
        return verify(assertions[0], gateway, utc_now())["sub"] if len(assertions) == 1 else None
    except (ValueError, RecursionError):
        return None


def origin_allowed(request, gateway):
    return request.headers.getlist("origin") == [gateway.origin]


async def access_denial(request, engine, gateway, isolated_demo, allowed_tenants):
    path = request.url.path.rstrip("/")
    origins = request.headers.getlist("origin")
    if gateway is not None and origins and origins != [gateway.origin] and path.startswith("/api/"):
        return deny(403, "Request origin could not be verified.")
    if request.method in SAFE and path in PUBLIC_READS:
        return None
    if isolated_demo:
        if not demo_peer(request):
            return deny(403, "The isolated demo is available only on loopback.")
        origins = request.headers.getlist("origin")
        if request.method not in SAFE and origins and origins != ["http://" + request.headers["host"]]:
            return deny(403, "Cross-origin demo requests are blocked.")
        return None
    if gateway is None:
        return deny(503, "Authentication is unavailable.")
    if request.method not in SAFE and not origin_allowed(request, gateway):
        return deny(403, "Request origin could not be verified.")
    if request.method == "POST" and path in SESSION_ACTIONS:
        return None
    digest = session_hash(request, gateway)
    if digest is None:
        return deny(401, "Sign in to access this workspace.")
    active = await run_in_threadpool(find_session, engine, digest, utc_now(), gateway, allowed_tenants)
    if active is None:
        return deny(401, "Sign in to access this workspace.")
    application_session, role = active
    if gateway.bind_subject and gateway_subject(request, gateway) != application_session.subject:
        return deny(401, "The gateway identity does not match this session.")
    request.state.subject = application_session.subject
    request.state.tenant_id = application_session.tenant_id
    request.state.issuer = gateway.issuer
    request.state.role = role
    request.state.membership_revision = application_session.membership_revision
    return None


class SignIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    invitation: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_-]{43}$")


class SwitchWorkspace(BaseModel):
    model_config = ConfigDict(extra="forbid")
    tenant_id: UUID


def memberships(issuer, subject, allowed_tenants):
    return select(Tenant.id, Membership.role, Membership.revision).join(Membership).where(
        Membership.issuer == issuer, Membership.subject == subject, Membership.enabled.is_(True),
        Tenant.enabled.is_(True), Tenant.id.in_(allowed_tenants), Membership.role.in_(ROLES),
    )


def visible_workspaces(engine, gateway, subject, allowed_tenants):
    with Session(engine) as session:
        return [{"id": membership.id, "name": session.scalar(text(
            "SELECT name FROM tenant_businesses WHERE tenant_id=:id"), {"id": membership.id}) or "Workspace"}
            for membership in session.execute(memberships(gateway.issuer, subject, allowed_tenants).order_by(Tenant.id))]


def configure_sessions(api: FastAPI, engine, gateway, isolated_demo, allowed_tenants):
    @api.get("/api/auth/session")
    def status(request: Request):
        if isolated_demo and demo_peer(request):
            return {"authenticated": True, "demo": True, "configured": True, "expires_at": None}
        if gateway is None:
            return {"authenticated": False, "demo": False, "configured": False, "expires_at": None}
        row = find_session(engine, session_hash(request, gateway), utc_now(), gateway, allowed_tenants)
        if row and gateway.bind_subject and gateway_subject(request, gateway) != row[0].subject:
            row = None
        return {"authenticated": row is not None, "demo": False, "configured": True,
                "expires_at": timestamp(row[0].expires_at) if row else None,
                "role": row[1] if row else None, "permissions": sorted(ROLES[row[1]]) if row else [],
                "tenant_id": row[0].tenant_id if row else None,
                "workspaces": visible_workspaces(engine, gateway, row[0].subject, allowed_tenants) if row else []}

    @api.post("/api/auth/login")
    def login(request: Request, response: Response, body: SignIn | None = None):
        if gateway is None:
            return deny(503, "Gateway sign-in is unavailable.")
        assertions = request.headers.getlist(ASSERTION_HEADER)
        now = utc_now()
        try:
            if len(assertions) != 1:
                raise ValueError("One gateway assertion is required.")
            claims = verify(assertions[0], gateway, now)
        except (ValueError, RecursionError):
            return deny(401, "A valid gateway sign-in is required.")
        token = secrets.token_urlsafe(32)
        expires = now + timedelta(seconds=gateway.session_seconds)
        nonce_hash = hashlib.sha256((gateway.issuer + "\0" + claims["jti"]).encode()).hexdigest()
        try:
            with Session(engine) as session, session.begin():
                selection = allowed_tenants
                if body is not None and body.invitation:
                    invited = accept_invitation(session.connection(), body.invitation, gateway.issuer,
                                                claims["sub"], allowed_tenants)
                    if invited is None:
                        return deny(403, "This invitation is unavailable for the verified identity.")
                    selection = {invited}
                membership = session.execute(memberships(gateway.issuer, claims["sub"], selection)
                                             .order_by(Tenant.id)).first()
                if membership is None:
                    return deny(403, "This account has no enabled workspace membership.")
                tenant_id, role, membership_revision = membership
                session.execute(delete(ApplicationSession).where(
                    ApplicationSession.expires_at <= now, ApplicationSession.assertion_expires_at <= now))
                old = session_hash(request, gateway)
                if old is not None:
                    session.execute(update(ApplicationSession).where(
                        ApplicationSession.token_hash == old, ApplicationSession.revoked_at.is_(None),
                        ApplicationSession.subject == claims["sub"]
                    ).values(revoked_at=now))
                session.add(ApplicationSession(token_hash=token_hash(token, gateway), assertion_hash=nonce_hash,
                    subject=claims["sub"], tenant_id=tenant_id, membership_revision=membership_revision,
                    created_at=now, expires_at=expires,
                    assertion_expires_at=datetime.fromtimestamp(claims["exp"], timezone.utc)))
        except IntegrityError:
            return deny(401, "The gateway assertion has already been used.")
        request.state.subject = claims["sub"]
        request.state.tenant_id = tenant_id
        response.set_cookie(COOKIE, token, max_age=gateway.session_seconds, secure=True,
                            httponly=True, samesite="strict", path="/")
        return {"authenticated": True, "demo": False, "configured": True, "expires_at": timestamp(expires),
                "role": role, "permissions": sorted(ROLES[role]), "tenant_id": tenant_id,
                "workspaces": visible_workspaces(engine, gateway, claims["sub"], allowed_tenants)}

    @api.post("/api/auth/switch")
    def switch(request: Request, response: Response, body: SwitchWorkspace):
        if gateway is None or not hasattr(request.state, "tenant_id"):
            return deny(403, "Workspace switching is unavailable.")
        selected = str(body.tenant_id)
        if selected not in allowed_tenants:
            return deny(403, "This workspace is unavailable.")
        current = session_hash(request, gateway)
        token = secrets.token_urlsafe(32)
        now = utc_now()
        with Session(engine) as session, session.begin():
            membership = session.execute(memberships(gateway.issuer, request.state.subject, {selected})).first()
            if membership is None:
                return deny(403, "This workspace is unavailable.")
            tenant_id, role, revision = membership
            expires = session.scalar(update(ApplicationSession).where(
                ApplicationSession.token_hash == current, ApplicationSession.revoked_at.is_(None),
                ApplicationSession.subject == request.state.subject, ApplicationSession.tenant_id == request.state.tenant_id,
                ApplicationSession.membership_revision == request.state.membership_revision,
                ApplicationSession.expires_at > now,
            ).values(token_hash=token_hash(token, gateway), tenant_id=tenant_id, membership_revision=revision)
             .returning(ApplicationSession.expires_at))
            if expires is None:
                return deny(401, "The workspace session changed. Sign in again.")
        lifetime = max(0, int((expires.replace(tzinfo=expires.tzinfo or timezone.utc) - now).total_seconds()))
        request.state.tenant_id = tenant_id
        response.set_cookie(COOKIE, token, max_age=lifetime, secure=True, httponly=True, samesite="strict", path="/")
        return {"tenant_id": tenant_id, "role": role}

    @api.post("/api/auth/logout")
    def logout(request: Request):
        if gateway is None:
            return deny(503, "Gateway sign-in is unavailable.")
        digest = session_hash(request, gateway)
        subject = gateway_subject(request, gateway) if gateway.bind_subject else None
        if gateway.bind_subject and subject is None:
            return deny(401, "A verified gateway identity is required.")
        if digest is not None:
            with Session(engine) as session, session.begin():
                statement = update(ApplicationSession).where(
                    ApplicationSession.token_hash == digest, ApplicationSession.revoked_at.is_(None)
                )
                if subject is not None:
                    statement = statement.where(ApplicationSession.subject == subject)
                revoked = session.execute(statement.values(revoked_at=utc_now()).returning(
                    ApplicationSession.subject, ApplicationSession.tenant_id)).first()
                if revoked is not None:
                    request.state.subject, request.state.tenant_id = revoked
        response = Response(status_code=204)
        response.delete_cookie(COOKIE, secure=True, httponly=True, samesite="strict", path="/")
        return response
