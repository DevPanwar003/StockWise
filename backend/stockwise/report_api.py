"""Read-only report artifacts and operator scheduling controls."""
from fastapi import APIRouter, Depends, HTTPException, Path, Query, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from .db import timestamp, utc_now
from .entitlements import check_report, lock_usage, require_feature
from .monitoring import enqueue, locked_schedule, pending, render
from .monitoring_models import MonitoringRun, MonitoringSchedule
from .replenishment_export import csv_cell
from .report_models import ReportSnapshot
from .reporting import JOBS, Cadence, ReportSchedule, advance


def snapshot_data(report, run):
    return {"id": report.run_id, "cadence": report.cadence, "period_start": report.period_start.isoformat(),
            "period_end": report.period_end.isoformat(), "generated_at": timestamp(report.generated_at),
            "status": run.status, **report.payload}


def report_csv(data):
    rows = [("Section", "Label", "Value", "Provenance", "Product", "Store", "Evidence date"),
            ("Report", "Period start", data["period_start"], "recorded"),
            ("Report", "Period end", data["period_end"], "recorded"),
            ("Report", "Captured at", data["captured_at"], "recorded"),
            ("Report", "Dataset", (data["dataset"] or {}).get("filename"), "recorded"),
            ("Report", "Exact scope", data["currency"], "configured", data["scope"]["product"], data["scope"]["store"])]
    for metric in data["metrics"]:
        rows.append(("Metrics", metric["label"], metric["value"], metric["provenance"]))
    for row in data["series"]:
        for label, key, date_key in (("On hand", "stock", "stock_date"), ("Projected unmet units", "unmet", "forecast_origin"),
                                     ("Estimated excess units", "excess", "assessment_date")):
            value = row[key]
            evidence = ("unavailable" if value is None else "simulated" if row["stock_source"] == "simulated" else
                        "recorded" if key == "stock" and row["stock_observed"] else "estimated")
            rows.append(("Series", label, value, evidence, row["product"], row["store"], row[date_key]))
        quality = row.get("forecast_quality") or {}
        for key, value in (quality.get("holdout") or {}).items():
            if value is None or type(value) in (float, int):
                rows.append(("Forecast holdout", key, value, "measured" if value is not None else "unavailable",
                             row["product"], row["store"], row["forecast_origin"]))
    buying = data["purchasing"] or {}
    for label, key in (("Outstanding orders", "orders"), ("Overdue lines", "overdue")):
        rows.append(("Purchasing", label, buying.get(key), "recorded" if buying.get(key) is not None else "unavailable"))
    for supplier in (data["supplier"] or {}).get("rows", []):
        for key in ("due_lines", "on_time_rate", "otif_rate", "lead_mean_days"):
            rows.append(("Supplier: " + supplier["name"], key, supplier[key],
                         "historical" if supplier[key] is not None else "unavailable"))
    for item in (data["priority_decisions"] or {}).get("rows", []):
        rows.append(("Decision", item["action"], None, "pending intent", item["scope"]["product"], item["scope"]["store"]))
    rows.extend(("Warning", warning, None, "limitation") for warning in data["warnings"])
    return "\r\n".join(",".join(csv_cell(cell) for cell in row + (None,) * (7 - len(row))) for row in rows) + "\r\n"


def reports_router(engine, read_only):
    def private():
        if read_only:
            raise HTTPException(403, "Business report history is unavailable in the public demo.")

    router = APIRouter(prefix="/api/reports", tags=["Business reports"], dependencies=[Depends(private)])

    @router.get("/schedules")
    def schedules():
        with Session(engine) as session:
            return {cadence: schedule_data(session.get(MonitoringSchedule, identifier))
                    for cadence, identifier in JOBS.items()}

    @router.put("/schedules/{cadence}")
    def configure(cadence: Cadence, body: ReportSchedule):
        with Session(engine) as session, session.begin():
            schedule = locked_schedule(session, JOBS[cadence])
            prior = ReportSchedule(**schedule.configuration)
            lock_usage(session)
            check_report(session, body.enabled, prior.enabled)
            if not body.enabled:
                schedule.next_at = None
            elif prior != body or schedule.next_at is None:
                schedule.next_at = advance(utc_now(), body, cadence)
            schedule.configuration = body.model_dump()
            return schedule_data(schedule)

    @router.post("/schedules/{cadence}/run", status_code=202)
    def generate(cadence: Cadence):
        with Session(engine) as session, session.begin():
            job = JOBS[cadence]
            schedule = locked_schedule(session, job)
            lock_usage(session)
            require_feature(session, "reporting")
            run = pending(session, job)
            return run_data(run if run is not None else enqueue(session, schedule, "manual", utc_now()), cadence)

    @router.get("")
    def history(cadence: Cadence | None = None, status: str | None = Query(None, pattern="^(queued|running|retrying|succeeded|partial|failed)$"),
                product: str | None = Query(None, max_length=4096), store: str | None = Query(None, max_length=4096),
                offset: int = Query(0, ge=0, le=100_000)):
        job_ids = {identifier: kind for kind, identifier in JOBS.items()}
        query = select(MonitoringRun, ReportSnapshot).outerjoin(ReportSnapshot, ReportSnapshot.run_id == MonitoringRun.id)
        query = query.where(MonitoringRun.job_id.in_(job_ids))
        if cadence:
            query = query.where(MonitoringRun.job_id == JOBS[cadence])
        if status:
            query = query.where(MonitoringRun.status == status)
        for key, value in (("product", product), ("store", store)):
            if value is not None:
                query = query.where(MonitoringRun.configuration[key].as_string() == value)
        with Session(engine) as session:
            results = session.execute(query.order_by(MonitoringRun.id.desc()).offset(offset).limit(31)).all()
            return {"rows": [{**run_data(run, job_ids[run.job_id]),
                              "period_start": str(report.period_start) if report else None,
                              "period_end": str(report.period_end) if report else None}
                             for run, report in results[:30]], "next_offset": offset + 30 if len(results) > 30 else None}

    def published(identifier):
        with Session(engine) as session:
            report = session.get(ReportSnapshot, identifier)
            if report is None:
                raise HTTPException(404, "This report snapshot is unavailable.")
            return snapshot_data(report, session.get(MonitoringRun, identifier))

    @router.get("/{identifier}")
    def preview(identifier: int = Path(ge=1)):
        return published(identifier)

    @router.get("/{identifier}/csv")
    def csv(identifier: int = Path(ge=1)):
        data = published(identifier)
        return Response(report_csv(data), media_type="text/csv",
                        headers={"Content-Disposition": f'attachment; filename="stockwise-report-{identifier}.csv"'})

    return router


def schedule_data(row):
    return {"schedule": ReportSchedule(**row.configuration), "next_at": timestamp(row.next_at)}


def run_data(run, cadence):
    return {**render(run), "cadence": cadence,
            "scope": {key: run.configuration.get(key) for key in ("product", "store")}}
