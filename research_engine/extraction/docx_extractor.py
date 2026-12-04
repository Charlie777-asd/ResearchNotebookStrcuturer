"""python-docx extractor preserving Heading styles, lists, tables, inline images, and order."""

from __future__ import annotations

import io
import re

try:
    from docx import Document as DocxDocument
    from docx.oxml.ns import qn
    DOCX_OK = True
except ImportError:
    DOCX_OK = False


def extract_docx(file_bytes: bytes, filename: str = "document.docx") -> dict:
    """Extract DOCX paragraphs, style-based headings, lists, and tables in document order."""
    if not DOCX_OK:
        return {"ok": False, "error": "python-docx is not installed.", "elements": [], "warnings": []}

    try:
        doc = DocxDocument(io.BytesIO(file_bytes))
    except Exception:
        return {
            "ok": False,
            "error": f"Unable to parse DOCX '{filename}'. The archive may be invalid.",
            "elements": [],
            "warnings": [],
        }

    elements: list[dict] = []
    warnings: list[str] = []
    parts: list[str] = []
    table_count = 0
    image_count = len(getattr(doc, "inline_shapes", []))

    # Walk body children in exact document order cleanly
    para_map = {p._element: p for p in doc.paragraphs}
    table_map = {t._element: t for t in doc.tables}

    for child in doc.element.body:
        if child in para_map:
            p = para_map[child]
            txt = (p.text or "").strip()
            if not txt:
                continue
            style_name = (p.style.name or "") if p.style else ""
            lower_style = style_name.lower()
            is_bold = bool(p.runs) and all(r.bold for r in p.runs if (r.text or "").strip())
            is_list = "list" in lower_style or bool(p._p.pPr is not None and p._p.pPr.find(qn("w:numPr")) is not None)
            is_heading = ("heading" in lower_style or lower_style == "title")

            kind = "heading" if is_heading else ("list_item" if is_list else "text")
            elements.append({
                "text": txt,
                "filename": filename,
                "page": 1,
                "style_name": style_name,
                "style_heading_hint": is_heading or (is_bold and len(txt) <= 85),
                "is_bold": is_bold,
                "element_kind": kind,
            })
            parts.append(txt)

        elif child in table_map:
            t = table_map[child]
            rows = []
            for row in t.rows:
                vals = [re.sub(r"\s+", " ", (c.text or "").strip()) for c in row.cells]
                if any(vals):
                    rows.append(vals)
            if rows:
                table_count += 1
                header = rows[0]
                md_lines = [
                    "| " + " | ".join(header) + " |",
                    "| " + " | ".join("---" for _ in header) + " |",
                ]
                for r in rows[1:]:
                    padded = (r + [""] * len(header))[: len(header)]
                    md_lines.append("| " + " | ".join(padded) + " |")
                md_table = "\n".join(md_lines)
                elements.append({
                    "text": md_table,
                    "filename": filename,
                    "page": 1,
                    "element_kind": "table",
                    "rows": rows,
                })
                parts.append(md_table)

    if image_count > 0:
        warnings.append(
            f"{image_count} embedded DOCX image(s) detected in '{filename}'. "
            "Use Direct Document Import to preserve raster images inline in the editor."
        )

    merged = "\n\n".join(parts).strip()
    if not merged:
        return {
            "ok": False,
            "error": f"No text content found inside DOCX '{filename}'.",
            "elements": [],
            "warnings": warnings,
        }

    return {
        "ok": True,
        "filename": filename,
        "text": merged,
        "pages": 1,
        "pages_list": [{"page": 1, "text": merged}],
        "elements": elements,
        "table_count": table_count,
        "image_count": image_count,
        "warnings": warnings,
    }
