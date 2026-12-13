"""NumPy inference for the lightweight PubMed RCT academic-role classifier.

The model is a class-balanced Logistic Regression trained offline over frozen
BAAI/bge-small-en-v1.5 embeddings. Coefficients live in
``models/academic_classifier.json``; no PyTorch or extra runtime is required.

The classifier only covers the five roles PubMed RCT annotates. Roles without
sufficient training annotations (related work, data collection, limitations,
future work, references, non-academic) continue to use the deterministic
structural detectors in ``section_classifier``.
"""

from __future__ import annotations

import json
import os
import threading

import numpy as np

from research_engine.config import BASE_DIR

MODEL_PATH = os.path.join(BASE_DIR, "models", "academic_classifier.json")

# Trained role -> template section ids that can receive the signal.
ROLE_TO_SECTIONS: dict[str, tuple[str, ...]] = {
    "background_motivation": ("introduction", "abstract", "problem_statement", "case_context"),
    "research_objectives": ("objectives", "introduction"),
    "methodology": ("methodology", "experimental_setup"),
    "experimental_results": ("results",),
    "conclusion": ("conclusion", "discussion"),
}


class TrainedAcademicClassifier:
    def __init__(self, path: str = MODEL_PATH):
        self.path = path
        self._lock = threading.Lock()
        self._loaded = False
        self._classes: list[str] = []
        self._coef: np.ndarray | None = None
        self._intercept: np.ndarray | None = None

    def _load(self) -> None:
        if self._loaded:
            return
        with self._lock:
            if self._loaded:
                return
            try:
                with open(self.path, encoding="utf-8") as handle:
                    payload = json.load(handle)
                self._classes = list(payload["classes"])
                self._coef = np.asarray(payload["coef"], dtype=np.float32)
                self._intercept = np.asarray(payload["intercept"], dtype=np.float32)
                self._loaded = True
            except (OSError, KeyError, ValueError, TypeError):
                self._loaded = False

    @property
    def available(self) -> bool:
        self._load()
        return self._loaded

    def predict(self, text: str) -> tuple[str, float]:
        """Return (role, confidence) or ("", 0.0) when unavailable."""
        if not text or not text.strip():
            return "", 0.0
        self._load()
        if not self._loaded or self._coef is None or self._intercept is None:
            return "", 0.0
        try:
            from research_engine.intelligence.semantic_encoder import SemanticEncoder

            vector = SemanticEncoder().encode_query(text)
            if vector is None:
                return "", 0.0
            return self.predict_vector(vector)
        except Exception:  # noqa: BLE001 — classifier must never break structuring
            return "", 0.0

    def predict_vector(self, vector: np.ndarray) -> tuple[str, float]:
        """Apply the linear head directly to an existing BGE embedding."""
        if not self.available or self._coef is None or self._intercept is None:
            return "", 0.0
        vector = vector.reshape(-1)
        if vector.shape[0] != self._coef.shape[1] or not np.all(np.isfinite(vector)) or not np.any(vector):
            return "", 0.0
        logits = self._coef @ vector + self._intercept
        weights = np.exp(logits - logits.max())
        idx = int(np.argmax(weights))
        return self._classes[idx], float(weights[idx] / weights.sum())


TRAINED_CLASSIFIER = TrainedAcademicClassifier()
