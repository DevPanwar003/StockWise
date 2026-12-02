"""Three-way purchase invoice matching and quantity-linked credit notes."""
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import Field, field_validator, model_validator
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from .db import timestamp, utc_now
from .invoice_balances import corrected_by_receipt, invoiced_by_receipt_line
from .invoice_models import InvoiceReceiptAllocation, PurchaseInvoice, PurchaseInvoiceLine
from .purchase_models import PurchaseOrderLine
from .purchase_orders import Change, Input, order_row, write_order
from .receipt_models import GoodsReceipt, GoodsReceiptLine
from .replenishment import MAX_UNIT_COST, ORDER_LIMIT

# Explicitly supported currencies. An unknown currency has no implicit minor-unit scale.
CURRENCY_SCALES = dict.fromkeys(("USD", "EUR", "GBP", "INR", "CAD", "AUD", "NZD", "CHF", "CNY", "SGD",
                                "AED", "SAR", "ZAR", "BRL", "MXN", "SEK", "NOK", "DKK", "HKD"), 2)
CURRENCY_SCALES.update(JPY=0, KRW=0, KWD=3, BHD=3, OMR=3, JOD=3, TND=3)
Quantity = Annotated[int, Field(strict=True, ge=1, le=ORDER_LIMIT)]


class BilledLine(Input):
    receipt_line_id: UUID
    quantity: Quantity
    unit_cost: Decimal = Field(ge=0, le=MAX_UNIT_COST, max_digits=9, decimal_places=3)
    tax: Decimal = Field(Decimal(0), ge=0, le=1_000_000_000, decimal_places=3)
    discount: Decimal = Field(Decimal(0), ge=0, le=1_000_000_000, decimal_places=3)

    @field_validator("unit_cost", "tax", "discount", mode="before")
    @classmethod
    def numeric_money(cls, value):
        if isinstance(value, bool):
            raise ValueError("Enter a decimal amount.")
        return value


class InvoiceIdentity(Input):
    request_id: UUID
    invoice_number: str = Field(min_length=1, max_length=120)
    invoice_date: date

    @field_validator("invoice_date", mode="before")
    @classmethod
    def date_only(cls, value):
        if not isinstance(value, str) or len(value) != 10:
            raise ValueError("Enter an ISO invoice date.")
        return value

    @field_validator("invoice_number")
    @classmethod
    def exact_number(cls, value):
        if value != value.strip() or not value:
            raise ValueError("Enter a nonblank invoice number without surrounding whitespace.")
        return value


class InvoiceInput(InvoiceIdentity):
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    lines: list[BilledLine] = Field(min_length=1, max_length=100)

    @model_validator(mode="after")
    def unique_allocations(self):
        if len({line.receipt_line_id for line in self.lines}) != len(self.lines):
            raise ValueError("Use one invoice line per receipt line.")
        return self


class InvoiceEdit(InvoiceInput, Change):
    pass


class CreditedLine(Input):
    original_line_id: UUID
    quantity: Quantity


class CreditInput(InvoiceIdentity):
    reason: str = Field(min_length=1, max_length=500)
    lines: list[CreditedLine] = Field(min_length=1, max_length=100)

    @model_validator(mode="after")
    def valid_credit(self):
        if not self.reason.strip() or len({line.original_line_id for line in self.lines}) != len(self.lines):
            raise ValueError("Enter a credit reason and distinct original invoice lines.")
        return self


def currency_quantum(currency):
    if currency not in CURRENCY_SCALES:
        raise HTTPException(422, "The order currency has no supported minor-unit rule.")
    return Decimal(1).scaleb(-CURRENCY_SCALES[currency])


def currency_round(value, quantum):
    return value.quantize(quantum, rounding=ROUND_HALF_UP)


def available_lines(session, order_id):
    corrected = corrected_by_receipt(session, order_id)
    billed = invoiced_by_receipt_line(session, order_id)
    rows = session.execute(select(GoodsReceiptLine, GoodsReceipt, PurchaseOrderLine).select_from(GoodsReceipt)
        .join(GoodsReceiptLine, GoodsReceiptLine.receipt_id == GoodsReceipt.id)
        .join(PurchaseOrderLine, PurchaseOrderLine.id == GoodsReceiptLine.order_line_id)
        .where(GoodsReceipt.order_id == order_id, GoodsReceipt.status == "posted", GoodsReceipt.corrects_id.is_(None))
        .order_by(GoodsReceipt.actual_date, GoodsReceipt.delivery_reference, GoodsReceiptLine.id))
    return {line.id: (line, receipt, ordered, line.quantity - corrected.get((receipt.id, ordered.id), 0), billed.get(line.id, 0))
            for line, receipt, ordered in rows}


def invoice_lines(session, invoice_id):
    return list(session.execute(select(PurchaseInvoiceLine, InvoiceReceiptAllocation)
        .join(InvoiceReceiptAllocation, InvoiceReceiptAllocation.invoice_line_id == PurchaseInvoiceLine.id)
        .where(PurchaseInvoiceLine.invoice_id == invoice_id).order_by(InvoiceReceiptAllocation.receipt_line_id)))


def matching(quantity, unit_cost, receipt):
    _, _, ordered, received, billed = receipt
    differences = []
    if unit_cost != ordered.unit_cost:
        differences.append("Invoiced unit cost differs from the agreed order price.")
    if quantity > received - billed:
        differences.append("Quantity exceeds remaining billable receipts.")
    return differences


def invoice_data(invoice, lines, available):
    quantum = currency_quantum(invoice.currency)
    sign = -1 if invoice.credit_of_id else 1
    row_data = []
    sums = dict(subtotal=Decimal(0), tax=Decimal(0), discount=Decimal(0))
    fmt = lambda value: format(currency_round(value, quantum), "f")
    for line, allocation in lines:
        _, receipt, ordered, received, billed = available[allocation.receipt_line_id]
        subtotal = currency_round(line.unit_cost * allocation.quantity, quantum)
        differences = matching(allocation.quantity, line.unit_cost, available[allocation.receipt_line_id]) if invoice.status == "draft" else []
        row_data.append({"id": line.id, "receipt_line_id": allocation.receipt_line_id, "delivery_reference": receipt.delivery_reference,
                         "quantity": allocation.quantity, "unit_cost": fmt(line.unit_cost), "tax": fmt(line.tax),
                         "discount": fmt(line.discount), "agreed_unit_cost": format(ordered.unit_cost, "f"),
                         "quoted_unit_cost": ordered.terms.get("quoted_unit_cost"), "ordered_quantity": ordered.quantity,
                         "receipt_quantity": received, "net_invoiced_quantity": billed, "billable_quantity": received - billed,
                         "product": ordered.terms["product"], "store": ordered.terms["store"], "discrepancies": differences})
        sums["subtotal"] += subtotal
        sums["tax"] += line.tax
        sums["discount"] += line.discount
    sums["total"] = sums["subtotal"] + sums["tax"] - sums["discount"]
    return {"id": invoice.id, "order_id": invoice.order_id, "supplier_id": invoice.supplier_id,
            "invoice_number": invoice.invoice_number, "invoice_date": invoice.invoice_date.isoformat(),
            "status": invoice.status, "revision": invoice.revision, "currency": invoice.currency,
            "credit_of_id": invoice.credit_of_id, "reason": invoice.reason, "posted_at": timestamp(invoice.posted_at),
            "lines": row_data, "totals": {key: fmt(sign * value) for key, value in sums.items()},
            "matching_status": ("discrepancy" if any(row["discrepancies"] for row in row_data) else "matched")}


def render_invoice(session, invoice):
    order = order_row(session, invoice.order_id)
    return order, invoice_data(invoice, invoice_lines(session, invoice.id), available_lines(session, order.id))


def invoice_row(session, order, invoice_id):
    invoice = session.get(PurchaseInvoice, str(invoice_id))
    if invoice is None or invoice.order_id != order.id:
        raise HTTPException(404, "Invoice not found for this order.")
    return invoice


def check_date(day):
    if day > utc_now().date():
        raise HTTPException(422, "Invoice date cannot be in the future.")


def update_lines(session, order, invoice, body, existing=()):
    check_date(body.invoice_date)
    if body.currency != order.currency:
        raise HTTPException(422, "Invoice currency must match the purchase order.")
    quantum = currency_quantum(body.currency)
    available = available_lines(session, order.id)
    for billed in body.lines:
        if str(billed.receipt_line_id) not in available:
            raise HTTPException(422, "Choose a posted original receipt line from this order.")
        if any(amount != currency_round(amount, quantum) for amount in (billed.unit_cost, billed.tax, billed.discount)):
            raise HTTPException(422, "Invoice amounts exceed the currency's minor-unit precision.")
        if billed.discount > billed.unit_cost * billed.quantity:
            raise HTTPException(422, "Discount cannot exceed the line subtotal.")
        if billed.quantity > available[str(billed.receipt_line_id)][3] - available[str(billed.receipt_line_id)][4]:
            raise HTTPException(422, "Quantity exceeds remaining billable receipts.")
    if existing:
        ids = [line.id for line, _ in existing]
        session.execute(delete(InvoiceReceiptAllocation).where(InvoiceReceiptAllocation.invoice_line_id.in_(ids)))
        session.execute(delete(PurchaseInvoiceLine).where(PurchaseInvoiceLine.id.in_(ids)))
    new = []
    for billed in body.lines:
        receipt_key = str(billed.receipt_line_id)
        line = PurchaseInvoiceLine(id=str(uuid4()), invoice_id=invoice.id, order_line_id=available[receipt_key][2].id,
                                   unit_cost=billed.unit_cost, tax=billed.tax, discount=billed.discount)
        new.append((line, InvoiceReceiptAllocation(invoice_line_id=line.id, receipt_line_id=receipt_key, quantity=billed.quantity)))
    session.add_all(line for line, _ in new)
    session.flush()
    session.add_all(allocation for _, allocation in new)


def credit_amount(value, quantity, prior, original, quantum):
    return (currency_round(value * (prior + quantity) / original, quantum)
            - currency_round(value * prior / original, quantum))


def post_credit(session, order, original, body):
    check_date(body.invoice_date)
    if original.status != "posted" or original.credit_of_id:
        raise HTTPException(409, "Credit an original posted invoice.")
    if body.invoice_date < original.invoice_date:
        raise HTTPException(422, "Credit date cannot predate the original invoice.")
    quantum = currency_quantum(original.currency)
    originals = {line.id: (line, allocation) for line, allocation in invoice_lines(session, original.id)}
    credited = dict(session.execute(select(PurchaseInvoiceLine.credit_of_line_id, func.sum(InvoiceReceiptAllocation.quantity))
        .join(InvoiceReceiptAllocation, InvoiceReceiptAllocation.invoice_line_id == PurchaseInvoiceLine.id)
        .where(PurchaseInvoiceLine.credit_of_line_id.in_(originals))
        .group_by(PurchaseInvoiceLine.credit_of_line_id)).all())
    note = PurchaseInvoice(id=str(uuid4()), order_id=order.id, supplier_id=order.supplier_id,
                           invoice_number=body.invoice_number, currency=original.currency, invoice_date=body.invoice_date,
                           status="posted", revision=1, credit_of_id=original.id, reason=body.reason.strip(), posted_at=utc_now())
    rows = []
    for item in body.lines:
        key = str(item.original_line_id)
        if key not in originals:
            raise HTTPException(422, "Credit lines must belong to the original invoice.")
        line, allocation = originals[key]
        prior = credited.get(key, 0)
        if prior + item.quantity > allocation.quantity:
            raise HTTPException(422, "Credit exceeds the original line's uncredited quantity.")
        credit = PurchaseInvoiceLine(id=str(uuid4()), invoice_id=note.id, order_line_id=line.order_line_id, credit_of_line_id=key,
            unit_cost=line.unit_cost, tax=credit_amount(line.tax, item.quantity, prior, allocation.quantity, quantum),
            discount=credit_amount(line.discount, item.quantity, prior, allocation.quantity, quantum))
        rows.append((credit, InvoiceReceiptAllocation(invoice_line_id=credit.id, receipt_line_id=allocation.receipt_line_id,
                                                       quantity=item.quantity)))
    session.add(note)
    session.flush()
    session.add_all(line for line, _ in rows)
    session.flush()
    session.add_all(allocation for _, allocation in rows)
    return note


def invoices_router(engine, read_only):
    def private():
        if read_only:
            raise HTTPException(403, "Purchase invoices are unavailable in the public demo.")

    router = APIRouter(prefix="/api/purchase-orders/{order_id}/invoices", tags=["Purchase invoices"],
                       dependencies=[Depends(private)])

    @router.get("")
    def catalog(order_id: UUID, offset: Annotated[int, Query(ge=0, le=100_000)] = 0):
        with Session(engine) as session:
            order = order_row(session, order_id)
            available = available_lines(session, order.id)
            rows = list(session.scalars(select(PurchaseInvoice).where(PurchaseInvoice.order_id == order.id)
                                       .order_by(PurchaseInvoice.created_at.desc(), PurchaseInvoice.id)
                                       .offset(offset).limit(51)))
            return {"rows": [invoice_data(row, invoice_lines(session, row.id), available) for row in rows[:50]],
                    "next_offset": offset + 50 if len(rows) > 50 else None,
                    "billable": [{"id": key, "delivery_reference": receipt.delivery_reference, **{
                        field: ordered.terms[field] for field in ("product", "store")}, "ordered_quantity": ordered.quantity,
                        "receipt_quantity": received, "net_invoiced_quantity": billed, "billable_quantity": received - billed,
                        "agreed_unit_cost": format(ordered.unit_cost, "f")}
                        for key, (_, receipt, ordered, received, billed) in available.items()]}

    @router.post("", status_code=201)
    def create(order_id: UUID, body: InvoiceInput):
        def operation(session):
            order = order_row(session, order_id, lock=True)
            invoice = PurchaseInvoice(id=str(uuid4()), order_id=order.id, supplier_id=order.supplier_id,
                                      invoice_number=body.invoice_number, invoice_date=body.invoice_date,
                                      currency=order.currency, status="draft", revision=1)
            session.add(invoice)
            session.flush()
            update_lines(session, order, invoice, body)
            return invoice
        return write_order(engine, body, "invoice_draft", str(order_id), operation, render=render_invoice)

    @router.put("/{invoice_id}")
    def edit(order_id: UUID, invoice_id: UUID, body: InvoiceEdit):
        def operation(session):
            order = order_row(session, order_id, lock=True)
            invoice = invoice_row(session, order, invoice_id)
            if invoice.status != "draft" or invoice.revision != body.expected_revision:
                raise HTTPException(409, "Only the current invoice draft can be edited.")
            update_lines(session, order, invoice, body, invoice_lines(session, invoice.id))
            invoice.invoice_number, invoice.invoice_date = body.invoice_number, body.invoice_date
            invoice.revision += 1
            return invoice
        return write_order(engine, body, "invoice_edited", [str(order_id), str(invoice_id)], operation, render=render_invoice)

    @router.post("/{invoice_id}/post")
    def post(order_id: UUID, invoice_id: UUID, body: Change):
        def operation(session):
            order = order_row(session, order_id, lock=True)
            invoice = invoice_row(session, order, invoice_id)
            if invoice.status != "draft" or invoice.revision != body.expected_revision:
                raise HTTPException(409, "Only the current invoice draft can be posted.")
            available = available_lines(session, order.id)
            differences = [difference for line, allocation in invoice_lines(session, invoice.id)
                           for difference in matching(allocation.quantity, line.unit_cost, available[allocation.receipt_line_id])]
            if differences:
                raise HTTPException(422, "Resolve invoice discrepancies before posting. " + " ".join(dict.fromkeys(differences)))
            invoice.status, invoice.posted_at = "posted", utc_now()
            invoice.revision += 1
            return invoice
        return write_order(engine, body, "invoice_posted", [str(order_id), str(invoice_id)], operation, render=render_invoice)

    @router.post("/{invoice_id}/credit", status_code=201)
    def credit(order_id: UUID, invoice_id: UUID, body: CreditInput):
        def operation(session):
            order = order_row(session, order_id, lock=True)
            return post_credit(session, order, invoice_row(session, order, invoice_id), body)

        return write_order(engine, body, "invoice_credit", [str(order_id), str(invoice_id)], operation, render=render_invoice)

    return router
