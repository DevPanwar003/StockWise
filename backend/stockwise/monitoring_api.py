"""Operator monitoring configuration, execution controls and history."""
from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from .db import timestamp, utc_now
from .monitoring import Schedule, enqueue, locked_schedule, pending, render
from .monitoring_models import MonitoringRun, MonitoringSchedule


def monitoring_router(engine, read_only):
    def private():
        if read_only:
            raise HTTPException(403, "Monitoring is unavailable in the public demo.")

    router = APIRouter(prefix="/api/monitoring", tags=["Monitoring"], dependencies=[Depends(private)])

    @router.get("")
    def status(response: Response):
        response.headers["Cache-Control"] = "no-store"
        with Session(engine) as session:
            schedule = session.get(MonitoringSchedule, 1)
            runs = session.scalars(select(MonitoringRun).where(MonitoringRun.job_id == 1).order_by(MonitoringRun.id.desc()).limit(20))
            return {"schedule": Schedule(**schedule.configuration), "next_at": timestamp(schedule.next_at),
                    "history": [render(run) for run in runs]}

    @router.put("")
    def configure(body: Schedule):
        with Session(engine) as session, session.begin():
            schedule = locked_schedule(session)
            prior = Schedule(**schedule.configuration)
            if not body.enabled:
                schedule.next_at = None
            elif prior != body or schedule.next_at is None:
                schedule.next_at = utc_now() + timedelta(minutes=body.interval_minutes)
            schedule.configuration = body.model_dump()
            return {"schedule": body, "next_at": timestamp(schedule.next_at)}

    @router.post("/run", status_code=202)
    def run_now():
        with Session(engine) as session, session.begin():
            schedule = locked_schedule(session)
            run = pending(session)
            return render(run if run is not None else enqueue(session, schedule, "manual", utc_now()))

    return router
