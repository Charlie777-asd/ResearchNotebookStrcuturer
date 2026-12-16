"""Bounded Dense Vector Semantic Index backed by SemanticEncoder + NumPy."""

from __future__ import annotations

import numpy as np

from research_engine.intelligence.semantic_encoder import SemanticEncoder, pairwise_cosine


class SemanticIndex:
    """Computes dense L2-normalized semantic vectors for chunks and queries."""

    def __init__(self):
        self._encoder = SemanticEncoder(svd_components=48)
        self._matrix: np.ndarray = np.zeros((0, 1), dtype=np.float32)

    def fit(self, documents: list[str]) -> None:
        if not documents:
            self._matrix = np.zeros((0, 1), dtype=np.float32)
            return
        self._matrix = self._encoder.encode_corpus(documents)

    def score_query(self, query: str) -> list[float]:
        if self._matrix.shape[0] == 0:
            return []
        q_vec = self._encoder.encode_query(query)
        # Guard against a backend change between fit() and query (BGE vs TF-IDF
        # produce different dimensions); scoring 0 keeps retrieval lexical-only.
        if q_vec is None or q_vec.ndim != 2 or q_vec.shape[1] != self._matrix.shape[1]:
            return [0.0] * self._matrix.shape[0]
        sims = pairwise_cosine(q_vec, self._matrix)[0]
        return [max(0.0, float(v)) for v in sims]
