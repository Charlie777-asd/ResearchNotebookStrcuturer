"""Specialized detector for figure captions, table captions, equations, and code snippets."""

from __future__ import annotations

import re


CAPTION_FIG_RE = re.compile(r"^\s*(?:Fig(?:ure)?\.?\s*\d+[\.\:\-—]|Figure\s+\d+)", re.IGNORECASE)
CAPTION_TBL_RE = re.compile(r"^\s*(?:Table\s*\d+[\.\:\-—]|Tab\.?\s*\d+)", re.IGNORECASE)
EQUATION_RE = re.compile(
    r"(?:\$\$[\s\S]+?\$\$|\\begin\{equation\}|\b(?:min|max|arg\s*min|arg\s*max)\b.*[=<>]|"
    r"^[A-Za-z_][A-Za-z0-9_()]*\s*=\s*[^=\n]{3,}(?:\([0-9]+\)|\[\d+\])?$)",
    re.MULTILINE,
)


def classify_element_type(text: str, existing_kind: str = "paragraph") -> str:
    """Infer rich semantic content_type (`table`, `figure_caption`, `table_caption`, `equation`, `code`, `list`, `references`, `paragraph`)."""
    t = (text or "").strip()
    if not t:
        return "paragraph"
    if existing_kind == "table" or ("|" in t and "---" in t and "\n" in t):
        return "table"
    if CAPTION_FIG_RE.match(t):
        return "figure_caption"
    if CAPTION_TBL_RE.match(t):
        return "table_caption"
    if t.startswith("```") or (existing_kind == "code"):
        return "code"
    lines = [ln.strip() for ln in t.splitlines() if ln.strip()]
    if lines and sum(1 for ln in lines if re.match(r"^(?:[-*•]|\d+[\.\)])\s+", ln)) >= max(2, len(lines) * 0.7):
        if any(re.match(r"^\[\d+\]", ln) or re.search(r"\b(?:19|20)\d{2}\b", ln) for ln in lines[:2]):
            if sum(1 for ln in lines if re.match(r"^(?:\[\d+\]|\d+\.\s+[A-Z]).*(?:19|20)\d{2}", ln)) >= max(1, len(lines) * 0.5):
                return "references"
        return "list"
    if len(lines) <= 3 and EQUATION_RE.search(t) and ("=" in t or "$$" in t):
        return "equation"
    return existing_kind or "paragraph"
