"""Server-side plan limits, measured from durable workspace records."""

import os
from pathlib import Path
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter
from sqlalchemy import func, select, text, update

from .artifact_paths import open_artifact
from .csv_data import MAX_ROWS
from .db import DatasetVersion, ModelRun, WorkspaceDataset, utc_now
from .monitoring_models import MonitoringSchedule
from .subscription_models import WorkspaceSubscription
from .tenant_models import Membership

PlanKey = Literal["starter", "professional", "enterprise"]


class Plan(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    stores: int = Field(ge=0, le=100_000)
    users: int = Field(ge=1, le=100_000)
    products: int = Field(ge=1, le=MAX_ROWS)
    dataset_rows: int = Field(ge=1, le=MAX_ROWS)
    training_jobs: int = Field(ge=0, le=100_000)
    storage_bytes: int = Field(ge=1, le=100 * 1024**3)
    scheduled_reports: int = Field(ge=0, le=3)
    training: bool
    reporting: bool
    planning: bool


def default_plan(stores, users, products, rows, training, storage, schedules):
    return Plan(stores=stores, users=users, products=products, dataset_rows=rows, training_jobs=training,
                storage_bytes=storage, scheduled_reports=schedules, training=True, reporting=True, planning=True)


PLANS = {
    "starter": default_plan(1, 3, 100, 10_000, 10, 128 * 1024**2, 1),
    "professional": default_plan(10, 20, 400, 100_000, 100, 1024**3, 2),
    "enterprise": default_plan(100, 100, 1000, MAX_ROWS, 1000, 2 * 1024**3, 3),
}


def configure_plans():
    filename = os.getenv("STOCKWISE_PLAN_DEFINITIONS_FILE")
    if not filename:
        return
    with open_artifact(Path(filename), "rb") as stream:
        data = stream.read(32_769)
    if len(data) > 32_768:
        raise ValueError("Plan definitions are too large.")
    parsed = TypeAdapter(dict[PlanKey, Plan]).validate_json(data)
    if set(parsed) != set(PLANS):
        raise ValueError("Configure exactly Starter, Professional and Enterprise plans.")
    PLANS.update(parsed)


configure_plans()


def lock_usage(db):
    # PostgreSQL row lock and SQLite write serialization share the dataset pointer.
    db.execute(update(WorkspaceDataset.__table__).where(WorkspaceDataset.id == 1)
               .values(active_version=WorkspaceDataset.active_version))


def subscription(db, tenant_id=None):
    if tenant_id is None:
        tenant_id = db.scalar(text("SELECT tenant_id FROM workspace_identity WHERE singleton = 1"))
    return db.execute(select(WorkspaceSubscription.__table__)
                      .where(WorkspaceSubscription.tenant_id == tenant_id)).mappings().first()


def effective_state(record, now=None):
    if record is None:
        return "unassigned"
    state = record["state"]
    today = (now or utc_now()).date()
    if state in {"trial", "active"} and record["valid_until"] <= today:
        return "expired"
    return state


def require_feature(db, feature=None, tenant_id=None):
    record = subscription(db, tenant_id)
    if record is None:
        return None
    if effective_state(record) not in {"trial", "active"}:
        raise HTTPException(403, "Subscription access is paused. Existing records and authorized exports remain available.")
    plan = PLANS[record["plan"]]
    if feature and not getattr(plan, feature):
        raise HTTPException(403, f"This plan does not include {feature}.")
    return plan


def enforce_limit(label, usage, limit):
    if usage > limit:
        raise HTTPException(409, f"Plan limit reached for {label} ({limit:,}). Contact the workspace operator.")


def raw_bytes(db):
    return db.scalar(select(func.coalesce(func.sum(DatasetVersion.bytes), 0)))


def training_jobs(db):
    month = utc_now().replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    return db.scalar(select(func.count()).select_from(ModelRun).where(ModelRun.started_at >= month))


def enabled_reports(db):
    return db.scalar(select(func.count()).select_from(MonitoringSchedule).where(
        MonitoringSchedule.id != 1, MonitoringSchedule.configuration["enabled"].as_boolean().is_(True)
    ))


def active_users(db, tenant_id):
    return db.scalar(select(func.count()).select_from(Membership).where(
        Membership.tenant_id == tenant_id, Membership.enabled.is_(True)))


def check_new_user(db, tenant_id):
    plan = require_feature(db, tenant_id=tenant_id)
    if plan:
        enforce_limit("enabled users", active_users(db, tenant_id) + 1, plan.users)


def check_report(db, enabled, previously_enabled):
    if not enabled:
        return
    plan = require_feature(db, "reporting")
    if plan and not previously_enabled:
        enforce_limit("enabled report schedules", enabled_reports(db) + 1, plan.scheduled_reports)


def check_dataset(db, report):
    plan = require_feature(db)
    if plan:
        enforce_limit("rows per dataset", report["row_count"], plan.dataset_rows)
        enforce_limit("distinct products in a dataset", report["products"], plan.products)
        enforce_limit("distinct stores in a dataset", (report["stores"] or 0), plan.stores)


FEATURE_ROUTES = {
    ("POST", "/api/models/runs"): "training",
    ("POST", "/api/forecasts/save"): "planning",
    ("POST", "/api/replenishment"): "planning",
    ("POST", "/api/replenishment/convert"): "planning",
    ("POST", "/api/multi-supplier"): "planning",
    ("POST", "/api/stock-transfers"): "planning",
    ("POST", "/api/scenarios/simulate"): "planning",
    ("POST", "/api/scenarios/compare"): "planning",
    ("POST", "/api/scenarios/{identifier}/save"): "planning",
    ("POST", "/api/decisions"): "planning",
    ("POST", "/api/purchase-orders"): "planning",
    ("POST", "/api/reports/schedules/{cadence}/run"): "reporting",
    ("POST", "/api/datasets"): None,
    ("POST", "/api/datasets/incremental"): None,
    ("POST", "/api/integrations/apply"): None,
    ("POST", "/api/datasets/{dataset_id}/remap"): None,
    ("POST", "/api/datasets/{dataset_id}/validate"): None,
    ("POST", "/api/datasets/{dataset_id}/activate"): None,
}


def can_start_report(db, job_id, run, now):
    lock_usage(db)
    record = subscription(db)
    if record is None:
        return True
    plan = PLANS[record["plan"]]
    if effective_state(record, now) not in {"active", "trial"} or not plan.reporting:
        return False
    if run and run.trigger == "manual":
        return True
    eligible = db.scalars(select(MonitoringSchedule.id).where(
        MonitoringSchedule.id != 1, MonitoringSchedule.configuration["enabled"].as_boolean().is_(True)
    ).order_by(MonitoringSchedule.id).limit(plan.scheduled_reports)).all()
    return job_id in eligible
