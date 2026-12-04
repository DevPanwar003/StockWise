"""Derive proposal evidence and revision from the current workspace."""
from sqlalchemy import select

from .alert_engine import AlertRules, observations
from .alert_models import Alert
from .command_center import DashboardRequest, dashboard_report
from .monitoring_models import MonitoringRun
from .replenishment_export import digest

ACTIONS = {
    "purchase": ("stockout", None, "Review a purchase for projected unmet demand", "replenishment"),
    "transfer": ("excess", None, "Review a transfer to the selected store", "replenishment"),
    "supplier": ("supplier_delay", None, "Review supplier delivery commitments", "insights"),
    "excess_stock": ("excess", "dead_stock", "Review disposition of excess or dead stock", "inventory-risk"),
    "model_review": ("demand_drift", "forecast_deterioration", "Review forecast validation and calibration", "model-lab"),
}


def series_report(session, engine, processed, artifacts, product, store, today):
    report = dashboard_report(DashboardRequest(product=product, store=store),
                              session, engine, processed, artifacts, False, True, True)
    if not report["dataset"] or report.get("limited"):
        return None
    row = next((row for row in report.get("rows", []) if (row["product"], row["store"]) == (product, store)), None)
    if row is None:
        return None
    recommendation = next((entry for entry in report["recommendations"]
                           if (entry["product"], entry["store"]) == (product, store)), None)
    signals = {name: evidence for name, state, _, evidence in observations(row, today, AlertRules()) if state is True}
    return report["dataset"]["version"], row, recommendation, signals


def candidate(session, engine, processed, artifacts, scope, now):
    source = series_report(session, engine, processed, artifacts, scope.product, scope.store, now.date())
    if source is None:
        return None
    version, row, recommendation, signals = source
    signal, alternate, action, module = ACTIONS[scope.kind]
    category = signal if signal in signals else alternate
    if category not in signals:
        return None
    finding = signals[category]
    criteria = {"source": row["supply_revision"], "signal": category, "finding": finding}
    if scope.kind in ("purchase", "transfer", "excess_stock") and (
        not row["stock_observed"] or row["stock_source"] == "simulated" or row["stock"] is None
    ):
        return None
    impact = finding["impact"]
    assumptions = ["Approval records intent only. Recheck source workflows before acting."]
    if scope.kind == "transfer":
        target = series_report(session, engine, processed, artifacts, scope.product, scope.destination_store, now.date())
        if (target is None or target[0] != version or not target[1]["stock_observed"] or
                target[1]["stock_source"] == "simulated" or "stockout" not in target[3]):
            return None
        criteria["recipient"] = {"revision": target[1]["supply_revision"], "finding": target[3]["stockout"]}
        impact = {"value": min(row["excess"], target[1]["unmet"]), "unit": "potentially matched units", "estimated": True}
        assumptions.append("Confirm compatible units, donor reserves, transit, capacity and costs in Replenishment.")
    if scope.kind == "purchase":
        assumptions.append("Unmet units estimate exposure. Determine order quantities, terms and budget in Replenishment.")
    alerts = session.scalars(select(Alert).where(
        Alert.dataset_version == version, Alert.product == scope.product, Alert.store == scope.store,
        Alert.category == category, Alert.cleared_at.is_(None), Alert.status.in_(("open", "acknowledged")),
    ).order_by(Alert.occurrence.desc()).limit(1))
    criteria["alerts"] = [{"id": item.id, "occurrence": item.occurrence, "rules": item.evidence.get("rules")} for item in alerts]
    topic = {"purchase": "shortage", "transfer": "excess", "excess_stock": "excess", "model_review": "forecast"}.get(scope.kind)
    explanation = recommendation if recommendation and topic == recommendation["topic"] else None
    core = {"version": version, "scope": scope.model_dump(), "action": action, "module": module,
            "impact": impact, "assumptions": assumptions, "criteria": criteria, "recommendation": explanation}
    runs = session.scalars(select(MonitoringRun).where(MonitoringRun.status.in_(("succeeded", "partial")),
        MonitoringRun.result["version"].as_integer() == version).order_by(MonitoringRun.id.desc()).limit(20))
    relevant = next((run.id for run in runs if run.result.get("alerts")
                     and run.configuration.get("product") in (None, scope.product)
                     and run.configuration.get("store") in (None, scope.store)), None)
    return {"revision": digest(core), "evidence": core, "monitoring_run": relevant}
