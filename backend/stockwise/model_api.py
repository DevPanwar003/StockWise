"""Persisted training runs and safe, version-checked model selection."""
import hashlib
import json
import logging
import os
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from threading import BoundedSemaphore
from typing import Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, BackgroundTasks, HTTPException, Response
from pydantic import BaseModel, Field
from sqlalchemy import Engine, select, update
from sqlalchemy.orm import Session, defer

from .artifact_paths import open_artifact, uuid_path
from .entitlements import enforce_limit, lock_usage, require_feature, training_jobs
from .db import ModelRun, timestamp, utc_now
from .demand_api import get_active, load_index
from .feature_api import feature_index
from .features import HolidayCalendar
from .forecasting import MODEL_KEYS, PIPELINE_VERSION, day_string, feature_matrix, predict, train

logger = logging.getLogger(__name__)
STALE_AFTER = timedelta(minutes=15)


class TrainRequest(BaseModel):
    version: int = Field(ge=1)
    product: str = Field(min_length=1, max_length=4096)
    store: str | None = Field(None, max_length=4096)
    seed: int = Field(42, ge=0, le=2_147_483_647)
    backtest_horizon: Literal[7, 14, 30] | None = None


class SelectRequest(BaseModel):
    model: str


def run_summary(run: ModelRun) -> dict:
    return {
        "id": run.id, "dataset_version": run.dataset_version, "product": run.product, "store": run.store,
        "seed": run.seed, "pipeline_version": run.pipeline_version, "status": run.status,
        "started_at": timestamp(run.started_at), "finished_at": timestamp(run.finished_at),
        "selected_model": run.selected_model, "error": run.error,
    }


def save_artifact(directory: Path, run_id: str, dataset_version: int, source_hash: str, seed: int,
                  model: str, payload: dict) -> str:
    envelope = {"format": PIPELINE_VERSION, "run_id": run_id, "dataset_version": dataset_version,
                "source_sha256": source_hash, "seed": seed, "model": model, "payload": payload}
    contents = json.dumps(envelope, allow_nan=False, sort_keys=True, separators=(",", ":")).encode()
    stage = directory / f"{model}.part"
    try:
        with stage.open("xb") as stream:
            stream.write(contents)
        os.replace(stage, directory / f"{model}.json")
    finally:
        stage.unlink(missing_ok=True)
    return hashlib.sha256(contents).hexdigest()


def load_artifact(directory: Path, run: ModelRun, model: str, artifact_sha: str, source_hash: str):
    if model not in MODEL_KEYS:
        raise ValueError("Unknown model.")
    with open_artifact(directory / f"{model}.json", "rb") as source:
        contents = source.read(8 * 1024 * 1024 + 1)
    if len(contents) > 8 * 1024 * 1024 or hashlib.sha256(contents).hexdigest() != artifact_sha:
        raise ValueError("Model artifact checksum does not match.")
    document = json.loads(contents)
    if (document["format"] != PIPELINE_VERSION or document["run_id"] != run.id
            or document["model"] != model or document["dataset_version"] != run.dataset_version
            or document["source_sha256"] != source_hash or document["seed"] != run.seed
            or document["payload"]["kind"] != model):
        raise ValueError("Model artifact metadata does not match.")
    return document["payload"]


def recover_interrupted_runs(engine: Engine):
    """Single-process startup recovery for work that cannot survive a restart."""
    with Session(engine) as session:
        session.execute(update(ModelRun).where(ModelRun.status == "running").values(
            status="failed", finished_at=utc_now(), error="The backend restarted during training. Start a new run.",
        ))
        session.commit()


def model_router(engine: Engine, processed: Path, artifacts: Path, calendar_path: Path | None, read_only: bool = False) -> APIRouter:
    router = APIRouter(prefix="/api/models", tags=["Model Lab"])
    holidays = HolidayCalendar.load(calendar_path) if calendar_path else None
    capacity = BoundedSemaphore(1)

    def expire_runs(session: Session, version: int):
        cutoff = datetime.now(timezone.utc) - STALE_AFTER
        session.execute(update(ModelRun).where(
            ModelRun.dataset_version == version, ModelRun.status == "running", ModelRun.started_at < cutoff,
        ).values(status="failed", finished_at=utc_now(), error="Training was interrupted or exceeded its lease. Start a new run."))
        session.commit()

    def get_run(session: Session, run_id: UUID, active_version: int) -> ModelRun:
        run = session.get(ModelRun, str(run_id))
        if run is None or run.dataset_version != active_version:
            raise HTTPException(404, "This model run is unavailable for the active dataset.")
        return run

    def training_task(run_id, dataset_version, checksum, path, key, seed, horizon):
        directory = uuid_path(artifacts, run_id)
        def persist(model, payload):
            return save_artifact(directory, run_id, dataset_version, checksum, seed, model, payload)

        def log_failure(model, phase, error):
            logger.error("Run %s %s %s failed", run_id, model, phase, exc_info=error)

        try:
            directory.mkdir(parents=True, exist_ok=False)
            result = train(feature_index(path), key, seed, holidays, persist, log_failure, backtest_horizon=horizon)
            values = {"status": "completed", "result": result, "finished_at": utc_now()}
        except Exception:
            logger.exception("Forecast run %s failed", run_id)
            values = {"status": "failed", "error": "Training failed. Start a new run or check the backend logs.",
                      "finished_at": utc_now()}
        try:
            with Session(engine) as session:
                session.execute(update(ModelRun).where(ModelRun.id == run_id, ModelRun.status == "running").values(**values))
                session.commit()
        finally:
            capacity.release()

    @router.get("/runs")
    def list_runs(response: Response):
        response.headers["Cache-Control"] = "no-store"
        dataset = get_active(engine)
        if dataset is None:
            return {"dataset": None, "runs": []}
        with Session(engine) as session:
            # Avoid a write on every history fetch unless an expired run exists.
            cutoff = utc_now() - STALE_AFTER
            expired = session.scalar(select(ModelRun.id).where(
                ModelRun.dataset_version == dataset.version, ModelRun.status == "running", ModelRun.started_at < cutoff,
            ).limit(1))
            if expired and not read_only:
                expire_runs(session, dataset.version)
            runs = session.scalars(select(ModelRun).options(defer(ModelRun.result))
                                   .where(ModelRun.dataset_version == dataset.version)
                                   .order_by(ModelRun.started_at.desc(), ModelRun.id).limit(20))
            return {
                "dataset": {"version": dataset.version, "filename": dataset.filename,
                            "store_mapped": "store_id" in (dataset.mapping or {})},
                "runs": [run_summary(run) for run in runs],
            }

    @router.post("/runs", status_code=202)
    def start(body: TrainRequest, background: BackgroundTasks):
        dataset = get_active(engine, body.version)
        load_index(dataset, processed)
        path = uuid_path(processed, dataset.report_id, ".jsonl")
        store_mapped = "store_id" in (dataset.mapping or {})
        if store_mapped and not body.store:
            raise HTTPException(422, "Select a store for this product.")
        key = (body.product, body.store if store_mapped else None)
        if key not in feature_index(path).series:
            raise HTTPException(422, "No observed sales exist for this exact product and store.")
        if not capacity.acquire(blocking=False):
            raise HTTPException(409, "A training run is in progress. Try again after that run finishes.")
        try:
            with Session(engine) as session:
                lock_usage(session)
                get_active(engine, body.version, reader=session)
                plan = require_feature(session, "training")
                if plan:
                    enforce_limit("training jobs per UTC month", training_jobs(session) + 1, plan.training_jobs)
                run = ModelRun(id=str(uuid4()), dataset_version=dataset.version, product=key[0], store=key[1],
                               seed=body.seed, pipeline_version=PIPELINE_VERSION, status="running")
                session.add(run)
                session.flush()
                result = run_summary(run)
                session.commit()
            background.add_task(training_task, result["id"], dataset.version, dataset.sha256, path, key, body.seed, body.backtest_horizon)
            return result
        except Exception:
            capacity.release()
            raise

    @router.get("/runs/{run_id}")
    def read_run(run_id: UUID, response: Response):
        response.headers["Cache-Control"] = "no-store"
        dataset = get_active(engine)
        if dataset is None:
            raise HTTPException(404, "No dataset is active.")
        with Session(engine) as session:
            run = get_run(session, run_id, dataset.version)
            if not read_only and run.status == "running" and datetime.fromisoformat(timestamp(run.started_at)) < utc_now() - STALE_AFTER:
                expire_runs(session, dataset.version)
            return {**run_summary(run), "result": run.result}

    @router.post("/runs/{run_id}/selection")
    def select_model(run_id: UUID, body: SelectRequest):
        dataset = get_active(engine)
        if dataset is None:
            raise HTTPException(404, "No dataset is active.")
        with Session(engine) as session:
            run = get_run(session, run_id, dataset.version)
            row = next((row for row in (run.result or {}).get("models", []) if row["model"] == body.model), None)
            if run.status != "completed" or not row or row["status"] != "trained" or not row["artifact_version"]:
                raise HTTPException(422, "Select a model with valid validation results and a saved artifact.")
            try:
                load_artifact(uuid_path(artifacts, run.id), run, body.model, row["artifact_version"], dataset.sha256)
            except (OSError, ValueError, KeyError) as error:
                logger.warning("Could not select model artifact for run %s", run.id, exc_info=True)
                raise HTTPException(409, "The artifact could not be verified. Train a new run.") from error
            run.selected_model = body.model
            session.commit()
            return run_summary(run)

    @router.get("/runs/{run_id}/forecast")
    def forecast(run_id: UUID, response: Response):
        response.headers["Cache-Control"] = "no-store"
        dataset = get_active(engine)
        if dataset is None:
            raise HTTPException(404, "No dataset is active.")
        with Session(engine) as session:
            run = get_run(session, run_id, dataset.version)
            if not run.selected_model:
                raise HTTPException(422, "Select a model for this run first.")
            row = next(item for item in run.result["models"] if item["model"] == run.selected_model)
            try:
                payload = load_artifact(uuid_path(artifacts, run.id), run, run.selected_model, row["artifact_version"], dataset.sha256)
                load_index(dataset, processed)
                index = feature_index(uuid_path(processed, dataset.report_id, ".jsonl"))
                key = (run.product, run.store)
                day = index.series[key].ordered[-1] + 1
                if day > date.max.toordinal():
                    raise HTTPException(422, "The next day falls outside the supported calendar.")
                config = run.result["configuration"]["holiday_calendar"]
                calendar = (HolidayCalendar(date.fromisoformat(config["start"]), date.fromisoformat(config["end"]),
                                            frozenset(date.fromisoformat(item) for item in config["holidays"]))
                            if config else None)
                estimate = predict(payload, feature_matrix(index, key, (day,), calendar))[0]
            except (OSError, ValueError, KeyError, ImportError) as error:
                logger.warning("Could not predict from saved artifact for run %s", run.id, exc_info=True)
                raise HTTPException(409, "The model could not be loaded. Train a new run.") from error
            return {"date": day_string(day), "forecast": estimate, "model": run.selected_model,
                    "artifact_version": row["artifact_version"]}

    return router
