from pathlib import Path

from fastapi import APIRouter, Response
from sqlalchemy import Engine

from .demand import Filters
from .demand_api import get_active, load_index
from .statistical import analyze


def statistical_router(engine: Engine, processed: Path) -> APIRouter:
    router = APIRouter(prefix="/api/analytics/statistical", tags=["Statistical Intelligence"])

    @router.post("")
    def report(body: Filters, response: Response):
        response.headers["Cache-Control"] = "no-store"
        dataset = get_active(engine)
        if dataset is None:
            return {"dataset": None, "sections": []}
        index = load_index(dataset, processed)
        mapping = dataset.mapping or {}
        return {
            "dataset": {"version": dataset.version, "filename": dataset.filename, "date_min": index.dates[0],
                        "date_max": index.dates[-1], "excluded": index.excluded,
                        "store_mapped": "store_id" in mapping, "category_mapped": "category" in mapping},
            "sections": analyze(index, body, mapping),
        }

    return router

