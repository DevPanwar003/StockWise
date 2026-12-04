"""Evaluate existing evidence and persist alert occurrences without writing business state."""
from datetime import date
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select

from .alert_models import Alert, AlertEvent
from .replenishment_export import digest

SEVERITY = ("critical", "high", "medium", "low")
ACTIVE = ("open", "acknowledged")
ACTIONS = {
    "stockout": "Check on-hand and dated inbound in Inventory Risk, then review supply in Replenishment.",
    "excess": "Review forecast coverage and options for moving excess units in Inventory Risk.",
    "dead_stock": "Verify the zero-sales streak and review stock disposition in Insights.",
    "supplier_delay": "Review the outstanding order lines and confirm updated supplier promises.",
    "demand_drift": "Review demand changes and model validation in Model Lab.",
    "forecast_deterioration": "Compare recent errors and review calibration in Model Lab.",
    "stale_evidence": "Refresh stock counts and confirm the current series forecast.",
    "purchasing_risk": "Reconcile snapshot inbound with open purchase orders before planning.",
}
MODULES = {"stockout": "inventory-risk", "excess": "inventory-risk", "dead_stock": "insights",
           "supplier_delay": "replenishment", "demand_drift": "model-lab", "forecast_deterioration": "model-lab",
           "stale_evidence": "data-center", "purchasing_risk": "replenishment"}


class AlertRules(BaseModel):
    model_config = ConfigDict(extra="forbid")
    critical_stockout_days: int = Field(2, strict=True, ge=1, le=30)
    high_unmet_units: int = Field(25, strict=True, ge=1, le=1_000_000)
    high_delay_days: int = Field(7, strict=True, ge=1, le=365)
    stale_days: int = Field(30, strict=True, ge=1, le=365)


def observations(row, today, rules):
    def age(field):
        value = row.get(field)
        return (today - date.fromisoformat(value)).days if value else None

    assessment_age = age("assessment_date")
    stock_age = age("stock_date")
    model_age = age("forecast_origin")
    stale = (not row["stock_observed"] or not row["forecast_ready"] or
             any(value is None or value < 0 or value > rules.stale_days for value in (assessment_age, stock_age, model_age)))
    current = assessment_age is not None and 0 <= assessment_age <= rules.stale_days and row["stock_source"] != "simulated"
    unmet, excess, delay = row["unmet"], row["excess"], row["overdue_days"]
    first = row["first_unmet_day"]
    common = {"stock_date": row["stock_date"], "forecast_origin": row["forecast_origin"],
              "assessment_date": row["assessment_date"], "stock_source": row["stock_source"]}

    def issue(category, signal, severity, value=None, unit=None, estimated=False, **more):
        return category, signal, severity, {**common, **more, "impact":
            {"value": value, "unit": unit, "estimated": estimated} if value is not None else None}

    yield issue("stockout", unmet > 0 if current and unmet is not None else None,
                "critical" if first is not None and first <= rules.critical_stockout_days else
                "high" if unmet is not None and unmet >= rules.high_unmet_units else "medium",
                unmet, "projected unmet units", True, first_unmet_day=first)
    yield issue("excess", excess > 0 if current and excess is not None else None,
                "medium" if excess and excess >= rules.high_unmet_units else "low",
                excess, "estimated excess units", True)
    yield issue("dead_stock", "dead_stock" in row["flags"] if current and row["stock_observed"] and row["dead_evidence"] else None,
                "medium", row["stock"], "observed on-hand units")
    yield issue("supplier_delay", delay > 0 if delay is not None else None,
                "high" if delay is not None and delay >= rules.high_delay_days else "medium",
                max(0, delay) if delay is not None else None, "days overdue")
    demand_age = age("demand_observed_through")
    for category, names, severity in (("demand_drift", ("demand", "intermittency"), "medium"),
                                      ("forecast_deterioration", ("error", "bias"), "high")):
        statuses = {name: row["monitoring"].get(name, {}).get("status") for name in names}
        state = (True if "detected" in statuses.values() else
                 False if all(value == "clear" for value in statuses.values()) else None)
        if category == "demand_drift" and demand_age is not None:
            if not 0 <= demand_age <= rules.stale_days:
                state = None
        elif not current or model_age is None or not 0 <= model_age <= rules.stale_days:
            state = None
        yield issue(category, state, severity, monitoring=statuses,
                    demand_observed_through=row.get("demand_observed_through"))
    yield issue("stale_evidence", stale, "medium", stock_age_days=stock_age, forecast_age_days=model_age,
                forecast_ready=row["forecast_ready"], stock_observed=row["stock_observed"])
    yield issue("purchasing_risk", row["purchasing_overlap"], "medium")


def append_event(session, alert, prior, actor, reason, evidence, now):
    session.add(AlertEvent(alert_id=alert.id, prior=prior, state=alert.status, actor=actor,
                           reason=reason, evidence=evidence, created_at=now))


def evaluate(session, version, rows, rules, now):
    candidates = {}
    for row in rows:
        for category, signal, severity, evidence in observations(row, now.date(), rules):
            identity = digest([version, row["product"], row["store"], category])
            candidates[identity] = (row, category, signal, severity,
                                    {**evidence, "rules": rules.model_dump()})
    existing = {}
    if candidates:
        latest = (select(Alert.identity, func.max(Alert.occurrence).label("occurrence"))
                  .where(Alert.identity.in_(candidates)).group_by(Alert.identity).subquery())
        records = session.scalars(select(Alert).join(latest, (Alert.identity == latest.c.identity) &
                                                               (Alert.occurrence == latest.c.occurrence)))
        for alert in records:
            existing.setdefault(alert.identity, alert)
    opened = resolved = 0
    for identity, (row, category, signal, severity, evidence) in candidates.items():
        alert = existing.get(identity)
        if signal is True:
            if alert is None or alert.cleared_at is not None:
                occurrence = alert.occurrence + 1 if alert else 1
                alert = Alert(id=str(uuid4()), identity=identity, occurrence=occurrence, dataset_version=version,
                              product=row["product"], store=row["store"], category=category, severity=severity,
                              status="open", evidence=evidence, opened_at=now, last_seen=now)
                session.add(alert)
                session.flush()
                append_event(session, alert, None, "evaluation", "Condition detected.", evidence, now)
                opened += 1
            elif alert.status in ACTIVE:
                alert.severity, alert.evidence, alert.last_seen = severity, evidence, now
        elif signal is False and alert and alert.cleared_at is None:
            prior = alert.status
            alert.cleared_at = now
            if prior in ACTIVE:
                alert.status = "resolved"
                resolved += 1
            append_event(session, alert, prior, "evaluation", "Current evidence cleared the condition.", evidence, now)
    return {"evaluated_series": len(rows), "opened": opened, "resolved": resolved}
