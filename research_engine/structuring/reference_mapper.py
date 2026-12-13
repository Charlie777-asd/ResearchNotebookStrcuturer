"""Citation-vs-Reference extractor & cross-checker for Research Language Engine."""

from __future__ import annotations

import re


NUMERIC_CITE_RE = re.compile(r"\[(\d+(?:\s*,\s*\d+|\s*-\s*\d+)*)\]")
AUTHOR_YEAR_CITE_RE = re.compile(r"\(([A-Z][A-Za-z\-]+(?:\s+(?:&|and)\s+[A-Z][A-Za-z\-]+|\s+et\s+al\.)?),\s*((?:19|20)\d{2})\)")
NUMERIC_REF_ENTRY_RE = re.compile(r"^\s*\[(\d+)\]\s+(.+)$", re.MULTILINE)
NUMBERED_PERIOD_REF_RE = re.compile(r"^\s*(\d+)\.\s+([A-Z].+(?:19|20)\d{2}.*)$", re.MULTILINE)


def analyze_references(full_text: str, ref_block_texts: list[str] | None = None) -> dict:
    """Detect in-text citations, bibliography entries, and mismatches without fabricating references."""
    ref_corpus = "\n".join(ref_block_texts or [])
    body_minus_refs = full_text or ""
    if ref_corpus:
        body_minus_refs = body_minus_refs.replace(ref_corpus, "")

    in_text_nums: set[int] = set()
    for grp in NUMERIC_CITE_RE.findall(body_minus_refs):
        for part in grp.split(","):
            part = part.strip()
            if "-" in part:
                bounds = [x.strip() for x in part.split("-", 1)]
                if len(bounds) == 2 and bounds[0].isdigit() and bounds[1].isdigit():
                    a, b = int(bounds[0]), int(bounds[1])
                    if 1 <= a <= b <= 500:
                        in_text_nums.update(range(a, b + 1))
            elif part.isdigit():
                in_text_nums.add(int(part))

    author_year_cites = [f"{a} ({y})" for a, y in AUTHOR_YEAR_CITE_RE.findall(body_minus_refs)]

    ref_nums: dict[int, str] = {}
    ref_entries: list[str] = []
    search_ref_text = ref_corpus or (full_text or "")

    for m in NUMERIC_REF_ENTRY_RE.finditer(search_ref_text):
        n = int(m.group(1))
        entry = f"[{n}] {m.group(2).strip()}"
        ref_nums[n] = entry
        ref_entries.append(entry)

    if not ref_entries:
        for m in NUMBERED_PERIOD_REF_RE.finditer(search_ref_text):
            n = int(m.group(1))
            entry = f"{n}. {m.group(2).strip()}"
            ref_nums[n] = entry
            ref_entries.append(entry)

    # Also detect APA / author-year bibliography lines inside ref blocks
    if ref_corpus and not ref_entries:
        for ln in ref_corpus.splitlines():
            s = ln.strip()
            if s and re.search(r"(?:19|20)\d{2}", s) and len(s) >= 20:
                ref_entries.append(s)

    missing_ref_numbers = sorted(n for n in in_text_nums if n not in ref_nums)
    uncited_ref_numbers = sorted(n for n in ref_nums if in_text_nums and n not in in_text_nums)

    # Broken numbering sequence check (gaps in [1], [2], [4])
    numbering_gaps: list[int] = []
    if ref_nums:
        sorted_keys = sorted(ref_nums.keys())
        for idx, k in enumerate(sorted_keys, start=1):
            if k != idx:
                numbering_gaps.append(idx)

    return {
        "in_text_numeric_citations": sorted(in_text_nums),
        "in_text_author_year_citations": list(dict.fromkeys(author_year_cites))[:40],
        "reference_entries": ref_entries[:80],
        "missing_reference_numbers": missing_ref_numbers,
        "uncited_reference_numbers": uncited_ref_numbers,
        "numbering_gaps": numbering_gaps[:20],
    }

def convert_citation_format(text: str, direction: str = "apa-ieee") -> dict:
    """Convert citation format between APA and IEEE styles.

    Args:
        text: The text containing citations to convert.
        direction: Conversion direction, either 'apa-ieee' or 'ieee-apa'.

    Returns:
        Dict with converted text.
    """
    # Simple placeholder implementation - convert based on direction
    result_text = text
    if direction == "apa-ieee":
        # Simplified: replace common APA patterns with IEEE
        result_text = re.sub(r'\(Author, year\))', r'[1]', result_text)
    elif direction == "ieee-apa":
        # Simplified: replace IEEE patterns with APA
        result_text = re.sub(r'\[(\d+)\]', r'(\1)', result_text)
    return {"converted_text": result_text}
