from datetime import date, timedelta
from decimal import Decimal

import pytest

from stockwise.demand import Sale
from stockwise.financial_intelligence import financial_metrics
from tests.test_ingestion import client, settings  # noqa: F401
from tests.test_inventory_snapshots import activate_sales
from tests.test_replenishment_export import calculate, export, trained  # noqa: F401

START = date(2025, 1, 1)
END = START + timedelta(days=1)
SALES = [Sale(1, START, "A", 4, "N", None, 10), Sale(2, END, "A", 6, "N", None, 12)]


def metrics(*, quote=Decimal(5), matched=True, sales=SALES, history=None, forecast=(3,) * 7, stale=False):
    stock = {"provenance": "unavailable" if stale else "observed", "units": None if stale else 12,
             "inbound_units": 3, "arrival_date": (END + timedelta(days=2)).isoformat()}
    if history is None:
        history = {START.toordinal(): {8}, END.toordinal(): {12}}
    return financial_metrics(sales, stock, history, set(), START.toordinal(), END.toordinal(),
                             quote, Decimal(".2"), Decimal(2), matched, forecast, 7)


def test_finance_formulas_and_confirmed_receipt():
    result = metrics()
    assert result["recorded_revenue"] == 112 and result["quoted_cogs"] == 50
    assert result["current_inventory_value"] == result["working_capital"] == 60
    assert result["average_inventory_value"] == 50 and result["turnover"] == 1
    assert result["annual_holding_cost"] == 12
    assert result["forecast_unmet_units"] == 6 and result["estimated_stockout_cost"] == 12
    assert result["estimated_gross_margin"] == 62 and result["gmroi"] == pytest.approx(1.24)
    assert result["gross_margin_rate"] == pytest.approx(62 / 112)


def test_missing_evidence_and_currency_do_not_create_monetary_values():
    missing_cost = metrics(quote=None)
    assert missing_cost["recorded_revenue"] == 112
    assert missing_cost["current_inventory_value"] is None and missing_cost["estimated_gross_margin"] is None
    assert missing_cost["estimated_stockout_cost"] == 12  # Explicit penalty has its own basis.
    separated = metrics(matched=False)
    assert separated["estimated_gross_margin"] is None and separated["gmroi"] is None
    assert separated["turnover"] == 1 and separated["current_inventory_value"] == 60
    assert metrics(stale=True)["annual_holding_cost"] is None
    assert metrics(stale=True)["estimated_stockout_cost"] is None
    assert metrics(forecast=(3, None) + (3,) * 5)["estimated_stockout_cost"] is None


def test_incomplete_history_zero_denominators_and_missing_selling_price():
    zero = metrics(quote=Decimal(0))
    assert zero["current_inventory_value"] == zero["average_inventory_value"] == 0
    assert zero["turnover"] is None and zero["gmroi"] is None
    assert metrics(history={START.toordinal(): {8, 9}, END.toordinal(): {12}})["turnover"] is None
    assert metrics(sales=SALES[:1])["gmroi"] is None
    missing = [SALES[0], Sale(2, END, "A", 6, "N", None, None)]
    assert metrics(sales=missing)["recorded_revenue"] is None
    free = [Sale(1, START, "A", 4, "N", None, 0), Sale(2, END, "A", 6, "N", None, 0)]
    assert metrics(sales=free)["gross_margin_rate"] is None


def test_financial_endpoint_uses_exact_scope_and_never_prices_stale_stock(client):
    draft = activate_sales(client, "date,sku,store,units,price,inventory\n"
                           "2025-01-01,A,N,2,7,5\n2025-01-02,A,N,3,8,\n2025-01-02,A,S,9,10,20\n")
    scope = {"version": draft["version"], "product": "A", "store": "N", "currency": "usd"}
    quote = {"product": "A", "store": "N", "unit_cost": 2}
    response = client.post("/api/insights/financial", json={**scope, "quote": quote, "currency_matched": True})
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["recorded_revenue"] == 38 and result["currency"] == "USD"
    assert result["estimated_gross_margin"] == 28
    assert result["current_inventory_value"] is None and result["stock"]["source_age_days"] == 1
    assert client.post("/api/insights/financial", json={**scope, "store": "n"}).status_code == 404
    assert client.post("/api/insights/financial", json={**scope, "quote": {**quote, "store": "S"}}).status_code == 422
    assert client.post("/api/insights/financial", json={**scope, "stockout_penalty": True}).status_code == 422


def test_financial_forecast_and_snapshot_preserve_export_receipt(client, trained):
    body, _, forecast = trained
    assert client.post("/api/forecasts/save", json=forecast).status_code == 200
    plan = calculate(client, body)
    response = client.post("/api/insights/financial", json={
        "version": body["version"], "product": "A", "store": "N", "currency": "USD",
        "quote": {"product": "A", "store": "N", "unit_cost": 2}, "stockout_penalty": 4, "forecast_days": 7,
    })
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["forecast"]["source"] == "forecast_studio"
    assert result["current_inventory_value"] == 40 and result["estimated_stockout_cost"] == 284
    assert result["turnover"] is None and result["estimated_gross_margin"] is None
    assert calculate(client, body)["evidence"]["id"] == plan["evidence"]["id"]
    assert export(client, body, plan).status_code == 200
