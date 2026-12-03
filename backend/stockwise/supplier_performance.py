"""Supplier performance from purchase-order commitments and posted events."""
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from statistics import fmean, median, stdev
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import Field, model_validator
from sqlalchemy import func, select

from .db import utc_now
from .invoice_models import InvoiceReceiptAllocation, PurchaseInvoice, PurchaseInvoiceLine
from .purchase_models import PurchaseOrder, PurchaseOrderLine, PurchasingEvent
from .purchase_orders import Input
from .receipt_models import GoodsReceipt, GoodsReceiptLine
from .replenishment_api import evidence_reader
from .supplier_models import Supplier
from .supplier_lead_time import DeliveryMilestones

MAX_LINES = 5000
Weight = Annotated[float, Field(strict=True, ge=0, le=100)]
ZERO = Decimal(0)


class Weights(Input):
    on_time_rate: Weight = 30
    fulfilment_rate: Weight = 30
    otif_rate: Weight = 40
    invoice_match_rate: Weight = 0

    @model_validator(mode="after")
    def nonzero(self):
        if not sum(self.model_dump().values()):
            raise ValueError("At least one scorecard weight must be positive.")
        return self


class PerformanceInput(Input):
    version: Annotated[int, Field(strict=True, ge=1)]
    start: date
    end: date
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    supplier_id: UUID | None = None
    product: str | None = Field(None, min_length=1, max_length=4096)
    store: str | None = Field(None, min_length=1, max_length=4096)
    storeless: bool = False
    min_samples: Annotated[int, Field(strict=True, ge=1, le=100)] = 5
    weights: Weights = Field(default_factory=Weights)

    @model_validator(mode="after")
    def valid_period(self):
        if not self.start <= self.end <= utc_now().date() or (self.end - self.start).days >= 366:
            raise ValueError("Choose an inclusive period of up to 366 days ending today or earlier.")
        if self.storeless and self.store is not None:
            raise ValueError("Choose either an exact store or storeless series.")
        if any(value is not None and not value.strip() for value in (self.product, self.store)):
            raise ValueError("Use nonblank exact identifiers.")
        return self


def utc_day(value):
    return (value.astimezone(timezone.utc) if value.tzinfo else value).date()


@dataclass
class Evidence:
    orders: set = field(default_factory=set)
    outstanding: set = field(default_factory=set)
    overdue: set = field(default_factory=set)
    cancelled: set = field(default_factory=set)
    due: int = 0
    on_time: int = 0
    otif: int = 0
    due_units: int = 0
    fulfilled: int = 0
    open_units: int = 0
    overdue_units: int = 0
    cancelled_units: int = 0
    lead_times: list = field(default_factory=list)
    delivery_milestones: DeliveryMilestones = field(default_factory=DeliveryMilestones)
    posted_invoices: set = field(default_factory=set)
    credits: set = field(default_factory=set)
    examined_drafts: set = field(default_factory=set)
    discrepancies: set = field(default_factory=set)
    invoiced_units: int = 0
    credited_units: int = 0
    agreed: Decimal = ZERO
    invoiced: Decimal = ZERO
    invoiced_tax: Decimal = ZERO
    invoiced_discount: Decimal = ZERO
    credit_base: Decimal = ZERO


def delivery(result, order, line, issued, cancelled, receipts, end):
    result.orders.add(order.id)
    result.delivery_milestones.record(line.quantity, issued, cancelled, receipts, end)
    received = sum(quantity for _, quantity in receipts)
    unresolved = line.quantity - received
    if cancelled is not None:
        result.cancelled.add(order.id)
        result.cancelled_units += unresolved
    elif unresolved:
        result.outstanding.add(order.id)
        result.open_units += unresolved
        if line.promised_date < end:
            result.overdue.add(order.id)
            result.overdue_units += unresolved
    result.lead_times.extend((day - issued).days for day, quantity in receipts if quantity > 0)
    if line.promised_date <= end and (cancelled is None or cancelled > line.promised_date):
        timely = sum(quantity for day, quantity in receipts if day <= line.promised_date)
        result.due += 1
        result.on_time += timely > 0
        result.otif += timely >= line.quantity
        result.due_units += line.quantity
        result.fulfilled += received


def supplier_result(supplier, record, body, current):
    on_time_rate = record.on_time / record.due if record.due else None
    otif_rate = record.otif / record.due if record.due else None
    fulfilment_rate = record.fulfilled / record.due_units if record.due_units else None
    samples = len(record.lead_times)
    invoice_samples = len(record.posted_invoices) + len(record.examined_drafts)
    invoice_match_rate = ((invoice_samples - len(record.discrepancies)) / invoice_samples
                          if current and invoice_samples else None)
    components = dict(on_time_rate=on_time_rate, otif_rate=otif_rate, fulfilment_rate=fulfilment_rate,
                      invoice_match_rate=invoice_match_rate)
    weights = {key: value for key, value in body.weights.model_dump().items() if value}
    adequate = all(components[key] is not None and
                   (invoice_samples if key == "invoice_match_rate" else record.due) >= body.min_samples
                   for key in weights)
    score = sum(weights[key] * components[key] for key in weights) / sum(weights.values()) * 100 if adequate else None
    actions = []
    if record.overdue:
        actions.append("Confirm revised delivery dates for the overdue outstanding quantities.")
    if record.due >= body.min_samples and otif_rate is not None and otif_rate < .9:
        actions.append("Review missed promised dates and partial deliveries with the supplier.")
    if record.discrepancies:
        actions.append("Resolve draft invoice discrepancies against agreed prices and posted receipts.")
    if not adequate:
        actions.append("Gather more evidence for the weighted metrics before comparing scores.")
    variance = record.invoiced - record.agreed if record.invoiced_units > 0 else None
    def exact(value):
        return format(value, "f") if value is not None else None

    return {"supplier_id": supplier.id, "code": supplier.code, "name": supplier.name, "archived": supplier.archived,
            "orders": len(record.orders), "outstanding_orders": len(record.outstanding), "overdue_orders": len(record.overdue),
            "cancelled_orders": len(record.cancelled), "outstanding_units": record.open_units,
            "overdue_units": record.overdue_units, "cancelled_units": record.cancelled_units,
            "due_lines": record.due, "due_units": record.due_units, "fulfilled_due_units": record.fulfilled,
            "on_time_lines": record.on_time, "otif_lines": record.otif, **components,
            "historical_lead_time": record.delivery_milestones.summarize(body.end, body.min_samples),
            "lead_samples": samples, "lead_mean_days": fmean(record.lead_times) if samples else None,
            "lead_median_days": median(record.lead_times) if samples else None,
            "lead_std_days": stdev(record.lead_times) if samples > 1 else None,
            "posted_invoices": len(record.posted_invoices), "credit_notes": len(record.credits),
            "draft_invoice_discrepancies": len(record.discrepancies) if current else None,
            "invoice_samples": invoice_samples if current else None,
            "net_invoiced_units": record.invoiced_units, "credited_units": record.credited_units,
            "agreed_value": exact(record.agreed) if record.invoiced_units else None,
            "invoiced_value": exact(record.invoiced) if record.invoiced_units else None,
            "price_variance": exact(variance),
            "price_variance_ratio": float(variance / record.agreed) if variance is not None and record.agreed else None,
            "credit_base": exact(record.credit_base) if record.credits else None,
            "net_tax": exact(record.invoiced_tax) if record.posted_invoices else None,
            "net_discount": exact(record.invoiced_discount) if record.posted_invoices else None,
            "score": score, "score_status": "scored" if adequate else "insufficient_evidence", "actions": actions}


def bucket_lines(session, body, cutoff, *, issue_cutoff=None):
    issued = (select(PurchasingEvent.order_id.label("id"), func.min(PurchasingEvent.created_at).label("at"))
              .where(PurchasingEvent.kind == "issued").group_by(PurchasingEvent.order_id).subquery())
    cancelled = (select(PurchasingEvent.order_id.label("id"), func.min(PurchasingEvent.created_at).label("at"))
                 .where(PurchasingEvent.kind == "cancelled", PurchasingEvent.created_at < cutoff)
                 .group_by(PurchasingEvent.order_id).subquery())
    query = (select(PurchaseOrder, PurchaseOrderLine, Supplier, issued.c.at, cancelled.c.at).select_from(PurchaseOrder)
             .join(PurchaseOrderLine, PurchaseOrderLine.order_id == PurchaseOrder.id)
             .join(Supplier, Supplier.id == PurchaseOrder.supplier_id)
             .join(issued, issued.c.id == PurchaseOrder.id).outerjoin(cancelled, cancelled.c.id == PurchaseOrder.id)
             .where(PurchaseOrder.dataset_version == body.version, PurchaseOrder.currency == body.currency,
                    PurchaseOrderLine.terms["unit"].as_string() == "each",
                    issued.c.at >= datetime.combine(body.start, time.min, timezone.utc), issued.c.at < (issue_cutoff or cutoff)))
    if body.supplier_id is not None:
        query = query.where(PurchaseOrder.supplier_id == str(body.supplier_id))
    if body.product is not None:
        query = query.where(PurchaseOrderLine.terms["product"].as_string() == body.product)
    if body.storeless:
        query = query.where(PurchaseOrderLine.terms["store"].as_string().is_(None))
    elif body.store is not None:
        query = query.where(PurchaseOrderLine.terms["store"].as_string() == body.store)
    return session.execute(query.limit(MAX_LINES + 1)).all()


def ledger_receipts(session, lines, cutoff, end):
    by_line = defaultdict(list)
    accepted = {}
    corrections = defaultdict(int)
    records = session.execute(select(GoodsReceiptLine, GoodsReceipt).select_from(GoodsReceiptLine)
        .join(GoodsReceipt, GoodsReceipt.id == GoodsReceiptLine.receipt_id)
        .where(GoodsReceiptLine.order_line_id.in_(lines), GoodsReceipt.status == "posted",
               GoodsReceipt.actual_date <= end, GoodsReceipt.posted_at < cutoff)).all()
    for line, receipt in records:
        if receipt.corrects_id is not None:
            corrections[receipt.corrects_id, line.order_line_id] += line.quantity
    for line, receipt in records:
        if receipt.corrects_id is None:
            net = line.quantity - corrections[receipt.id, line.order_line_id]
            accepted[line.id] = net
            by_line[line.order_line_id].append((receipt.actual_date, net))
    return by_line, accepted


def invoice_evidence(session, lines, accepted, cutoff, current, results):
    rows = session.execute(select(PurchaseInvoice, PurchaseInvoiceLine, InvoiceReceiptAllocation).select_from(PurchaseInvoice)
        .join(PurchaseInvoiceLine, PurchaseInvoiceLine.invoice_id == PurchaseInvoice.id)
        .join(InvoiceReceiptAllocation, InvoiceReceiptAllocation.invoice_line_id == PurchaseInvoiceLine.id)
        .where(PurchaseInvoiceLine.order_line_id.in_(lines), PurchaseInvoice.created_at < cutoff)).all()
    billed = defaultdict(int)
    for invoice, line, allocation in rows:
        if invoice.posted_at is None or utc_day(invoice.posted_at) >= cutoff.date():
            continue
        ordered, supplier = lines[line.order_line_id]
        record = results[supplier.id]
        sign = -1 if invoice.credit_of_id else 1
        quantity = allocation.quantity * sign
        billed[allocation.receipt_line_id] += quantity
        record.invoiced_units += quantity
        record.agreed += ordered.unit_cost * quantity
        record.invoiced += line.unit_cost * quantity
        record.invoiced_tax += sign * line.tax
        record.invoiced_discount += sign * line.discount
        if sign < 0:
            record.credits.add(invoice.id)
            record.credited_units += allocation.quantity
            record.credit_base += line.unit_cost * allocation.quantity
        else:
            record.posted_invoices.add(invoice.id)
    if current:
        for invoice, line, allocation in rows:
            if invoice.status == "draft":
                ordered, supplier = lines[line.order_line_id]
                record = results[supplier.id]
                record.examined_drafts.add(invoice.id)
                if line.unit_cost != ordered.unit_cost or allocation.quantity > accepted.get(allocation.receipt_line_id, 0) - billed[allocation.receipt_line_id]:
                    record.discrepancies.add(invoice.id)


def supplier_performance_router(engine, read_only):
    def private():
        if read_only:
            raise HTTPException(403, "Supplier performance is unavailable in the public demo.")

    router = APIRouter(prefix="/api/supplier-performance", dependencies=[Depends(private)], tags=["Suppliers"])

    @router.post("")
    def report(body: PerformanceInput):
        from .db import DatasetVersion

        cutoff = datetime.combine(body.end + timedelta(days=1), time.min, timezone.utc)
        current = body.end == utc_now().date()
        with evidence_reader(engine) as session:
            if session.get(DatasetVersion, body.version) is None:
                raise HTTPException(404, "Sales dataset version not found.")
            scoped = bucket_lines(session, body, cutoff)
            if len(scoped) > MAX_LINES:
                return {"rows": [], "limited": True, "max_lines": MAX_LINES}
            lines = {line.id: (line, supplier) for _, line, supplier, _, _ in scoped}
            suppliers = {supplier.id: supplier for _, supplier in lines.values()}
            results = defaultdict(Evidence)
            receipts, accepted = ledger_receipts(session, lines, cutoff, body.end)
            for order, line, supplier, issued, cancelled in scoped:
                delivery(results[supplier.id], order, line, utc_day(issued), utc_day(cancelled) if cancelled else None,
                         receipts.get(line.id, ()), body.end)
            invoice_evidence(session, lines, accepted, cutoff, current, results)
            rows = [supplier_result(supplier, results[key], body, current) for key, supplier in suppliers.items()]
            rows.sort(key=lambda row: (row["score"] is None, -(row["score"] or 0), row["code"], row["supplier_id"]))
            return {"rows": rows, "limited": False, "max_lines": MAX_LINES, "currency": body.currency, "unit": "each",
                    "historical_draft_matching_available": current, "line_count": len(lines)}

    return router
