"""Export a selected research checkpoint, then verify FP32 and INT8 on one input contract."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import shutil
import time

import numpy as np

from .common import LABELS, encode_context, file_digest, write_json
from .student import aggregate


def ort_session(path):
    import onnxruntime as ort
    options = ort.SessionOptions()
    options.intra_op_num_threads = 2
    options.inter_op_num_threads = 1
    return ort.InferenceSession(str(path), sess_options=options, providers=["CPUExecutionProvider"])


class CpuRoles:
    def __init__(self, folder, mode):
        start = time.perf_counter()
        self.folder = folder
        self.contract = json.loads((folder / "CONTRACT.json").read_text(encoding="utf-8"))
        if self.contract["labels"] != list(LABELS):
            raise ValueError("Artifact label ordering differs from the registered ontology.")
        path = folder / f"role.{mode}.onnx"
        if file_digest(path) != self.contract["sha256"][mode]:
            raise ValueError("ONNX artifact changed after export.")
        for relpath, expected in self.contract["tokenizer_sha256"].items():
            if file_digest(folder / "tokenizer" / relpath) != expected:
                raise ValueError("Tokenizer changed after export.")
        self.tokenizer = CpuTokenizer(folder / "tokenizer/tokenizer.json", self.contract["tokenizer_protocol"])
        self.session = ort_session(path)
        self.input_names = [entry.name for entry in self.session.get_inputs()]
        self.cold_ms = (time.perf_counter() - start) * 1000

    def predict(self, rows):
        window = self.contract["window"]
        inputs, owners, predictions = [], [], []
        for i, row in enumerate(rows):
            sample = encode_context(self.tokenizer, row, window)
            inputs.extend(sample)
            owners.extend([i] * len(sample))
        for start in range(0, len(inputs), 8):
            encoded = self.tokenizer.pad(inputs[start:start + 8])
            predictions.append(self.session.run(["logits"],
                {name: encoded[name].astype(np.int64) for name in self.input_names})[0])
        return aggregate(np.concatenate(predictions), np.asarray(owners), len(rows))


class CpuTokenizer:
    def __init__(self, path, protocol):
        from tokenizers import Tokenizer
        self.codec = Tokenizer.from_file(str(path))
        self.codec.no_padding()
        self.codec.no_truncation()
        self.prefix, self.suffix = protocol["prefix"], protocol["suffix"]
        self.pad_id = protocol["pad_id"]

    def encode(self, text, **options):
        return self.codec.encode(text, add_special_tokens=False).ids

    def num_special_tokens_to_add(self, pair=False):
        return len(self.prefix) + len(self.suffix)

    def build_inputs_with_special_tokens(self, tokens):
        return self.prefix + tokens + self.suffix

    def pad(self, rows):
        width = max(len(row["input_ids"]) for row in rows)
        ids = np.full((len(rows), width), self.pad_id, dtype=np.int64)
        attention = np.zeros_like(ids)
        for i, row in enumerate(rows):
            n = len(row["input_ids"])
            ids[i, :n] = row["input_ids"]
            attention[i, :n] = row["attention_mask"]
        return {"input_ids": ids, "attention_mask": attention}


def export(run, out):
    import torch
    from torch import nn
    from transformers import AutoModelForSequenceClassification, AutoTokenizer
    from onnxruntime.quantization import QuantType, quantize_dynamic

    model_path = run / "selected"
    selected = json.loads((run / "DEVELOPMENT.json").read_text(encoding="utf-8"))
    if file_digest(model_path / "model.safetensors") != selected["selected_weight_sha256"]:
        raise ValueError("Only the selected development checkpoint can be exported.")
    config = selected["run"]
    tokenizer = AutoTokenizer.from_pretrained(model_path, local_files_only=True, use_fast=True)
    trained = AutoModelForSequenceClassification.from_pretrained(model_path, local_files_only=True,
                    attn_implementation="eager", use_safetensors=True).cpu().eval()
    if tuple(trained.config.id2label[i] for i in range(len(LABELS))) != LABELS:
        raise ValueError("Checkpoint label ordering changed.")

    class Graph(nn.Module):
        def __init__(self):
            super().__init__()
            self.model = trained

        def forward(self, input_ids, attention_mask):
            return self.model(input_ids=input_ids, attention_mask=attention_mask).logits

    out.mkdir(parents=True, exist_ok=True)
    sample = [{"text": "The corrected estimate was 8.7 ± 0.03 units.",
               "previous": "The initial estimate was biased by the measurement setup."},
              {"text": "The target remains within the export window. " * 130, "headings": ["Study notes"]}]
    tokens = [part for row in sample for part in encode_context(tokenizer, row, config["window"])]
    padded = tokenizer.pad(tokens[:2], return_tensors="pt")
    keys = ("input_ids", "attention_mask")
    args = tuple(padded[key] for key in keys)
    graph = Graph().eval()
    with torch.inference_mode():
        target = graph(*args).numpy()
    fp32 = out / "role.fp32.onnx"
    ort_path = out / "role.int8.onnx"
    torch.onnx.export(graph, args, str(fp32), opset_version=17, export_params=True, dynamo=False, input_names=list(keys),
        output_names=["logits"], dynamic_axes={**{name: {0: "batch", 1: "tokens"} for name in keys}, "logits": {0: "batch"}})
    feed = {name: tensor.numpy() for name, tensor in zip(keys, args)}
    onnx_fp = ort_session(fp32).run(["logits"], feed)[0]
    np.testing.assert_allclose(onnx_fp, target, atol=4e-4, rtol=2e-3)
    quantize_dynamic(str(fp32), str(ort_path), weight_type=QuantType.QInt8,
                     op_types_to_quantize=["MatMul", "Gemm"], per_channel=True)
    onnx_int = ort_session(ort_path).run(["logits"], feed)[0]
    if not np.isfinite(onnx_int).all() or onnx_int.shape != onnx_fp.shape:
        raise ValueError("INT8 export did not produce finite role logits.")
    tokenizer.save_pretrained(out / "tokenizer")
    sentinel = next(i for i in range(len(tokenizer)) if i not in tokenizer.all_special_ids)
    layout = tokenizer.build_inputs_with_special_tokens([sentinel])
    offset = layout.index(sentinel)
    protocol = {"prefix": layout[:offset], "suffix": layout[offset + 1:], "pad_id": tokenizer.pad_token_id}
    portable = CpuTokenizer(out / "tokenizer/tokenizer.json", protocol)
    portable_tokens = [part for row in sample for part in encode_context(portable, row, config["window"])]
    if tokenizer.padding_side != "right" or portable_tokens != tokens:
        raise ValueError("The portable CPU tokenizer does not reproduce the training token IDs.")
    tokenizer_files = {path.name: file_digest(path) for path in (out / "tokenizer").iterdir() if path.is_file()}
    write_json(out / "CONTRACT.json", {
        "labels": list(LABELS), "window": config["window"], "input_contract": config["input_contract"],
        "model": config["model"], "model_revision": config["revision"], "weight_sha256": selected["selected_weight_sha256"],
        "development_sha256": config["development_sha256"], "train_sha256": config["train_sha256"],
        "audit_sha256": config["audit_sha256"], "tokenizer_sha256": tokenizer_files,
        "tokenizer_protocol": protocol,
        "sha256": {"fp32": file_digest(fp32), "int8": file_digest(ort_path)},
        "bytes": {"fp32": fp32.stat().st_size, "int8": ort_path.stat().st_size},
        "export_smoke_fp32_max_abs_delta": float(np.abs(onnx_fp - target).max()),
        "export_smoke_int8_max_abs_delta": float(np.abs(onnx_int - onnx_fp).max()),
        "release_evaluation": "pending reviewed independent evaluation",
    })
    license_file = model_path / "LICENSE"
    if license_file.is_file():
        shutil.copy2(license_file, out / "UPSTREAM-LICENSE.txt")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    export(args.run, args.out)


if __name__ == "__main__":
    main()
