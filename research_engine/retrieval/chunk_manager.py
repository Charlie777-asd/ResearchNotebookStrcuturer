"""Structured ContentBlock builder assigning stable block IDs, types, headings, and source metadata."""

from __future__ import annotations

import hashlib
import re

from research_engine.extraction.table_image_extractor import classify_element_type
from research_engine.intelligence.heading_detector import detect_heading
from research_engine.preprocessing.paragraph_segmenter import segment_paragraphs


def _make_doc_id(filename: str) -> str:
    digest = hashlib.sha1((filename or "notes").encode("utf-8")).hexdigest()[:8]
    return f"doc_{digest}"


def build_source_blocks(sources: list[dict] | None = None, raw_text: str = "") -> list[dict]:
    """
    Create structured RLE ContentBlocks with stable IDs, source metadata,
    content_type recognition, heading context, and source_location strings.
    """
    blocks: list[dict] = []

    def append_block(
        para: str,
        filename: str,
        page: int,
        active_heading: str,
        extra_meta: dict | None = None,
    ) -> str:
        meta = extra_meta or {}
        style_hint = bool(meta.get("style_heading_hint", False))
        heading_here, is_heading_only, heading_sig = detect_heading(para, style_hint=style_hint)
        effective_heading = heading_here or active_heading
        content_type = classify_element_type(para, existing_kind=str(meta.get("element_kind") or "paragraph"))
        pos = len(blocks)
        doc_id = _make_doc_id(filename)
        bbox = meta.get("bbox")
        loc = f"{filename} · p.{page} · block {pos + 1}"

        blocks.append({
            "id": f"B{pos + 1}",
            "doc_id": doc_id,
            "filename": filename,
            "position": pos,
            "page": page,
            "content_type": content_type,
            "text": para,
            "detected_heading": effective_heading,
            "heading_signal": heading_sig,
            "is_heading_only": is_heading_only,
            "assigned_section": "",
            "candidate_sections": [],
            "classification_score": 0.0,
            "confidence": 0,
            "status": "pending",
            "word_count": len(re.findall(r"\w+", para)),
            "char_count": len(para),
            "source_location": loc,
            "metadata": {
                "style_name": meta.get("style_name", ""),
                "is_bold": bool(meta.get("is_bold", False)),
                "avg_font_size": meta.get("avg_font_size"),
                "bbox": bbox,
                "style_heading_hint": style_hint,
            },
        })
        return effective_heading

    if sources:
        for src in sources:
            filename = str(src.get("filename") or "Uploaded Document")
            active_heading = ""
            elements = src.get("elements")
            page_entries = src.get("pages_list")

            if isinstance(elements, list) and elements and src.get("use_elements"):
                for el in elements:
                    p_num = int(el.get("page") or 1)
                    raw_el_txt = str(el.get("text") or "")
                    if el.get("element_kind") == "table":
                        active_heading = append_block(raw_el_txt, filename, p_num, active_heading, el)
                    else:
                        for para in segment_paragraphs(raw_el_txt):
                            active_heading = append_block(para, filename, p_num, active_heading, el)
            elif isinstance(page_entries, list) and page_entries:
                for p_entry in page_entries:
                    p_num = int(p_entry.get("page") or 1)
                    p_text = str(p_entry.get("text") or "")
                    for para in segment_paragraphs(p_text):
                        active_heading = append_block(para, filename, p_num, active_heading)
            else:
                full_src_text = str(src.get("text") or "")
                for para in segment_paragraphs(full_src_text):
                    active_heading = append_block(para, filename, 1, active_heading)
    elif raw_text and raw_text.strip():
        source_pattern = re.compile(
            r"===\s*SOURCE\s+\d+:\s*([^(\n=]+?)(?:\s*\([^)]*\))?\s*===\s*\n([\s\S]*?)(?====\s*END SOURCE|\Z)",
            re.MULTILINE,
        )
        matches = list(source_pattern.finditer(raw_text))
        if matches:
            for m in matches:
                filename = m.group(1).strip()
                body = m.group(2).strip()
                active_heading = ""
                for para in segment_paragraphs(body):
                    active_heading = append_block(para, filename, 1, active_heading)
        else:
            active_heading = ""
            for para in segment_paragraphs(raw_text):
                active_heading = append_block(para, "Pasted Notes", 1, active_heading)

    return blocks
