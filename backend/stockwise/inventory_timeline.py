"""Daily lost-sales balances shared by inventory risk and purchasing."""
from dataclasses import dataclass
from datetime import date


MAX_EVIDENCE_UNITS = 2**53 - 1


def valid_units(value, maximum: int = MAX_EVIDENCE_UNITS) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and 0 <= value <= maximum


@dataclass(frozen=True)
class InventoryDay:
    day: int
    available: float
    confirmed: float
    fulfilled: float
    unmet: float
    ending: float


def simulate_inventory(stock, forecast, *, inbound_day=None, inbound_units=0, order_day=None, order=0, receipts=None):
    """Receipts arrive before demand. An unknown day ends the observable timeline."""
    if not valid_units(stock):
        return []
    balance = stock
    days = []
    for day, demand in enumerate(forecast, start=1):
        confirmed = (inbound_units if day == inbound_day else 0) + (receipts or {}).get(day, 0)
        available = balance + confirmed + (order if day == order_day else 0)
        if not valid_units(demand) or not valid_units(available):
            break
        fulfilled = min(demand, available)
        balance = available - fulfilled
        days.append(InventoryDay(day, available, confirmed, fulfilled, demand - fulfilled, balance))
    return days


def stock_events(days: list[InventoryDay]) -> tuple[int | None, int | None, bool]:
    depletion = next((day.day for day in days if day.available > 0 and day.ending == 0), None)
    unmet = next((day.day for day in days if day.unmet > 0), None)
    recovered = unmet is not None and any(day.day > unmet and day.confirmed > 0 and day.unmet == 0 for day in days)
    return depletion, unmet, recovered


def snapshot_receipt(stock: dict, as_of: int, horizon: int) -> tuple[int | None, str | None]:
    inbound = stock.get("inbound_units")
    if stock.get("invalid_inbound") or (inbound is not None and not valid_units(inbound)):
        return None, "Confirmed inbound quantity is invalid."
    if not inbound:
        return None, None
    arrival = stock.get("arrival_date")
    if not arrival:
        return None, "Confirmed inbound has no arrival date."
    try:
        day = date.fromisoformat(arrival).toordinal() - as_of
    except (TypeError, ValueError):
        return None, "Confirmed inbound has an invalid arrival date."
    if day <= 0:
        return None, "Confirmed inbound is due or overdue. Receipt is unverified."
    if day > horizon:
        return None, "Confirmed inbound arrives outside the planning window."
    return day, None


def receipt_schedule(stock, as_of, horizon):
    if stock.get("source_kind") != "ledger":
        day, note = snapshot_receipt(stock, as_of, horizon)
        return ({day: stock["inbound_units"]} if day is not None else {}), note
    receipts = {}
    overdue = False
    for line in stock["ledger_receipts"]:
        day = date.fromisoformat(line["date"]).toordinal() - as_of
        if day <= 0:
            overdue = True
        elif day <= horizon:
            receipts[day] = receipts.get(day, 0) + line["units"]
    note = "Due or overdue open purchase orders require a revised promise and are excluded." if overdue else None
    return receipts, note
