"""Operator-only approval and resumable initialization of dedicated workspace resources."""
import argparse
import os
from hashlib import sha256
from pathlib import Path
from uuid import UUID
from zoneinfo import ZoneInfo

from alembic import command
from alembic.config import Config
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import inspect, make_url, text

from .config import Settings
from .db import database_engine
from .purchase_invoices import CURRENCY_SCALES
from .tenant_models import LEGACY_TENANT
from .tenant_runtime import verify_database


class Registration(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=120)
    industry: str = Field(min_length=1, max_length=100)
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    timezone: str = Field(min_length=1, max_length=80)
    locale: str = Field(pattern=r"^[A-Za-z]{2,3}(?:-[A-Za-z0-9]{2,8}){1,4}$")
    region: str = Field(pattern=r"^[A-Z]{2}$")
    owner_issuer: str = Field(min_length=1, max_length=255)
    owner_subject: str = Field(min_length=1, max_length=255)

    @field_validator("name", "industry")
    @classmethod
    def display_text(cls, value):
        if not value.strip() or not value.isprintable():
            raise ValueError("Enter a printable business name and industry.")
        return value.strip()

    @field_validator("owner_issuer", "owner_subject")
    @classmethod
    def gateway_identity(cls, value):
        if not value.strip() or not value.isprintable():
            raise ValueError("Enter the exact verified gateway identity.")
        return value

    @field_validator("currency")
    @classmethod
    def supported_currency(cls, currency):
        if currency not in CURRENCY_SCALES:
            raise ValueError("Currency is not supported by the purchasing workflow.")
        return currency

    @field_validator("timezone")
    @classmethod
    def known_timezone(cls, timezone):
        try:
            ZoneInfo(timezone)
        except (KeyError, ValueError) as error:
            raise ValueError("Use a valid IANA timezone.") from error
        return timezone


def database_identity(url):
    url = make_url(url)
    if url.get_backend_name() == "sqlite":
        if not url.database or not Path(url.database).is_absolute() or url.query:
            raise ValueError("Use a dedicated absolute SQLite database path.")
        return "sqlite:" + str(Path(url.database).resolve())
    if url.get_backend_name() != "postgresql" or not url.host or not url.database or url.query:
        raise ValueError("Use a dedicated database with explicit PostgreSQL host and database name.")
    return f"postgresql:{url.host.casefold()}:{url.port or 5432}:{url.database}"


def prepare_database(owner_url, runtime_url, tenant_id):
    engine = database_engine(owner_url)
    try:
        with engine.begin() as connection:
            if engine.dialect.name == "postgresql":
                connection.execute(text("SELECT pg_advisory_xact_lock(741020)"))
            else:
                connection.exec_driver_sql("BEGIN IMMEDIATE")
            tables = inspect(connection).get_table_names()
            if tables:
                if ("workspace_identity" not in tables or connection.scalar(
                        text("SELECT tenant_id FROM workspace_identity WHERE singleton = 1")) != tenant_id):
                    raise ValueError("The target database is occupied by a different workspace or application.")
            backend = Path(__file__).resolve().parents[1]
            cfg = Config(str(backend / "alembic.ini"))
            cfg.set_main_option("script_location", str(backend / "migrations").replace("%", "%%"))
            cfg.attributes.update(connection=connection, workspace_id=tenant_id,
                                  runtime_role=make_url(runtime_url).username)
            command.upgrade(cfg, "head")
    finally:
        engine.dispose()
    runtime = database_engine(runtime_url)
    try:
        verify_database(runtime, tenant_id)
    finally:
        runtime.dispose()


def provision(catalog_settings, tenant_id, registration, owner_url, runtime_url, artifact_root):
    tenant_id = str(UUID(str(tenant_id)))
    root = Path(artifact_root).absolute()
    legacy_root = catalog_settings.storage.resolve()
    target_key = database_identity(owner_url)
    if (tenant_id == LEGACY_TENANT or target_key == database_identity(catalog_settings.database_url)
            or target_key != database_identity(runtime_url) or root != root.resolve()
            or root == legacy_root or root in legacy_root.parents or legacy_root in root.parents):
        raise ValueError("Provide a distinct tenant, database and disjoint artifact root.")
    if make_url(owner_url).get_backend_name() == "postgresql" and (
        not make_url(runtime_url).username or make_url(owner_url).username == make_url(runtime_url).username
    ):
        raise ValueError("The database requires separate owner and restricted runtime roles.")
    data = {"tenant_id": tenant_id, **registration.model_dump(),
            "database_claim": sha256(target_key.encode()).hexdigest(),
            "artifact_claim": sha256(str(root).encode()).hexdigest()}
    catalog = database_engine(catalog_settings.database_url)
    try:
        reserve(catalog, data)
        return initialize(catalog, data, root, owner_url, runtime_url)
    finally:
        catalog.dispose()


def catalog_lock(connection):
    if connection.dialect.name == "postgresql":
        connection.execute(text("SELECT pg_advisory_xact_lock(741021)"))
    else:
        connection.exec_driver_sql("BEGIN IMMEDIATE")


def reserve(catalog, data):
    with catalog.begin() as connection:
        catalog_lock(connection)
        current = connection.execute(text("SELECT * FROM tenant_businesses WHERE tenant_id=:tenant_id"), data).mappings().first()
        if current is not None:
            if any(current[key] != value for key, value in data.items()):
                raise ValueError("This registration key is already bound to different approved inputs.")
            return
        used = connection.scalar(text("""SELECT 1 FROM tenant_businesses
            WHERE database_claim=:database_claim OR artifact_claim=:artifact_claim"""), data)
        if used:
            raise ValueError("These resources are already reserved by another registration.")
        connection.execute(text("INSERT INTO tenants (id,enabled) VALUES (:tenant_id,false)"), data)
        connection.execute(text("""INSERT INTO tenant_businesses
            (tenant_id,name,industry,currency,timezone,locale,region,owner_issuer,owner_subject,database_claim,artifact_claim,status)
            VALUES (:tenant_id,:name,:industry,:currency,:timezone,:locale,:region,:owner_issuer,:owner_subject,
                    :database_claim,:artifact_claim,'approved')"""), data)


def initialize(catalog, data, root, owner_url, runtime_url):
    tenant_id = data["tenant_id"]
    with catalog.begin() as connection:
        catalog_lock(connection)
        state = connection.scalar(text("SELECT status FROM tenant_businesses WHERE tenant_id=:tenant_id"), data)
        if state == "ready":
            return "ready"
        root.mkdir(parents=True, exist_ok=True)
        marker = root / (".stockwise-workspace-" + tenant_id)
        if not marker.exists():
            if any(root.iterdir()):
                raise ValueError("The artifact root is not empty or bound to this workspace.")
            marker.mkdir()
        if (marker.is_symlink() or not marker.is_dir()
                or set(root.glob(".stockwise-workspace-*")) != {marker}):
            raise ValueError("The artifact root is bound to a different workspace.")
        prepare_database(owner_url, runtime_url, tenant_id)
        connection.execute(text("""INSERT INTO tenant_memberships (issuer,subject,tenant_id,enabled,role,revision)
            VALUES (:owner_issuer,:owner_subject,:tenant_id,true,'owner',1)"""), data)
        connection.execute(text("UPDATE tenant_businesses SET status='ready' WHERE tenant_id=:tenant_id"), data)
    return "ready"


def main():
    parser = argparse.ArgumentParser(description="Approve and prepare an inactive StockWise business.")
    parser.add_argument("tenant_id", type=UUID)
    parser.add_argument("registration", type=Path)
    parser.add_argument("artifact_root", type=Path)
    args = parser.parse_args()
    registration = Registration.model_validate_json(args.registration.read_text(encoding="utf-8"))
    status = provision(Settings.from_environment(), args.tenant_id, registration,
                       os.environ["STOCKWISE_PROVISION_OWNER_URL"], os.environ["STOCKWISE_PROVISION_RUNTIME_URL"],
                       args.artifact_root)
    print(f"{args.tenant_id} {status} (inactive)")


if __name__ == "__main__":
    main()
