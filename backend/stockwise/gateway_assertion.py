"""Verify short-lived, single-audience assertions signed by the trusted gateway."""
import base64
import hashlib
import hmac
import json
import re
from datetime import datetime

from .gateway_config import Gateway

ASSERTION_HEADER = "x-stockwise-assertion"
MAX_AGE_SECONDS = 120


def segment(value: str) -> bytes:
    if not re.fullmatch(r"[A-Za-z0-9_-]+", value):
        raise ValueError("Invalid compact assertion.")
    decoded = base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
    if base64.urlsafe_b64encode(decoded).decode().rstrip("=") != value:
        raise ValueError("Noncanonical assertion encoding.")
    return decoded


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate claim.")
        result[key] = value
    return result


def verify(assertion: str, gateway: Gateway, now: datetime) -> dict:
    if not assertion or len(assertion) > 4096:
        raise ValueError("Invalid assertion length.")
    header, body, signature = assertion.split(".")
    signed = (header + "." + body).encode("ascii")
    if not hmac.compare_digest(segment(signature), hmac.digest(gateway.assertion_key, signed, hashlib.sha256)):
        raise ValueError("Invalid gateway signature.")
    if json.loads(segment(header), object_pairs_hook=unique_object) != {"alg": "HS256", "typ": "JWT"}:
        raise ValueError("Unsupported assertion header.")
    claims = json.loads(segment(body), object_pairs_hook=unique_object)
    if not isinstance(claims, dict) or claims.get("iss") != gateway.issuer or claims.get("aud") != gateway.audience:
        raise ValueError("Incorrect gateway issuer or audience.")
    epoch = now.timestamp()
    issued, expires, not_before = claims.get("iat"), claims.get("exp"), claims.get("nbf", claims.get("iat"))
    if (type(issued) is not int or type(expires) is not int or type(not_before) is not int
            or not (0 < expires - issued <= MAX_AGE_SECONDS)
            or not (not_before <= epoch < expires) or issued > epoch + 5):
        raise ValueError("Gateway assertion expired or outside its validity window.")
    subject, nonce = claims.get("sub"), claims.get("jti")
    if not isinstance(subject, str) or not subject.strip() or len(subject) > 255 or not subject.isprintable():
        raise ValueError("Invalid gateway subject.")
    if not isinstance(nonce, str) or not re.fullmatch(r"[A-Za-z0-9_-]{16,128}", nonce):
        raise ValueError("Invalid assertion identifier.")
    return claims
