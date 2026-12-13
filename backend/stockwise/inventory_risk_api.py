from pathlib import Path
from typing import Literal

from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import Engine

from .demand_api import get_active
from .inventory_risk import HORIZON, evaluate
from .replenishment_api import evidence_reader, numeric_input
from .joint_safety_stock import JointOptions
from .replenishment_scope import ExactScope
from .safety_calibration import result as calibration_result
from .supply import MAX_SERIES, forecast_evidence, models_for, supply_context


class Assessment(BaseModel):
    version: int | None = Field(None, ge=1)
    lead_days: int = Field(7, ge=1, le=HORIZON)
    service_level: float = Field(.95, ge=.5, le=.999)
    estimate_stock: bool = False
    horizon: Literal[7, 14, 30] = HORIZON
    joint: JointOptions | None = None
    scope: str = Field("", max_length=4096)
    selection: ExactScope | None = None

    validate_numbers = field_validator("lead_days", "service_level", "horizon", mode="before")(numeric_input)


def assess_router(engine: Engine, processed: Path, artifacts: Path, *, read_only: bool = False) -> APIRouter:
    router = APIRouter(prefix="/api/inventory-risk", tags=["Inventory Risk"])

    @router.post("")
    def assessment(body: Assessment, response: Response):
        response.headers["Cache-Control"] = "no-store"
        if body.joint is not None and read_only:
            raise HTTPException(403, "Supplier history is unavailable in the public demo.")
        dataset = get_active(engine, body.version)
        if dataset is None:
            return {"dataset": None, "rows": [], "matching_series": 0, "limited": False}
        ctx = supply_context(dataset, processed, inventory_engine=engine)
        keys = ctx.keys(body.scope if body.selection is None else "")
        if body.selection is not None:
            keys = [key for key in keys if body.selection.matches(key)]
        context = {"dataset": ctx.metadata(), "matching_series": len(keys), "limited": len(keys) > MAX_SERIES,
                   "max_series": MAX_SERIES, "assumptions": body.model_dump(exclude={"version"})}
        if len(keys) > MAX_SERIES:
            return {**context, "rows": []}
        rows = []
        with evidence_reader(engine) as session:
            choices = models_for(session, dataset.version, keys, prefer_planning=True)
            for key in keys:
                stock = ctx.stock(key, body.estimate_stock)
                joint = {"joint_request": (session, body.joint, body.lead_days, 0, body.service_level)} if body.joint else {}
                predictions, errors, evidence, note = forecast_evidence(
                    ctx, key, choices.get(key), artifacts, max(body.horizon, body.lead_days),
                    ((body.lead_days,), body.service_level),
                    **joint)
                calibration = (evidence or {}).get("safety_calibration", {}).get(body.lead_days)
                if calibration is None:
                    calibration = calibration_result(body.lead_days, body.service_level, "A compatible current forecast is required for calibration.")
                risk = evaluate(stock, predictions, errors, ctx.assessment_day(key), body.lead_days, body.service_level,
                                body.horizon, calibration=calibration)
                rows.append({**risk, "product": key[0], "store": key[1], "category": ctx.inventory.categories.get(key),
                             "forecast_model": evidence, "forecast_note": note})
        return {**context, "rows": rows}

    return router
