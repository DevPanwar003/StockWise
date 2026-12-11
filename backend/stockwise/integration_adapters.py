"""Local integration adapter contract and bounded UTF-8 worksheet adapter."""
from collections.abc import Iterator
from contextlib import AbstractContextManager
from io import StringIO
from pathlib import Path
from typing import Protocol

from .csv_data import csv_records

Records = tuple[list[str], Iterator[tuple[int, list[str]]]]


class IntegrationAdapter(Protocol):
    """Decode source records. Validation, reconciliation and writes belong to StockWise."""

    def open(self, source: str | Path) -> AbstractContextManager[Records]: ...


class CsvAdapter:
    def open(self, source: str | Path) -> AbstractContextManager[Records]:
        return csv_records(source if isinstance(source, Path) else StringIO(source.removeprefix("\ufeff"), newline=""))


CSV: IntegrationAdapter = CsvAdapter()
