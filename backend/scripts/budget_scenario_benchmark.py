"""Compare budget scenarios against two previously unused fixture windows."""
import csv
import json
import subprocess
from collections import defaultdict
from pathlib import Path

from stockwise.budget_scenarios import compare_budgets, summarize_paths
from stockwise.replenishment import finalize, product_policy


def benchmark(fixture):
    series = defaultdict(list)
    for row in csv.DictReader(fixture['csv'].splitlines()):
        if row['sku'] in ('P001', 'P002', 'P003'):
            series[row['sku'], row['store']].append(int(row['qty']))
    for days_before_end in (120, 100):
        rows, actual_rows = [], []
        for (product, store), units in sorted(series.items()):
            assert len(units) == fixture['spec']['days']
            origin = len(units) - days_before_end
            forecast = (units[origin - 7:origin] * 2)[:10]
            row = product_policy({'units': 30}, forecast, [], 3, 7, .95,
                                 {'pack_size': 5, 'minimum_order': 5, 'safety_stock': 10},
                                 {'cents': 2500 + 500 * (int(product[1:]) - 1), 'source': 'configured'})
            row.update(product=product, store=store)
            rows.append(row)
            stock, _, lead, receipts, buffer = row['_projection']
            actual_rows.append({**row, '_projection': (stock, units[origin:origin + 10], lead, receipts, buffer)})
        report = compare_budgets(rows, 9000 * len(rows), 16000 * len(rows), .95)
        for scenario in report['scenarios']:
            copies = [dict(row) for row in rows]
            summary = finalize(copies, scenario['budget_cents'])
            assert summary['known_cost_cents'] == scenario['purchase_cost_cents']
            assert summary['known_cost_cents'] <= scenario['budget_cents']
            actual = summarize_paths(actual_rows, [row['planned_units'] for row in copies], 1.)
            scenario['observed_demand_replay'] = actual
        print(json.dumps({'fixture': fixture['name'], 'series': len(rows),
                          'days_before_end': days_before_end, **report}))


if __name__ == '__main__':
    root = Path(__file__).resolve().parents[2]
    fixtures = subprocess.check_output(
        ['node', '--disable-warning=ExperimentalWarning', '--experimental-strip-types',
         'scripts/retail-reliability.mjs', '--simulation-fixtures'], cwd=root, encoding='utf-8')
    for line in fixtures.splitlines():
        benchmark(json.loads(line))
