"""Calendar reporting built on the existing monitoring scheduler."""
from datetime import date, timedelta, timezone
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import case, select
from sqlalchemy.orm import Session

from .command_center import DashboardRequest, dashboard_report
from .db import timestamp, utc_now
from .entitlements import can_start_report
from .decision_models import Decision
from .decision_service import pending_count
from .monitoring import claim, complete, fail_claim, locked_schedule, owns, utc
from .monitoring_models import MonitoringRun
from .purchase_invoices import CURRENCY_SCALES
from .replenishment_api import evidence_reader
from .replenishment_export import canonical, digest
from .report_models import ReportSnapshot
from .supplier_performance import PerformanceInput, performance_report

Cadence = Literal["daily", "weekly", "monthly"]
JOBS = {"daily": 2, "weekly": 3, "monthly": 4}
DAY = timedelta(days=1)
METRICS = {
    "recorded_revenue": ("Recorded revenue", "recorded"),
    "inventory_value": ("Inventory value", "estimated"),
    "stockout_exposure": ("Projected stockout exposure (units)", "estimated"),
    "excess_stock": ("Estimated excess stock (units)", "estimated"),
    "blocked_capital": ("Blocked capital (included in inventory value)", "estimated"),
    "forecast_units": ("Projected demand (units)", "estimated"),
}


class ReportSchedule(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    enabled: bool = False
    hour_utc: int = Field(8, ge=0, le=23)
    minute_utc: int = Field(0, ge=0, le=59)
    product: str | None = Field(None, min_length=1, max_length=4096)
    store: str | None = Field(None, min_length=1, max_length=4096)
    currency: str | None = None
    confirmed_sales_currency: bool = False

    @model_validator(mode="after")
    def valid_currency(self):
        if self.currency is not None and self.currency not in CURRENCY_SCALES:
            raise ValueError("Choose a supported reporting currency.")
        if self.confirmed_sales_currency and self.currency is None:
            raise ValueError("Declare the recorded sales currency.")
        return self


def month_after(day):
    return day.replace(day=28) + timedelta(days=4)


def advance(now, config, cadence):
    day = now.replace(hour=config.hour_utc, minute=config.minute_utc, second=0, microsecond=0)
    if cadence == "daily":
        return day if day > now else day + DAY
    if cadence == "weekly":
        monday = day - timedelta(days=day.weekday())
        return monday if monday > now else monday + timedelta(days=7)
    first = day.replace(day=1)
    return first if first > now else month_after(first).replace(day=1)


def reporting_period(anchor: date, cadence: Cadence):
    stop = anchor
    if cadence == "weekly":
        stop -= timedelta(days=anchor.weekday())
    if cadence == "monthly":
        stop = anchor.replace(day=1)
    end = stop - DAY
    start = end if cadence == "daily" else stop - timedelta(days=7) if cadence == "weekly" else end.replace(day=1)
    return start, end


def decisions(session, version, config, now):
    query = select(Decision).where(Decision.version == version, Decision.status == "pending", Decision.expires_at > now)
    for field in ("product", "store"):
        value = getattr(config, field)
        if value is not None:
            query = query.where(getattr(Decision, field) == value)
    priority = case({"purchase": 0, "supplier": 1, "transfer": 2, "excess_stock": 3, "model_review": 4},
                    value=Decision.kind, else_=5)
    rows = session.scalars(query.order_by(priority, Decision.expires_at, Decision.id).limit(10))
    return {"pending": pending_count(session, version, config.product, config.store, now),
            "rows": [{"id": row.id, "scope": row.evidence["scope"], "action": row.evidence["action"],
                      "impact": row.evidence["impact"], "expires_at": timestamp(row.expires_at)} for row in rows]}


def build_report(reader, engine, processed, artifacts, config, start, end, now):
    report = dashboard_report(
        DashboardRequest(start=start, end=end, product=config.product, store=config.store, currency=config.currency,
                         confirmed_sales_currency=config.confirmed_sales_currency),
        reader, engine, processed, artifacts, False, True, include_forecast_quality=True,
    )
    dataset = report["dataset"]
    warnings = []
    rows = report.get("rows", [])
    supplier = priority = None
    if not dataset:
        warnings.append("No active dataset was available at generation.")
    elif report.get("limited"):
        warnings.append("The scope exceeds 20 series. Narrow the schedule scope to generate metrics.")
    elif not rows:
        warnings.append("No series match this exact scope.")
    else:
        priority = decisions(reader, dataset["version"], config, now)
        if config.currency is None:
            warnings.append("Supplier performance requires a reporting currency for comparable orders.")
        else:
            supplier = performance_report(reader, PerformanceInput(
                version=dataset["version"], start=start, end=end, currency=config.currency,
                product=config.product, store=config.store,
            ))
            if supplier["limited"]:
                warnings.append("Supplier evidence exceeds the line limit. No partial totals are reported.")
            elif not supplier["rows"]:
                warnings.append("No comparable supplier order lines in the reporting period.")
        if not config.confirmed_sales_currency:
            warnings.append("Recorded revenue requires a confirmed sales currency.")
        if any(not row["forecast_ready"] or not (row.get("forecast_quality") or {}).get("holdout") for row in rows):
            warnings.append("Some series have incomplete forecast evidence.")
        if any(row["stock_source"] == "simulated" for row in rows):
            warnings.append("This scope includes simulated stock. Inventory metrics are unavailable for the combined scope.")
    metrics = []
    simulated = any(row["stock_source"] == "simulated" for row in rows)
    for identifier, (label, provenance) in METRICS.items():
        metric = report.get("metrics", {}).get(identifier, {"value": None, "covered": 0, "series": report.get("series", 0)})
        if simulated and identifier not in ("recorded_revenue", "forecast_units"):
            metric = {**metric, "value": None, "covered": 0}
        metrics.append({**metric, "label": label, "metric": identifier,
                        "provenance": provenance if metric["value"] is not None else "unavailable"})
    if rows and any(item["value"] is None for item in metrics):
        warnings.append("Totals require coverage across the entire selected scope. Missing values are unavailable.")
    purchasing = report.get("purchasing")
    if purchasing and purchasing["mapped"] != len(rows):
        purchasing = {**purchasing, "orders": None, "overdue": None}
        warnings.append("Purchase totals are unavailable because some series lack persistent stock mappings.")
    return canonical({"scope": {"product": config.product, "store": config.store},
                      "currency": config.currency, "dataset": dataset, "series_count": report.get("series", 0),
                      "captured_at": timestamp(now), "metrics": metrics, "series": rows, "supplier": supplier,
                      "purchasing": purchasing, "priority_decisions": priority, "warnings": warnings})


def tick_report(engine, processed, artifacts, *, cadence, clock=utc_now):
    job_id = JOBS[cadence]
    claimed = claim(engine, clock(), job_id=job_id, config_class=ReportSchedule,
                    advance=lambda now, config: advance(now, config, cadence), admission=can_start_report)
    if claimed is None:
        return
    identifier, token, config = claimed
    try:
        with evidence_reader(engine) as reader:
            run = reader.get(MonitoringRun, identifier)
            start, end = reporting_period(utc(run.queued_at).astimezone(timezone.utc).date(), cadence)
            key = digest([cadence, start.isoformat(), end.isoformat()]) if run.trigger == "scheduled" else None
            earlier = reader.scalar(select(ReportSnapshot.run_id).where(ReportSnapshot.scheduled_key == key)) if key else None
            captured = clock()
            payload = None if earlier is not None else build_report(reader, engine, processed, artifacts, config, start, end, captured)
        with Session(engine) as session, session.begin():
            locked_schedule(session, job_id)
            run = session.get(MonitoringRun, identifier)
            now = clock()
            if not owns(run, token, now):
                return
            if earlier is not None:
                complete(run, now, {"report_id": earlier, "duplicate": True}, False)
                return
            session.add(ReportSnapshot(run_id=identifier, cadence=cadence, period_start=start, period_end=end,
                                       generated_at=now, scheduled_key=key, payload=payload))
            complete(run, now, {"report_id": identifier}, bool(payload["warnings"]))
    except Exception:
        fail_claim(engine, identifier, token, job_id, clock)
