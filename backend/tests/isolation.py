"""Test-only entry points for a fresh, explicitly addressed SQLite workspace."""
import os
from pathlib import Path
from tempfile import gettempdir
from unittest.mock import patch

from alembic import command
from fastapi.testclient import TestClient
from alembic.config import Config
from sqlalchemy import URL

from stockwise.config import Settings, UPLOAD_LIMIT
from stockwise.db import database_engine

PREFIX = "stockwise-test-"
BACKEND = Path(__file__).resolve().parents[1]


def isolated_settings(root: Path, max_bytes: int = UPLOAD_LIMIT) -> Settings:
    temp = Path(gettempdir()).resolve()
    if (not root.is_absolute() or not root.name.startswith(PREFIX)
            or root.parent.resolve() != temp or root.resolve() != temp / root.name
            or not root.is_dir() or any(root.iterdir())):
        raise ValueError("Tests require a new empty StockWise directory directly under the system temp directory.")
    database = root / "test.sqlite3"
    url = URL.create("sqlite", database=database.as_posix()).render_as_string(hide_password=False)
    return Settings(root, url, max_bytes)


def migrate_test_database(root: Path, max_bytes: int = UPLOAD_LIMIT, *, workspace_id=None) -> Settings:
    settings = isolated_settings(root, max_bytes)
    # Reserve the verified path atomically before SQLite can open it.
    (root / "test.sqlite3").touch(exist_ok=False)
    config = Config(str(BACKEND / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND / "migrations").replace("%", "%%"))
    if workspace_id is not None:
        config.attributes["workspace_id"] = workspace_id
    engine = database_engine(settings.database_url)
    try:
        with engine.begin() as connection:
            config.attributes["connection"] = connection
            command.upgrade(config, "head")
    finally:
        engine.dispose()
    return settings


class LoopbackClient(TestClient):
    def __init__(self, app, **kwargs):
        super().__init__(app, base_url="http://127.0.0.1", client=("127.0.0.1", 50000), **kwargs)


def create_app(settings: Settings, *, secure: bool = False):
    # The module also constructs the default ASGI app at import time.
    environment = {key: value for key, value in os.environ.items() if not key.upper().startswith("STOCKWISE_")}
    environment.update(STOCKWISE_STORAGE=str(settings.storage), STOCKWISE_DATABASE_URL=settings.database_url)
    with patch.dict(os.environ, environment, clear=True):
        from stockwise.api import create_app as factory
    return factory(settings, isolated_demo=not secure)
