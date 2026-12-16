"""Structured ContentBlock builder assigning stable block IDs, types, headings, and source metadata."""



from __future__ import annotations



import hashlib
import json

import re



from research_engine.extraction.table_image_extractor import classify_element_type

from research_engine.intelligence.heading_detector import detect_heading

from research_engine.intelligence.research_evidence import review_excerpts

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
    source_index = 1
    source_positions: dict[tuple[int, str], int] = {}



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

        # A heading applies to the current block.

        effective_heading = heading_here or active_heading

        content_type = classify_element_type(para, existing_kind=str(meta.get("element_kind") or "paragraph"))

        pos = len(blocks)

        doc_id = _make_doc_id(f"{source_index}:{filename}")
        document_key = (source_index, filename)
        source_position = source_positions.get(document_key, 0) + 1
        source_positions[document_key] = source_position
        asset = meta.get("asset_hash") or meta.get("image_data") or meta.get("src") or ""
        asset_id = hashlib.sha256(str(asset).encode("utf-8")).hexdigest() if asset else ""
        origin = [filename, page, source_position, content_type, para, asset_id]
        source_identity = hashlib.sha256(json.dumps(origin, ensure_ascii=False).encode("utf-8")).hexdigest()

        bbox = meta.get("bbox")

        loc = f"{filename} · p.{page} · block {source_position}"

        meta_out = {
            "style_name": meta.get("style_name", ""),
            "is_bold": bool(meta.get("is_bold", False)),
            "avg_font_size": meta.get("avg_font_size"),
            "bbox": bbox,
            "style_heading_hint": style_hint,
            "docx_layout": bool(meta.get("style_name") or meta.get("style_heading_hint") or meta.get("source_body_index") is not None),
        }
        for mkey in (
            "pdf_layout", "text_repairs", "table_cells", "source_rects", "asset_hash",
            "source_body_index", "formula", "reconstruction", "source_fragments",
            "source_links", "inline_marks", "discretionary_hyphens", "source_lines",
            "source_parent_id", "source_text_range", "readiness_issue", "duplicate_of",
            "related_block_ids", "docx_layout",
        ):
            if meta.get(mkey) is not None:
                meta_out[mkey] = meta[mkey]

        blk_entry = {

            "id": f"B{pos + 1}",

            "doc_id": doc_id,
            "source_identity": source_identity,
            "source_position": source_position,
            "source_index": source_index,

            "filename": filename,

            "position": pos,

            "page": page,

            "content_type": content_type,

            "text": para,

            "detected_heading": effective_heading,

            "heading_signal": heading_sig,

            "is_heading_only": is_heading_only or content_type == "heading",

            "assigned_section": "",

            "candidate_sections": [],

            "classification_score": 0.0,

            "confidence": 0,

            "status": "pending",

            "word_count": len(re.findall(r"\w+", para)),

            "char_count": len(para),

            # Figure blocks carry their raster payload through to the editor.

            "image_data": meta.get("image_data") or meta.get("src") or "",

            "source_location": loc,

            "metadata": meta_out,

        }
        for bkey in (
            "heading_level", "section_role", "source_heading_role", "verified_heading",
            "caption_text", "review_reason", "source_only", "formula",
        ):
            if meta.get(bkey) is not None:
                blk_entry[bkey] = meta[bkey]
        if meta.get("rows") and not blk_entry.get("table_cells"):
            blk_entry["table_cells"] = meta["rows"]
        elif meta.get("table_cells") and not blk_entry.get("table_cells"):
            blk_entry["table_cells"] = [
                [c.get("text", "") if isinstance(c, dict) else str(c) for c in row]
                for row in meta["table_cells"] if isinstance(row, list)
            ]

        blocks.append(blk_entry)

                # Only heading-only lines open a section that propagates to following
        # paragraphs. Inline "Heading: content" labels apply to the current block
        # only, preventing a stray label from hijacking later paragraphs.
        if not is_heading_only:
            return active_heading
        return effective_heading



    if sources:

        for ordinal, src in enumerate(sources, 1):
            source_index = int(src.get("source_index") or ordinal)

            filename = str(src.get("filename") or "Uploaded Document")

            active_heading = ""

            elements = src.get("elements")

            page_entries = src.get("pages_list")



            if isinstance(elements, list) and elements and src.get("use_elements"):

                for el in elements:

                    p_num = int(el.get("page") or 1)

                    raw_el_txt = str(el.get("text") or "")

                    if el.get("element_kind") in (
                        "table", "equation", "algorithm", "code", "heading",
                        "document_title", "document_front", "publication_metadata",
                        "page_header", "page_footer", "figure_caption", "table_caption",
                    ) or el.get("pdf_layout") or el.get("text_repairs") or el.get("review_reason"):

                        active_heading = append_block(raw_el_txt, filename, p_num, active_heading, el)

                    elif el.get("element_kind") == "figure":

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

            r"===\s*SOURCE\s+(\d+):\s*([^(\n=]+?)(?:\s*\([^)]*\))?\s*===\s*\n([\s\S]*?)(?====\s*END SOURCE|\Z)",

            re.MULTILINE,

        )

        matches = list(source_pattern.finditer(raw_text))

        if matches:

            for m in matches:

                source_index = int(m.group(1))
                filename = m.group(2).strip()

                body = m.group(3).strip()

                active_heading = ""

                for para in segment_paragraphs(body):

                    active_heading = append_block(para, filename, 1, active_heading)

        else:

            active_heading = ""

            for para in segment_paragraphs(raw_text):

                active_heading = append_block(para, "Pasted Notes", 1, active_heading)



    parents = {block["id"]: block["source_identity"] for block in blocks}
    excerpts = review_excerpts(blocks)
    for excerpt in excerpts:
        metadata = excerpt.get("metadata") or {}
        parent_id = metadata.get("source_parent_id")
        parent = parents.get(parent_id) or excerpt.get("source_identity")
        span = metadata.get("source_text_range")
        if parent_id and parent:
            metadata["source_parent_identity"] = parent
            if span is not None:
                key = json.dumps([parent, span, excerpt["content_type"], excerpt["text"]], ensure_ascii=False)
                excerpt["source_identity"] = hashlib.sha256(key.encode("utf-8")).hexdigest()
    return excerpts
