import os
from importlib.util import find_spec
from .gateway_config import Gateway, gateway_from_environment
from dataclasses import dataclass, field
from pathlib import Path

from sqlalchemy import URL
from sqlalchemy.engine import make_url

from .security_limits import Limits

UPLOAD_LIMIT = 25 * 1024 * 1024


def flag(name: str, default=False) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    value = value.lower().strip()
    if value in {"true", "1"}:
        return True
    if value in {"false", "0"}:
        return False
    raise ValueError(f"{name} must be true or false.")


def database_url(storage: Path) -> str:
    url = os.getenv("STOCKWISE_DATABASE_URL")
    host = os.getenv("STOCKWISE_DB_HOST")
    if url and host:
        raise ValueError("Choose STOCKWISE_DATABASE_URL or the STOCKWISE_DB_* settings.")
    if find_spec("_sqlite3") is None and not host and (not url or make_url(url).get_backend_name() != "postgresql"):
        raise ValueError("This runtime requires PostgreSQL. Configure STOCKWISE_DB_HOST or a PostgreSQL STOCKWISE_DATABASE_URL.")
    if url:
        return url
    if not host:
        return f"sqlite:///{(storage / 'stockwise.db').as_posix()}"
    password_path = os.getenv("STOCKWISE_DB_PASSWORD_FILE")
    if not password_path:
        raise ValueError("A PostgreSQL secret file is required with STOCKWISE_DB_HOST.")
    try:
        with Path(password_path).open("r", encoding="utf-8-sig") as source:
            password = source.read(4097)
        if len(password) > 4096:
            raise ValueError
        password = password.rstrip("\r\n")
    except (OSError, ValueError):
        raise ValueError("The PostgreSQL secret file is unreadable or invalid.") from None
    if not password:
        raise ValueError("The PostgreSQL secret file is empty.")
    return URL.create("postgresql+psycopg", username=os.getenv("STOCKWISE_DB_USER", "stockwise"),
                      password=password, host=host, port=int(os.getenv("STOCKWISE_DB_PORT", "5432")),
                      database=os.getenv("STOCKWISE_DB_NAME", "stockwise")).render_as_string(hide_password=False)


@dataclass(frozen=True)
class Settings:
    storage: Path
    database_url: str = field(repr=False)
    max_bytes: int
    holiday_calendar: Path | None = None
    read_only: bool = False
    gateway: Gateway | None = None
    limits: Limits = field(default_factory=Limits)

    @classmethod
    def from_environment(cls) -> "Settings":
        storage = Path(os.getenv("STOCKWISE_STORAGE", "./var")).resolve()
        max_bytes = int(os.getenv("STOCKWISE_MAX_UPLOAD_BYTES", str(UPLOAD_LIMIT)))
        if not 0 < max_bytes <= UPLOAD_LIMIT:
            raise ValueError(f"STOCKWISE_MAX_UPLOAD_BYTES must be between 1 and {UPLOAD_LIMIT}.")
        calendar = os.getenv("STOCKWISE_HOLIDAY_CALENDAR")
        return cls(storage, database_url(storage), max_bytes, Path(calendar).resolve() if calendar else None,
                   flag("STOCKWISE_READ_ONLY"), gateway_from_environment(), Limits.from_environment())
