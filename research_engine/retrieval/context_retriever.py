"""Hybrid Lexical (BM25) + Semantic Cosine Retriever for RLE High-Context Processing."""

from __future__ import annotations

import re

from bs4 import BeautifulSoup

from research_engine.config import MAX_CHUNKS_PER_DOC, MAX_RETRIEVAL_CONTEXT_CHARS
from research_engine.document_text import GENERATED_EVIDENCE_SELECTOR, is_generated_evidence
from research_engine.retrieval.lexical_index import BM25Index
from research_engine.retrieval.semantic_index import SemanticIndex


def indexable_chunks_from_editor(
    html_content: str = "",
    blocks: list[dict] | None = None,
    allow_block_fallback: bool = True,
) -> list[dict]:
    """
    Build clean retrievable chunks directly from live HTML headings/paragraphs AND/OR
    uploaded source blocks so Ask/Plan operate on live edited documents immediately.
    """
    chunks: list[dict] = []
    block_lookup = {str(b.get("id")): b for b in (blocks or []) if b.get("id")}

    if html_content and html_content.strip():
        soup = BeautifulSoup(html_content, "html.parser")
        for generated in soup.select(GENERATED_EVIDENCE_SELECTOR):
            generated.decompose()
        current_sec = "Document Body"
        pos = 0
        for el in soup.find_all(["h1", "h2", "h3", "h4", "p", "li", "table", "blockquote", "pre", "div"]):
            if el.find_parent("table"):
                continue
            if el.name == "div" and el.find(["h1", "h2", "h3", "h4", "p", "li", "table", "blockquote", "pre", "div"]):
                continue
            if el.name in ("h1", "h2", "h3", "h4"):
                heading_txt = re.sub(r"\s+", " ", el.get_text(" ", strip=True))
                if heading_txt:
                    current_sec = heading_txt
                continue
            txt = el.get_text(" ", strip=True)
            if not txt or is_generated_evidence(txt):
                continue
            bid = el.get("data-block-id") or f"E{pos + 1}"
            src = el.get("data-source") or el.get("data-source-file") or (block_lookup.get(bid, {}).get("filename") or "Current Document")
            try:
                page = int(el.get("data-page") or block_lookup.get(bid, {}).get("page") or 1)
            except (TypeError, ValueError):
                page = 1
            chunks.append({
                "id": bid,
                "section": el.get("data-section") or current_sec,
                "section_label": current_sec,
                "source": src,
                "page": page,
                "position": pos,
                "text": txt,
                "content_type": "table" if el.name == "table" else "paragraph",
                "table_cells": [[cell.get_text(" ", strip=True) for cell in row.find_all(["td", "th"], recursive=False)]
                                for row in el.find_all("tr")] if el.name == "table" and not el.select("[colspan],[rowspan]") else None,
            })
            pos += 1
            if len(chunks) >= MAX_CHUNKS_PER_DOC:
                break
        if not chunks and not soup.find(True):
            plain_txt = re.sub(r"\s+", " ", soup.get_text(" ", strip=True)).strip()
            if plain_txt and not is_generated_evidence(plain_txt):
                chunks.append({
                    "id": "E1",
                    "section": current_sec,
                    "section_label": current_sec,
                    "source": "Current Document",
                    "page": 1,
                    "position": 0,
                    "text": plain_txt,
                    "content_type": "paragraph",
                    "table_cells": None,
                })

    if not chunks and blocks and allow_block_fallback and not html_content.strip():
        for idx, b in enumerate(blocks[:MAX_CHUNKS_PER_DOC]):
            txt = str(b.get("text") or "").strip()
            if not txt or is_generated_evidence(b) or b.get("source_only") or b.get("review_kind") == "administrative":
                continue
            chunks.append({
                "id": b.get("id") or f"B{idx + 1}",
                "section": b.get("assigned_section") or b.get("detected_heading") or "Source Block",
                "section_label": b.get("detected_heading") or b.get("assigned_section") or "Source Block",
                "source": b.get("filename") or "Source Notes",
                "page": int(b.get("page") or 1),
                "position": idx,
                "text": txt,
                "content_type": b.get("content_type", "paragraph"),
                "table_cells": b.get("table_cells") or b.get("rows"),
            })
    return chunks


class HybridContextRetriever:
    """Combines BM25 + SemanticEncoder cosine similarity with Reciprocal Rank Fusion."""

    def __init__(self, chunks: list[dict]):
        self.chunks = chunks[:MAX_CHUNKS_PER_DOC]
        self.bm25 = BM25Index()
        self.sem = SemanticIndex()
        corpus = [f"{c.get('section_label', '')} {c.get('text', '')}".strip() for c in self.chunks]
        if corpus:
            self.bm25.fit(corpus)
            self.sem.fit(corpus)

    def retrieve(self, query: str, top_k: int = 5, max_chars: int = MAX_RETRIEVAL_CONTEXT_CHARS) -> list[dict]:
        """Return highest-ranking relevant chunks strictly bounded by `top_k` and `max_chars`."""
        if not self.chunks or not (query or "").strip():
            return []
        bm_scores = self.bm25.score_query(query)
        sem_scores = self.sem.score_query(query)

        # Reciprocal Rank Fusion + normalized score combination
        max_bm = max(bm_scores) if bm_scores else 1.0
        if max_bm <= 0:
            max_bm = 1.0
        bm_order = {idx: r for r, idx in enumerate(sorted(range(len(self.chunks)), key=lambda i: bm_scores[i], reverse=True))}
        sem_order = {idx: r for r, idx in enumerate(sorted(range(len(self.chunks)), key=lambda i: sem_scores[i], reverse=True))}

        scored: list[tuple[float, int]] = []
        for idx in range(len(self.chunks)):
            bm_norm = bm_scores[idx] / max_bm
            s_val = sem_scores[idx]
            rrf = (1.0 / (20 + bm_order[idx])) + (1.0 / (20 + sem_order[idx]))
            hybrid = 0.45 * bm_norm + 0.40 * s_val + 0.15 * min(1.0, rrf * 15.0)
            scored.append((hybrid, idx))

        scored.sort(key=lambda x: x[0], reverse=True)
        selected: list[dict] = []
        used_chars = 0
        for score, idx in scored:
            if score <= 0.01 and len(selected) >= 1:
                break
            chunk = dict(self.chunks[idx])
            txt_len = len(chunk["text"])
            if selected and used_chars + txt_len > max_chars:
                continue
            chunk["retrieval_score"] = round(score, 4)
            selected.append(chunk)
            used_chars += txt_len
            if len(selected) >= top_k:
                break
        return selected
