"""Transactional purchase order drafts and lifecycle, without inventory side effects."""
from datetime import date
from sqlite3 import SQLITE_BUSY, SQLITE_LOCKED
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import case, delete, func, select
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session

from .db import timestamp, utc_now
from .demand_api import get_active
from .purchase_models import PurchaseOrder, PurchaseOrderLine, PurchasingEvent
from .receipt_models import GoodsReceipt, GoodsReceiptLine, InventoryMovement
from .replenishment import MAX_UNIT_COST, ORDER_LIMIT, supplier_order_bounds
from .replenishment_export import digest
from .supplier_models import DatasetStockMapping, Supplier, SupplierItem

OrderStatus = Literal["draft", "issued", "partially_received", "received", "cancelled"]
Cost = Annotated[Decimal, Field(ge=0, le=MAX_UNIT_COST, max_digits=8, decimal_places=2)]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class OrderLineInput(Input):
    term_id: UUID
    promised_date: date
    quantity: Annotated[int, Field(strict=True, ge=1, le=ORDER_LIMIT)]
    unit_cost: Cost | None = None

    @field_validator("unit_cost", "promised_date", mode="before")
    @classmethod
    def exact_evidence(cls, value, info):
        if isinstance(value, bool) or (info.field_name == "promised_date" and
                                       (not isinstance(value, (str, date)) or isinstance(value, str) and len(value) != 10)):
            raise ValueError("Enter a decimal cost and an ISO calendar date.")
        return value


class NewOrder(Input):
    request_id: UUID
    order_number: str = Field(min_length=1, max_length=120)
    supplier_id: UUID
    currency: str = Field(pattern=r"^[A-Z]{3}$")

    @field_validator("order_number")
    @classmethod
    def valid_number(cls, value):
        if value != value.strip() or not value:
            raise ValueError("Enter an order number without surrounding whitespace.")
        return value


class ManualOrder(NewOrder):
    version: Annotated[int, Field(strict=True, ge=1)]
    lines: list[OrderLineInput] = Field(min_length=1, max_length=100)


class ConversionLine(Input):
    term_id: UUID
    promised_date: date

    @field_validator("promised_date", mode="before")
    @classmethod
    def exact_date(cls, value):
        if not isinstance(value, str) or len(value) != 10:
            raise ValueError("Enter an ISO calendar date.")
        return value


class ConversionInput(NewOrder):
    lines: list[ConversionLine] = Field(min_length=1, max_length=100)


class Change(Input):
    request_id: UUID
    expected_revision: Annotated[int, Field(strict=True, ge=1)]


class EditOrder(Change):
    lines: list[OrderLineInput] = Field(min_length=1, max_length=100)


class Transition(Change):
    action: Literal["issue", "cancel"]


def order_row(session, order_id, lock=False):
    query = select(PurchaseOrder).where(PurchaseOrder.id == str(order_id))
    order = session.scalar(query.with_for_update() if lock else query)
    if order is None:
        raise HTTPException(404, "Purchase order not found.")
    return order


def order_lines(session, order):
    return list(session.scalars(select(PurchaseOrderLine).where(PurchaseOrderLine.order_id == order.id)
                                .order_by(PurchaseOrderLine.stock_item_id)))


def received_by_line(session, order_id):
    return dict(session.execute(
        select(GoodsReceiptLine.order_line_id, func.sum(InventoryMovement.quantity_delta))
        .join(InventoryMovement).join(GoodsReceipt)
        .where(GoodsReceipt.order_id == order_id)
        .group_by(GoodsReceiptLine.order_line_id)
    ).all())


def delivery_state(order, lines, received):
    recorded = sum(received.values())
    if order.status != "issued" or not recorded:
        return order.status
    return "received" if recorded == sum(line.quantity for line in lines) else "partially_received"


def order_data(session, order, lines):
    received = received_by_line(session, order.id)
    details = [{"id": line.id, "term_id": line.supplier_item_id, "quantity": line.quantity,
                "unit_cost": format(line.unit_cost, ".2f"), "promised_date": line.promised_date.isoformat(),
                "received_quantity": received.get(line.id, 0),
                "outstanding_quantity": 0 if order.status == "cancelled" else line.quantity - received.get(line.id, 0),
                "cancelled_quantity": line.quantity - received.get(line.id, 0) if order.status == "cancelled" else 0,
                **line.terms} for line in lines]
    return {"id": order.id, "order_number": order.order_number, "supplier_id": order.supplier_id,
            "supplier": order.supplier_snapshot, "dataset_version": order.dataset_version,
            "status": delivery_state(order, lines, received), "revision": order.revision, "currency": order.currency,
            "source_plan_id": order.source_plan_id, "created_at": timestamp(order.created_at),
            "lines": details, "total": format(sum(line.unit_cost * line.quantity for line in lines), ".2f")}


def replay(session, key, fingerprint):
    event = session.scalar(select(PurchasingEvent).where(PurchasingEvent.request_key == key))
    if event:
        if event.request_hash != fingerprint:
            raise HTTPException(409, "This request ID was already used with different inputs.")
        return event.response
    return None


def write_order(engine, body, kind, target, operation, *, repeatable=False, render=None):
    key = str(body.request_id)
    fingerprint = digest([kind, target, body.model_dump(mode="json")])
    try:
        with Session(engine) as session:
            if engine.dialect.name == "sqlite":
                session.connection().exec_driver_sql("BEGIN IMMEDIATE")
            elif repeatable:
                session.connection(execution_options={"isolation_level": "REPEATABLE READ"})
            cached = replay(session, key, fingerprint)
            if cached is not None:
                return cached
            written = operation(session)
            session.flush()
            if render is None:
                order, result = written, order_data(session, written, order_lines(session, written))
            else:
                order, result = render(session, written)
            session.add(PurchasingEvent(id=str(uuid4()), order_id=order.id, kind=kind, request_key=key,
                                        request_hash=fingerprint, response=result))
            session.commit()
            return result
    except (IntegrityError, HTTPException, DBAPIError) as error:
        retryable = (isinstance(error, IntegrityError) or
                     isinstance(error, HTTPException) and error.status_code == 409 or
                     isinstance(error, DBAPIError) and (
                         getattr(error.orig, "sqlstate", None) in ("40001", "40P01") or
                         getattr(error.orig, "sqlite_errorcode", 0) & 255 in (SQLITE_BUSY, SQLITE_LOCKED)))
        if not retryable:
            raise
        with Session(engine) as session:
            cached = replay(session, key, fingerprint)
        if cached is not None:
            return cached
        if isinstance(error, HTTPException):
            raise
        raise HTTPException(409, "A duplicate order number, plan or concurrent change prevented this write.") from error


def require_active_supplier(session, supplier_id):
    supplier = session.get(Supplier, str(supplier_id), with_for_update=True)
    if not supplier or supplier.archived:
        raise HTTPException(422, "Select an active supplier.")
    return supplier


def check_quantity(quantity, terms):
    pack = terms["pack_size"]
    lower, upper = supplier_order_bounds(pack, terms["minimum_order"], terms["max_order"])
    if quantity % pack or not lower <= quantity <= upper:
        raise HTTPException(422, "Quantity conflicts with the frozen pack, minimum or maximum order terms.")


def select_terms(session, order, ids):
    if not ids:
        return {}
    query = (select(SupplierItem, DatasetStockMapping).join(DatasetStockMapping,
             SupplierItem.stock_item_id == DatasetStockMapping.stock_item_id)
             .where(SupplierItem.id.in_(ids), DatasetStockMapping.dataset_version == order.dataset_version,
                    SupplierItem.supplier_id == order.supplier_id, SupplierItem.currency == order.currency,
                    SupplierItem.archived.is_(False), SupplierItem.unit == "each")
             .order_by(SupplierItem.id).with_for_update())
    terms = {term.id: (term, mapping) for term, mapping in session.execute(query)}
    if set(terms) != set(ids):
        raise HTTPException(422, "Each line needs active per-each supplier terms in the order currency and an exact stock mapping.")
    return terms


def populate_lines(session, order, requested, existing=(), plan_rows=None):
    ids = [str(item.term_id) for item in requested]
    if len(set(ids)) != len(ids):
        raise HTTPException(422, "A supplier term may appear only once per order.")
    frozen = {line.supplier_item_id: line for line in existing}
    terms = select_terms(session, order, [key for key in ids if key not in frozen])
    compiled, seen = [], set()
    for item in requested:
        key = str(item.term_id)
        old = frozen.get(key)
        if old:
            stock_id, snapshot, quote = old.stock_item_id, old.terms, old.unit_cost
        else:
            term, mapping = terms[key]
            stock_id, quote = term.stock_item_id, term.unit_cost
            snapshot = {"product": mapping.product, "store": mapping.store_key or None, "supplier_sku": term.supplier_sku,
                        "unit": term.unit, "pack_size": term.pack_size, "minimum_order": term.minimum_order,
                        "max_order": term.max_order, "lead_days": term.lead_days,
                        "quoted_unit_cost": format(quote, ".2f") if quote is not None else None}
        if stock_id in seen:
            raise HTTPException(422, "A stock item may appear only once per order.")
        seen.add(stock_id)
        if plan_rows is not None:
            row = plan_rows.pop((snapshot["product"], snapshot["store"]), None)
            if row is None or quote is None or row["cost"]["source"] != "configured" or Decimal(row["cost"]["cents"]) != quote * 100:
                raise HTTPException(422, "Each converted line must match the exact planned series and saved supplier quote. Selling-price proxies are ineligible.")
            if any(source["term_id"] != key for source in row.get("quote_sources", {}).values()):
                raise HTTPException(422, "The order terms must match the saved quote attached to the signed plan.")
            quantity, cost = row["planned_units"], quote
        else:
            quantity, cost = item.quantity, item.unit_cost if item.unit_cost is not None else quote
        if cost is None:
            raise HTTPException(422, "Enter an agreed unit cost or select priced terms.")
        check_quantity(quantity, snapshot)
        compiled.append(PurchaseOrderLine(id=str(uuid4()), order_id=order.id, stock_item_id=stock_id,
                        supplier_item_id=key, quantity=quantity, unit_cost=cost, promised_date=item.promised_date, terms=snapshot))
    if plan_rows:
        raise HTTPException(422, "Select supplier terms for every positive planned line.")
    if existing:
        session.execute(delete(PurchaseOrderLine).where(PurchaseOrderLine.order_id == order.id))
    session.add_all(compiled)


def create_order(session, body, version, *, source_plan_id=None, plan_rows=None):
    supplier = require_active_supplier(session, body.supplier_id)
    order = PurchaseOrder(id=str(uuid4()), order_number=body.order_number, supplier_id=supplier.id,
                          supplier_snapshot={"code": supplier.code, "name": supplier.name},
                          dataset_version=version, currency=body.currency, status="draft", revision=1,
                          source_plan_id=source_plan_id)
    session.add(order)
    session.flush()
    populate_lines(session, order, body.lines, plan_rows=plan_rows)
    return order


def purchase_router(engine, read_only):
    def private():
        if read_only:
            raise HTTPException(403, "Purchase orders are unavailable in the public demo.")

    router = APIRouter(prefix="/api/purchase-orders", dependencies=[Depends(private)], tags=["Purchase orders"])

    @router.get("")
    def catalog(status: OrderStatus | None = None, offset: Annotated[int, Query(ge=0, le=100_000)] = 0):
        with Session(engine) as session:
            ordered = (select(PurchaseOrderLine.order_id.label("id"), func.sum(PurchaseOrderLine.quantity).label("quantity"))
                       .group_by(PurchaseOrderLine.order_id).subquery())
            received = (select(GoodsReceipt.order_id.label("id"), func.sum(InventoryMovement.quantity_delta).label("quantity"))
                        .select_from(GoodsReceipt)
                        .join(GoodsReceiptLine, GoodsReceiptLine.receipt_id == GoodsReceipt.id)
                        .join(InventoryMovement, InventoryMovement.receipt_line_id == GoodsReceiptLine.id)
                        .group_by(GoodsReceipt.order_id).subquery())
            state = case((PurchaseOrder.status != "issued", PurchaseOrder.status),
                         (received.c.quantity == ordered.c.quantity, "received"),
                         (received.c.quantity > 0, "partially_received"), else_="issued")
            query = (select(PurchaseOrder, state).outerjoin(ordered, ordered.c.id == PurchaseOrder.id)
                     .outerjoin(received, received.c.id == PurchaseOrder.id))
            if status:
                query = query.where(state == status)
            orders = list(session.execute(query.order_by(PurchaseOrder.created_at.desc(), PurchaseOrder.id)
                                          .offset(offset).limit(51)))
            rows = [{"id": order.id, "order_number": order.order_number, "supplier": order.supplier_snapshot,
                     "status": stage, "currency": order.currency} for order, stage in orders[:50]]
            return {"rows": rows, "next_offset": offset + 50 if len(orders) > 50 else None}

    @router.get("/{order_id}")
    def detail(order_id: UUID):
        with Session(engine) as session:
            order = order_row(session, order_id)
            result = order_data(session, order, order_lines(session, order))
            result["events"] = [{"kind": event.kind, "at": timestamp(event.created_at)} for event in session.scalars(
                select(PurchasingEvent).where(PurchasingEvent.order_id == order.id)
                .order_by(PurchasingEvent.created_at, PurchasingEvent.id))]
            return result

    @router.post("", status_code=201)
    def create(body: ManualOrder):
        def operation(session):
            get_active(engine, body.version, reader=session)
            return create_order(session, body, body.version)

        return write_order(engine, body, "created", None, operation)

    @router.put("/{order_id}")
    def edit(order_id: UUID, body: EditOrder):
        def operation(session):
            order = order_row(session, order_id, lock=True)
            if order.status != "draft" or order.revision != body.expected_revision:
                raise HTTPException(409, "Only the current draft revision can be edited.")
            require_active_supplier(session, order.supplier_id)
            populate_lines(session, order, body.lines, existing=order_lines(session, order))
            order.revision += 1
            return order

        return write_order(engine, body, "edited", str(order_id), operation)

    @router.post("/{order_id}/transition")
    def transition(order_id: UUID, body: Transition):
        def operation(session):
            order = order_row(session, order_id, lock=True)
            if order.revision != body.expected_revision or order.status == "cancelled":
                raise HTTPException(409, "The order revision or status changed. Refresh before continuing.")
            if body.action == "issue":
                if order.status != "draft":
                    raise HTTPException(409, "Only a draft can be issued.")
                require_active_supplier(session, order.supplier_id)
                lines = order_lines(session, order)
                if not lines or any(line.promised_date < utc_now().date() for line in lines):
                    raise HTTPException(422, "Issuing requires order lines with current or future promised dates.")
                for line in lines:
                    check_quantity(line.quantity, line.terms)
            elif delivery_state(order, order_lines(session, order), received_by_line(session, order.id)) == "received":
                raise HTTPException(409, "A fully received order has no outstanding commitment to cancel.")
            order.status = "issued" if body.action == "issue" else "cancelled"
            order.revision += 1
            return order

        return write_order(engine, body, "issued" if body.action == "issue" else "cancelled", str(order_id), operation)

    return router
