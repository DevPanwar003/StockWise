import pytest

from stockwise.budget_scenarios import compare_budgets
from stockwise.replenishment import product_policy
from tests.test_replenishment_export import calculate, client, settings, trained  # noqa: F401


def row(product, *, cost=100, demand=10, stock=0, **settings):
    return dict(product_policy({'units': stock}, [demand, demand], [], 1, 1, .95,
                               {'safety_stock': 0, 'pack_size': 5, 'minimum_order': 5, **settings},
                               {'cents': cost, 'source': 'configured'}), product=product, store='N')


def test_two_series_share_one_budget_and_late_stock_does_not_fix_first_day():
    rows = [row('A'), row('B')]
    report = compare_budgets(rows, 500, 2000, .95)
    current, plus25, plus50, custom = report['scenarios']
    assert [case['budget_cents'] for case in report['scenarios']] == [500, 625, 750, 2000]
    assert current['purchase_cost_cents'] == 500
    assert current['outcome'] == {'fill_rate': .125, 'unmet_units': 35, 'stockout_series_days': 4,
                                  'ending_excess_units': 0, 'average_stock_value_cents': 0}
    assert custom['outcome']['fill_rate'] == .5
    assert custom['higher_demand_fill'] == pytest.approx(20 / 48)
    assert all(target['budget_cents'] is None for target in report['requirements'])
    assert '_projection' in rows[0] and 'planned_units' not in rows[0]


def test_zero_demand_keeps_fill_unavailable_and_manual_commitment_cannot_exceed_cap():
    report = compare_budgets([row('A', demand=0, stock=8)], 0, None, .95)
    assert report['scenarios'][0]['outcome']['fill_rate'] is None
    report = compare_budgets([row('A', order_units=10)], 500, 1000, .95)
    assert report['scenarios'][0]['allocation_status'] == 'commitment_blocked'
    assert report['scenarios'][0]['outcome'] is None
    assert report['scenarios'][3]['purchase_cost_cents'] == 1000


def test_requirements_show_lowest_tested_cap_and_distinguish_spend():
    report = compare_budgets([row('A', stock=10)], 500, 1200, .95)
    target = next(item for item in report['requirements'] if item['target'] == .95)
    assert target == {'target': .95, 'budget_cents': 1000, 'purchase_cost_cents': 1000}
    assert compare_budgets([row('A', cost=None)], 500, None, .95)['scenarios'][0]['outcome'] is None


def test_scenarios_leave_active_plan_unchanged(client, trained):
    inputs = {**trained[0], 'budget': 20}
    before = calculate(client, inputs)
    route = '/api/replenishment/budget-scenarios'
    response = client.post(route, json={'inputs': inputs, 'custom_budget': '35.00'})
    assert response.status_code == 200, response.text
    result = response.json()
    assert result['scenarios'][0]['purchase_cost_cents'] == before['summary']['known_cost_cents']
    assert result['scenarios'][3]['budget_cents'] == 3500
    assert calculate(client, inputs)['evidence']['id'] == before['evidence']['id']
    assert client.post(route, json={'inputs': inputs, 'custom_budget': True}).status_code == 422
