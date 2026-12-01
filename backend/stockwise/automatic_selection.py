"""Demand profiles and conservative selection from rolling validation only."""
import numpy as np

BASELINES = ("naive", "seasonal_naive")
MIN_WINDOWS = 2
MIN_EVENTS = 3
NEGLIGIBLE = .02

# Simpler models precede more flexible regressors within the near-tie band.
COMPLEXITY = {
    "naive": 0, "seasonal_naive": 0, "moving_average": 1, "ses": 1,
    "holt": 2, "holt_winters": 3, "croston": 2, "sba": 2, "tsb": 2,
    "ridge": 4, "forest": 5, "xgboost": 5,
}
INTERMITTENT = {"croston", "sba", "tsb"}


def profile_demand(days, actual):
    y = np.asarray(actual, dtype=float)
    positive = y[y > 0]
    mean = float(y.mean())
    days = tuple(days)
    time = np.asarray(days, dtype=float) - days[0]
    centered = time - time.mean()
    slope = float(centered @ (y - mean) / (centered @ centered)) if len(days) > 1 else 0.
    trend = slope * 7 / mean if mean else None
    deviations = y - mean - slope * centered
    offsets = {day: i for i, day in enumerate(days)}
    pairs = [(i, offsets[day - 7]) for i, day in enumerate(days) if day - 7 in offsets]
    season = None
    if len(pairs) >= 14:
        i, j = zip(*pairs)
        a, b = deviations[list(i)], deviations[list(j)]
        if np.std(a) > 1e-9 and np.std(b) > 1e-9:
            season = float(np.corrcoef(a, b)[0, 1])
    zeros = (len(y) - len(positive)) / len(y)
    pattern = ("all_zero" if not len(positive) else "intermittent" if zeros >= .4 else
               "seasonal" if season is not None and season >= .6 else
               "trending" if trend is not None and abs(trend) >= .05 else "regular")
    return {"pattern": pattern, "history_days": len(days), "missing_days": days[-1] - days[0] + 1 - len(days),
            "zero_frequency": zeros, "adi": len(y) / len(positive) if len(positive) else None,
            "cv2": float(np.mean((positive / positive.mean() - 1) ** 2)) if len(positive) >= 2 else None,
            "weekly_trend": trend, "seasonality_lag7": season}


def auto_select(profile, models, windows, events, *, reliable=False):
    rows = {row["model"]: row for row in models if row["validation"] is not None}
    baselines = [rows[key] for key in BASELINES if key in rows]

    def ranking(row):
        metric = row["validation"]
        return metric["mae"], metric["rmse"], row["model"]

    baseline = min(baselines, key=ranking, default=None)

    def result(status, row, reason):
        return {"status": status, "model": row["model"] if row else None, "reason": reason,
                "validation": row["validation"] if row else None, "windows": windows, "profile": profile}

    if not baseline:
        return result("insufficient_evidence", None, "No baseline has a complete shared validation score.")
    if windows < MIN_WINDOWS or len(baselines) < len(BASELINES):
        return result("fallback", baseline, "Retained a baseline. Selection needs two shared windows and both baselines.")
    if reliable and windows < 3:
        return result("fallback", baseline, "Retained the strongest horizon-specific baseline. A challenger needs three shared validation windows.")
    sparse = profile["pattern"] in ("intermittent", "all_zero")
    if sparse and events < MIN_EVENTS:
        return result("uncertain", baseline, "Retained a baseline. Validation contains fewer than three demand events.")

    benchmark = baseline["validation"]["mae"]
    gain = .10 if sparse else NEGLIGIBLE
    tolerance = max(1e-9, benchmark * gain)
    credible = []
    for key, row in rows.items():
        if key in BASELINES or benchmark - row["validation"]["mae"] <= tolerance:
            continue
        wins = sum(a + 1e-9 < b for a, b in zip(row["validation_fold_mae"], baseline["validation_fold_mae"]))
        required = windows if sparse and key not in INTERMITTENT else windows // 2 + 1
        if reliable:
            folds = row["validation_fold_mae"]
            if len(folds) != windows or any(
                len(ref["validation_fold_mae"]) != windows
                or sum(a + 1e-9 < b for a, b in zip(folds, ref["validation_fold_mae"])) < required
                or sum(folds[-2:]) > sum(ref["validation_fold_mae"][-2:]) + 1e-9
                for ref in baselines
            ):
                continue
        if wins >= required:
            credible.append(row)
    if not credible:
        near = any(row["model"] != baseline["model"] and row["validation"]["mae"] <= benchmark + tolerance
                   for row in rows.values())
        return result("uncertain" if near else "selected", baseline,
                      "Retained the best baseline. No alternative improved materially and consistently."
                      if near else "The best baseline had the lowest validation error.")

    best = min(row["validation"]["mae"] for row in credible)
    preferred = {"intermittent": INTERMITTENT, "seasonal": {"holt_winters"}, "trending": {"holt"}}.get(
        profile["pattern"], set())
    near = [row for row in credible if row["validation"]["mae"] <= best + max(1e-9, best * NEGLIGIBLE)]
    if reliable and len(near) > 1:
        return result("uncertain", baseline, "Retained the strongest baseline because multiple challengers had similar validation errors.")
    chosen = min(near, key=lambda row: (COMPLEXITY.get(row["model"], 99),
                                       row["model"] not in preferred, ranking(row)))
    return result("uncertain" if len(near) > 1 else "selected", chosen,
                  "Comparable alternatives improved on the baseline. Used model simplicity and the demand profile."
                  if len(near) > 1 else "Improved materially on the strongest baseline across shared validation windows.")
