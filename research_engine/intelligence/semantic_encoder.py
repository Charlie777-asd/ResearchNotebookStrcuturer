"""
research_engine/intelligence/semantic_encoder.py — MiniLM-L6-v2 ONNX + TF-IDF Hybrid Semantic Encoder.

Uses Model 1 (`all-MiniLM-L6-v2` quantized ONNX INT8 CPU via `onnxruntime` + official `tokenizers`)
with proper attention masks, mean pooling, and L2 normalization.
Splits long texts exceeding `MINILM_MAX_SEQ_LEN` into overlapping chunks and pools embeddings.
Automatically retains deterministic scikit-learn TF-IDF + SVD fallback if MiniLM files are missing.
"""

from __future__ import annotations

import numpy as np

from research_engine.config import MINILM_MAX_SEQ_LEN
from research_engine.intelligence.model_interface import MODEL_MANAGER


class SemanticEncoder:
    """Computes normalized semantic embeddings via ONNX all-MiniLM-L6-v2 or offline TF-IDF fallback."""

    def __init__(self, svd_components: int = 48):
        self.svd_components = svd_components
        self._using_minilm = False
        self._word_vec = None
        self._char_vec = None
        self._svd = None
        self._fitted_fallback = False

    def _chunk_text_for_minilm(self, text: str, max_words: int = 160, stride: int = 128) -> list[str]:
        words = (text or "").split()
        if len(words) <= max_words:
            return [text if text.strip() else "empty"]
        chunks: list[str] = []
        idx = 0
        while idx < len(words):
            chunks.append(" ".join(words[idx : idx + max_words]))
            if idx + max_words >= len(words):
                break
            idx += stride
        return chunks

    def _encode_minilm_batch(self, texts: list[str], sess, tok) -> np.ndarray:
        """Run CPU ONNX MiniLM with official attention masks & mean pooling."""
        all_sub_texts: list[str] = []
        parent_slices: list[tuple[int, int]] = []
        for t in texts:
            sub = self._chunk_text_for_minilm(t)
            start = len(all_sub_texts)
            all_sub_texts.extend(sub)
            parent_slices.append((start, len(all_sub_texts)))

        sub_vecs: list[np.ndarray] = []
        batch_size = 16
        input_names = {inp.name for inp in sess.get_inputs()}

        for i in range(0, len(all_sub_texts), batch_size):
            batch = all_sub_texts[i : i + batch_size]
            encs = tok.encode_batch(batch)
            input_ids = np.array([e.ids[:MINILM_MAX_SEQ_LEN] for e in encs], dtype=np.int64)
            attn_mask = np.array([e.attention_mask[:MINILM_MAX_SEQ_LEN] for e in encs], dtype=np.int64)
            feeds = {"input_ids": input_ids, "attention_mask": attn_mask}
            if "token_type_ids" in input_names:
                feeds["token_type_ids"] = np.zeros_like(input_ids, dtype=np.int64)

            outputs = sess.run(None, feeds)
            token_embs = outputs[0]  # (B, L, 384)
            mask_exp = np.expand_dims(attn_mask, axis=-1).astype(np.float32)
            summed = np.sum(token_embs * mask_exp, axis=1)
            counts = np.clip(mask_exp.sum(axis=1), a_min=1e-9, a_max=None)
            pooled = summed / counts
            norms = np.linalg.norm(pooled, axis=1, keepdims=True)
            norms[norms == 0] = 1.0
            sub_vecs.append((pooled / norms).astype(np.float32))

        merged_sub = np.vstack(sub_vecs)
        parent_vecs: list[np.ndarray] = []
        for s_idx, e_idx in parent_slices:
            mean_v = np.mean(merged_sub[s_idx:e_idx], axis=0, keepdims=True)
            norm = np.linalg.norm(mean_v, axis=1, keepdims=True)
            norm[norm == 0] = 1.0
            parent_vecs.append((mean_v / norm).astype(np.float32))
        return np.vstack(parent_vecs)

    def encode_corpus(self, texts: list[str], prefer_minilm: bool = True) -> np.ndarray:
        safe_texts = [t if (t and t.strip()) else "empty" for t in texts]
        if not safe_texts:
            return np.zeros((0, 1), dtype=np.float32)

        if prefer_minilm:
            sess, tok = MODEL_MANAGER.acquire_minilm()
            if sess is not None and tok is not None:
                self._using_minilm = True
                return self._encode_minilm_batch(safe_texts, sess, tok)

        self._using_minilm = False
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
        if self._using_minilm:
            sess, tok = MODEL_MANAGER.acquire_minilm()
            if sess is not None and tok is not None:
                return self._encode_minilm_batch([query or "empty"], sess, tok)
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
