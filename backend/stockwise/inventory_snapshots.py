"""Validation and provenance for inventory managed independently of sales."""
from contextlib import nullcontext
from datetime import date
from io import StringIO
from itertools import islice
import math

from sqlalchemy import select
from sqlalchemy.orm import Session

from .csv_data import ALIASES, DataError, csv_records, normalize_header, shorten
from .db import ActiveInventory, InventorySnapshot, timestamp
from .features import FeatureIndex, Key
from .profiling import Issues, parse_number
from .replenishment import ORDER_LIMIT

MAX_ROWS = 2000
MAX_CHARS = 400_000
FIELDS = {
    "product": ALIASES["product_id"], "store": ALIASES["store_id"],
    "units": (*ALIASES["inventory"], "quantity_available"),
    "date": ("snapshot_date", "inventory_date", "stock_date", "as_of", "date"),
    "inbound": ("inbound", "inbound_quantity", "inbound_units", "incoming_stock", "incoming_quantity", "on_order"),
    "arrival": ("arrival_date", "inbound_date", "expected_arrival", "expected_arrival_date"),
}


def csv_stream(source: str) -> StringIO:
    return StringIO(source.removeprefix("\ufeff"), newline="")


def preview_csv(source: str) -> dict:
    with csv_records(csv_stream(source)) as (columns, records):
        rows = [[shorten(value) for value in values] for _, values in islice(records, 8)]
    if not rows:
        raise DataError("Upload a CSV with at least one stock record.")
    candidates = {role: [col for col in columns if normalize_header(col) in aliases] for role, aliases in FIELDS.items()}
    return {"columns": columns, "rows": rows, "candidates": candidates,
            "mapping": {role: matches[0] for role, matches in candidates.items() if len(matches) == 1}}


def read_csv(source: str, mapping: dict[str, str], store_required: bool) -> list[dict]:
    with csv_records(csv_stream(source)) as (columns, records):
        required = {"product", "units", "store"} if store_required else {"product", "units"}
        if not required <= mapping.keys():
            raise DataError("Map Product ID and On-hand stock. Store ID is required when sales are tracked by store.")
        if set(mapping) - FIELDS.keys() or set(mapping.values()) - set(columns) or len(set(mapping.values())) != len(mapping):
            raise DataError("Map every role to a distinct column in the inventory CSV.")
        if not store_required and "store" in mapping:
            raise DataError("Leave Store ID unmapped because this sales version has no store dimension.")
        positions = {role: columns.index(column) for role, column in mapping.items()}
        output = []
        for record, values in records:
            if len(output) >= MAX_ROWS:
                raise DataError(f"An inventory snapshot can contain up to {MAX_ROWS:,} records.")
            output.append({"record": record, **{role: values[col] for role, col in positions.items()}})
        return output


def demo_rows(index: FeatureIndex) -> list[dict]:
    if len(index.series) > MAX_ROWS:
        raise DataError(f"Demo generation supports up to {MAX_ROWS:,} product-store combinations.")
    output = []
    cover_days = (.5, 6, 18, 50)
    for number, key in enumerate(sorted(index.series, key=lambda pair: (pair[0], pair[1] or ""))):
        series = index.series[key]
        recent = [series.days[day].units for day in series.ordered[-28:]]
        typical = math.fsum(recent) / len(recent)
        units = min(1e15, round(typical * cover_days[number % len(cover_days)]))
        output.append({"product": key[0], "store": key[1], "units": units})
    return output


def validate_rows(rows: list[dict], index: FeatureIndex, day: date, store_required: bool) -> dict:
    products = {product for product, _ in index.series}
    stores = {store for _, store in index.series}
    unmatched_products, unmatched_stores = set(), set()
    unmatched_pairs: set[Key] = set()
    first: dict[Key, tuple[int, dict]] = {}
    accepted = []
    issues = []
    total_issues = errors = 0

    def issue(record: int | None, code: str, message: str, severity: str = "error"):
        nonlocal total_issues, errors
        total_issues += 1
        errors += severity == "error"
        if len(issues) < 100:
            issues.append({"record": record, "code": code, "message": message, "severity": severity})

    def quantity(value, record, label, optional=False):
        raw = str(value).strip() if value is not None else ""
        if not raw:
            if not optional:
                issue(record, "missing_quantity", f"{label} is required.")
            return None
        result = parse_number("inventory", label, raw, record, Issues())
        if result is None or (optional and (result > ORDER_LIMIT or not result.is_integer())):
            issue(record, "invalid_quantity", f"{label} must be a finite nonnegative " +
                  (f"whole number up to {ORDER_LIMIT:,}." if optional else "number."))
            return None
        return int(result) if optional else result

    for offset, raw in enumerate(rows, start=1):
        record = raw.get("record", offset)
        product, store = raw.get("product"), raw.get("store") or None
        before = errors
        if not product or not product.strip() or (store_required and (store is None or not store.strip())):
            issue(record, "missing_identifier", "Product ID and the sales dataset’s store ID are required.")
        if not store_required and store is not None:
            issue(record, "unexpected_store", "This sales version has no store dimension. Leave the store blank.")
        units = quantity(raw.get("units"), record, "On-hand stock")
        inbound = quantity(raw.get("inbound"), record, "Inbound quantity", optional=True)
        source_date = (raw.get("date") or "").strip()
        if source_date and source_date != day.isoformat():
            issue(record, "snapshot_date", "Use YYYY-MM-DD and one date per snapshot. Set the snapshot date to match the CSV.")
        arrival = (raw.get("arrival") or "").strip() or None
        if arrival:
            try:
                parsed = date.fromisoformat(arrival)
                if parsed.isoformat() != arrival or parsed <= day or not inbound:
                    raise ValueError
            except ValueError:
                issue(record, "arrival_date", "Arrival must be a YYYY-MM-DD date after the snapshot and have positive inbound units.")
        elif inbound:
            issue(record, "undated_inbound", "Inbound has no arrival date. It will be shown but excluded from orders.", "warning")

        key = (product, store)
        candidate = {"product": product, "store": store, "units": units, "inbound": inbound, "arrival": arrival}
        if key in first and product:
            first_record, earlier = first[key]
            code = "duplicate" if earlier == candidate else "conflicting"
            issue(record, code, f"A {code} product-store record already appears at row {first_record}.")
        elif product:
            first[key] = (record, candidate)
        if errors != before:
            continue
        if key not in index.series:
            unmatched_pairs.add(key)
            if product not in products:
                unmatched_products.add(product)
            if store not in stores and store is not None:
                unmatched_stores.add(store)
            issue(record, "unmatched_series", "This exact product-store pair is absent from active sales and will be excluded.", "warning")
        else:
            accepted.append(candidate)
    if not accepted:
        issue(None, "no_matches", "At least one valid product-store combination must match the active sales dataset.")
    return {"rows": accepted, "report": {"total": len(rows), "matched": len(accepted), "errors": errors,
            "warnings": total_issues - errors, "issues": issues, "unmatched_products": sorted(unmatched_products),
            "unmatched_stores": sorted(unmatched_stores), "unmatched_pairs": len(unmatched_pairs)}}


def active_snapshot(engine, version: int, *, reader: Session | None = None) -> InventorySnapshot | None:
    with (Session(engine) if reader is None else nullcontext(reader)) as session:
        return session.scalar(select(InventorySnapshot).join(
            ActiveInventory, ActiveInventory.snapshot_id == InventorySnapshot.id,
        ).where(ActiveInventory.dataset_version == version, InventorySnapshot.dataset_version == version))


def snapshot_summary(snapshot: InventorySnapshot) -> dict:
    return {"id": snapshot.id, "dataset_version": snapshot.dataset_version, "source": snapshot.source,
            "snapshot_date": snapshot.snapshot_date, "created_at": timestamp(snapshot.created_at),
            "matched": snapshot.payload["report"]["matched"], "errors": snapshot.payload["report"]["errors"],
            "warnings": snapshot.payload["report"]["warnings"]}
