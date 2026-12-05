from functools import lru_cache
from pathlib import Path

from fastapi import APIRouter, HTTPException, Response
from sqlalchemy import Engine

from .artifact_paths import uuid_path
from .demand import index_sales
from .demand_api import get_active, load_index
from .features import FeatureRequest, HolidayCalendar, build_index, report, request_scope


@lru_cache(maxsize=2)
def feature_index(path: Path):
    return build_index(index_sales(path))


def feature_router(engine: Engine, processed: Path, calendar_path: Path | None) -> APIRouter:
    router = APIRouter(prefix="/api/features/studio", tags=["Feature Engineering Studio"])
    holidays = HolidayCalendar.load(calendar_path) if calendar_path else None

    @router.post("")
    def studio(body: FeatureRequest, response: Response):
        response.headers["Cache-Control"] = "no-store"
        dataset = get_active(engine, body.version)
        if dataset is None:
            return {"dataset": None, "report": None}
        load_index(dataset, processed)
        index = feature_index(uuid_path(processed, dataset.report_id, ".jsonl"))
        mapping = dataset.mapping or {}
        store_mapped = "store_id" in mapping
        try:
            scope = request_scope(index, body, store_mapped)
        except ValueError as error:
            raise HTTPException(422, str(error)) from error
        return {
            "dataset": {"version": dataset.version, "filename": dataset.filename,
                        "date_min": index.earliest, "date_max": index.latest, "store_mapped": store_mapped,
                        "holiday_calendar": {"start": holidays.start, "end": holidays.end} if holidays else None},
            "report": report(index, scope, body, mapping, holidays),
        }

    return router
