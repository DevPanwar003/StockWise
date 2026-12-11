"""INR pilot with native imports and explicit purchasing approvals."""

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from uuid import uuid4

from stockwise.db import database_engine, utc_now
from stockwise.reporting import tick_report
from tests.test_goods_receipts import draft, payload, post
from tests.test_ingestion import activate, upload, validate
from tests.test_inventory_snapshots import API as STOCK, selection
from tests.test_purchase_invoices import create, invoice
from tests.test_purchase_orders import API as ORDERS, change as transition, manual
from tests.test_replenishment_export import calculate
from tests.test_sessions import assertion, login
from tests.test_subscriptions import change, workspace  # noqa: F401

HEADER = "date,sku,store,units,price\n"
WORKSHEETS = "/api/integrations"
PRODUCTS = "stock_code,product_id,store_id,unit\nBLR-A,001,BLR-01,each\nBLR-B,002,BLR-01,each\n"
SUPPLIERS = ("supplier_code,supplier_name,stock_code,supplier_sku,unit,currency,unit_cost,"
             "pack_size,minimum_order,max_order,lead_days\nIND-01,Synthetic Bengaluru Supply,BLR-A,001-1,each,INR,65.00,5,5,500,4\n")


def get_json(response, status=200):
    assert response.status_code == status, response.text
    return response.json()


def staged(client, version, csv, status=201):
    return get_json(client.post("/api/datasets/incremental", json={"version": version, "csv": csv, "name": "increment.csv"}), status)


def sheet(client, version, kind, csv):
    body = {"version": version, "kind": kind, "csv": csv}
    review = get_json(client.post(WORKSHEETS + "/preview", json=body))
    return review, {**body, "revision": review["revision"], "confirmed": True}


def activate_staged(browser, draft, status=200):
    checked = validate(browser, draft, draft["preview"]["suggested_mapping"])
    return get_json(activate(browser, checked), status)


def test_indian_retail_integrated_workflow(workspace):
    browser, gateway, _, settings = workspace
    assert login(browser, assertion(gateway, sub="operator")).status_code == 200
    assert change(browser, plan="professional").status_code == 200
    yesterday = utc_now().date() - timedelta(days=1)
    original_csv = HEADER + "".join(
        f"{yesterday - timedelta(days=day)},{product},BLR-01,12,149\n"
        for day in range(45, 0, -1) for product in ("001", "002"))
    base = activate_staged(browser, upload(browser, original_csv.encode()))
    version = base["version"]
    delta = HEADER + f"{yesterday},001,BLR-01,12,149\n{yesterday},002,BLR-01,12,149\n"
    repeat = original_csv.splitlines()[1]
    assert staged(browser, version, HEADER + repeat + "\n", 200)["added"] == 0
    with ThreadPoolExecutor(max_workers=2) as pool:
        replies = list(pool.map(lambda _: browser.post("/api/datasets/incremental",
            json={"version": version, "csv": delta, "name": "increment.csv"}), range(2)))
    assert sorted(reply.status_code for reply in replies) == [200, 201]
    next_draft = get_json(next(reply for reply in replies if reply.status_code == 201), 201)
    assert next_draft["added"] == 2
    assert staged(browser, version, delta, 200)["id"] == next_draft["id"]
    staged(browser, version, HEADER + repeat.replace(",12,149", ",13,149") + "\n", 422)
    stale = staged(browser, version, delta.replace(",12,149", ",13,149"))
    assert browser.get("/api/datasets").json()["active"]["version"] == version
    version = activate_staged(browser, next_draft)["version"]
    activate_staged(browser, stale, 409)

    preview, bad = sheet(browser, version, "products", PRODUCTS.replace("002,BLR-01", "002,blr-01"))
    assert preview["error_count"] == 1 and preview["issues"][0]["record"] == 3
    assert browser.post(WORKSHEETS + "/apply", json=bad).status_code == 409
    assert browser.get("/api/suppliers/terms", params={"version": version, "product": "001", "store": "BLR-01"}).json()["stock_code"] is None
    review, body = sheet(browser, version, "products", PRODUCTS)
    assert review["new_or_completed"] == 2 and not review["error_count"]
    assert not get_json(browser.post(WORKSHEETS + "/apply", json=body))["replayed"]
    assert get_json(browser.post(WORKSHEETS + "/apply", json=body))["replayed"]
    assert sheet(browser, version, "suppliers", SUPPLIERS.replace(",each,INR", ",box,INR"))[0]["error_count"] == 1
    review, body = sheet(browser, version, "suppliers", SUPPLIERS)
    assert review["new_or_completed"] == 1 and not review["error_count"]
    get_json(browser.post(WORKSHEETS + "/apply", json=body))
    assert sheet(browser, version, "suppliers", SUPPLIERS.replace("65.00", "66.00"))[0]["error_count"] == 1
    assert len(browser.get(WORKSHEETS + "/history").json()["rows"]) == 2

    scope = {"version": version, "product": "001", "store": "BLR-01"}
    stock = create(browser, STOCK, {"source": "manual", "version": version, "snapshot_date": yesterday.isoformat(),
        "rows": [{"product": "001", "store": "BLR-01", "units": 2}, {"product": "002", "store": "BLR-01", "units": 300}]})
    get_json(selection(browser, version, stock["id"]))
    body = {"source": "uploaded", "version": version, "incremental_base": stock["id"],
            "csv": "product,store,units\n001,BLR-01,1\n", "mapping": {"product":"product", "store":"store", "units":"units"}}
    corrected = create(browser, STOCK, body)
    assert {row["product"]: row["units"] for row in corrected["rows"]} == {"001": 1, "002": 300}
    assert get_json(browser.post(STOCK, json=body))["id"] == corrected["id"]
    inventory_stale = create(browser, STOCK, {**body, "csv": body["csv"].replace(",1\n", ",3\n")})
    get_json(selection(browser, version, corrected["id"], expected=stock["id"]))
    assert selection(browser, version, inventory_stale["id"], expected=corrected["id"]).status_code == 409

    run = get_json(browser.post("/api/models/runs", json=scope), 202)
    get_json(browser.post("/api/forecasts/save", json={**scope, "run_id": run["id"], "model": "seasonal_naive", "horizon": 30}))
    risk = get_json(browser.post("/api/inventory-risk", json={"version": version, "scope": "001"}))
    assert risk["rows"][0]["stock"]["units"] == 1
    plan = calculate(browser, {"version": version, "selection": {"kind": "pair", "product": "001", "store": "BLR-01"},
                              "lead_days": 4, "review_days": 7, "service_level": .95,
                              "items": [{"product": "001", "store": "BLR-01", "safety_stock": 0}]})
    assert plan["rows"][0]["suggested_units"] > 0

    action = {"kind": "purchase", "product": "001", "store": "BLR-01"}
    preview = get_json(browser.post("/api/decisions/preview", json=action))
    decision = create(browser, "/api/decisions", {"scope": action, "revision": preview["revision"], "request_key": str(uuid4())})
    approval = {"status": "approved", "revision": decision["revision"], "request_key": str(uuid4()), "reason": "Synthetic pilot sign-off"}
    get_json(browser.post(f"/api/decisions/{decision['id']}/review", json=approval))
    assert not browser.get(ORDERS).json()["rows"]

    term = get_json(browser.get("/api/suppliers/terms", params=scope))["rows"][0]
    order = create(browser, ORDERS, manual(version, {"id": term["supplier_id"]}, term, currency="INR"))
    url = ORDERS + "/" + order["id"]
    order = get_json(browser.post(url + "/transition", json=transition(1, action="issue")))
    receipt = get_json(post(browser, url, draft(browser, url, payload(order, "PILOT-IN", 20))))
    bill = create(browser, url + "/invoices", {**invoice(receipt, "PILOT-INV", 20, unit_cost="65.00", tax="0", discount="0"), "currency": "INR"})
    posted = get_json(browser.post(url + f"/invoices/{bill['id']}/post", json=transition(1)))
    assert posted["currency"] == "INR" and posted["totals"]["total"] == "1300.00"
    assert get_json(browser.get(url))["status"] == "received"
    assert get_json(browser.get(url + "/invoices"))["billable"][0]["billable_quantity"] == 0

    assert browser.put("/api/reports/schedules/daily", json={"currency": "INR", "confirmed_sales_currency": True}).status_code == 200
    report = get_json(browser.post("/api/reports/schedules/daily/run"), 202)
    engine = database_engine(settings.database_url)
    try:
        tick_report(engine, settings.storage / "processed", settings.storage / "models", cadence="daily")
    finally:
        engine.dispose()
    assert browser.get("/api/reports").json()["rows"][0]["result"]["report_id"] == report["id"]
    report = get_json(browser.post("/api/command-center", json={"currency": "INR", "confirmed_sales_currency": True}))
    assert report["currency"] == "INR" and report["metrics"]["recorded_revenue"]["value"] == 107280
    assert login(browser, assertion(gateway, sub="viewer")).status_code == 200
    assert browser.post(WORKSHEETS + "/apply", json=body).status_code == 403
    assert browser.post("/api/datasets/incremental", json={"version": version, "csv": delta, "name": "increment.csv"}).status_code == 403
