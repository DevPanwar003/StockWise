"""Database-backed scheduling with fenced, atomic alert publication."""
import asyncio
import logging
from datetime import timedelta, timezone
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from .alert_api import lock_workspace
from .alert_engine import AlertRules, evaluate
from .command_center import DashboardRequest, dashboard_report
from .db import WorkspaceDataset, timestamp, utc_now
from .monitoring_models import MonitoringRun, MonitoringSchedule
from .monitoring_refresh import refresh_candidate

logger = logging.getLogger(__name__)
ACTIVE = ("queued", "running", "retrying")
LEASE = timedelta(minutes=5)
MAX_ATTEMPTS = 3


class Schedule(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    enabled: bool = False
    interval_minutes: int = Field(60, ge=1, le=10080)
    product: str | None = Field(None, min_length=1, max_length=4096)
    store: str | None = Field(None, min_length=1, max_length=4096)


def locked_schedule(session, job_id=1):
    session.execute(update(MonitoringSchedule).where(MonitoringSchedule.id == job_id)
                    .values(next_at=MonitoringSchedule.next_at))
    return session.get(MonitoringSchedule, job_id)


def pending(session, job_id=1):
    return session.scalar(select(MonitoringRun).where(MonitoringRun.job_id == job_id, MonitoringRun.status.in_(ACTIVE))
                          .order_by(MonitoringRun.id).limit(1))


def utc(value):
    return value.replace(tzinfo=value.tzinfo or timezone.utc)


def render(run):
    return {**{key: getattr(run, key) for key in ("id", "trigger", "status", "attempts",
                                                "duration_seconds", "error", "result")},
            **{key: timestamp(getattr(run, key)) for key in ("queued_at", "started_at", "ended_at", "due_at")}}


def enqueue(session, schedule, trigger, now):
    run = MonitoringRun(job_id=schedule.id, trigger=trigger, status="queued", configuration=schedule.configuration,
                        attempts=0, queued_at=now, due_at=now)
    session.add(run)
    session.flush()
    return run


def fail(run, now, message):
    run.error, run.lease, run.leased_until = message, None, None
    run.duration_seconds = max(0, int((now - utc(run.started_at)).total_seconds()))
    if run.attempts < MAX_ATTEMPTS:
        run.status = "retrying"
        run.due_at = now + timedelta(seconds=30 * 2 ** (run.attempts - 1))
    else:
        run.status, run.ended_at = "failed", now


def claim(engine, now, *, job_id=1, config_class=Schedule, advance=None, admission=None):
    with Session(engine) as reader:
        schedule = reader.get(MonitoringSchedule, job_id)
        run = pending(reader, job_id)
        if run is None and (schedule.next_at is None or utc(schedule.next_at) > now):
            return None
        if run is not None:
            available = run.leased_until if run.status == "running" else run.due_at
            if utc(available) > now:
                return None
    with Session(engine) as session, session.begin():
        schedule = locked_schedule(session, job_id)
        run = pending(session, job_id)
        if run is not None and run.status == "running":
            if utc(run.leased_until) <= now:
                fail(run, now, "Execution lease expired before completion.")
            return None
        if admission is not None and not admission(session, job_id, run, now):
            return None
        if run is None:
            if schedule.next_at is None or utc(schedule.next_at) > now:
                return None
            # Coalesce missed intervals into one run.
            schedule.next_at = (advance(now, config_class(**schedule.configuration)) if advance else
                                now + timedelta(minutes=Schedule(**schedule.configuration).interval_minutes))
            run = enqueue(session, schedule, "scheduled", now)
        if utc(run.due_at) > now:
            return None
        run.lease, run.leased_until = str(uuid4()), now + LEASE
        run.attempts += 1
        run.started_at, run.status = now, "running"
        return run.id, run.lease, config_class(**run.configuration)


def owns(run, token, now):
    return run.status == "running" and run.lease == token and utc(run.leased_until) > now


def complete(run, now, result, partial):
    run.result = result
    run.status = "partial" if partial else "succeeded"
    run.ended_at, run.error, run.lease, run.leased_until = now, None, None, None
    run.duration_seconds = max(0, int((now - utc(run.started_at)).total_seconds()))


def fail_claim(engine, identifier, token, job_id, clock):
    logger.exception("Monitoring execution %s failed", identifier)
    with Session(engine) as session, session.begin():
        locked_schedule(session, job_id)
        run = session.get(MonitoringRun, identifier)
        now = clock()
        if owns(run, token, now):
            fail(run, now, "Evaluation failed. See server logs for the execution ID.")


def tick(engine, processed, artifacts, *, clock=utc_now):
    claim_result = claim(engine, clock())
    if claim_result is None:
        return
    identifier, token, config = claim_result
    try:
        with Session(engine) as session:
            report = dashboard_report(DashboardRequest(product=config.product, store=config.store),
                                      session, engine, processed, artifacts, False, True)
            rows = report.get("rows", [])
            version = report["dataset"]["version"] if report["dataset"] else None
            refresh = (refresh_candidate(session, processed, version, config.product, config.store)
                       if version is not None and config.product is not None and rows else None)
        with Session(engine) as session, session.begin():
            locked_schedule(session)
            lock_workspace(session)
            run = session.get(MonitoringRun, identifier)
            now = clock()
            if not owns(run, token, now):
                return
            if session.get(WorkspaceDataset, 1).active_version != version:
                fail(run, now, "Active dataset changed during evaluation.")
                return
            alerts = evaluate(session, version, rows, AlertRules(), now) if rows else None
            message = ("Activate a validated dataset." if version is None else
                       "Scope exceeds the 20-series limit. Narrow the monitoring filters." if report.get("limited") else
                       "No series match this scope." if not rows else
                       "Some series lack stock, forecast or forecast-monitoring evidence."
                       if any(row["stock"] is None or row["unmet"] is None or not row["forecast_ready"] or
                              any(row["monitoring"].get(name, {}).get("status") not in ("clear", "detected")
                                  for name in ("demand", "intermittency", "error", "bias"))
                              for row in rows) else None)
            complete(run, now, {"version": version, "alerts": alerts, "message": message, "refresh": refresh}, bool(message))
    except Exception:
        fail_claim(engine, identifier, token, 1, clock)


async def monitor_until_stopped(stop, engine, processed, artifacts, runner=tick):
    while not stop.is_set():
        try:
            await asyncio.to_thread(runner, engine, processed, artifacts)
        except Exception:
            logger.exception("Monitoring worker could not poll the job database")
        try:
            await asyncio.wait_for(stop.wait(), timeout=5)
        except TimeoutError:
            pass
