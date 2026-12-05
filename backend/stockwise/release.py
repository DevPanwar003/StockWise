"""Serving controls shared by development and container deployments."""
import logging
import os
from pathlib import Path
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy import Engine, text
from sqlalchemy.exc import SQLAlchemyError

from .sessions import SESSION_ACTIONS, access_denial, configure_sessions

logger = logging.getLogger(__name__)
READ_ONLY_POSTS = frozenset({
    "/api/analytics/demand", "/api/analytics/demand/options", "/api/analytics/demand/records",
    "/api/analytics/statistical", "/api/features/studio", "/api/forecasts", "/api/forecasts/models",
    "/api/inventory-risk", "/api/replenishment", "/api/replenishment/export", "/api/insights", "/api/insights/model",
    "/api/scenarios/simulate", "/api/scenarios/compare",
})
MAX_JSON_BYTES = 2 * 1024 * 1024


def error_response(status, detail):
    return JSONResponse({"detail": detail}, status_code=status)


class RequestLimit:
    """Count JSON chunks before parser allocation, including chunked requests."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] not in {"POST", "PUT", "PATCH"}:
            return await self.app(scope, receive, send)
        path = scope["path"].rstrip("/")
        if path == "/api/datasets":
            return await self.app(scope, receive, send)
        headers = dict(scope["headers"])
        declared = headers.get(b"content-length", b"")
        if declared.isdigit() and (len(declared) > 12 or int(declared) > MAX_JSON_BYTES):
            return await error_response(413, "Request body is too large.")(scope, receive, send)
        body = bytearray()
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            chunk = message.get("body", b"")
            if len(body) + len(chunk) > MAX_JSON_BYTES:
                return await error_response(413, "Request body is too large.")(scope, receive, send)
            body.extend(chunk)
            if not message.get("more_body", False):
                break
        buffered = bytes(body)
        del body
        delivered = False

        async def bounded():
            nonlocal delivered
            if delivered:
                return await receive()
            delivered = True
            return {"type": "http.request", "body": buffered, "more_body": False}

        return await self.app(scope, bounded, send)


def configure_release(api: FastAPI, engine: Engine, storage: Path, read_only: bool, gateway, isolated_demo: bool,
                      *, allowed_tenants=frozenset(), workspace_id=None):
    api.add_middleware(RequestLimit)
    if workspace_id is None:
        configure_sessions(api, engine, gateway, isolated_demo, allowed_tenants)

    @api.middleware("http")
    async def release_headers(request: Request, call_next):
        request_id = getattr(request.state, "request_id", None) or uuid4().hex
        request.state.request_id = request_id
        path = request.url.path.rstrip("/")
        if workspace_id is None:
            denied = await access_denial(request, engine, gateway, isolated_demo, allowed_tenants)
        else:
            denied = None if getattr(request.state, "tenant_id", None) == workspace_id else error_response(
                403, "Workspace membership is unavailable.")
        if denied is not None:
            response = denied
        elif read_only and path not in SESSION_ACTIONS and (
            (request.method not in {"GET", "HEAD", "OPTIONS"}
             and (request.method != "POST" or path not in READ_ONLY_POSTS))
            or (path.startswith("/api/datasets/") and path.endswith("/original"))
        ):
            response = error_response(403, "This workspace is read-only.")
        else:
            response = await call_next(request)
        response.headers["X-Request-ID"] = request_id
        response.headers["X-Content-Type-Options"] = "nosniff"
        if path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    @api.exception_handler(RequestValidationError)
    async def invalid_request(_: Request, error: RequestValidationError):
        return error_response(422, [{key: item[key] for key in ("loc", "msg", "type")} for item in error.errors()])

    @api.exception_handler(Exception)
    async def unhandled(request: Request, error: Exception):
        request_id = getattr(request.state, "request_id", "unavailable")
        route = request.scope.get("route")
        logger.error("Unhandled request failure id=%s method=%s route=%s error_type=%s",
                     request_id, request.method, getattr(route, "path", "unmatched"), type(error).__name__)
        return JSONResponse({"detail": "The server could not complete the request.", "request_id": request_id},
                            status_code=500, headers={"X-Request-ID": request_id, "Cache-Control": "no-store",
                                                      "X-Content-Type-Options": "nosniff"})

    @api.get("/api/capabilities")
    def capabilities():
        return {"read_only": read_only}

    @api.get("/api/health/live")
    def live():
        return {"status": "alive"}

    @api.get("/api/health/ready")
    def ready():
        if gateway is None and not isolated_demo:
            return error_response(503, "Authentication is unavailable.")
        try:
            with engine.connect() as connection:
                connection.execute(text("SELECT id FROM workspace_dataset WHERE id = 1")).scalar_one()
                connection.execute(text("SELECT membership_revision FROM application_sessions LIMIT 0"))
                connection.execute(text("SELECT id FROM workspace_access_audit LIMIT 0"))
                connection.execute(text("SELECT tenant_id FROM tenant_businesses LIMIT 0"))
                connection.execute(text("SELECT id FROM model_runs LIMIT 0"))
                connection.execute(text("SELECT id FROM scenario_runs LIMIT 0"))
                connection.execute(text("SELECT series_id FROM planning_forecasts LIMIT 0"))
                connection.execute(text("SELECT dataset_version FROM active_inventory LIMIT 0"))
            needed = os.R_OK | os.X_OK | (0 if read_only else os.W_OK)
            if not all(path.is_dir() and os.access(path, needed) for path in
                       (storage, storage / "raw", storage / "processed")):
                return error_response(503, "Storage is unavailable.")
        except SQLAlchemyError:
            return error_response(503, "Database is unavailable.")
        return {"status": "ready"}
