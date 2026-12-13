"""Lossless academic statement boundaries and a text-only compatibility API."""

from __future__ import annotations

import re

# Structural sentence boundaries preserve offsets and avoid decimal points,
# initials, common academic abbreviations and bracketed expressions.
_END = re.compile(r'[.!?]+[”"’\']?(?=\s+|$)')
_ABBREVIATION = re.compile(r"(?:\b[A-Z]|\b(?:et al|e\.g|i\.e|fig|eq|ref|cf|vs|dr|prof|no|vol|pp|approx))\.$", re.I)
_OPEN = {"(": ")", "[": "]", "{": "}"}


def statement_spans(text: str) -> list[tuple[int, int]]:
    """Return lossless statement slices in the parent paragraph's text coordinates."""
    matching = iter(_END.finditer(text))
    end = next(matching, None)
    stack = []
    start = 0
    spans = []
    for index, char in enumerate(text):
        if char in _OPEN:
            stack.append(_OPEN[char])
        elif stack and char == stack[-1]:
            stack.pop()
        if end is None or index != end.end() - 1:
            continue
        tail = text[end.end():end.end() + 24].lstrip()
        fragment = text[max(start, end.start() - 14):end.end()]
        continues_citation = bool(re.match(r"[\[(]\s*(?:\d|[A-Z]\w+.*?\b(?:19|20)\d{2})", tail))
        if not stack and not continues_citation and not _ABBREVIATION.search(fragment):
            spans.append((start, end.end()))
            start = end.end()
        end = next(matching, None)
    if start < len(text):
        if spans and not text[start:].strip():
            spans[-1] = (spans[-1][0], len(text))
        else:
            spans.append((start, len(text)))
    return spans



def segment_sentences(text: str) -> list[str]:
    return [" ".join(text[start:end].split()) for start, end in statement_spans(text or "")
            if text[start:end].strip()]
