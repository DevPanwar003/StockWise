from datetime import timedelta

from stockwise.command_center import total
from stockwise.db import utc_now
from tests.test_ingestion import client, settings  # noqa: F401
from tests.test_inventory_ledger import certify, issue, opening  # noqa: F401
from tests.test_inventory_snapshots import activate_sales


def test_incomplete_totals_keep_unknown_distinct_from_zero():
    assert total([0, 8]) == {"value": 8, "covered": 2, "series": 2}
    assert total([None, 8]) == {"value": None, "covered": 1, "series": 2}


def test_exact_filters_dates_currency_and_unavailable_costs(client):
    latest = utc_now().date()
    earlier = latest - timedelta(days=1)
    activate_sales(client, "date,sku,store,units,price,inventory\n" +
                   f"{earlier},0001,N,2,3,10\n{latest},0001,N,4,3,8\n{latest},0001,n,7,3,9\n")
    path = "/api/command-center"
    body = {"product": "0001", "store": "N", "start": latest.isoformat(), "end": latest.isoformat(),
            "currency": "USD", "confirmed_sales_currency": True}
    data = client.post(path, json=body).json()
    assert data["series"] == 1 and data["rows"][0]["stock"] == 8
    assert data["metrics"]["recorded_revenue"]["value"] == 12
    assert data["metrics"]["inventory_value"]["value"] is None
    assert data["metrics"]["stockout_exposure"]["value"] is None
    assert client.post(path, json={**body, "store": "n"}).json()["metrics"]["recorded_revenue"]["value"] == 21
    assert client.post(path, json={**body, "product": "1"}).json()["series"] == 0
    assert client.post(path, json={**body, "confirmed_sales_currency": False}).json()["metrics"]["recorded_revenue"]["value"] is None


def test_pending_orders_are_scoped_and_ledger_stock_is_used(client, opening):
    scope, today, supplier, term = opening
    assert certify(client, scope, today, 20).status_code == 200
    issue(client, scope, supplier, term, "CENTER-1", today + timedelta(days=2))
    data = client.post("/api/command-center", json={"product": "A", "store": "N"}).json()
    assert data["purchasing"]["orders"] == 1 and data["purchasing"]["overdue"] == 0
    assert data["rows"][0]["stock_source"] == "ledger" and data["rows"][0]["stock"] == 20
