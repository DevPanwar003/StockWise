"""Reconciled inventory journals. All inventory arithmetic uses UTC calendar days."""
from collections import defaultdict
from datetime import date

from fastapi import HTTPException
from sqlalchemy import func, select

from .db import utc_now
from .inventory_timeline import MAX_EVIDENCE_UNITS
from .ledger_models import LedgerAccount
from .purchase_models import PurchaseOrder, PurchaseOrderLine
from .receipt_models import GoodsReceiptLine, InventoryMovement
from .supplier_models import DatasetStockMapping, StockItem


def stock_item_lock(session, key):
    item = session.get(StockItem, key, with_for_update=True)
    if item is None:
        raise HTTPException(404, "Stock item not found.")
    return item


def opening_day(account):
    return account.cutoff_at.date()


def movement_totals(session, account, through):
    return dict(session.execute(select(InventoryMovement.effective_date, func.sum(InventoryMovement.quantity_delta))
        .where(InventoryMovement.stock_item_id == account.stock_item_id,
               InventoryMovement.effective_date >= opening_day(account),
               InventoryMovement.effective_date <= through).group_by(InventoryMovement.effective_date)).all())


def ledger_balance(session, account, through, additions=()):
    totals = defaultdict(int, movement_totals(session, account, through))
    for day, units in additions:
        if not opening_day(account) <= day <= through:
            raise HTTPException(422, "The movement would overlap the opening count or fall outside the assessment window.")
        totals[day] += units
    balance = account.opening_units
    for day in sorted(totals):
        balance += totals[day]
        if not 0 <= balance <= MAX_EVIDENCE_UNITS:
            raise HTTPException(422, "Movement would create a negative or out-of-range daily ledger balance.")
    return balance


def financial_stock_history(session, stock, embedded, start, end):
    if stock.get("source_kind") != "ledger":
        return embedded
    account = session.get(LedgerAccount, stock["ledger_stock_item_id"])
    cutoff = opening_day(account).toordinal()
    history = {day: counts for day, counts in embedded.items() if start <= day < cutoff}
    if account.revision != stock["ledger_revision"] or not account.verified_through:
        return history
    end = min(end, account.verified_through.toordinal())
    if end < cutoff:
        return history
    totals = {day.toordinal(): delta for day, delta in movement_totals(session, account, date.fromordinal(end)).items()}
    beginning = max(cutoff, start)
    balance = account.opening_units + sum(delta for day, delta in totals.items() if day < beginning)
    for day in range(beginning, end + 1):
        balance += totals.get(day, 0)
        history[day] = {balance}
    return history


def validate_movements(session, day, deltas):
    # Every journal writer locks the same stock item before reading its ledger.
    for key, quantity in sorted(deltas.items()):
        stock_item_lock(session, key)
        account = session.get(LedgerAccount, key)
        if account:
            ledger_balance(session, account, utc_now().date(), [(day, quantity)])
            if account.verified_through is not None and day <= account.verified_through:
                account.verified_through = None
            account.revision += 1


def outstanding_orders(session, keys):
    received = (select(GoodsReceiptLine.order_line_id.label("id"), func.sum(InventoryMovement.quantity_delta).label("qty"))
                .select_from(GoodsReceiptLine)
                .join(InventoryMovement, InventoryMovement.receipt_line_id == GoodsReceiptLine.id)
                .join(PurchaseOrderLine, PurchaseOrderLine.id == GoodsReceiptLine.order_line_id)
                .where(PurchaseOrderLine.stock_item_id.in_(keys))
                .group_by(GoodsReceiptLine.order_line_id).subquery())
    rows = session.execute(select(PurchaseOrderLine, PurchaseOrder, func.coalesce(received.c.qty, 0))
        .select_from(PurchaseOrderLine).join(PurchaseOrder, PurchaseOrder.id == PurchaseOrderLine.order_id)
        .outerjoin(received, received.c.id == PurchaseOrderLine.id)
        .where(PurchaseOrderLine.stock_item_id.in_(keys), PurchaseOrder.status == "issued")
        .order_by(PurchaseOrderLine.promised_date, PurchaseOrderLine.id))
    schedules = defaultdict(list)
    for line, order, qty in rows:
        remaining = line.quantity - qty
        if remaining > 0:
            schedules[line.stock_item_id].append({"line_id": line.id, "order_revision": order.revision,
                                                   "date": line.promised_date.isoformat(), "units": remaining})
    return schedules


def ledger_stocks(session, version, legacy_as_of):
    accounts = session.execute(select(DatasetStockMapping, LedgerAccount)
        .join(LedgerAccount, LedgerAccount.stock_item_id == DatasetStockMapping.stock_item_id)
        .where(DatasetStockMapping.dataset_version == version, LedgerAccount.enabled.is_(True))).all()
    if not accounts:
        return {}
    schedules = outstanding_orders(session, [account.stock_item_id for _, account in accounts])
    assessment = date.fromordinal(max(legacy_as_of, utc_now().date().toordinal()))
    output = {}
    for mapping, account in accounts:
        verified = account.verified_through
        units = (ledger_balance(session, account, assessment)
                 if verified and verified >= assessment else None)
        output[(mapping.product, mapping.store_key or None)] = {
            "units": units, "source_units": units, "source_kind": "ledger", "ledger_revision": account.revision,
            "ledger_stock_item_id": account.stock_item_id, "source_date": verified.isoformat() if verified else None,
            "source_age_days": (assessment - verified).days if verified else None,
            "assessment_day": assessment.toordinal(), "assessment_date": assessment.isoformat(),
            "source_snapshot_id": account.opening_snapshot_id,
            "ledger_cutoff": opening_day(account).isoformat(),
            "provenance": "observed" if units is not None else "unavailable",
            "reason": ("Reconciled opening stock plus posted movements through the assessment date." if units is not None else
                       "Ledger evidence is not reconciled through the assessment date."),
            "inbound_units": None, "arrival_date": None, "ledger_receipts": schedules[account.stock_item_id],
        }
    return output
