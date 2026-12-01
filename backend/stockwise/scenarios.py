"""Fixed-window scenario comparisons using the shared replenishment policy."""
import math

from .replenishment import finalize, money_cents, product_policy, total_if_complete

DAYS = 30
ENGINE = "1"
METRICS = (
    ("forecast_units", "Forecast demand", "units"),
    ("ending_inventory", "Closing inventory", "units"),
    ("stockout_series", "Series with unmet demand", "count"),
    ("missed_units", "Projected unmet demand", "units"),
    ("suggested_order", "Suggested order", "units"),
    ("planned_order", "Planned order", "units"),
    ("purchase_cost", "Purchase cost", "currency"),
    ("potential_revenue", "Potential gross revenue", "currency"),
)


def adjusted(points, demand_pct, lift_pct):
    multiplier = (1 + demand_pct / 100) * (1 + lift_pct / 100)
    return [value * multiplier if value is not None else None for value in points]


def simulate(stock, order, lead, points, price):
    if stock is None or order is None or len(points) != DAYS or any(value is None for value in points):
        return {"ending_inventory": None, "missed_units": None, "first_unmet_day": None, "potential_revenue": None}
    inventory = stock
    missed, sold = [], []
    first = None
    for day, demand in enumerate(points, start=1):
        sale = min(inventory, demand)
        shortage = demand - sale
        sold.append(sale)
        missed.append(shortage)
        if shortage > 0 and first is None:
            first = day
        inventory -= sale
        if day == lead:
            inventory += order
    return {"ending_inventory": inventory, "missed_units": math.fsum(missed), "first_unmet_day": first,
            "potential_revenue": math.fsum(sold) * price if price is not None else None}


def side(entities, policy, demand_pct=0., lift_pct=0., discount_pct=0.):
    rows = []
    forecasts = []
    for entity in entities:
        points = adjusted(entity["forecast"], demand_pct, lift_pct)
        forecasts.append(points)
        manual = {"safety_stock": policy["manual_safety"]} if policy["safety_policy"] == "manual" else {}
        # Proportional demand shocks also scale error magnitudes for the model-based buffer.
        multiplier = (1 + demand_pct / 100) * (1 + lift_pct / 100)
        errors = [{**item, "actual": item["actual"] * multiplier,
                   "forecast": item["forecast"] * multiplier if item["forecast"] is not None else None}
                  for item in entity["errors"]]
        recommendation = product_policy(entity["stock"], points, errors, policy["lead_days"], policy["review_days"],
                                        policy["service_level"], manual, entity["cost"])
        rows.append(recommendation)
    budget = policy["budget"]
    portfolio = finalize(rows, money_cents(budget) if budget is not None else None, partial=False)
    for entity, points, row in zip(entities, forecasts, rows):
        order = row["planned_units"] if row["suggested_units"] is not None and portfolio["optimization"] != "not_solved" else None
        discount_price = (entity["selling_price"] * (1 - discount_pct / 100)
                          if entity["selling_price"] is not None else None)
        row.update(simulate(entity["stock"]["units"], order, policy["lead_days"], points[:DAYS], discount_price))
        row.update({
            "product": entity["product"], "store": entity["store"],
            "forecast_units": total_if_complete(points[:DAYS], DAYS),
            "suggested_order": row["suggested_units"], "planned_order": order,
            "purchase_cost": row["planned_cost_cents"] / 100 if order is not None and row["planned_cost_cents"] is not None else None,
            "stockout_series": int(row["first_unmet_day"] is not None) if row["missed_units"] is not None else None,
            "selling_price": discount_price,
        })
    totals = {}
    for key, _, _ in METRICS:
        usable = [row[key] for row in rows if row[key] is not None]
        totals[key] = {"value": math.fsum(usable) if len(usable) == len(rows) and rows else None, "covered": len(usable)}
    return {"metrics": totals, "rows": rows, "budget": portfolio}


def compare(left, right):
    return [{
        "key": key, "label": label, "unit": unit,
        "baseline": left["metrics"][key], "modified": right["metrics"][key],
        "difference": (right["metrics"][key]["value"] - left["metrics"][key]["value"]
                       if right["metrics"][key]["value"] is not None and left["metrics"][key]["value"] is not None else None),
    } for key, label, unit in METRICS]


def run(entities, baseline, modified, demand_pct, lift_pct, discount_pct):
    left = side(entities, baseline)
    right = side(entities, modified, demand_pct, lift_pct, discount_pct)
    source = [{key: item[key] for key in (
        "product", "store", "stock", "cost", "model", "forecast_note", "selling_price", "price_date", "forecast",
    )} for item in entities]
    return {"baseline": left, "modified": right, "comparison": compare(left, right), "sources": source, "days": DAYS}



