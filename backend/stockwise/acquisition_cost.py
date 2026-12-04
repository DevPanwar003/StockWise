"""Net posted supplier invoice evidence. This is distinct from stock valuation."""
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal

from sqlalchemy import select

from .invoice_models import InvoiceReceiptAllocation, PurchaseInvoice, PurchaseInvoiceLine
from .purchase_invoices import CURRENCY_SCALES, currency_quantum, currency_round
from .purchase_models import PurchaseOrderLine
from .supplier_models import DatasetStockMapping


def acquisition_cost(session, version, key, currency, start, end):
    mapping = session.get(DatasetStockMapping, (version, key[0], key[1] or ""))
    if mapping is None or currency not in CURRENCY_SCALES:
        return None, None
    lower = datetime.combine(date.fromordinal(start), time.min, timezone.utc)
    last = date.fromordinal(end)
    upper = (datetime.combine(last + timedelta(days=1), time.min, timezone.utc)
             if last < date.max else datetime.max.replace(tzinfo=timezone.utc))
    rows = session.execute(select(PurchaseInvoice, PurchaseInvoiceLine, InvoiceReceiptAllocation.quantity)
        .select_from(PurchaseInvoice).join(PurchaseInvoiceLine, PurchaseInvoiceLine.invoice_id == PurchaseInvoice.id)
        .join(InvoiceReceiptAllocation, InvoiceReceiptAllocation.invoice_line_id == PurchaseInvoiceLine.id)
        .join(PurchaseOrderLine, PurchaseOrderLine.id == PurchaseInvoiceLine.order_line_id)
        .where(PurchaseOrderLine.stock_item_id == mapping.stock_item_id, PurchaseInvoice.currency == currency,
               PurchaseInvoice.status == "posted", PurchaseInvoice.posted_at >= lower, PurchaseInvoice.posted_at < upper))
    cost, unit = net_posted_cost(rows, currency)
    if cost is None:
        return None, None
    return {**cost, "start": date.fromordinal(start).isoformat(), "end": last.isoformat()}, unit


def net_posted_cost(rows, currency):
    units = credits = 0
    base = tax = discount = Decimal(0)
    documents = set()
    for invoice, line, count in rows:
        documents.add(invoice.id)
        sign = -1 if invoice.credit_of_id else 1
        units += sign * count
        base += sign * line.unit_cost * count
        tax += sign * line.tax
        discount += sign * line.discount
        if sign < 0:
            credits += count
    if not documents:
        return None, None
    net = base - discount
    fmt = lambda value: format(currency_round(value, currency_quantum(currency)), "f")
    unit = net / units if units > 0 and 0 <= net <= units * 100_000 else None
    return {"source": "posted_invoices_net_of_credits", "currency": currency,
            "net_units": units,
            "credited_units": credits, "documents": len(documents), "net_purchase_cost": fmt(net),
            "net_tax": fmt(tax), "net_discount": fmt(discount)}, unit
