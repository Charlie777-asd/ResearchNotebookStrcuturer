"""Optional GPU training, exported CPU scoring, and conditional distillation.

Keep training dependencies in a disposable notebook/virtualenv. Only original or
rights-cleared public materials should be copied into a hosted training session.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np

from academic_model_experiment import LABELS, calibrate, evaluate, load_splits, probabilities, target_ids

MODEL_IDS = {
    "setfit": "BAAI/bge-small-en-v1.5",
    "minilm": "microsoft/MiniLM-L12-H384-uncased",
    "teacher": "microsoft/deberta-v3-base",
}
LENGTH = 160


def _inputs(tokenizer, rows, framework):
    return tokenizer([row["context"] for row in rows], padding="max_length", truncation=True,
                     max_length=LENGTH, return_tensors=framework)


def train(kind, splits, folder):
    import torch
    from torch import nn
    from transformers import AutoModelForSequenceClassification, AutoTokenizer, set_seed

    set_seed(14)
    device = "cuda" if torch.cuda.is_available() else "cpu"
    if device != "cuda":
        raise RuntimeError("Select a GPU runtime for this training cell. Existing ONNX scoring is CPU-only.")

    folder.mkdir(parents=True, exist_ok=True)
    config = {"labels": LABELS, "model_id": MODEL_IDS["minilm" if kind == "distilled" else kind],
              "kind": kind, "max_length": LENGTH}
    if kind == "setfit":
        from datasets import Dataset
        from setfit import SetFitModel, Trainer, TrainingArguments

        def dataset(rows):
            return Dataset.from_dict({"text": [row["context"] for row in rows],
                                      "label": target_ids(rows).tolist()})

        model = SetFitModel.from_pretrained(MODEL_IDS[kind], device=device, labels=LABELS)
        model.model_body.max_seq_length = LENGTH
        trainer = Trainer(
            model=model, train_dataset=dataset(splits["train"]), eval_dataset=dataset(splits["dev"]),
            args=TrainingArguments(output_dir=str(folder / "training"), batch_size=8, num_epochs=2,
                                   max_steps=180, seed=14, sampling_strategy="oversampling", report_to="none"),
        )
        trainer.train()
        tokenizer = model.model_body.tokenizer
        linear = model.model_head
        indices = [list(linear.classes_).index(i) for i in range(len(LABELS))]

        class Pipeline(nn.Module):
            def __init__(self):
                super().__init__()
                self.body = model.model_body
                self.register_buffer("weights", torch.tensor(linear.coef_[indices], dtype=torch.float32).T)
                self.register_buffer("bias", torch.tensor(linear.intercept_[indices], dtype=torch.float32))

            def forward(self, input_ids, attention_mask):
                batch = {"input_ids": input_ids, "attention_mask": attention_mask}
                values = self.body(batch)["sentence_embedding"]
                if model.normalize_embeddings:
                    values = torch.nn.functional.normalize(values, p=2, dim=1)
                return values @ self.weights + self.bias

        pipeline = Pipeline()
    else:
        tokenizer = AutoTokenizer.from_pretrained(config["model_id"], trust_remote_code=False)
        model = AutoModelForSequenceClassification.from_pretrained(
            config["model_id"], num_labels=len(LABELS), trust_remote_code=False,
            id2label=dict(enumerate(LABELS)), label2id={label: i for i, label in enumerate(LABELS)},
        ).to(device)
        batches = {part: _inputs(tokenizer, splits[part], "pt") for part in ("train", "dev")}
        labels = {part: torch.from_numpy(target_ids(splits[part])) for part in ("train", "dev")}
        teacher_logits = None
        if kind == "distilled":
            teacher_path = folder.parent / "teacher/train-scores.npz"
            teacher = np.load(teacher_path)
            if teacher["ids"].tolist() != [row["id"] for row in splits["train"]]:
                raise ValueError("Teacher score IDs must match the training split exactly.")
            teacher_logits = torch.from_numpy(teacher["logits"])
        optimizer = torch.optim.AdamW(model.parameters(), lr=2e-5)
        best, selected = float("inf"), None

        def scores(part, idx):
            batch = {key: value[idx].to(device) for key, value in batches[part].items()}
            return model(**batch).logits

        for _ in range(6):
            model.train()
            for idx in torch.randperm(len(labels["train"])).split(8):
                optimizer.zero_grad()
                logits = scores("train", idx)
                loss = nn.functional.cross_entropy(logits, labels["train"][idx].to(device))
                if teacher_logits is not None:
                    temp = 2.0
                    target = nn.functional.softmax(teacher_logits[idx].to(device) / temp, dim=-1)
                    soft_loss = nn.functional.kl_div(nn.functional.log_softmax(logits / temp, dim=-1),
                                                     target, reduction="batchmean") * temp**2
                    loss = 0.5 * (loss + soft_loss)
                loss.backward()
                optimizer.step()
            model.eval()
            with torch.inference_mode():
                losses = [nn.functional.cross_entropy(scores("dev", i), labels["dev"][i].to(device)) * len(i)
                          for i in torch.arange(len(labels["dev"])).split(8)]
                loss = float(torch.stack(losses).sum()) / len(labels["dev"])
            if loss < best:
                best = loss
                selected = {key: value.cpu().detach().clone() for key, value in model.state_dict().items()}
        model.load_state_dict(selected)
        if kind == "teacher":
            model.eval()
            def predict(rows):
                batch = {key: value.to(device) for key, value in _inputs(tokenizer, rows, "pt").items()}
                with torch.inference_mode():
                    return model(**batch).logits.cpu().numpy()
            training_rows = splits["train"]
            train_scores = np.concatenate([predict(training_rows[i:i + 8]) for i in range(0, len(training_rows), 8)])
            np.savez(folder / "train-scores.npz", logits=train_scores, ids=[r["id"] for r in training_rows])
            evaluate("teacher_gpu_reference", predict, splits, folder)
            return

        class Pipeline(nn.Module):
            def __init__(self):
                super().__init__()
                self.model = model

            def forward(self, input_ids, attention_mask):
                return self.model(input_ids=input_ids, attention_mask=attention_mask).logits

        pipeline = Pipeline()

    pipeline = pipeline.cpu().eval()
    batch = _inputs(tokenizer, splits["train"][:2], "pt")
    keys = ["input_ids", "attention_mask"]
    examples = tuple(batch[key] for key in keys)
    tokenizer.save_pretrained(folder)
    (folder / "config-experiment.json").write_text(json.dumps(config, indent=2), encoding="utf-8")
    torch.onnx.export(pipeline, examples, str(folder / "model.fp32.onnx"), input_names=keys,
                      output_names=["logits"], dynamic_axes={key: {0: "batch"} for key in keys + ["logits"]},
                      opset_version=17, dynamo=False)
    import onnxruntime as ort
    from onnxruntime.quantization import QuantType, quantize_dynamic

    reference = ort.InferenceSession(str(folder / "model.fp32.onnx"), providers=["CPUExecutionProvider"])
    with torch.inference_mode():
        target = pipeline(*examples).numpy()
    actual = reference.run(None, dict(zip(keys, [x.numpy() for x in examples])))[0]
    np.testing.assert_allclose(actual, target, rtol=1e-3, atol=1e-3)
    quantize_dynamic(str(folder / "model.fp32.onnx"), str(folder / "model.int8.onnx"),
                     op_types_to_quantize=["MatMul", "Gemm"], weight_type=QuantType.QInt8)


def score(kind, mode, splits, folder, dev_only=False):
    import onnxruntime as ort
    from transformers import AutoTokenizer

    options = ort.SessionOptions()
    options.intra_op_num_threads = options.inter_op_num_threads = 1
    sess = ort.InferenceSession(str(folder / f"model.{mode}.onnx"), sess_options=options,
                                providers=["CPUExecutionProvider"])
    tokenizer = AutoTokenizer.from_pretrained(folder, local_files_only=True)
    input_names = {item.name for item in sess.get_inputs()}

    def predict(rows):
        encoded = _inputs(tokenizer, rows, "np")
        return sess.run(["logits"], {key: encoded[key].astype(np.int64) for key in input_names})[0]

    if dev_only:
        dev = splits["dev"]
        scores = predict(dev)
        policy = calibrate(scores, dev)
        probs = probabilities(scores, policy["temperature"])
        choices = probs.argmax(1)
        eligible = (probs.max(1) >= policy["threshold"]) & (choices != LABELS.index("unspecified"))
        summary = dict(policy, accuracy=float((choices == target_ids(dev)).mean()),
                       automatic_coverage=float(eligible.mean()))
        (folder / "development.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
        print(summary)
    else:
        evaluate(f"{kind}_{mode}", predict, splits, folder)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=["train", "dev", "fp32", "int8"])
    parser.add_argument("kind", choices=["setfit", "minilm", "teacher", "distilled"])
    parser.add_argument("--output", type=Path, default=Path("output/academic-gpu"))
    args = parser.parse_args()
    splits = load_splits()
    folder = args.output / args.kind
    if args.phase == "train":
        train(args.kind, splits, folder)
    else:
        score(args.kind, "int8" if args.phase == "dev" else args.phase, splits, folder,
              dev_only=args.phase == "dev")


if __name__ == "__main__":
    main()
