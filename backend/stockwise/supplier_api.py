"""Supplier administration and exact-series quote lookup."""
from decimal import Decimal
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StringConstraints, field_validator, model_validator
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .artifact_paths import uuid_path
from .db import WorkspaceDataset
from .demand_api import get_active, load_index
from .entitlements import lock_usage
from .feature_api import feature_index
from .replenishment_export import digest
from .replenishment import MAX_UNIT_COST, ORDER_LIMIT, supplier_order_bounds
from .supplier_intelligence import CurrencyCode
from .supplier_models import DatasetStockMapping, StockItem, Supplier, SupplierItem

Code = Annotated[str, StringConstraints(min_length=1, max_length=120)]
Identifier = Annotated[str, StringConstraints(min_length=1, max_length=4096)]
Limit = Annotated[int, Field(strict=True, ge=1, le=ORDER_LIMIT)]
PAGE = 100


class StrictInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=False)

    @field_validator("*", mode="before")
    @classmethod
    def nonblank(cls, value):
        if isinstance(value, str) and not value.strip():
            raise ValueError("Enter a nonblank value.")
        return value


class SupplierInput(StrictInput):
    code: Code
    name: Annotated[str, StringConstraints(min_length=1, max_length=200)]
    archived: StrictBool = False


class MappingInput(StrictInput):
    version: Annotated[int, Field(strict=True, ge=1)]
    product: Identifier
    store: Identifier | None = None
    stock_code: Code
    create_stock_item: StrictBool


class TermsInput(StrictInput):
    stock_code: Code
    supplier_sku: Code
    unit: Annotated[str, StringConstraints(min_length=1, max_length=20, pattern=r"^[a-z][a-z0-9_-]*$")]
    currency: CurrencyCode
    unit_cost: Decimal | None = Field(None, ge=0, le=MAX_UNIT_COST, decimal_places=2, max_digits=8)
    pack_size: Limit
    minimum_order: Limit | None = None
    max_order: Annotated[int, Field(strict=True, ge=0, le=ORDER_LIMIT)] | None = None
    lead_days: Annotated[int, Field(strict=True, ge=1, le=365)] | None = None
    archived: StrictBool = False

    @field_validator("unit_cost", mode="before")
    @classmethod
    def reject_boolean_cost(cls, value):
        if isinstance(value, bool):
            raise ValueError("A quoted cost must be numeric.")
        return value

    @model_validator(mode="after")
    def feasible_pack(self):
        lower, upper = supplier_order_bounds(self.pack_size, self.minimum_order, self.max_order)
        if self.max_order != 0 and lower > upper:
            raise ValueError("The pack and minimum cannot be fulfilled within the maximum.")
        return self


def commit(session):
    try:
        session.commit()
    except IntegrityError as error:
        session.rollback()
        raise HTTPException(409, "This code, supplier SKU or stock mapping conflicts with an existing record.") from error


def supplier_data(row):
    return dict(id=row.id, code=row.code, name=row.name, archived=row.archived)


def terms_data(row, item, supplier):
    data = dict(id=row.id, supplier_id=supplier.id, supplier_name=supplier.name, stock_code=item.code,
                supplier_sku=row.supplier_sku, unit=row.unit, currency=row.currency,
                unit_cost=format(row.unit_cost, ".2f") if row.unit_cost is not None else None,
                pack_size=row.pack_size, minimum_order=row.minimum_order, max_order=row.max_order,
                lead_days=row.lead_days, archived=row.archived)
    return {**data, "quote_revision": digest(data)}


def supplier_router(engine, processed, read_only):
    def private():
        if read_only:
            raise HTTPException(403, "Supplier management is unavailable in the public demo.")

    router = APIRouter(prefix="/api/suppliers", tags=["Suppliers"], dependencies=[Depends(private)])
    term_query = select(SupplierItem, StockItem, Supplier).join(StockItem).join(Supplier)

    @router.get("")
    def catalog(offset: Annotated[int, Query(ge=0, le=100_000)] = 0):
        with Session(engine) as session:
            rows = list(session.scalars(select(Supplier).order_by(Supplier.code).offset(offset).limit(PAGE + 1)))
            return {"rows": [supplier_data(row) for row in rows[:PAGE]],
                    "next_offset": offset + PAGE if len(rows) > PAGE else None}

    @router.post("", status_code=201)
    def create(body: SupplierInput):
        with Session(engine) as session:
            lock_usage(session)
            row = Supplier(id=str(uuid4()), **body.model_dump())
            session.add(row)
            commit(session)
            return supplier_data(row)

    @router.get("/terms")
    def applicable(version: Annotated[int, Query(ge=1)], product: Identifier, store: Identifier | None = None):
        if not product.strip() or (store is not None and not store.strip()):
            raise HTTPException(422, "Use nonblank exact identifiers.")
        with Session(engine) as session:
            dataset = get_active(engine, version, reader=session)
            mapping = session.get(DatasetStockMapping, (dataset.version, product, store or ""))
            if mapping is None:
                return {"rows": [], "stock_code": None, "limited": False}
            item = session.get(StockItem, mapping.stock_item_id)
            rows = list(session.execute(term_query.where(SupplierItem.stock_item_id == item.id,
                SupplierItem.archived.is_(False), Supplier.archived.is_(False))
                .order_by(Supplier.code, SupplierItem.supplier_sku).limit(PAGE + 1)))
            return {"rows": [terms_data(*row) for row in rows[:PAGE]], "stock_code": item.code,
                    "limited": len(rows) > PAGE}

    @router.post("/mappings", status_code=201)
    def create_mapping(body: MappingInput):
        with Session(engine) as session:
            # Serialize with an active-version switch on both supported database engines.
            session.execute(update(WorkspaceDataset).where(WorkspaceDataset.id == 1)
                            .values(active_version=WorkspaceDataset.active_version))
            dataset = get_active(engine, body.version, reader=session)
            load_index(dataset, processed)
            index = feature_index(uuid_path(processed, dataset.report_id, ".jsonl"))
            if (body.product, body.store) not in index.series:
                raise HTTPException(404, "No active sales series matches the exact product and store.")
            item = session.scalar(select(StockItem).where(StockItem.code == body.stock_code))
            if body.create_stock_item:
                if item:
                    raise HTTPException(409, "This stock code already exists. Explicitly select the existing code to link it.")
                item = StockItem(id=str(uuid4()), code=body.stock_code)
                session.add(item)
                try:
                    session.flush()
                except IntegrityError as error:
                    session.rollback()
                    raise HTTPException(409, "This stock code already exists.") from error
            elif item is None:
                raise HTTPException(404, "The specified existing stock code was not found.")
            session.add(DatasetStockMapping(dataset_version=body.version, product=body.product,
                                             store_key=body.store or "", stock_item_id=item.id))
            commit(session)
            return dict(version=body.version, product=body.product, store=body.store, stock_code=item.code)

    @router.put("/{supplier_id}")
    def replace(supplier_id: UUID, body: SupplierInput):
        with Session(engine) as session:
            lock_usage(session)
            row = session.get(Supplier, str(supplier_id))
            if row is None:
                raise HTTPException(404, "Supplier not found.")
            for field, value in body.model_dump().items():
                setattr(row, field, value)
            commit(session)
            return supplier_data(row)

    @router.get("/{supplier_id}/items")
    def terms_list(supplier_id: UUID, offset: Annotated[int, Query(ge=0, le=100_000)] = 0):
        with Session(engine) as session:
            if session.get(Supplier, str(supplier_id)) is None:
                raise HTTPException(404, "Supplier not found.")
            rows = list(session.execute(term_query.where(SupplierItem.supplier_id == str(supplier_id))
                                        .order_by(SupplierItem.supplier_sku).offset(offset).limit(PAGE + 1)))
            return {"rows": [terms_data(*row) for row in rows[:PAGE]],
                    "next_offset": offset + PAGE if len(rows) > PAGE else None}

    def save_terms(supplier_id, body, terms_id=None):
        with Session(engine) as session:
            lock_usage(session)
            supplier = session.get(Supplier, str(supplier_id))
            if supplier is None:
                raise HTTPException(404, "Supplier not found.")
            if supplier.archived:
                raise HTTPException(409, "Restore the supplier before editing its terms.")
            item = session.scalar(select(StockItem).where(StockItem.code == body.stock_code))
            if item is None:
                raise HTTPException(404, "Stock code not found. Map an exact series first.")
            if item.unit is not None and item.unit != body.unit:
                raise HTTPException(409, "Supplier terms must use the unit recorded for this stock code.")
            if terms_id is None:
                row = SupplierItem(id=str(uuid4()), supplier_id=supplier.id, stock_item_id=item.id)
                session.add(row)
            else:
                row = session.get(SupplierItem, str(terms_id))
                if row is None or row.supplier_id != supplier.id:
                    raise HTTPException(404, "Supplier terms not found.")
                if row.stock_item_id != item.id:
                    raise HTTPException(409, "Existing supplier terms cannot change stock identity.")
            for field, value in body.model_dump(exclude={"stock_code"}).items():
                setattr(row, field, value)
            commit(session)
            return terms_data(row, item, supplier)

    @router.post("/{supplier_id}/items", status_code=201)
    def add_terms(supplier_id: UUID, body: TermsInput):
        return save_terms(supplier_id, body)

    @router.put("/{supplier_id}/items/{terms_id}")
    def update_terms(supplier_id: UUID, terms_id: UUID, body: TermsInput):
        return save_terms(supplier_id, body, terms_id)

    return router
