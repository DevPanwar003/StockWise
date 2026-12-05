import os
from .gateway_config import Gateway, gateway_from_environment
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import URL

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
    if url:
        return url
    if not host:
        return f"sqlite:///{(storage / 'stockwise.db').as_posix()}"
    password_path = os.getenv("STOCKWISE_DB_PASSWORD_FILE")
    if not password_path:
        raise ValueError("A PostgreSQL secret file is required with STOCKWISE_DB_HOST.")
    password = Path(password_path).read_text(encoding="utf-8-sig").rstrip("\r\n")
    if not password:
        raise ValueError("The PostgreSQL secret file is empty.")
    return URL.create("postgresql+psycopg", username=os.getenv("STOCKWISE_DB_USER", "stockwise"),
                      password=password, host=host, port=int(os.getenv("STOCKWISE_DB_PORT", "5432")),
                      database=os.getenv("STOCKWISE_DB_NAME", "stockwise")).render_as_string(hide_password=False)


@dataclass(frozen=True)
class Settings:
    storage: Path
    database_url: str
    max_bytes: int
    holiday_calendar: Path | None = None
    read_only: bool = False
    gateway: Gateway | None = None

    @classmethod
    def from_environment(cls) -> "Settings":
        storage = Path(os.getenv("STOCKWISE_STORAGE", "./var")).resolve()
        max_bytes = int(os.getenv("STOCKWISE_MAX_UPLOAD_BYTES", str(UPLOAD_LIMIT)))
        if not 0 < max_bytes <= UPLOAD_LIMIT:
            raise ValueError(f"STOCKWISE_MAX_UPLOAD_BYTES must be between 1 and {UPLOAD_LIMIT}.")
        calendar = os.getenv("STOCKWISE_HOLIDAY_CALENDAR")
        return cls(storage, database_url(storage), max_bytes, Path(calendar).resolve() if calendar else None,
                   flag("STOCKWISE_READ_ONLY"), gateway_from_environment())
