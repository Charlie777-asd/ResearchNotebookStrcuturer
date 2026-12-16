"""Offline academic model experiment with document-level split boundaries."""
from __future__ import annotations

import argparse
from collections import Counter
from difflib import SequenceMatcher
import hashlib
import json
import os
from pathlib import Path
import re
import statistics
import sys
import threading
import time

import numpy as np
import psutil

from evaluate_academic import metrics

ROOT = Path(__file__).resolve().parents[1]
CORPUS = ROOT / "data/academic-model/corpus.txt"
HOLDOUT = ROOT / "tests/fixtures/academic_holdout.json"
ROLE_CODES = {
    "B": "background_motivation", "O": "research_objectives", "L": "literature_related_work",
    "D": "data_collection", "X": "dataset_preparation", "A": "architecture_implementation",
    "P": "training_experimental_procedure", "E": "evaluation_methodology", "R": "experimental_results",
    "I": "interpretation", "U": "limitations", "C": "conclusion", "F": "future_work",
    "S": "references", "Q": "non_academic", "N": "unspecified",
}
LABELS = sorted(ROLE_CODES.values())
WORDS = re.compile(r"[^\W_]+(?:[.][0-9]+)?|[%°−+÷×<>=≤≥]", re.UNICODE)


def _passages(document):
    items = document["items"]
    for i, (label, text, *_detail) in enumerate(items):
        before = items[i - 1][1] if i else ""
        after = items[i + 1][1] if i + 1 < len(items) else ""
        yield {
            "id": f'{document["id"]}-{i}', "doc_id": document["id"], "expected": label, "text": text,
            "context": f"Passage: {text}\nPrevious: {before[:140]}\nNext: {after[:140]}",
            "discipline": document["discipline"], "kind": document["kind"],
        }


def load_splits():
    documents = {"train": [], "dev": [], "test": []}
    for line in CORPUS.read_text(encoding="utf-8-sig").splitlines():
        if not line or line.startswith("#"):
            continue
        if line.startswith("@"):
            doc_id, split, discipline, kind = line[1:].split("|")
            current = {"id": doc_id, "discipline": discipline, "kind": kind, "items": []}
            documents[split].append(current)
        else:
            code, text = line.split("|", 1)
            current["items"].append([ROLE_CODES[code], text])
    documents["test"] = json.loads(HOLDOUT.read_text(encoding="utf-8-sig"))["documents"]
    doc_ids = [doc["id"] for docs in documents.values() for doc in docs]
    if len(doc_ids) != len(set(doc_ids)):
        raise ValueError("Documents overlap across splits.")
    splits = {name: [row for doc in docs for row in _passages(doc)] for name, docs in documents.items()}
    seen = {}
    for split, rows in splits.items():
        for row in rows:
            normalized = " ".join(WORDS.findall(row["text"].casefold()))
            if not normalized or normalized in seen:
                raise ValueError(f"Duplicate or empty passage: {row['id']}")
            tokens = set(normalized.split())
            for previous, (other, other_tokens) in seen.items():
                if other == split or len(tokens & other_tokens) < 7:
                    continue
                if SequenceMatcher(None, normalized, previous, autojunk=False).ratio() >= 0.88:
                    raise ValueError(f"Near-duplicate across splits: {row['id']}")
            seen[normalized] = (split, tokens)
    if any({row["expected"] for row in splits[split]} != set(LABELS) for split in ("train", "dev")):
        raise ValueError("Train and development splits must cover the registered ontology.")
    return splits


def probabilities(scores, temperature):
    shifted = scores / temperature
    shifted -= shifted.max(1, keepdims=True)
    values = np.exp(shifted)
    return values / values.sum(1, keepdims=True)


def target_ids(rows):
    return np.array([LABELS.index(row["expected"]) for row in rows], dtype=np.int64)


def calibrate(dev_scores, dev_rows):
    targets = target_ids(dev_rows)
    best = min((float(-np.log(np.maximum(probabilities(dev_scores, t)[range(len(targets)), targets],
                                         1e-15)).mean()), t)
               for t in np.linspace(0.25, 4.0, 76))
    probabilities_dev = probabilities(dev_scores, best[1])
    hits = probabilities_dev.argmax(axis=1) == targets
    ratings = probabilities_dev.max(axis=1)
    eligible = probabilities_dev.argmax(axis=1) != LABELS.index("unspecified")
    policies = [(0, 1.01)]
    for threshold in np.unique(ratings):
        kept = (ratings >= threshold) & eligible
        if kept.sum() >= 8 and hits[kept].mean() >= 0.90:
            policies.append((-int(kept.sum()), float(threshold)))
    return {"temperature": float(best[1]), "threshold": min(policies)[1], "dev_calibrated_nll": best[0]}


def _calibration_on_test(probs, targets):
    correct = probs.argmax(1) == targets
    confidence = probs.max(1)
    bins = np.minimum((confidence * 5).astype(int), 4)
    return {
        "ece_all": float(sum(abs((confidence[bins == i] - correct[bins == i]).sum())
                             for i in range(5)) / len(targets)),
        "nll": float(-np.log(np.maximum(probs[range(len(targets)), targets], 1e-15)).mean()),
        "brier": float(((probs - np.eye(len(LABELS))[targets]) ** 2).sum(axis=1).mean()),
    }


def evaluate(name, predict, splits, out, load_peak=None):
    dev = predict(splits["dev"])
    policy = calibrate(dev, splits["dev"])
    proc = psutil.Process()
    finished = threading.Event()
    rss = [proc.memory_info().rss]

    def sample():
        while not finished.wait(.01):
            rss.append(proc.memory_info().rss)

    watcher = threading.Thread(target=sample, daemon=True)
    watcher.start()
    elapsed, scores = [], []
    try:
        for row in splits["test"]:
            start = time.perf_counter()
            scores.append(predict([row])[0])
            elapsed.append((time.perf_counter() - start) * 1000)
    finally:
        rss.append(proc.memory_info().rss)
        finished.set()
        watcher.join()
    probs = probabilities(np.asarray(scores), policy["temperature"])
    rows = []
    for row, distribution in zip(splits["test"], probs):
        i = int(distribution.argmax())
        role, conf = LABELS[i], float(distribution[i])
        rows.append({**row, "predicted": role, "score": conf,
                     "accepted": conf >= policy["threshold"] and role != "unspecified"})
    grouped = lambda key: {v: metrics([row for row in rows if row[key] == v]) for v in sorted({r[key] for r in rows})}
    report = {
        "candidate": name, "holdout_sha256": hashlib.sha256(HOLDOUT.read_bytes()).hexdigest(),
        "split_counts": {s: {"documents": len({r["doc_id"] for r in rows}), "passages": len(rows),
                             "labels": dict(Counter(r["expected"] for r in rows))} for s, rows in splits.items()},
        "policy": policy, "overall": metrics(rows), "by_discipline": grouped("discipline"),
        "by_kind": grouped("kind"), "heldout_calibration": _calibration_on_test(probs, target_ids(rows)),
        "median_cpu_ms": round(statistics.median(elapsed), 3),
        "p95_cpu_ms": round(float(np.quantile(elapsed, .95)), 3),
        "peak_evaluation_rss_mib": round(max(rss) / 2**20, 1), "startup_rss_mib": load_peak,
        "predictions": [{key: r[key] for key in ("id", "expected", "predicted", "score", "accepted")} for r in rows],
    }
    out.mkdir(parents=True, exist_ok=True)
    (out / f"{name}.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(name, {key: report["overall"][key] for key in ("accuracy", "macro_f1", "automatic_coverage", "accepted_accuracy")},
          report["median_cpu_ms"], report["peak_evaluation_rss_mib"], flush=True)


def _expand(logits, classes):
    result = np.full((len(logits), len(LABELS)), -35.0)
    for i, label in enumerate(classes):
        result[:, LABELS.index(label)] = logits[:, i]
    return result


def bge(splits, out, baseline):
    from sklearn.linear_model import LogisticRegression
    from research_engine.intelligence.semantic_encoder import SemanticEncoder
    from research_engine.intelligence.semantic_service import SEMANTIC_SERVICE

    encoder = SemanticEncoder()

    def encode(rows, field):
        vectors = encoder.encode_corpus([r[field] for r in rows])
        if encoder.engine != "bge-int8" or vectors.shape[1] != 384:
            raise RuntimeError("This experiment requires the provisioned offline BGE INT8 model.")
        return vectors

    if baseline:
        parameters = json.loads((ROOT / "models/academic_classifier.json").read_text(encoding="utf-8"))
        classes = ["architecture_implementation" if r == "methodology" else r for r in parameters["classes"]]
        weights = np.asarray(parameters["coef"]).T
        bias = np.asarray(parameters["intercept"])

        def predict(rows):
            return _expand(encode(rows, "text") @ weights + bias, classes)

        evaluate("legacy_bge_head", predict, splits, out)
        return
    classifier = LogisticRegression(class_weight="balanced", C=8, max_iter=400, random_state=14)
    classifier.fit(encode(splits["train"], "context"), [r["expected"] for r in splits["train"]])
    SEMANTIC_SERVICE.clear_cache()

    def predict(rows):
        return _expand(classifier.decision_function(encode(rows, "context")), classifier.classes_)

    evaluate("frozen_bge_context", predict, splits, out)
    payload = {"classes": list(classifier.classes_), "coef": classifier.coef_.tolist(), "intercept": classifier.intercept_.tolist()}
    (out / "frozen_bge_head.json").write_text(json.dumps(payload), encoding="utf-8")


VOCAB_SIZE, MAX_TOKENS = 8192, 88


def encode_tiny(rows):
    encoded = np.zeros((len(rows), MAX_TOKENS), dtype=np.int64)
    for i, row in enumerate(rows):
        tokens = WORDS.findall(row["context"].casefold())[:MAX_TOKENS - 1]
        encoded[i, 0] = 1
        encoded[i, 1:len(tokens) + 1] = [2 + int.from_bytes(hashlib.blake2s(
            token.encode("utf-8"), digest_size=4).digest(), "little") % (VOCAB_SIZE - 2) for token in tokens]
    return encoded


def tiny_train(splits, out):
    import torch
    from torch import nn

    torch.manual_seed(14)
    torch.set_num_threads(1)

    class Encoder(nn.Module):
        def __init__(self):
            super().__init__()
            dim = 48
            self.tokens = nn.Embedding(VOCAB_SIZE, dim, padding_idx=0)
            self.pos = nn.Embedding(MAX_TOKENS, dim)
            self.layer = nn.TransformerEncoderLayer(dim, 3, 96, dropout=0.1,
                                                     batch_first=True, activation="gelu")
            self.classify = nn.Linear(dim, len(LABELS))
            self.register_buffer("positions", torch.arange(MAX_TOKENS)[None, :])

        def forward(self, ids):
            mask = ids.ne(0).unsqueeze(2)
            values = self.layer(self.tokens(ids) + self.pos(self.positions))
            pooled = (values * mask).sum(1) / mask.sum(1).clamp_min(1)
            return self.classify(pooled)

    model = Encoder()
    optimizer = torch.optim.AdamW(model.parameters(), lr=0.0015)
    losses = nn.CrossEntropyLoss(weight=torch.tensor(1.0 / np.bincount(target_ids(splits["train"])), dtype=torch.float32))
    train_ids = torch.from_numpy(encode_tiny(splits["train"]))
    dev_ids = torch.from_numpy(encode_tiny(splits["dev"]))
    train_labels = torch.from_numpy(target_ids(splits["train"]))
    dev_labels = torch.from_numpy(target_ids(splits["dev"]))
    best = float("inf")
    selected = None
    for _ in range(24):
        model.train()
        for ids in torch.randperm(len(train_labels)).split(16):
            optimizer.zero_grad()
            loss = losses(model(train_ids[ids]), train_labels[ids])
            loss.backward()
            optimizer.step()
        model.eval()
        with torch.inference_mode():
            score = float(losses(model(dev_ids), dev_labels))
        if score < best:
            best, selected = score, {name: tensor.detach().clone() for name, tensor in model.state_dict().items()}
    model.load_state_dict(selected)
    out.mkdir(parents=True, exist_ok=True)
    # Export the portable graph without fused training-session attention operators.
    torch.backends.mha.set_fastpath_enabled(False)
    torch.onnx.export(model, (train_ids[:1],), str(out / "tiny_context.fp32.onnx"), input_names=["ids"],
                      output_names=["logits"], dynamic_axes={"ids": {0: "batch"}, "logits": {0: "batch"}},
                      opset_version=17, dynamo=False)
    from onnxruntime.quantization import QuantType, quantize_dynamic
    quantize_dynamic(str(out / "tiny_context.fp32.onnx"), str(out / "tiny_context.int8.onnx"),
                     op_types_to_quantize=["MatMul", "Gemm"], weight_type=QuantType.QInt8)


def tiny_score(splits, out, mode):
    import onnxruntime as ort

    options = ort.SessionOptions()
    options.intra_op_num_threads = options.inter_op_num_threads = 1
    session = ort.InferenceSession(str(out / f"tiny_context.{mode}.onnx"), sess_options=options,
                                   providers=["CPUExecutionProvider"])

    def predict(rows):
        return session.run(["logits"], {"ids": encode_tiny(rows)})[0]

    evaluate(f"tiny_context_{mode}", predict, splits, out)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["check", "legacy", "frozen", "train-tiny", "tiny-fp32", "tiny-int8"])
    parser.add_argument("--output", type=Path, default=ROOT / "output/academic-engine/models")
    args = parser.parse_args()
    os.environ.setdefault("HF_HUB_OFFLINE", "1")
    splits = load_splits()
    if args.mode == "check":
        print({name: (len({r["doc_id"] for r in rows}), len(rows)) for name, rows in splits.items()})
    elif args.mode in ("legacy", "frozen"):
        bge(splits, args.output, baseline=args.mode == "legacy")
    elif args.mode == "train-tiny":
        tiny_train(splits, args.output)
    else:
        tiny_score(splits, args.output, args.mode.split("-")[1])


if __name__ == "__main__":
    main()
