"""Multi-signal academic heading detector combining font styles, boldness, numbering, and colon labels."""

from __future__ import annotations

import re


KNOWN_HEADING_ALIASES: dict[str, str] = {
    "abstract": "abstract",
    "summary": "abstract",
    "synopsis": "abstract",
    "executive summary": "executive_summary",
    "management summary": "executive_summary",
    "keywords": "keywords",
    "index terms": "keywords",
    "key terms": "keywords",
    "introduction": "introduction",
    "background": "case_context",
    "background & context": "case_context",
    "motivation": "introduction",
    "problem motivation": "introduction",
    "problem statement": "problem_statement",
    "objectives": "objectives",
    "aims": "objectives",
    "goals": "objectives",
    "objectives & scope": "objectives",
    "scope": "objectives",
    "research questions": "introduction",
    "hypothesis": "introduction",
    "related work": "related_work",
    "related research": "related_work",
    "literature review": "related_work",
    "literature survey": "related_work",
    "prior work": "related_work",
    "prior art": "related_work",
    "search strategy": "search_strategy",
    "search & inclusion criteria": "search_strategy",
    "taxonomy": "taxonomy",
    "thematic synthesis": "taxonomy",
    "research gaps": "research_gaps",
    "identified research gaps": "research_gaps",
    "methodology": "methodology",
    "method": "methodology",
    "methods": "methodology",
    "materials and methods": "methodology",
    "procedure": "methodology",
    "protocol": "methodology",
    "sampling procedure": "methodology",
    "model formulation": "methodology",
    "optimization model": "methodology",
    "proposed model": "methodology",
    "system design": "methodology",
    "system architecture": "methodology",
    "architecture": "methodology",
    "implementation": "methodology",
    "approach": "methodology",
    "intervention & methodology": "methodology",
    "experimental setup": "experimental_setup",
    "apparatus": "experimental_setup",
    "cohort": "experimental_setup",
    "testbed": "experimental_setup",
    "dataset": "experimental_setup",
    "dataset preparation": "experimental_setup",
    "data preparation": "experimental_setup",
    "experimental data": "experimental_setup",
    "parameters": "experimental_setup",
    "results": "results",
    "field readings": "results",
    "experimental results": "results",
    "evaluation": "results",
    "evaluation & benchmarks": "results",
    "evaluation & results": "results",
    "observations & findings": "results",
    "findings": "results",
    "discussion": "discussion",
    "limitations": "discussion",
    "limitation": "discussion",
    "risks & limitations": "discussion",
    "threats to validity": "discussion",
    "conclusion": "conclusion",
    "conclusions": "conclusion",
    "conclusion & future work": "conclusion",
    "conclusion & recommendations": "conclusion",
    "future work": "conclusion",
    "future directions": "conclusion",
    "future research": "conclusion",
    "acknowledgements": "acknowledgements",
    "acknowledgments": "acknowledgements",
    "references": "references",
    "bibliography": "references",
    "works cited": "references",
    "appendix": "appendix",
}


def normalize_heading_text(raw: str) -> str:
    txt = re.sub(r"^(?:#{1,6}\s+)", "", (raw or "").strip())
    txt = re.sub(r"^(?:chapter\s+\d+\s*[:\-—]\s*)", "", txt, flags=re.IGNORECASE)
    txt = re.sub(r"^(?:[IVXLCDM]+|\d+(?:\.\d+)*)\.?\s+", "", txt, flags=re.IGNORECASE)
    txt = re.sub(r"[:\-—]+$", "", txt).strip().lower()
    return txt


def match_heading_role(norm_heading: str) -> str | None:
    if not norm_heading:
        return None
    if norm_heading in KNOWN_HEADING_ALIASES:
        return KNOWN_HEADING_ALIASES[norm_heading]
    for alias, role in KNOWN_HEADING_ALIASES.items():
        if norm_heading.startswith(alias + " ") or alias in norm_heading:
            return role
    return None


def detect_heading(text: str, style_hint: bool = False) -> tuple[str, bool, str]:
    """
    Detect explicit/implicit section heading from text + optional PDF/DOCX style hint.
    Returns (heading_display, is_heading_only, source_signal).
    """
    lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]
    if not lines:
        return "", False, "none"
    first = lines[0]

    if re.match(r"^#{1,6}\s+\S", first):
        h_clean = normalize_heading_text(first)
        return h_clean.title(), len(lines) == 1, "markdown_heading"

    if re.match(r"^(?:[IVXLCDM]+|\d+(?:\.\d+)*)\.\s+[A-Za-z]", first) and len(first) <= 75:
        h_clean = normalize_heading_text(first)
        # Distinguish "1. Author, Title, 2023" references or numbered steps with long sentences
        if not first.endswith(".") and match_heading_role(h_clean):
            return h_clean.title(), len(lines) == 1, "numbered_heading"

    colon_m = re.match(
        r"^(?:(?:[IVXLCDM]+|\d+(?:\.\d+)*)\.?\s+)?([A-Za-z][A-Za-z0-9 &/\-]{2,42}):(?:\s+(.*))?$",
        first,
    )
    if colon_m:
        cand = colon_m.group(1).strip().lower()
        if match_heading_role(cand):
            is_only = (len(lines) == 1 and not (colon_m.group(2) or "").strip())
            return cand.title(), is_only, "colon_label"

    if len(lines) == 1 and len(first) <= 60 and not first.endswith("."):
        norm = normalize_heading_text(first)
        if match_heading_role(norm):
            return norm.title(), True, "style_title_line" if style_hint else "title_line"
        if style_hint and len(norm.split()) <= 6:
            return norm.title(), True, "typography_style"

    return "", False, "none"
