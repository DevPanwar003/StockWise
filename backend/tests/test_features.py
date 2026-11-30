import math
from datetime import date, timedelta

import pytest

from stockwise.demand import Sale, SalesIndex
from stockwise.feature_registry import REGISTRY
from stockwise.features import (
    FeatureRequest, HolidayCalendar, build_index, generate, report, request_scope, time_features,
)
from tests.test_ingestion import activate, client, settings, upload, validate  # noqa: F401

START = date(2025, 1, 1)
API = "/api/features/studio"


def sale(day, units, product="A", store="N", price=8, discount=.2, promotion=False, category="Food", record=1):
    return Sale(record, START + timedelta(days=day - 1), product, units, store, category, price, promotion, discount)


def index(*rows):
    ordered = tuple(sorted(rows, key=lambda row: (row.day, row.record)))
    return build_index(SalesIndex(ordered, tuple(row.day for row in ordered), 0))


def test_calendar_day_lags_full_windows_and_trend_math():
    data = index(
        *(sale(day, day) for day in range(1, 30)),
        sale(28, 900, store="S"), sale(28, 800, product="B"),
    )
    request = FeatureRequest(start="2025-01-29", end="2025-01-29")
    result = report(data, request_scope(data, request, True), request, {}, None)
    row = result["rows"][0]
    values = row["features"]
    assert (row["date"], row["as_of"], row["observed_target"]) == (date(2025, 1, 29), date(2025, 1, 28), 29)
    assert {key: values[key] for key in ("lag_1", "lag_7", "lag_14", "lag_28")} == {
        "lag_1": 28, "lag_7": 22, "lag_14": 15, "lag_28": 1,
    }
    assert [values[f"rolling_mean_{days}"] for days in (7, 14, 28)] == [25, 21.5, 14.5]
    assert values["rolling_std_7"] == pytest.approx(2)
    assert values["rolling_std_28"] == pytest.approx(math.sqrt(65.25))
    assert values["trend_slope_28"] == pytest.approx(1)
    assert values["trend_change_7"] == pytest.approx(7)
    assert set(values) == {feature.key for feature in REGISTRY}
    assert "observed_target" not in values


def test_historical_target_and_same_day_business_cannot_change_features():
    before = [sale(day, day) for day in range(1, 9)]
    baseline = index(*before, sale(9, 1))
    mutated = index(*before, sale(9, 999, price=100, discount=.9, promotion=True), sale(10, 900))
    day = date(2025, 1, 9).toordinal()
    # An overly permissive cutoff must still never expose the target date to features.
    first = generate(baseline, ("A", "N"), day, day, False, None)
    second = generate(mutated, ("A", "N"), day, day, False, None)
    assert first["features"] == second["features"]
    assert first["observed_target"] == 1 and second["observed_target"] == 999
    assert second["features"]["price_as_of"] == 8


def test_fixed_future_cutoff_does_not_read_later_actuals_or_labels():
    before = [sale(day, day) for day in range(1, 11)]
    known = index(*before)
    includes_future = index(*before, sale(11, 1000, price=300), sale(12, 999, promotion=True))
    request = FeatureRequest(mode="future", product="A", store="N", as_of="2025-01-10", horizon=8)
    def generate_report(data):
        return report(data, request_scope(data, request, True), request, {"price": "price"}, None)

    baseline, later = generate_report(known), generate_report(includes_future)
    assert baseline == later
    first, second = later["rows"][:2]
    assert first["features"]["lag_1"] == 10
    assert first["features"]["rolling_mean_7"] == 7
    assert second["features"]["lag_1"] is None
    assert second["features"]["lag_7"] == 5
    assert second["features"]["rolling_mean_7"] is None
    assert all(row["observed_target"] is None and row["history_date"] == date(2025, 1, 10) for row in later["rows"])
    lag = next(feature for feature in later["features"] if feature["key"] == "lag_1")
    assert (lag["available"], lag["missing"], lag["coverage"]) == (1, 7, .125)


def test_gaps_zero_aggregation_and_cold_start():
    data = index(
        sale(1, 2), sale(1, 3, price=9, record=2),
        sale(3, 0, discount=0), sale(5, 1), sale(4, 99, store="S"),
    )
    old = generate(data, ("A", "N"), date(2025, 1, 2).toordinal(), date(2025, 1, 1).toordinal(), True, None)
    assert old["features"]["lag_1"] == 5
    assert old["features"]["price_as_of"] is None
    assert old["features"]["promotion_as_of"] is False
    new = generate(data, ("A", "N"), date(2025, 1, 4).toordinal(), date(2025, 1, 3).toordinal(), True, None)
    assert new["features"]["lag_1"] == 0
    assert new["features"]["discount_as_of"] == 0
    assert new["features"]["rolling_mean_7"] is None
    assert new["features"]["trend_slope_28"] is None
    cold = generate(data, ("NEW", "S"), date(2025, 1, 4).toordinal(), date(2025, 1, 3).toordinal(), True, None)
    assert cold["history_date"] is None and cold["features"]["product"] == "NEW"
    assert cold["features"]["lag_1"] is None and cold["features"]["price_as_of"] is None


def test_temporal_calendar_and_explicit_holiday_coverage(tmp_path):
    source = tmp_path / "calendar.json"
    source.write_text('{"start":"2024-01-01","end":"2024-12-31","holidays":["2024-02-29"]}', encoding="utf-8")
    calendar = HolidayCalendar.load(source)
    features = time_features(date(2024, 2, 29), calendar)
    assert (features["day"], features["quarter"], features["day_of_week"]) == (29, 1, 4)
    assert features["annual_sin"] == pytest.approx(math.sin(math.tau * 59 / 366))
    assert features["is_holiday"] is True
    assert time_features(date(2024, 3, 2), calendar)["is_holiday"] is False
    year_boundary = time_features(date(2021, 1, 1), calendar)
    assert (year_boundary["iso_week_year"], year_boundary["week_of_year"]) == (2020, 53)
    assert year_boundary["is_holiday"] is None


def test_api_active_version_discount_validation_and_pagination(client):
    assert client.post(API, json={}).json() == {"dataset": None, "report": None}
    draft = upload(client, b"date,sku,store,units,price,discount,promo,category\n"
                   b"2025-01-01,A,N,10,5,0.25,yes,Food\n"
                   b"2025-01-02,A,N,20,6,1.2,no,Food\n2025-01-04,A,S,99,7,0,no,Food\n")
    mapping = draft["preview"]["suggested_mapping"]
    assert mapping["discount"] == "discount"
    validated = validate(client, draft, mapping)
    assert any(issue["code"] == "invalid_discount" for issue in validated["report"]["issues"])
    assert client.post(API, json={}).json()["dataset"] is None
    assert activate(client, validated).status_code == 200
    assert client.post(API, json={"version": 999}).status_code == 409
    page1 = client.post(API, json={"limit": 1}).json()["report"]
    page2 = client.post(API, json={"limit": 1, "offset": 1}).json()["report"]
    assert page1["total"] == 3 and page1["next_offset"] == 1
    assert page1["features"] == page2["features"]
    row = page2["rows"][0]
    assert row["features"]["price_as_of"] == 5 and row["features"]["discount_as_of"] == .25
    assert row["features"]["promotion_as_of"] is True and row["observed_target"] == 20
    assert client.post(API, json={"mode": "future", "product": "A"}).status_code == 422
    future = client.post(API, json={"mode": "future", "product": "A", "store": "N", "as_of": "2025-01-02", "horizon": 1}).json()["report"]
    assert future["rows"][0]["features"]["discount_as_of"] is None
    assert future["rows"][0]["features"]["promotion_as_of"] is False
    assert next(item for item in future["features"] if item["key"] == "is_holiday")["configured"] is False


