"""
research_engine/config.py — Fixed RLE Model & Runtime Configuration.
"""

from __future__ import annotations

import os


BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MODELS_DIR = os.path.join(BASE_DIR, "models")
CACHE_DIR = os.path.join(BASE_DIR, ".rle_cache")

# Fixed Model 1: all-MiniLM-L6-v2 (ONNX CPU, INT8 quantized if validated)
MINILM_DIR = os.path.join(MODELS_DIR, "minilm")
MINILM_ONNX_CANDIDATES = (
    os.path.join(MINILM_DIR, "onnx", "model_quint8_avx2.onnx"),
    os.path.join(MINILM_DIR, "onnx", "model.onnx"),
)
MINILM_TOKENIZER_PATH = os.path.join(MINILM_DIR, "tokenizer.json")
MINILM_MAX_SEQ_LEN = 256

# Fixed Model 2: Qwen2.5-0.5B-Instruct (GGUF Q4_K_M, llama.cpp CPU — disabled cleanly by default on incompatible/low-RAM 4GB hosts)
QWEN_DIR = os.path.join(MODELS_DIR, "qwen")
QWEN_GGUF_PATH = os.path.join(QWEN_DIR, "qwen2.5-0.5b-instruct-q4_k_m.gguf")
QWEN_CTX_TOKENS = 2048
QWEN_MAX_NEW_TOKENS = int(os.environ.get("RLE_QWEN_MAX_TOKENS", "256"))
QWEN_ENABLE_ENHANCEMENT = os.environ.get("RLE_ENABLE_QWEN", "false").lower() in ("1", "true", "yes")
QWEN_INACTIVITY_UNLOAD_SEC = int(os.environ.get("RLE_QWEN_IDLE_SEC", "90"))
QWEN_MIN_FREE_RAM_MB = int(os.environ.get("RLE_QWEN_MIN_FREE_MB", "420"))

DEFAULT_CPU_THREADS = min(2, max(1, int(os.environ.get("RLE_CPU_THREADS", "2"))))
MAX_CHUNKS_PER_DOC = int(os.environ.get("RLE_MAX_CHUNKS", "1500"))
MAX_RETRIEVAL_CONTEXT_CHARS = int(os.environ.get("RLE_MAX_CONTEXT_CHARS", "3200"))
MAX_CHUNK_CHARS = 1800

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
        "id": "all-MiniLM-L6-v2",
        "role": "semantic_encoder",
        "repository": "sentence-transformers/all-MiniLM-L6-v2",
        "filename": "onnx/model_quint8_avx2.onnx + tokenizer.json",
        "runtime": "onnxruntime (CPU, INT8 AVX2)",
        "max_sequence_tokens": MINILM_MAX_SEQ_LEN,
        "license": "Apache-2.0",
    },
    {
        "id": "Qwen2.5-0.5B-Instruct",
        "role": "optional_response_enhancer",
        "repository": "Qwen/Qwen2.5-0.5B-Instruct-GGUF",
        "filename": "qwen2.5-0.5b-instruct-q4_k_m.gguf",
        "runtime": "llama-cpp-python (CPU, Q4_K_M, n_ctx=2048, max_tokens=256)",
        "max_context_tokens": QWEN_CTX_TOKENS,
        "license": "Apache-2.0",
    },
]
