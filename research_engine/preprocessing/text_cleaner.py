"""Verbatim-safe text normalization utilities for RLE."""

from __future__ import annotations

import re


def normalize_text_preserve_content(text: str) -> str:
    """Normalize CRLF/NBSP whitespace without modifying words, numbers, or citations."""
    if not text:
        return ""
    out = text.replace("\r\n", "\n").replace("\r", "\n").replace("\u00a0", " ")
    out = re.sub(r"[ \t]+\n", "\n", out)
    return out.strip()
