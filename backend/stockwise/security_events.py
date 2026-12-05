"""Redacted production security signals correlated with generated request IDs."""
import hmac
import logging

logger = logging.getLogger("uvicorn.error.stockwise_security")
AUTH_ACTIONS = frozenset({"/api/auth/login", "/api/auth/logout", "/api/auth/switch"})


def log_security_event(request, path, status, gateway):
    if gateway is None:
        return
    if 200 <= status < 300 and path in AUTH_ACTIONS:
        event = {"login": "session_started", "logout": "session_ended", "switch": "workspace_switched"}[path.rsplit("/", 1)[-1]]
    elif status in (401, 403, 413, 415, 429):
        event = {401: "session_required", 403: "access_denied", 413: "body_limit",
                 415: "unsupported_upload", 429: "quota_limit"}[status]
    else:
        return
    actor = getattr(request.state, "subject", None)
    principal = ("actor\0" + gateway.issuer + "\0" + actor) if actor else (
        "peer\0" + (request.client.host if request.client else "unknown"))
    pseudonym = hmac.digest(gateway.assertion_key, principal.encode(), "sha256").hex()[:24]
    logger.info("security_event=%s status=%s request_id=%s tenant=%s principal=%s",
                event, status, request.state.request_id, getattr(request.state, "tenant_id", "-"), pseudonym)
