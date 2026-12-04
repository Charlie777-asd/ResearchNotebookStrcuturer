"""Lightweight spaCy blank English pipeline sentence segmentation (zero external data download)."""

from __future__ import annotations

import re

_NLP = None


def _get_spacy_sentencizer():
    global _NLP
    if _NLP is not None:
        return _NLP
    try:
        import spacy
        nlp = spacy.blank("en")
        if "sentencizer" not in nlp.pipe_names:
            nlp.add_pipe("sentencizer")
        _NLP = nlp
        return _NLP
    except Exception:
        _NLP = False
        return None


_ABBREV_RE = re.compile(r"\b(?:Fig|Eq|Tab|Dr|Prof|Vol|No|pp|al|vs|e\.g|i\.e|etc)\.$", re.IGNORECASE)


def segment_sentences(text: str) -> list[str]:
    """Split text into clean research sentences using spaCy sentencizer + academic abbreviation guards."""
    if not text or not text.strip():
        return []
    collapsed = re.sub(r"\s+", " ", text.strip())
    nlp = _get_spacy_sentencizer()
    if nlp:
        doc = nlp(collapsed[:50000])
        raw_parts = [s.text.strip() for s in doc.sents if s.text.strip()]
    else:
        raw_parts = re.split(r"(?<=[.!?])\s+(?=[A-Z0-9\[(])", collapsed)

    sentences: list[str] = []
    buf = ""
    for part in raw_parts:
        p = part.strip()
        if not p:
            continue
        buf = f"{buf} {p}" if buf else p
        if not _ABBREV_RE.search(buf):
            sentences.append(buf)
            buf = ""
    if buf:
        sentences.append(buf)
    return sentences
