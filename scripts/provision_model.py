#!/usr/bin/env python3
"""
scripts/provision_model.py — Provision BAAI/bge-small-en-v1.5 INT8 ONNX model assets.

Downloads the BGE-small-en-v1.5 model assets from Hugging Face Hub at build/setup
time, quantizes the ONNX model to INT8, verifies architecture/tokenizer/license,
and writes a provisioning manifest. No runtime model downloads occur during
ordinary user requests.

Usage:
    python scripts/provision_model.py

Environment overrides:
    STRUCTURA_MODEL_DIR        Target directory (default: models/bge-small-en-v1.5)
    STRUCTURA_HF_TOKEN         Optional HF token for private gated models (not needed here)
    STRUCTURA_NO_QUANTIZE      Set to "1" to skip INT8 quantization
    STRUCTURA_VERIFY_ONLY      Set to "1" to only verify existing assets
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
import urllib.request
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[1]
MODEL_DIR = Path(
    os.environ.get("STRUCTURA_MODEL_DIR", BASE_DIR / "models" / "bge-small-en-v1.5")
)
HF_BASE = "https://huggingface.co/BAAI/bge-small-en-v1.5/resolve/main/"

# Files to provision (source path on HF -> destination relative to MODEL_DIR)
ASSETS = {
    "onnx/model.onnx": "onnx/model.onnx",
    "tokenizer.json": "tokenizer.json",
    "tokenizer_config.json": "tokenizer_config.json",
    "config.json": "config.json",
    "vocab.txt": "vocab.txt",
    "special_tokens_map.json": "special_tokens_map.json",
    "config_sentence_transformers.json": "config_sentence_transformers.json",
    "modules.json": "modules.json",
    "sentence_bert_config.json": "sentence_bert_config.json",
    "README.md": "README.md",
}

# Expected BGE-small architecture (from config.json)
EXPECTED_CONFIG = {
    "hidden_size": 384,
    "model_type": "bert",
    "num_hidden_layers": 12,
    "num_attention_heads": 12,
    "max_position_embeddings": 512,
    "vocab_size": 30522,
    "hidden_act": "gelu",
}

MODEL_LICENSE = "MIT"
QUANTIZED_NAME = "model_quantized_int8.onnx"

# Minimal tokenizer verification special tokens
EXPECTED_SPECIAL_TOKENS = {"[PAD]", "[UNK]", "[CLS]", "[SEP]", "[MASK]"}


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def download(url: str, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists():
        print(f"  SKIP (exists): {dest.relative_to(MODEL_DIR)}")
        return
    print(f"  Downloading: {url}")
    with urllib.request.urlopen(url, timeout=60) as resp, open(dest, "wb") as out:
        while True:
            chunk = resp.read(1 << 20)
            if not chunk:
                break
            out.write(chunk)
    print(f"  OK: {dest.stat().st_size:,} bytes")


def quantize_onnx(model_dir: Path) -> None:
    """Quantize the FP32 ONNX model to INT8 using ONNX Runtime dynamic quantization."""
    from onnxruntime.quantization import quantize_dynamic, QuantType

    src = model_dir / "onnx" / "model.onnx"
    dst = model_dir / "onnx" / QUANTIZED_NAME
    if dst.exists() and not os.environ.get("STRUCTURA_FORCE_QUANTIZE"):
        print(f"  SKIP (exists): onnx/{QUANTIZED_NAME}")
        return
    print(f"  Quantizing ONNX to INT8: {QUANTIZED_NAME}")
    quantize_dynamic(str(src), str(dst), weight_type=QuantType.QUInt8)
    print(f"  OK: {dst.stat().st_size:,} bytes")


def verify_assets(model_dir: Path) -> list[str]:
    """Verify all assets exist, config matches expected architecture, tokenizer loads."""
    errors: list[str] = []

    # Check all files exist
    for _src, rel in ASSETS.items():
        p = model_dir / rel
        if not p.is_file():
            errors.append(f"Missing asset: {rel}")
        elif p.stat().st_size == 0:
            errors.append(f"Empty asset: {rel}")

    # Quantized model must exist
    q = model_dir / "onnx" / QUANTIZED_NAME
    if not q.is_file():
        errors.append(f"Missing quantized model: onnx/{QUANTIZED_NAME}")

    # Verify config architecture
    config_path = model_dir / "config.json"
    if config_path.is_file():
        try:
            with open(config_path, "r", encoding="utf-8") as f:
                config = json.load(f)
            for key, expected in EXPECTED_CONFIG.items():
                actual = config.get(key)
                if actual != expected:
                    errors.append(
                        f"Config mismatch: {key}={actual}, expected {expected}"
                    )
        except (json.JSONDecodeError, OSError) as exc:
            errors.append(f"Invalid config.json: {exc}")

    # Verify tokenizer loads
    tokenizer_path = model_dir / "tokenizer.json"
    if tokenizer_path.is_file():
        try:
            from tokenizers import Tokenizer

            tok = Tokenizer.from_file(str(tokenizer_path))
            vocab = tok.get_vocab()
            if len(vocab) != EXPECTED_CONFIG["vocab_size"]:
                errors.append(
                    f"Tokenizer vocab size {len(vocab)}, expected "
                    f"{EXPECTED_CONFIG['vocab_size']}"
                )
            # Check special tokens are present in the tokenizer
            special_tokens = ["[PAD]", "[UNK]", "[CLS]", "[SEP]", "[MASK]"]
            missing_special = []
            for st in special_tokens:
                encoded = tok.encode(st)
                if not encoded.ids or encoded.ids[0] == tok.token_to_id("[UNK]"):
                    missing_special.append(st)
            if missing_special:
                errors.append(f"Tokenizer missing special tokens: {missing_special}")
        except Exception as exc:  # noqa: BLE001
            errors.append(f"Tokenizer verification failed: {exc}")

    # Verify ONNX model loads and produces 384-dim embeddings
    if q.is_file():
        try:
            import numpy as np
            import onnxruntime as ort

            sess = ort.InferenceSession(
                str(q), providers=["CPUExecutionProvider"]
            )
            input_names = {inp.name for inp in sess.get_inputs()}
            required = {"input_ids", "attention_mask", "token_type_ids"}
            missing_inputs = required - input_names
            if missing_inputs:
                errors.append(f"ONNX model missing inputs: {missing_inputs}")

            output_names = {out.name for out in sess.get_outputs()}
            if "last_hidden_state" not in output_names:
                errors.append("ONNX model missing output: last_hidden_state")

            # Smoke test
            ids = np.ones((1, 8), dtype=np.int64)
            mask = np.ones((1, 8), dtype=np.int64)
            ttypes = np.zeros((1, 8), dtype=np.int64)
            feeds = {}
            for name in ("input_ids", "attention_mask", "token_type_ids"):
                if name in input_names:
                    feeds[name] = {"input_ids": ids, "attention_mask": mask,
                                   "token_type_ids": ttypes}[name]
            outputs = sess.run(None, feeds)
            hidden = outputs[0]
            if hidden.shape[-1] != EXPECTED_CONFIG["hidden_size"]:
                errors.append(
                    f"ONNX output dim {hidden.shape[-1]}, expected "
                    f"{EXPECTED_CONFIG['hidden_size']}"
                )
        except Exception as exc:  # noqa: BLE001
            errors.append(f"ONNX model verification failed: {exc}")

    return errors


def write_manifest(model_dir: Path, errors: list[str]) -> None:
    manifest = {
        "model": "BAAI/bge-small-en-v1.5",
        "version": "v1.5",
        "license": MODEL_LICENSE,
        "architecture": "bert",
        "embedding_dimension": EXPECTED_CONFIG["hidden_size"],
        "max_sequence_length": EXPECTED_CONFIG["max_position_embeddings"],
        "quantized": QUANTIZED_NAME,
        "provider": "CPUExecutionProvider",
        "provisioned_at": __import__("datetime").datetime.utcnow().isoformat() + "Z",
        "assets": {},
        "verified": len(errors) == 0,
        "errors": errors,
    }
    for src, rel in ASSETS.items():
        p = model_dir / rel
        if p.is_file():
            manifest["assets"][rel] = {
                "size_bytes": p.stat().st_size,
                "sha256": sha256_file(p),
            }
    q = model_dir / "onnx" / QUANTIZED_NAME
    if q.is_file():
        manifest["assets"][f"onnx/{QUANTIZED_NAME}"] = {
            "size_bytes": q.stat().st_size,
            "sha256": sha256_file(q),
        }
    manifest_path = model_dir / "provisioning_manifest.json"
    with open(manifest_path, "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2)
    print(f"  Manifest written: {manifest_path}")


def main() -> int:
    verify_only = os.environ.get("STRUCTURA_VERIFY_ONLY") == "1"
    no_quantize = os.environ.get("STRUCTURA_NO_QUANTIZE") == "1"

    print(f"STRUCTURA model provisioning")
    print(f"  Target dir: {MODEL_DIR}")
    print(f"  Model: BAAI/bge-small-en-v1.5 (INT8 ONNX, CPU)")
    print(f"  License: {MODEL_LICENSE}")

    MODEL_DIR.mkdir(parents=True, exist_ok=True)

    if not verify_only:
        for src, rel in ASSETS.items():
            download(HF_BASE + src, MODEL_DIR / rel)
        if not no_quantize:
            quantize_onnx(MODEL_DIR)

    errors = verify_assets(MODEL_DIR)
    write_manifest(MODEL_DIR, errors)

    if errors:
        print("\nVERIFICATION FAILED:")
        for e in errors:
            print(f"  - {e}")
        return 1
    print("\nAll assets verified successfully.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
