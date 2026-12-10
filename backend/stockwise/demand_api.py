from contextlib import nullcontext
from functools import lru_cache
from pathlib import Path

from fastapi import APIRouter, HTTPException, Response
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from .artifact_paths import uuid_path
from .db import DatasetVersion, WorkspaceDataset
from .demand import (OptionsRequest, ReportRequest, RowsRequest, analyze, dimension_options,
                     index_sales, inspect_rows)


def get_active(engine: Engine, expected: int | None = None, *, reader: Session | None = None) -> DatasetVersion | None:
    with (Session(engine) if reader is None else nullcontext(reader)) as session:
        dataset = session.scalar(
            select(DatasetVersion).join(WorkspaceDataset, WorkspaceDataset.active_version == DatasetVersion.version)
            .where(WorkspaceDataset.id == 1)
        )
    if expected is not None and (dataset is None or expected != dataset.version):
        raise HTTPException(409, "The active dataset changed. Refresh analytics to continue.")
    return dataset


def load_index(dataset: DatasetVersion | None, processed: Path):
    if dataset is None or not dataset.report_id or not dataset.mapping or not dataset.activated_at:
        raise HTTPException(503, "The active version has no validated sales artifact.")
    try:
        return index_sales(uuid_path(processed, dataset.report_id, ".jsonl"))
    except FileNotFoundError as error:
        raise HTTPException(503, "The active version's processed file is unavailable.") from error


@lru_cache(maxsize=8)
def report_for_artifact(path: Path, controls: str) -> dict:
    # Paths include workspace storage and an immutable validation revision.
    return analyze(index_sales(path), ReportRequest.model_validate_json(controls))


def demand_router(engine: Engine, processed: Path) -> APIRouter:
    router = APIRouter(prefix="/api/analytics/demand", tags=["Demand Analytics"])

    @router.post("")
    def report(body: ReportRequest, response: Response):
        response.headers["Cache-Control"] = "no-store"
        dataset = get_active(engine)
        if dataset is None:
            return {"dataset": None, "report": None}
        index = load_index(dataset, processed)
        return {
            "dataset": {
                "version": dataset.version, "filename": dataset.filename,
                "date_min": index.dates[0], "date_max": index.dates[-1],
                "excluded": index.excluded, "price_mapped": "price" in dataset.mapping,
                "store_mapped": "store_id" in dataset.mapping, "category_mapped": "category" in dataset.mapping,
            },
            "report": report_for_artifact(uuid_path(processed, dataset.report_id, ".jsonl"), body.model_dump_json()),
        }

    @router.post("/options")
    def options(body: OptionsRequest, response: Response):
        response.headers["Cache-Control"] = "no-store"
        return dimension_options(load_index(get_active(engine, body.version), processed), body)

    @router.post("/records")
    def records(body: RowsRequest, response: Response):
        response.headers["Cache-Control"] = "no-store"
        return inspect_rows(load_index(get_active(engine, body.version), processed), body)

    return router
