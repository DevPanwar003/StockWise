"""Private assertion signer for the Nginx mutual TLS gateway."""

import base64
import json
import hashlib
import hmac
import secrets
import ssl
from datetime import datetime, timezone
from urllib.parse import unquote

from fastapi import FastAPI, Request, Response

from .gateway_assertion import ASSERTION_HEADER
from .gateway_config import gateway_from_environment

gateway = gateway_from_environment()
if gateway is None or not gateway.bind_subject:
    raise RuntimeError("The certificate gateway requires signed subject binding.")

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)


def encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


@app.get("/assert")
def assertion(request: Request):
    # This service receives only the private Nginx auth subrequest.
    # Nginx overwrites the leaf certificate header after verifying its chain.
    certificates = request.headers.getlist("x-stockwise-verified-cert")
    if len(certificates) != 1 or not 0 < len(certificates[0]) <= 8192:
        return Response(status_code=401)
    try:
        certificate = ssl.PEM_cert_to_DER_cert(unquote(certificates[0]))
    except (ValueError, UnicodeError):
        return Response(status_code=401)
    subject = hashlib.sha256(certificate).hexdigest()
    now = int(datetime.now(timezone.utc).timestamp())
    body = dict(iss=gateway.issuer, aud=gateway.audience, sub=subject, iat=now, exp=now + 15,
                jti=secrets.token_urlsafe(24))
    payload = encode(b'{"alg":"HS256","typ":"JWT"}') + "." + encode(json.dumps(body).encode())
    signature = encode(hmac.digest(gateway.assertion_key, payload.encode(), "sha256"))
    return Response(status_code=204, headers={ASSERTION_HEADER: payload + "." + signature})
