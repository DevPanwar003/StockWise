import csv
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from io import StringIO

from sqlalchemy import select
from sqlalchemy.orm import Session

from stockwise.db import database_engine, utc_now
from stockwise.monitoring_models import MonitoringRun, MonitoringSchedule
from stockwise.report_models import ReportSnapshot
from stockwise.reporting import ReportSchedule, advance, reporting_period, tick_report
from tests.test_ingestion import client, settings  # noqa: F401
from tests.test_inventory_snapshots import activate_sales

API = "/api/reports"


def test_calendar_windows():
    now = datetime(2024, 3, 1, 8, 0, tzinfo=timezone.utc)
    config = ReportSchedule()
    assert tuple(map(str, reporting_period(now.date(), "daily"))) == ("2024-02-29", "2024-02-29")
    assert tuple(map(str, reporting_period(now.date(), "weekly"))) == ("2024-02-19", "2024-02-25")
    assert tuple(map(str, reporting_period(now.date(), "monthly"))) == ("2024-02-01", "2024-02-29")
    assert advance(now, config, "daily").day == 2
    assert advance(now, config, "weekly").day == 4
    assert advance(now, config, "monthly").isoformat() == "2024-04-01T08:00:00+00:00"


def test_real_report_scope_csv_and_immutability(client, settings):
    day = (utc_now() - timedelta(days=1)).date()
    sales = f"date,sku,store,units,price,inventory\n{day},0001,=North,4,3,20\n{day},0001,South,8,4,10\n"
    version = activate_sales(client, sales)["version"]
    config = {"enabled": True, "product": "0001", "store": "=North", "currency": "USD", "confirmed_sales_currency": True}
    assert client.put(API + "/schedules/daily", json=config).json()["next_at"]
    assert client.put(API + "/schedules/weekly", json={"currency": "ZZZ"}).status_code == 422
    run = client.post(API + "/schedules/daily/run").json()
    assert client.post(API + "/schedules/daily/run").json()["id"] == run["id"]
    engine = database_engine(settings.database_url)
    tick_report(engine, settings.storage / "processed", settings.storage / "models", cadence="daily")
    endpoint = API + "/" + str(run["id"])
    snapshot = client.get(endpoint).json()
    assert snapshot["period_start"] == str(day) and snapshot["period_end"] == str(day)
    assert snapshot["dataset"]["version"] == version and snapshot["series_count"] == 1
    metrics = {item["metric"]: item for item in snapshot["metrics"]}
    assert metrics["recorded_revenue"]["value"] == 12 and metrics["recorded_revenue"]["provenance"] == "recorded"
    assert metrics["inventory_value"]["value"] is None
    assert snapshot["purchasing"]["orders"] is None and snapshot["status"] == "partial"
    assert "filename" in snapshot["dataset"]
    downloaded = client.get(endpoint + "/csv")
    assert downloaded.status_code == 200 and "attachment" in downloaded.headers["Content-Disposition"]
    assert any("'=North" in row for row in csv.reader(StringIO(downloaded.text)))
    assert len(client.get(API, params={"cadence": "daily", "store": "=North"}).json()["rows"]) == 1
    assert not client.get(API, params={"store": "north"}).json()["rows"]
    assert client.get("/api/monitoring").json()["history"] == []
    activate_sales(client, sales.replace(",4,3,20", ",99,3,20"))
    assert client.get(endpoint).json() == snapshot
    assert client.get(endpoint + "/csv").content == downloaded.content
    engine.dispose()


def test_incomplete_scope_suppresses_revenue_portfolio_total(client, settings):
    day = (utc_now() - timedelta(days=1)).date()
    activate_sales(client, f"date,sku,store,units,price\n{day},A,North,4,3\n{day},A,South,8,\n")
    client.put(API + "/schedules/daily", json={"currency": "USD", "confirmed_sales_currency": True})
    run = client.post(API + "/schedules/daily/run").json()
    engine = database_engine(settings.database_url)
    tick_report(engine, settings.storage / "processed", settings.storage / "models", cadence="daily")
    snapshot = client.get(f"{API}/{run['id']}").json()
    revenue = next(item for item in snapshot["metrics"] if item["metric"] == "recorded_revenue")
    assert revenue["value"] is None and revenue["covered"] == 1 and revenue["series"] == 2
    assert revenue["provenance"] == "unavailable"
    engine.dispose()


def check_scheduled_deduplication(engine, processed, artifacts):
    now = utc_now()
    for _ in range(2):
        with Session(engine) as session, session.begin():
            schedule = session.get(MonitoringSchedule, 3)
            schedule.configuration = {"enabled": True}
            schedule.next_at = now - timedelta(seconds=1)
        with ThreadPoolExecutor(max_workers=4) as workers:
            list(workers.map(lambda _: tick_report(engine, processed, artifacts, cadence="weekly", clock=lambda: now), range(4)))
    with Session(engine) as session:
        reports = list(session.scalars(select(ReportSnapshot)))
        runs = list(session.scalars(select(MonitoringRun).where(MonitoringRun.job_id == 3).order_by(MonitoringRun.id)))
        assert len(reports) == 1
        assert len(runs) == 2 and runs[-1].result == {"report_id": reports[0].run_id, "duplicate": True}


def test_scheduled_duplicate_and_concurrent_worker_keep_one_snapshot(settings):
    engine = database_engine(settings.database_url)
    check_scheduled_deduplication(engine, settings.storage / "processed", settings.storage / "models")
    engine.dispose()
