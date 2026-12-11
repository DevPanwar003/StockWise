from datetime import date, timedelta

from tests.test_ingestion import activate, client, settings, upload, validate  # noqa: F401

API = "/api/inventory-snapshots"


def activate_sales(client, csv):
    draft = upload(client, csv.encode())
    validated = validate(client, draft, draft["preview"]["suggested_mapping"])
    assert activate(client, validated).status_code == 200
    return draft


def selection(client, version, target, expected=None, confirmed=True):
    return client.post(API + "/selection", json={"version": version, "snapshot_id": target,
                       "expected_snapshot_id": expected, "confirmed": confirmed})


def save_csv(client, version, csv, mapping, day=None):
    response = client.post(API, json={"version": version, "source": "uploaded", "csv": csv,
                                      "mapping": mapping, "snapshot_date": day})
    assert response.status_code == 201, response.text
    return response.json()


def test_uploaded_snapshot_joins_sales_and_supplies_confirmed_inbound(client):
    start = date(2025, 1, 1)
    sales = activate_sales(client, "date,sku,store,units\n" + "".join(
        f"{start + timedelta(days=i)},A,N,{10+i%7}\n" for i in range(35)) +
        "2025-02-04,A,S,8\n2025-02-04,B,N,3\n")
    version = sales["version"]
    series = {"version": version, "product": "A", "store": "N"}
    assert client.post("/api/models/runs", json=series).status_code == 202
    models = client.post("/api/forecasts/models", json=series).json()["models"]
    seasonal = next(model for model in models if model["model"] == "seasonal_naive")
    assert client.post("/api/forecasts/save", json={**series, "run_id": seasonal["run_id"],
                       "model": "seasonal_naive", "horizon": 7}).status_code == 200
    csv = ("SKU,Store,Quantity Available,Snapshot Date,Incoming Stock,Arrival Date\n"
           "A,N,40,2025-02-04,30,2025-02-07\nA,S,28,2025-02-04,,\n")
    preview = client.post(API + "/preview", json={"csv": csv}).json()
    assert preview["mapping"] == {"product": "SKU", "store": "Store", "units": "Quantity Available",
                                  "date": "Snapshot Date", "inbound": "Incoming Stock", "arrival": "Arrival Date"}
    snapshot = save_csv(client, version, csv, preview["mapping"])
    assert snapshot["matched"] == 2 and snapshot["errors"] == 0
    assert client.get(API).json()["active"] is None
    assert client.post("/api/inventory-risk", json={}).json()["rows"][0]["stock"]["units"] is None
    assert selection(client, version, snapshot["id"], confirmed=False).status_code == 422
    assert selection(client, version, snapshot["id"]).status_code == 200
    risk = client.post("/api/inventory-risk", json={}).json()["rows"][0]
    assert risk["stock"]["units"] == 40 and risk["stock"]["source_kind"] == "uploaded"
    assert risk["lead_time_demand"] == 91 and risk["stockout_date"] == "2025-02-08"
    assert risk["days_of_supply"] > 0
    request = {"version": version, "scope": " a  | n ", "lead_days": 7, "review_days": 7, "service_level": .95,
               "items": [{"product": "A", "store": "N", "safety_stock": 5, "unit_cost": 2,
                          "pack_size": 10, "minimum_order": 20, "max_order": 100}]}
    response = client.post("/api/replenishment", json=request)
    assert response.status_code == 200
    payload = response.json()
    assert payload["matching_series"] == 1 and payload["dataset"]["inventory_snapshot"]["id"] == snapshot["id"]
    plan = payload["rows"][0]
    assert (plan["product"], plan["store"]) == ("A", "N")
    assert plan["forecast_model"]["source"] == "forecast_studio"
    assert plan["forecast_model"]["version"] == seasonal["artifact_version"]
    assert plan["stock"]["units"] == 40 and plan["eligible_inbound"] == 30
    assert plan["inbound_source"] == "uploaded" and plan["reorder_point"] == 96
    assert plan["needed_units"] == 96 and plan["planned_units"] == 100
    budget = client.post("/api/replenishment", json={**request, "budget": 100}).json()["rows"][0]
    assert budget["planned_units"] == 50
    assert budget["planned_projection"]["review_unmet_units"] == 41
    only = {**request, "items": []}
    missing_forecast = client.post("/api/replenishment", json={**only, "scope": "A S"}).json()["rows"][0]
    assert missing_forecast["stock"]["units"] == 28 and missing_forecast["forecast_model"] is None
    assert missing_forecast["suggested_units"] is None
    missing_stock = client.post("/api/replenishment", json={**only, "scope": "B N"}).json()["rows"][0]
    assert missing_stock["stock"]["units"] is None and missing_stock["suggested_units"] is None
    assert client.post("/api/replenishment", json={**only, "scope": "A"}).json()["matching_series"] == 2
    assert client.post("/api/replenishment", json={**only, "scope": "N"}).json()["matching_series"] == 2
    assert client.post("/api/replenishment", json={**only, "scope": "A Z"}).json()["matching_series"] == 0
    assert client.get("/api/datasets").json()["active"]["sha256"] == sales["sha256"]


def test_rejects_conflicts_duplicates_bad_dates_and_bad_quantities(client):
    version = activate_sales(client, "date,sku,store,units\n2025-02-04,A,N,8\n2025-02-04,B,S,7\n")["version"]
    csv = ("item,site,count,day,on_order\nA,N,4,2025-02-04,4\nA,N,4,2025-02-04,4\nA,N,5,2025-02-04,4\n"
           "B,S,-2,2025-02-04,\nB,S,NaN,2025-02-04,\nB,S,,nonsense,2.5\n"
           "A,S,5,2025-02-04,\nZ,W,5,2025-02-04,\n")
    mapping = {"product": "item", "store": "site", "units": "count", "date": "day", "inbound": "on_order"}
    snapshot = save_csv(client, version, csv, mapping)
    report = snapshot["report"]
    assert {issue["code"] for issue in report["issues"]} >= {
        "duplicate", "conflicting", "missing_quantity", "invalid_quantity", "snapshot_date", "unmatched_series", "undated_inbound",
    }
    assert report["unmatched_pairs"] == 2 and report["unmatched_products"] == ["Z"] and report["unmatched_stores"] == ["W"]
    assert selection(client, version, snapshot["id"]).status_code == 422
    assert client.get(API).json()["active"] is None


def test_manual_demo_replace_reset_and_dataset_isolation(client):
    start = activate_sales(client, "date,sku,store,units\n" +
                           "".join(f"2025-02-04,{key},N,20\n" for key in "ABCDEFGHIJKLMNO"))
    version = start["version"]
    manual = client.post(API, json={"version": version, "source": "manual",
                         "rows": [{"product": "A", "store": "N", "units": 0}]}).json()
    assert selection(client, version, manual["id"]).status_code == 200
    demo = client.post(API, json={"version": version, "source": "simulated"}).json()
    assert demo["matched"] == 15
    assert {row["units"] for row in demo["rows"]} == {10, 120, 360, 1000}
    assert client.get(API).json()["active"]["id"] == manual["id"]
    assert selection(client, version, demo["id"]).status_code == 409
    assert selection(client, version, demo["id"], manual["id"]).status_code == 200
    risk = client.post("/api/inventory-risk", json={}).json()
    assert all(row["stock"]["source_kind"] == "simulated" for row in risk["rows"])
    assert selection(client, version, None, demo["id"]).status_code == 200
    assert client.get(API + "/" + demo["id"]).status_code == 200
    assert client.get(API).json()["active"] is None
    assert all(row["stock"]["units"] is None for row in client.post("/api/inventory-risk", json={}).json()["rows"])
    assert selection(client, version, manual["id"]).status_code == 200
    replacement = activate_sales(client, "date,sku,store,units\n2025-02-04,A,N,20\n")
    assert client.get(API).json()["active"] is None
    assert selection(client, replacement["version"], manual["id"]).status_code == 404
    assert client.post("/api/inventory-risk", json={}).json()["rows"][0]["stock"]["units"] is None


def test_inventory_csv_replay_does_not_replace_active_snapshot(client):
    version = activate_sales(client, "date,sku,store,units\n2026-01-01,A,N,5\n")["version"]
    body = {"version": version, "source": "uploaded", "csv": "sku,store,stock\nA,N,40\n",
            "mapping": {"product": "sku", "store": "store", "units": "stock"}, "name": "first.csv"}
    first = client.post(API, json=body)
    assert first.status_code == 201, first.text
    second = client.post(API, json={**body, "name": "copy.csv"})
    assert second.status_code == 200, second.text
    assert second.json()["id"] == first.json()["id"]
    assert second.json()["reused"]
    assert client.get(API).json()["active"] is None
