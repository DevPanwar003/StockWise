"""Chronological policy sensitivity over fixed, previously unused fixture windows."""
import csv
import json
import subprocess
from collections import defaultdict
from datetime import date
from pathlib import Path
from statistics import fmean

import numpy as np

from scripts.pilot_simulation import replay
from stockwise.advanced_forecasting import prediction
from stockwise.forecasting import MODELS, fit, metrics

CANDIDATES = ('naive', 'seasonal_naive', 'moving_average', 'ses', 'holt_winters', 'sba', 'tsb')
REGISTRY = {model.key: model for model in MODELS}
HORIZON = 10
EVALUATION_ENDS = (60, 30)


def forecast(model, history, days):
    if model == 'naive':
        return [history[-1]] * days
    if model == 'seasonal_naive':
        return [history[-7 + day % 7] for day in range(days)]
    if model == 'moving_average':
        history = list(history)
        for _ in range(days):
            history.append(fmean(history[-7:]))
        return history[-days:]
    state = fit(REGISTRY[model], (), history if model != 'ses' else np.asarray(history), 42)
    if model == 'ses':
        return [state['state']] * days
    return [max(0., prediction(state, day)) for day in range(1, days + 1)]


def compare(values):
    validation_end = len(values) - 60
    origins = range(validation_end - 30, validation_end, 10)
    scores = {}
    for model in CANDIDATES:
        predictions, actual = [], []
        for origin in origins:
            predictions.extend(forecast(model, values[:origin], HORIZON))
            actual.extend(values[origin:origin + HORIZON])
        scores[model] = metrics(actual, predictions)['mae']
    # Preserve the established seasonal baseline unless a challenger clears a 5% MAE margin.
    winner = min(CANDIDATES, key=lambda model: (scores[model], CANDIDATES.index(model)))
    return winner if scores[winner] < .95 * scores['seasonal_naive'] else 'seasonal_naive'


def benchmark(fixture):
    data = defaultdict(dict)
    for row in csv.DictReader(fixture['csv'].splitlines()):
        if int(row['sku'][1:]) <= 12:
            key = row['sku'], row['store']
            # Repeated records are outside the clean benchmark cohort.
            day = date.fromisoformat(row['day']).toordinal()
            data[key][day] = int(row['qty']) if day not in data[key] else None
    last = max(max(days) for days in data.values())
    first = last - fixture['spec']['days'] + 1
    cohort = {}
    for key, dates in sorted(data.items()):
        # Require 30 training days and 30 validation days before the first replay.
        # Require recorded, unique target days for comparable inventory outcomes.
        start = first
        for day in range(first, last - 149):
            if dates.get(day) is None:
                start = day + 1
        if all(dates.get(day) is not None for day in range(start, last - 29)):
            cohort[key] = [dates[day] for day in range(start, last - 29)]
    assert cohort
    # Add no observations from the inspected Step 8 period. compare() uses relative boundaries
    # positioned before both new evaluation windows.
    winners = {key: compare(values) for key, values in cohort.items()}
    windows = []
    for offset in EVALUATION_ENDS:
        ending = {key: values[:len(values) - (offset - 30)] for key, values in cohort.items()}
        pairs = {model: ([], []) for model in (*CANDIDATES, 'validation_selected')}
        for key, values in ending.items():
            for origin in range(len(values) - 30, len(values), HORIZON):
                for model, (actual, predictions) in pairs.items():
                    actual.extend(values[origin:origin + HORIZON])
                    predictions.extend(forecast(winners[key] if model == 'validation_selected' else model,
                                                values[:origin], HORIZON))
        cases = {
            'step8_policy': {},
            'validation_selected': {'forecaster': lambda key, hist, days: forecast(winners[key], hist, days)},
            'more_opening_stock': {'initial_stock': 60},
            'faster_supplier': {'planned_lead': 1},
            'unplanned_supplier_delay': {'actual_lead': 5},
            'larger_shared_budget': {'budget_per_series': 900_000},
            'larger_buffer': {'buffer': 20},
            'higher_nominal_service': {'service': .99},
            'recorded_sales_only': {'observe_attempts': False},
            'omit_post_window_orders': {'skip_late_orders': True},
        }
        windows.append({'days_before_fixture_end': offset, 'accuracy': {
            model: metrics(actual, prediction) for model, (actual, prediction) in pairs.items()},
            'operations': {name: replay(ending, True, **options)['totals'] for name, options in cases.items()}})
    return {'fixture': fixture['name'], 'series': len(cohort), 'sample_candidates': len(data),
            'selected': list(winners.values()), 'windows': windows}


if __name__ == '__main__':
    root = Path(__file__).resolve().parents[2]
    fixtures = subprocess.check_output(
        ['node', '--disable-warning=ExperimentalWarning', '--experimental-strip-types',
         'scripts/retail-reliability.mjs', '--simulation-fixtures'], cwd=root, encoding='utf-8')
    for line in fixtures.splitlines():
        print(json.dumps(benchmark(json.loads(line))))
