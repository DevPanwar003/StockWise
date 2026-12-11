from datetime import datetime, timezone

from sqlalchemy import JSON, BigInteger, DateTime, ForeignKey, Index, Integer, String, Text, create_engine, event
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class DatasetVersion(Base):
    __tablename__ = "dataset_versions"

    version: Mapped[int] = mapped_column(Integer, primary_key=True)
    id: Mapped[str] = mapped_column(String(36), unique=True)
    filename: Mapped[str] = mapped_column(String(200))
    bytes: Mapped[int] = mapped_column(BigInteger)
    sha256: Mapped[str] = mapped_column(String(64))
    uploaded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    preview: Mapped[dict] = mapped_column(JSON)
    mapping: Mapped[dict | None] = mapped_column(JSON)
    report: Mapped[dict | None] = mapped_column(JSON)
    report_id: Mapped[str | None] = mapped_column(String(36))
    activated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    incremental_base: Mapped[int | None] = mapped_column(Integer)
    incremental_digest: Mapped[str | None] = mapped_column(String(64))


class WorkspaceDataset(Base):
    __tablename__ = "workspace_dataset"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    active_version: Mapped[int | None] = mapped_column(ForeignKey("dataset_versions.version"))


class ModelRun(Base):
    __tablename__ = "model_runs"
    __table_args__ = (Index("ix_model_runs_series_lookup", "dataset_version", "status", "finished_at"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    dataset_version: Mapped[int] = mapped_column(ForeignKey("dataset_versions.version"), index=True)
    product: Mapped[str] = mapped_column(Text)
    store: Mapped[str | None] = mapped_column(Text)
    seed: Mapped[int] = mapped_column(Integer)
    pipeline_version: Mapped[str] = mapped_column(String(30))
    status: Mapped[str] = mapped_column(String(20))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    result: Mapped[dict | None] = mapped_column(JSON)
    error: Mapped[str | None] = mapped_column(String(300))
    selected_model: Mapped[str | None] = mapped_column(String(30))



class ScenarioRun(Base):
    __tablename__ = "scenario_runs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    dataset_version: Mapped[int] = mapped_column(ForeignKey("dataset_versions.version"))
    name: Mapped[str | None] = mapped_column(String(120))
    scope: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, index=True)
    result: Mapped[dict] = mapped_column(JSON)


class PlanningForecast(Base):
    __tablename__ = "planning_forecasts"

    series_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("model_runs.id"))
    model: Mapped[str] = mapped_column(String(30))
    artifact_version: Mapped[str] = mapped_column(String(64))
    origin: Mapped[int] = mapped_column(Integer)
    values: Mapped[list] = mapped_column(JSON)


class InventorySnapshot(Base):
    __tablename__ = "inventory_snapshots"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    dataset_version: Mapped[int] = mapped_column(ForeignKey("dataset_versions.version"), index=True)
    source: Mapped[str] = mapped_column(String(12))
    snapshot_date: Mapped[str] = mapped_column(String(10))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    payload: Mapped[dict] = mapped_column(JSON)


class ActiveInventory(Base):
    __tablename__ = "active_inventory"

    dataset_version: Mapped[int] = mapped_column(ForeignKey("dataset_versions.version"), primary_key=True)
    snapshot_id: Mapped[str | None] = mapped_column(ForeignKey("inventory_snapshots.id"))



def database_engine(url: str):
    engine = create_engine(url, pool_pre_ping=True, hide_parameters=True)
    if engine.dialect.name == "sqlite":
        @event.listens_for(engine, "connect")
        def enforce_foreign_keys(connection, _record):
            connection.execute("PRAGMA foreign_keys=ON")
    return engine


def timestamp(value: datetime | None) -> str | None:
    if value is None:
        return None
    return value.replace(tzinfo=value.tzinfo or timezone.utc).isoformat()







