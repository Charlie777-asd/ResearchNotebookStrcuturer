"""Extractive, source-grounded question answering."""

from __future__ import annotations

import re

from research_engine.config import MAX_RETRIEVAL_CONTEXT_CHARS
from research_engine.intelligence.evidence_index import (
    build_evidence_index,
    format_evidence_answer,
    lookup_evidence,
    requested_metrics as evidence_requested_metrics,
)
from research_engine.intelligence.keyword_extractor import extract_keywords
from research_engine.intelligence.summarizer import extractive_summarize
from research_engine.document_text import is_generated_evidence
from research_engine.preprocessing.sentence_segmenter import segment_sentences
from research_engine.retrieval.context_retriever import HybridContextRetriever, indexable_chunks_from_editor
from research_engine.structuring.reference_mapper import analyze_references
from research_engine.validation.validators import validate_document


_METRIC_KEYWORDS = {
    "accuracy": ("accuracy", "accurate"),
    "latency": ("latency", "prediction latency", "inference latency", "ms"),
    "precision": ("precision",),
    "recall": ("recall",),
    "sensitivity": ("sensitivity",),
    "specificity": ("specificity",),
    "f1": ("f1", "f1 score", "f1-score", "macro f1"),
    "fpr": ("false positive rate", "fpr"),
    "rmse": ("rmse",),
    "efficiency": ("efficiency",),
    "memory": ("memory", "ram"),
    "disk_storage": ("disk storage", "disk size", "storage"),
}

_NEGATIVE_SENTENCE_RE = re.compile(
    r"\b(?:not|never|no)\s+(?:been\s+)?(?:evaluated|tested|measured|reported|assessed|examined|"
    r"supported|available|performed|conducted)\b"
    r"|\bno\s+(?:experimental\s+)?evidence\b"
    r"|\boutside\s+(?:the\s+)?scope\b"
    r"|\bdid\s+not\s+(?:evaluate|test|measure|assess|examine)\b",
    re.I,
)

_STOP_TERMS = {
    "what", "where", "when", "which", "this", "that", "does", "with", "from",
    "have", "about", "reported", "paper", "study", "document", "was", "were",
    "the", "and", "for", "are", "did", "how", "many", "much", "there", "their",
}


def _negative_evidence_answer(question: str, chunks: list[dict], intent: str) -> dict | None:
    """Return a grounded negative answer when the document explicitly says a
    claim was not evaluated, instead of silently falling back to unrelated text.
    """
    q_terms = {
        term for term in re.findall(r"[a-z0-9\-]{3,}", (question or "").lower())
        if term not in _STOP_TERMS
    }
    if not q_terms:
        return None
    for chunk in chunks:
        text = str(chunk.get("text") or "")
        for sentence in re.split(r"(?<=[.!?;])\s+", text):
            if not _NEGATIVE_SENTENCE_RE.search(sentence):
                continue
            sentence_low = sentence.lower()
            overlap = [term for term in q_terms if term in sentence_low]
            if len(overlap) < 2:
                continue
            answer = (
                "No supporting experimental evidence was found in the document for this question. "
                f"The document states: \"{sentence.strip()}\""
            )
            return {
                "answer": answer,
                "native_answer": answer,
                "citations": [
                    {
                        "block_id": chunk["id"],
                        "section": chunk["section_label"],
                        "page": chunk["page"],
                        "source": chunk.get("source"),
                        "snippet": sentence.strip()[:180],
                    }
                ],
                "intent": intent,
                "mode": "native_rle",
                "used_qwen": False,
                "found": False,
                "negative_evidence": True,
                "evidence": [],
            }
    return None


def _requested_metrics(question: str) -> list[str]:
    q = (question or "").lower()
    metrics: list[str] = []
    # Order by appearance in the question using whole-word boundaries so substrings
    # like "ram" inside "ceramic" or "ms" inside "systems" never misfire.
    positions = []
    for metric, keywords in _METRIC_KEYWORDS.items():
        pos = min((match.start() for kw in keywords
                   if (match := re.search(r"(?<!\w)" + re.escape(kw) + r"(?!\w)", q))), default=-1)
        if pos >= 0:
            positions.append((pos, metric))
    for _, metric in sorted(positions):
        if metric not in metrics:
            metrics.append(metric)
    return metrics


def _explicit_table_lookup(question, chunks, intent):
    """Read an explicitly named cell from a flat table with unique row/column labels."""
    def mentioned(label):
        clean = re.sub(r"\s*\([^)]*\)\s*$", "", str(label).strip())
        return len(clean) >= 2 and bool(re.search(r"(?<!\w)" + re.escape(clean) + r"(?!\w)", question, re.I))

    matches = []
    for chunk in chunks:
        cells = chunk.get("table_cells")
        if not cells or len(cells) < 2 or len(cells[0]) < 2:
            continue
        header = cells[0]
        for j, label in enumerate(header[1:], 1):
            if not mentioned(label):
                continue
            for row in cells[1:]:
                if len(row) == len(header) and mentioned(row[0]) and str(row[j]).strip():
                    matches.append((chunk, str(row[0]), str(label), str(row[j])))
    if len(matches) != 1:
        return None
    chunk, row, column, value = matches[0]
    answer = f"{row} · {column} = {value}"
    return {
        "answer": answer, "native_answer": answer, "citations": [{
            "block_id": chunk["id"], "section": chunk["section_label"], "page": chunk["page"],
            "source": chunk.get("source"), "snippet": answer,
        }],
        "intent": intent, "mode": "native_rle", "used_qwen": False, "found": True,
    }


def _dedup_chunks(chunks: list[dict]) -> list[dict]:
    seen: set[str] = set()
    out: list[dict] = []
    for c in chunks:
        norm = re.sub(r"\s+", " ", str(c.get("text") or "").lower())[:120]
        key = f"{c.get('id')}|{norm}"
        if key in seen:
            continue
        seen.add(key)
        out.append(c)
    return out


def recognize_ask_intent(question: str) -> str:
    q = (question or "").strip().lower()
    if any(w in q for w in ("objective", "goal", "aim", "purpose", "research question")):
        return "objective"
    if any(w in q for w in ("method", "methodology", "protocol", "procedure", "algorithm", "architecture", "setup")):
        return "methodology"
    if any(w in q for w in ("result", "accuracy", "precision", "recall", "metric", "number", "finding", "benchmark", "outcome")):
        return "results"
    if any(w in q for w in ("limitation", "risk", "threat", "weakness", "drawback")):
        return "limitations"
    if any(w in q for w in ("conclu", "future work", "recommendation")):
        return "conclusion"
    if any(w in q for w in ("reference", "citation", "bibliography", "cited")):
        return "references"
    if any(w in q for w in ("keyword", "key term", "topic", "theme")):
        return "keywords"
    if any(w in q for w in ("missing", "gap", "incomplete", "what is lacking")):
        return "missing"
    if any(w in q for w in ("compare", "difference", "versus", "vs")):
        return "compare"
    if any(w in q for w in ("summar", "overview", "tl;dr", "brief")):
        return "summarize"
    return "qa_general"


def answer_question(
    question: str,
    html_content: str = "",
    blocks: list[dict] | None = None,
    template: dict | None = None,
    mapping_result: dict | None = None,
    context_scope: str = "current_document",
    attached_text: str = "",
    use_qwen: bool = True,
) -> dict:
    """
    Answer user question strictly from live document / attached context using Hybrid Retrieval.
    Optionally refines prose via bounded Qwen2.5-0.5B Q4_K_M when available, never fabricating facts.
    """
    q_clean = (question or "").strip()
    if not q_clean:
        return {"answer": "Please enter a question about your document.", "citations": [], "intent": "empty", "mode": "native_rle"}

    intent = recognize_ask_intent(q_clean)
    blocks = blocks or []

    # Build chunks scoped explicitly to user's selection/paragraph/section or full document.
    # Never fall back to source blocks when selection scopes are empty or when HTML was explicitly supplied.
    if context_scope in ("selected_text", "current_paragraph", "current_section"):
        if attached_text.strip():
            chunks = [
                {
                    "id": "Selection",
                    "section": context_scope.replace("_", " ").title(),
                    "section_label": context_scope.replace("_", " ").title(),
                    "source": "Attached Selection",
                    "page": 1,
                    "position": i,
                    "text": p.strip(),
                }
                for i, p in enumerate(re.split(r"\n\s*\n+", attached_text.strip()))
                if p.strip() and not is_generated_evidence(p)
            ]
        else:
            chunks = []
    elif context_scope == "source_documents":
        chunks = indexable_chunks_from_editor("", blocks) if blocks else []
    else:
        chunks = indexable_chunks_from_editor(
            html_content,
            blocks,
            allow_block_fallback=not bool(html_content and html_content.strip()),
        )

    if not chunks:
        return {
            "answer": "The requested information could not be found in the current document (the document currently contains no indexed text).",
            "citations": [],
            "intent": intent,
            "mode": "native_rle",
            "found": False,
        }

    # Special deterministic handlers backed by actual indexed content
    full_plain = "\n\n".join(c["text"] for c in chunks)
    if intent == "keywords":
        kws = extract_keywords([full_plain], top_k=10)
        if not kws:
            return {"answer": "The requested information could not be found in the current document.", "citations": [], "intent": intent, "mode": "native_rle", "found": False}
        return {
            "answer": f"Extracted key terms from your indexed content ({len(chunks)} passages): " + ", ".join(kws) + ".",
            "citations": [{"block_id": chunks[0]["id"], "section": chunks[0]["section_label"], "page": chunks[0]["page"]}],
            "intent": intent,
            "mode": "native_rle",
            "found": True,
        }

    if intent == "references":
        refs = analyze_references(full_plain)
        entries = refs.get("reference_entries", [])
        in_cites = refs.get("in_text_numeric_citations", []) or refs.get("in_text_author_year_citations", [])
        if not entries and not in_cites:
            return {"answer": "No citations or bibliography entries were found in the current document.", "citations": [], "intent": intent, "mode": "native_rle", "found": False}
        lines = []
        if entries:
            lines.append(f"Found {len(entries)} bibliography entry/entries:")
            lines.extend(f"- {e}" for e in entries[:8])
        if in_cites:
            lines.append(f"Detected in-text citations: {', '.join(str(x) for x in in_cites[:12])}.")
        return {
            "answer": "\n".join(lines),
            "citations": [{"block_id": c["id"], "section": c["section_label"], "page": c["page"]} for c in chunks if "ref" in c["section_label"].lower()][:3],
            "intent": intent,
            "mode": "native_rle",
            "found": True,
        }

    if intent == "missing" and template:
        val = validate_document(template, blocks, mapping_result, html_content)
        issues = val.get("issues", [])
        if not issues:
            return {"answer": "No missing required sections or structural gaps were detected against the active template.", "citations": [], "intent": intent, "mode": "native_rle", "found": True}
        lines = [f"Detected {len(issues)} validation item(s):"] + [f"- {i['title']}: {i['message']}" for i in issues[:6]]
        return {"answer": "\n".join(lines), "citations": [], "intent": intent, "mode": "native_rle", "found": True}

    if intent == "summarize":
        # If targeting a named section inside question, filter matching chunks
        target_chunks = [c for c in chunks if c["section_label"].lower() in q_clean.lower()] or chunks
        summ = extractive_summarize("\n\n".join(c["text"] for c in target_chunks[:12]), max_sentences=4)
        if not summ["summary"]:
            return {"answer": "The requested information could not be found in the current document.", "citations": [], "intent": intent, "mode": "native_rle", "found": False}
        cits = [{"block_id": c["id"], "section": c["section_label"], "page": c["page"]} for c in target_chunks[:4]]
        return {
            "answer": f"Extractive Summary (verbatim sentences from document):\n{summ['summary']}",
            "citations": cits,
            "intent": intent,
            "mode": "native_rle",
            "found": True,
        }

    table_answer = _explicit_table_lookup(q_clean, chunks, intent)
    if table_answer:
        return table_answer

    # Evidence-grounded factual/numerical lookup (priority 1). This consumes the
    # same authoritative SDI evidence index used by exports and Plan, and never
    # infers a metric value from nearby unrelated numbers.
    evidence_blocks = blocks if context_scope == "source_documents" and blocks else [
        {"id": c["id"], "text": c["text"], "content_type": c.get("content_type", "paragraph"), "table_cells": c.get("table_cells")} for c in chunks
    ]
    evidence = build_evidence_index(evidence_blocks)
    evidence_matches = lookup_evidence(q_clean, evidence)
    if evidence_matches:
        answer_text = format_evidence_answer(evidence_matches)
        wanted = evidence_requested_metrics(q_clean)
        found_metrics = {str(r.get("metric")) for r in evidence_matches}
        # A change question is answered by the change record; the absolute metric
        # is intentionally not returned, so do not report it as missing.
        if any(r.get("kind") == "relative_change" for r in evidence_matches):
            missing = []
        else:
            missing = [m for m in wanted if m not in found_metrics]
        if missing:
            answer_text += " " + "; ".join(
                f"{m.replace('_', ' ')} could not be found in the current document." for m in missing
            )
        chunk_by_id = {c["id"]: c for c in chunks}
        evidence_citations = []
        for record in evidence_matches:
            chunk = chunk_by_id.get(str(record.get("source_block_id")))
            if not chunk:
                continue
            evidence_citations.append(
                {
                    "block_id": chunk["id"],
                    "section": chunk["section_label"],
                    "page": chunk["page"],
                    "source": chunk.get("source"),
                    "snippet": str(record.get("context") or "")[:180],
                    "evidence_id": record.get("evidence_id"),
                }
            )
        return {
            "answer": answer_text,
            "native_answer": answer_text,
            "citations": evidence_citations,
            "intent": intent,
            "mode": "native_rle",
            "used_qwen": False,
            "found": True,
            "evidence": evidence_matches,
        }

    # Explicit negative evidence: if the document says a claim was not evaluated,
    # answer that directly instead of retrieving unrelated passages.
    negative = _negative_evidence_answer(q_clean, chunks, intent)
    if negative:
        return negative

    if evidence_requested_metrics(q_clean) or _requested_metrics(q_clean):
        return {"answer": "No explicitly associated measured value was found for the requested metric in this scope.", "citations": [], "intent": intent, "mode": "native_rle", "found": False}

    # Hybrid BM25 + BGE Semantic Retrieval (bounded context)
    intent_boost_queries = {
        "objective": f"{q_clean} objective aim goal purpose research question hypothesis",
        "methodology": f"{q_clean} methodology method procedure protocol architecture algorithm setup",
        "results": f"{q_clean} results evaluation accuracy latency benchmark table empirical findings",
        "limitations": f"{q_clean} limitations risks threats to validity weakness future work",
        "conclusion": f"{q_clean} conclusion summary future work recommendations",
    }
    search_q = intent_boost_queries.get(intent, q_clean)
    retriever = HybridContextRetriever(chunks)
    top_chunks = _dedup_chunks(retriever.retrieve(search_q, top_k=4, max_chars=MAX_RETRIEVAL_CONTEXT_CHARS))

    # Check lexical/semantic relevance gate so off-topic queries don't hallucinate an answer
    _gate_stop = _STOP_TERMS | {
        "been", "being", "also", "into", "than", "then", "only", "such", "very",
        "measured", "recorded", "reported", "observed", "obtained", "achieved",
        "tested", "evaluated", "interval", "value", "values", "reading", "level",
        "score", "number", "count", "amount", "rate",
    }
    q_terms = {w for w in re.findall(r"[a-z0-9]{3,}", q_clean.lower()) if w not in _gate_stop}
    q_stems = {t[:4] for t in q_terms if len(t) >= 5}
    best_overlap = 0
    best_subject_hits = 0
    for c in top_chunks:
        c_low = (c.get("section_label", "") + " " + c.get("text", "")).lower()
        c_words = set(re.findall(r"[a-z0-9]{3,}", c_low))
        hits = sum(1 for t in q_terms if t in c_words or (len(t) >= 5 and t in c_low))
        stem_hits = sum(1 for s in q_stems if any(w.startswith(s) for w in c_words))
        best_overlap = max(best_overlap, hits + stem_hits)
        best_subject_hits = max(best_subject_hits, hits)

    if not top_chunks or (len(q_terms) >= 1 and best_overlap == 0) or (
        intent == "qa_general" and len(q_terms) >= 2 and best_subject_hits == 0
    ):
        return {
            "answer": "The requested information could not be found in the current document.",
            "citations": [],
            "intent": intent,
            "mode": "native_rle",
            "found": False,
        }

    citations = [
        {
            "block_id": c["id"],
            "section": c["section_label"],
            "page": c["page"],
            "source": c["source"],
            "snippet": c["text"][:180],
            "score": c.get("retrieval_score", 0.0),
        }
        for c in top_chunks
    ]

    native_parts = []
    for chunk in top_chunks[:3]:
        sentences = segment_sentences(chunk["text"])
        scored = sorted(
            ((sum(term in sentence.lower() for term in q_terms), -index, sentence)
             for index, sentence in enumerate(sentences)),
            reverse=True,
        )
        excerpt = " ".join(sentence for hits, _, sentence in scored[:2] if hits)
        if not excerpt:
            excerpt = " ".join(sentences[:2]) or chunk["text"][:320]
        native_parts.append(f"[{chunk['section_label']} · {chunk['id']}, p.{chunk['page']}] {excerpt}")
    answer = "\n\n".join(native_parts)
    return {
        "answer": answer, "native_answer": answer, "citations": citations[:len(native_parts)],
        "intent": intent, "mode": "native_rle", "used_qwen": False, "qwen_meta": {"used_qwen": False},
        "status_note": "", "found": True,
    }
