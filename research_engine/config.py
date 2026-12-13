"""research_engine/config.py — Fixed RLE Model & Runtime Configuration.

Designed for 4 GB RAM / AMD Ryzen 3 hosts:
  - Single authoritative model: BAAI/bge-small-en-v1.5 INT8 ONNX (CPU)
  - Zero external AI API dependency
  - Deterministic TF-IDF fallback
  - Lazy initialization, bounded CPU thread count
"""

from __future__ import annotations

import os

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MODELS_DIR = os.path.join(BASE_DIR, "models")
CACHE_DIR = os.path.join(BASE_DIR, ".rle_cache")

# Single authoritative semantic encoder: BAAI/bge-small-en-v1.5 INT8 ONNX (CPU)
BGE_DIR = os.path.join(MODELS_DIR, "bge-small-en-v1.5")
BGE_ONNX_PATH = os.path.join(BGE_DIR, "onnx", "model_quantized_int8.onnx")
BGE_TOKENIZER_PATH = os.path.join(BGE_DIR, "tokenizer.json")
BGE_MAX_SEQ_LEN = 512

# TF-IDF fallback (always available, no model files needed)
TFIDF_AVAILABLE = True

DEFAULT_CPU_THREADS = min(2, max(1, int(os.environ.get("RLE_CPU_THREADS", "2"))))
MAX_CHUNKS_PER_DOC = int(os.environ.get("RLE_MAX_CHUNKS", "1500"))
MAX_RETRIEVAL_CONTEXT_CHARS = int(os.environ.get("RLE_MAX_CONTEXT_CHARS", "3200"))
MAX_CHUNK_CHARS = 1800

# Optional integration feature flag: keep STRUCTURA Pulse disabled until live Supabase verification passes
STRUCTURA_PULSE_ENABLED = os.environ.get("STRUCTURA_PULSE_ENABLED", "0").strip().lower() in ("1", "true", "yes")
PULSE_CONFIG = {
    "enabled": bool(STRUCTURA_PULSE_ENABLED),
    "configured": False,
    "status": "enabled" if STRUCTURA_PULSE_ENABLED else "disabled",
    "reason": "" if STRUCTURA_PULSE_ENABLED else "Disabled pending live Supabase verification",
}

CLASSIFIER_CONFIG = {
    "weights": {
        "heading": 0.36,
        "rules": 0.14,
        "keywords": 0.22,
        "semantic": 0.28,
    },
    "min_confidence_score": 0.23,
    "ambiguity_margin": 0.05,
    "heading_lock_override": 0.65,
    "neighbor_context_bonus": 0.08,
}

FIXED_MODELS_REGISTRY = [
    {
        "id": "BAAI/bge-small-en-v1.5",
        "name": "BAAI/bge-small-en-v1.5",
        "role": "semantic_encoder",
        "repository": "BAAI/bge-small-en-v1.5",
        "filename": "onnx/model_quantized_int8.onnx + tokenizer.json",
        "runtime": "onnxruntime (CPU, INT8)",
        "max_sequence_tokens": BGE_MAX_SEQ_LEN,
        "max_sequence_length": BGE_MAX_SEQ_LEN,
        "embedding_dimension": 384,
        "license": "MIT",
    },
]
