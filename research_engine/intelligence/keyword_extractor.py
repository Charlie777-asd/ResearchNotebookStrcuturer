"""Lightweight TF-IDF & co-occurrence graph keyphrase extractor using NetworkX + scikit-learn."""

from __future__ import annotations

import re
import networkx as nx


_STOP = {
    "a", "an", "and", "are", "as", "at", "be", "been", "by", "for", "from", "has", "have",
    "in", "is", "it", "its", "of", "on", "or", "that", "the", "their", "this", "to", "was",
    "we", "were", "with", "using", "used", "study", "paper", "results", "method", "approach",
}


def extract_keywords(texts: list[str], top_k: int = 10) -> list[str]:
    """Extract top descriptive research keyphrases cleanly without any external LLM."""
    merged = "\n".join(t for t in texts if t and t.strip())
    if not merged.strip():
        return []

    tokens = [
        w for w in re.findall(r"[A-Za-z][A-Za-z0-9\-]{2,}", merged)
        if w.lower() not in _STOP
    ]
    if len(tokens) < 3:
        return list(dict.fromkeys(tokens))[:top_k]

    # Graph co-occurrence TextRank scores
    g = nx.Graph()
    win = 4
    for i, tok in enumerate(tokens):
        low_i = tok.lower()
        for j in range(i + 1, min(len(tokens), i + win)):
            low_j = tokens[j].lower()
            if low_i != low_j:
                w = g[low_i][low_j]["weight"] + 1.0 if g.has_edge(low_i, low_j) else 1.0
                g.add_edge(low_i, low_j, weight=w)

    scores: dict[str, float] = {}
    if len(g) > 0:
        try:
            scores = nx.pagerank(g, max_iter=50, weight="weight")
        except Exception:
            scores = {n: float(d) for n, d in g.degree()}

    # Add bigram TF-IDF candidates cleanly (only when sklearn is imported/needed)
    try:
        from sklearn.feature_extraction.text import TfidfVectorizer
        vec = TfidfVectorizer(ngram_range=(1, 2), stop_words="english", min_df=1)
        mat = vec.fit_transform([merged])
        names = vec.get_feature_names_out()
        weights = mat.toarray()[0]
        ranked_tfidf = sorted(zip(names, weights), key=lambda x: x[1], reverse=True)
    except Exception:
        ranked_tfidf = []

    final: list[str] = []
    for phrase, _ in ranked_tfidf:
        if any(p.lower() == phrase.lower() for p in final):
            continue
        final.append(phrase)
        if len(final) >= top_k:
            break

    if len(final) < top_k:
        for term, _ in sorted(scores.items(), key=lambda x: x[1], reverse=True):
            if term not in final:
                final.append(term)
            if len(final) >= top_k:
                break
    return final[:top_k]
