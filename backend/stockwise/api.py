import asyncio
import codecs
import hashlib
import os
from shutil import copyfileobj
import unicodedata
from contextlib import asynccontextmanager
from functools import partial
from pathlib import Path
from tempfile import gettempdir
from urllib.parse import unquote
from uuid import UUID, uuid4

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field, StrictStr
from sqlalchemy import func, make_url, select, update
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from .artifact_paths import checked_directory, checked_stat, open_artifact, uuid_path
from .config import Settings
from .entitlements import check_dataset, enforce_limit, lock_usage, require_feature
from .recovery_bundle import MARKER
from .release import configure_release
from .csv_data import ALIASES, DataError, check_mapping, preview
from .db import DatasetVersion, WorkspaceDataset, database_engine, timestamp, utc_now
from .profiling import profile
from .demand_api import demand_router, get_active
from .incremental_sales import stage_incremental
from .worksheet_imports import integration_router
from .statistical_api import statistical_router
from .feature_api import feature_router
from .model_api import model_router, recover_interrupted_runs
from .forecast_studio_api import forecast_router
from .inventory_risk_api import assess_router
from .inventory_snapshot_api import inventory_snapshot_router
from .goods_receipts import receipts_router
from .ledger_api import ledger_router
from .purchase_invoices import invoices_router
from .purchase_orders import purchase_router
from .replenishment_api import replenishment_router
from .insights_api import insights_router
from .command_center import command_router
from .alert_api import alert_router
from .decision_api import decision_router
from .monitoring import monitor_until_stopped
from .monitoring_api import monitoring_router
from .report_api import reports_router
from .operational_api import operational_router
from .reporting import JOBS, tick_report
from .scenario_api import scenario_router
from .supplier_api import supplier_router
from .supplier_performance import supplier_performance_router
from .stock_transfer_api import transfer_router
from .multi_supplier_api import multi_supplier_router


class MappingRequest(BaseModel):
    mapping: dict[StrictStr, StrictStr] = Field(max_length=len(ALIASES))


class IncrementalSalesRequest(BaseModel):
    version: int = Field(ge=1, strict=True)
    csv: str = Field(min_length=1, max_length=400_000)
    name: str = Field(min_length=5, max_length=200)


class ActivateRequest(BaseModel):
    report_id: UUID
    acknowledge_issues: bool = False


def filename_label(encoded: str) -> str:
    try:
        name = unquote(encoded, errors="strict").replace("\\", "/").rsplit("/", 1)[-1]
    except UnicodeError as exc:
        raise HTTPException(422, "Filename is not valid UTF-8.") from exc
    name = "".join(char for char in name if not unicodedata.category(char).startswith("C")).strip()
    if len(name) > 200 or not name.lower().endswith(".csv") or len(name) < 5:
        raise HTTPException(422, "Choose a .csv file with a filename of at most 200 characters.")
    return name


def summary(dataset: DatasetVersion, active_version: int | None) -> dict:
    return {
        "id": dataset.id, "version": dataset.version, "filename": dataset.filename,
        "bytes": dataset.bytes, "sha256": dataset.sha256, "uploaded_at": timestamp(dataset.uploaded_at),
        "activated_at": timestamp(dataset.activated_at),
        "is_active": active_version == dataset.version,
        "status": "confirmed" if dataset.activated_at else "reviewed" if dataset.report else "draft",
        "row_count": dataset.report["row_count"] if dataset.report else None,
        "incremental_base": dataset.incremental_base,
    }


def details(dataset: DatasetVersion, active_version: int | None) -> dict:
    return {
        **summary(dataset, active_version), "preview": dataset.preview, "mapping": dataset.mapping,
        "report": dataset.report, "report_id": dataset.report_id,
    }


def get_dataset(session: Session, dataset_id: UUID) -> DatasetVersion:
    dataset = session.scalar(select(DatasetVersion).where(DatasetVersion.id == str(dataset_id)))
    if dataset is None:
        raise HTTPException(404, "Dataset version was not found.")
    return dataset


def pointer(session: Session) -> WorkspaceDataset:
    workspace = session.get(WorkspaceDataset, 1)
    if workspace is None:
        raise RuntimeError("Run Alembic migrations before starting the API.")
    return workspace


def _workspace_app(settings: Settings, *, isolated_demo: bool = False, tenant_id: str | None = None, catalog=None) -> FastAPI:
    if isolated_demo:
        root = settings.storage.resolve()
        url = make_url(settings.database_url)
        if (settings.gateway is not None or root.parent != Path(gettempdir()).resolve()
                or not root.name.startswith("stockwise-test-") or url.drivername != "sqlite"
                or not url.database or Path(url.database).resolve() != root / "test.sqlite3"):
            raise ValueError("Unauthenticated demos require isolated temporary SQLite storage.")
    engine = database_engine(settings.database_url)
    raw = settings.storage / "raw"
    processed = settings.storage / "processed"

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        if (settings.storage / MARKER).exists():
            raise RuntimeError("The workspace has an incomplete offline restore.")
        if tenant_id is not None:
            from .tenant_runtime import verify_database
            await run_in_threadpool(verify_database, engine, tenant_id)
        settings.storage.mkdir(parents=True, exist_ok=True)
        checked_directory(settings.storage)
        for directory in (raw, processed, settings.storage / "models"):
            directory.mkdir(exist_ok=True)
            checked_directory(directory)
        stop = asyncio.Event()
        workers = []
        if not settings.read_only and (settings.gateway is not None or isolated_demo):
            await run_in_threadpool(recover_interrupted_runs, engine)
            artifacts = settings.storage / "models"
            runners = [partial(tick_report, cadence=cadence) for cadence in JOBS]
            workers = [asyncio.create_task(monitor_until_stopped(stop, engine, processed, artifacts))]
            workers.extend(asyncio.create_task(monitor_until_stopped(stop, engine, processed, artifacts, runner))
                           for runner in runners)
        try:
            yield
        finally:
            stop.set()
            await asyncio.gather(*workers)
            engine.dispose()

    from .access_control import workspace_authorization

    secured = tenant_id is not None
    api = FastAPI(title="StockWise Dataset API", lifespan=lifespan,
                  dependencies=[Depends(workspace_authorization(engine))] if secured else [],
                  docs_url=None if secured or settings.read_only else "/docs",
                  redoc_url=None if secured or settings.read_only else "/redoc",
                  openapi_url=None if secured or settings.read_only else "/openapi.json")
    configure_release(api, engine, settings.storage, settings.read_only, settings.gateway, isolated_demo, workspace_id=tenant_id, limits=settings.limits)

    @api.get("/api/datasets")
    def datasets(offset: int = Query(0, ge=0), limit: int = Query(20, ge=1, le=100)):
        with Session(engine) as session:
            active_version = pointer(session).active_version
            active = session.get(DatasetVersion, active_version) if active_version is not None else None
            versions = list(session.scalars(
                select(DatasetVersion).order_by(DatasetVersion.version.desc()).offset(offset).limit(limit + 1)
            ))
            return {
                "active": summary(active, active_version) if active else None,
                "versions": [summary(dataset, active_version) for dataset in versions[:limit]],
                "next_offset": offset + limit if len(versions) > limit else None,
                "max_upload_bytes": settings.max_bytes,
            }

    @api.get("/api/datasets/{dataset_id}")
    def read_dataset(dataset_id: UUID):
        with Session(engine) as session:
            return details(get_dataset(session, dataset_id), pointer(session).active_version)

    @api.get("/api/datasets/{dataset_id}/original")
    def download_original(dataset_id: UUID):
        with Session(engine) as session:
            dataset = get_dataset(session, dataset_id)
            source = raw / f"{dataset_id}.csv"
            try:
                info = checked_stat(source)
            except OSError:
                raise HTTPException(404, "The original dataset file is unavailable.") from None
            return FileResponse(
                source, filename=dataset.filename, media_type="application/octet-stream", stat_result=info,
                headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "no-store"},
            )

    def save_upload(stage: Path, target: Path, dataset_id: UUID, filename: str, size: int, checksum: str,
                    original_mapping: dict | None = None, *, reuse_existing: bool = False,
                    incremental: tuple[int, str] | None = None) -> dict:
        first_rows = preview(stage)
        if incremental:
            first_rows["suggested_mapping"] = original_mapping
        else:
            first_rows["suggested_mapping"].update(original_mapping or {})
        with Session(engine) as session:
            session.execute(update(WorkspaceDataset).where(WorkspaceDataset.id == 1).values(
                active_version=WorkspaceDataset.active_version))
            active_version = pointer(session).active_version
            if incremental:
                base_version, batch_digest = incremental
                existing = session.scalar(select(DatasetVersion).where(
                    DatasetVersion.incremental_base == base_version, DatasetVersion.incremental_digest == batch_digest))
                if existing:
                    return {**details(existing, active_version), "reused": True}
                if active_version != base_version:
                    raise HTTPException(409, "Active sales changed while staging the increment. Review against the current version.")
            if reuse_existing:
                existing = session.scalar(select(DatasetVersion).where(DatasetVersion.sha256 == checksum)
                    .order_by((DatasetVersion.version == (active_version or 0)).desc(), DatasetVersion.version).limit(1))
                if existing:
                    return {**details(existing, active_version), "reused": True}
            count, total = session.execute(select(func.count(), func.coalesce(func.sum(DatasetVersion.bytes), 0))).one()
            plan = require_feature(session)
            if plan:
                enforce_limit("retained original CSV bytes", total + size, plan.storage_bytes)
            if count >= settings.limits.dataset_versions or total + size > settings.limits.dataset_bytes:
                raise HTTPException(413, "The workspace dataset storage quota is exhausted.")
            dataset = DatasetVersion(
                id=str(dataset_id), filename=filename, bytes=size, sha256=checksum, preview=first_rows,
                incremental_base=incremental[0] if incremental else None,
                incremental_digest=incremental[1] if incremental else None,
            )
            session.add(dataset)
            session.flush()
            result = details(dataset, None)
            os.replace(stage, target)
            try:
                session.commit()
            except Exception:
                target.unlink(missing_ok=True)
                raise
            return result

    @api.post("/api/datasets", status_code=201)
    async def upload(request: Request, response: Response):
        if request.headers.get("content-type", "").split(";")[0].strip().lower() != "text/csv":
            raise HTTPException(415, "Send the original CSV as text/csv.")
        if request.headers.get("content-encoding", "identity").strip().lower() != "identity":
            raise HTTPException(415, "Upload an uncompressed UTF-8 CSV file.")
        filename = filename_label(request.headers.get("x-filename", ""))
        dataset_id = uuid4()
        stage = raw / f"{dataset_id}.part"
        target = raw / f"{dataset_id}.csv"
        digest = hashlib.sha256()
        decoder = codecs.getincrementaldecoder("utf-8")()
        size = 0
        limit_message = f"The CSV exceeds the {settings.max_bytes:,}-byte upload limit."
        content_length = request.headers.get("content-length")
        if content_length is not None and content_length.isdecimal() and (len(content_length) > 12 or int(content_length) > settings.max_bytes):
            raise HTTPException(413, limit_message)
        try:
            with stage.open("xb") as stream:
                async for chunk in request.stream():
                    size += len(chunk)
                    if size > settings.max_bytes:
                        raise HTTPException(413, limit_message)
                    if b"\x00" in chunk:
                        raise DataError("The upload must be UTF-8 CSV text without null bytes.")
                    decoder.decode(chunk)
                    digest.update(chunk)
                    stream.write(chunk)
            decoder.decode(b"", final=True)
            if not size:
                raise HTTPException(422, "The CSV is empty.")
            result = await run_in_threadpool(save_upload, stage, target, dataset_id, filename, size, digest.hexdigest(),
                                             reuse_existing=True)
            if result.get("reused"):
                response.status_code = 200
            return result
        except UnicodeDecodeError:
            raise HTTPException(422, "Save the file as UTF-8 CSV and try again.") from None
        except DataError as error:
            raise HTTPException(422, str(error)) from error
        finally:
            stage.unlink(missing_ok=True)

    @api.post("/api/datasets/incremental", status_code=201)
    def increment_sales(body: IncrementalSalesRequest, response: Response):
        name = filename_label(body.name)
        batch_digest = hashlib.sha256(body.csv.encode()).hexdigest()
        with Session(engine) as session:
            active = pointer(session).active_version
            prior = session.scalar(select(DatasetVersion).where(
                DatasetVersion.incremental_base == body.version, DatasetVersion.incremental_digest == batch_digest))
            if prior:
                response.status_code = 200
                return {**details(prior, active), "reused": True}
            base = get_active(engine, body.version, reader=session)
            original, mapping = raw / f"{base.id}.csv", base.mapping
        identifier = uuid4()
        stage = raw / f"{identifier}.part"
        try:
            added, replayed = stage_incremental(original, stage, body.csv, mapping, settings.max_bytes)
            if not added:
                with Session(engine) as session:
                    current = get_active(engine, body.version, reader=session)
                    response.status_code = 200
                    return {**details(current, current.version), "reused": True, "added": 0, "replayed": replayed}
            with stage.open("rb") as stream:
                checksum = hashlib.file_digest(stream, "sha256").hexdigest()
            result = save_upload(stage, raw / f"{identifier}.csv", identifier, name, stage.stat().st_size, checksum,
                                 mapping, incremental=(body.version, batch_digest))
            if result.get("reused"):
                response.status_code = 200
            return {**result, "added": added, "replayed": replayed}
        except DataError as error:
            raise HTTPException(422, str(error)) from error
        finally:
            stage.unlink(missing_ok=True)

    @api.post("/api/datasets/{dataset_id}/remap", status_code=201)
    def remap(dataset_id: UUID):
        with Session(engine) as session:
            source = get_dataset(session, dataset_id)
            if source.incremental_base is not None and source.activated_at is None:
                raise HTTPException(409, "An incremental draft must keep the reviewed base mapping.")
            filename, size, checksum = source.filename, source.bytes, source.sha256
            original_mapping = source.mapping or {}
        new_id = uuid4()
        stage = raw / f"{new_id}.part"
        try:
            with open_artifact(raw / f"{dataset_id}.csv", "rb") as source, stage.open("xb") as destination:
                copyfileobj(source, destination)
            return save_upload(stage, raw / f"{new_id}.csv", new_id, filename, size, checksum, original_mapping)
        finally:
            stage.unlink(missing_ok=True)

    @api.post("/api/datasets/{dataset_id}/validate")
    def validate(dataset_id: UUID, body: MappingRequest):
        with Session(engine) as session:
            dataset = get_dataset(session, dataset_id)
            if dataset.activated_at:
                raise HTTPException(409, "Confirmed versions are immutable. Upload another CSV to make changes.")
            if dataset.incremental_base is not None and body.mapping != session.get(DatasetVersion, dataset.incremental_base).mapping:
                raise HTTPException(422, "Use the inherited mapping for an incremental sales draft.")
            previous_report_id = dataset.report_id
            columns = dataset.preview["columns"]
        report_id = str(uuid4())
        stage = processed / f"{report_id}.part"
        target = processed / f"{report_id}.jsonl"
        try:
            check_mapping(body.mapping, columns)
            report = profile(raw / f"{dataset_id}.csv", stage, body.mapping)
            with Session(engine) as session:
                lock_usage(session)
                check_dataset(session, report)
                changed = session.execute(
                    update(DatasetVersion).where(
                        DatasetVersion.id == str(dataset_id),
                        DatasetVersion.activated_at.is_(None),
                        DatasetVersion.report_id == previous_report_id,
                    ).values(mapping=body.mapping, report=report, report_id=report_id)
                )
                if changed.rowcount != 1:
                    raise HTTPException(409, "This version changed during validation. Reopen it and try again.")
                dataset = get_dataset(session, dataset_id)
                result = details(dataset, pointer(session).active_version)
                os.replace(stage, target)
                try:
                    session.commit()
                except Exception:
                    target.unlink(missing_ok=True)
                    raise
                return result
        except DataError as error:
            raise HTTPException(422, str(error)) from error
        finally:
            stage.unlink(missing_ok=True)

    @api.post("/api/datasets/{dataset_id}/activate")
    def activate(dataset_id: UUID, body: ActivateRequest):
        with Session(engine) as session:
            # Lock the workspace pointer across activations, including on SQLite.
            session.execute(update(WorkspaceDataset).where(WorkspaceDataset.id == 1).values(
                active_version=WorkspaceDataset.active_version))
            workspace = pointer(session)
            dataset = get_dataset(session, dataset_id)
            if dataset.incremental_base is not None and dataset.activated_at is None and workspace.active_version != dataset.incremental_base:
                raise HTTPException(409, "Active sales changed. Reconcile this increment against the current sales version.")
            if not dataset.report or dataset.report_id != str(body.report_id):
                raise HTTPException(409, "Validate the current mapping before confirming this dataset.")
            check_dataset(session, dataset.report)
            if not dataset.report["usable_rows"]:
                raise HTTPException(422, "At least one record must have a valid date, product ID and units sold.")
            if dataset.report["issues"] and not body.acknowledge_issues:
                raise HTTPException(422, "Acknowledge the quality findings before activation.")
            try:
                checked_stat(uuid_path(processed, dataset.report_id, ".jsonl"))
            except OSError:
                raise HTTPException(409, "The validated dataset artifact is unavailable.") from None
            changed = session.execute(
                update(DatasetVersion).where(
                    DatasetVersion.id == str(dataset_id), DatasetVersion.report_id == str(body.report_id),
                ).values(activated_at=dataset.activated_at or utc_now())
            )
            if changed.rowcount != 1:
                raise HTTPException(409, "The quality report changed. Reopen the dataset and review it.")
            workspace.active_version = dataset.version
            result = details(dataset, dataset.version)
            session.commit()
            return result

    api.include_router(demand_router(engine, processed))
    api.include_router(inventory_snapshot_router(engine, processed, settings.read_only))
    api.include_router(statistical_router(engine, processed))
    api.include_router(feature_router(engine, processed, settings.holiday_calendar))
    api.include_router(model_router(engine, processed, settings.storage / "models", settings.holiday_calendar, settings.read_only))
    api.include_router(forecast_router(engine, processed, settings.storage / "models"))
    api.include_router(assess_router(engine, processed, settings.storage / "models", read_only=settings.read_only))
    api.include_router(replenishment_router(engine, processed, settings.storage / "models", read_only=settings.read_only))
    api.include_router(insights_router(engine, processed, settings.storage / "models"))
    api.include_router(command_router(engine, processed, settings.storage / "models", settings.read_only))
    api.include_router(decision_router(engine, processed, settings.storage / "models", settings.read_only))
    api.include_router(operational_router(engine, settings.read_only))
    api.include_router(reports_router(engine, settings.read_only))
    api.include_router(monitoring_router(engine, settings.read_only))
    api.include_router(alert_router(engine, processed, settings.storage / "models", settings.read_only))
    api.include_router(purchase_router(engine, settings.read_only))
    api.include_router(receipts_router(engine, settings.read_only))
    api.include_router(invoices_router(engine, settings.read_only))
    api.include_router(ledger_router(engine, settings.read_only))
    api.include_router(supplier_router(engine, processed, settings.read_only))
    if not settings.read_only:
        api.include_router(integration_router(engine, processed))
    api.include_router(supplier_performance_router(engine, settings.read_only))
    api.include_router(transfer_router(engine, processed, settings.storage / "models", settings.read_only))
    api.include_router(multi_supplier_router(engine, processed, settings.storage / "models", settings.read_only))
    api.include_router(scenario_router(engine, processed, settings.storage / "models", settings.read_only))
    if catalog is not None:
        from .access_control import security_router
        from .onboarding import onboarding_router
        from .system_operations import operator_router
        from .subscription_api import subscription_router
        api.include_router(subscription_router(engine, catalog, settings))
        api.include_router(operator_router(engine, settings))
        api.include_router(security_router(catalog, engine))
        api.include_router(onboarding_router(catalog, engine, processed, settings.storage / "models", settings.read_only))
    return api


def create_app(settings: Settings | None = None, *, isolated_demo: bool = False) -> FastAPI:
    settings = settings or Settings.from_environment()
    if isolated_demo:
        return _workspace_app(settings, isolated_demo=True)
    from .tenant_runtime import tenant_app
    return tenant_app(settings, _workspace_app)


app = create_app()
