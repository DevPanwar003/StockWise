"""Attribution of the saved artifact's next-day prediction.

The reference rows describe artifact behavior. They are not a new evaluation split.
"""
import math

import numpy as np

from .feature_registry import REGISTRY
from .forecasting import BASELINE_FEATURES, FEATURES, load_booster, predict, prepare

LABELS = {feature.key: feature.label for feature in REGISTRY}
MODEL_COLUMNS = (*FEATURES, *(name + "__missing" for name in FEATURES))


def forest_paths(trees, matrix):
    base = float(np.mean([tree["value"][0] for tree in trees]))
    effects = np.zeros(matrix.shape)
    for tree in trees:
        for index, row in enumerate(matrix):
            node = 0
            while tree["left"][node] != -1:
                feature = tree["feature"][node]
                next_node = tree["left"][node] if row[feature] <= tree["threshold"][node] else tree["right"][node]
                effects[index, feature] += tree["value"][next_node] - tree["value"][node]
                node = next_node
    return np.full(len(matrix), base), effects / len(trees)


def additive(payload, matrix, booster=None):
    transformed, _ = prepare(matrix, payload["medians"])
    if payload["kind"] == "ridge":
        effects = ((transformed - payload["center"]) / payload["scale"]) * payload["coefficients"]
        return np.full(len(matrix), payload["intercept"]), effects, transformed
    if payload["kind"] == "forest":
        base, effects = forest_paths(payload["trees"], transformed.astype(np.float32))
        return base, effects, transformed
    if payload["kind"] == "xgboost":
        from xgboost import DMatrix
        result = booster.predict(DMatrix(transformed, nthread=1), pred_contribs=True, approx_contribs=False)
        return result[:, -1].astype(float), result[:, :-1].astype(float), transformed
    raise ValueError("Unsupported additive model.")


def label(name):
    original, _, flag = name.partition("__")
    return f"Missing indicator · {LABELS.get(original, original)}" if flag else LABELS.get(name, name)


def feature_input(index, target, transformed):
    size = len(FEATURES)
    original = target[0, index % size]
    return {
        "value": float(transformed[0, index]) if index < size else bool(np.isnan(original)),
        "imputed": bool(index < size and np.isnan(original)),
    }


def explain(payload: dict, target: np.ndarray, reference: np.ndarray) -> dict:
    kind = payload["kind"]
    if kind not in {"ridge", "forest", "xgboost", "ses"} and kind not in BASELINE_FEATURES:
        return {"method": "Unavailable", "prediction": None, "base": None, "raw": None, "adjustment": None,
                "local": [], "global": [], "local_note": "This artifact has no supported local attribution method.",
                "global_note": "Global feature importance is unavailable for this artifact."}
    booster = load_booster(payload) if kind == "xgboost" else None
    prediction = predict(payload, target, booster=booster)[0]
    if prediction is None:
        return {"method": "Forecast unavailable", "prediction": None, "base": None, "raw": None, "adjustment": None,
                "local": [], "global": [], "local_note": "Required inputs are missing for this forecast origin.",
                "global_note": "Feature importance requires an explainable prediction."}
    if kind in BASELINE_FEATURES:
        name = payload["feature"]
        return {
            "method": "Deterministic baseline", "prediction": prediction, "base": 0., "raw": prediction,
            "adjustment": 0., "global": [], "local": [{
                "key": name, "label": label(name), "contribution": prediction, "value": prediction, "imputed": False,
            }],
            "local_note": "The saved baseline directly uses this lag or trailing mean. The zero reference shows how the rule returns the input.",
            "global_note": "The baseline has one fixed input rule and no learned feature ranking.",
        }
    if kind == "ses":
        return {
            "method": "Fitted smoothing level", "prediction": prediction, "base": prediction, "raw": prediction,
            "adjustment": 0., "local": [], "global": [],
            "local_note": f"The model carries forward its fitted level. Alpha {payload['alpha']:.4f} sets the weight of new observations during fitting.",
            "global_note": "This smoothing artifact has a fitted state and no feature attribution matrix.",
        }
    matrix = np.concatenate((target, reference), axis=0)
    base, effects, transformed = additive(payload, matrix, booster)
    raw = float(base[0] + math.fsum(effects[0]))
    if not math.isclose(max(0., raw), prediction, rel_tol=1e-5, abs_tol=1e-5):
        raise ValueError("Attributions did not reconcile to the saved prediction.")
    rows = [
        {"key": name, "label": label(name), "contribution": float(effects[0, index]),
         **feature_input(index, target, transformed)}
        for index, name in enumerate(MODEL_COLUMNS)
    ]
    # Show the sign locally and rank globally by the absolute size in units.
    importance = np.mean(np.abs(effects[1:]), axis=0) if len(reference) else np.zeros(len(MODEL_COLUMNS))
    global_rows = [{"key": name, "label": label(name), "importance": float(value)}
                   for name, value in zip(MODEL_COLUMNS, importance) if value > 0]
    methods = {
        "ridge": ("Linear contribution", "Ridge contributions are standardized inputs multiplied by coefficients, relative to the fitted intercept."),
        "forest": ("Tree split-path contribution", "Each split assigns the child-minus-parent prediction to its feature. The base is the average root value. The attribution depends on split order."),
        "xgboost": ("TreeSHAP", "Native TreeSHAP distributes the tree prediction across the model inputs, relative to the tree-path reference."),
    }
    method, note = methods[kind]
    return {
        "method": method, "prediction": prediction, "base": float(base[0]), "raw": raw,
        "adjustment": -raw if raw < 0 else 0.,
        "local": sorted((row for row in rows if row["contribution"]), key=lambda row: (-abs(row["contribution"]), row["key"])),
        "global": sorted(global_rows, key=lambda row: (-row["importance"], row["key"])),
        "local_note": note + " Positive contributions raise this model output and negative contributions lower it. Correlated features can share or compete for attribution.",
        "global_note": "Mean absolute contribution on historical feature rows for this series, in predicted units. It describes model reliance, without indicating direction or causal effect.",
    }


