"""
research_engine/assistant/ask_engine.py — Document-Grounded Native Q&A + Optional Qwen Enhancement.
"""

from __future__ import annotations

import re

from research_engine.config import MAX_RETRIEVAL_CONTEXT_CHARS
from research_engine.intelligence.keyword_extractor import extract_keywords
from research_engine.intelligence.model_interface import MODEL_MANAGER
from research_engine.intelligence.summarizer import extractive_summarize
from research_engine.preprocessing.language_metadata import extract_document_metadata
from research_engine.retrieval.context_retriever import HybridContextRetriever, indexable_chunks_from_editor
from research_engine.structuring.reference_mapper import analyze_references
from research_engine.validation.validators import validate_document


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

    # Build chunks scoped explicitly to user's selection/paragraph/section or full document
    if context_scope in ("selected_text", "current_paragraph", "current_section") and attached_text.strip():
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
            if p.strip()
        ]
    elif context_scope == "source_documents" and blocks:
        chunks = indexable_chunks_from_editor("", blocks)
    else:
        chunks = indexable_chunks_from_editor(html_content, blocks)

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

    # Hybrid BM25 + MiniLM Semantic Retrieval (bounded context)
    intent_boost_queries = {
        "objective": f"{q_clean} objective aim goal purpose research question hypothesis",
        "methodology": f"{q_clean} methodology method procedure protocol architecture algorithm setup",
        "results": f"{q_clean} results evaluation accuracy latency benchmark table empirical findings",
        "limitations": f"{q_clean} limitations risks threats to validity weakness future work",
        "conclusion": f"{q_clean} conclusion summary future work recommendations",
    }
    search_q = intent_boost_queries.get(intent, q_clean)
    retriever = HybridContextRetriever(chunks)
    top_chunks = retriever.retrieve(search_q, top_k=4, max_chars=MAX_RETRIEVAL_CONTEXT_CHARS)

    # Check lexical/semantic relevance gate so off-topic queries don't hallucinate an answer
    q_terms = {w for w in re.findall(r"[a-z0-9]{3,}", q_clean.lower()) if w not in {"what", "where", "when", "which", "this", "that", "does", "with", "from", "have", "about", "reported", "paper", "study", "document"}}
    q_stems = {t[:4] for t in q_terms if len(t) >= 5}
    best_overlap = 0
    for c in top_chunks:
        c_low = (c.get("section_label", "") + " " + c.get("text", "")).lower()
        hits = sum(1 for t in q_terms if t in c_low)
        stem_hits = sum(1 for s in q_stems if s in c_low)
        best_overlap = max(best_overlap, hits + stem_hits)

    if not top_chunks or (len(q_terms) >= 1 and best_overlap == 0):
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

    # Native extractive answer construction cleanly cites source passages
    native_parts = []
    for c in top_chunks[:3]:
        summ_c = extractive_summarize(c["text"], max_sentences=2)["summary"] or c["text"][:320]
        native_parts.append(f"[{c['section_label']} · {c['id']}, p.{c['page']}] {summ_c}")
    native_answer = "\n\n".join(native_parts)

    # Sequential Qwen2.5-0.5B-Instruct enhancement ONLY if enabled & available
    qwen_meta = {"used_qwen": False}
    final_answer = native_answer
    mode_label = "native_rle"
    status_note = ""

    if use_qwen and MODEL_MANAGER.has_qwen_files() and not MODEL_MANAGER._qwen_disabled_reason:
        passages_txt = "\n\n".join(
            f"[{c['id']} | Section: {c['section_label']} | Page {c['page']}]: {c['text'][:750]}"
            for c in top_chunks[:3]
        )
        sys_p = (
            "You are ResearchAI Ask Assistant. Answer ONLY using the provided retrieved source passages. "
            "Cite block IDs like [B1] inline. Never invent statistics, findings, or citations. "
            "If the passages do not answer the question, reply: The requested information could not be found in the current document."
        )
        usr_p = f"Question: {q_clean}\n\nRetrieved Passages:\n{passages_txt}"
        q_txt, q_note, q_meta = MODEL_MANAGER.generate_qwen_text(sys_p, usr_p, max_tokens=220)
        qwen_meta = q_meta
        status_note = q_note
        if q_txt:
            final_answer = f"{q_txt}\n\nGrounded Native Passages:\n" + "\n".join(
                f"• [{c['section_label']} · {c['id']}, p.{c['page']}]" for c in top_chunks[:3]
            )
            mode_label = "rle_plus_qwen"
    else:
        meta_stats = extract_document_metadata(top_chunks)
        if meta_stats.get("numerical_claims") and intent == "results":
            claims_str = "; ".join(m["statement"] for m in meta_stats["numerical_claims"][:4])
            native_answer += f"\n\nKey Quantitative Findings Detected: {claims_str}"
            final_answer = native_answer

    return {
        "answer": final_answer,
        "native_answer": native_answer,
        "citations": citations,
        "intent": intent,
        "mode": mode_label,
        "used_qwen": bool(qwen_meta.get("used_qwen")),
        "qwen_meta": qwen_meta,
        "status_note": status_note,
        "found": True,
    }
