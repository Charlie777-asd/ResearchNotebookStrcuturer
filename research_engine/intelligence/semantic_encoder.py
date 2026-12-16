"""
research_engine/intelligence/semantic_encoder.py — BGE-small-en-v1.5 INT8 semantic encoder + TF-IDF fallback.

Every dense semantic vector in STRUCTURA comes from the single shared
`SEMANTIC_SERVICE` (BAAI/bge-small-en-v1.5, INT8 ONNX, CPU-only): lazy session
load, dynamic padding, CLS pooling, L2 normalization and a bounded content-hash
cache. This module is the shared integration point used by block classification,
semantic retrieval, Ask & Plan and research structuring.

When the BGE assets are missing/invalid or the ONNX session cannot load, the
encoder degrades explicitly (and logs why) to deterministic scikit-learn
TF-IDF + SVD so the pipeline keeps working without silently losing semantics.
"""

from __future__ import annotations

import logging

import numpy as np

from research_engine.intelligence.semantic_service import SEMANTIC_SERVICE, SemanticServiceError

logger = logging.getLogger("structura.semantic")


class SemanticEncoder:
    """Normalized semantic embeddings from the shared BGE INT8 service, TF-IDF fallback."""

    def __init__(self, svd_components: int = 48):
        self.svd_components = svd_components
        self._using_bge = False
        self._word_vec = None
        self._char_vec = None
        self._svd = None
        self._fitted_fallback = False

    @property
    def engine(self) -> str:
        """Active semantic backend for this encoder instance."""
        return "bge-int8" if self._using_bge else "tfidf-fallback"

    def _encode_bge(self, texts: list[str]) -> np.ndarray | None:
        """Encode via the shared BGE INT8 service; None means "use TF-IDF instead"."""
        try:
            if not SEMANTIC_SERVICE.is_available():
                return None
            results = SEMANTIC_SERVICE.encode_many(texts)
        except SemanticServiceError as exc:
            logger.warning("BGE semantic service unavailable; using TF-IDF fallback: %s", exc)
            return None
        except Exception as exc:  # noqa: BLE001 — never let semantics break the pipeline
            logger.warning("BGE semantic inference failed; using TF-IDF fallback: %s", exc)
            return None
        if len(results) != len(texts):
            return None
        self._using_bge = True
        return np.vstack([r.embedding for r in results]).astype(np.float32)

    def encode_corpus(self, texts: list[str], prefer_semantic: bool = True) -> np.ndarray:
        """Encode a corpus of texts into L2-normalized vectors."""
        safe_texts = [t if (t and t.strip()) else "empty" for t in texts]
        if not safe_texts:
            return np.zeros((0, 1), dtype=np.float32)

        if prefer_semantic:
            bge_vecs = self._encode_bge(safe_texts)
            if bge_vecs is not None:
                return bge_vecs

        self._using_bge = False
        from sklearn.decomposition import TruncatedSVD
        from sklearn.feature_extraction.text import TfidfVectorizer
        from scipy.sparse import hstack

        self._word_vec = TfidfVectorizer(ngram_range=(1, 2), sublinear_tf=True, stop_words="english", min_df=1, max_features=8000)
        self._char_vec = TfidfVectorizer(analyzer="char_wb", ngram_range=(3, 5), sublinear_tf=True, min_df=1, max_features=8000)
        w_mat = self._word_vec.fit_transform(safe_texts)
        c_mat = self._char_vec.fit_transform(safe_texts)
        combined = hstack([w_mat * 0.72, c_mat * 0.28]).tocsr()
        n_docs, n_feats = combined.shape
        dense_sparse = combined.astype(np.float32)
        if n_docs >= 6 and n_feats > 16:
            n_comp = max(4, min(self.svd_components, n_docs - 1, n_feats - 1))
            svd = TruncatedSVD(n_components=n_comp, random_state=42)
            lsa = svd.fit_transform(combined).astype(np.float32)
            self._svd = svd
            raw = dense_sparse.toarray() if n_feats <= 1500 else lsa
            vecs = np.hstack([lsa * 0.45, raw * 0.55]) if raw is not lsa else lsa
        else:
            vecs = dense_sparse.toarray()
        self._fitted_fallback = True
        norms = np.linalg.norm(vecs, axis=1, keepdims=True)
        norms[norms == 0] = 1.0
        return (vecs / norms).astype(np.float32)

    def encode_query(self, query: str) -> np.ndarray | None:
        """Encode a single query; None when no backend can serve it."""
        bge_vec = self._encode_bge([query or "empty"])
        if bge_vec is not None:
            return bge_vec
        if not self._fitted_fallback:
            return None
        from scipy.sparse import hstack
        w_q = self._word_vec.transform([query or ""])
        c_q = self._char_vec.transform([query or ""])
        q_comb = hstack([w_q * 0.72, c_q * 0.28]).tocsr()
        if self._svd is not None and hasattr(self._svd, "components_"):
            q_lsa = self._svd.transform(q_comb).astype(np.float32)
            q_vec = np.hstack([q_lsa * 0.45, q_comb.toarray().astype(np.float32) * 0.55]) if q_comb.shape[1] <= 1500 else q_lsa
        else:
            q_vec = q_comb.toarray().astype(np.float32)
        norm = np.linalg.norm(q_vec, axis=1, keepdims=True)
        norm[norm == 0] = 1.0
        return (q_vec / norm).astype(np.float32)


def pairwise_cosine(mat_a: np.ndarray, mat_b: np.ndarray) -> np.ndarray:
    if mat_a.size == 0 or mat_b.size == 0:
        return np.zeros((mat_a.shape[0], mat_b.shape[0]), dtype=np.float32)
    a_norm = np.linalg.norm(mat_a, axis=1, keepdims=True)
    b_norm = np.linalg.norm(mat_b, axis=1, keepdims=True)
    a_norm[a_norm == 0] = 1.0
    b_norm[b_norm == 0] = 1.0
    return ((mat_a / a_norm) @ (mat_b / b_norm).T).astype(np.float32)
