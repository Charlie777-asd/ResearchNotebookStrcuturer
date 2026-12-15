"""research_engine/intelligence/model_interface.py — BGE-Only Low-Memory Model Manager.

Designed for 4 GB RAM / AMD Ryzen 3 hosts:
  - Single authoritative model: BAAI/bge-small-en-v1.5 INT8 ONNX (CPU)
  - Zero external AI API dependency
  - Deterministic TF-IDF fallback
  - Lazy initialization (0 models loaded at app startup; 0 downloads during startup)
  - Bounded CPU thread count (max 2 threads), n_ctx=512, deterministic inference
  - Graceful fallback to TF-IDF when BGE files unavailable
"""

from __future__ import annotations

import gc
import os
import threading
import time

import psutil

from research_engine.config import (
    DEFAULT_CPU_THREADS,
    BGE_MAX_SEQ_LEN,
    BGE_ONNX_PATH,
    BGE_TOKENIZER_PATH,
    FIXED_MODELS_REGISTRY,
)


class ModelManager:
    """Thread-safe manager for BAAI/bge-small-en-v1.5 INT8 ONNX semantic encoder.

    Strict exclusivity: only BGE INT8 ONNX is ever loaded. MiniLM and Qwen
    integrations completely removed. TF-IDF fallback is always available.
    Bounded CPU thread count (max 2 threads), n_ctx=512.
    Graceful fallback when BGE weights unavailable or runtime unsupported.
    """

    def __init__(self):
        self._lock = threading.Lock()
        self._minilm_session = None
        self._minilm_tokenizer = None
        self._minilm_path: str = ""
        self._idle_timer: threading.Timer | None = None
        self._cancel_event = threading.Event()
        self.telemetry: dict = {
            "minilm_load_ms": None,
            "minilm_loaded": False,
        }

    def get_memory_info(self) -> dict:
        try:
            proc = psutil.Process(os.getpid())
            vm = psutil.virtual_memory()
            return {
                "process_rss_mb": round(proc.memory_info().rss / (1024 * 1024), 2),
                "system_total_gb": round(vm.total / (1024 ** 3), 2),
                "system_available_mb": round(vm.available / (1024 ** 2), 1),
            }
        except Exception:
            return {"process_rss_mb": 0.0, "system_total_gb": 0.0, "system_available_mb": 0.0}

    def has_minilm_files(self) -> bool:
        # Kept for backward compatibility; BGE is now the sole encoder
        return bool(os.path.exists(BGE_ONNX_PATH) and os.path.getsize(BGE_ONNX_PATH) > 100_000)

    def has_bge_files(self) -> bool:
        return bool(os.path.exists(BGE_ONNX_PATH) and os.path.getsize(BGE_ONNX_PATH) > 100_000) and os.path.exists(BGE_TOKENIZER_PATH)

    def _unload_minilm_locked(self) -> None:
        if self._minilm_session is not None or self._minilm_tokenizer is not None:
            self._minilm_session = None
            self._minilm_tokenizer = None
            self.telemetry["minilm_loaded"] = False
            gc.collect()

    def unload_all(self) -> None:
        with self._lock:
            self._unload_minilm_locked()
            gc.collect()

    def acquire_minilm(self):
        """Load BGE INT8 ONNX session + tokenizer sequentially.

        Returns (session, tokenizer) or (None, None) if unavailable.
        """
        with self._lock:
            # Always unload any previous model first (strict exclusivity)
            self._unload_minilm_locked()

            if not self.has_bge_files():
                return None, None

            try:
                import onnxruntime as ort
                from tokenizers import Tokenizer

                t0 = time.perf_counter()
                opts = ort.SessionOptions()
                opts.intra_op_num_threads = DEFAULT_CPU_THREADS
                opts.inter_op_num_threads = 1
                opts.enable_cpu_mem_arena = False
                sess = ort.InferenceSession(
                    BGE_ONNX_PATH,
                    sess_options=opts,
                    providers=["CPUExecutionProvider"],
                )
                tok = Tokenizer.from_file(BGE_TOKENIZER_PATH)
                tok.enable_truncation(max_length=BGE_MAX_SEQ_LEN)
                tok.enable_padding(pad_id=0, pad_token="[PAD]")

                self._minilm_session = sess
                self._minilm_tokenizer = tok
                self.telemetry["minilm_load_ms"] = round((time.perf_counter() - t0) * 1000.0, 2)
                self.telemetry["minilm_loaded"] = True
                return sess, tok
            except Exception:
                self._unload_minilm_locked()
                return None, None

    def cancel_generation(self) -> None:
        self.cancel_active_generation()

    def cancel_active_generation(self) -> None:
        self._cancel_event.set()

    def get_capabilities(self) -> dict:
        onnx_ok = False
        try:
            import onnxruntime  # noqa: F401
            onnx_ok = True
        except (ImportError, OSError):
            pass

        onnx_path = BGE_ONNX_PATH
        bge_bytes = (
            (os.path.getsize(onnx_path) if onnx_path and os.path.exists(onnx_path) else 0)
            + (os.path.getsize(BGE_TOKENIZER_PATH) if os.path.exists(BGE_TOKENIZER_PATH) else 0)
        )

        mem = self.get_memory_info()
        # Availability must agree with the encoder, including failed lazy loads.
        bge_ready = False
        if onnx_ok and self.has_bge_files():
            try:
                from .semantic_service import SEMANTIC_SERVICE
                import tokenizers
                bge_ready = SEMANTIC_SERVICE.is_available()
            except (ImportError, OSError):
                pass
        tfidf_fallback = not bge_ready

        return {
            "engine": "Research Language Engine (RLE)",
            "cpu_threads": DEFAULT_CPU_THREADS,
            "onnxruntime_available": onnx_ok,
            "llama_cpp_available": False,  # Qwen removed
            "minilm_ready": False,  # MiniLM removed; BGE is sole encoder
            "minilm_available": False,  # MiniLM removed; BGE is sole encoder
            "semantic_available": bge_ready,
            "bge_available": bge_ready,
            "minilm_model": "BAAI/bge-small-en-v1.5 INT8 ONNX",
            "minilm_file": os.path.basename(onnx_path) if onnx_path else None,
            "minilm_size_mb": round(bge_bytes / (1024 * 1024), 2),
            "tfidf_fallback": tfidf_fallback,
            "qwen_ready": False,  # Qwen removed
            "qwen_available": False,  # Qwen removed
            "qwen_model": None,
            "qwen_disabled_reason": "Qwen2.5-0.5B-Instruct removed; BGE-only active",
            "qwen_size_mb": 0,
            "memory": mem,
            "rss_mb": mem.get("process_rss_mb"),
            "system_available_mb": mem.get("system_available_mb"),
            "telemetry": dict(self.telemetry),
            "models": [dict(m) for m in FIXED_MODELS_REGISTRY],
        }


MODEL_MANAGER = ModelManager()
