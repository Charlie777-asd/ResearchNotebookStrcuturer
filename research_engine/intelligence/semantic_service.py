"""
research_engine/intelligence/semantic_service.py — Bounded lazy CPU semantic service.

Integrates only BAAI/bge-small-en-v1.5 (INT8 ONNX) for local semantic intelligence.
CPU-only inference via ONNX Runtime. No PyTorch, no Ollama, no external inference APIs,
no runtime model downloads, no user API keys.

Responsibilities:
  - Lazy, reusable ONNX inference session (CPUExecutionProvider).
  - WordPiece tokenization from the bundled tokenizer.json with DYNAMIC padding
    (pad only to the longest sequence in each batch, never fixed 512).
  - CLS pooling + L2 normalization → 384-dimensional embeddings.
  - Content-hash (SHA-256) embedding cache with invalidation on document change.
  - Bounded batches, CPU threads, memory, and processing time.
  - Skips inference for blank/very short texts (no unnecessary compute).
  - Enforced token and processing budgets with timeout tracking.
  - Actionable errors for missing, corrupted, or incompatible model assets.

This service is the single shared semantic service for STRUCTURA. The deterministic
Research Language Engine (RLE) retains authority over scientific rules, numerical
accuracy, geometry, reconstruction, and formatting.
"""

from __future__ import annotations

import hashlib
import json
import os
import threading
import time
from dataclasses import dataclass, field
from typing import Optional

import numpy as np



# ── Configuration (project-relative, overridable via env) ─────────────────────

BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
MODEL_DIR = os.environ.get(
    "STRUCTURA_SEMANTIC_MODEL_DIR",
    os.path.join(BASE_DIR, "models", "bge-small-en-v1.5"),
)
MODEL_ONNX_PATH = os.environ.get(
    "STRUCTURA_SEMANTIC_MODEL_ONNX",
    os.path.join(MODEL_DIR, "onnx", "model_quantized_int8.onnx"),
)
TOKENIZER_PATH = os.environ.get(
    "STRUCTURA_SEMANTIC_TOKENIZER",
    os.path.join(MODEL_DIR, "tokenizer.json"),
)
CONFIG_PATH = os.environ.get(
    "STRUCTURA_SEMANTIC_CONFIG",
    os.path.join(MODEL_DIR, "config.json"),
)

# BGE-small-en-v1.5 documented architecture
EXPECTED_HIDDEN_SIZE = 384
EXPECTED_MAX_POSITION_EMBEDDINGS = 512
EXPECTED_VOCAB_SIZE = 30522
MODEL_NAME = "BAAI/bge-small-en-v1.5"
MODEL_LICENSE = "MIT"
MODEL_VERSION = "v1.5"

# Resource bounds (Windows dev: Ryzen 3 3250U, 4 GB RAM; target < 400 MiB backend peak)
DEFAULT_CPU_THREADS = int(os.environ.get("STRUCTURA_SEMANTIC_CPU_THREADS", "2"))
MAX_BATCH_SIZE = int(os.environ.get("STRUCTURA_SEMANTIC_MAX_BATCH_SIZE", "2"))
MAX_TOKENS_PER_REQUEST = int(os.environ.get("STRUCTURA_SEMANTIC_MAX_TOKENS_PER_REQUEST", "4096"))
MAX_SEGMENT_TOKENS = int(os.environ.get("STRUCTURA_SEMANTIC_MAX_SEGMENT_TOKENS", "512"))
INFERENCE_TIMEOUT_SEC = float(os.environ.get("STRUCTURA_SEMANTIC_TIMEOUT_SEC", "120"))
EMBEDDING_CACHE_MAX_ENTRIES = int(os.environ.get("STRUCTURA_SEMANTIC_CACHE_MAX_ENTRIES", "64"))

# Skip inference for texts shorter than this many characters (no semantic value)
MIN_TEXT_CHARS_FOR_INFERENCE = int(os.environ.get("STRUCTURA_SEMANTIC_MIN_TEXT_CHARS", "10"))

# Peak memory tracking (MiB)
PEAK_MEMORY_MB = 0.0
MEMORY_LOCK = threading.Lock()


@dataclass
class ModelAssetRecord:
    """Verified model asset metadata."""
    name: str
    path: str
    exists: bool
    size_bytes: int
    sha256: Optional[str] = None
    error: Optional[str] = None


@dataclass
class EmbeddingResult:
    """A single embedding result."""
    text: str
    embedding: np.ndarray  # shape (384,), float32, L2-normalized
    tokens: int
    cached: bool = False


@dataclass
class SemanticCapabilities:
    """Capabilities exposed to the application state / health endpoint."""
    engine: str = "BAAI/bge-small-en-v1.5 INT8 ONNX (CPU)"
    model_name: str = MODEL_NAME
    model_version: str = MODEL_VERSION
    license: str = MODEL_LICENSE
    available: bool = False
    embedding_dimension: int = EXPECTED_HIDDEN_SIZE
    max_sequence_length: int = EXPECTED_MAX_POSITION_EMBEDDINGS
    cpu_threads: int = DEFAULT_CPU_THREADS
    max_batch_size: int = MAX_BATCH_SIZE
    cache_entries: int = 0
    session_loaded: bool = False
    error: Optional[str] = None
    asset_errors: list[str] = field(default_factory=list)
    peak_memory_mb: float = 0.0


class SemanticServiceError(RuntimeError):
    """Raised when the semantic service cannot operate safely."""


def _track_memory() -> float:
    """Return current process RSS in MiB and update peak."""
    global PEAK_MEMORY_MB
    import psutil
    rss = psutil.Process().memory_info().rss / 1024**2
    with MEMORY_LOCK:
        if rss > PEAK_MEMORY_MB:
            PEAK_MEMORY_MB = rss
    return rss


class SemanticService:
    """
    Singleton bounded lazy CPU semantic service.

    The ONNX session and tokenizer are loaded lazily on first use. One shared
    session is reused across all inference calls. Embeddings are cached by
    SHA-256 content hash and invalidated when the document revision changes.

    Dynamic padding: each batch is padded only to its longest sequence, never
    to a fixed 512 tokens. Blank or very short texts skip inference entirely.
    """

    _instance: Optional["SemanticService"] = None
    _lock = threading.Lock()

    def __new__(cls) -> "SemanticService":
        if cls._instance is None:
            with cls._lock:
                if cls._instance is None:
                    cls._instance = super().__new__(cls)
                    cls._instance._initialized = False
        return cls._instance

    def __init__(self) -> None:
        if getattr(self, "_initialized", False):
            return
        self._initialized = True

        # Asset verification (performed eagerly so errors are actionable)
        self.model_onnx = ModelAssetRecord("model_quantized_int8.onnx", MODEL_ONNX_PATH, False, 0)
        self.tokenizer_asset = ModelAssetRecord("tokenizer.json", TOKENIZER_PATH, False, 0)
        self.config_asset = ModelAssetRecord("config.json", CONFIG_PATH, False, 0)
        self._verify_assets()

        # Lazy session / tokenizer (loaded on first encode)
        self._session: Optional[ort.InferenceSession] = None
        self._tokenizer: Optional[Tokenizer] = None
        self._session_lock = threading.Lock()
        self._session_error: Optional[str] = None

        # Embedding cache: content_hash -> EmbeddingResult
        self._cache: dict[str, EmbeddingResult] = {}
        self._cache_lock = threading.Lock()
        self._cache_hits = 0
        self._cache_misses = 0

        # Document revision tracking for cache invalidation
        self._current_revision: Optional[str] = None
        self._revision_lock = threading.Lock()

        # Stats
        self._total_inferences = 0
        self._total_inference_seconds = 0.0
        self._total_tokens = 0
        self._skipped_short = 0

    # ── Asset verification ──────────────────────────────────────────────

    def _verify_assets(self) -> None:
        """Verify that all required model assets exist and are readable."""
        assets = [
            (self.model_onnx, MODEL_ONNX_PATH),
            (self.tokenizer_asset, TOKENIZER_PATH),
            (self.config_asset, CONFIG_PATH),
        ]
        for record, path in assets:
            record.path = path
            if os.path.isfile(path):
                try:
                    size = os.path.getsize(path)
                    record.size_bytes = size
                    record.exists = True
                    record.sha256 = self._sha256_file(path)
                except OSError as exc:
                    record.error = f"Cannot read asset: {exc}"
            else:
                record.exists = False
                record.error = f"Asset not found: {path}"

        # Verify config architecture
        if self.config_asset.exists:
            try:
                with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                    config = json.load(f)
                if config.get("hidden_size") != EXPECTED_HIDDEN_SIZE:
                    self.config_asset.error = (
                        f"Unexpected hidden_size {config.get('hidden_size')}, expected {EXPECTED_HIDDEN_SIZE}"
                    )
                if config.get("model_type") != "bert":
                    self.config_asset.error = "Unexpected model_type, expected 'bert'"
            except (json.JSONDecodeError, OSError) as exc:
                self.config_asset.error = f"Invalid config: {exc}"

    def _sha256_file(self, path: str) -> str:
        h = hashlib.sha256()
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
        return h.hexdigest()

    # ── Lazy session / tokenizer ────────────────────────────────────────

    def clear_cache(self) -> None:
        with self._cache_lock:
            self._cache.clear()
            self._cache_hits = 0
            self._cache_misses = 0

    def _ensure_loaded(self) -> None:
        """Lazy-load the ONNX session and tokenizer on first use."""
        if self._session_error is not None:
            raise SemanticServiceError(self._session_error)
        if self._session is not None and self._tokenizer is not None:
            return

        missing = [
            a.name for a in (self.model_onnx, self.tokenizer_asset, self.config_asset)
            if not a.exists or a.error
        ]
        if missing:
            self._session_error = (
                f"Semantic model assets missing or invalid: {', '.join(missing)}. "
                f"Run the build/provision step to install {MODEL_NAME} assets under {MODEL_DIR}."
            )
            raise SemanticServiceError(self._session_error)

        with self._session_lock:
            if self._session is not None and self._tokenizer is not None:
                return
            try:
                # Keep native libraries out of web and fallback-only processes.
                import onnxruntime as ort
                from tokenizers import Tokenizer
                # CPU-only execution provider, bounded threads
                so = ort.SessionOptions()
                so.intra_op_num_threads = DEFAULT_CPU_THREADS
                so.inter_op_num_threads = 1
                so.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL

                self._session = ort.InferenceSession(
                    MODEL_ONNX_PATH,
                    sess_options=so,
                    providers=["CPUExecutionProvider"],
                )

                self._tokenizer = Tokenizer.from_file(TOKENIZER_PATH)
                # Enable truncation at the model's max sequence length.
                # NO fixed-length padding: padding is applied dynamically per batch
                # in _encode_batch to avoid wasting compute on short texts.
                self._tokenizer.enable_truncation(max_length=MAX_SEGMENT_TOKENS)
                self._tokenizer.enable_padding(pad_id=0, pad_token="[PAD]")

                _track_memory()

            except Exception as exc:  # noqa: BLE001 — surface as actionable error
                self._session_error = (
                    f"Failed to load semantic model session: {exc}. "
                    f"Verify {MODEL_ONNX_PATH} and {TOKENIZER_PATH} are intact."
                )
                raise SemanticServiceError(self._session_error)

    # ── Public API ─────────────────────────────────────────────────────

    def set_document_revision(self, revision: Optional[str]) -> None:
        """Bind the current document revision. Embeddings cached under a previous
        revision are invalidated when the revision changes, preventing stale
        inference results from overwriting newer edits."""
        with self._revision_lock:
            if self._current_revision != revision:
                self._current_revision = revision
                if revision is not None:
                    self._cache.clear()
                    self._cache_hits = 0
                    self._cache_misses = 0

    def get_capabilities(self) -> SemanticCapabilities:
        """Return current service capabilities for health/status endpoints."""
        # Report available if assets are valid, even if session not yet loaded
        assets_ok = all(a.exists and not a.error for a in
                        (self.model_onnx, self.tokenizer_asset, self.config_asset))
        caps = SemanticCapabilities(
            available=assets_ok and self._session_error is None,
            cpu_threads=DEFAULT_CPU_THREADS,
            max_batch_size=MAX_BATCH_SIZE,
            session_loaded=self._session is not None,
            peak_memory_mb=round(PEAK_MEMORY_MB, 1),
        )
        with self._cache_lock:
            caps.cache_entries = len(self._cache)
        if self._session_error:
            caps.error = self._session_error
        for a in (self.model_onnx, self.tokenizer_asset, self.config_asset):
            if a.error:
                caps.asset_errors.append(f"{a.name}: {a.error}")
        return caps

    def is_available(self) -> bool:
        """True if model assets are valid and no session load error has occurred."""
        assets_ok = all(a.exists and not a.error for a in
                        (self.model_onnx, self.tokenizer_asset, self.config_asset))
        return assets_ok and self._session_error is None

    def _content_hash(self, text: str) -> str:
        return hashlib.sha256(text.encode("utf-8")).hexdigest()

    def _l2_normalize(self, vec: np.ndarray) -> np.ndarray:
        norm = np.linalg.norm(vec)
        if norm == 0 or not np.isfinite(norm):
            return vec
        return (vec / norm).astype(np.float32)

    def _is_skippable(self, text: str) -> bool:
        """True if text is too short to warrant semantic inference."""
        return not text or len(text.strip()) < MIN_TEXT_CHARS_FOR_INFERENCE

    def _encode_batch(self, texts: list[str]) -> list[np.ndarray]:
        """Encode a batch of texts into 384-dim L2-normalized embeddings (CLS pooling).

        Uses dynamic padding: each batch is padded only to its longest sequence,
        never to a fixed 512 tokens. This avoids wasted compute on short texts.
        """
        self._ensure_loaded()
        assert self._session is not None and self._tokenizer is not None

        # Encode without padding first to get actual lengths
        encodings = self._tokenizer.encode_batch(texts)
        input_ids_list = [e.ids for e in encodings]
        attention_mask_list = [e.attention_mask for e in encodings]

        # Dynamic padding: pad to max length in this batch only
        max_len = max(len(ids) for ids in input_ids_list) if input_ids_list else 0
        if max_len > MAX_SEGMENT_TOKENS:
            max_len = MAX_SEGMENT_TOKENS

        padded_ids = []
        padded_mask = []
        for ids, mask in zip(input_ids_list, attention_mask_list):
            pad = max_len - len(ids)
            padded_ids.append(ids + [0] * pad)
            padded_mask.append(mask + [0] * pad)

        input_ids = np.array(padded_ids, dtype=np.int64)
        attention_mask = np.array(padded_mask, dtype=np.int64)
        token_type_ids = np.zeros_like(input_ids, dtype=np.int64)

        feeds = {
            "input_ids": input_ids,
            "attention_mask": attention_mask,
            "token_type_ids": token_type_ids,
        }

        # Track token budget
        total_tokens = sum(len(ids) for ids in input_ids_list)
        with MEMORY_LOCK:
            self._total_tokens += total_tokens
        if total_tokens > MAX_TOKENS_PER_REQUEST:
            raise SemanticServiceError(
                f"Request exceeds token budget: {total_tokens} tokens > {MAX_TOKENS_PER_REQUEST} limit."
            )

        start = time.monotonic()
        try:
            outputs = self._session.run(None, feeds)
        except Exception as exc:  # noqa: BLE001
            raise SemanticServiceError(f"Inference failed: {exc}") from exc
        elapsed = time.monotonic() - start

        # Timeout tracking (best-effort warning, ONNX Runtime cannot be interrupted mid-inference)
        if elapsed > INFERENCE_TIMEOUT_SEC:
            import logging
            logging.getLogger("structura.semantic").warning(
                f"Inference exceeded timeout budget: {elapsed:.1f}s > {INFERENCE_TIMEOUT_SEC}s"
            )

        self._total_inferences += len(texts)
        self._total_inference_seconds += elapsed
        _track_memory()

        last_hidden = outputs[0]  # (batch, seq, 384)
        cls_vectors = last_hidden[:, 0, :]  # CLS token → (batch, 384)
        normalized = np.array([self._l2_normalize(v) for v in cls_vectors], dtype=np.float32)
        return [normalized[i] for i in range(len(texts))]

    def encode(self, text: str) -> EmbeddingResult:
        """Encode a single text into a 384-dim L2-normalized embedding.

        Blank or very short texts (< MIN_TEXT_CHARS_FOR_INFERENCE chars) skip
        inference entirely and return a zero embedding.
        """
        if self._is_skippable(text):
            self._skipped_short += 1
            return EmbeddingResult(
                text=text,
                embedding=np.zeros(EXPECTED_HIDDEN_SIZE, dtype=np.float32),
                tokens=0,
                cached=False,
            )

        content_hash = self._content_hash(text)

        with self._cache_lock:
            cached = self._cache.get(content_hash)
            if cached is not None:
                self._cache_hits += 1
                return EmbeddingResult(
                    text=cached.text,
                    embedding=cached.embedding.copy(),
                    tokens=cached.tokens,
                    cached=True,
                )
            self._cache_misses += 1

        # Tokenize to count tokens (for segmentation and bounds)
        self._ensure_loaded()
        assert self._tokenizer is not None
        encoding = self._tokenizer.encode(text)
        tokens = len(encoding.ids)

        # If over the segment limit, segment and average embeddings
        if tokens > MAX_SEGMENT_TOKENS:
            embedding = self._encode_long_text(text, tokens, encoding)
        else:
            embedding = self._encode_batch([text])[0]

        result = EmbeddingResult(
            text=text,
            embedding=embedding,
            tokens=tokens,
            cached=False,
        )

        with self._cache_lock:
            if len(self._cache) >= EMBEDDING_CACHE_MAX_ENTRIES:
                oldest = next(iter(self._cache))
                del self._cache[oldest]
            self._cache[content_hash] = result

        return result

    def _encode_long_text(
        self, text: str, total_tokens: int, encoding=None
    ) -> np.ndarray:
        """Segment a long text into <=512-token chunks, encode each, and average
        the CLS embeddings (weighted by chunk token count).

        Uses tokenizer-aware segmentation with character offsets to avoid
        splitting words mid-token.
        """
        self._ensure_loaded()
        assert self._tokenizer is not None

        if encoding is None:
            encoding = self._tokenizer.encode(text)
        ids = encoding.ids
        offsets = encoding.offsets

        # Build segments respecting token limit, splitting at token boundaries
        segments: list[str] = []
        current_start = 0

        for i in range(0, len(ids), MAX_SEGMENT_TOKENS):
            chunk_ids = ids[i:i + MAX_SEGMENT_TOKENS]
            # Find the character end of the last token in this chunk
            last_tok_idx = i + len(chunk_ids) - 1
            char_end = offsets[last_tok_idx][1] if last_tok_idx < len(offsets) else len(text)
            segment_text = text[current_start:char_end]
            segments.append(segment_text)
            current_start = char_end

        if not segments:
            return np.zeros(EXPECTED_HIDDEN_SIZE, dtype=np.float32)

        embeddings = self._encode_batch(segments)
        # Weighted average by segment token count
        weighted = np.zeros(EXPECTED_HIDDEN_SIZE, dtype=np.float32)
        total_weight = 0
        for emb, seg in zip(embeddings, segments):
            seg_enc = self._tokenizer.encode(seg)
            w = len(seg_enc.ids)
            weighted += emb * w
            total_weight += w
        if total_weight > 0:
            weighted = weighted / total_weight
        return self._l2_normalize(weighted)

    def encode_many(
        self, texts: list[str], batch_size: Optional[int] = None
    ) -> list[EmbeddingResult]:
        """Encode multiple texts, reusing cache and batching non-cached items.

        Skips inference for blank/very short texts. Batches uncached texts with
        dynamic padding to avoid wasted compute.
        """
        batch_size = batch_size or MAX_BATCH_SIZE
        # Adaptive batch sizing under memory pressure.
        try:
            import psutil
            avail_mb = psutil.virtual_memory().available / (1024 * 1024)
            if avail_mb < 128:
                batch_size = min(batch_size, 1)
            elif avail_mb < 256:
                batch_size = min(batch_size, 2)
            elif avail_mb < 512:
                batch_size = min(batch_size, 4)
        except Exception:
            pass
        # Release cache under severe memory pressure.
        try:
            import psutil
            if psutil.virtual_memory().available < 128 * 1024 * 1024:
                with self._cache_lock:
                    self._cache.clear()
        except Exception:
            pass
        results: list[Optional[EmbeddingResult]] = []
        uncached_indices: list[int] = []
        uncached_texts: list[str] = []

        # Check cache first; skip short texts without inference
        for idx, text in enumerate(texts):
            if self._is_skippable(text):
                self._skipped_short += 1
                results.append(EmbeddingResult(
                    text=text,
                    embedding=np.zeros(EXPECTED_HIDDEN_SIZE, dtype=np.float32),
                    tokens=0,
                    cached=False,
                ))
                continue
            content_hash = self._content_hash(text)
            with self._cache_lock:
                cached = self._cache.get(content_hash)
            if cached is not None:
                self._cache_hits += 1
                results.append(EmbeddingResult(
                    text=cached.text,
                    embedding=cached.embedding.copy(),
                    tokens=cached.tokens,
                    cached=True,
                ))
            else:
                self._cache_misses += 1
                results.append(None)  # placeholder
                uncached_indices.append(idx)
                uncached_texts.append(text)

        # Batch-encode uncached texts with dynamic padding
        for i in range(0, len(uncached_texts), batch_size):
            batch = uncached_texts[i:i + batch_size]
            embeddings = self._encode_batch(batch)

            for j, emb in enumerate(embeddings):
                text = batch[j]
                self._ensure_loaded()
                assert self._tokenizer is not None
                tokens = len(self._tokenizer.encode(text).ids)
                result = EmbeddingResult(text=text, embedding=emb, tokens=tokens, cached=False)

                content_hash = self._content_hash(text)
                with self._cache_lock:
                    if len(self._cache) >= EMBEDDING_CACHE_MAX_ENTRIES:
                        oldest = next(iter(self._cache))
                        del self._cache[oldest]
                    self._cache[content_hash] = result

                results[uncached_indices[i + j]] = result

        return [r for r in results if r is not None]

    def similarity(self, a: str, b: str) -> float:
        """Cosine similarity between two texts (both L2-normalized, so dot product)."""
        ra = self.encode(a)
        rb = self.encode(b)
        return float(np.dot(ra.embedding, rb.embedding))

    def stats(self) -> dict:
        """Return service statistics for observability."""
        with self._cache_lock:
            hits = self._cache_hits
            misses = self._cache_misses
            entries = len(self._cache)
        avg_ms = (
            (self._total_inference_seconds / max(1, self._total_inferences)) * 1000
            if self._total_inferences
            else 0.0
        )
        with MEMORY_LOCK:
            peak = PEAK_MEMORY_MB
        return {
            "cache_hits": hits,
            "cache_misses": misses,
            "cache_entries": entries,
            "total_inferences": self._total_inferences,
            "total_tokens": self._total_tokens,
            "skipped_short": self._skipped_short,
            "avg_inference_ms": round(avg_ms, 2),
            "cpu_threads": DEFAULT_CPU_THREADS,
            "max_batch_size": MAX_BATCH_SIZE,
            "peak_memory_mb": round(peak, 1),
        }


# ── Module-level singleton ───────────────────────────────────────────────

SEMANTIC_SERVICE = SemanticService()

__all__ = [
    "SEMANTIC_SERVICE",
    "SemanticService",
    "SemanticServiceError",
    "SemanticCapabilities",
    "EmbeddingResult",
    "MODEL_NAME",
    "MODEL_LICENSE",
    "EXPECTED_HIDDEN_SIZE",
    "EXPECTED_MAX_POSITION_EMBEDDINGS",
    "MIN_TEXT_CHARS_FOR_INFERENCE",
    "MAX_TOKENS_PER_REQUEST",
    "INFERENCE_TIMEOUT_SEC",
]
