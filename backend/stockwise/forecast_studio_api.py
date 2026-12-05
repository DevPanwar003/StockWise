from datetime import date
import logging
from pathlib import Path
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, Field
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from .artifact_paths import uuid_path
from .automatic_selection import BASELINES
from .backtesting import HORIZONS
from .db import ModelRun, timestamp
from .demand import Filters
from .demand_api import get_active, load_index
from .feature_api import feature_index
from .features import HolidayCalendar
from .forecasting import MIN_HISTORY, PIPELINE_VERSION, day_string
from .forecast_studio import project
from .forecast_monitoring import apply_daily_intervals, artifact_regime
from .model_api import load_artifact
from .planning_forecasts import save_forecast, series_id

logger = logging.getLogger(__name__)


class SeriesRequest(BaseModel):
    version: int = Field(ge=1)
    product: str = Field(min_length=1, max_length=4096)
    store: str | None = Field(None, max_length=4096)
    category: str | None = Field(None, max_length=4096)


class ForecastRequest(SeriesRequest):
    run_id: UUID
    model: str = Field(max_length=30)
    horizon: Literal[7, 14, 30] = 7
    history_days: Literal[30, 90, 180] = 90


def usable_models(run: ModelRun):
    if run.status != "completed" or run.pipeline_version != PIPELINE_VERSION:
        return []
    return [row for row in (run.result or {}).get("models", []) if row["status"] == "trained" and row["artifact_version"]]


def model_metadata(run: ModelRun, model: dict) -> dict:
    return {"run_id": run.id, "model": model["model"], "name": model["name"], "artifact_version": model["artifact_version"],
            "pipeline_version": run.pipeline_version, "trained_at": timestamp(run.finished_at),
            "recommended": run.result["recommended"] == model["model"], "selected": run.selected_model == model["model"]}


def automatic_choices(runs):
    """Resolve horizon-specific, saved-artifact choices without retraining."""
    choices = {}
    baseline = next((model_metadata(run, model) for run in runs for name in BASELINES
                     for model in usable_models(run) if model["model"] == name), None)
    for run in runs:
        report = (run.result or {}).get("backtest")
        if not report or not report.get("auto") or report["horizon"] in choices:
            continue
        auto = report["auto"]
        saved = next((model for model in usable_models(run) if model["model"] == auto["model"]), None)
        if saved:
            choices[report["horizon"]] = {**auto, "choice": model_metadata(run, saved)}
    for horizon in HORIZONS:
        choices.setdefault(horizon, {
            "status": "fallback" if baseline else "insufficient_evidence", "choice": baseline,
            "reason": ("Using a saved baseline. No compatible automatic selection is available for this horizon."
                       if baseline else "Train a rolling backtest for this exact series and horizon in Model Lab."),
            "profile": None, "windows": 0, "validation": None,
        })
    return choices


def forecast_router(engine: Engine, processed: Path, artifacts: Path) -> APIRouter:
    router = APIRouter(prefix="/api/forecasts", tags=["Forecast Studio"])

    def active_series(body: SeriesRequest):
        dataset = get_active(engine, body.version)
        sales = load_index(dataset, processed)
        mapping = dataset.mapping or {}
        if "store_id" in mapping and not body.store:
            raise HTTPException(422, "Select a store before forecasting.")
        key = (body.product, body.store if "store_id" in mapping else None)
        index = feature_index(uuid_path(processed, dataset.report_id, ".jsonl"))
        if key not in index.series:
            raise HTTPException(422, "No valid observations exist for this product and store.")
        if body.category and ("category" not in mapping or not any(
            row.store == key[1] for row in sales.matching(Filters(product=key[0], store=key[1], category=body.category))
        )):
            raise HTTPException(422, "This product and store have no observations in the selected category.")
        return dataset, index, key

    @router.get("")
    def catalog(response: Response):
        response.headers["Cache-Control"] = "no-store"
        dataset = get_active(engine)
        if dataset is None:
            return {"dataset": None}
        mapping = dataset.mapping or {}
        return {"dataset": {
            "version": dataset.version, "filename": dataset.filename, "store_mapped": "store_id" in mapping,
            "category_mapped": "category" in mapping,
        }}

    @router.post("/models")
    def models(body: SeriesRequest, response: Response):
        response.headers["Cache-Control"] = "no-store"
        dataset, index, key = active_series(body)
        series = index.series[key]
        with Session(engine) as session:
            runs = session.scalars(select(ModelRun).where(
                ModelRun.dataset_version == dataset.version, ModelRun.product == key[0], ModelRun.store == key[1],
                ModelRun.status == "completed",
            ).order_by(ModelRun.finished_at.desc(), ModelRun.id).limit(20))
            runs = list(runs)
            choices = [model_metadata(run, model) for run in runs for model in usable_models(run)]
            auto = automatic_choices(runs)
        return {"models": choices, "auto": auto, "observed_days": len(series.ordered),
                "cutoff": day_string(series.ordered[-1]), "minimum_training_days": MIN_HISTORY}

    @router.post("")
    def forecast(body: ForecastRequest, response: Response):
        response.headers["Cache-Control"] = "no-store"
        dataset, index, key = active_series(body)
        series = index.series[key]
        with Session(engine) as session:
            run = session.get(ModelRun, str(body.run_id))
            if run is None or run.dataset_version != dataset.version or (run.product, run.store) != key:
                raise HTTPException(404, "The requested run does not belong to this active series.")
            model = next((row for row in usable_models(run) if row["model"] == body.model), None)
            if model is None:
                raise HTTPException(422, "This model has no compatible trained artifact for the selected series.")
            metadata = model_metadata(run, model)
            windows = run.result["windows"]
            calendar_config = run.result["configuration"]["holiday_calendar"]
            try:
                artifact = load_artifact(uuid_path(artifacts, run.id), run, body.model, model["artifact_version"], dataset.sha256)
            except (OSError, ValueError, KeyError) as error:
                logger.warning("Forecast Studio could not verify artifact for run %s", run.id, exc_info=True)
                raise HTTPException(409, "The saved model could not be verified. Train a new run in Model Lab.") from error
        calendar = (HolidayCalendar(date.fromisoformat(calendar_config["start"]), date.fromisoformat(calendar_config["end"]),
                                    frozenset(date.fromisoformat(item) for item in calendar_config["holidays"]))
                    if calendar_config else None)
        cutoff = series.ordered[-1]
        if cutoff + body.horizon > date.max.toordinal():
            raise HTTPException(422, "The selected horizon extends beyond the supported calendar.")
        try:
            result = project(index, key, cutoff, body.horizon, artifact, calendar, model["test_points"])
        except Exception as error:
            logger.exception("Forecast Studio could not apply artifact for run %s", body.run_id)
            raise HTTPException(409, "The saved model could not generate this forecast. Check the dependencies or retrain in Model Lab.") from error
        regime_start = artifact_regime(run.result, series)
        intervals = apply_daily_intervals(result["points"], model.get("interval_evidence"), regime_start=regime_start)
        if intervals["status"] == "unreliable":
            result["uncertainty"].update(level=None, reason=intervals["reason"])
        monitoring = {**run.result.get("monitoring", {}), **model.get("monitoring", {})}
        if model["test"] is None:
            result["warnings"].append("This model has no complete one-day holdout score. There is less evidence about performance on new observations.")
        start = max(series.ordered[0], cutoff - body.history_days + 1)
        history = [{"date": day_string(day), "actual": series.days[day].units if day in series.days else None}
                   for day in range(start, cutoff + 1)]
        return {
            **result, "dataset_version": dataset.version, "product": key[0], "store": key[1],
            "category": body.category, "cutoff": day_string(cutoff), "horizon": body.horizon, "history": history,
            "model": metadata, "prediction_intervals": intervals, "monitoring": monitoring, "performance": {"validation": model["validation"], "test": model["test"],
                                               "windows": windows, "test_note": model["test_note"]},
        }

    @router.post("/save")
    def save(body: ForecastRequest, response: Response):
        result = forecast(body, response)
        values = [point["forecast"] for point in result["points"]]
        if not any(value is not None for value in values):
            raise HTTPException(422, "Generate a forecast with predicted demand before saving it for planning.")
        with Session(engine) as session:
            save_forecast(session, {"series_id": series_id(result["dataset_version"], (result["product"], result["store"])),
                                    "run_id": result["model"]["run_id"], "model": result["model"]["model"],
                                    "artifact_version": result["model"]["artifact_version"],
                                    "origin": date.fromisoformat(result["cutoff"]).toordinal(), "values": values})
            session.commit()
        return {"saved": True}

    return router
