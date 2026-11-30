import hashlib
import json
import math
import re
import unicodedata
from bisect import bisect_right
from collections import Counter
from datetime import date, timedelta
from pathlib import Path

from .csv_data import REQUIRED, DataError, check_mapping, csv_records, shorten

NUMERIC = {"units_sold", "price", "inventory", "discount"}
TRUE_VALUES = {"1", "true", "yes", "y"}
FALSE_VALUES = {"0", "false", "no", "n"}
TOP_LIMIT = 5_000
EXAMPLE_LIMIT = 5


class Issues:
    def __init__(self):
        self.groups: dict[tuple[str, str | None], dict] = {}

    def add(self, code: str, column: str | None, severity: str, record: int | None,
            value: str, detail: str, count: int = 1) -> None:
        group = self.groups.setdefault((code, column), {
            "code": code, "column": column, "severity": severity, "count": 0, "examples": [],
        })
        group["count"] += count
        if len(group["examples"]) < EXAMPLE_LIMIT:
            group["examples"].append({"record": record, "value": shorten(value), "detail": detail})


def quantile(sorted_values: list[float], percentile: float) -> float:
    index = (len(sorted_values) - 1) * percentile
    lower = math.floor(index)
    upper = math.ceil(index)
    return sorted_values[lower] + (sorted_values[upper] - sorted_values[lower]) * (index - lower)


def number_profile(points: list[tuple[float, int]], issues: Issues, column: str) -> list[dict]:
    if not points:
        return []
    values = sorted(value for value, _ in points)
    minimum, maximum = values[0], values[-1]
    if len(values) >= 8:
        q1, q3 = quantile(values, .25), quantile(values, .75)
        spread = q3 - q1
        lower, upper = q1 - 1.5 * spread, q3 + 1.5 * spread
        for value, record in points:
            if value < lower or value > upper:
                issues.add("outlier", column, "warning", record, str(value),
                           "Outside the 1.5× IQR fences. Review unusual values in context.")
    if minimum == maximum:
        return [{"label": str(minimum), "count": len(values)}]
    width = (maximum - minimum) / 5
    edges = [minimum + width * index for index in range(1, 5)]
    bounds = [minimum, *edges, maximum]
    counts = [0] * 5
    for value in values:
        counts[bisect_right(edges, value)] += 1
    return [
        {"label": f"{bounds[i]:.6g} to {bounds[i + 1]:.6g}", "count": count}
        for i, count in enumerate(counts)
    ]


def profile(source: Path, destination: Path, mapping: dict[str, str]) -> dict:
    issues = Issues()
    seen: dict[bytes, int] = {}
    dates: set[date] = set()
    months: Counter[str] = Counter()
    identifiers: dict[str, dict[str, str]] = {"product_id": {}, "store_id": {}}
    identifier_values: dict[str, set[str]] = {field: set() for field in identifiers}
    duplicate_count = row_count = usable_rows = 0
    stock_by_day: dict[tuple[str, str, str | None], float] = {}

    with csv_records(source) as (columns, rows), destination.open("x", encoding="utf-8", newline="\n") as output:
        check_mapping(mapping, columns)
        numeric: dict[str, list[tuple[float, int]]] = {
            column: [] for field, column in mapping.items() if field in NUMERIC
        }
        categorical: dict[str, Counter[str]] = {
            name: Counter() for name in columns if name not in numeric and name != mapping["date"]
        }
        truncated: set[str] = set()
        missing: Counter[str] = Counter()
        field_by_column = {column: field for field, column in mapping.items()}

        for record, values in rows:
            row_count += 1
            digest = hashlib.sha256(json.dumps(values, ensure_ascii=False).encode()).digest()
            if digest in seen:
                duplicate_count += 1
                issues.add("duplicate", None, "warning", record, "", f"Same fields as CSV record {seen[digest]}.")
            else:
                seen[digest] = record
            normalized = {}
            for column, raw in zip(columns, values):
                value = raw.strip()
                field = field_by_column.get(column)
                if not value:
                    missing[column] += 1
                    issues.add("missing", column, "error" if field in REQUIRED else "warning",
                               record, "", "This field is blank or contains only whitespace.")
                    if field:
                        normalized[field] = None
                    continue
                if column in categorical:
                    counter = categorical[column]
                    if value in counter or len(counter) < TOP_LIMIT:
                        counter[value] += 1
                    else:
                        truncated.add(column)
                if not field:
                    continue
                normalized[field] = value
                if field == "date":
                    try:
                        if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
                            raise ValueError("Date must be YYYY-MM-DD.")
                        day = date.fromisoformat(value)
                    except ValueError:
                        normalized[field] = None
                        issues.add("invalid_date", column, "error", record, raw, "Use a valid date in YYYY-MM-DD format.")
                    else:
                        dates.add(day)
                        months[value[:7]] += 1
                elif field in NUMERIC:
                    normalized[field] = parse_number(field, column, raw, record, issues)
                    if normalized[field] is not None:
                        numeric[column].append((normalized[field], record))
                elif field in identifiers:
                    canonical = unicodedata.normalize("NFKC", value).casefold()
                    first = identifiers[field].setdefault(canonical, value)
                    identifier_values[field].add(raw)
                    normalized[field] = raw
                    if first != value or raw != value:
                        issues.add("identifier_variant", column, "warning", record, raw,
                                   f"Check formatting or case against {shorten(first)!r}. IDs are preserved.")
                elif field == "promotion":
                    flag = value.casefold()
                    normalized[field] = flag in TRUE_VALUES if flag in TRUE_VALUES | FALSE_VALUES else None
                    if normalized[field] is None:
                        issues.add("invalid_promotion", column, "warning", record, raw, "Use 0/1, yes/no, or true/false.")
            if all(normalized[field] is not None for field in REQUIRED):
                usable_rows += 1
            if normalized.get("inventory") is not None and normalized["date"] and normalized["product_id"]:
                key = (normalized["date"], normalized["product_id"], normalized.get("store_id"))
                amount = normalized["inventory"]
                first = stock_by_day.setdefault(key, amount)
                if first != amount:
                    issues.add("conflicting_inventory", mapping["inventory"], "warning", record, str(amount),
                               "Different on-hand counts for the same product, store and date. This snapshot cannot establish stock.")
            output.write(json.dumps({"record": record, **normalized}, ensure_ascii=False, allow_nan=False) + "\n")

    if row_count == 0:
        raise DataError("The CSV has no data records.")
    ordered_dates = sorted(dates)
    gap_days = 0
    for previous, current in zip(ordered_dates, ordered_dates[1:]):
        gap = (current - previous).days - 1
        if gap:
            gap_days += gap
            start, end = previous + timedelta(days=1), current - timedelta(days=1)
            issues.add("date_gap", mapping["date"], "warning", None, f"{start} to {end}",
                       f"{gap:,} calendar day(s) without any valid date records.", gap)

    distributions = []
    for column in columns:
        partial = False
        if column in numeric:
            kind = "numeric"
            values = number_profile(numeric[column], issues, column)
        elif column == mapping["date"]:
            kind = "date"
            values = [{"label": month, "count": months[month]} for month in sorted(months)[:24]]
            partial = len(months) > 24
        else:
            kind = "categorical"
            counter = categorical[column]
            values = [{"label": shorten(value), "count": count} for value, count in counter.most_common(8)]
            partial = column in truncated or len(counter) > 8
        distributions.append({"column": column, "kind": kind, "values": values, "partial": partial})

    return {
        "row_count": row_count, "column_count": len(columns), "usable_rows": usable_rows,
        "date_min": str(ordered_dates[0]) if ordered_dates else None,
        "date_max": str(ordered_dates[-1]) if ordered_dates else None,
        "products": len(identifier_values["product_id"]),
        "stores": len(identifier_values["store_id"]) if "store_id" in mapping else None,
        "missing": [{"column": column, "count": missing[column]} for column in columns],
        "duplicates": duplicate_count, "gap_days": gap_days,
        "issues": list(issues.groups.values()), "distributions": distributions,
    }


def parse_number(field: str, column: str, raw: str, record: int, issues: Issues) -> float | None:
    value = raw.strip()
    try:
        if not re.fullmatch(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?", value):
            raise ValueError("Invalid number format.")
        number = float(value)
        if not math.isfinite(number) or abs(number) > 1e15:
            raise ValueError("Invalid magnitude.")
    except ValueError:
        code = {"price": "invalid_price", "inventory": "invalid_inventory"}.get(field, "non_numeric")
        issues.add(code, column, "error" if field in REQUIRED else "warning", record, raw,
                   "Enter a finite number between −1 quadrillion and 1 quadrillion.")
        return None
    if field == "discount" and not 0 <= number <= 1:
        issues.add("invalid_discount", column, "warning", record, raw, "Discount must be a fraction from 0 through 1.")
        return None
    if number < 0:
        code = {"units_sold": "negative_sales", "price": "invalid_price", "inventory": "negative_inventory"}[field]
        issues.add(code, column, "error" if field in REQUIRED else "warning", record, raw, "This field cannot be negative.")
        return None
    return number



