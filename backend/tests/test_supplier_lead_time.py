from datetime import timedelta
from uuid import uuid4

import pytest
from sqlalchemy import update
from sqlalchemy.orm import Session

from stockwise.db import database_engine, utc_now
from stockwise.purchase_models import PurchasingEvent
from stockwise.receipt_models import GoodsReceipt
from stockwise.supplier_lead_time import DeliveryMilestones
from tests.test_goods_receipts import draft, issued, payload, post
from tests.test_ingestion import client, settings  # noqa: F401
from tests.test_replenishment_export import trained  # noqa: F401


def test_milestone_statistics_validity_and_incomplete_lines():
    first = utc_now().date() - timedelta(days=25)
    def day(n):
        return first + timedelta(days=n)

    history = DeliveryMilestones()
    for n in range(1, 21):
        history.record(10, first, None, [(day(n + 1), 6), (day(n), 4)], day(25))
    history.record(10, first, day(22), [(day(22), 5)], day(25))
    history.record(10, first, None, [], day(25))
    history.record(10, first, day(20), [], day(25))
    result = history.summarize(day(25), 5)
    first_stats, full = result["first_receipt"], result["full_fulfillment"]
    assert first_stats["sample_count"] == 21
    assert first_stats["right_censored"] == first_stats["cancelled_before_milestone"] == 1
    assert full["right_censored"] == 1 and full["cancelled_before_milestone"] == 2
    assert full["sample_count"] == 20 and full["evidence_age_days"] == 4
    assert full["mean_days"] == full["median_days"] == 11.5
    assert full["std_days"] == pytest.approx(35 ** .5)
    assert (full["p90_days"], full["p95_days"]) == (19, 20)
    assert history.summarize(day(25), 21)["full_fulfillment"]["mean_days"] is None
    history.record(10, first, None, [(day(1), -1)], day(25))
    assert history.summarize(day(25), 5)["first_receipt"]["status"] == "invalid_evidence"


def test_as_of_posting_cutoff_and_idempotent_corrections(client, settings, trained):
    version = trained[0]["version"]
    url, order = issued(client, version)
    now = utc_now()
    today = now.date()
    original = draft(client, url, payload(order, "Lead-first", 5))
    assert post(client, url, original).status_code == 200
    second = draft(client, url, payload(order, "Lead-full", 15))
    assert post(client, url, second).status_code == 200
    correction = payload(order, "Lead-correction", 5, reason="Correct entire first delivery")
    path = url + "/receipts/" + original["id"] + "/correct"
    corrected = client.post(path, json=correction)
    assert corrected.status_code == 201, corrected.text
    assert client.post(path, json=correction).json() == corrected.json()

    # Backdate only synthetic fixture evidence. The correction's posting stays today,
    # even though its effective date falls before the historical cutoff.
    engine = database_engine(settings.database_url)
    try:
        with Session(engine) as session, session.begin():
            session.execute(update(PurchasingEvent).where(PurchasingEvent.order_id == order["id"],
                PurchasingEvent.kind == "issued").values(created_at=now - timedelta(days=5)))
            session.get(GoodsReceipt, original["id"]).actual_date = today - timedelta(days=2)
            session.get(GoodsReceipt, original["id"]).posted_at = now - timedelta(days=2)
            session.get(GoodsReceipt, second["id"]).actual_date = today - timedelta(days=1)
            session.get(GoodsReceipt, second["id"]).posted_at = now - timedelta(days=1)
            session.get(GoodsReceipt, corrected.json()["id"]).actual_date = today - timedelta(days=1)
    finally:
        engine.dispose()

    body = {"version": version, "start": (today - timedelta(days=7)).isoformat(), "currency": "USD",
            "product": "A", "store": "N", "supplier_id": order["supplier_id"], "min_samples": 1}

    def report(end, **changes):
        response = client.post("/api/supplier-performance", json={**body, "end": end.isoformat(), **changes})
        assert response.status_code == 200, response.text
        return response.json()["rows"]

    historical = report(today - timedelta(days=1))[0]["historical_lead_time"]
    assert historical["first_receipt"]["mean_days"] == 3
    assert historical["full_fulfillment"]["mean_days"] == 4
    current = report(today)[0]["historical_lead_time"]
    assert current["first_receipt"]["mean_days"] == 4
    assert current["full_fulfillment"]["right_censored"] == 1
    assert current["full_fulfillment"]["p95_days"] is None
    assert report(today, min_samples=2)[0]["historical_lead_time"]["first_receipt"]["status"] == "insufficient_evidence"
    assert report(today, supplier_id=str(uuid4())) == []
    assert report(today, product="a") == []
    assert report(today, store="n") == []
