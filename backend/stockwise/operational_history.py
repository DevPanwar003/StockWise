"""Read a scoped timeline from its source audit records."""
from datetime import date, datetime, time, timedelta, timezone
from typing import Literal

from pydantic import BaseModel, Field, model_validator
from statistics import fmean

from sqlalchemy import JSON, Integer, String, and_, case, cast, column, func, literal, select, union_all

from .alert_models import Alert, AlertEvent
from .db import ModelRun, timestamp, utc_now
from .decision_models import Decision, DecisionEvent
from .forecasting import metrics
from .inventory_timeline import valid_units
from .monitoring import utc
from .monitoring_models import MonitoringRun
from .outcome_models import DecisionOutcomeLink
from .purchase_models import PurchaseOrder, PurchaseOrderLine, PurchasingEvent

Category = Literal["alert", "decision", "monitoring", "report", "procurement", "outcome"]


class Scope(BaseModel):
    category: Category | None = None
    offset: int = Field(0, ge=0, le=100_000)
    start: date | None = None
    end: date | None = None
    product: str | None = Field(None, min_length=1, max_length=4096)
    store: str | None = Field(None, min_length=1, max_length=4096)

    @model_validator(mode="after")
    def valid_dates(self):
        self.end = self.end or utc_now().date()
        self.start = self.start or self.end - timedelta(days=min(29, self.end.toordinal() - 1))
        if not self.start <= self.end <= utc_now().date() or (self.end - self.start).days >= 366:
            raise ValueError("Select a period of up to 366 days ending today or earlier.")
        return self

    @property
    def bounds(self):
        return (datetime.combine(self.start, time.min, timezone.utc),
                datetime.combine(self.end + timedelta(days=1), time.min, timezone.utc))

    def filters(self, product, store):
        return tuple(field == value for field, value in ((product, self.product), (store, self.store)) if value is not None)


def event(category, key, at, product, store, state, description, reference, version):
    return select(literal(category).label("category"), cast(key, String).label("id"), at.label("at"),
                  cast(product, String).label("product"), cast(store, String).label("store"),
                  cast(state, String).label("state"), cast(description, String).label("description"),
                  cast(reference, String).label("reference"), version.label("version"))


def procurement_filter(dialect, scope):
    stored = PurchasingEvent.response
    items = (func.json_each(stored, "$.lines") if dialect == "sqlite" else func.json_array_elements(stored["lines"]))
    lines = items.table_valued(column("value", JSON)).alias("audit_line")
    item = lines.c.value
    line_ref = item["order_line_id"].as_string()
    direct = and_(line_ref.is_(None), *scope.filters(item["product"].as_string(), item["store"].as_string()))
    receipt = select(PurchaseOrderLine.id).where(
        PurchaseOrderLine.id == line_ref, PurchaseOrderLine.order_id == PurchasingEvent.order_id,
        *scope.filters(PurchaseOrderLine.terms["product"].as_string(), PurchaseOrderLine.terms["store"].as_string()),
    ).correlate(PurchasingEvent, lines).exists()
    return select(literal(1)).select_from(lines).where(direct | receipt).correlate(PurchasingEvent).exists()


def timeline(session, scope, offset, limit):
    start, stop = scope.bounds
    categories = {}
    categories["alert"] = event("alert", AlertEvent.id, AlertEvent.created_at, Alert.product, Alert.store,
                                AlertEvent.state, Alert.category + ": " + AlertEvent.reason,
                                Alert.id, Alert.dataset_version).join(Alert).where(*scope.filters(Alert.product, Alert.store))
    categories["decision"] = event("decision", DecisionEvent.id, DecisionEvent.created_at, Decision.product, Decision.store,
                                   DecisionEvent.status, Decision.kind + ": " + DecisionEvent.reason,
                                   Decision.id, Decision.version).join(Decision).where(*scope.filters(Decision.product, Decision.store))
    for kind, job_filter in (("monitoring", MonitoringRun.job_id == 1), ("report", MonitoringRun.job_id.in_((2, 3, 4)))):
        config = MonitoringRun.configuration
        categories[kind] = event(kind, MonitoringRun.id, func.coalesce(MonitoringRun.ended_at, MonitoringRun.queued_at),
                                 config["product"].as_string(), config["store"].as_string(), MonitoringRun.status,
                                 MonitoringRun.trigger, MonitoringRun.id, cast(None, Integer)).where(
                                     job_filter, *scope.filters(config["product"].as_string(), config["store"].as_string()))
    purchase = event("procurement", PurchasingEvent.id, PurchasingEvent.created_at, literal(None), literal(None),
                     PurchasingEvent.kind, PurchaseOrder.order_number, PurchasingEvent.order_id,
                     PurchaseOrder.dataset_version).join(PurchaseOrder)
    if scope.product is not None or scope.store is not None:
        purchase = purchase.where(procurement_filter(session.get_bind().dialect.name, scope))
    categories["procurement"] = purchase
    categories["outcome"] = event("outcome", DecisionOutcomeLink.decision_id, DecisionOutcomeLink.linked_at,
                                  Decision.product, Decision.store, literal("linked"), DecisionOutcomeLink.reason,
                                  Decision.id, Decision.version).join(Decision).where(*scope.filters(Decision.product, Decision.store))
    selected = [categories[scope.category]] if scope.category else list(categories.values())
    combined = (union_all(*selected) if len(selected) > 1 else selected[0]).subquery()
    rows = session.execute(select(combined).where(combined.c.at >= start, combined.c.at < stop)
                           .order_by(combined.c.at.desc(), combined.c.category, combined.c.id).offset(offset).limit(limit)).mappings()
    return [{**row, "at": timestamp(row["at"])} for row in rows]


def summary(session, scope):
    start, stop = scope.bounds
    response = func.min(case((AlertEvent.actor == "local operator", AlertEvent.created_at)))
    resolution = func.min(case((AlertEvent.state == "resolved", AlertEvent.created_at)))
    cohort = list(session.execute(select(
        Alert.id, Alert.opened_at, Alert.occurrence, response.label("response"), resolution.label("resolution"))
        .outerjoin(AlertEvent, and_(AlertEvent.alert_id == Alert.id, AlertEvent.created_at < stop))
        .where(Alert.opened_at >= start, Alert.opened_at < stop, *scope.filters(Alert.product, Alert.store))
        .group_by(Alert.id, Alert.opened_at, Alert.occurrence).limit(5001)))

    def elapsed(column):
        durations = [(utc(getattr(row, column)) - utc(row.opened_at)).total_seconds()
                     for row in cohort if getattr(row, column) and utc(getattr(row, column)) >= utc(row.opened_at)]
        return {"seconds": fmean(durations) if durations else None, "sample_count": len(durations)}

    attempt_counts = dict(session.execute(select(DecisionEvent.status, func.count()).join(Decision).where(
        DecisionEvent.status.in_(("approved", "rejected")),
        DecisionEvent.created_at >= start, DecisionEvent.created_at < stop,
        *scope.filters(Decision.product, Decision.store)).group_by(DecisionEvent.status)).all())
    approved, rejected = attempt_counts.get("approved", 0), attempt_counts.get("rejected", 0)
    return {"alert_cohort": None if len(cohort) > 5000 else {
                "opened": len(cohort), "recurrent": sum(row.occurrence > 1 for row in cohort),
                "response": elapsed("response"), "resolution": elapsed("resolution")},
            "approvals": {"approved": approved, "rejected": rejected,
                          "rate": approved / (approved + rejected) if approved + rejected else None}}


def forecast_observations(session, scope):
    start, stop = scope.bounds
    runs = list(session.scalars(select(ModelRun).where(
        ModelRun.status == "completed", ModelRun.finished_at >= start, ModelRun.finished_at < stop,
        *scope.filters(ModelRun.product, ModelRun.store))
        .order_by(ModelRun.finished_at.desc(), ModelRun.id).limit(31)))
    rows = []
    for run in runs[:30]:
        data = run.result or {}
        key = run.selected_model or data.get("recommended")
        model = next((item for item in data.get("models", []) if item["model"] == key and item.get("artifact_version")), None)
        if not model:
            continue
        points = [point for point in model.get("test_points", [])
                  if valid_units(point.get("actual")) and valid_units(point.get("forecast"))]
        if not points:
            continue
        rows.append({"run_id": run.id, "model": key, "artifact_version": model["artifact_version"],
                     "product": run.product, "store": run.store, "version": run.dataset_version,
                     "first": points[0]["date"], "last": points[-1]["date"],
                     **metrics([point["actual"] for point in points], [point["forecast"] for point in points])})
    return {"rows": rows, "limited": len(runs) > 30, "inspected_runs": min(30, len(runs))}
