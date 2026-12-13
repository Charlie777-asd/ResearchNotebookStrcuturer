"""Train the pretrained reference and one student with persistent checkpoints."""
from __future__ import annotations

import argparse
from collections import Counter
import json
import math
from pathlib import Path
import time

import numpy as np

from .common import LABELS, REFERENCE, REVISIONS, STUDENT, digest, encode_context, file_digest, load_rows, write_json
from .metrics import evaluate, labels, select_policy, softmax
from .teacher import reviewed_development

PRIOR_CODES = {"B": "background_motivation", "O": "research_objectives", "L": "literature_related_work",
               "D": "data_collection", "X": "dataset_preparation", "A": "architecture_implementation",
               "P": "training_experimental_procedure", "E": "evaluation_methodology", "R": "experimental_results",
               "I": "interpretation", "U": "limitations", "C": "conclusion", "F": "future_work",
               "S": "references", "Q": "non_academic", "N": "unspecified"}


def aggregate(windows, owners, count):
    logits = np.asarray(windows)
    total = np.zeros((count, logits.shape[-1]), dtype=np.float64)
    np.add.at(total, owners, logits)
    return total / np.bincount(owners, minlength=count)[:, None]


def supplements(path):
    rows, document, texts = [], None, []
    def emit(doc, items):
        if doc:
            for i, (role, text) in enumerate(items):
                yield {"id": f"fixture-{doc}:{i}", "family_id": f"fixture-{doc}", "text": text,
                       "label": role, "annotation": "synthetic_supplementary", "split": "train",
                       "source_license": "https://www.gnu.org/licenses/agpl-3.0.html",
                       "previous": items[i - 1][1] if i else "", "next": items[i + 1][1] if i + 1 < len(items) else ""}
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        if line.startswith("@"):
            rows.extend(emit(document, texts))
            key, split, *_ = line[1:].split("|")
            document, texts = key if split == "train" else None, []
        elif document and "|" in line and not line.startswith("#"):
            role, text = line.split("|", 1)
            texts.append((PRIOR_CODES[role], text))
    rows.extend(emit(document, texts))
    return rows


def read_train(args, dev):
    public_rows = load_rows(args.train)
    if any(r["split"] != "train" or not r.get("source_license", "").startswith("https://creativecommons.org/")
           for r in public_rows):
        raise ValueError("Use the rights-cleared public training split.")
    if len(public_rows) < 5000 or len({r["document_id"] for r in public_rows}) < 100:
        raise ValueError("Require at least 5,000 public passages from 100 distinct documents before training.")
    families = {r["family_id"] for r in public_rows}
    if families & {r["family_id"] for r in dev}:
        raise ValueError("A document family crosses the train and reviewed-development split.")
    gate = json.loads(args.audit.read_text(encoding="utf-8"))
    if gate.get("train_sha256") != file_digest(args.train) or gate.get("dev_pool_sha256") != json.loads(
            args.development.with_suffix(".review.json").read_text(encoding="utf-8"))["pool_sha256"] or gate.get("confirmed_leaks") != 0:
        raise ValueError("Training requires a cleared overlap audit for the exact train/development pools.")
    teacher_report = json.loads(args.teacher_report.read_text(encoding="utf-8"))
    if teacher_report["development_sha256"] != file_digest(args.development):
        raise ValueError("Benchmark the registered teacher on this exact reviewed development set first.")
    if args.qualified_only and (not teacher_report["passed"] or args.supervision is None):
        raise ValueError("The focused student run requires a qualified teacher and approved supervision.")
    soft = {}
    if args.supervision is not None:
        stamp = json.loads(args.supervision.with_name("SUPERVISION.json").read_text(encoding="utf-8"))
        if (not teacher_report["passed"] or stamp["train_sha256"] != file_digest(args.train) or
                stamp["teacher_report_sha256"] != file_digest(args.teacher_report) or
                stamp["approved_sha256"] != file_digest(args.supervision)):
            raise ValueError("Teacher supervision was not verified for this run.")
        soft = {r["id"]: r for r in load_rows(args.supervision)}
        if args.qualified_only and not soft:
            raise ValueError("The qualified teacher yielded no approved training targets.")
    selected_families = {family for family in families if int(digest(["learning-curve-v1", family])[:12], 16) / 16**12 < args.fraction}
    rows = []
    for row in public_rows:
        if row["family_id"] not in selected_families:
            continue
        teacher = soft.get(row["id"])
        if not row["label"] and not teacher:
            continue
        rows.append(dict(row, label=row["label"] or teacher["label"],
                         label_weight=.55 if row["annotation"] == "heading_weak" else .7 if teacher else 1.0,
                         teacher_logits=teacher.get("teacher_logits") if teacher else None))
    if len(rows) < 300 or len({r["family_id"] for r in rows}) < 20:
        raise ValueError("Too few labelled public training passages in this stage.")
    if args.supplement:
        rows.extend(dict(row, label_weight=.7, teacher_logits=None) for row in supplements(args.supplement))
    missing = set(LABELS) - {row["label"] for row in rows}
    if args.qualified_only and missing:
        raise ValueError(f"Missing training supervision for {', '.join(sorted(missing))}.")
    return rows


def ready_checkpoint(folder):
    candidates = sorted(folder.glob("checkpoint-*"), key=lambda p: int(p.name.split("-")[-1]), reverse=True)
    for checkpoint in candidates:
        if all((checkpoint / name).is_file() for name in ("trainer_state.json", "optimizer.pt", "scheduler.pt", "model.safetensors")):
            return str(checkpoint)
    if candidates:
        raise ValueError("All saved checkpoints appear partial. Restore the previous completed checkpoint or use a fresh run directory.")
    return None


def train(args):
    import torch
    from datasets import Dataset
    from transformers import (AutoModelForSequenceClassification, AutoTokenizer, DataCollatorWithPadding,
                              EarlyStoppingCallback, Trainer, TrainingArguments, set_seed)

    if not torch.cuda.is_available():
        raise RuntimeError("Use a CUDA training runtime. Published ONNX inference stays CPU-only.")
    dev = reviewed_development(args.development)
    rows = read_train(args, dev)
    name = STUDENT if args.kind == "student" else REFERENCE
    revision = REVISIONS[name]
    if args.revision and args.revision != revision:
        raise ValueError("Use the pinned model SHA from the V8 registry.")
    identity = {
        "model": name, "revision": revision, "seed": args.seed, "window": args.window, "fraction": args.fraction,
        "epochs": args.epochs, "batch": args.batch, "kind": args.kind,
        "train_sha256": file_digest(args.train), "development_sha256": file_digest(args.development),
        "teacher_report_sha256": file_digest(args.teacher_report), "audit_sha256": file_digest(args.audit),
        "supervision_sha256": file_digest(args.supervision) if args.supervision else None,
        "supplement_sha256": file_digest(args.supplement) if args.supplement else None,
        "input_contract": "source-context-1", "labels": list(LABELS),
    }
    args.out.mkdir(parents=True, exist_ok=True)
    stamp = args.out / "RUN.json"
    if stamp.exists() and json.loads(stamp.read_text(encoding="utf-8")) != identity:
        raise ValueError("The checkpoint directory belongs to a different run configuration.")
    if (args.out / "DEVELOPMENT.json").exists():
        completed = json.loads((args.out / "DEVELOPMENT.json").read_text(encoding="utf-8"))
        if completed["selected_weight_sha256"] != file_digest(args.out / "selected/model.safetensors"):
            raise ValueError("The selected checkpoint checksum changed.")
        print(f"Verified run state already has a selected model: {args.out}")
        return
    write_json(stamp, identity)
    resume = ready_checkpoint(args.out / "checkpoints")
    set_seed(args.seed)
    tokenizer = AutoTokenizer.from_pretrained(name, revision=revision, trust_remote_code=False, use_fast=True)
    model = AutoModelForSequenceClassification.from_pretrained(
        name, revision=revision, trust_remote_code=False,
        use_safetensors=(name == REFERENCE),
        num_labels=len(LABELS), id2label=dict(enumerate(LABELS)), label2id={role: i for i, role in enumerate(LABELS)},
    )

    def windows(examples, training):
        features, owners = [], []
        for i, row in enumerate(examples):
            text = row
            if training and int(digest(["heading-dropout", args.seed, row["id"]])[:4], 16) % 5 == 0:
                text = dict(row, headings=[])
            tokens = encode_context(tokenizer, text, args.window)
            for part in tokens:
                features.append(dict(part, labels=LABELS.index(row["label"]),
                    sample_weight=row.get("label_weight", 1.0) / len(tokens),
                    teacher_values=row.get("teacher_logits") or [0.] * len(LABELS),
                    has_teacher=row.get("teacher_logits") is not None))
                owners.append(i)
        return Dataset.from_list(features), np.asarray(owners, dtype=np.int64)

    train_ds, _ = windows(rows, True)
    dev_ds, dev_owners = windows(dev, False)
    hard_counts = np.bincount(labels(rows), minlength=len(LABELS))
    weights = np.sqrt(np.median(hard_counts[hard_counts > 0]) / np.maximum(hard_counts, 1)).clip(.5, 3.)
    padding = DataCollatorWithPadding(tokenizer, pad_to_multiple_of=8)

    def collate(features):
        items = [dict(row) for row in features]
        weight = torch.tensor([x.pop("sample_weight") for x in items])
        known = torch.tensor([x.pop("has_teacher") for x in items])
        values = torch.tensor([x.pop("teacher_values") for x in items])
        batch = padding(items)
        return dict(batch, sample_weight=weight, teacher_mask=known, teacher_values=values)

    class RoleTrainer(Trainer):
        def compute_loss(self, model, inputs, return_outputs=False, num_items_in_batch=None):
            weight = inputs.pop("sample_weight")
            distill = inputs.pop("teacher_mask")
            values = inputs.pop("teacher_values")
            expected = inputs.pop("labels")
            prediction = model(**inputs)
            scores = prediction.logits
            hard = torch.nn.functional.cross_entropy(scores, expected, reduction="none")
            if distill.any() and model.training:
                t = 2.0
                soft = torch.nn.functional.kl_div(
                    torch.nn.functional.log_softmax(scores / t, dim=1),
                    torch.nn.functional.softmax(values / t, dim=1), reduction="none").sum(1) * t**2
                hard = torch.where(distill, .65 * hard + .35 * soft, hard)
            if model.training:
                weight = weight * torch.tensor(weights, dtype=weight.dtype, device=weight.device)[expected]
            loss = (weight * hard).sum() / weight.sum().clamp_min(1e-9)
            return (loss, prediction) if return_outputs else loss

    def compute_metrics(batch):
        grouped = aggregate(batch.predictions, dev_owners, len(dev))
        result = evaluate(dev, softmax(grouped))
        return {"macro_f1": result["macro_f1"], "accuracy": result["accuracy"]}

    accumulation = max(1, 24 // args.batch)
    steps = max(8, min(200, math.ceil(len(train_ds) / (args.batch * accumulation)) // 2))
    trainer = RoleTrainer(model=model, train_dataset=train_ds, eval_dataset=dev_ds, data_collator=collate,
        processing_class=tokenizer, compute_metrics=compute_metrics,
        callbacks=[EarlyStoppingCallback(early_stopping_patience=3, early_stopping_threshold=.001)],
        args=TrainingArguments(
            output_dir=str(args.out / "checkpoints"), num_train_epochs=args.epochs,
            eval_strategy="steps", eval_steps=steps, save_strategy="steps", save_steps=steps, save_total_limit=3,
            logging_steps=max(4, steps // 2), per_device_train_batch_size=args.batch,
            per_device_eval_batch_size=args.batch, gradient_accumulation_steps=accumulation,
            lr_scheduler_type="linear", learning_rate=2e-5, warmup_ratio=.1, weight_decay=.01,
            seed=args.seed, data_seed=args.seed, load_best_model_at_end=True,
            metric_for_best_model="macro_f1", greater_is_better=True, fp16=True, eval_accumulation_steps=8,
            report_to=[], save_safetensors=True, remove_unused_columns=False, dataloader_num_workers=0,
        ))
    started = time.monotonic()
    trainer.train(resume_from_checkpoint=resume)
    trainer.save_model(str(args.out / "selected"))
    tokenizer.save_pretrained(args.out / "selected")
    dev_logits = aggregate(trainer.predict(dev_ds).predictions, dev_owners, len(dev))
    policy = select_policy(dev, dev_logits)
    score = evaluate(dev, softmax(dev_logits, policy["temperature"]), threshold=policy["threshold"], bootstrap=1000)
    score.update({"policy": policy, "run": identity, "train_support": dict(Counter(r["label"] for r in rows)),
                  "training_windows": len(train_ds), "training_families": len({r["family_id"] for r in rows}),
                  "selected_weight_sha256": file_digest(args.out / "selected/model.safetensors"),
                  "training_seconds_this_session": round(time.monotonic() - started, 2),
                  "gpu_peak_mib": round(torch.cuda.max_memory_reserved()/2**20, 1),
                  "checkpoint_history": trainer.state.log_history})
    np.save(args.out / "development-logits.npy", dev_logits, allow_pickle=False)
    write_json(args.out / "DEVELOPMENT.json", score)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--kind", choices=["student", "reference"], required=True)
    for flag in ("train", "development", "out", "teacher-report", "audit"):
        parser.add_argument("--" + flag, type=Path, required=True)
    parser.add_argument("--supplement", type=Path)
    parser.add_argument("--supervision", type=Path)
    parser.add_argument("--qualified-only", action="store_true", help="Require verified teacher supervision for this student run.")
    parser.add_argument("--revision")
    parser.add_argument("--seed", type=int, choices=[13, 41, 79], default=13)
    parser.add_argument("--window", type=int, choices=[256, 512], default=256)
    parser.add_argument("--fraction", type=float, choices=[.25, .5, 1.0], default=1.0)
    parser.add_argument("--epochs", type=int, default=5)
    parser.add_argument("--batch", type=int, choices=[2, 4, 8, 12], default=8)
    args = parser.parse_args()
    train(args)


if __name__ == "__main__":
    main()
