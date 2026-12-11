"""Reviewed bulk worksheets. A conflicting record blocks the complete batch."""

import re
from datetime import datetime
from typing import Literal
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import DateTime, ForeignKey, JSON, String, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Mapped, Session, mapped_column

from .artifact_paths import uuid_path
from .csv_data import DataError, shorten
from .db import Base, utc_now, timestamp
from .demand_api import get_active, load_index
from .entitlements import lock_usage, require_feature
from .feature_api import feature_index
from .integration_adapters import CSV
from .purchase_invoices import CURRENCY_SCALES
from .replenishment_export import digest
from .supplier_api import MappingInput, SupplierInput, TermsInput, commit
from .supplier_models import DatasetStockMapping, StockItem, Supplier, SupplierItem

Kind = Literal["products", "suppliers"]
PRODUCT_FIELDS = {"stock_code", "product_id", "store_id", "unit"}
SUPPLIER_FIELDS = {"supplier_code", "supplier_name", "stock_code", "supplier_sku", "unit", "currency",
                   "unit_cost", "pack_size", "minimum_order", "max_order", "lead_days"}
MAX_ROWS = 2000


class IntegrationImport(Base):
    __tablename__ = "integration_imports"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    kind: Mapped[str] = mapped_column(String(12))
    dataset_version: Mapped[int] = mapped_column(ForeignKey("dataset_versions.version"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    result: Mapped[dict] = mapped_column(JSON)


class Worksheet(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: int = Field(ge=1, strict=True)
    kind: Kind
    csv: str = Field(min_length=1, max_length=400_000)


class Apply(Worksheet):
    revision: str = Field(pattern=r"^[0-9a-f]{64}$")
    confirmed: Literal[True]


def cells(body):
    expected = PRODUCT_FIELDS if body.kind == "products" else SUPPLIER_FIELDS
    with CSV.open(body.csv) as (header, records):
        if set(header) != expected:
            raise DataError("Use the complete worksheet template with these columns: " + ", ".join(sorted(expected)) + ".")
        for count, (record, values) in enumerate(records, start=1):
            if count > MAX_ROWS:
                raise DataError(f"Split the worksheet into batches of at most {MAX_ROWS:,} records.")
            yield record, dict(zip(header, values, strict=True))


def integer(value):
    if not value:
        return None
    if not re.fullmatch(r"[0-9]{1,10}", value):
        raise DataError("Pack size, order limits and lead days must be whole numbers.")
    return int(value)


def product_row(session, version, row, series, seen):
    body = MappingInput(version=version, product=row["product_id"], store=row["store_id"] or None,
                        stock_code=row["stock_code"], create_stock_item=True)
    key = (body.product, body.store)
    code, unit = body.stock_code, row["unit"]
    if not re.fullmatch(r"[a-z][a-z0-9_-]{0,19}", unit):
        raise DataError("Enter an explicit unit code, such as each or box.")
    if key not in series:
        raise DataError("Product and store must exactly match the active sales version.")
    if key in seen["pairs"] or code in seen["codes"]:
        raise DataError("This exact product-store pair or stock code is repeated in the worksheet.")
    seen["pairs"].add(key)
    seen["codes"].add(code)
    item = session.scalar(select(StockItem).where(StockItem.code == code))
    mapping = session.get(DatasetStockMapping, (version, body.product, body.store or ""))
    if mapping and (item is None or mapping.stock_item_id != item.id):
        raise DataError("This product-store pair already has another stock code.")
    if item:
        conflicting_scope = session.scalar(select(DatasetStockMapping.stock_item_id).where(
            DatasetStockMapping.stock_item_id == item.id,
            (DatasetStockMapping.product != body.product) | (DatasetStockMapping.store_key != (body.store or ""))).limit(1))
        incompatible_terms = session.scalar(select(SupplierItem.id).where(SupplierItem.stock_item_id == item.id,
                                                                           SupplierItem.unit != unit).limit(1))
        if conflicting_scope or incompatible_terms or (item.unit is not None and item.unit != unit):
            raise DataError("The existing stock code belongs to another scope or has an incompatible unit.")
    if mapping and item.unit == unit:
        return None

    def apply():
        if item is None:
            new = StockItem(id=str(uuid4()), code=code, unit=unit)
            session.add(new)
            session.flush([new])
        else:
            item.unit = unit
            new = item
        if mapping is None:
            session.add(DatasetStockMapping(dataset_version=version, product=body.product,
                                            store_key=body.store or "", stock_item_id=new.id))
    return apply


def supplier_row(session, version, row, seen, suppliers):
    supplier_input = SupplierInput(code=row["supplier_code"], name=row["supplier_name"])
    body = TermsInput(stock_code=row["stock_code"], supplier_sku=row["supplier_sku"], unit=row["unit"],
                      currency=row["currency"], unit_cost=row["unit_cost"] or None, **{
                          field: integer(row[field]) for field in ("pack_size", "minimum_order", "max_order", "lead_days")})
    if body.currency not in CURRENCY_SCALES:
        raise DataError("Use a supported currency code.")
    key = (supplier_input.code, body.supplier_sku)
    if key in seen:
        raise DataError("This supplier and SKU are repeated in the worksheet.")
    seen.add(key)
    item = session.scalar(select(StockItem).join(DatasetStockMapping).where(
        StockItem.code == body.stock_code, DatasetStockMapping.dataset_version == version))
    if item is None or item.unit is None or item.unit != body.unit:
        raise DataError("Map this stock code in the product worksheet first and use its exact unit.")
    current = suppliers.get(supplier_input.code)
    if current is None:
        prior = session.scalar(select(Supplier).where(Supplier.code == supplier_input.code))
        supplier = prior or Supplier(id=str(uuid4()), **supplier_input.model_dump())
        current = suppliers[supplier_input.code] = (supplier, prior is None)
    supplier, is_new = current
    if supplier.name != supplier_input.name or supplier.archived:
        raise DataError("Supplier name conflicts with an existing row, or the supplier is archived.")
    terms = body.model_dump(exclude={"stock_code"})
    existing = None if is_new else session.scalar(select(SupplierItem).where(
        SupplierItem.supplier_id == supplier.id, SupplierItem.supplier_sku == body.supplier_sku))
    if existing:
        if existing.stock_item_id != item.id or any(getattr(existing, field) != value for field, value in terms.items()):
            raise DataError("This supplier SKU already has different saved terms. Review it in Supplier Management.")
        return None

    def apply():
        if is_new and supplier not in session:
            session.add(supplier)
            session.flush([supplier])
        session.add(SupplierItem(id=str(uuid4()), supplier_id=supplier.id, stock_item_id=item.id, **terms))
    return apply


def assess(session, engine, processed, body):
    dataset = get_active(engine, body.version, reader=session)
    series = None
    if body.kind == "products":
        load_index(dataset, processed)
        series = feature_index(uuid_path(processed, dataset.report_id, ".jsonl")).series
    seen = {"pairs": set(), "codes": set()} if body.kind == "products" else set()
    suppliers = {}
    changes, issues, samples = [], [], []
    total = reused = 0
    for record, row in cells(body):
        total += 1
        if len(samples) < 8:
            samples.append({"record": record, "values": {key: shorten(value) for key, value in row.items()}})
        try:
            operation = (product_row(session, body.version, row, series, seen) if series is not None
                         else supplier_row(session, body.version, row, seen, suppliers))
        except ValidationError as error:
            entry = error.errors(include_input=False, include_url=False)[0]
            issues.append({"record": record, "message": f"{'.'.join(map(str, entry['loc']))}: {entry['msg']}"})
        except DataError as error:
            issues.append({"record": record, "message": str(error)})
        else:
            if operation:
                changes.append(operation)
            else:
                reused += 1
    if not total:
        raise DataError("The worksheet contains no records.")
    return {"rows": total, "new_or_completed": len(changes), "unchanged": reused,
            "error_count": len(issues), "issues": issues[:100], "samples": samples}, changes


def integration_router(engine, processed):
    router = APIRouter(prefix="/api/integrations", tags=["Business integrations"])

    @router.get("/history")
    def history(offset: int = Query(0, ge=0, le=100_000)):
        with Session(engine) as session:
            rows = session.scalars(select(IntegrationImport).order_by(IntegrationImport.created_at.desc(),
                IntegrationImport.id).offset(offset).limit(26)).all()
            return {"rows": [{"id": row.id, "kind": row.kind, "dataset_version": row.dataset_version,
                              "created_at": timestamp(row.created_at), **row.result} for row in rows[:25]],
                    "next_offset": offset + 25 if len(rows) > 25 else None}

    @router.post("/preview")
    def preview(body: Worksheet):
        try:
            with Session(engine) as session:
                result, _ = assess(session, engine, processed, body)
                return {**result, "revision": digest([body.model_dump(), result])}
        except DataError as error:
            raise HTTPException(422, str(error)) from error

    @router.post("/apply")
    def apply(body: Apply):
        worksheet = Worksheet(version=body.version, kind=body.kind, csv=body.csv)
        identifier = digest(worksheet.model_dump())
        try:
            with Session(engine) as session:
                lock_usage(session)
                require_feature(session)
                previous = session.get(IntegrationImport, identifier)
                if previous:
                    return {"id": identifier, **previous.result, "replayed": True}
                result, changes = assess(session, engine, processed, worksheet)
                if result["error_count"] or digest([worksheet.model_dump(), result]) != body.revision:
                    raise HTTPException(409, "The reviewed worksheet is invalid or stale. Run preview again.")
                result.pop("samples")
                for change in changes:
                    change()
                session.add(IntegrationImport(id=identifier, kind=body.kind, dataset_version=body.version,
                                              created_at=utc_now(), result=result))
                commit(session)
                return {"id": identifier, **result, "replayed": False}
        except IntegrityError as error:
            raise HTTPException(409, "A stock mapping or supplier term changed. Preview the worksheet again.") from error
        except DataError as error:
            raise HTTPException(422, str(error)) from error

    return router
