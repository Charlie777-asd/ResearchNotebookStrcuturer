"""Plain text, Markdown, CSV, HTML, and RTF extractor using charset-normalizer & BeautifulSoup4."""

from __future__ import annotations

import re

from bs4 import BeautifulSoup

try:
    from charset_normalizer import from_bytes
    CHARSET_OK = True
except ImportError:
    CHARSET_OK = False


def decode_bytes_clean(raw: bytes) -> str:
    """Decode uploaded bytes accurately without corrupting UTF-8/Latin symbols."""
    if CHARSET_OK:
        match = from_bytes(raw).best()
        if match is not None:
            return str(match)
    for enc in ("utf-8-sig", "utf-8", "cp1252", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def _strip_rtf(raw_rtf: str) -> str:
    text = re.sub(r"\\par[d]?\s?", "\n", raw_rtf)
    text = re.sub(r"\\line\s?", "\n", text)
    text = re.sub(r"\{\\(?:fonttbl|colortbl|stylesheet|info|pict)[\s\S]*?\}", "", text)
    text = re.sub(r"\\[a-zA-Z]+-?\d*\s?", "", text)
    text = re.sub(r"[{}]", "", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def extract_text_format(file_bytes: bytes, filename: str = "notes.txt") -> dict:
    """Extract readable text from TXT, MD, CSV, HTML, or RTF safely."""
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else "txt"
    decoded = decode_bytes_clean(file_bytes)
    warnings: list[str] = []

    if ext in ("html", "htm"):
        soup = BeautifulSoup(decoded, "html.parser")
        for bad in soup(["script", "style", "iframe"]):
            bad.decompose()
        lines = [ln.strip() for ln in soup.get_text("\n").splitlines() if ln.strip()]
        text = "\n\n".join(lines)
    elif ext == "rtf":
        text = _strip_rtf(decoded)
        warnings.append("RTF control codes stripped into plain research text paragraphs.")
    else:
        text = decoded.strip()

    if not text.strip():
        return {"ok": False, "error": f"'{filename}' contains no readable text.", "elements": [], "warnings": warnings}

    return {
        "ok": True,
        "filename": filename,
        "text": text,
        "pages": 1,
        "pages_list": [{"page": 1, "text": text}],
        "elements": [{"text": text, "filename": filename, "page": 1, "element_kind": "text"}],
        "warnings": warnings,
    }
