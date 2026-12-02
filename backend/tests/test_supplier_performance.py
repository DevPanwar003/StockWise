from datetime import date, timedelta
from types import SimpleNamespace

import pytest

from stockwise.db import utc_now
from stockwise.supplier_performance import Evidence, PerformanceInput, delivery, supplier_result
from tests.test_goods_receipts import draft, payload, post
from tests.test_ingestion import client, settings  # noqa: F401
from tests.test_purchase_invoices import create, credit, invoice
from tests.test_purchase_orders import API, change, manual, setup
from tests.test_replenishment_export import calculate, export, trained  # noqa: F401

ROUTE = "/api/supplier-performance"


def test_delivery_sample_math_and_early_late_cancellations():
    issued = date(2025, 1, 1)
    due = issued + timedelta(days=6)
    end = due + timedelta(days=4)
    line = SimpleNamespace(quantity=10, promised_date=due)
    record = Evidence()
    delivery(record, SimpleNamespace(id="ordinary"), line, issued, None, [(due, 4), (due + timedelta(days=2), 3)], end)
    delivery(record, SimpleNamespace(id="early"), line, issued, due, [], end)
    delivery(record, SimpleNamespace(id="late"), line, issued, due + timedelta(days=1), [], end)
    body = PerformanceInput(version=1, start=issued, end=end, currency="USD", min_samples=2)
    supplier = SimpleNamespace(id="s", code="0001", name="Supplier", archived=False)
    result = supplier_result(supplier, record, body, False)
    assert result["on_time_rate"] == .5 and result["otif_rate"] == 0
    assert result["fulfilment_rate"] == .35
    assert result["outstanding_units"] == result["overdue_units"] == 3
    assert result["cancelled_orders"] == 2 and result["cancelled_units"] == 20
    assert result["lead_samples"] == 2 and result["lead_mean_days"] == result["lead_median_days"] == 7
    assert result["lead_std_days"] == pytest.approx(2 ** .5)
    assert result["score"] == pytest.approx(25.5)
    assert result["invoice_match_rate"] is None
    assert supplier_result(supplier, record, body.model_copy(update={"min_samples": 3}), False)["score"] is None


def test_actual_supplier_scope_credits_corrections_and_export_isolation(client, trained):
    inputs, _, _ = trained
    preserved = calculate(client, inputs)
    supplier, terms = setup(client, inputs["version"])
    today = utc_now().date().isoformat()
    body = manual(inputs["version"], supplier, terms)
    body["lines"][0]["promised_date"] = today
    response = client.post(API, json=body)
    assert response.status_code == 201, response.text
    url = API + "/" + response.json()["id"]
    response = client.post(url + "/transition", json=change(1, action="issue"))
    assert response.status_code == 200, response.text
    order = response.json()
    receipt = draft(client, url, payload(order, "DEL-PERF", 12))
    response = post(client, url, receipt)
    assert response.status_code == 200, response.text
    receipt = response.json()
    path = url + "/invoices"
    posted = create(client, path, invoice(receipt, "INV-PERF", 8))
    assert client.post(path + "/" + posted["id"] + "/post", json=change(1)).status_code == 200
    create(client, path + "/" + posted["id"] + "/credit", credit(posted, "CR-PERF", 2))
    create(client, path, invoice(receipt, "INV-Discrepancy", 1, unit_cost="3"))
    correction = client.post(url + "/receipts/" + receipt["id"] + "/correct",
        json=payload(order, "COR-PERF", 3, reason="Quantity correction"))
    assert correction.status_code == 201, correction.text
    scope = {"version": inputs["version"], "product": "A", "store": "N", "currency": "USD",
             "start": today, "end": today, "min_samples": 1}
    response = client.post(ROUTE, json=scope)
    assert response.status_code == 200, response.text
    row, = response.json()["rows"]
    assert row["supplier_id"] == supplier["id"]
    assert row["on_time_rate"] == 1 and row["otif_rate"] == 0 and row["fulfilment_rate"] == .45
    assert row["outstanding_units"] == 11 and row["overdue_orders"] == 0
    assert row["lead_samples"] == 1 and row["lead_mean_days"] == 0 and row["lead_std_days"] is None
    assert row["net_invoiced_units"] == 6 and row["credited_units"] == 2
    assert float(row["agreed_value"]) == float(row["invoiced_value"]) == 12 and float(row["price_variance"]) == 0
    assert row["invoice_match_rate"] == .5 and row["draft_invoice_discrepancies"] == 1
    assert client.post(ROUTE, json={**scope, "store": "n"}).json()["rows"] == []
    assert client.post(ROUTE, json={**scope, "currency": "EUR"}).json()["rows"] == []
    assert client.post(ROUTE, json={**scope, "store": None, "storeless": True}).json()["rows"] == []
    assert client.post(ROUTE, json={**scope, "weights": {
        "on_time_rate": 0, "otif_rate": 0, "fulfilment_rate": 0, "invoice_match_rate": 0
    }}).status_code == 422
    assert calculate(client, inputs)["evidence"]["id"] == preserved["evidence"]["id"]
    assert export(client, inputs, preserved).status_code == 200
