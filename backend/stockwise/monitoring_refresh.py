"""Refresh advisory baseline projections using newly activated observations."""
from datetime import date

from sqlalchemy import select

from .artifact_paths import uuid_path
from .db import DatasetVersion, ModelRun, PlanningForecast
from .feature_api import feature_index
from .forecast_studio import project
from .forecasting import BASELINE_FEATURES, MIN_HISTORY, day_string
from .inventory_timeline import valid_units
from .monitoring_models import MonitoringRun
from .planning_forecasts import series_id


def refresh_candidate(session, processed, version, product, store):
    dataset = session.get(DatasetVersion, version)
    key = product, store
    if (store is None) != ("store_id" not in dataset.mapping):
        return {"status": "skipped", "reason": "Select an exact product and store to refresh."}
    index = feature_index(uuid_path(processed, dataset.report_id, ".jsonl"))
    series = index.series.get(key)
    if series is None or len(series.ordered) < MIN_HISTORY:
        return {"status": "skipped", "reason": "Insufficient observed history."}
    prior = session.execute(
        select(PlanningForecast, ModelRun).join(ModelRun, PlanningForecast.run_id == ModelRun.id)
        .where(ModelRun.product == product, ModelRun.store == store, ModelRun.status == "completed")
        .order_by(PlanningForecast.origin.desc(), ModelRun.dataset_version.desc(), ModelRun.id).limit(1)
    ).first()
    if prior is None:
        return {"status": "skipped", "reason": "Save a forecast for this exact series before refreshing."}
    saved, run = prior
    cutoff = series.ordered[-1]
    if run.dataset_version == version or cutoff <= saved.origin or series.ordered[0] > saved.origin:
        return {"status": "skipped", "reason": "No eligible appended observations after the saved forecast origin."}
    model = run.selected_model or saved.model
    if model not in BASELINE_FEATURES:
        return {"status": "skipped", "reason": "This model requires explicit retraining in Model Lab."}
    horizon = len(saved.values)
    if horizon not in (7, 14, 30) or cutoff + horizon > date.max.toordinal():
        return {"status": "skipped", "reason": "The forecast horizon is unavailable."}
    if saved.series_id != series_id(run.dataset_version, key) or saved.origin not in series.days:
        return {"status": "skipped", "reason": "The saved forecast origin is missing from the new history."}
    earlier = session.scalar(select(MonitoringRun.result).where(
        MonitoringRun.result["version"].as_integer() == version,
        MonitoringRun.result["refresh"]["source_run"].as_string() == run.id,
        MonitoringRun.result["refresh"]["model"].as_string() == model,
        MonitoringRun.result["refresh"]["horizon"].as_integer() == horizon,
    ).order_by(MonitoringRun.id.desc()).limit(1))
    if earlier:
        return {**earlier["refresh"], "status": "reused"}
    payload = {"kind": model, "feature": BASELINE_FEATURES[model]}
    points = project(index, key, cutoff, horizon, payload, None, [], include_intervals=False)["points"]
    if not all(valid_units(point["forecast"]) for point in points):
        return {"status": "skipped", "reason": "Forecast inputs are incomplete at the new origin."}
    return {"status": "advisory", "product": product, "store": store, "model": model, "source_run": run.id,
            "origin": day_string(cutoff), "horizon": horizon,
            "points": [{"date": point["date"], "units": point["forecast"]} for point in points]}
