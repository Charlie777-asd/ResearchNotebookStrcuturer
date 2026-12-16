"""python-docx extractor preserving Heading styles, lists, tables, inline images, and order."""

from __future__ import annotations

import base64
import hashlib
import io
import re
import zipfile

from research_engine.document_text import clean_extraction
from research_engine.structuring.native_math import formula_text, read_office_math

MAX_DOCX_ENTRIES = 2048
MAX_DOCX_UNCOMPRESSED_BYTES = 64 * 1024 * 1024
MAX_DOCX_MEMBER_BYTES = 24 * 1024 * 1024


def _validate_docx_archive(file_bytes: bytes, filename: str) -> str | None:
    """Validate ZIP container safety before passing bytes to python-docx/lxml."""
    if not file_bytes or len(file_bytes) < 4:
        return f"DOCX file '{filename}' is empty or truncated."
    try:
        with zipfile.ZipFile(io.BytesIO(file_bytes), "r") as zf:
            infos = zf.infolist()
            if len(infos) > MAX_DOCX_ENTRIES:
                return f"DOCX archive '{filename}' exceeds maximum entry limit ({MAX_DOCX_ENTRIES})."
            total_uncompressed = 0
            has_document_xml = False
            for info in infos:
                name = info.filename or ""
                normalized = name.replace("\\", "/")
                parts = [p for p in normalized.split("/") if p]
                if normalized.startswith("/") or name.startswith("\\") or ".." in parts or "\x00" in name:
                    return f"Unsafe archive path detected in '{filename}'."
                if info.file_size > MAX_DOCX_MEMBER_BYTES:
                    return f"DOCX member '{name}' exceeds size limit ({MAX_DOCX_MEMBER_BYTES // (1024 * 1024)} MB)."
                total_uncompressed += max(0, int(info.file_size))
                if total_uncompressed > MAX_DOCX_UNCOMPRESSED_BYTES:
                    return f"DOCX archive '{filename}' exceeds uncompressed size limit ({MAX_DOCX_UNCOMPRESSED_BYTES // (1024 * 1024)} MB)."
                lower_name = normalized.lower()
                if lower_name.endswith("vbaproject.bin"):
                    return f"Macro-enabled Word content is not permitted ('{filename}')."
                if lower_name == "word/document.xml":
                    has_document_xml = True
                if lower_name.endswith(".xml") or lower_name.endswith(".rels"):
                    with zf.open(info, "r") as member:
                        head = member.read(min(int(info.file_size or 65536), 65536))
                    if b"<!ENTITY" in head.upper():
                        return f"Unsafe XML entity declaration detected in '{filename}'."
            if not has_document_xml:
                return f"DOCX package '{filename}' is missing word/document.xml."
    except (zipfile.BadZipFile, zipfile.LargeZipFile):
        return f"DOCX package is damaged: '{filename}' is not a valid ZIP archive."
    except Exception:
        return f"DOCX package is damaged: '{filename}' could not be inspected."
    return None

try:
    from docx import Document as DocxDocument
    from docx.oxml.ns import qn
    DOCX_OK = True
except ImportError:
    DOCX_OK = False


def extract_docx(file_bytes: bytes, filename: str = "document.docx") -> dict:
    """Extract DOCX paragraphs, style-based headings, lists, equations, figures, and tables in document order."""
    if not DOCX_OK:
        return {"ok": False, "error": "python-docx is not installed.", "elements": [], "warnings": []}

    archive_error = _validate_docx_archive(file_bytes, filename)
    if archive_error:
        return {"ok": False, "error": archive_error, "elements": [], "warnings": []}

    try:
        doc = DocxDocument(io.BytesIO(file_bytes))
    except Exception:
        return {
            "ok": False,
            "error": f"DOCX package is damaged: '{filename}' could not be parsed.",
            "elements": [],
            "warnings": [],
        }

    # Raster images keyed by relationship id, so image-only paragraphs can
    # become figure elements instead of being dropped as empty text.
    rId_to_image: dict[str, tuple[str, str]] = {}
    for rel in doc.part.rels.values():
        if "image" in (rel.reltype or ""):
            try:
                part = rel.target_part
                ctype = (part.content_type or "image/png").lower()
                if ctype in ("image/png", "image/jpeg", "image/jpg", "image/gif", "image/webp"):
                    blob = part.blob
                    uri = f"data:{ctype};base64," + base64.b64encode(blob).decode("ascii")
                    digest = hashlib.sha1(blob).hexdigest()[:16]
                    rId_to_image[rel.rId] = (uri, digest)
            except Exception:
                continue

    elements: list[dict] = []
    warnings: list[str] = []
    parts: list[str] = []
    table_count = 0
    image_count = len(getattr(doc, "inline_shapes", []))

    # Walk body children in exact document order cleanly
    para_map = {p._element: p for p in doc.paragraphs}
    table_map = {t._element: t for t in doc.tables}

    for body_idx, child in enumerate(doc.element.body):
        if child in para_map:
            p = para_map[child]
            # Check for native Office Math equations first
            omaths = p._p.xpath(".//*[local-name()='oMath']")
            if omaths and not (p.text or "").strip():
                eq_texts = []
                eq_trees = []
                for om in omaths:
                    tree = read_office_math(om)
                    if tree:
                        eq_trees.append(tree)
                        eq_texts.append(formula_text(tree))
                if eq_texts:
                    eq_str = " ".join(eq_texts)
                    elements.append({
                        "text": eq_str,
                        "filename": filename,
                        "page": 1,
                        "element_kind": "equation",
                        "formula": eq_trees[0] if len(eq_trees) == 1 else ["row", *eq_trees],
                        "source_body_index": body_idx,
                    })
                    parts.append(eq_str)
                    continue

            txt = (p.text or "").strip()
            if not txt:
                for blip in p._p.xpath(".//*[local-name()='blip']"):
                    img_info = rId_to_image.get(blip.get(qn("r:embed")) or "")
                    if img_info:
                        uri, digest = img_info
                        elements.append({
                            "text": "",
                            "filename": filename,
                            "page": 1,
                            "element_kind": "figure",
                            "image_data": uri,
                            "asset_hash": digest,
                            "source_body_index": body_idx,
                        })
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
                "source_body_index": body_idx,
            })
            parts.append(txt)

        elif child in table_map:
            t = table_map[child]
            rows = []
            rich_cells = []
            vmerge_anchors: dict[int, tuple[int, int]] = {}
            for r_idx, tr in enumerate(t._tbl.tr_lst):
                flat_row: list[str] = []
                cell_row: list[dict] = []
                col_idx = 0
                for tc in tr.tc_lst:
                    tcPr = tc.tcPr
                    cs = 1
                    vm_val = None
                    if tcPr is not None:
                        gs_el = tcPr.find(qn("w:gridSpan"))
                        if gs_el is not None:
                            try:
                                cs = max(1, int(gs_el.get(qn("w:val")) or 1))
                            except (TypeError, ValueError):
                                cs = 1
                        vm_el = tcPr.find(qn("w:vMerge"))
                        if vm_el is not None:
                            vm_val = vm_el.get(qn("w:val")) or "continue"
                    txt_cell = re.sub(
                        r"\s+",
                        " ",
                        " ".join("".join(t_el.text or "" for t_el in p_el.findall(f".//{qn('w:t')}")) for p_el in tc.findall(qn("w:p"))).strip(),
                    )
                    if vm_val == "continue" and col_idx in vmerge_anchors:
                        ar, ac_idx = vmerge_anchors[col_idx]
                        rich_cells[ar][ac_idx]["rowspan"] = rich_cells[ar][ac_idx].get("rowspan", 1) + 1
                        flat_row.extend([""] * cs)
                    else:
                        cell_dict: dict = {"text": txt_cell}
                        if cs > 1:
                            cell_dict["colspan"] = cs
                        if vm_val == "restart":
                            cell_dict["rowspan"] = 1
                            vmerge_anchors[col_idx] = (r_idx, len(cell_row))
                        else:
                            vmerge_anchors.pop(col_idx, None)
                        cell_row.append(cell_dict)
                        flat_row.extend([txt_cell] + ([""] * (cs - 1)))
                    col_idx += cs
                rows.append(flat_row)
                rich_cells.append(cell_row)
            if any(any(v for v in r) for r in rows):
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
                    "table_cells": rich_cells,
                    "source_body_index": body_idx,
                })
                parts.append(md_table)

    if image_count > 0:
        warnings.append(
            f"{image_count} embedded DOCX image(s) detected in '{filename}'. "
            "Use Direct Document Import to preserve raster images inline in the editor."
        )

    merged = "\n\n".join(parts).strip()
    if not merged and not elements:
        return {
            "ok": False,
            "error": f"No text content found inside DOCX '{filename}'.",
            "elements": [],
            "warnings": warnings,
        }

    return clean_extraction({
        "ok": True,
        "filename": filename,
        "text": merged,
        "pages": 1,
        "pages_list": [{"page": 1, "text": merged}],
        "elements": elements,
        "table_count": table_count,
        "image_count": image_count,
        "warnings": warnings,
    })
