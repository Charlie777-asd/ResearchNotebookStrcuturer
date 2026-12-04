"""PyMuPDF-powered PDF extractor preserving blocks, font typography, coords, tables, and image metadata."""

from __future__ import annotations

import re
import statistics

try:
    import fitz
    PDF_OK = True
except ImportError:
    PDF_OK = False

from research_engine.extraction.ocr_extractor import is_tesseract_available, ocr_pdf_page


def extract_pdf(file_bytes: bytes, filename: str = "document.pdf") -> dict:
    """
    Extract rich page-aware blocks, detected tables, embedded image metadata,
    typography hints (font size / bold flags / page bbox), and scanned-page warnings.
    """
    if not PDF_OK:
        return {"ok": False, "error": "PyMuPDF (fitz) is not installed.", "elements": [], "warnings": []}

    elements: list[dict] = []
    warnings: list[str] = []
    pages_list: list[dict] = []
    font_sizes: list[float] = []

    try:
        doc = fitz.open(stream=file_bytes, filetype="pdf")
    except Exception:
        return {
            "ok": False,
            "error": f"Unable to parse PDF '{filename}'. The file may be corrupted or encrypted.",
            "elements": [],
            "warnings": [],
        }

    try:
        if getattr(doc, "is_encrypted", False):
            return {
                "ok": False,
                "error": f"PDF '{filename}' is password-protected or encrypted.",
                "elements": [],
                "warnings": [],
            }

        raw_blocks: list[dict] = []
        image_count = 0
        table_count = 0
        scanned_pages = 0

        for page_idx, page in enumerate(doc, start=1):
            p_dict = page.get_text("dict") or {}
            page_text_parts: list[str] = []

            for b in p_dict.get("blocks", []):
                if b.get("type") == 0:
                    lines_text: list[str] = []
                    block_sizes: list[float] = []
                    bold_chars = 0
                    total_chars = 0
                    for ln in b.get("lines", []):
                        spans_txt: list[str] = []
                        for sp in ln.get("spans", []):
                            stxt = sp.get("text", "")
                            if not stxt:
                                continue
                            spans_txt.append(stxt)
                            sz = float(sp.get("size") or 11.0)
                            block_sizes.append(sz)
                            font_sizes.append(sz)
                            total_chars += len(stxt.strip())
                            flags = int(sp.get("flags") or 0)
                            fname = str(sp.get("font") or "").lower()
                            if (flags & 16) or "bold" in fname or "black" in fname:
                                bold_chars += len(stxt.strip())
                        joined_ln = "".join(spans_txt).strip()
                        if joined_ln:
                            lines_text.append(joined_ln)

                    para_txt = "\n".join(lines_text).strip()
                    if para_txt:
                        page_text_parts.append(para_txt)
                        avg_size = statistics.mean(block_sizes) if block_sizes else 11.0
                        is_bold = (bold_chars / max(1, total_chars)) >= 0.65
                        bbox = b.get("bbox")
                        raw_blocks.append({
                            "text": para_txt,
                            "filename": filename,
                            "page": page_idx,
                            "avg_font_size": round(avg_size, 2),
                            "is_bold": is_bold,
                            "bbox": [round(float(v), 1) for v in bbox] if bbox else None,
                            "element_kind": "text",
                        })

            # Extract PDF tables when supported by PyMuPDF >= 1.23
            if hasattr(page, "find_tables"):
                try:
                    found_tabs = page.find_tables()
                    for tab in getattr(found_tabs, "tables", []):
                        rows = tab.extract() or []
                        non_empty_rows = [
                            [re.sub(r"\s+", " ", str(c or "").strip()) for c in r]
                            for r in rows
                            if any(str(c or "").strip() for c in r)
                        ]
                        if len(non_empty_rows) >= 2:
                            table_count += 1
                            md_lines = [
                                "| " + " | ".join(non_empty_rows[0]) + " |",
                                "| " + " | ".join("---" for _ in non_empty_rows[0]) + " |",
                            ]
                            for r in non_empty_rows[1:]:
                                padded = (r + [""] * len(non_empty_rows[0]))[: len(non_empty_rows[0])]
                                md_lines.append("| " + " | ".join(padded) + " |")
                            md_table = "\n".join(md_lines)
                            raw_blocks.append({
                                "text": md_table,
                                "filename": filename,
                                "page": page_idx,
                                "avg_font_size": 10.0,
                                "is_bold": False,
                                "bbox": [round(float(v), 1) for v in tab.bbox] if getattr(tab, "bbox", None) else None,
                                "element_kind": "table",
                                "rows": non_empty_rows,
                            })
                            page_text_parts.append(md_table)
                except Exception:
                    pass

            # Count / inspect images
            imgs = page.get_images(full=True) or []
            if imgs:
                image_count += len(imgs)

            # OCR fallback check if page has no text layer
            merged_page_text = "\n\n".join(page_text_parts).strip()
            if not merged_page_text and imgs:
                scanned_pages += 1
                ocr_txt, ocr_warn = ocr_pdf_page(page)
                if ocr_txt:
                    merged_page_text = ocr_txt
                    raw_blocks.append({
                        "text": ocr_txt,
                        "filename": filename,
                        "page": page_idx,
                        "avg_font_size": 11.0,
                        "is_bold": False,
                        "bbox": None,
                        "element_kind": "ocr_text",
                    })
                if ocr_warn and ocr_warn not in warnings:
                    warnings.append(ocr_warn)

            if merged_page_text:
                pages_list.append({"page": page_idx, "text": merged_page_text})

        body_median_font = statistics.median(font_sizes) if font_sizes else 11.0
        for blk in raw_blocks:
            if blk["element_kind"] == "text":
                sz = blk["avg_font_size"]
                if sz >= body_median_font * 1.18 or (blk["is_bold"] and len(blk["text"]) <= 90 and "\n" not in blk["text"]):
                    blk["style_heading_hint"] = True
            elements.append(blk)

        if image_count > 0:
            warnings.append(
                f"{image_count} embedded figure/image(s) detected in '{filename}' "
                "(captions are preserved; PDF vector/bitmap crops are not rasterized inline during structured note assembly)."
            )
        if scanned_pages > 0 and not is_tesseract_available():
            warnings.append(
                f"{scanned_pages} page(s) appear image-only without an embedded text layer; "
                "Tesseract OCR is not installed in this environment."
            )
        if not pages_list:
            return {
                "ok": False,
                "error": f"No extractable text layer found in '{filename}' (scanned or image-only PDF).",
                "elements": [],
                "warnings": warnings,
            }

        return {
            "ok": True,
            "filename": filename,
            "text": "\n\n".join(p["text"] for p in pages_list),
            "pages": len(pages_list),
            "pages_list": pages_list,
            "elements": elements,
            "table_count": table_count,
            "image_count": image_count,
            "body_font_size": round(body_median_font, 2),
            "warnings": warnings,
        }
    finally:
        doc.close()
