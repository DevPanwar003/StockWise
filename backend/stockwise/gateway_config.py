"""Configuration for one explicitly trusted authentication gateway."""
import base64
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit


@dataclass(frozen=True)
class Gateway:
    issuer: str
    audience: str
    origin: str
    assertion_key: bytes = field(repr=False)
    session_seconds: int = 8 * 60 * 60
    bind_subject: bool = False


def gateway_from_environment() -> Gateway | None:
    issuer, audience, origin, key_file = (
        os.getenv("STOCKWISE_GATEWAY_" + key) for key in ("ISSUER", "AUDIENCE", "ORIGIN", "KEY_FILE")
    )
    if not any((issuer, audience, origin, key_file)):
        return None
    if not all((issuer, audience, origin, key_file)):
        raise ValueError("Gateway issuer, audience, HTTPS origin and assertion key file are required.")
    if any(not value.isprintable() or not value.strip() or len(value) > 255 for value in (issuer, audience)):
        raise ValueError("Gateway issuer and audience must be printable and at most 255 characters.")
    parsed = urlsplit(origin)
    port = parsed.port
    host = parsed.hostname or ""
    canonical = "https://" + host + (f":{port}" if port not in (None, 443) else "")
    if not re.fullmatch(r"[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?", host) or origin != canonical:
        raise ValueError("Gateway origin must be a canonical HTTPS origin without a path.")
    try:
        with Path(key_file).open("r", encoding="ascii") as source:
            key_text = source.read(257)
        if len(key_text) > 256:
            raise ValueError
        key_text = key_text.strip()
    except (OSError, UnicodeError, ValueError):
        raise ValueError("The gateway assertion key file is unreadable or invalid.") from None
    if not re.fullmatch(r"[A-Za-z0-9_-]{43,128}", key_text):
        raise ValueError("The gateway key requires at least 32 random bytes encoded as unpadded base64url.")
    try:
        key = base64.urlsafe_b64decode(key_text + "=" * (-len(key_text) % 4))
    except ValueError as error:
        raise ValueError("Invalid gateway assertion key encoding.") from error
    if len(key) < 32 or base64.urlsafe_b64encode(key).decode().rstrip("=") != key_text:
        raise ValueError("Invalid gateway assertion key encoding.")
    bind_subject = os.getenv("STOCKWISE_GATEWAY_BIND_SUBJECT", "false")
    if bind_subject not in {"true", "false"}:
        raise ValueError("STOCKWISE_GATEWAY_BIND_SUBJECT must be true or false.")
    return Gateway(issuer, audience, origin, key, bind_subject=bind_subject == "true")
