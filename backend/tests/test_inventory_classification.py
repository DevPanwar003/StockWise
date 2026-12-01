from datetime import date, timedelta
from decimal import Decimal

import pytest

from stockwise.demand import Filters, Sale, SalesIndex
from stockwise.inventory_classification import Thresholds, classify, xyz
from tests.test_ingestion import client, settings  # noqa: F401
from tests.test_inventory_snapshots import activate_sales

START = date(2025, 1, 1)


def index(records):
    rows = sorted((Sale(i, START + timedelta(days=day), product, units, store, category, price)
                   for i, (day, product, store, category, units, price) in enumerate(records)), key=lambda row: row.day)
    return SalesIndex(tuple(rows), tuple(row.day for row in rows), 0)


def test_abc_exact_cutoffs_and_equal_values_stay_together():
    sales = index([(0, name, None, None, 1, value) for name, value in
                   [("D", 25), ("B", 25), ("A", 40), ("Z", 10)]])
    result = classify(sales, Filters(), "revenue", {},
                      Thresholds(abc_a=Decimal(".4"), abc_b=Decimal(".9")))
    assert [(row["product"], row["abc"]) for row in result["rows"]] == [
        ("A", "A"), ("B", "B"), ("D", "B"), ("Z", "C"),
    ]
    assert sum(row["contribution"] for row in result["rows"]) == pytest.approx(1)


def test_xyz_boundaries_gaps_zero_and_intermittency():
    rules = Thresholds(min_days=2, min_coverage=.5)
    assert xyz((1, 3), 2, rules)["xyz"] == "X"
    assert xyz((0, 0, 0), 15, rules)["xyz_reason"] == "zero_demand"
    assert xyz((2, 2), 5, rules)["xyz_reason"] == "insufficient_history"
    intermittent = xyz((0, 1, 0, 1, 1), 5, rules)
    assert intermittent["zero_share"] == .4
    assert (intermittent["xyz"], intermittent["xyz_reason"]) == ("Z", "intermittent")
    assert xyz((1, 1, 1, 5), 4, rules)["xyz"] == "Y"
    assert xyz((1, 1, 1, 20), 4, rules)["xyz"] == "Z"


def test_cost_is_exact_and_never_falls_back_to_price():
    sales = index([(0, "SKU", "S", "Food", 4, 25), (0, "SKU", "s", "Food", 8, 50),
                   (1, "SKU", "S", "Home", 4, 10), (1, "SKU", "s", "Food", 2, None)])
    result = classify(sales, Filters(), "purchase_cost", {("SKU", "S"): Decimal("2.50")}, Thresholds(min_days=2))
    rows = {(row["product"], row["store"]): row for row in result["rows"]}
    assert rows["SKU", "S"]["value"] == 20 and rows["SKU", "s"]["value"] is None
    assert rows["SKU", "s"]["unvalued_records"] == 2
    assert result["missing_value_series"] == 1
    assert [(cat["category"], cat["value"], cat["contribution"]) for cat in result["categories"]] == [
        ("Food", 10, .5), ("Home", 10, .5),
    ]
    revenue = classify(sales, Filters(), "revenue", {}, Thresholds())
    assert revenue["total_value"] == 140 and revenue["missing_value_series"] == 1
    scoped = classify(sales, Filters(store="s"), "purchase_cost", {("SKU", "S"): Decimal(5)}, Thresholds())
    assert len(scoped["rows"]) == 1 and scoped["rows"][0]["store"] == "s" and scoped["total_value"] is None


def test_daily_aggregation_and_matrix_use_one_series_per_exact_pair():
    sales = index([(0, "A", "N", "Food", 1, 1), (0, "A", "N", "Home", 2, 1),
                   (1, "A", "N", "Food", 3, 1), (1, "B", "N", None, 0, None)])
    rules = Thresholds(min_days=2)
    result = classify(sales, Filters(), "revenue", {}, rules)
    assert result["rows"][0]["observed_days"] == 2 and result["rows"][0]["cv"] == 0
    assert result["rows"][1]["value"] == 0 and result["rows"][1]["abc"] is None
    cell = next(cell for cell in result["matrix"] if cell["abc"] == "A" and cell["xyz"] == "X")
    assert (cell["series"], cell["value"], cell["contribution"]) == (1, 6, 1)
    assert sum(cat["value"] for cat in result["categories"]) == result["total_value"]


def test_classification_endpoint_validates_thresholds_and_costs(client):
    draft = activate_sales(client, "date,sku,store,units,price\n2025-01-01,A,N,2,20\n2025-01-02,A,N,3,10\n")
    body = {"version": draft["version"], "store": "N", "thresholds": {"min_days": 2}}
    api = "/api/insights/classification"
    response = client.post(api, json=body)
    assert response.status_code == 200, response.text
    assert response.json()["total_value"] == 70
    cost = {"product": "A", "store": "N", "unit_cost": "0.00"}
    costs = client.post(api, json={**body, "basis": "purchase_cost", "costs": [cost]}).json()
    assert costs["rows"][0]["value"] == 0 and costs["missing_value_series"] == 0
    assert client.post(api, json={**body, "basis": "purchase_cost", "costs": [cost, cost]}).status_code == 422
    assert client.post(api, json={**body, "thresholds": {"abc_a": .9, "abc_b": .8}}).status_code == 422
