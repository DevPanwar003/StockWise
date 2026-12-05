"""Read-only inventory trace for operators with access to the API host."""
import argparse
import json
import math
from collections import Counter

from .artifact_paths import open_artifact, uuid_path
from .config import Settings
from .csv_data import csv_records, preview
from .db import database_engine
from .demand_api import get_active
from .supply import supply_context


def inspect_inventory(settings: Settings, *, show_samples: bool = False) -> dict:
    engine = database_engine(settings.database_url)
    try:
        dataset = get_active(engine)
        if dataset is None:
            return {"active_dataset": None}
        mapping = dataset.mapping or {}
        column = mapping.get("inventory")
        source = settings.storage / "raw" / f"{dataset.id}.csv"
        processed = settings.storage / "processed"
        candidates = preview(source).get("inventory_candidates", [])
        raw_nonblank = 0
        with csv_records(source) as (columns, rows):
            if column in columns:
                position = columns.index(column)
                raw_nonblank = sum(bool(values[position].strip()) for _, values in rows)

        normalized_types: Counter[str] = Counter()
        valid = normalized_rows = canonical_keys = 0
        samples: list[int | float] = []
        with open_artifact(uuid_path(processed, dataset.report_id, ".jsonl"), encoding="utf-8") as stream:
            for line in stream:
                row = json.loads(line)
                normalized_rows += 1
                canonical_keys += "inventory" in row
                value = row.get("inventory")
                if value is None:
                    continue
                normalized_types[type(value).__name__] += 1
                if type(value) in (int, float) and math.isfinite(value) and value >= 0:
                    valid += 1
                    if show_samples and len(samples) < 5:
                        samples.append(value)

        ctx = supply_context(dataset, processed, inventory_engine=engine)
        keys = ctx.keys("")
        observed = sum(ctx.stock(key, False)["provenance"] == "observed" for key in keys)
        return {
            "active_dataset_id": dataset.id, "version": dataset.version, "report_id": dataset.report_id,
            "source_columns": columns, "mapped_inventory_column": column, "mapping_persisted": bool(column),
            "mapped_column_present_in_source": column in columns, "inventory_header_candidates": candidates,
            "mapped_header_confidence": next((item["confidence"] for item in candidates if item["column"] == column), None),
            "raw_inventory_dtype": "CSV text" if column in columns else None, "raw_inventory_nonblank": raw_nonblank,
            "normalized_rows": normalized_rows, "canonical_inventory_keys": canonical_keys,
            "normalized_inventory_dtypes": dict(normalized_types), "normalized_inventory_nonnull": sum(normalized_types.values()),
            "normalized_inventory_valid": valid, "sample_valid_stock": samples if show_samples else "redacted",
            "assessment_date": ctx.metadata()["as_of"], "series_total": len(keys),
            "series_with_stock_snapshots": len(ctx.inventory.snapshots), "series_with_observed_stock": observed,
            "active_inventory_snapshot": ctx.metadata()["inventory_snapshot"],
            "series_with_effective_stock_snapshots": ctx.metadata()["inventory_series_with_snapshots"],
        }
    finally:
        engine.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--show-samples", action="store_true", help="Include up to five valid counts without identifiers.")
    args = parser.parse_args()
    print(json.dumps(inspect_inventory(Settings.from_environment(), show_samples=args.show_samples), indent=2))
