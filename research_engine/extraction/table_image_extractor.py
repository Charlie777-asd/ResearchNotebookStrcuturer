"""Specialized detector for figure captions, table captions, equations, and code snippets."""

from __future__ import annotations

import csv
import io
import re

PUBLICATION_KINDS = {"page_header", "page_footer", "publication_metadata", "document_title"}
CAPTION_FIG_RE = re.compile(r"^\s*(?:Fig(?:ure)?\.?\s*\d+\s*(?:[.\:\-—]|(?=\n|$))|Figure\s+\d+\s*[.\:\-—])", re.IGNORECASE)
CAPTION_TBL_RE = re.compile(r"^\s*(?:Table|Tab\.?)\s*\d+[a-z]?(?:[.\:\-—]|[ \t]*(?:\n|$))", re.IGNORECASE)
EQUATION_RE = re.compile(
    r"""(?:\$\$[^\$\$]+\$\$|\\begin\{equation\}|\\b(?:min|max|arg\s*min|arg\s*max)\b.*[=<>]|"""
    r"^[A-Za-z_][A-Za-z0-9_()]*\s*=\s*[^=\n]{3,}(?:\([0-9]+\)|\[[^\]]+\])?$)",
    re.MULTILINE,
)

# Enhanced table detection patterns
_PIPE_TABLE = re.compile(r"^\s*\|[^\n]+\|[ \t]*\n(?:\s*\|[^\n]+\|[ \t]*)+\n", re.MULTILINE)
_MARKDOWN_TABLE = re.compile(r"(?m)^\s*\|[^\n]+\|[ \t]*\n[ \t]*\|(?:[ \t]*:?-{3,}:?[ \t]*\|)+[ \t]*\n(?:[ \t]*\|[^\n]+\|[ \t]*(?:\n|$))+")
_ALIGNED_TABLE = re.compile(r"^\s*\|[^|]+\|", re.MULTILINE)


def classify_element_type(text: str, existing_kind: str = "paragraph") -> str:
    """Infer rich semantic content_type (`table`, `figure_caption`, `table_caption`, `equation`, `code`, `list`, `references`, `paragraph`).

    Args:
        text: The text content to classify.
        existing_kind: The existing content kind hint.

    Returns:
        The inferred content_type string.
    """
    t = (text or "").strip()
    if existing_kind in (
        "figure", "heading", "list_item", "table",
        "document_title", "document_front", "publication_metadata",
        "page_header", "page_footer", "figure_caption", "table_caption",
        "equation", "algorithm", "ocr_text", "list", "code", "reference", "references",
    ):
        return existing_kind
    if not t:
        return "paragraph"
    lines = [ln.strip() for ln in t.splitlines() if ln.strip()]
    # Bibliographic references must never be mistaken for comma-delimited tables.
    if re.match(r"^\[?\d+\]?[.]?\s+[A-Z]", t) and re.search(r"\b(?:19|20)\d{2}\b", t):
        return "references"
    ref_like = sum(
        1 for ln in lines
        if re.match(r"^\[?\d+\]?[.]?\s+[A-Z]", ln) and re.search(r"\b(?:19|20)\d{2}\b", ln)
    )
    if lines and ref_like >= max(1, len(lines) // 2):
        return "references"
    pipe_lines = [ln for ln in lines if ln.startswith("|") and ln.count("|") >= 2]
    # Enhanced pipe-table detection: any block with >=2 pipe-delimited lines is a table
    if len(pipe_lines) >= 2:
        return "table"
    # Markdown table with --- separator
    if _MARKDOWN_TABLE.match(t):
        return "table"
    # Aligned pipe table without --- separator
    if _ALIGNED_TABLE.search(t):
        return "table"
    if "|" in t and "---" in t and "\n" in t:
        return "table"
    # Pipe-delimited rows without a leading bar or --- separator
    if _looks_like_pipe_table(t):
        return "table"
    # CSV/TSV with a uniform, non-prose cell layout
    if _looks_like_delimited_table(t):
        return "table"
    if _has_table_structure(t):
        return "table"
    if CAPTION_FIG_RE.match(t):
        return "figure_caption"
    if CAPTION_TBL_RE.match(t):
        return "table_caption"
    if t.startswith("```") or (existing_kind == "code"):
        return "code"
    lines = [ln.strip() for ln in t.splitlines() if ln.strip()]
    if lines and sum(1 for ln in lines if re.match(r"^(?:[-*•]|\d+[.\)])\s+", ln)) >= max(2, len(lines) * 0.7):
        if any(re.match(r"^\\d+\]", ln) or re.search(r"\b(?:19|20)\d{2}\b", ln) for ln in lines[:2]):
            if sum(1 for ln in lines if re.match(r"^(?:\\d+\]|\d+\.\s+[A-Z]).*(?:19|20)\d{2}", ln)) >= max(1, len(lines) * 0.5):
                return "references"
        return "list"
    if len(lines) <= 3 and EQUATION_RE.search(t) and ("=" in t or "$$" in t):
        return "equation"
    return existing_kind or "paragraph"

def _looks_like_pipe_table(text: str) -> bool:
    """Detect `cell | cell` rows even when they do not start with a pipe."""
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    if len(lines) < 2:
        return False
    body = lines
    # An optional caption line may precede the rows.
    if "|" not in body[0] and len(body) > 2:
        body = body[1:]
    counts = [ln.count("|") for ln in body]
    if not counts or counts[0] < 1 or len(set(counts)) != 1:
        return False
    return len(body) >= 2 and all(count >= 1 for count in counts)


def _looks_like_delimited_table(text: str) -> bool:
    """Detect strict CSV/TSV tables without mistaking running prose for cells."""
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    if len(lines) < 2:
        return False
    for delimiter in ("\t", ","):
        if not any(delimiter in line for line in lines):
            continue
        try:
            rows = [
                [cell.strip() for cell in row]
                for row in csv.reader(io.StringIO("\n".join(lines)), delimiter=delimiter)
            ]
        except csv.Error:
            rows = [[cell.strip() for cell in line.split(delimiter)] for line in lines]
        if len(rows) < 2:
            continue
        counts = [len(row) for row in rows]
        if counts[0] < 2 or len(set(counts)) != 1:
            continue
        if any(not any(cells) for cells in rows):
            continue
        prose_cells = sum(1 for cells in rows for cell in cells if len(cell.split()) >= 6)
        if prose_cells > len(rows):
            continue
        if delimiter == ",":
            tight_csv = any(re.search(r",[^\s]", ln) for ln in lines)
            has_sentence_punct = any(re.search(r"[.?!](?:\s|$)", ln) for ln in lines)
            if not tight_csv and (has_sentence_punct or len(rows) < 3 or prose_cells > 0):
                continue
        return True
    return False


def _is_uniform_columns(text: str) -> bool:
    """Check if CSV/TSV text has uniform column count across rows."""
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    if len(lines) < 2:
        return False
    if "," in text:
        col_counts = [len(ln.split(",")) for ln in lines]
        return len(set(col_counts)) == 1 and col_counts[0] >= 2
    if "\t" in text:
        col_counts = [len(ln.split("\t")) for ln in lines]
        return len(set(col_counts)) == 1 and col_counts[0] >= 2
    return False


def _has_table_structure(text: str) -> bool:
    """Check strict pipe or multi-line TSV table structure (never plain comma prose)."""
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    if len(lines) < 2:
        return False
    if any(ln.startswith("|") for ln in lines):
        return True
    if "\t" in text:
        tab_lines = [ln for ln in lines if "\t" in ln]
        if len(tab_lines) >= 2:
            return True
    return False
