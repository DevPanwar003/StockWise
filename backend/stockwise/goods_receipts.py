"""Order-linked receipts and corrections, isolated from snapshot authority."""
from datetime import date
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import Field, field_validator, model_validator
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from .db import timestamp, utc_now
from .ledger import validate_movements
from .invoice_balances import corrected_by_receipt, invoiced_by_receipt_line
from .purchase_models import PurchasingEvent
from .purchase_orders import Change, Input, order_lines, order_row, received_by_line, write_order
from .receipt_models import GoodsReceipt, GoodsReceiptLine, InventoryMovement
from .replenishment import ORDER_LIMIT


class ReceiptLine(Input):
    order_line_id: UUID
    quantity: Annotated[int, Field(strict=True, ge=1, le=ORDER_LIMIT)]


class ReceiptInput(Input):
    request_id: UUID
    delivery_reference: str = Field(min_length=1, max_length=120)
    actual_date: date
    lines: list[ReceiptLine] = Field(min_length=1, max_length=100)

    @field_validator("actual_date", mode="before")
    @classmethod
    def date_only(cls, value):
        if not isinstance(value, str) or len(value) != 10:
            raise ValueError("Enter an ISO calendar receipt date.")
        return value

    @field_validator("delivery_reference")
    @classmethod
    def nonblank_ref(cls, value):
        if not value or value != value.strip():
            raise ValueError("Enter a delivery reference without surrounding whitespace.")
        return value

    @model_validator(mode="after")
    def unique_lines(self):
        if len({line.order_line_id for line in self.lines}) != len(self.lines):
            raise ValueError("An order line may appear only once per receipt.")
        return self


class ReceiptEdit(ReceiptInput, Change):
    pass


class Correction(ReceiptInput):
    reason: str = Field(min_length=1, max_length=500)

    @field_validator("reason")
    @classmethod
    def nonblank_reason(cls, value):
        if not value.strip():
            raise ValueError("Explain why this receipt is being corrected.")
        return value.strip()


def receipt_row(session, order_id, receipt_id):
    receipt = session.get(GoodsReceipt, str(receipt_id))
    if receipt is None or receipt.order_id != order_id:
        raise HTTPException(404, "Receipt not found for this order.")
    return receipt


def receipt_lines(session, receipt):
    return list(session.scalars(select(GoodsReceiptLine).where(GoodsReceiptLine.receipt_id == receipt.id)
                                .order_by(GoodsReceiptLine.order_line_id)))


def receipt_data(receipt, lines):
    return {"id": receipt.id, "order_id": receipt.order_id, "delivery_reference": receipt.delivery_reference,
            "actual_date": receipt.actual_date.isoformat(), "status": receipt.status, "revision": receipt.revision,
            "corrects_id": receipt.corrects_id, "reason": receipt.reason, "posted_at": timestamp(receipt.posted_at),
            "lines": [{"id": line.id, "order_line_id": line.order_line_id, "quantity": line.quantity} for line in lines]}


def render_receipt(session, receipt):
    return order_row(session, receipt.order_id), receipt_data(receipt, receipt_lines(session, receipt))


def require_issued(session, order, day):
    if order.status != "issued":
        raise HTTPException(409, "Only an issued order can accept new deliveries.")
    issued_at = session.scalar(select(PurchasingEvent.created_at).where(
        PurchasingEvent.order_id == order.id, PurchasingEvent.kind == "issued"))
    if issued_at is None or not issued_at.date() <= day <= utc_now().date():
        raise HTTPException(422, "Actual receipt date must fall between issuance and today.")


def validate_delivery(session, order, lines):
    by_id = {line.id: line for line in order_lines(session, order)}
    received = received_by_line(session, order.id)
    for line in lines:
        key = str(line.order_line_id)
        ordered = by_id.get(key)
        if ordered is None:
            raise HTTPException(422, "Receipt lines must belong to this exact order.")
        if line.quantity > ordered.quantity - received.get(key, 0):
            raise HTTPException(422, "Receipt quantity exceeds the outstanding amount.")
    return by_id


def stage_lines(session, receipt, lines):
    rows = [GoodsReceiptLine(id=str(uuid4()), receipt_id=receipt.id, order_line_id=str(line.order_line_id),
                             quantity=line.quantity) for line in lines]
    session.add_all(rows)
    return rows


def post_movements(session, order, receipt, lines, by_id, sign):
    validate_movements(session, receipt.actual_date, {by_id[line.order_line_id].stock_item_id: sign * line.quantity for line in lines})
    receipt.status = "posted"
    receipt.posted_at = utc_now()
    order.revision += 1
    session.add_all(InventoryMovement(id=str(uuid4()), receipt_line_id=line.id,
        stock_item_id=by_id[line.order_line_id].stock_item_id, quantity_delta=sign * line.quantity,
        effective_date=receipt.actual_date, kind="receipt" if sign == 1 else "receipt_correction") for line in lines)


def receipts_router(engine, read_only):
    def private():
        if read_only:
            raise HTTPException(403, "Goods receipts are unavailable in the public demo.")

    router = APIRouter(prefix="/api/purchase-orders/{order_id}/receipts", tags=["Goods receipts"],
                       dependencies=[Depends(private)])

    @router.get("")
    def catalog(order_id: UUID, offset: Annotated[int, Query(ge=0, le=100_000)] = 0):
        with Session(engine) as session:
            order = order_row(session, order_id)
            rows = list(session.scalars(select(GoodsReceipt).where(GoodsReceipt.order_id == order.id)
                                       .order_by(GoodsReceipt.created_at.desc(), GoodsReceipt.id)
                                       .offset(offset).limit(51)))
            return {"rows": [receipt_data(row, receipt_lines(session, row)) for row in rows[:50]],
                    "next_offset": offset + 50 if len(rows) > 50 else None}

    @router.post("", status_code=201)
    def create(order_id: UUID, body: ReceiptInput):
        def operation(session):
            order = order_row(session, order_id, lock=True)
            require_issued(session, order, body.actual_date)
            validate_delivery(session, order, body.lines)
            receipt = GoodsReceipt(id=str(uuid4()), order_id=order.id, supplier_id=order.supplier_id,
                                   delivery_reference=body.delivery_reference, actual_date=body.actual_date,
                                   status="draft", revision=1)
            session.add(receipt)
            session.flush()
            stage_lines(session, receipt, body.lines)
            return receipt

        return write_order(engine, body, "receipt_draft", str(order_id), operation, render=render_receipt)

    @router.put("/{receipt_id}")
    def edit(order_id: UUID, receipt_id: UUID, body: ReceiptEdit):
        def operation(session):
            order = order_row(session, order_id, lock=True)
            receipt = receipt_row(session, order.id, receipt_id)
            if receipt.status != "draft" or receipt.revision != body.expected_revision:
                raise HTTPException(409, "Only the current receipt draft can be edited.")
            require_issued(session, order, body.actual_date)
            validate_delivery(session, order, body.lines)
            receipt.actual_date = body.actual_date
            receipt.delivery_reference = body.delivery_reference
            receipt.revision += 1
            session.execute(delete(GoodsReceiptLine).where(GoodsReceiptLine.receipt_id == receipt.id))
            stage_lines(session, receipt, body.lines)
            return receipt

        return write_order(engine, body, "receipt_edited", [str(order_id), str(receipt_id)], operation, render=render_receipt)

    @router.post("/{receipt_id}/post")
    def post(order_id: UUID, receipt_id: UUID, body: Change):
        def operation(session):
            order = order_row(session, order_id, lock=True)
            receipt = receipt_row(session, order.id, receipt_id)
            if receipt.status != "draft" or receipt.revision != body.expected_revision:
                raise HTTPException(409, "Only the current receipt draft can be posted.")
            require_issued(session, order, receipt.actual_date)
            lines = receipt_lines(session, receipt)
            by_id = validate_delivery(session, order, lines)
            receipt.revision += 1
            post_movements(session, order, receipt, lines, by_id, 1)
            return receipt

        return write_order(engine, body, "receipt_posted", [str(order_id), str(receipt_id)], operation, render=render_receipt)

    @router.post("/{receipt_id}/correct", status_code=201)
    def correct(order_id: UUID, receipt_id: UUID, body: Correction):
        def operation(session):
            order = order_row(session, order_id, lock=True)
            original = receipt_row(session, order.id, receipt_id)
            if original.status != "posted" or original.corrects_id is not None:
                raise HTTPException(409, "Correct an original posted delivery.")
            if not original.actual_date <= body.actual_date <= utc_now().date():
                raise HTTPException(422, "Correction date must fall between the original receipt and today.")
            original_lines = {line.order_line_id: line for line in receipt_lines(session, original)}
            corrections = corrected_by_receipt(session, order.id)
            billed = invoiced_by_receipt_line(session, order.id)
            for line in body.lines:
                key = str(line.order_line_id)
                source = original_lines.get(key)
                remaining = source.quantity - corrections.get((original.id, key), 0) if source else 0
                if line.quantity > remaining:
                    raise HTTPException(422, "Correction exceeds the remaining quantity of the original receipt.")
                if remaining - line.quantity < billed.get(source.id, 0):
                    raise HTTPException(409, "Credit the affected invoice quantities before correcting this receipt.")
            receipt = GoodsReceipt(id=str(uuid4()), order_id=order.id, supplier_id=order.supplier_id,
                                   delivery_reference=body.delivery_reference, actual_date=body.actual_date,
                                   status="posted", revision=1, corrects_id=original.id, reason=body.reason,
                                   posted_at=utc_now())
            session.add(receipt)
            session.flush()
            lines = stage_lines(session, receipt, body.lines)
            session.flush()
            post_movements(session, order, receipt, lines, {line.id: line for line in order_lines(session, order)}, -1)
            return receipt

        return write_order(engine, body, "receipt_corrected", [str(order_id), str(receipt_id)], operation, render=render_receipt)

    return router
