"""
research_engine/intelligence/model_interface.py — Sequential Low-Memory Model Manager.

Designed for 4 GB RAM / AMD Ryzen 3 hosts:
  - Lazy initialization (0 models loaded at app startup; 0 downloads during startup)
  - Strict sequential exclusivity: MiniLM ONNX is unloaded before loading Qwen GGUF,
    and Qwen GGUF is unloaded before loading MiniLM ONNX.
  - Bounded CPU thread count (max 2 threads), n_ctx=2048, max_tokens=256.
  - Single generative request mutex + cancellation support + inactivity auto-unload.
  - Graceful fallback when available RAM < threshold or runtime/weights unavailable.
"""

from __future__ import annotations

import gc
import os
import threading
import time

import psutil

from research_engine.config import (
    DEFAULT_CPU_THREADS,
    FIXED_MODELS_REGISTRY,
    MINILM_MAX_SEQ_LEN,
    MINILM_ONNX_CANDIDATES,
    MINILM_TOKENIZER_PATH,
    QWEN_CTX_TOKENS,
    QWEN_ENABLE_ENHANCEMENT,
    QWEN_GGUF_PATH,
    QWEN_INACTIVITY_UNLOAD_SEC,
    QWEN_MAX_NEW_TOKENS,
    QWEN_MIN_FREE_RAM_MB,
)


class ModelManager:
    """Thread-safe sequential manager for MiniLM (ONNX CPU) and Qwen2.5-0.5B (llama.cpp CPU)."""

    def __init__(self):
        self._lock = threading.Lock()
        self._gen_lock = threading.Lock()
        self._minilm_session = None
        self._minilm_tokenizer = None
        self._minilm_path: str = ""
        self._qwen_llm = None
        self._qwen_disabled_reason: str = (
            ""
            if QWEN_ENABLE_ENHANCEMENT
            else "Disabled cleanly after host benchmark (3.39 GB usable RAM & llama-cpp CPU 0xc000001d on Zen 1); Native RLE Ask & Plan active."
        )
        self._idle_timer: threading.Timer | None = None
        self._cancel_event = threading.Event()
        self.telemetry: dict = {
            "minilm_load_ms": None,
            "qwen_load_ms": None,
            "minilm_loaded": False,
            "qwen_loaded": False,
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

    def _find_minilm_onnx_path(self) -> str:
        for p in MINILM_ONNX_CANDIDATES:
            if os.path.exists(p) and os.path.getsize(p) > 100_000:
                return p
        return ""

    def has_minilm_files(self) -> bool:
        return bool(self._find_minilm_onnx_path() and os.path.exists(MINILM_TOKENIZER_PATH))

    def has_qwen_files(self) -> bool:
        return bool(os.path.exists(QWEN_GGUF_PATH) and os.path.getsize(QWEN_GGUF_PATH) > 10_000_000)

    def _unload_qwen_locked(self) -> None:
        if self._idle_timer is not None:
            self._idle_timer.cancel()
            self._idle_timer = None
        if self._qwen_llm is not None:
            try:
                if hasattr(self._qwen_llm, "close"):
                    self._qwen_llm.close()
            except Exception:
                pass
            self._qwen_llm = None
            self.telemetry["qwen_loaded"] = False
            gc.collect()

    def _unload_minilm_locked(self) -> None:
        if self._minilm_session is not None or self._minilm_tokenizer is not None:
            self._minilm_session = None
            self._minilm_tokenizer = None
            self.telemetry["minilm_loaded"] = False
            gc.collect()

    def unload_all(self) -> None:
        with self._lock:
            self._unload_qwen_locked()
            self._unload_minilm_locked()

    def unload_qwen(self) -> None:
        with self._lock:
            self._unload_qwen_locked()

    def _schedule_qwen_idle_unload(self) -> None:
        if self._idle_timer is not None:
            self._idle_timer.cancel()
        if QWEN_INACTIVITY_UNLOAD_SEC <= 0:
            return
        t = threading.Timer(QWEN_INACTIVITY_UNLOAD_SEC, self.unload_qwen)
        t.daemon = True
        t.start()
        self._idle_timer = t

    def acquire_minilm(self):
        """
        Load MiniLM INT8 ONNX session + tokenizer sequentially (unloads Qwen first to protect 4 GB RAM).
        Returns (session, tokenizer) or (None, None) if unavailable.
        """
        with self._lock:
            self._unload_qwen_locked()
            if self._minilm_session is not None and self._minilm_tokenizer is not None:
                return self._minilm_session, self._minilm_tokenizer

            onnx_path = self._find_minilm_onnx_path()
            if not onnx_path or not os.path.exists(MINILM_TOKENIZER_PATH):
                return None, None
            try:
                import onnxruntime as ort
                from tokenizers import Tokenizer

                t0 = time.perf_counter()
                opts = ort.SessionOptions()
                opts.intra_op_num_threads = DEFAULT_CPU_THREADS
                opts.inter_op_num_threads = 1
                opts.enable_cpu_mem_arena = False
                sess = ort.InferenceSession(onnx_path, sess_options=opts, providers=["CPUExecutionProvider"])
                tok = Tokenizer.from_file(MINILM_TOKENIZER_PATH)
                tok.enable_truncation(max_length=MINILM_MAX_SEQ_LEN)
                tok.enable_padding(pad_id=0, pad_token="[PAD]")

                self._minilm_session = sess
                self._minilm_tokenizer = tok
                self._minilm_path = onnx_path
                self.telemetry["minilm_load_ms"] = round((time.perf_counter() - t0) * 1000.0, 2)
                self.telemetry["minilm_loaded"] = True
                return sess, tok
            except Exception:
                self._unload_minilm_locked()
                return None, None

    def set_qwen_enabled(self, enabled: bool, reason: str = "") -> None:
        with self._lock:
            if not enabled:
                self._unload_qwen_locked()
                self._qwen_disabled_reason = reason or "Disabled cleanly"
            else:
                self._qwen_disabled_reason = ""

    def acquire_qwen(self):
        """
        Lazily load Qwen2.5-0.5B-Instruct Q4_K_M on CPU only if files + runtime + memory are valid.
        Always unloads MiniLM first so both models are never simultaneously resident.
        Returns (Llama instance, status_note) or (None, fallback_reason).
        """
        with self._lock:
            if self._qwen_disabled_reason:
                return None, self._qwen_disabled_reason
            if not self.has_qwen_files():
                return None, "Qwen2.5-0.5B-Instruct Q4_K_M GGUF model not downloaded."

            self._unload_minilm_locked()
            if self._qwen_llm is not None:
                self._schedule_qwen_idle_unload()
                return self._qwen_llm, "loaded"

            mem = self.get_memory_info()
            avail = mem.get("system_available_mb", 0.0)
            if avail > 0 and avail < QWEN_MIN_FREE_RAM_MB:
                return None, (
                    f"Insufficient free RAM for Qwen2.5-0.5B ({avail:.0f} MB available < {QWEN_MIN_FREE_RAM_MB} MB threshold); "
                    "using Native RLE engine cleanly."
                )

            try:
                from llama_cpp import Llama

                t0 = time.perf_counter()
                llm = Llama(
                    model_path=QWEN_GGUF_PATH,
                    n_ctx=QWEN_CTX_TOKENS,
                    n_threads=DEFAULT_CPU_THREADS,
                    n_batch=128,
                    n_gpu_layers=0,
                    use_mmap=True,
                    use_mlock=False,
                    verbose=False,
                )
                self._qwen_llm = llm
                self.telemetry["qwen_load_ms"] = round((time.perf_counter() - t0) * 1000.0, 2)
                self.telemetry["qwen_loaded"] = True
                self._schedule_qwen_idle_unload()
                return llm, "loaded"
            except Exception as exc:
                self._unload_qwen_locked()
                if isinstance(exc, OSError):
                    self._qwen_disabled_reason = f"Disabled on host CPU ({type(exc).__name__}); Native RLE used."
                return None, f"Qwen runtime unavailable ({type(exc).__name__}); native RLE used."

    def cancel_generation(self) -> None:
        self.cancel_active_generation()

    def cancel_active_generation(self) -> None:
        self._cancel_event.set()

    def generate_qwen_text(self, system_prompt: str, user_prompt: str, max_tokens: int = QWEN_MAX_NEW_TOKENS) -> tuple[str | None, str, dict]:
        """Run one bounded CPU-only generative completion sequentially with cancellation support."""
        if not self._gen_lock.acquire(timeout=1.0):
            return None, "Another generative request is already active.", {"used_qwen": False}
        try:
            self._cancel_event.clear()
            llm, note = self.acquire_qwen()
            if llm is None:
                return None, note, {"used_qwen": False}

            t0 = time.perf_counter()
            messages = [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ]
            out_chunks: list[str] = []
            stream = llm.create_chat_completion(
                messages=messages,
                max_tokens=min(QWEN_MAX_NEW_TOKENS, max_tokens),
                temperature=0.2,
                top_p=0.9,
                repeat_penalty=1.1,
                stream=True,
            )
            for part in stream:
                if self._cancel_event.is_set():
                    return None, "Generation cancelled by user.", {"used_qwen": False, "cancelled": True}
                delta = part.get("choices", [{}])[0].get("delta", {}).get("content", "")
                if delta:
                    out_chunks.append(delta)

            latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            text = "".join(out_chunks).strip()
            self._schedule_qwen_idle_unload()
            return (text or None), "ok", {"used_qwen": bool(text), "qwen_ms": latency_ms, "ram_mb": self.get_memory_info()["process_rss_mb"]}
        except Exception as exc:
            return None, f"Qwen inference skipped ({type(exc).__name__}).", {"used_qwen": False}
        finally:
            self._gen_lock.release()

    def get_capabilities(self) -> dict:
        onnx_ok = False
        llama_ok = False
        try:
            import onnxruntime  # noqa: F401
            onnx_ok = True
        except ImportError:
            pass
        try:
            import llama_cpp  # noqa: F401
            llama_ok = True
        except ImportError:
            pass

        onnx_path = self._find_minilm_onnx_path()
        minilm_bytes = (
            (os.path.getsize(onnx_path) if onnx_path else 0)
            + (os.path.getsize(MINILM_TOKENIZER_PATH) if os.path.exists(MINILM_TOKENIZER_PATH) else 0)
        )
        qwen_bytes = os.path.getsize(QWEN_GGUF_PATH) if self.has_qwen_files() else 0

        mem = self.get_memory_info()
        minilm_ready = bool(onnx_ok and self.has_minilm_files())
        qwen_ready = bool(llama_ok and self.has_qwen_files() and not self._qwen_disabled_reason)

        return {
            "engine": "Research Language Engine (RLE)",
            "cpu_threads": DEFAULT_CPU_THREADS,
            "onnxruntime_available": onnx_ok,
            "llama_cpp_available": llama_ok,
            "minilm_ready": minilm_ready,
            "minilm_available": minilm_ready,
            "minilm_model": "all-MiniLM-L6-v2 (INT8 ONNX)",
            "minilm_file": os.path.basename(onnx_path) if onnx_path else None,
            "minilm_size_mb": round(minilm_bytes / (1024 * 1024), 2),
            "qwen_ready": qwen_ready,
            "qwen_available": qwen_ready,
            "qwen_model": "Qwen2.5-0.5B-Instruct (Q4_K_M GGUF)",
            "qwen_disabled_reason": self._qwen_disabled_reason,
            "qwen_size_mb": round(qwen_bytes / (1024 * 1024), 2),
            "memory": mem,
            "rss_mb": mem.get("process_rss_mb"),
            "system_available_mb": mem.get("system_available_mb"),
            "telemetry": dict(self.telemetry),
            "models": [dict(m) for m in FIXED_MODELS_REGISTRY],
        }


MODEL_MANAGER = ModelManager()
