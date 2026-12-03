"""Financial evidence for one exact product–store pair."""
from datetime import date
from decimal import Decimal
from math import fsum

from .inventory_timeline import receipt_schedule, simulate_inventory, snapshot_receipt, stock_events, valid_units
from .replenishment import ORDER_LIMIT


def money(value):
    return Decimal(str(value))


def financial_metrics(sales, stock, history, invalid_days, start, end, quote, carrying_rate,
                      stockout_penalty, currency_matched, forecast, horizon):
    duration = end - start + 1
    sales_days = set()
    units, revenue = Decimal(0), Decimal(0)
    missing_prices = 0
    for sale in sales:
        sales_days.add(sale.day.toordinal())
        units += money(sale.units)
        if sale.units == 0:
            continue
        if not valid_units(sale.price):
            missing_prices += 1
        else:
            revenue += money(sale.units) * money(sale.price)
    missing_sales = duration - len(sales_days - invalid_days)
    recorded_revenue = revenue if sales_days and not missing_prices and not invalid_days else None
    historical_units = []
    for day in range(start, end + 1):
        counts = history.get(day)
        if counts and len(counts) == 1 and valid_units(next(iter(counts))):
            historical_units.append(money(next(iter(counts))))
    average_units = sum(historical_units) / duration if len(historical_units) == duration else None
    average_value = average_units * quote if average_units is not None and quote is not None else None
    current = stock["units"]
    current_value = money(current) * quote if quote is not None and stock["provenance"] == "observed" and valid_units(current) else None
    annual_holding = current_value * carrying_rate if current_value is not None and carrying_rate is not None else None
    cogs = units * quote if quote is not None and sales_days and not invalid_days else None
    margin = recorded_revenue - cogs if recorded_revenue is not None and cogs is not None and currency_matched else None
    turnover = cogs / average_value if cogs is not None and average_value and not missing_sales else None
    gmroi = margin / average_value if margin is not None and average_value and not missing_sales else None

    if stock.get("source_kind") == "ledger":
        receipts, ledger_inbound_note = receipt_schedule(stock, end, horizon)
        inbound_note = None
    else:
        inbound_day, inbound_note = snapshot_receipt(stock, end, date.max.toordinal() - end)
        inbound = stock.get("inbound_units")
        if inbound is not None and not valid_units(inbound, ORDER_LIMIT):
            inbound_note = "The inbound quantity is outside the supported range."
        receipts = {inbound_day: inbound} if inbound_day is not None else {}
    timeline = (simulate_inventory(current, forecast[:horizon], receipts=receipts)
                if stock["provenance"] == "observed" and not inbound_note else [])
    missed = fsum(day.unmet for day in timeline) if len(timeline) == horizon else None
    stockout_cost = money(missed) * stockout_penalty if missed is not None and stockout_penalty is not None else None

    warnings = []
    if stock.get("source_kind") == "ledger" and ledger_inbound_note:
        warnings.append(ledger_inbound_note)
    if quote is None:
        warnings.append("Enter an explicit purchase quote to estimate stock value, cost of goods sold and returns on inventory.")
    if stock["provenance"] != "observed":
        warnings.append(stock.get("reason") or "A current observed inventory count is unavailable.")
    if missing_sales:
        warnings.append("Incomplete daily sales evidence prevents period turnover and GMROI.")
    if len(historical_units) != duration:
        warnings.append("Complete daily inventory evidence is required for the historical average. A snapshot supplies a count for its own date only.")
    if missing_prices or invalid_days:
        warnings.append("Some sales records lack valid price or demand evidence. A complete recorded revenue total is unavailable.")
    if not currency_matched:
        warnings.append("Confirm that selling prices and purchase costs share the declared currency before calculating margin.")
    if average_value == 0:
        warnings.append("Average inventory value is zero. Turnover and GMROI are unavailable.")
    if missed is None:
        warnings.append(inbound_note or "A complete compatible forecast and current on-hand count are required to estimate stockouts.")
    if stock.get("source_kind") == "simulated":
        warnings.append("Current inventory is simulated. Exposure estimates are illustrative.")

    figures = {"recorded_revenue": recorded_revenue, "quoted_cogs": cogs, "current_inventory_value": current_value,
               "working_capital": current_value, "average_inventory_value": average_value, "turnover": turnover,
               "annual_holding_cost": annual_holding, "estimated_stockout_cost": stockout_cost,
               "estimated_gross_margin": margin, "gross_margin_rate": margin / recorded_revenue if margin is not None and recorded_revenue else None,
               "gmroi": gmroi}
    return {**{key: float(value) if value is not None else None for key, value in figures.items()},
            "forecast_unmet_units": missed, "first_unmet_day": stock_events(timeline)[1] if missed is not None else None, "warnings": warnings, "period_days": duration,
            "observed_sales_days": duration - missing_sales, "inventory_days": len(historical_units),
            "stock": stock, "accounting_status": "unavailable"}
