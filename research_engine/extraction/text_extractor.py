"""Plain text, Markdown, CSV, HTML, and RTF extractor using charset-normalizer & BeautifulSoup4."""

from __future__ import annotations

import csv
import io
import re

from bs4 import BeautifulSoup

from research_engine.document_text import clean_extraction
from research_engine.intelligence.heading_detector import detect_heading

try:
    from charset_normalizer import from_bytes
    CHARSET_OK = True
except ImportError:
    CHARSET_OK = False

_UTF8_MULTIBYTE_RE = re.compile(
    b"[\xC2-\xDF][\x80-\xBF]|[\xE0-\xEF][\x80-\xBF]{2}|[\xF0-\xF4][\x80-\xBF]{3}"
)


def decode_bytes_clean(raw: bytes) -> str:
    """Decode uploaded bytes accurately without corrupting UTF-8/Latin symbols."""
    if not raw:
        return ""
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        pass
    # Mixed UTF-8 streams with isolated invalid bytes (e.g. \x81) keep valid
    # multi-byte symbols intact and surface invalid bytes as surrogates so
    # clean_extraction() replaces them with U+FFFD and logs text_repairs.
    if _UTF8_MULTIBYTE_RE.search(raw):
        return raw.decode("utf-8", errors="surrogateescape")
    if CHARSET_OK:
        match = from_bytes(raw).best()
        if match is not None:
            return str(match)
    for enc in ("cp1252", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="surrogateescape")


def _strip_rtf(raw_rtf: str) -> str:
    text = raw_rtf
    text = re.sub(r"^\s*\{\\rtf\d*", "", text, count=1)

    def _unicode_sub(m: "re.Match[str]") -> str:
        code = int(m.group(1))
        if code < 0:
            code += 65536
        return chr(code)

    text = re.sub(r"\\u(-?\d+)\s?[^\\\s{}]", _unicode_sub, text)
    text = re.sub(r"\\'([0-9a-fA-F]{2})", lambda m: chr(int(m.group(1), 16)), text)
    text = re.sub(r"\\par[d]?\s?", "\n", text)
    text = re.sub(r"\\line\s?", "\n", text)
    text = re.sub(r"\{\\(?:fonttbl|colortbl|stylesheet|info|pict)[\s\S]*?\}", "", text)
    text = re.sub(r"\\[a-zA-Z]+-?\d*\s?", "", text)
    text = re.sub(r"[{}]", "", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def _extract_html_elements(soup: BeautifulSoup, filename: str) -> tuple[str, list[dict]]:
    elements: list[dict] = []
    parts: list[str] = []
    block_tags = ("h1", "h2", "h3", "h4", "h5", "h6", "p", "li", "blockquote", "pre", "table")
    for el in soup.find_all(block_tags):
        if el.find_parent(block_tags):
            continue
        if el.name == "table":
            rows = []
            for tr in el.find_all("tr"):
                cells = [re.sub(r"\s+", " ", c.get_text(" ", strip=True)) for c in tr.find_all(["th", "td"])]
                if cells:
                    rows.append(cells)
            if rows:
                header = rows[0]
                md = ["| " + " | ".join(header) + " |", "| " + " | ".join("---" for _ in header) + " |"]
                for r in rows[1:]:
                    padded = (r + [""] * len(header))[: len(header)]
                    md.append("| " + " | ".join(padded) + " |")
                txt = "\n".join(md)
                elements.append({
                    "text": txt,
                    "filename": filename,
                    "page": 1,
                    "element_kind": "table",
                    "rows": rows,
                    "table_cells": [[{"text": c} for c in r] for r in rows],
                })
                parts.append(txt)
            continue
        txt = el.get_text(" ", strip=True)
        if not txt:
            continue
        is_heading = el.name.startswith("h")
        elements.append({
            "text": txt,
            "filename": filename,
            "page": 1,
            "element_kind": "heading" if is_heading else ("list_item" if el.name == "li" else "text"),
            "style_heading_hint": is_heading,
            "verified_heading": is_heading,
            "heading_level": int(el.name[1]) if is_heading else None,
        })
        parts.append(txt)
    if not parts:
        lines = [ln.strip() for ln in soup.get_text("\n").splitlines() if ln.strip()]
        text = "\n\n".join(lines)
        if text:
            elements.append({"text": text, "filename": filename, "page": 1, "element_kind": "text"})
        return text, elements
    return "\n\n".join(parts), elements


def _extract_markdown_elements(raw_text: str, filename: str) -> list[dict]:
    elements: list[dict] = []
    for chunk in re.split(r"\n\s*\n+", raw_text.replace("\r\n", "\n")):
        blk = chunk.strip()
        if not blk:
            continue
        lines = blk.splitlines()
        hm = re.match(r"^(#{1,6})\s+(.+)$", lines[0].strip())
        if hm:
            elements.append({
                "text": lines[0].strip(),
                "filename": filename,
                "page": 1,
                "element_kind": "heading",
                "style_heading_hint": True,
                "verified_heading": True,
                "heading_level": len(hm.group(1)),
            })
            rest = "\n".join(lines[1:]).strip()
            if rest:
                elements.append({"text": rest, "filename": filename, "page": 1, "element_kind": "text"})
        else:
            elements.append({"text": blk, "filename": filename, "page": 1, "element_kind": "text"})
    return elements


def extract_text_format(file_bytes: bytes, filename: str = "notes.txt") -> dict:
    """Extract readable text from TXT, MD, CSV, HTML, or RTF safely."""
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else "txt"
    decoded = decode_bytes_clean(file_bytes)
    warnings: list[str] = []
    elements: list[dict] = []

    if ext in ("html", "htm"):
        soup = BeautifulSoup(decoded, "html.parser")
        for bad in soup(["script", "style", "iframe"]):
            bad.decompose()
        text, elements = _extract_html_elements(soup, filename)
    elif ext == "rtf":
        text = _strip_rtf(decoded)
        warnings.append("RTF control codes stripped into plain research text paragraphs.")
        if text:
            elements = [{"text": text, "filename": filename, "page": 1, "element_kind": "text"}]
    elif ext == "csv":
        try:
            rows = list(csv.reader(io.StringIO(decoded), strict=True))
        except csv.Error:
            return {"ok": False, "error": "Malformed CSV input.", "elements": [], "warnings": warnings}
        text = decoded.strip()
        non_empty = [r for r in rows if any(str(c).strip() for c in r)]
        if non_empty:
            elements = [{
                "text": text,
                "filename": filename,
                "page": 1,
                "element_kind": "table",
                "rows": non_empty,
                "table_cells": [[{"text": str(c)} for c in r] for r in non_empty],
            }]
    elif ext == "md":
        text = decoded.strip()
        elements = _extract_markdown_elements(text, filename)
    else:
        text = decoded.strip()
        if text:
            for chunk in re.split(r"\n\s*\n+", text.replace("\r\n", "\n")):
                part = chunk.strip()
                if not part:
                    continue
                _, is_hd_only, _ = detect_heading(part)
                elements.append({
                    "text": part,
                    "filename": filename,
                    "page": 1,
                    "element_kind": "heading" if is_hd_only else "text",
                    "verified_heading": is_hd_only,
                })

    if not text.strip():
        return {"ok": False, "error": f"'{filename}' contains no readable text.", "elements": [], "warnings": warnings}

    res = {
        "ok": True,
        "filename": filename,
        "text": text,
        "pages": 1,
        "pages_list": [{"page": 1, "text": text}],
        "elements": elements or [{"text": text, "filename": filename, "page": 1, "element_kind": "text"}],
        "warnings": warnings,
    }
    return clean_extraction(res)
