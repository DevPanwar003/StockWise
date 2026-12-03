"""Advisory protection buffers using independent empirical lead and demand paths."""
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from math import ceil, fsum
from random import Random
from types import SimpleNamespace
from typing import Annotated
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from .inventory_timeline import valid_units
from .replenishment_export import digest
from .safety_calibration import result

SOURCE = "joint_empirical_v1"
SEED = 1729
DRAWS = 4096


class JointOptions(BaseModel):
    model_config = ConfigDict(extra="forbid")
    supplier_id: UUID
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    max_lead_days: Annotated[int, Field(strict=True, ge=1, le=30)] = 14
    min_samples: Annotated[int, Field(strict=True, ge=5, le=100)] = 20


def supplier_sample(reader, ctx, key, options, start, end, *, cohort_end=None):
    # Import here because the scorecard also uses the Replenishment evidence reader.
    from .supplier_performance import bucket_lines, ledger_receipts, utc_day

    mature_end = min(end, cohort_end or end) - timedelta(days=options.max_lead_days)
    if mature_end < start:
        return [], {"mature_lines": 0}, []
    body = SimpleNamespace(version=ctx.dataset.version, product=key[0], store=key[1],
                           storeless=key[1] is None, supplier_id=options.supplier_id,
                           currency=options.currency, start=start)
    cutoff = datetime.combine(end + timedelta(days=1), time.min, timezone.utc)
    issue_cutoff = datetime.combine(mature_end + timedelta(days=1), time.min, timezone.utc)
    scoped = bucket_lines(reader, body, cutoff, issue_cutoff=issue_cutoff)
    if len(scoped) > 5000:
        return [], {"limited": True}, []
    accepted, _ = ledger_receipts(reader, [line.id for _, line, *_ in scoped], cutoff, end)
    samples, identity = [], []
    counts = dict(mature_lines=len(scoped), censored=0, cancelled=0, invalid=0, over_limit=0)
    for _, line, _, issued, cancelled in scoped:
        issued = utc_day(issued)
        cancelled = utc_day(cancelled) if cancelled else None
        receipts = sorted(accepted[line.id])
        identity.append((line.id, issued.isoformat(), cancelled.isoformat() if cancelled else None,
                         tuple((day.isoformat(), qty) for day, qty in receipts), line.quantity))
        if (line.quantity <= 0 or any(not issued <= day <= end or qty < 0 or
                                      (cancelled is not None and day > cancelled) for day, qty in receipts)
                or sum(qty for _, qty in receipts) > line.quantity):
            counts["invalid"] += 1
            continue
        if sum(qty for _, qty in receipts) < line.quantity:
            counts["cancelled" if cancelled else "censored"] += 1
            continue
        full_day = max(day for day, qty in receipts if qty > 0)
        lag = (full_day - issued).days
        if lag > options.max_lead_days:
            counts["over_limit"] += 1
        else:
            samples.append((lag, full_day))
    newest = max((day for _, day in samples), default=None)
    counts["age_days"] = (end - newest).days if newest is not None else None
    counts["completed"] = len(samples)
    return [lag for lag, _ in sorted(samples)], counts, sorted(identity)


def measure_policy(cases, buffer, nominal, review):
    covered, served, demanded = 0, [], []
    for (actual, expected), lag in cases:
        target = max(0., fsum(expected[:nominal]) + buffer)
        demand = fsum(actual[:lag + review])
        covered += demand <= target + 1e-9
        served.append(min(target, demand))
        demanded.append(demand)
    total = fsum(demanded)
    return {"coverage": covered / len(cases), "fill_rate": fsum(served) / total if total else None,
            "pairs": len(cases)}


def estimate(paths, leads, held_paths, held_leads, nominal, review, service, minimum):
    """Paths contain whole observed and fixed-origin predicted daily vectors."""
    if (type(nominal) is not int or not 1 <= nominal <= 30 or type(review) is not int or not 0 <= review <= 30
            or type(minimum) is not int or not 5 <= minimum <= 100):
        return None
    span = nominal + review
    count = min(len(paths), len(leads))
    if not valid_units(service) or not .5 <= service <= .999 or count < minimum or len(held_paths) < 5 or len(held_leads) < 5:
        return None
    if ceil((count + 1) * Decimal(str(service))) > count:
        return None
    if (not all(type(lag) is int and 0 <= lag <= 30 for lag in (*leads, *held_leads))
            or not all(len(actual) >= max(max(leads), max(held_leads), nominal) + review
                       and len(expected) >= span and all(valid_units(v) for v in (*actual, *expected))
                       for actual, expected in (*paths, *held_paths))):
        return None
    rng = Random(SEED)
    errors = []
    for _ in range(DRAWS):
        actual, expected = rng.choice(paths)
        lag = rng.choice(leads)
        errors.append(fsum(actual[:lag + review]) - fsum(expected[:span]))
    rank = ceil((DRAWS + 1) * Decimal(str(service)))
    buffer = max(0., sorted(errors)[rank - 1])
    if not valid_units(buffer):
        return None
    # Evaluate all pairs from the later, untouched cohorts under the same independence assumption.
    metrics = measure_policy([(path, lag) for path in held_paths for lag in held_leads], buffer, span, review)
    return buffer, metrics


def joint_calibration(reader, ctx, key, options, paths, lead, review, service):
    horizons = (lead, lead + review) if review else (lead,)
    start, split, end, training, holdout, provenance = paths or (None, None, None, (), (), None)
    if split is None:
        return {days: result(days, service, "No compatible, current, fixed-origin demand paths are available.")
                for days in horizons}
    boundary, cutoff = date.fromordinal(split), date.fromordinal(end)
    first = max(date.fromordinal(start), boundary - timedelta(days=365))
    leads, train_counts, train_ids = supplier_sample(reader, ctx, key, options, first, boundary)
    _, _, current_train_ids = supplier_sample(reader, ctx, key, options, first, cutoff, cohort_end=boundary)
    revised = train_ids != current_train_ids
    held, hold_counts, hold_ids = supplier_sample(reader, ctx, key, options, max(boundary + timedelta(days=1), cutoff - timedelta(days=365)), cutoff)
    counts = {"calibration_suppliers": train_counts, "holdout_suppliers": hold_counts,
              "calibration_paths": len(training), "holdout_paths": len(holdout)}
    fingerprint = digest([options.model_dump(mode="json"), provenance, train_ids, current_train_ids, hold_ids, counts])
    flagged = any(stats.get(flag) for stats in (train_counts, hold_counts)
                  for flag in ("limited", "censored", "cancelled", "invalid", "over_limit"))
    stale = any(stats.get("age_days") is not None and stats["age_days"] > 120
                for stats in (train_counts, hold_counts))
    output = {}
    for days in horizons:
        fitted = None if revised or flagged or stale else estimate(training, leads, holdout, held, lead, days - lead,
                                                       service, options.min_samples)
        reason = ("Independent empirical pairing of cumulative demand paths and completed supplier lead times. "
                  "Holdout coverage and unit fill are simulated protection-window metrics, not service guarantees.")
        if revised:
            reason = "Supplier evidence from the calibration cohort changed after its historical cutoff."
        elif flagged:
            reason = "Mature supplier evidence contains incomplete, cancelled, invalid, or out-of-range lines."
        elif stale:
            reason = "Supplier fulfillment evidence is more than 120 days old in a cohort."
        elif fitted is None:
            reason = "Too few valid, disjoint chronological demand or supplier observations for this service target."
        output[days] = {**result(days, service, reason, method="joint_empirical" if fitted else "unavailable",
                                units=fitted[0] if fitted else None, candidates=len(training) + len(holdout),
                                blocks=len(training), source=SOURCE, evidence_digest=fingerprint),
                        "joint_evidence": {**counts, "holdout": fitted[1] if fitted else None}}
    return output
