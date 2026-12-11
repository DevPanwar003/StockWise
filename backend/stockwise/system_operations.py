"""Read-only pilot telemetry and fenced maintenance for one configured operator."""

import json
import os
from dataclasses import asdict
from datetime import datetime, timedelta
from shutil import disk_usage
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Request, Response
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .access_control import record_access_in
from .artifact_paths import open_artifact
from .db import DatasetVersion, timestamp, utc_now
from .monitoring import ACTIVE, LEASE, fail, locked_schedule, utc
from .monitoring_models import MonitoringRun
from .reporting import JOBS

TASKS = {1: "Monitoring", **{identifier: cadence.title() + " report" for cadence, identifier in JOBS.items()}}
BACKUP_STATUS = "operator-backup-health.json"


def backup_status(storage, tenant, now):
    # This is an operator-published receipt. The API never receives the manifest key.
    try:
        with open_artifact(storage / BACKUP_STATUS, "rb") as handle:
            content = handle.read(4097)
        if len(content) > 4096:
            raise ValueError
        data = json.loads(content)
        if data["tenant"] != tenant:
            raise ValueError
        checked = datetime.fromisoformat(data["checked_at"])
        latest = datetime.fromisoformat(data["latest_verified_at"]) if data["latest_verified_at"] else None
        if checked.tzinfo is None or not timedelta(0) <= now - checked <= timedelta(hours=24):
            return {"state": "check_due"}
        if latest is None:
            return {"state": "unavailable"}
        if latest.tzinfo is None or latest > now:
            raise ValueError
        status = "stale" if now - latest > timedelta(hours=24) else "verified" if data["healthy"] is True else "review"
        return {"state": status,
                "latest_verified_at": timestamp(latest), "checked_at": timestamp(checked)}
    except (OSError, ValueError, TypeError, KeyError, RecursionError):
        return {"state": "unavailable"}


def describe(run, now):
    expired = run.status == "running" and run.leased_until is not None and utc(run.leased_until) <= now
    stalled = run.status in ("queued", "retrying") and utc(run.due_at) + LEASE <= now
    return {"id": run.id, "job": TASKS[run.job_id], "status": run.status, "attempts": run.attempts,
            "duration_seconds": run.duration_seconds, "due_at": timestamp(run.due_at),
            "lease_expired": expired, "stalled": stalled}


def operator_router(engine, settings):
    operator = os.getenv("STOCKWISE_OPERATIONS_SUBJECT")

    def authorize(request: Request):
        if (not operator or request.state.role != "owner" or request.state.subject != operator):
            raise HTTPException(403, "System operations require the configured workspace operator.")

    router = APIRouter(prefix="/api/system-operations", dependencies=[Depends(authorize)])

    @router.get("")
    def status(request: Request, response: Response):
        response.headers["Cache-Control"] = "no-store"
        now = utc_now()
        with Session(engine) as session:
            count, total = session.execute(select(func.count(), func.coalesce(func.sum(DatasetVersion.bytes), 0))).one()
            active = session.scalars(select(MonitoringRun).where(MonitoringRun.job_id.in_(TASKS),
                MonitoringRun.status.in_(ACTIVE)).order_by(MonitoringRun.id.desc()).limit(20)).all()
            history = session.scalars(select(MonitoringRun).where(MonitoringRun.job_id.in_(TASKS),
                MonitoringRun.status.not_in(ACTIVE)).order_by(MonitoringRun.id.desc()).limit(20)).all()
        try:
            disk = disk_usage(settings.storage)
            storage = {"state": "pressure" if disk.total and disk.free / disk.total <= .1 else "available",
                       "free_bytes": disk.free, "total_bytes": disk.total}
        except OSError:
            storage = {"state": "unavailable"}
        return {"database": "reachable", "checked_at": timestamp(now), "datasets": {"versions": count, "bytes": total},
                "storage": storage, "limits": asdict(settings.limits),
                "backup": backup_status(settings.storage, request.state.tenant_id, now),
                "recovery_allowed": not settings.read_only,
                "jobs": [describe(run, now) for run in (*active, *history)]}

    @router.post("/jobs/{job_id}/release")
    def release(job_id: Annotated[int, Path(ge=1)], request: Request):
        if settings.read_only:
            raise HTTPException(403, "Recovery controls require an editable workspace.")
        with Session(engine) as session, session.begin():
            run = session.get(MonitoringRun, job_id)
            if run is None or run.job_id not in TASKS:
                raise HTTPException(404, "Job is unavailable.")
            locked_schedule(session, run.job_id)
            session.refresh(run)
            now = utc_now()
            if not describe(run, now)["lease_expired"]:
                raise HTTPException(409, "The lease is no longer expired. Refresh the job status.")
            fail(run, now, "Expired execution lease released by the operator.")
            record_access_in(session.connection(), request.state, f"release expired job lease {job_id}")
            return describe(run, now)

    return router
