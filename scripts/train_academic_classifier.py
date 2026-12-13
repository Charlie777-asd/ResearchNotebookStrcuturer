"""Train a lightweight academic-role classifier over frozen BGE embeddings.

Dataset: PubMed RCT 20k (Franck-Dernoncourt/pubmed-rct), CC-BY-4.0.
Only PubMed RCT is used; STRUCTURA traffic, plant-disease and solar fixtures are
never included.

The classifier is a class-balanced scikit-learn Logistic Regression over the
existing BAAI/bge-small-en-v1.5 INT8 embeddings. Coefficients are exported to
JSON for NumPy inference so no PyTorch runtime is required.

Usage:
    PYTHONPATH=. python scripts/train_academic_classifier.py
"""

from __future__ import annotations

import json
import os
import random
import re
import sys
from collections import Counter, defaultdict

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from research_engine.intelligence.section_classifier import _infer_text_role_hint  # noqa: E402
from research_engine.intelligence.semantic_encoder import SemanticEncoder  # noqa: E402

DATA_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "pubmed_rct")
MODEL_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "models", "academic_classifier.json")
REPORT_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "academic_classifier_report.json")

LABEL_MAP = {
    "BACKGROUND": "background_motivation",
    "OBJECTIVE": "research_objectives",
    "METHODS": "methodology",
    "RESULTS": "experimental_results",
    "CONCLUSIONS": "conclusion",
}

# Baseline hint -> trained label (only the five PubMed roles are comparable).
HINT_MAP = {
    "introduction": "background_motivation",
    "objectives": "research_objectives",
    "methodology": "methodology",
    "experimental_setup": "methodology",
    "results": "experimental_results",
    "discussion": "conclusion",
    "conclusion": "conclusion",
    "related_work": "background_motivation",
    "abstract": "background_motivation",
}


def parse_pubmed(path: str) -> list[tuple[str, str, str]]:
    """Return (document_id, label, sentence) preserving document boundaries."""
    docs: list[tuple[str, str, str]] = []
    doc_id = ""
    with open(path, encoding="utf-8") as handle:
        for line in handle:
            line = line.rstrip("\n")
            if line.startswith("###"):
                doc_id = line[3:].strip()
                continue
            if not line.strip():
                continue
            parts = line.split("\t", 1)
            if len(parts) != 2:
                continue
            label, text = parts
            label = LABEL_MAP.get(label.strip())
            if label and text.strip():
                docs.append((doc_id, label, text.strip()))
    return docs


def balanced_sample(rows: list[tuple[str, str, str]], per_class: int, seed: int) -> list[tuple[str, str, str]]:
    rng = random.Random(seed)
    by_label: dict[str, list[tuple[str, str, str]]] = defaultdict(list)
    for row in rows:
        by_label[row[1]].append(row)
    out: list[tuple[str, str, str]] = []
    for label, items in by_label.items():
        rng.shuffle(items)
        out.extend(items[:per_class])
    rng.shuffle(out)
    return out


def encode(texts: list[str]) -> np.ndarray:
    encoder = SemanticEncoder()
    vectors = encoder.encode_corpus(texts)
    if encoder.engine != "bge-int8":
        raise SystemExit("BGE INT8 encoder unavailable; refusing to train on fallback vectors.")
    return vectors


def baseline_predict(text: str) -> str:
    hint = _infer_text_role_hint(text)
    return HINT_MAP.get(hint, "background_motivation")


def evaluate(y_true: list[str], y_pred: list[str], labels: list[str]) -> dict:
    from sklearn.metrics import accuracy_score, f1_score, classification_report

    return {
        "accuracy": round(float(accuracy_score(y_true, y_pred)), 4),
        "macro_f1": round(float(f1_score(y_true, y_pred, average="macro", labels=labels, zero_division=0)), 4),
        "per_role": classification_report(y_true, y_pred, labels=labels, output_dict=True, zero_division=0),
    }


def main() -> None:
    from sklearn.linear_model import LogisticRegression

    train_rows = parse_pubmed(os.path.join(DATA_DIR, "train.txt"))
    dev_rows = parse_pubmed(os.path.join(DATA_DIR, "dev.txt"))
    test_rows = parse_pubmed(os.path.join(DATA_DIR, "test.txt"))
    print(f"parsed train={len(train_rows)} dev={len(dev_rows)} test={len(test_rows)}")

    # Balanced subset, split by original document (PubMed files are already
    # document-disjoint train/dev/test splits).
    train = balanced_sample(train_rows, per_class=700, seed=42)
    dev = balanced_sample(dev_rows, per_class=180, seed=43)
    test = balanced_sample(test_rows, per_class=180, seed=44)
    print("sampled", Counter(r[1] for r in train), Counter(r[1] for r in dev), Counter(r[1] for r in test))

    labels = sorted({r[1] for r in train})
    x_train = encode([r[2] for r in train])
    x_dev = encode([r[2] for r in dev])
    x_test = encode([r[2] for r in test])
    y_train = [r[1] for r in train]
    y_dev = [r[1] for r in dev]
    y_test = [r[1] for r in test]

    clf = LogisticRegression(
        max_iter=2000,
        class_weight="balanced",
        C=2.0,
        solver="lbfgs",
        random_state=42,
    )
    clf.fit(x_train, y_train)

    dev_pred = list(clf.predict(x_dev))
    test_pred = list(clf.predict(x_test))
    baseline_dev = [baseline_predict(r[2]) for r in dev]
    baseline_test = [baseline_predict(r[2]) for r in test]

    report = {
        "dataset": "PubMed RCT 20k (Franck-Dernoncourt/pubmed-rct)",
        "license": "CC-BY-4.0",
        "train_size": len(train),
        "dev_size": len(dev),
        "test_size": len(test),
        "labels": labels,
        "trained": evaluate(y_dev, dev_pred, labels),
        "baseline": evaluate(y_dev, baseline_dev, labels),
        "heldout_test_trained": evaluate(y_test, test_pred, labels),
        "heldout_test_baseline": evaluate(y_test, baseline_test, labels),
    }
    print(json.dumps({k: v for k, v in report.items() if not k.endswith("per_role")}, indent=2))

    os.makedirs(os.path.dirname(MODEL_PATH), exist_ok=True)
    with open(MODEL_PATH, "w", encoding="utf-8") as handle:
        json.dump(
            {
                "schema_version": "academic-classifier-1",
                "encoder": "BAAI/bge-small-en-v1.5",
                "embedding_dimension": int(x_train.shape[1]),
                "classes": list(clf.classes_),
                "coef": clf.coef_.astype(float).tolist(),
                "intercept": clf.intercept_.astype(float).tolist(),
                "trained_on": "PubMed RCT 20k",
                "license": "CC-BY-4.0",
            },
            handle,
        )
    with open(REPORT_PATH, "w", encoding="utf-8") as handle:
        json.dump(report, handle, indent=2)
    print(f"wrote {MODEL_PATH} and {REPORT_PATH}")


if __name__ == "__main__":
    main()
