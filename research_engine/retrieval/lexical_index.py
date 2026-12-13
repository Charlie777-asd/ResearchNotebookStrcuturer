"""Okapi BM25 lexical index backed by rank_bm25.BM25Okapi + SQLite bounded chunk persistence."""

from __future__ import annotations

import json
import os
import re
import sqlite3
import time

try:
    from rank_bm25 import BM25Okapi
    RANK_BM25_OK = True
except ImportError:
    RANK_BM25_OK = False

from research_engine.config import CACHE_DIR


def _tokenize_bm25(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+(?:[./\-][a-z0-9]+)?", (text or "").lower())


class BM25Index:
    """In-memory rank_bm25.BM25Okapi lexical retriever with clean empty-query handling."""

    def __init__(self):
        self._bm25 = None
        self._n_docs = 0

    def fit(self, documents: list[str]) -> None:
        tokenized = [_tokenize_bm25(doc) for doc in documents]
        self._n_docs = len(tokenized)
        if not tokenized:
            self._bm25 = None
            return
        if RANK_BM25_OK:
            self._bm25 = BM25Okapi(tokenized)
        else:
            self._bm25 = tokenized

    def score_query(self, query: str) -> list[float]:
        q_toks = _tokenize_bm25(query)
        if not q_toks or self._n_docs == 0 or self._bm25 is None:
            return [0.0] * self._n_docs
        if RANK_BM25_OK:
            arr = self._bm25.get_scores(q_toks)
            return [max(0.0, float(v)) for v in arr]
        scores = []
        q_set = set(q_toks)
        for doc_toks in self._bm25:
            scores.append(float(sum(1 for t in doc_toks if t in q_set)))
        return scores


def save_chunk_index_sqlite(doc_key: str, chunks: list[dict]) -> None:
    """Persist structured chunk metadata into bounded local SQLite cache (.rle_cache/index.db)."""
    try:
        os.makedirs(CACHE_DIR, exist_ok=True)
        db_path = os.path.join(CACHE_DIR, "index.db")
        with sqlite3.connect(db_path, timeout=5) as conn:
            conn.execute(
                "CREATE TABLE IF NOT EXISTS doc_chunks (doc_key TEXT PRIMARY KEY, chunks_json TEXT, updated_at REAL)"
            )
            conn.execute(
                "INSERT OR REPLACE INTO doc_chunks (doc_key, chunks_json, updated_at) VALUES (?, ?, ?)",
                (doc_key, json.dumps(chunks, ensure_ascii=False), time.time()),
            )
            # Keep SQLite cache bounded by age (7 days) and count (latest 50 docs)
            cutoff = time.time() - 7 * 86400
            conn.execute("DELETE FROM doc_chunks WHERE updated_at < ?", (cutoff,))
            conn.execute(
                "DELETE FROM doc_chunks WHERE doc_key NOT IN (SELECT doc_key FROM doc_chunks ORDER BY updated_at DESC LIMIT 50)"
            )
    except Exception:
        pass
