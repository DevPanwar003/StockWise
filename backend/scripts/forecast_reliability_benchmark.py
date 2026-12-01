"""Run the Phase 2.5A comparison on new seeds without accessing application data."""
import argparse
import json
from datetime import date
from time import perf_counter

import numpy as np

from scripts import forecast_inventory_benchmark as bench
from stockwise.backtesting import HORIZONS, backtest
from stockwise.forecast_monitoring import (
    LONG_HORIZON_HISTORY, apply_daily_intervals, calibration_regime, replay_calibration,
)
from stockwise.forecast_studio import project
from stockwise.forecasting import MODELS, fit, split_dates

SEED = 825014
START = date(2016, 6, 1)


def compare_selection(seed, *, all_horizons=False):
    rng = np.random.default_rng(seed)
    time = np.arange(960)
    weekly = 12 * np.sin(time * 2 * np.pi / 7)
    outcomes = []
    for name, mean in (
        ("regular", 22 + time * .008),
        ("weekly", 32 + weekly),
        ("weekly_bursts", 22 + weekly + 35 * rng.binomial(1, .14, len(time))),
        ("intermittent", 28 * rng.binomial(1, .18, len(time))),
    ):
        units = np.maximum(0, np.rint(mean + rng.normal(0, 4, len(time))))
        if name == "intermittent":
            units = np.where(mean == 0, 0, units)
        case = bench.Case(name, START, tuple(map(float, units)))
        boundary = 900
        index, days, x, observed = bench.inputs(START, case.values[:boundary])
        split = split_dates(days)

        def failure(model, stage, error):
            raise RuntimeError(f"{model} {stage}: {error}") from error

        selection = {}
        for h in HORIZONS:
            old = backtest(index, bench.KEY, days, x, observed, split, h, seed, None, failure,
                           reliable=False)["auto"]
            new = old if h != 7 and not all_horizons else backtest(
                index, bench.KEY, days, x, observed, split, h, seed, None, failure, reliable=True)["auto"]
            selection[h] = {"selection": new, "previous": old, "calibration": {}, "candidate_windows": 0}
        result = bench.evaluate(case, selection, boundary)
        for h, horizon in result.items():
            rows = horizon["rows"]
            outcomes.append({"series": name, "horizon": h, "old": selection[h]["previous"], "new": horizon["selection"],
                             "models": {key: rows[key] for key in ("auto", "previous_auto", "naive", "seasonal_naive")}})
    return outcomes


def inventory_costs(outcomes):
    """Measure independent plans; holding cost is charged once on ending stock."""
    totals = []
    for horizon in HORIZONS:
        for model in ("auto", "previous_auto", "naive", "seasonal_naive"):
            rows = [row["models"][model]["inventory"] for row in outcomes if row["horizon"] == horizon
                    and "inventory" in row["models"][model]]
            shortage = sum(row["shortage"] for row in rows)
            ending = sum(row["ending_units"] for row in rows)
            purchasing = sum(row["purchase_cents"] for row in rows) / 100
            totals.append({"horizon": horizon, "policy": model, "paired_windows": 2 * len(rows),
                           "shortage_units": shortage, "ending_units": ending, "purchasing": purchasing,
                           "shortage_cost": 8 * shortage, "holding_cost": .4 * ending,
                           "total_cost": purchasing + 8 * shortage + .4 * ending})
    return totals


def calibration_checkpoint(values, horizon, cutoff, regime, *, guarded, level="95"):
    model = MODELS[0]
    index, days, x, y = bench.inputs(START, values[:cutoff], history_limit=LONG_HORIZON_HISTORY)
    start = START.toordinal()
    def failed(_, __, error):
        raise error

    evidence = replay_calibration(index, bench.KEY, days, x, y, split_dates(days), horizon, [model],
                                  SEED, None, failed,
                                  regime_start=regime)
    cal = evidence.get(model.key)
    forecasts = []
    for end in (cutoff, cutoff + horizon):
        local, _, matrix, observed = bench.inputs(START, values[:end], history_limit=LONG_HORIZON_HISTORY)
        points = project(local, bench.KEY, start + end - 1, horizon, fit(model, matrix, observed, SEED),
                         None, [], include_intervals=False)["points"]
        status = apply_daily_intervals(points, cal, regime_start=guarded)
        forecasts.append((values[end:end + horizon], points, status))
    return {"status": status["status"], "windows": len(cal["paths"]) if cal else 0,
            "scores": bench.interval_summary(forecasts, level)}


def calibration_experiment(seed):
    rng = np.random.default_rng(seed)
    history = 2850
    noise = np.rint(rng.normal(0, 4, 3660))
    shifted = tuple(map(float, noise + 30 + 24 * (np.arange(len(noise)) >= history)))
    stable = tuple(map(float, noise + 30))
    find_alert = lambda end: calibration_regime(tuple(range(START.toordinal(), START.toordinal() + end)), shifted[:end])
    onset = find_alert(history + 28)
    later = find_alert(history + 320)
    return {
        "shock_before_alert": calibration_checkpoint(shifted, 7, history, None, guarded=None),
        "initial_drift": calibration_checkpoint(shifted, 7, history + 28, None, guarded=None),
        "initial_guarded": calibration_checkpoint(shifted, 7, history + 28, onset, guarded=onset),
        "later_recalibrated": calibration_checkpoint(shifted, 7, history + 320, later, guarded=later),
        "long_horizon": calibration_checkpoint(stable, 30, 3600, None, guarded=None),
        "alert_delay": onset - START.toordinal() - history + 1 if onset else None,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=SEED)
    parser.add_argument("--all-horizons", action="store_true", help="Evaluate the stronger challenger gate at all horizons.")
    args = parser.parse_args()
    start = perf_counter()
    rows = compare_selection(args.seed, all_horizons=args.all_horizons)
    print(json.dumps({"seed": args.seed, "selection": rows, "calibration": calibration_experiment(args.seed + 1),
                      "inventory_costs": inventory_costs(rows),
                      "seconds": perf_counter() - start}, allow_nan=False))
