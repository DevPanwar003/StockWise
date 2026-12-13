"""Deterministic synthesis of already-computed, exact-series evidence."""
URGENCY = {"critical": 0, "high": 1, "medium": 2, "low": 3}
QUALITY = {"verified": 0, "estimated": 1, "limited": 2}


def recommend(key, classification, review, finance, policy, signals, supplier, currency, lead_days):
    stock = review["stock"]
    flags = review["flags"]
    unmet = finance["forecast_unmet_units"]
    first = finance["first_unmet_day"]
    simulated = stock.get("source_kind") == "simulated"
    warnings = list(review["notes"])
    evidence = {"on_hand_units": stock["units"], "snapshot_date": stock["source_date"],
                "stock_source": stock["source_kind"], "stock_provenance": stock.get("provenance"),
                "age_days": stock.get("source_age_days"), "forecast_units": review["forecast_units"],
                "forecast_status": review["forecast_status"], "abc": classification["abc"], "xyz": classification["xyz"],
                "observed_sales_days": review["observed_days"], "lead_days": lead_days,
                "first_unmet_day": first, "forecast_unmet_units": unmet, "excess_units": review["excess_units"],
                "confirmed_zero_days": review["zero_streak"], "monitoring_priority": policy["monitoring_priority"],
                "review_days": policy["review_days"], "signals": signals,
                "comparable_quotes": supplier["comparable_quotes"] if supplier else None,
                "lowest_quoted_suppliers": supplier["lowest_quoted_suppliers"] if supplier else []}
    if policy["warnings"] and lead_days is None:
        warnings.append("Supplier lead time is unconfigured. Shortage timing cannot be compared with supplier lead time.")
    if signals:
        warnings.append("Forecast monitoring flagged " + ", ".join(signals) + ". Review the forecast before acting.")
    if supplier and supplier["lowest_quoted_suppliers"]:
        warnings.append("Compared quote candidates are available. Confirm delivery terms and fees separately.")
    if simulated:
        warnings.append("Inventory is simulated. Use this result for demonstration only.")

    impact, impact_kind = None, None
    if unmet is not None and unmet > 0:
        topic, urgency, quality = "shortage", ("critical" if first == 1 or lead_days is not None and first <= lead_days
                                               else "high"), "estimated"
        title = "Forecast demand exceeds available supply"
        why = "Projected demand goes unmet under the current stock and confirmed receipt schedule."
        action = "Check stock and confirmed receipts. Review feasible supply, budget and forecasts in Replenishment."
        module = "replenishment"
        impact, impact_kind = finance["estimated_stockout_cost"], "assumed_stockout_cost"
    elif stock["units"] is None or (not flags and (review["forecast_units"] is None or (unmet is None and stock.get("inbound_units")))):
        topic, urgency, quality = "evidence", "medium", "limited"
        title = "Inventory decision needs current evidence"
        why = "Stock, forecast or receipt evidence is incomplete for assessing exposure."
        action = "Refresh stock counts and confirmed receipts, then verify the exact-series forecast."
        module = "inventory-risk" if stock["units"] is None or stock.get("inbound_units") else "forecast-studio"
    elif flags:
        topic, quality = "excess", "estimated" if "overstock" in flags else "verified"
        urgency = "high" if classification["abc"] == "A" and "overstock" in flags else "medium"
        title = ("Observed zero-sales streak with stock on hand" if "dead_stock" in flags else
                 "Stock exceeds forecast demand" if "overstock" in flags else "Stock is moving slowly")
        why = ("Current stock exceeds the verified forecast total." if "overstock" in flags else
               "The observed sales pattern warrants reviewing the current stock balance.")
        action = "Verify availability and assortment. Evaluate transfers, markdowns or deferring future orders."
        module = "inventory-risk"
        impact, impact_kind = review["blocked_capital"], "quoted_excess_stock"
    elif signals:
        topic, urgency, quality = "forecast", "medium", "verified"
        title = "Forecast monitoring flagged a change"
        why = "The monitoring rule detected a demand or error change that may weaken existing forecasts."
        action = "Inspect drift signals, validation and calibration before changing stock targets."
        module = "model-lab"
    elif supplier:
        topic, urgency, quality = "supplier", "low", "estimated"
        title = "Comparable supplier quotes are available"
        why = "The lowest quoted base price satisfies the entered quantity and timing checks."
        if not supplier["lowest_quoted_suppliers"]:
            title, quality = "Supplier comparison needs more evidence", "limited"
            why = "Fewer than two quotes met the cost, quantity and delivery assumptions."
        action = supplier["recommendation"]
        module = "insights"
    else:
        return None
    if simulated:
        quality = "limited"
    return {"product": key[0], "store": key[1], "topic": topic, "urgency": urgency, "quality": quality,
            "title": title, "why": why, "action": action, "module": module,
            "impact": {"value": impact, "currency": currency, "kind": impact_kind} if impact is not None and impact > 0 else None,
            "evidence": evidence, "warnings": list(dict.fromkeys(warnings))}


def prioritized(rows):
    return sorted((row for row in rows if row is not None),
                  key=lambda row: (URGENCY[row["urgency"]], QUALITY[row["quality"]],
                                   -(row["impact"] or {}).get("value", 0),
                                   row["product"], row["store"] is not None, row["store"] or ""))
