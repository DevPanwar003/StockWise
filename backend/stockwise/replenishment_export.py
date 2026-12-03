"""Deterministic plan evidence and server-generated purchase CSVs."""
import hashlib
import hmac
import json
import math
import re
import unicodedata
from datetime import datetime, timezone

POLICY = "time-phased-exact-scope-v4"
COMPONENTS = ("dataset", "inventory", "inputs", "model", "forecast", "result")


def canonical(value):
    if isinstance(value, float) and not math.isfinite(value):
        # Preserve invalid evidence as evidence without emitting nonstandard JSON.
        return {"invalid_number": str(value)}
    if isinstance(value, dict):
        return {key: canonical(entry) for key, entry in value.items()}
    if isinstance(value, (list, tuple)):
        return [canonical(entry) for entry in value]
    return value


def encoded(value):
    return json.dumps(canonical(value), ensure_ascii=True, sort_keys=True, separators=(",", ":"),
                      allow_nan=False).encode("utf-8")


def digest(value):
    return hashlib.sha256(encoded(value)).hexdigest()


def sign(secret, receipt):
    return hmac.digest(secret, encoded(receipt), "sha256").hex()


def issue_receipt(secret, components):
    receipt = {"id": digest([POLICY, components]), "policy": POLICY, "components": components,
               "calculated_at": datetime.now(timezone.utc).isoformat()}
    return {**receipt, "signature": sign(secret, receipt)}


def csv_cell(value):
    if value is None:
        return ""
    if isinstance(value, bool):
        value = str(value).lower()
    if isinstance(value, (int, float)):
        return str(int(value)) if isinstance(value, float) and value.is_integer() else str(value)
    normalized = unicodedata.normalize("NFKC", value)
    if normalized.startswith(("\t", "\r", "\n")) or re.match(r"^[\s\x00-\x1f]*[=+\-@]", normalized):
        value = "'" + value
    return '"' + value.replace('"', '""') + '"'


def purchase_csv(plan, receipt):
    columns = (
        "as_of", "product", "store", "stock_units", "stock_source", "lead_days", "review_days", "target_service_level",
        "lead_demand", "review_demand", "safety_stock", "reorder_point", "target_inventory", "confirmed_inbound_by_receipt",
        "net_requirement", "prearrival_shortfall", "suggested_units", "order_units", "projected_at_receipt", "unit_cost",
        "cost_source", "order_cost", "urgency", "priority", "plan_status", "reason", "forecast_origin", "model_version",
        "inventory_source", "inbound_source", "purchase_feasibility", "confirmed_inbound_in_review", "inbound_note",
        "current_out_of_stock", "first_depletion_day_without_order", "first_unmet_day_without_order",
        "temporary_shortage_without_order", "planned_review_unmet_units", "planned_ending_stock",
        "planned_safety_stock_deficit", "calculated_at", "dataset_version", "inventory_snapshot_id", "inventory_snapshot_date",
        "forecast_model", "forecast_run_id", "plan_evidence_id", "replenishment_policy_version",
        "lead_buffer_method", "lead_buffer_horizon", "lead_buffer_evidence", "lead_buffer_usable_blocks",
        "protection_buffer_method", "protection_buffer_horizon", "protection_buffer_evidence",
        "protection_buffer_usable_blocks", "automatic_units", "manual_units", "budget_shortfall_units",
        "solver_status", "budget_basis", "quoted_cost_cents", "proxy_cost_cents", "budget_remaining_cents",
        "scope_mode", "scope_product", "scope_store", "scope_query", "ledger_stock_item_id", "ledger_revision", "ledger_cutoff",
    )
    dataset, assumptions = plan["dataset"], plan["assumptions"]
    selection = assumptions.get("selection") or {}
    summary = plan["summary"]
    snapshot = dataset.get("inventory_snapshot") or {}
    lines = [",".join(columns)]
    labels = {"uploaded": "Uploaded inventory", "manual": "Manually entered inventory",
              "simulated": "DEMO/SIMULATED inventory", "ledger": "Reconciled inventory ledger"}
    for row in plan["rows"]:
        if row["planned_units"] <= 0:
            continue
        stock, model = row["stock"], row["forecast_model"] or {}
        projection = row["planned_projection"] or {}
        cost, planned_cost = row["cost"]["cents"], row["planned_cost_cents"]
        lead, protection = row["lead_calibration"] or {}, row["protection_calibration"] or {}
        ledger = stock.get("source_kind") == "ledger"
        cells = (
            stock.get("assessment_date", dataset["as_of"]), row["product"], row["store"], stock["units"], stock["provenance"],
            assumptions["lead_days"], assumptions["review_days"], assumptions["service_level"],
            row["lead_time_demand"], row["review_demand"], row["safety_stock"], row["reorder_point"],
            row["target_inventory"], row["eligible_inbound"], row["needed_units"], row["prearrival_shortfall"],
            row["suggested_units"], row["planned_units"], row["projected_after_order"], cost / 100 if cost is not None else None,
            row["cost"]["source"], planned_cost / 100 if planned_cost is not None else None,
            row["urgency"], row["priority"], row["plan_status"], row["reason"], model.get("origin"), model.get("version"),
            labels.get(stock.get("source_kind"), "Sales CSV inventory"), row["inbound_source"], row["purchase_feasibility"],
            row["review_inbound"], row["inbound_note"], row["current_out_of_stock"], row["first_depletion_day"],
            row["first_unmet_day"], row["temporary_shortage"], projection.get("review_unmet_units"),
            projection.get("ending_stock"), projection.get("safety_stock_deficit"), receipt["calculated_at"],
            dataset["version"], stock.get("source_snapshot_id") if ledger else snapshot.get("id"),
            None if ledger else snapshot.get("snapshot_date"), model.get("name"), model.get("run_id"),
            receipt["id"], receipt["policy"],
            lead.get("method"), lead.get("horizon"), lead.get("evidence_digest"), lead.get("usable_blocks"),
            protection.get("method"), protection.get("horizon"), protection.get("evidence_digest"),
            protection.get("usable_blocks"), row["automatic_units"], row["manual_units"], row["budget_shortfall_units"],
            summary["optimization"], summary["budget_basis"], summary["quoted_cost_cents"], summary["proxy_cost_cents"],
            summary["budget_remaining_cents"], selection.get("kind", "search"), selection.get("product"),
            selection.get("store"), assumptions["scope"] or None,
            stock.get("ledger_stock_item_id"), stock.get("ledger_revision"), stock.get("ledger_cutoff"),
        )
        lines.append(",".join(map(csv_cell, cells)))
    return "\r\n".join(lines) + "\r\n"
