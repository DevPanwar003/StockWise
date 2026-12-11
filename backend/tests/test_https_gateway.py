from dataclasses import replace
from datetime import timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
from pathlib import Path
import secrets
import ssl
from tempfile import TemporaryDirectory
from threading import Thread

import httpx
import pytest
from fastapi.testclient import TestClient

from stockwise.db import utc_now
from stockwise.gateway_config import Gateway
from stockwise.tenant_models import LEGACY_TENANT
from tests.isolation import PREFIX, create_app, migrate_test_database
from tests.test_sessions import assertion, enroll
from tests.test_tenants import OTHER


def test_real_loopback_tls_gateway_enforces_verified_browser_identity(monkeypatch):
    cert, key = os.getenv("STOCKWISE_TLS_CERT"), os.getenv("STOCKWISE_TLS_KEY")
    if not cert or not key:
        pytest.skip("Requires temporary loopback TLS certificates for the real HTTPS gateway drill.")
    password = secrets.token_urlsafe(32)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(cert, key)
    trusted = ssl.create_default_context(cafile=cert)

    class GatewayHandler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def forward(self):
            headers = {}
            for name in ("Origin", "Cookie", "Content-Type"):
                if name in self.headers:
                    headers[name] = self.headers[name]
            if self.path == "/api/auth/login" and secrets.compare_digest(
                    self.headers.get("Authorization", ""), "Bearer " + password):
                headers["X-StockWise-Assertion"] = assertion(gateway, sub="fixture-owner")
            body = self.rfile.read(int(self.headers.get("Content-Length", "0")))
            private.cookies.clear()
            response = private.request(self.command, self.path, headers=headers, content=body)
            private.cookies.clear()
            self.send_response(response.status_code)
            for name, value in response.headers.multi_items():
                if name.lower() not in {"server", "connection", "transfer-encoding", "date"}:
                    self.send_header(name, value)
            self.end_headers()
            self.wfile.write(response.content)

        do_GET = do_POST = forward

    with TemporaryDirectory(prefix=PREFIX) as left, TemporaryDirectory(prefix=PREFIX) as right:
        server = ThreadingHTTPServer(("127.0.0.1", 0), GatewayHandler)
        server.socket = context.wrap_socket(server.socket, server_side=True)
        origin = f"https://localhost:{server.server_port}"
        gateway = Gateway("https://issuer.fixture", "stockwise-tls-fixture", origin, secrets.token_bytes(32))
        first = replace(migrate_test_database(Path(left)), gateway=gateway)
        second = replace(migrate_test_database(Path(right), workspace_id=OTHER), gateway=gateway)
        enroll(first, gateway, "fixture-owner")
        enroll(first, gateway, "outside-member", OTHER)
        create_app(first, secure=True)
        from stockwise import api, sessions
        from stockwise.tenant_runtime import tenant_app

        app = tenant_app(first, api._workspace_app, test_workspaces={OTHER: second})
        with TestClient(app, base_url=origin) as private:
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                with httpx.Client(verify=trusted, base_url=origin, trust_env=False) as browser:
                    assert browser.get("/api/datasets", headers={"X-Forwarded-User": "fixture-owner"}).status_code == 401
                    forged = assertion(gateway, sub="outside-member")
                    assert browser.post("/api/auth/login", headers={"Origin": origin, "X-StockWise-Assertion": forged}).status_code == 401
                    assert private.get("/api/datasets", headers={
                        "X-Forwarded-User": "fixture-owner", "X-StockWise-Assertion": forged}).status_code == 401
                    response = browser.post("/api/auth/login", headers={"Origin": origin, "Authorization": "Bearer " + password})
                    assert response.status_code == 200 and response.json()["tenant_id"] == LEGACY_TENANT
                    cookie = response.headers["set-cookie"].lower()
                    assert all(flag in cookie for flag in ("secure", "httponly", "samesite=strict", "path=/"))
                    assert browser.get("/api/datasets").status_code == 200
                    assert browser.post("/api/auth/switch", json={"tenant_id": OTHER}).status_code == 403
                    assert browser.post("/api/auth/switch", json={"tenant_id": OTHER}, headers={"Origin": "https://wrong.example"}).status_code == 403
                    assert browser.post("/api/auth/switch", json={"tenant_id": OTHER}, headers={"Origin": origin}).status_code == 403
                    expired = utc_now() + timedelta(seconds=gateway.session_seconds + 1)
                    monkeypatch.setattr(sessions, "utc_now", lambda: expired)
                    assert browser.get("/api/datasets").status_code == 401
            finally:
                server.shutdown()
                server.server_close()
                thread.join()
