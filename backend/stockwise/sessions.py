"""Opaque, absolute-lifetime application sessions and their API boundary."""
import hashlib
import hmac
import re
import secrets
from datetime import datetime, timedelta, timezone

from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse
from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from .db import timestamp, utc_now
from .gateway_assertion import ASSERTION_HEADER, verify
from .session_models import ApplicationSession
from .permissions import ROLES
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


def origin_allowed(request, gateway):
    return request.headers.getlist("origin") == [gateway.origin]


async def access_denial(request, engine, gateway, isolated_demo, allowed_tenants):
    path = request.url.path.rstrip("/")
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
    active = await run_in_threadpool(find_session, engine, session_hash(request, gateway), utc_now(), gateway, allowed_tenants)
    if active is None:
        return deny(401, "Sign in to access this workspace.")
    application_session, role = active
    request.state.subject = application_session.subject
    request.state.tenant_id = application_session.tenant_id
    request.state.issuer = gateway.issuer
    request.state.role = role
    request.state.membership_revision = application_session.membership_revision
    return None


def configure_sessions(api: FastAPI, engine, gateway, isolated_demo, allowed_tenants):
    @api.get("/api/auth/session")
    def status(request: Request):
        if isolated_demo and demo_peer(request):
            return {"authenticated": True, "demo": True, "configured": True, "expires_at": None}
        if gateway is None:
            return {"authenticated": False, "demo": False, "configured": False, "expires_at": None}
        row = find_session(engine, session_hash(request, gateway), utc_now(), gateway, allowed_tenants)
        return {"authenticated": row is not None, "demo": False, "configured": True,
                "expires_at": timestamp(row[0].expires_at) if row else None,
                "role": row[1] if row else None, "permissions": sorted(ROLES[row[1]]) if row else []}

    @api.post("/api/auth/login")
    def login(request: Request, response: Response):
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
                membership = session.execute(select(Tenant.id, Membership.role, Membership.revision)
                                             .join(Membership).where(
                    Membership.issuer == gateway.issuer, Membership.subject == claims["sub"],
                    Membership.enabled.is_(True), Tenant.enabled.is_(True), Tenant.id.in_(allowed_tenants),
                    Membership.role.in_(ROLES),
                )).first()
                if membership is None:
                    return deny(403, "This account has no enabled workspace membership.")
                tenant_id, role, membership_revision = membership
                session.execute(delete(ApplicationSession).where(
                    ApplicationSession.expires_at <= now, ApplicationSession.assertion_expires_at <= now))
                old = session_hash(request, gateway)
                if old is not None:
                    session.execute(update(ApplicationSession).where(
                        ApplicationSession.token_hash == old, ApplicationSession.revoked_at.is_(None)
                    ).values(revoked_at=now))
                session.add(ApplicationSession(token_hash=token_hash(token, gateway), assertion_hash=nonce_hash,
                    subject=claims["sub"], tenant_id=tenant_id, membership_revision=membership_revision,
                    created_at=now, expires_at=expires,
                    assertion_expires_at=datetime.fromtimestamp(claims["exp"], timezone.utc)))
        except IntegrityError:
            return deny(401, "The gateway assertion has already been used.")
        response.set_cookie(COOKIE, token, max_age=gateway.session_seconds, secure=True,
                            httponly=True, samesite="strict", path="/")
        return {"authenticated": True, "demo": False, "configured": True, "expires_at": timestamp(expires),
                "role": role, "permissions": sorted(ROLES[role])}

    @api.post("/api/auth/logout")
    def logout(request: Request):
        if gateway is None:
            return deny(503, "Gateway sign-in is unavailable.")
        digest = session_hash(request, gateway)
        if digest is not None:
            with Session(engine) as session, session.begin():
                session.execute(update(ApplicationSession).where(
                    ApplicationSession.token_hash == digest, ApplicationSession.revoked_at.is_(None)
                ).values(revoked_at=utc_now()))
        response = Response(status_code=204)
        response.delete_cookie(COOKIE, secure=True, httponly=True, samesite="strict", path="/")
        return response
