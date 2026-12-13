"""Model-agnostic calibration, selective accuracy and document-family intervals."""
from __future__ import annotations

import numpy as np

from .common import LABELS

N = len(LABELS)
EXCLUDED = {LABELS.index("non_academic"), LABELS.index("unspecified")}


def labels(rows):
    return np.asarray([LABELS.index(row["label"]) for row in rows], dtype=np.int64)


def softmax(logits, temperature=1.0):
    raw = np.asarray(logits, dtype=np.float64) / temperature
    raw -= raw.max(axis=1, keepdims=True)
    powered = np.exp(raw)
    return powered / powered.sum(axis=1, keepdims=True)


def select_policy(rows, logits, precision=.98, min_accepted=20):
    actual = labels(rows)
    if len(rows) < 200:
        raise ValueError("Development calibration requires at least 200 independently reviewed passages.")
    temperature = min(np.geomspace(.25, 8, 80), key=lambda t:
        -np.log(np.maximum(softmax(logits, t)[np.arange(len(actual)), actual], 1e-12)).mean())
    probabilities = softmax(logits, temperature)
    guess = probabilities.argmax(axis=1)
    confidence = probabilities.max(axis=1)
    eligible = ~np.isin(guess, list(EXCLUDED))
    candidates = [(0, 1.01)]
    for threshold in np.unique(confidence[eligible]):
        accept = eligible & (confidence >= threshold)
        if accept.sum() >= min_accepted and (guess[accept] == actual[accept]).mean() >= precision:
            candidates.append((-int(accept.sum()), float(threshold)))
    return {"temperature": float(temperature), "threshold": min(candidates)[1],
            "precision_target": precision, "minimum_accepted": min_accepted}


def _summary(actual, guess, confidence, accepted):
    matrix = np.bincount(N * actual + guess, minlength=N*N).reshape(N, N)
    support = matrix.sum(axis=1)
    predicted = matrix.sum(axis=0)
    true_positive = matrix.diagonal()
    precision = true_positive / np.maximum(predicted, 1)
    recall = true_positive / np.maximum(support, 1)
    f1 = 2 * true_positive / np.maximum(support + predicted, 1)
    correct = actual == guess
    classifiable = ~np.isin(actual, list(EXCLUDED))
    n_classifiable = int(classifiable.sum())
    n_accepted = int(accepted.sum())
    bins = np.minimum((confidence * 10).astype(int), 9)
    ece = sum(abs((confidence[bins == i] - correct[bins == i]).sum()) for i in range(10)) / len(actual)
    return {
        "passages": len(actual), "classifiable_passages": n_classifiable, "accuracy": float(correct.mean()),
        "macro_f1": float(f1[support > 0].mean()),
        "accepted": n_accepted,
        "classifiable_coverage": float((accepted & classifiable).sum() / n_classifiable) if n_classifiable else None,
        "abstention_rate": float(1 - accepted.mean()),
        "accepted_accuracy": float(correct[accepted].mean()) if n_accepted else None,
        "ece_10_all": float(ece), "unsupported_placements": int((accepted & ~classifiable).sum()),
        "confusion": dict(zip(LABELS, matrix.tolist())),
        "per_role": {role: {"support": int(support[i]), "precision": float(precision[i]), "recall": float(recall[i]),
                            "f1": float(f1[i])} for i, role in enumerate(LABELS)},
    }


def evaluate(rows, probabilities, acceptance=None, threshold=1.01, bootstrap=0):
    if not rows or len(rows) != len(probabilities):
        raise ValueError("A nonempty set of aligned gold labels and probability rows is required.")
    probabilities = np.asarray(probabilities)
    if probabilities.shape != (len(rows), N) or not np.isfinite(probabilities).all():
        raise ValueError("Probability matrix must follow the registered 16-role order.")
    if (probabilities < 0).any() or not np.allclose(probabilities.sum(axis=1), 1, atol=1e-5):
        raise ValueError("Probability rows must be normalized.")
    actual = labels(rows)
    guess = probabilities.argmax(axis=1)
    confidence = probabilities.max(axis=1)
    accepted = (confidence >= threshold) & ~np.isin(guess, list(EXCLUDED)) if acceptance is None else np.asarray(acceptance, dtype=bool)
    result = _summary(actual, guess, confidence, accepted)
    result["documents"] = len({r["document_id"] for r in rows})
    result["families"] = len({r["family_id"] for r in rows})
    for key in ("discipline", "document_type"):
        unique = [r[key] for r in rows]
        result["by_" + key] = {}
        for value in sorted(set(unique)):
            matching = np.asarray(unique) == value
            result["by_" + key][value] = _summary(actual[matching], guess[matching], confidence[matching], accepted[matching])
    if bootstrap:
        groups = {}
        for i, row in enumerate(rows):
            groups.setdefault(row["family_id"], []).append(i)
        families = list(groups.values())
        rng = np.random.default_rng(20261213)
        tracked = ("accuracy", "macro_f1", "classifiable_coverage", "accepted_accuracy")
        results = {key: [] for key in tracked}
        for _ in range(bootstrap):
            idx = np.asarray([i for family in rng.integers(len(families), size=len(families)) for i in families[family]])
            score = _summary(actual[idx], guess[idx], confidence[idx], accepted[idx])
            for key in tracked:
                if score[key] is not None:
                    results[key].append(score[key])
        result["family_bootstrap_95"] = {key: np.quantile(values, [.025, .975]).tolist() if values else None
                                          for key, values in results.items()}
    result["prediction_rows"] = [{"id": row["id"], "expected": row["label"], "prediction": LABELS[guess[i]],
                                  "confidence": float(confidence[i]), "accepted": bool(accepted[i])}
                                 for i, row in enumerate(rows)]
    return result
