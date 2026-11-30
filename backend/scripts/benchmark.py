"""Isolated synthetic loading, analytics, training, and SQLite query benchmark."""
import argparse
import csv
from contextlib import closing
import json
import os
import sqlite3
import sys
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

from alembic import command
from alembic.config import Config

from stockwise.csv_data import preview
from stockwise.demand import ReportRequest, analyze, index_sales
from stockwise.features import build_index
from stockwise.forecasting import train
from stockwise.profiling import profile


def peak_mib():
    if sys.platform == "win32":
        import ctypes as c
        from ctypes import wintypes as w

        class ProcessMemory(c.Structure):
            _fields_ = [("cb", w.DWORD), ("page_faults", w.DWORD)] + [
                (name, c.c_size_t) for name in ("peak", "working", "peak_paged", "paged",
                                                "peak_nonpaged", "nonpaged", "pagefile", "peak_pagefile")
            ]

        get_process = c.windll.kernel32.GetCurrentProcess
        get_process.restype = w.HANDLE
        get_memory = c.windll.psapi.GetProcessMemoryInfo
        get_memory.argtypes = [w.HANDLE, c.POINTER(ProcessMemory), w.DWORD]
        counters = ProcessMemory()
        counters.cb = c.sizeof(counters)
        return counters.peak / 2**20 if get_memory(get_process(), c.byref(counters), counters.cb) else None
    import resource
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return peak / (2**20 if sys.platform == "darwin" else 1024)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--series", type=int, default=250)
    parser.add_argument("--days", type=int, default=400)
    args = parser.parse_args()
    if args.series < 1 or args.days < 100 or args.series * args.days > 200_000:
        parser.error("Use at least 100 days and no more than 200,000 records.")
    timing = {}

    def timed(label, function):
        start = perf_counter()
        result = function()
        timing[label] = round(perf_counter() - start, 3)
        return result

    with TemporaryDirectory(prefix="stockwise-benchmark-") as directory:
        root = Path(directory)
        source = root / "synthetic.csv"
        normalized = root / "normalized.jsonl"
        with source.open("w", newline="", encoding="utf-8") as stream:
            writer = csv.writer(stream)
            writer.writerow(["date", "sku", "store", "units_sold", "inventory", "price"])
            for day in range(args.days):
                when = date(2024, 1, 1) + timedelta(days=day)
                for sku in range(args.series):
                    writer.writerow([when, f"P{sku:04d}", "North", 10 + sku % 7 + day % 7 + day // 60, 90, 6.5])
        mapping = timed("preview_seconds", lambda: preview(source))["suggested_mapping"]
        report = timed("normalize_and_profile_seconds", lambda: profile(source, normalized, mapping))
        index = timed("cold_sales_index_seconds", lambda: index_sales(normalized))
        overview = timed("unfiltered_demand_report_seconds", lambda: analyze(index, ReportRequest()))
        feature_index = timed("daily_feature_index_seconds", lambda: build_index(index))
        training = timed("training_seconds", lambda: train(
            feature_index, ("P0000", "North"), 42, None, lambda *_: "benchmark",
            lambda key, step, error: print(f"{key}/{step}: {type(error).__name__}", file=sys.stderr),
        ))
        assert overview["summary"]["records"] == report["row_count"] == args.series * args.days

        database = root / "benchmark.db"
        os.environ["STOCKWISE_STORAGE"] = str(root)
        os.environ["STOCKWISE_DATABASE_URL"] = f"sqlite:///{database.as_posix()}"
        os.environ.pop("STOCKWISE_DB_HOST", None)
        command.upgrade(Config("alembic.ini"), "head")
        with closing(sqlite3.connect(database)) as db:
            query = """EXPLAIN QUERY PLAN SELECT id FROM model_runs
                WHERE dataset_version=1 AND status='completed' AND product='P0000' AND store='North'
                ORDER BY finished_at DESC LIMIT 20"""
            plan = [row[-1] for row in db.execute(query)]

        print(json.dumps({
            "records": report["row_count"], "csv_bytes": source.stat().st_size,
            "training_observed_days": args.days, "models": {row["model"]: row["status"] for row in training["models"]},
            "process_peak_working_set_mib": round(peak_mib(), 1) if peak_mib() is not None else None,
            "sqlite_model_lookup_plan": plan, **timing,
        }, indent=2))


if __name__ == "__main__":
    main()


