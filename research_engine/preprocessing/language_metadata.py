"""Document script detection and manuscript metadata (title/authors/affiliations/keywords/metrics) extractor."""

from __future__ import annotations

import re


def detect_language_hint(text: str) -> str:
    """Lightweight offline script check (English/Latin vs non-Latin)."""
    sample = (text or "")[:1500]
    if not sample.strip():
        return "unknown"
    latin = len(re.findall(r"[A-Za-z]", sample))
    non_ascii = len(re.findall(r"[^\x00-\x7F]", sample))
    if latin >= non_ascii * 2:
        return "en-latin"
    return "multilingual"


def extract_document_metadata(blocks: list[dict]) -> dict:
    """Extract author hints, affiliations, numerical findings, equations, tables, and keywords deterministically."""
    keywords: list[str] = []
    numerical_claims: list[dict] = []
    affiliations: list[str] = []
    citations: list[str] = []

    cite_re = re.compile(r"(?:\[\d+(?:\s*,\s*\d+)*\]|\([A-Z][A-Za-z\-]+(?:\s+et\s+al\.)?,\s*(?:19|20)\d{2}\))")
    metric_re = re.compile(
        r"([^.;\n]*\b\d+(?:\.\d+)?\s*(?:%|mg/min|mg/l|ppm|ntu|ms|s|m|km|kw|kwh|mwh|ghz|mhz|mb|gb|f1|accuracy|precision|recall)\b[^.;\n]*)",
        re.IGNORECASE,
    )

    for b in blocks:
        txt = str(b.get("text") or "")
        low = txt.lower()
        if low.startswith("keywords:") or low.startswith("index terms:"):
            raw_kw = txt.split(":", 1)[1]
            keywords.extend([k.strip(" .;\n") for k in re.split(r"[,;]", raw_kw) if k.strip()])
        if any(tag in low for tag in ("university", "institute of", "department of", "laboratory", "@")):
            if len(txt) <= 220 and b.get("position", 99) <= 4:
                affiliations.append(txt.strip())
        for m in cite_re.findall(txt):
            if m not in citations:
                citations.append(m)
        for m in metric_re.findall(txt):
            clean_m = m.strip()
            if clean_m and len(clean_m) <= 200:
                numerical_claims.append({
                    "block_id": b.get("id", ""),
                    "page": b.get("page", 1),
                    "section": b.get("assigned_section", ""),
                    "statement": clean_m,
                })

    full_txt = "\n".join(str(b.get("text") or "") for b in blocks[:5])
    return {
        "language": detect_language_hint(full_txt),
        "keywords": keywords[:25],
        "affiliations": affiliations[:8],
        "in_text_citations": citations[:50],
        "numerical_claims": numerical_claims[:30],
    }
