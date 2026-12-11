"""Append daily sales without guessing the identity of transaction-grain rows."""
import csv
from datetime import date
from hashlib import sha256

from .csv_data import MAX_CELLS, MAX_ROWS, DataError, check_mapping
from .integration_adapters import CSV
from .profiling import Issues, parse_number
from .replenishment_export import encoded


def stage_incremental(base, destination, incoming, mapping, max_bytes):
    """Write a new complete version. Return added and exact replay counts."""
    keys = {}
    added = replayed = count = 0
    with CSV.open(base) as (header, history), CSV.open(incoming) as (incoming_header, batch):
        if set(header) != set(incoming_header):
            raise DataError("Use the same column names as the active sales version. Column order can differ.")
        check_mapping(mapping, header)
        positions = {field: header.index(column) for field, column in mapping.items()}
        order = [incoming_header.index(column) for column in header]
        limit = min(MAX_ROWS, MAX_CELLS // len(header))

        def identity(values, record, source):
            date_text = values[positions["date"]].strip()
            try:
                day = date.fromisoformat(date_text)
                if day.isoformat() != date_text:
                    raise ValueError
            except ValueError as error:
                raise DataError(f"{source} record {record}: use a valid YYYY-MM-DD date.") from error
            product = values[positions["product_id"]]
            store = values[positions["store_id"]] if "store_id" in positions else None
            if not product.strip() or (store is not None and not store.strip()):
                raise DataError(f"{source} record {record}: exact product and mapped store IDs are required.")
            if parse_number("units_sold", mapping["units_sold"], values[positions["units_sold"]], record, Issues()) is None:
                raise DataError(f"{source} record {record}: units sold must be a finite nonnegative number.")
            return day, product, store

        with destination.open("x", encoding="utf-8", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(header)
            for record, values in history:
                key = identity(values, record, "Base")
                if key in keys:
                    raise DataError(f"Base record {record}: daily product-store identity is not unique. Upload a reconciled daily file.")
                keys[key] = sha256(encoded(values)).digest()
                writer.writerow(values)
                count += 1
            for record, values in batch:
                values = [values[index] for index in order]
                key = identity(values, record, "Increment")
                fingerprint = sha256(encoded(values)).digest()
                if key in keys:
                    if keys[key] != fingerprint:
                        raise DataError(f"Increment record {record}: conflicting data for an existing daily product-store key. "
                                        "Review the correction before uploading a replacement file.")
                    replayed += 1
                    continue
                count += 1
                if count > limit:
                    raise DataError(f"The merged dataset would exceed {limit:,} records.")
                keys[key] = fingerprint
                writer.writerow(values)
                added += 1
                if stream.tell() > max_bytes:
                    raise DataError("The merged CSV exceeds the workspace upload size limit.")
        if not added and not replayed:
            raise DataError("The incremental CSV contains no data records.")
    if destination.stat().st_size > max_bytes:
        raise DataError("The merged CSV exceeds the workspace upload size limit.")
    return added, replayed
