"""Shared active inventory snapshot and saved forecast evidence."""
import logging
import math
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from .artifact_paths import uuid_path
from .csv_data import detect_mapping
from .demand_api import load_index
from .feature_api import feature_index
from .features import FeatureIndex, HolidayCalendar, Key
from .forecast_studio import project
from .forecast_studio_api import usable_models
from .advanced_forecasting import ADVANCED_MODELS
from .forecasting import BASELINE_FEATURES, day_string
from .inventory_risk import Inventory, MAX_FORECAST_AGE, inventory_index, stock_at
from .inventory_timeline import valid_units
from .ledger import ledger_stocks
from .joint_safety_stock import joint_calibration
from .safety_calibration import baseline_path
from .model_api import load_artifact
from .db import DatasetVersion, InventorySnapshot, ModelRun, PlanningForecast
from .inventory_snapshots import active_snapshot, snapshot_summary
from .planning_forecasts import series_id
from .safety_calibration import cached_errors, calibrate, result as calibration_result

logger = logging.getLogger(__name__)
MAX_SERIES = 100


@dataclass(slots=True)
class SupplyContext:
    dataset: DatasetVersion
    index: FeatureIndex
    inventory: Inventory
    mapped: bool
    as_of: int
    snapshot: InventorySnapshot | None = None
    snapshot_rows: dict | None = None
    path: Path | None = None
    ledger_rows: dict | None = None

    def assessment_day(self, key):
        return (self.ledger_rows or {}).get(key, {}).get("assessment_day", self.as_of)

    def keys(self, scope: str) -> list[Key]:
        query = scope.strip().casefold()
        return sorted(
            (key for key in self.index.series.keys() | self.inventory.snapshots.keys() | (self.ledger_rows or {}).keys()
             if query in key[0].casefold() or (key[1] is not None and query in key[1].casefold())),
            key=lambda key: (key[0].casefold(), (key[1] or "").casefold(), key[0], key[1] or ""),
        )

    def stock(self, key: Key, estimate: bool):
        if key in (self.ledger_rows or {}):
            return self.ledger_rows[key]
        row = self.snapshot_rows.get(key) if self.snapshot_rows is not None else None
        dates = self.inventory.snapshots.get(key, {})
        source = "embedded"
        inbound, arrival = None, None
        if self.snapshot is not None:
            source = self.snapshot.source
            if row is None:
                return {"units": None, "provenance": "unavailable", "source_kind": source,
                        "source_date": None, "source_units": None, "source_age_days": None,
                        "inbound_units": None, "arrival_date": None,
                        "reason": "The active inventory snapshot does not contain this product-store pair."}
            day = date.fromisoformat(self.snapshot.snapshot_date).toordinal()
            dates = {day: {row["units"]}}
            inbound, arrival = row["inbound"], row["arrival"]
            if inbound and (not arrival or date.fromisoformat(arrival).toordinal() <= self.as_of) and day < self.as_of:
                estimate = False
        stock = stock_at(dates, self.index.series.get(key), self.as_of,
                         estimate, self.mapped, self.inventory.invalid_demand_days.get(key))
        if source == "simulated" and stock["units"] is not None:
            stock["reason"] = ("Simulation generated on-hand counts from recent demand for demonstration."
                               if stock["provenance"] == "observed" else
                               "Estimated from the simulated snapshot minus intervening sales for demonstration.")
        return {**stock, "source_kind": source, "inbound_units": inbound, "arrival_date": arrival}

    def metadata(self):
        _, candidates = detect_mapping(self.dataset.preview["columns"])
        return {"id": self.dataset.id, "version": self.dataset.version, "filename": self.dataset.filename,
                "as_of": day_string(self.as_of), "inventory_mapped": self.mapped,
                "inventory_ledger_series": len(self.ledger_rows or {}),
                "inventory_column": self.dataset.mapping.get("inventory"),
                "inventory_candidates": candidates,
                "inventory_series_with_snapshots": len(self.snapshot_rows if self.snapshot_rows is not None else self.inventory.snapshots),
                "inventory_snapshot": snapshot_summary(self.snapshot) if self.snapshot else None}


def supply_context(dataset, processed: Path, *, inventory_engine=None, reader: Session | None = None) -> SupplyContext:
    load_index(dataset, processed)
    path = uuid_path(processed, dataset.report_id, ".jsonl")
    indexed = feature_index(path)
    inventory = inventory_index(path)
    snapshot = (active_snapshot(inventory_engine, dataset.version, reader=reader)
                if inventory_engine is not None else None)
    legacy_day = max(indexed.latest.toordinal(), date.fromisoformat(snapshot.snapshot_date).toordinal()
                     if snapshot else inventory.latest or 0)
    ledger = {}
    if reader is not None:
        ledger = ledger_stocks(reader, dataset.version, legacy_day)
    elif inventory_engine is not None:
        with Session(inventory_engine) as session:
            if inventory_engine.dialect.name == "postgresql":
                session.connection(execution_options={"isolation_level": "REPEATABLE READ"})
            elif inventory_engine.dialect.name == "sqlite":
                session.connection().exec_driver_sql("BEGIN")
            ledger = ledger_stocks(session, dataset.version, legacy_day)
    rows = {(row["product"], row["store"]): row for row in snapshot.payload["rows"]} if snapshot else None
    return SupplyContext(dataset, indexed, inventory, bool(snapshot) or "inventory" in (dataset.mapping or {}),
                         legacy_day, snapshot, rows, path, ledger)

def models_for(session: Session, version: int, keys, *, prefer_planning: bool = False):
    remaining = set(keys)
    selected = {}
    if not remaining:
        return selected
    if prefer_planning:
        ids = {series_id(version, key): key for key in remaining}
        for saved, run in session.execute(select(PlanningForecast, ModelRun).join(ModelRun).where(
            PlanningForecast.series_id.in_(ids),
        )):
            key = ids[saved.series_id]
            choice = next((model for model in usable_models(run)
                           if model["model"] == saved.model and model["artifact_version"] == saved.artifact_version), None)
            if (run.product, run.store) != key or run.dataset_version != version:
                choice = None
            selected[key] = (run, choice, saved)
            remaining.remove(key)
    if not remaining:
        return selected
    rows = session.scalars(select(ModelRun).where(
        ModelRun.dataset_version == version, ModelRun.status == "completed",
        ModelRun.product.in_({key[0] for key in remaining}),
    ).order_by(ModelRun.finished_at.desc(), ModelRun.id).execution_options(yield_per=10))
    for run in rows:
        key = (run.product, run.store)
        if key not in remaining:
            continue
        models = usable_models(run)
        if not models:
            continue
        choice = next((row for row in models if row["model"] == run.selected_model), None)
        if choice is None:
            choice = next((row for row in models if row["model"] == run.result["recommended"]), None)
        if choice is None and len(models) == 1:
            choice = models[0]
        if choice is not None:
            selected[key] = (run, choice, None)
            remaining.remove(key)
            if not remaining:
                break
    return selected


def planning_calibration(ctx: SupplyContext, key: Key, run, model: dict, payload: dict,
                         gap: int, horizons: tuple[int, ...], service: float):
    kind, feature = payload["kind"], payload.get("feature")
    reason = None
    evidence = model.get("interval_evidence")
    baseline = kind in BASELINE_FEATURES and feature == BASELINE_FEATURES[kind]
    supported = kind == model["model"] and (baseline or kind in ADVANCED_MODELS)
    regime_start = run.result.get("calibration_regime_start")
    if "calibration_regime_start" not in run.result and run.result.get("monitoring"):
        from .forecast_monitoring import artifact_regime

        regime_start = artifact_regime(run.result, ctx.index.series[key])
    if regime_start and supported and (evidence or kind in ADVANCED_MODELS):
        from .forecast_monitoring import calibration_warning

        reason = calibration_warning(regime_start, evidence)
        if reason:
            return {days: calibration_result(days, service, reason) for days in horizons}

    window = (run.result.get("windows") or {}).get("test")
    if not gap and supported and evidence:
        provenance = (ctx.dataset.version, ctx.dataset.report_id, ctx.dataset.sha256, key, run.id,
                      model["artifact_version"], "stored_fixed_origin_v1" if baseline else "advanced_fixed_origin_v1")
        return {
            days: calibrate(days, service, len(evidence["paths"]),
                            tuple((origin, math.fsum(errors[:days])) for origin, errors in evidence["paths"]), provenance)
            if days <= evidence["horizon"] else
            calibration_result(days, service, "No cumulative fixed-origin evidence spans this planning horizon.")
            for days in horizons
        }
    if gap:
        reason = "The inventory assessment starts after the forecast origin. Comparable delayed-start errors are unavailable."
    elif (kind != model["model"] or kind not in BASELINE_FEATURES or feature != BASELINE_FEATURES[kind]):
        reason = "This model has no verified fixed-origin holdout errors for this horizon."
    elif not window or ctx.path is None:
        reason = "This model run has no chronological holdout window for fixed-origin calibration."
    if reason:
        return {days: calibration_result(days, service, reason) for days in horizons}
    try:
        start, end = (date.fromisoformat(window[field]).toordinal() for field in ("start", "end"))
    except (KeyError, TypeError, ValueError):
        return {days: calibration_result(days, service, "The model holdout dates are invalid.") for days in horizons}
    if not 2 <= start <= end == ctx.index.series[key].ordered[-1]:
        return {days: calibration_result(days, service, "The model holdout dates do not match the verified series.") for days in horizons}
    if regime_start is not None:
        start = max(start, regime_start + 1)
    provenance = (ctx.dataset.version, ctx.dataset.report_id, ctx.dataset.sha256, key, run.id,
                  model["artifact_version"], start, end)
    return {
        days: calibrate(days, service, *cached_errors(ctx.path, ctx.dataset.sha256, key, model["artifact_version"],
                                                     start, end, days, kind, feature), provenance)
        for days in horizons
    }


def joint_demand_paths(ctx, key, run, model, payload, gap, span):
    feature = payload.get("feature")
    kind = payload.get("kind")
    if gap or kind not in BASELINE_FEATURES or kind != model["model"] or feature != BASELINE_FEATURES[kind]:
        return None
    window = (run.result.get("windows") or {}).get("test")
    if not window:
        return None
    start, end = (date.fromisoformat(window[name]).toordinal() for name in ("start", "end"))
    series = ctx.index.series[key]
    if not 2 <= start <= end == series.ordered[-1]:
        return None
    from .forecast_monitoring import artifact_regime

    regime = run.result.get("calibration_regime_start")
    if "calibration_regime_start" not in run.result and run.result.get("monitoring"):
        regime = artifact_regime(run.result, series)
    start = max(start, end - 1999, (regime or 0) + 1)
    split = start + 2 * (end - start + 1) // 3 - 1

    def collect(first, last):
        blocks = []
        for origin in range(first - 1, last - span + 1, span):
            if origin not in series.days:
                continue
            observed = tuple(series.days[day].units if day in series.days else None
                             for day in range(origin + 1, origin + span + 1))
            if not all(valid_units(value) for value in observed):
                continue
            projected = baseline_path(series, origin, span, feature)
            if projected is not None:
                blocks.append((observed, projected))
        return tuple(blocks)

    if not start <= split < end:
        return None
    calibration, held = collect(start, split), collect(split + 1, end)
    provenance = (ctx.dataset.sha256, key, run.id, model["artifact_version"], start, split, end, span)
    return start, split, end, calibration, held, provenance


def forecast_evidence(ctx: SupplyContext, key: Key, selection, artifacts: Path, horizon: int,
                      calibration_request: tuple[tuple[int, ...], float] | None = None, *, joint_request=None):
    if selection is None or key not in ctx.index.series:
        return [], [], None, "No eligible forecast for this product and store. Train a model in Model Lab, then generate and save a planning forecast in Forecast Studio."
    run, model, saved = selection
    if model is None:
        return [], [], None, "The saved planning forecast is incompatible. Generate and save a new forecast in Forecast Studio."
    last_observed = ctx.index.series[key].ordered[-1]
    origin = saved.origin if saved else last_observed
    if type(origin) is not int or not 1 <= origin <= date.max.toordinal():
        return [], [], None, "The saved forecast origin is invalid. Generate and save a new planning forecast."
    if saved and not isinstance(saved.values, list):
        return [], [], None, "The saved forecast values are invalid. Generate and save a new planning forecast."
    as_of = ctx.assessment_day(key)
    gap = as_of - origin
    evidence = {"name": model["name"], "version": model["artifact_version"], "origin": day_string(origin),
                "run_id": run.id, "holdout": model["test"],
                "source": "forecast_studio" if saved else "model_lab", "status": "ready",
                "saved_horizon": len(saved.values) if saved else None}
    if gap < 0 or origin != last_observed or gap > MAX_FORECAST_AGE:
        return [], [], {**evidence, "status": "stale"}, (
            f"The forecast origin must match the latest series observation and be within {MAX_FORECAST_AGE} days "
            "of assessment. Review dataset coverage and save an updated forecast in Forecast Studio."
        )
    if as_of + horizon > date.max.toordinal():
        return [], [], {**evidence, "status": "unavailable"}, "The forecast horizon exceeds the supported calendar."
    try:
        payload = load_artifact(uuid_path(artifacts, run.id), run, model["model"], model["artifact_version"], ctx.dataset.sha256)
        calendar_config = run.result["configuration"]["holiday_calendar"]
        calendar = (HolidayCalendar(date.fromisoformat(calendar_config["start"]), date.fromisoformat(calendar_config["end"]),
                                    frozenset(date.fromisoformat(item) for item in calendar_config["holidays"]))
                    if calendar_config else None)
        # Legacy uncertainty consumers have no verified error policy for these new models.
        errors = [] if payload["kind"] in ADVANCED_MODELS else model["test_points"]
        existing = saved.values if saved else []
        values = list(existing)
        required = gap + horizon
        if len(values) < required:
            forecast = project(ctx.index, key, origin, required, payload, calendar, errors, include_intervals=False)
            values.extend(point["forecast"] for point in forecast["points"][len(values):])
        predictions = values[gap:required]
        notes = ["Forecast Studio planning forecast." if saved else
                 "Model Lab projection for this series. Save a forecast in Forecast Studio to choose a different model."]
        if saved and required > len(existing):
            notes.append("Extended the saved horizon using the same verified model and origin.")
        if gap:
            notes.append(f"Skipped {gap} forecast days before the assessment window.")
        evidence["status"] = "partial" if any(not valid_units(value) for value in predictions) else "ready"
        if joint_request:
            reader, options, lead, review, service = joint_request
            span = max(lead, options.max_lead_days) + review
            paths = None
            if all(valid_units(value) for value in predictions[:lead + review]):
                paths = joint_demand_paths(ctx, key, run, model, payload, gap, span)
            evidence["safety_calibration"] = joint_calibration(reader, ctx, key, options, paths, lead, review, service)
        elif calibration_request:
            horizons, service = calibration_request
            try:
                ready = tuple(days for days in horizons if len(predictions) >= days
                              and all(valid_units(value) for value in predictions[:days]))
                evidence["safety_calibration"] = {
                    days: calibration_result(days, service, "The current forecast is incomplete or invalid for this horizon.")
                    for days in horizons if days not in ready
                }
                if ready:
                    evidence["safety_calibration"].update(planning_calibration(ctx, key, run, model, payload, gap, ready, service))
            except (ArithmeticError, KeyError, TypeError, ValueError):
                logger.exception("Could not calibrate supply forecast run %s", run.id)
                evidence["safety_calibration"] = {
                    days: calibration_result(days, service, "Fixed-origin holdout evidence could not be evaluated.")
                    for days in horizons
                }
        return predictions, errors, evidence, " ".join(notes)
    except Exception:
        logger.exception("Could not apply supply forecast run %s", run.id)
        return [], [], {**evidence, "status": "unavailable"}, "The saved forecast could not be loaded. Review or retrain the model."
