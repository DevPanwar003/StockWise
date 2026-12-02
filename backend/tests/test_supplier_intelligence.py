import pytest
from pydantic import ValidationError

from stockwise.supplier_intelligence import SupplierComparison, compare_quotes
from tests.test_ingestion import client, settings  # noqa: F401
from tests.test_inventory_snapshots import activate_sales
from tests.test_replenishment_export import calculate, export, trained  # noqa: F401


def quote(name, cost=None, *, lead=None, **terms):
    return {"supplier": name, "quoted_lead_days": lead,
            "terms": {"product": "SKU", "store": "North", "unit_cost": cost, **terms}}


def request(*quotes, **overrides):
    return {"version": 1, "product": "SKU", "store": "North", "currency": "usd",
            "quantity": 12, "quotes": list(quotes), **overrides}


def test_comparison_respects_lots_deadline_and_equal_lowest_quotes():
    body = SupplierComparison.model_validate(request(
        quote("fast a", "2.15", lead=7, pack_size=6),
        quote("fast b", "2.15", lead=8, minimum_order=12),
        quote("late", "1.00", lead=9),
        quote("wrong pack", ".80", lead=6, pack_size=5),
        quote("missing date", ".90"),
        required_days=8,
    ))
    report = compare_quotes(body)
    assert report["currency"] == "USD" and report["comparable_quotes"] == 2
    assert report["lowest_quoted_suppliers"] == ["fast a", "fast b"]
    assert [row["order_cost_cents"] for row in report["rows"]] == [2580, 2580, 1200, None, 1080]
    assert any("exceeds" in risk for risk in report["rows"][2]["risks"])
    assert not report["rows"][4]["comparable"]


def test_missing_quote_and_delivery_metrics_are_unavailable_and_zero_is_explicit():
    report = compare_quotes(SupplierComparison.model_validate(request(quote("known", 0), quote("unknown"))))
    assert report["rows"][0]["order_cost_cents"] == 0
    assert report["rows"][1]["order_cost_cents"] is None
    assert report["lowest_quoted_suppliers"] == [] and report["comparable_quotes"] == 1
    assert report["delivery"]["status"] == report["actual_purchase_cost"]["status"] == "unavailable"
    assert report["delivery"]["on_time_rate"] is None and report["delivery"]["lead_time_std_days"] is None


@pytest.mark.parametrize("payload", [
    request(quote("Vendor"), quote(" vendor ")),
    request(quote("Vendor", 1, store="north")),
    request(quote("Vendor", 1, order_units=10)),
    request(quote("Vendor", True)),
])
def test_invalid_supplier_quotes_rejected(payload):
    with pytest.raises(ValidationError):
        SupplierComparison.model_validate(payload)


def test_supplier_api_requires_exact_active_scope(client):
    sales = activate_sales(client, "date,sku,store,units,category,price\n2025-01-01,SKU,North,3,Food,8\n")
    url = "/api/insights/supplier-comparison"
    body = request(quote("Vendor"), version=sales["version"], category="Food")
    response = client.post(url, json=body)
    assert response.status_code == 200, response.text
    assert response.json()["rows"][0]["unit_cost_cents"] is None
    assert client.post(url, json={**body, "category": "Other"}).status_code == 404
    mismatch = request(quote("Vendor", store="north"), version=sales["version"], store="north")
    assert client.post(url, json=mismatch).status_code == 404


def test_supplier_quotes_do_not_change_existing_purchase_receipt(client, trained):
    body, _, _ = trained
    plan = calculate(client, body)
    scope = {"product": "A", "store": "N"}
    response = client.post("/api/insights/supplier-comparison", json={
        "version": body["version"], **scope, "currency": "USD", "quantity": 20,
        "quotes": [{"supplier": "Different supplier", "terms": {**scope, "unit_cost": 50}}],
    })
    assert response.status_code == 200, response.text
    assert calculate(client, body)["evidence"]["id"] == plan["evidence"]["id"]
    assert export(client, body, plan).status_code == 200
