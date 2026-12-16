"""Paragraph-aware chunk segmentation respecting headings, tables, equations, and block length bounds."""

from __future__ import annotations

import re

from research_engine.config import MAX_CHUNK_CHARS
from research_engine.preprocessing.text_cleaner import normalize_text_preserve_content


def segment_paragraphs(text: str, max_chunk_chars: int = MAX_CHUNK_CHARS) -> list[str]:
    """Split text into logical paragraphs/elements without dropping any content."""
    normalized = normalize_text_preserve_content(text)
    if not normalized:
        return []
    raw_chunks = re.split(r"\n\s*\n+", normalized)
    blocks: list[str] = []
    for chunk in raw_chunks:
        cleaned = chunk.strip()
        if not cleaned:
            continue
        if len(cleaned) > max_chunk_chars and "\n" in cleaned and not ("|" in cleaned and "---" in cleaned):
            buf: list[str] = []
            buf_len = 0
            for ln in cleaned.splitlines():
                if buf and buf_len + len(ln) > int(max_chunk_chars * 0.8):
                    blocks.append("\n".join(buf).strip())
                    buf = [ln]
                    buf_len = len(ln)
                else:
                    buf.append(ln)
                    buf_len += len(ln) + 1
            if buf:
                tail = "\n".join(buf).strip()
                if tail:
                    blocks.append(tail)
        else:
            blocks.append(cleaned)
    return blocks
