from datetime import date

import pytest

from stockwise.demand import (
    Filters, OptionsRequest, ReportRequest, RowsRequest, Sale, SalesIndex, Totals, analyze,
    dimension_options, inspect_rows, period_bounds, period_index, sales_trend,
)
from tests.test_ingestion import client, settings, upload, validate, activate  # noqa: F401

DEMAND = "/api/analytics/demand"


def sample_row(day, units, product="a", store="North", category="Food", price=None, record=2):
    return Sale(record, date.fromisoformat(day), product, units, store, category, price)


def index_of(*rows):
    ordered = tuple(sorted(rows, key=lambda row: (row.day, row.record)))
    return SalesIndex(ordered, tuple(row.day for row in ordered), 0)


def test_inclusive_filter_sparse_days_and_price_coverage():
    index = index_of(
        sample_row("2024-02-28", 10, price=3),
        sample_row("2024-02-28", 2, record=3),
        sample_row("2024-03-01", 0, price=9, record=4),
        sample_row("2024-03-01", 90, store="South", price=1, record=5),
        sample_row("2024-03-02", 5, record=6),
    )
    selected = analyze(index, ReportRequest(start="2024-02-28", end="2024-03-01", store="North", product="a", category="Food"))
    points = selected["trend"]["points"]
    assert [(point["period"].isoformat(), point["units"], point["revenue"]) for point in points] == [
        ("2024-02-28", 12, 30), ("2024-02-29", None, None), ("2024-03-01", 0, 0),
    ]
    summary = selected["summary"]
    assert (summary["units"], summary["records"], summary["priced_records"], summary["missing_days"]) == (12, 3, 2, 1)
    assert (summary["mean"], summary["deviation"], summary["cv"]) == (6, 6, 1)
    assert sum(item["days"] for item in selected["distribution"]) == 2
    assert selected["day_types"] == [
        {"name": "Weekdays", "days": 2, "average": 6}, {"name": "Weekends", "days": 0, "average": None},
    ]


@pytest.mark.parametrize(("grain", "labels", "values"), [
    ("week", ["2024-12-23", "2024-12-30", "2025-01-06", "2025-01-13"], [2, 7, None, 5]),
    ("month", ["2024-12-01", "2025-01-01"], [5, 9]),
])
def test_week_and_month_boundaries_and_partial_periods(grain, labels, values):
    index = index_of(
        sample_row("2024-12-29", 2), sample_row("2024-12-30", 3),
        sample_row("2025-01-01", 4), sample_row("2025-01-13", 5),
        sample_row("2025-01-14", 99),
    )
    trend = analyze(index, ReportRequest(start="2024-12-29", end="2025-01-13", grain=grain))["trend"]["points"]
    assert [point["period"].isoformat() for point in trend] == labels
    assert [point["units"] for point in trend] == values
    assert trend[0]["start"] == date(2024, 12, 29)
    assert trend[-1]["end"] == date(2025, 1, 13)


def test_trend_pagination_and_calendar_extremes():
    start, end = date(2024, 1, 1), date(2025, 1, 1)
    latest = sales_trend({end: Totals(1, records=1)}, start, end, "day", 0)
    oldest = sales_trend({}, start, end, "day", 999)
    assert latest["pages"] == 4
    assert latest["points"][-1]["units"] == 1 and len(latest["points"]) == 120
    assert oldest["points"][0]["start"] == start and len(oldest["points"]) == 7
    assert period_bounds(period_index(date.max, "week"), "week")[1] == date.max
    assert period_bounds(period_index(date.max, "month"), "month")[1] == date.max


def test_rankings_daily_outliers_and_month_profile():
    index = index_of(
        *(sample_row(f"2024-01-{day:02d}", 10, record=day) for day in range(2, 10)),
        sample_row("2024-01-10", 100, product="b", store="South", category="Beverage", record=10),
        sample_row("2025-01-01", 20, product="b", store="South", category="Beverage", record=11),
    )
    report = analyze(index, ReportRequest())
    assert [(row["value"], row["units"]) for row in report["top_products"]] == [("b", 120), ("a", 80)]
    assert [row["value"] for row in report["low_products"]] == ["a", "b"]
    assert [row["value"] for row in report["stores"]] == ["South", "North"]
    assert [row["value"] for row in report["categories"]] == ["Beverage", "Food"]
    assert report["outliers"]["count"] == 2
    assert report["outliers"]["examples"][0] == {"date": date(2024, 1, 10), "units": 100, "direction": "High"}
    assert report["seasonality"][0] == {"month": 1, "average": 20, "year_months": 2}
    assert report["seasonality"][1] == {"month": 2, "average": None, "year_months": 0}
    assert any(item["title"] == "Seasonality evidence is limited" for item in report["insights"])


def test_empty_and_zero_only_subsets_are_distinct():
    index = index_of(sample_row("2025-01-01", 0), sample_row("2025-01-02", 0))
    zero = analyze(index, ReportRequest())
    assert zero["summary"]["units"] == 0 and zero["summary"]["revenue"] is None
    assert zero["summary"]["deviation"] == 0 and zero["summary"]["cv"] is None
    assert zero["outliers"]["lower"] is None
    empty = analyze(index, ReportRequest(category="None"))
    assert empty["summary"]["records"] == 0
    assert empty["summary"]["mean"] is None and empty["insights"] == []
    assert all(point["units"] is None for point in empty["trend"]["points"])
    assert index.bounds(Filters()) == (date(2025, 1, 1), date(2025, 1, 2))


def test_options_and_source_drill_keep_scope_and_exact_ids():
    index = index_of(
        sample_row("2025-01-01", 4, product="001", record=8),
        sample_row("2025-01-02", 5, product="001", record=6),
        sample_row("2025-01-02", 9, product="1", category="Drinks", record=4),
        sample_row("2025-01-02", 12, product="007", store="South", record=5),
    )
    assert dimension_options(index, OptionsRequest(dimension="product", query="00", version=1, store="North"))["values"] == ["001"]
    assert dimension_options(index, OptionsRequest(dimension="category", version=1, product="001"))["values"] == ["Drinks", "Food"]
    result = inspect_rows(index, RowsRequest(product="001", start_for_rows="2025-01-02", end_for_rows="2025-01-02", version=1))
    assert result["total"] == 1 and result["rows"][0]["record"] == 6


def test_api_reads_only_the_active_validated_version(client):
    assert client.post(DEMAND, json={}).json() == {"dataset": None, "report": None}
    mapping = {"date": "day", "product_id": "sku", "units_sold": "qty", "price": "price"}
    csv = b"day,sku,qty,price\n2025-01-01,001,2,5\ninvalid,002,100,1\n2025-01-03,001,2,\n2025-01-03,001,2,\n"
    first = validate(client, upload(client, csv), mapping)
    assert client.post(DEMAND, json={}).json()["dataset"] is None
    assert activate(client, first).status_code == 200
    response = client.post(DEMAND, json={"grain": "week"})
    assert response.status_code == 200, response.text
    view = response.json()
    assert response.headers["cache-control"] == "no-store"
    assert view["dataset"]["excluded"] == 1 and view["dataset"]["store_mapped"] is False
    assert view["report"]["summary"]["records"] == 3
    assert view["report"]["summary"]["units"] == 6 and view["report"]["summary"]["revenue"] == 10
    version = view["dataset"]["version"]
    assert client.post(DEMAND + "/options", json={"version": version, "dimension": "product"}).json()["values"] == ["001"]
    records = client.post(DEMAND + "/records", json={"version": version, "offset": 1, "limit": 1}).json()
    assert [row["record"] for row in records["rows"]] == [4] and records["total"] == 3
    assert client.post(DEMAND, json={"start": "2025-02-01", "end": "2025-01-01"}).status_code == 422

    second = validate(client, upload(client, b"day,sku,qty\n2025-02-01,b,42\n"), {
        "date": "day", "product_id": "sku", "units_sold": "qty",
    })
    assert activate(client, second).status_code == 200
    assert client.post(DEMAND + "/records", json={"version": version}).status_code == 409
    # Identical controls must use the newly activated artifact, even after a cached report.
    newer = client.post(DEMAND, json={"grain": "week"}).json()
    assert newer["dataset"]["version"] != version
    assert newer["report"]["summary"]["units"] == 42 and newer["report"]["summary"]["revenue"] is None
