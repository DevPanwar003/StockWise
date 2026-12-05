from dataclasses import replace
from datetime import date, timedelta
from types import SimpleNamespace
from random import Random
from uuid import uuid4

from tests.isolation import LoopbackClient as TestClient
from sqlalchemy import update
from sqlalchemy.orm import Session

from stockwise.db import database_engine, utc_now
from stockwise.purchase_models import PurchasingEvent
from stockwise.receipt_models import GoodsReceipt
from tests.test_goods_receipts import draft, issued, payload, post

from stockwise.joint_safety_stock import JointOptions, estimate, measure_policy, supplier_sample
from tests.isolation import create_app
from tests.test_ingestion import client, settings  # noqa: F401
from tests.test_replenishment_export import assert_stale, calculate, export, trained  # noqa: F401


def fixture_paths(seed, count):
    rng = Random(seed)
    return [(tuple(rng.choice([0, 0, 2, 6, 12]) for _ in range(8)), (4,) * 8)
            for _ in range(count)]


def test_deterministic_leads_and_distinct_review_buffers():
    path = ((2,) * 8, (2,) * 8)
    slower = ((3,) * 8, (2,) * 8)
    assert estimate([path] * 20, [2] * 20, [path] * 5, [2] * 5, 2, 0, .95, 20)[0] == 0
    for review in (0, 2):
        buffer, stats = estimate([slower] * 20, [2] * 20, [slower] * 5, [2] * 5, 2, review, .95, 20)
        assert buffer == 2 + review
        assert stats == {"coverage": 1., "fill_rate": 1., "pairs": 25}
    assert estimate([path] * 19, [2] * 20, [path] * 5, [2] * 5, 2, 0, .95, 20) is None
    assert estimate([path] * 20, [True] * 20, [path] * 5, [2] * 5, 2, 0, .95, 20) is None
    assert estimate([((float("nan"),) * 8, path[1])] * 20, [2] * 20,
                    [path] * 5, [2] * 5, 2, 0, .95, 20) is None
    zeros = ((0,) * 8, (0,) * 8)
    assert estimate([zeros] * 20, [2] * 20, [zeros] * 5, [2] * 5, 2, 0, .95, 20)[1]["fill_rate"] is None


def test_seeded_intermittent_demand_variable_lead_benchmark():
    train = fixture_paths(50412, 80)
    held = fixture_paths(50413, 40)
    lead_rng, held_rng = Random(50414), Random(50415)
    train_leads = [lead_rng.choice((1, 2, 2, 3, 5)) for _ in train]
    held_leads = [held_rng.choice((1, 2, 2, 3, 5)) for _ in held]
    pairs = list(zip(held, held_leads))
    for review in (0, 2):
        fixed, _ = estimate(train, [2] * len(train), held, held_leads, 2, review, .95, 20)
        joint, _ = estimate(train, train_leads, held, held_leads, 2, review, .95, 20)
        assert estimate(train, train_leads, held, held_leads, 2, review, .95, 20)[0] == joint
        fixed_result = measure_policy(pairs, fixed, 2 + review, review)
        joint_result = measure_policy(pairs, joint, 2 + review, review)
        print(review, fixed, fixed_result, joint, joint_result)
        assert joint > fixed and joint_result["coverage"] > fixed_result["coverage"]
        assert joint_result["fill_rate"] > fixed_result["fill_rate"]


def test_joint_plan_manual_zero_sparse_censoring_and_stale_supplier_exports(client, trained, monkeypatch):
    from stockwise import joint_safety_stock, supply

    raw, _, _ = trained
    day = date(2025, 1, 1).toordinal()
    paths = [((15,) * 30, (10,) * 30)] * 20
    monkeypatch.setattr(supply, "joint_demand_paths",
                        lambda *args: (day, day + 20, day + 34, paths, paths[:5], "test-demand"))
    state = {"revision": 1, "censored": 0, "age_days": 0}
    monkeypatch.setattr(joint_safety_stock, "supplier_sample", lambda *args, **kwargs: (
        [8] * 20, {"completed": 20, "censored": state["censored"], "age_days": state["age_days"]},
        [state["revision"]]))
    inputs = {**raw, "joint": {"supplier_id": str(uuid4()), "currency": "USD", "max_lead_days": 10},
              "items": [{k: v for k, v in raw["items"][0].items() if k != "safety_stock"}]}
    plan = calculate(client, inputs)
    row = plan["rows"][0]
    assert row["lead_calibration"]["units"] == 50 and row["protection_calibration"]["units"] == 85
    assert row["lead_calibration"]["joint_evidence"]["holdout"]["coverage"] == 1
    assert export(client, inputs, plan).status_code == 200
    state["revision"] += 1
    assert_stale(export(client, inputs, plan), "forecast_changed")
    risk = client.post("/api/inventory-risk", json={"version": raw["version"], "lead_days": 7, "joint": inputs["joint"]})
    assert risk.status_code == 200
    assert risk.json()["rows"][0]["safety_stock"] == 50
    sparse = calculate(client, {**inputs, "joint": {**inputs["joint"], "min_samples": 21}})
    assert sparse["rows"][0]["safety_stock"] is None
    state["age_days"] = 121
    assert calculate(client, inputs)["rows"][0]["safety_stock"] is None
    state["censored"] = 1
    assert calculate(client, inputs)["rows"][0]["safety_stock"] is None
    manual = {**inputs, "items": [{**inputs["items"][0], "safety_stock": 0}]}
    row = calculate(client, manual)["rows"][0]
    assert row["safety_stock"] == 0 and row["lead_calibration"]["method"] == "manual"
    assert client.post("/api/replenishment", json={**inputs, "joint": {**inputs["joint"],
                       "max_lead_days": True}}).status_code == 422


def test_read_only_demo_does_not_expose_purchasing_history(settings):
    joint = {"supplier_id": str(uuid4()), "currency": "USD"}
    with TestClient(create_app(replace(settings, read_only=True))) as demo:
        assert demo.post("/api/inventory-risk", json={"joint": joint}).status_code == 403
        assert demo.post("/api/replenishment", json={"joint": joint, "version": 1,
                         "lead_days": 7, "review_days": 7, "service_level": .95}).status_code == 403
        assert demo.post("/api/inventory-risk", json={}).status_code == 200


def test_mature_supplier_cohort_preserves_posting_cutoff(client, settings, trained):
    version = trained[0]["version"]
    url, order = issued(client, version)
    receipt = draft(client, url, payload(order, "Mature full", 20))
    assert post(client, url, receipt).status_code == 200
    correction = client.post(url + "/receipts/" + receipt["id"] + "/correct",
                             json=payload(order, "Later correction", 1, reason="Physical recount"))
    assert correction.status_code == 201, correction.text
    now = utc_now()
    today = now.date()
    ctx = SimpleNamespace(dataset=SimpleNamespace(version=version))
    opts = JointOptions(supplier_id=order["supplier_id"], currency="USD", max_lead_days=5)
    engine = database_engine(settings.database_url)
    try:
        with Session(engine) as session, session.begin():
            session.execute(update(PurchasingEvent).where(PurchasingEvent.order_id == order["id"],
                PurchasingEvent.kind == "issued").values(created_at=now - timedelta(days=10)))
            original = session.get(GoodsReceipt, receipt["id"])
            original.actual_date = today - timedelta(days=7)
            original.posted_at = now - timedelta(days=7)
            session.get(GoodsReceipt, correction.json()["id"]).actual_date = today - timedelta(days=6)
        first, boundary = today - timedelta(days=15), today - timedelta(days=1)
        with Session(engine) as session:
            old, stats, old_ids = supplier_sample(session, ctx, ("A", "N"), opts, first, boundary)
            assert old == [3] and stats["completed"] == 1
            new, stats, new_ids = supplier_sample(session, ctx, ("A", "N"), opts, first, today, cohort_end=boundary)
            assert new == [] and stats["censored"] == 1 and new_ids != old_ids
            assert supplier_sample(session, ctx, ("a", "N"), opts, first, boundary)[0] == []
    finally:
        engine.dispose()
