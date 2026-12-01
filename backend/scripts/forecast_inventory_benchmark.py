"""Offline benchmark. No app, database, model artifacts or network calls."""
import argparse
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from hashlib import file_digest
from io import BytesIO
import json
import math
from pathlib import Path
from statistics import fmean
from time import perf_counter
from xml.etree.ElementTree import iterparse
from zipfile import ZipFile

import numpy as np

from stockwise.backtesting import HORIZONS, MAX_HOLDOUT_WINDOWS, backtest, mase_scale, origins, scores
from stockwise.demand import Sale, SalesIndex
from stockwise.features import build_index
from stockwise.forecast_monitoring import LEVELS, MIN_WINDOWS, apply_daily_intervals, demand_drift, replay_calibration
from stockwise.forecast_studio import project
from stockwise.forecasting import MAX_TRAINING_HISTORY, MODELS, Split, eligibility, feature_matrix, fit, split_dates
from stockwise.inventory_timeline import simulate_inventory, valid_units
from stockwise.replenishment import finalize, product_policy

SEED = 61003
HISTORY = 1500
STRIDE = max(HORIZONS)
FOLDS = 2
LEAD = 3
UNIT_CENTS = 200
BUDGET_CENTS = 14400
TIE_ABS_MAE = 1e-9
PATTERNS = ("stable", "trending", "seasonal", "intermittent", "declining", "noisy", "drifting")
KEY = ("benchmark-item", "benchmark-scope")
XML = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"


@dataclass(frozen=True)
class Case:
    name: str
    start: date
    values: tuple
    shift: bool = False


def synthetic_cases():
    size = HISTORY + FOLDS * STRIDE
    time = np.arange(size)
    for pattern in PATTERNS:
        # Common random numbers make stable and drifting a paired experiment.
        rng = np.random.default_rng(SEED if pattern == "drifting" else SEED + PATTERNS.index(pattern))
        noise = rng.normal(0, 3, size)
        if pattern == "intermittent":
            units = rng.binomial(1, .18, size) * rng.poisson(15, size)
        else:
            mean = {
                "stable": 20, "trending": 12 + .012 * time, "seasonal": 20 + 12 * np.sin(2 * np.pi * time / 7),
                "declining": 40 - .018 * time, "noisy": 20 + 3 * noise,
                "drifting": 20 + 22 * (time >= HISTORY),
            }[pattern]
            units = np.maximum(0, np.rint(mean + noise))
        yield Case(pattern, date(2014, 1, 1), tuple(map(float, units)), pattern == "drifting")


def uci_cases(path):
    """Read the official Online Retail XLSX archive without an Excel dependency."""
    with ZipFile(path) as archive:
        books = [entry for entry in archive.infolist() if entry.filename.lower().endswith(".xlsx")]
        if len(books) != 1 or books[0].file_size > 32_000_000:
            raise ValueError("Expected one bounded workbook in the official UCI archive.")
        workbook_bytes = archive.read(books[0])
    with ZipFile(BytesIO(workbook_bytes)) as book:
        with book.open("xl/sharedStrings.xml") as source:
            strings = ["".join(node.itertext()) for event, node in iterparse(source)
                       if node.tag == XML + "si"]
        by_sku = defaultdict(Counter)
        epoch = date(1899, 12, 30)
        first, last = date.max, date.min
        with book.open("xl/worksheets/sheet1.xml") as source:
            for event, row in iterparse(source, events=("start", "end")):
                if event == "start" and row.tag == XML + "sheetData":
                    container = row
                if event != "end" or row.tag != XML + "row":
                    continue
                index = int(row.attrib["r"])
                if index > 600_001:
                    raise ValueError("Public workbook exceeds the benchmark row limit.")
                cells = {}
                for cell in row:
                    column = cell.attrib.get("r", "").rstrip("0123456789")
                    if column in ("A", "B", "D", "E", "H") and (value := cell.findtext(XML + "v")) is not None:
                        cells[column] = strings[int(value)] if cell.get("t") == "s" else value
                container.remove(row)
                if index == 1 or not {"A", "B", "D", "E", "H"} <= cells.keys() or cells["H"] != "United Kingdom":
                    continue
                day = epoch + timedelta(days=int(float(cells["E"])))
                first, last = min(first, day), max(last, day)
                if cells["A"].startswith("C") or float(cells["D"]) <= 0 or not cells["B"].rstrip("ABCDEFGHIJKLMNOPQRSTUVWXYZ").isdigit():
                    continue
                by_sku[cells["B"]][day] += float(cells["D"])
    first += timedelta(days=1)
    last -= timedelta(days=1)
    cutoff = last - timedelta(days=FOLDS * STRIDE)
    ranked = [(math.fsum(units for day, units in counts.items() if first <= day <= cutoff), sku)
              for sku, counts in by_sku.items()]
    for total, sku in sorted(ranked, key=lambda row: (-row[0], row[1]))[:2]:
        if total > 0:
            yield Case("uci-uk-" + sku, first,
                       tuple(by_sku[sku][first + timedelta(days=i)] for i in range((last - first).days + 1)))


def inputs(start, values, *, history_limit=MAX_TRAINING_HISTORY):
    rows = tuple(Sale(i + 2, start + timedelta(days=i), KEY[0], value, KEY[1], None, None)
                 for i, value in enumerate(values) if value is not None)
    index = build_index(SalesIndex(rows, tuple(row.day for row in rows), 0))
    days = index.series[KEY].ordered[-history_limit:]
    actual = np.array([index.series[KEY].days[day].units for day in days], dtype=float)
    return index, days, feature_matrix(index, KEY, days, None), actual


def prepare(start, history, failures):
    index, days, x, actual = inputs(start, history)
    split = split_dates(days)
    frozen = {}
    for horizon in HORIZONS:
        def log(model, stage, error):
            failures.append({"model": model, "stage": stage, "horizon": horizon, "error": type(error).__name__})

        report = backtest(index, KEY, days, x, actual, split, horizon, SEED, None, log, reliable=False)
        selection = report["auto"]
        chosen = {selection["model"], "naive", "seasonal_naive"}
        calibration = replay_calibration(index, KEY, days, x, actual, split, horizon,
                                         [model for model in MODELS if model.key in chosen], SEED, None, log)
        eligible = origins(days, days[split.validation_end], days[-1] - MAX_HOLDOUT_WINDOWS * horizon, horizon,
                           MAX_TRAINING_HISTORY)
        frozen[horizon] = {"selection": selection, "calibration": calibration, "candidate_windows": len(eligible)}
    return frozen


def inventory(stock, forecasts, observed):
    policy = product_policy({"units": stock}, forecasts, [], LEAD, len(forecasts) - LEAD, .95,
                            {"safety_stock": 0, "pack_size": 6, "minimum_order": 12, "max_order": 120},
                            {"cents": UNIT_CENTS, "source": "configured"})
    finalize([policy], BUDGET_CENTS)
    order = policy["planned_units"]
    if order is None:
        raise RuntimeError("Inventory policy did not return a purchasing decision.")
    realized = simulate_inventory(stock, observed, order_day=LEAD + 1, order=order)
    if len(realized) != len(observed):
        raise RuntimeError("Inventory replay received incomplete actuals.")
    return {"shortage": math.fsum(day.unmet for day in realized), "demand": math.fsum(observed),
            "ending_units": realized[-1].ending, "purchase_cents": order * UNIT_CENTS}


def interval_summary(windows, level):
    bounds = [(value, point["intervals"].get(level)) for actual, points, _ in windows
              for value, point in zip(actual, points)]
    totals = [(math.fsum(actual), result["cumulative"].get(level)) for actual, _, result in windows]

    def score(pairs):
        available = [(value, bound) for value, bound in pairs if bound is not None]
        return {
            "coverage": fmean(b["lower"] <= value <= b["upper"] for value, b in available) if available else None,
            "width": fmean(b["upper"] - b["lower"] for _, b in available) if available else None,
            "available": len(available), "attempted": len(pairs),
        }

    return {"daily": score(bounds), "cumulative": score(totals)}


def monitoring(start, values, split, shifted):
    first = start.toordinal()
    checks = [demand_drift(tuple(first + i for i in range(max(0, end - 56), end)),
                           values[max(0, end - 56):end], first + end - 1)
              for end in range(split - 79, len(values) + 1)]
    output = {}
    for signal in ("demand", "intermittency"):
        statuses = [check[signal]["status"] for check in checks]
        controls = statuses[:80] if shifted else statuses
        output[signal] = {"false_alert_checks": controls.count("detected"), "control_checks": len(controls),
                          "delay_days": next((i for i, result in enumerate(statuses[80:], 1)
                                              if result == "detected"), None) if shifted else None}
    return output


def evaluate(case, prepared, boundary, models=MODELS):
    forecasts = defaultdict(dict)
    statuses = defaultdict(dict)
    initial_stocks = {}
    for step in range(FOLDS):
        end = boundary + step * STRIDE
        # No evaluation actuals are included in the index at this forecast origin.
        index, days, x, y = inputs(case.start, case.values[:end])
        cutoff = case.start.toordinal() + end - 1
        scale = mase_scale(days, y)
        initial_stocks[step] = math.ceil(3 * fmean(y))
        for model in models:
            issue = eligibility(model, days, Split(len(days), len(days)), x, y)
            if issue:
                statuses[model.key][step] = issue
                continue
            try:
                points = project(index, KEY, cutoff, STRIDE, fit(model, x, y, SEED), None, [],
                                 include_intervals=False)["points"]
            except (ValueError, ArithmeticError, RuntimeError) as error:
                statuses[model.key][step] = f"Forecast failed ({type(error).__name__}): {error}"
                continue
            if not all(valid_units(point["forecast"]) for point in points):
                statuses[model.key][step] = "Incomplete or invalid forecast."
                continue
            forecasts[model.key][step] = (points, scale)

    output = {}
    for horizon, evidence in prepared.items():
        rows = {}
        candidates = {model.key: model.key for model in models}
        candidates["auto"] = evidence["selection"]["model"]
        if "previous" in evidence:
            candidates["previous_auto"] = evidence["previous"]["model"]
        target = [case.values[boundary + step * STRIDE:boundary + step * STRIDE + horizon] for step in range(FOLDS)]
        for label, selected in candidates.items():
            if len(forecasts.get(selected, {})) != FOLDS or any(
                len(group) != horizon or not all(valid_units(value) for value in group) for group in target
            ):
                rows[label] = {"model": selected, "unavailable": statuses.get(selected) or "No complete paired windows."}
                continue
            metrics_windows, interval_windows, buys = [], [], []
            cal = evidence["calibration"].get(selected)
            for step, actual in enumerate(target):
                points, scale = forecasts[selected][step]
                points = [point.copy() for point in points[:horizon]]
                predicted = [point["forecast"] for point in points]
                metrics_windows.append((actual, predicted, scale))
                interval_windows.append((actual, points, apply_daily_intervals(points, cal)))
                buys.append(inventory(initial_stocks[step], predicted, actual))
            buy = {field: sum(order[field] for order in buys) for field in buys[0]}
            buy["fill_rate"] = 1 - buy["shortage"] / buy["demand"] if buy["demand"] else None
            rows[label] = {"model": selected, "metrics": scores(metrics_windows), "inventory": buy,
                           "calibration_windows": len(cal["paths"]) if cal else 0,
                           "intervals": {str(level): interval_summary(interval_windows, str(level))
                                         for level in LEVELS} if label in ("auto", "naive", "seasonal_naive") else None}
        output[horizon] = {"selection": evidence["selection"], "rows": rows,
                           "calibration_candidate_windows": evidence["candidate_windows"]}
    return output


def compare(cases):
    output = {}
    for baseline in ("naive", "seasonal_naive"):
        counts = Counter(dict.fromkeys(("win", "tie", "loss", "unavailable"), 0))
        for case in cases:
            for result in case["horizons"].values():
                auto, other = result["rows"]["auto"], result["rows"][baseline]
                if "metrics" not in auto or "metrics" not in other:
                    counts["unavailable"] += 1
                    continue
                difference = auto["metrics"]["mae"] - other["metrics"]["mae"]
                counts["tie" if abs(difference) <= TIE_ABS_MAE else "win" if difference < 0 else "loss"] += 1
        output[baseline] = dict(counts)
    return output


def run(archive=None):
    started = perf_counter()
    cases = []
    datasets = list(synthetic_cases()) + (list(uci_cases(archive)) if archive else [])
    prepared_cases = {}
    for case in datasets:
        case_start = perf_counter()
        boundary = len(case.values) - FOLDS * STRIDE
        history = (case.start, case.values[:boundary])
        if history not in prepared_cases:
            failures = []
            prepared_cases[history] = (prepare(*history, failures), failures)
        frozen, failures = prepared_cases[history]
        horizons = evaluate(case, frozen, boundary)
        signals = monitoring(case.start, case.values, boundary, case.shift)
        if case.name.startswith("uci-"):
            for signal in signals.values():
                signal["unlabeled_alert_checks"] = signal.pop("false_alert_checks")
                signal["unlabeled_checks"] = signal.pop("control_checks")
        cases.append({"name": case.name, "training_days": boundary,
                      "holdout_start": (case.start + timedelta(days=boundary)).isoformat(),
                      "horizons": horizons, "drift": signals,
                      "logged_failures": failures, "seconds": perf_counter() - case_start})
    fingerprint = None
    if archive:
        with archive.open("rb") as source:
            fingerprint = file_digest(source, "sha256").hexdigest()
    max_30 = MAX_TRAINING_HISTORY // 5 // 30 - MAX_HOLDOUT_WINDOWS
    return {"seed": SEED, "external_origins_per_horizon": FOLDS, "uci_sha256": fingerprint,
            "30_day_calibration": {"maximum_windows": max_30, "required_95": MIN_WINDOWS[95]},
            "cases": cases, "paired_mae": compare(cases), "seconds": perf_counter() - started}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--public-archive", type=Path, help="Official UCI Online Retail archive; kept outside Git.")
    parser.add_argument("--output", required=True, type=Path, help="Path for the JSON report, preferably outside Git.")
    args = parser.parse_args()
    report = run(args.public_archive)
    args.output.write_text(json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    print(json.dumps({"cases": len(report["cases"]), "seconds": round(report["seconds"], 2),
                      "paired_mae": report["paired_mae"]}))
