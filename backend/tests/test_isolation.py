from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import pytest
from sqlalchemy import inspect, make_url

from stockwise.config import Settings
from stockwise.db import database_engine
from tests.isolation import PREFIX, create_app, isolated_settings, migrate_test_database
from tests.serve_browser import listen


def test_migration_ignores_inherited_urls_and_secret_files(monkeypatch):
    monkeypatch.setenv("STOCKWISE_DATABASE_URL", "postgresql://sentinel.invalid/never")
    monkeypatch.setenv("STOCKWISE_DB_HOST", "sentinel.invalid")
    monkeypatch.setenv("STOCKWISE_DB_PASSWORD_FILE", "missing-sentinel-secret")
    monkeypatch.setenv("STOCKWISE_STORAGE", "missing-sentinel-storage")
    monkeypatch.setenv("STOCKWISE_HOLIDAY_CALENDAR", "missing-sentinel-calendar")
    with TemporaryDirectory(prefix=PREFIX) as directory:
        root = Path(directory)
        settings = migrate_test_database(root)
        assert make_url(settings.database_url).drivername == "sqlite"
        assert Path(make_url(settings.database_url).database) == root / "test.sqlite3"
        assert settings.holiday_calendar is None
        assert create_app(settings) is not None
        engine = database_engine(settings.database_url)
        try:
            assert {"dataset_versions", "alembic_version"} <= set(inspect(engine).get_table_names())
        finally:
            engine.dispose()
    assert not root.exists()


def test_invalid_and_reused_workspaces_are_rejected(tmp_path):
    with pytest.raises(ValueError, match="new empty"):
        isolated_settings(tmp_path / "missing")
    with pytest.raises(ValueError, match="new empty"):
        isolated_settings(tmp_path)
    with TemporaryDirectory(prefix=PREFIX) as directory:
        root = Path(directory)
        existing = root / "test.sqlite3"
        existing.write_bytes(b"fixture only")
        with pytest.raises(ValueError, match="new empty"):
            migrate_test_database(root)
        assert existing.read_bytes() == b"fixture only"


def test_sessions_have_distinct_storage_and_database_paths():
    with TemporaryDirectory(prefix=PREFIX) as first, TemporaryDirectory(prefix=PREFIX) as second:
        one, two = isolated_settings(Path(first)), isolated_settings(Path(second))
        assert one.storage != two.storage
        assert one.database_url != two.database_url


def test_occupied_port_cannot_be_reused():
    with listen() as first:
        first.listen()
        port = first.getsockname()[1]
        with pytest.raises(OSError):
            listen(port)
        with listen() as second:
            assert second.getsockname()[1] != port


def test_production_configuration_can_still_read_postgres_settings(monkeypatch, tmp_path):
    secret = tmp_path / "sentinel"
    secret.write_text("test-only", encoding="utf-8")
    monkeypatch.delenv("STOCKWISE_DATABASE_URL", raising=False)
    monkeypatch.setenv("STOCKWISE_DB_HOST", "sentinel.invalid")
    monkeypatch.setenv("STOCKWISE_DB_PASSWORD_FILE", str(secret))
    monkeypatch.setenv("STOCKWISE_DB_PORT", "5432")
    monkeypatch.setenv("STOCKWISE_MAX_UPLOAD_BYTES", "1000")
    monkeypatch.setenv("STOCKWISE_READ_ONLY", "false")
    url = make_url(Settings.from_environment().database_url)
    assert (url.drivername, url.host) == ("postgresql+psycopg", "sentinel.invalid")

def test_existing_file_cannot_win_race_to_migration():
    with TemporaryDirectory(prefix=PREFIX) as directory:
        root = Path(directory)
        configuration = isolated_settings(root)
        existing = root / "test.sqlite3"
        existing.write_bytes(b"fixture only")
        with patch("tests.isolation.isolated_settings", return_value=configuration), pytest.raises(FileExistsError):
            migrate_test_database(root)
        assert existing.read_bytes() == b"fixture only"
