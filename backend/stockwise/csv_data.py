import csv
import re
from collections.abc import Iterator
from contextlib import contextmanager
from itertools import islice
from io import StringIO
from pathlib import Path
from typing import TextIO

from .artifact_paths import open_artifact

MAX_ROWS = 250_000
MAX_COLUMNS = 80
MAX_CELLS = 2_000_000
MAX_CELL_CHARS = 4096
MAX_RECORD_CHARS = MAX_COLUMNS * (2 * MAX_CELL_CHARS + 4)
PREVIEW_ROWS = 8
PREVIEW_CHARS = 160
REQUIRED = ("date", "product_id", "units_sold")
ALIASES = {
    "date": ("date", "sales_date", "sale_date", "transaction_date", "order_date", "day"),
    "product_id": ("product_id", "product", "sku", "sku_id", "item_id", "item_code", "product_code"),
    "units_sold": ("units_sold", "sales_units", "units", "quantity", "qty", "sales_qty", "demand"),
    "store_id": ("store_id", "store", "location_id", "store_code", "branch_id"),
    "discount": ("discount", "discount_rate", "discount_fraction"),
    "price": ("price", "unit_price", "retail_price", "selling_price"),
    "promotion": ("promotion", "promo", "is_promotion", "promo_flag", "is_promo", "on_promotion"),
    "inventory": ("inventory", "stock", "stock_on_hand", "inventory_level", "on_hand", "inventory_quantity",
                  "on_hand_stock", "stock_quantity", "available_stock", "current_stock", "units_in_stock",
                  "closing_stock", "ending_inventory"),
    "category": ("category", "product_category", "department"),
}


class DataError(ValueError):
    """Upload or mapping problem that can be corrected by the user."""


def shorten(value: str) -> str:
    return value if len(value) <= PREVIEW_CHARS else value[:PREVIEW_CHARS] + "…"



class BoundedRecords:
    """Cap the decoded characters csv.reader can consume for one logical record."""

    def __init__(self, source: TextIO):
        self.source = source
        self.remaining = MAX_RECORD_CHARS
        self.reader = csv.reader(self, strict=True)

    def __iter__(self):
        return self

    def __next__(self):
        line = self.source.readline(self.remaining + 1)
        if not line:
            raise StopIteration
        self.remaining -= len(line)
        if self.remaining < 0:
            raise DataError("A CSV record exceeds the maximum supported record length.")
        return line

    def records(self) -> Iterator[list[str]]:
        while True:
            self.remaining = MAX_RECORD_CHARS
            try:
                yield next(self.reader)
            except StopIteration:
                return


@contextmanager
def csv_records(path: Path | StringIO) -> Iterator[tuple[list[str], Iterator[tuple[int, list[str]]]]]:
    """Return the header and one-based CSV record numbers, including the header."""
    try:
        with (open_artifact(path, encoding="utf-8-sig", newline="") if isinstance(path, Path) else path) as source:
            reader = BoundedRecords(source).records()
            header = [item.strip() for item in next(reader, [])]
            if not header or any(not item for item in header):
                raise DataError("The CSV needs a header row with a name for every column.")
            if len(header) > MAX_COLUMNS:
                raise DataError(f"The CSV exceeds the {MAX_COLUMNS}-column limit.")
            if len(set(header)) != len(header):
                raise DataError("Column names must be unique after trimming surrounding spaces.")
            if any(len(item) > PREVIEW_CHARS or any(ord(char) < 32 for char in item) for item in header):
                raise DataError(f"Column names must be printable and at most {PREVIEW_CHARS} characters.")

            def rows():
                count = 0
                limit = min(MAX_ROWS, MAX_CELLS // len(header))
                for record, values in enumerate(reader, start=2):
                    if not values:  # Blank physical lines are not CSV records.
                        continue
                    count += 1
                    if count > limit:
                        raise DataError(f"This CSV exceeds the {limit:,}-record limit for {len(header)} columns.")
                    if len(values) != len(header):
                        raise DataError(f"CSV record {record} has {len(values)} fields. Expected {len(header)}.")
                    if any(len(value) > MAX_CELL_CHARS or "\0" in value for value in values):
                        raise DataError(f"CSV record {record} contains a field over {MAX_CELL_CHARS} characters or a null byte.")
                    yield record, values

            yield header, rows()
    except UnicodeDecodeError as exc:
        raise DataError("Save the file as UTF-8 CSV and try again.") from exc
    except csv.Error as exc:
        raise DataError(f"The CSV contains malformed quoting or an oversized field: {exc}.") from exc


def normalize_header(column: str) -> str:
    spaced = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", column)
    return re.sub(r"[^a-z0-9]+", "_", spaced.lower()).strip("_")


def detect_mapping(columns: list[str]) -> tuple[dict, list[dict]]:
    guesses = {}
    inventory_candidates = []
    for field, aliases in ALIASES.items():
        matches = []
        for column in columns:
            normalized = normalize_header(column)
            if normalized in aliases:
                matches.append(column)
            if field == "inventory" and (normalized in aliases or normalized in {"balance", "quantity_on_hand", "inventory_balance"}):
                score = 1.0 if normalized in aliases else .65
                inventory_candidates.append({"column": column, "confidence": score})
        if len(matches) == 1:
            guesses[field] = matches[0]
    return guesses, inventory_candidates


def preview(path: Path) -> dict:
    with csv_records(path) as (columns, records):
        rows = [
            {"record": record, "values": [shorten(v) for v in values]}
            for record, values in islice(records, PREVIEW_ROWS)
        ]
        if not rows:
            raise DataError("The CSV has a header but no data records.")
    guesses, inventory_candidates = detect_mapping(columns)
    return {"columns": columns, "rows": rows, "suggested_mapping": guesses,
            "inventory_candidates": inventory_candidates}


def check_mapping(mapping: dict[str, str], columns: list[str]) -> None:
    missing = [key for key in REQUIRED if key not in mapping]
    if missing:
        raise DataError("Map these required fields: " + ", ".join(missing) + ".")
    if any(key not in ALIASES or column not in columns for key, column in mapping.items()):
        raise DataError("Each mapped field must reference a column in this CSV.")
    if len(set(mapping.values())) != len(mapping):
        raise DataError("Use each source column for only one field.")
