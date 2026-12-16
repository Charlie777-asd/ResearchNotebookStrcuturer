"""Graph-based TextRank extractive summarizer using NetworkX + scikit-learn cosine similarity."""

from __future__ import annotations

import networkx as nx

from research_engine.preprocessing.sentence_segmenter import segment_sentences


def extractive_summarize(text: str, max_sentences: int = 4) -> dict:
    """
    Generate a faithful extractive summary from existing sentences only (never fabricates text).
    Preserves original sentence order in output while ranking salience via TextRank.
    """
    sents = segment_sentences(text)
    if not sents:
        return {"sentences": [], "summary": "", "method": "textrank_extractive"}
    if len(sents) <= max_sentences:
        return {
            "sentences": sents,
            "summary": " ".join(sents),
            "method": "textrank_extractive",
        }

    try:
        from sklearn.feature_extraction.text import TfidfVectorizer
        from sklearn.metrics.pairwise import cosine_similarity
        vec = TfidfVectorizer(stop_words="english", min_df=1)
        mat = vec.fit_transform(sents)
        sim = cosine_similarity(mat)
    except Exception:
        chosen = sents[:max_sentences]
        return {"sentences": chosen, "summary": " ".join(chosen), "method": "lead_extractive"}

    g = nx.Graph()
    n = len(sents)
    for i in range(n):
        g.add_node(i)
        for j in range(i + 1, n):
            if sim[i, j] > 0.05:
                g.add_edge(i, j, weight=float(sim[i, j]))

    try:
        pr = nx.pagerank(g, max_iter=60, weight="weight")
    except Exception:
        pr = {i: float(n - i) for i in range(n)}

    # Keep top salient sentences sorted back into original narrative order
    top_indices = sorted(
        sorted(pr.keys(), key=lambda idx: pr[idx], reverse=True)[:max_sentences]
    )
    chosen = [sents[i] for i in top_indices]
    return {
        "sentences": chosen,
        "summary": " ".join(chosen),
        "method": "textrank_extractive",
    }
