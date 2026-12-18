"""Replay the final 30 days of the existing synthetic pilot fixtures."""
import csv
import json
import subprocess
from collections import defaultdict
from datetime import date
from pathlib import Path

from stockwise.replenishment import finalize, product_policy

DAYS, LEAD, REVIEW = 30, 3, 7
PACK, BUFFER = 5, 10
BUDGET_PER_SERIES = 600_000  # paise across the full simulation
HOLDING_RATE = .20


def replay(series, optimized, *, forecaster=None, initial_stock=30, planned_lead=LEAD,
           actual_lead=None, budget_per_series=BUDGET_PER_SERIES, buffer=BUFFER, service=.95,
           observe_attempts=True, skip_late_orders=False):
    stocks = {key: initial_stock for key in series}
    observed = {key: list(values[:-DAYS]) for key, values in series.items()}
    delivery_lead = planned_lead if actual_lead is None else actual_lead
    arrivals = {key: defaultdict(int) for key in series}
    spent, weeks = 0, []
    budget = len(series) * budget_per_series
    costs = {key: 2500 + 500 * (int(key[0][1:]) - 1) for key in series}
    for day in range(DAYS):
        if day % 7 == 0:
            weeks.append(dict(days=0, demand=0, fulfilled=0, stockout_series_days=0,
                              excess_units=0, holding_inr=0, purchasing_inr=0, working_capital_inr=0))
        week = weeks[-1]
        week['days'] += 1
        for key in series:
            stocks[key] += arrivals[key].pop(day, 0)
        # Position -30 + day points to today's unseen demand. All features end before it.
        cutoffs = {key: len(values) - DAYS + day for key, values in series.items()}
        recent = {key: values[-7:] for key, values in observed.items()}
        if day % REVIEW == 0 and (not skip_late_orders or day + planned_lead < DAYS):
            if optimized:
                rows = []
                for key in series:
                    horizon = planned_lead + REVIEW
                    forecast = ((recent[key] * 3)[:horizon] if forecaster is None
                                else forecaster(key, observed[key], horizon))
                    inbound = {due - day + 1: units for due, units in arrivals[key].items()}
                    row = product_policy({'units': stocks[key]}, forecast, [], planned_lead, REVIEW, service,
                                         {'pack_size': PACK, 'minimum_order': PACK, 'safety_stock': buffer},
                                         {'source': 'configured', 'cents': costs[key]}, inbound_schedule=inbound)
                    rows.append({**row, 'product': key[0], 'store': key[1]})
                plan = finalize(rows, budget - spent)
                assert plan['optimization'] in ('optimal', 'feasible'), plan
                orders = {key: row['planned_units'] for key, row in zip(series, rows, strict=True)}
            else:
                orders = {}
                remaining = budget - spent
                for key in series:
                    mean = sum(recent[key]) / REVIEW
                    position = stocks[key] + sum(arrivals[key].values())
                    packs = 0 if position > mean * planned_lead + buffer else max(
                        0, -int((position - mean * (planned_lead + REVIEW) - buffer) // PACK))
                    packs = min(packs, remaining // (costs[key] * PACK))
                    orders[key] = packs * PACK
                    remaining -= orders[key] * costs[key]
            for key, units in orders.items():
                assert units >= 0 and units % PACK == 0
                if units:
                    arrivals[key][day + delivery_lead] += units
                    spent += units * costs[key]
                    week['purchasing_inr'] += units * costs[key] / 100
            assert spent <= budget
        for key, values in series.items():
            actual = values[cutoffs[key]]
            sold = min(stocks[key], actual)
            stocks[key] -= sold
            observed[key].append(actual if observe_attempts else sold)
            week['demand'] += actual
            week['fulfilled'] += sold
            week['stockout_series_days'] += sold < actual
            week['excess_units'] += max(0, stocks[key] - sum(recent[key]) - BUFFER)
            value = stocks[key] * costs[key] / 100
            week['working_capital_inr'] += value
            week['holding_inr'] += value * HOLDING_RATE / 365
    totals = {field: sum(week[field] for week in weeks) for field in weeks[0]}
    for result in [totals, *weeks]:
        result['fill_rate'] = result['fulfilled'] / result['demand'] if result['demand'] else None
        for field in ('excess_units', 'working_capital_inr'):
            result[field] /= result['days']
    return {'totals': totals, 'weeks': weeks, 'budget_inr': budget / 100}


def main():
    root = Path(__file__).resolve().parents[2]
    fixtures = subprocess.check_output(
        ['node', '--disable-warning=ExperimentalWarning', '--experimental-strip-types',
         'scripts/retail-reliability.mjs', '--simulation-fixtures'], cwd=root, encoding='utf-8')
    for line in fixtures.splitlines():
        fixture = json.loads(line)
        series = defaultdict(list)
        dates = defaultdict(list)
        for row in csv.DictReader(fixture['csv'].splitlines()):
            if row['sku'] in ('P001', 'P002', 'P003'):
                key = row['sku'], row['store']
                dates[key].append(date.fromisoformat(row['day']))
                series[key].append(int(row['qty']))
        for calendar in dates.values():
            assert len(calendar) == fixture['spec']['days']
            assert all((end - start).days == 1 for start, end in zip(calendar, calendar[1:]))
        print(json.dumps({'fixture': fixture['name'], 'series': len(series),
                          'fixture_rows': fixture['reference']['records'],
                          'baseline': replay(series, False), 'stockwise': replay(series, True)}))


if __name__ == '__main__':
    main()
