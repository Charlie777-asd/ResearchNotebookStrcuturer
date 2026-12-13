"""Source-preserving structured document assembler for RLE."""

from __future__ import annotations

import html as html_mod
import json
import re

from research_engine.structuring.reference_mapper import analyze_references
from research_engine.structuring.source_prose import source_prose_html
from research_engine.validation.validators import validate_document
from research_engine.validation.source_ledger import audit_assembly, exact_duplicate_ids
from bs4 import BeautifulSoup


_HEADING_TYPES = {"heading", "section_heading", "document_title"}
_LAYOUT_CONTENT_TYPES = {
    "document_title",
    "document_front",
    "publication_metadata",
    "page_header",
    "page_footer",
}
# Publication furniture is kept for provenance but never inserted as manuscript body.
_SOURCE_ONLY_TYPES = {"page_header", "page_footer", "publication_metadata"}
# All content types that carry rendered scientific objects are NOT source-only; they
# must reach the assembled canvas (the table/equation/figure live in the body).
_BLOCK_BODY_TYPES = {"table", "table_caption", "equation", "figure_caption", "figure", "code", "references", "list"}


def _block_attrs(block: dict, section_id: str) -> str:
    bid = html_mod.escape(str(block.get("id") or ""))
    src = html_mod.escape(str(block.get("filename") or block.get("source_file") or "Notes"))
    page = int(block.get("page") or 1)
    sec = html_mod.escape(section_id)
    return f'data-block-id="{bid}" data-source="{src}" data-page="{page}" data-section="{sec}"'


def _split_pipe_row(line: str) -> list[str]:
    row = line.strip()
    if row.startswith("|"):
        row = row[1:]
    if row.endswith("|"):
        row = row[:-1]
    return [cell.strip() for cell in row.split("|")]


def _is_separator_row(cells: list[str]) -> bool:
    return bool(cells) and all(re.fullmatch(r":?-{3,}:?", cell or "") for cell in cells)


def _table_rows(block: dict) -> list[list[str]] | None:
    """Return native table rows from explicit cells, pipes, or aligned CSV/TSV text."""
    explicit = block.get("table_cells")
    if isinstance(explicit, list) and explicit:
        rows = [
            [str(cell).strip() for cell in row]
            for row in explicit
            if isinstance(row, list)
        ]
        if len(rows) >= 2 and max((len(row) for row in rows), default=0) >= 2:
            return rows

    text = str(block.get("text") or "").strip()
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if len(lines) < 2:
        return None

    # Markdown / pipe-delimited tables, with or without a --- separator row.
    pipe_lines = [line for line in lines if line.startswith("|") and line.count("|") >= 2]
    if len(pipe_lines) >= 2:
        rows = [row for row in (_split_pipe_row(line) for line in pipe_lines) if not _is_separator_row(row)]
        if len(rows) >= 2 and max(len(row) for row in rows) >= 2:
            return rows
        return None

    # DOCX tables and aligned text are commonly stored as "cell | cell" rows.
    for delimiter in ("|", "\t", ","):
        if not any(delimiter in line for line in lines):
            continue
        body = lines
        counts = [line.count(delimiter) for line in body]
        if counts and counts[0] == 0 and len(body) > 2:
            body, counts = body[1:], counts[1:]
        if not counts or counts[0] < 1 or len(set(counts)) != 1:
            continue
        if delimiter == "|" and all(line.startswith("|") for line in body):
            rows = [_split_pipe_row(line) for line in body]
        else:
            rows = [[cell.strip() for cell in line.split(delimiter)] for line in body]
        rows = [row for row in rows if not _is_separator_row(row)]
        if len(rows) >= 2 and max(len(row) for row in rows) >= 2:
            return rows
    return None


def _table_caption(block: dict) -> str:
    explicit = str(block.get("caption_text") or "").strip()
    if explicit:
        return explicit
    text = str(block.get("text") or "")
    if "|" not in text:
        return ""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if lines and "|" not in lines[0]:
        return lines[0]
    return ""


def _render_table(block: dict, section_id: str) -> str | None:
    attrs = _block_attrs(block, section_id)
    meta = block.get("metadata") or {}
    rich_cells = meta.get("table_cells") if isinstance(meta.get("table_cells"), list) else None
    has_rich = bool(rich_cells and any(isinstance(c, dict) for r in rich_cells if isinstance(r, list) for c in r))
    if has_rich and len(rich_cells) >= 1:
        chunks: list[str] = []
        caption = _table_caption(block)
        if caption:
            chunks.append(f'<p class="table-caption structured-block" data-source-part="table-caption" {attrs}>{html_mod.escape(caption)}</p>')
        table = [f'<table class="structured-block" data-source-part="table-body" {attrs}>']
        for r_idx, row in enumerate(rich_cells):
            if not isinstance(row, list):
                continue
            tag = "th" if r_idx == 0 else "td"
            cell_html = []
            for c in row:
                if isinstance(c, dict):
                    cell_txt = str(c.get("text") or "")
                    marks = c.get("marks")
                    if marks:
                        val = source_prose_html(cell_txt, {"inline_marks": marks, "preserve_lines": True})
                    else:
                        val = html_mod.escape(cell_txt).replace("\n", "<br>")
                    sp = ""
                    if int(c.get("colspan") or 1) > 1:
                        sp += f' colspan="{int(c["colspan"])}"'
                    if int(c.get("rowspan") or 1) > 1:
                        sp += f' rowspan="{int(c["rowspan"])}"'
                    cell_html.append(f"<{tag}{sp}>{val}</{tag}>")
                else:
                    cell_html.append(f"<{tag}>{html_mod.escape(str(c))}</{tag}>")
            row_str = "<tr>" + "".join(cell_html) + "</tr>"
            if r_idx == 0:
                table.append("<thead>" + row_str + "</thead><tbody>")
            else:
                table.append(row_str)
        table.append("</tbody></table>")
        chunks.append("\n".join(table))
        return "\n".join(chunks)

    rows = _table_rows(block)
    if not rows:
        return None
    width = max(len(row) for row in rows)
    header = rows[0] + [""] * (width - len(rows[0]))
    chunks = []
    caption = _table_caption(block)
    if caption:
        chunks.append(f'<p class="table-caption structured-block" data-source-part="table-caption" {attrs}>{html_mod.escape(caption)}</p>')
    table = [
        f'<table class="structured-block" data-source-part="table-body" {attrs}>',
        "<thead><tr>" + "".join(f"<th>{html_mod.escape(cell)}</th>" for cell in header) + "</tr></thead><tbody>",
    ]
    for row in rows[1:]:
        cells = row + [""] * (width - len(row))
        table.append("<tr>" + "".join(f"<td>{html_mod.escape(cell)}</td>" for cell in cells) + "</tr>")
    table.append("</tbody></table>")
    chunks.append("\n".join(table))
    return "\n".join(chunks)


def _block_to_html(block: dict, section_id: str, heading_offset: int = 0) -> str:
    attrs = _block_attrs(block, section_id)
    text = str(block.get("text") or "").strip()
    ctype = block.get("content_type", "paragraph")

    if ctype in _HEADING_TYPES:
        if ctype == "document_title":
            tag = "h1"
        else:
            try:
                level = int(block.get("heading_level") or 1)
            except (TypeError, ValueError):
                level = 1
            level = max(3, min(6, level + 2 + heading_offset))
            tag = f"h{level}"
        clean_hd = re.sub(r"^#{1,6}\s+", "", text)
        return f'<{tag} class="structured-block" {attrs}>{html_mod.escape(clean_hd)}</{tag}>'

    if ctype == "figure":
        src = source_image(block.get("image_data") or (block.get("metadata") or {}).get("image_data"))
        if src:
            return f'<p class="structured-block" {attrs}><img src="{html_mod.escape(src, quote=True)}" alt="Imported figure" style="max-width:100%;margin:8px 0;" /></p>'

    if ctype == "table":
        rendered = _render_table(block, section_id)
        if rendered:
            return rendered

    if ctype == "table_caption":
        rendered = _render_table(block, section_id)
        if rendered:
            return rendered
        # A table_caption that could not be parsed into rows is still a table-like
        # object; render it as a paragraph but flag that it should remain in source
        # reading order (Casual Docs keeps line breaks inside the block).
        escaped = html_mod.escape(text).replace("\n", "<br>")
        return f'<p class="structured-block" {attrs} data-keep-lines="true">{escaped}</p>'

    if ctype == "figure_caption":
        escaped = html_mod.escape(text).replace("\n", "<br>")
        return f'<p class="structured-block figure-caption" data-figure-caption="true" {attrs}>{escaped}</p>'

    if ctype == "algorithm":
        meta = block.get("metadata") or {}
        source_lines = meta.get("source_lines")
        if isinstance(source_lines, list) and source_lines:
            base_x = min(
                (float(ln.get("number_x", ln.get("x", 0.0))) for ln in source_lines if isinstance(ln, dict)),
                default=0.0,
            )
            alg_parts = []
            for line_index, ln in enumerate(source_lines):
                if not isinstance(ln, dict):
                    continue
                ltxt = str(ln.get("text") or "").strip()
                if not ltxt:
                    continue
                lx = float(ln.get("x", base_x))
                indent_pt = max(0.0, min(96.0, round(lx - base_x, 1)))
                lmarks = ln.get("marks")
                rendered_ln = (
                    source_prose_html(ltxt, {"inline_marks": lmarks, "preserve_lines": True})
                    if lmarks
                    else html_mod.escape(ltxt)
                )
                style_attr = f' style="margin-left:{indent_pt}pt;"' if indent_pt >= 3.0 else ""
                num_attr = ' data-line-number="true"' if ln.get("numbered") else ""
                alg_parts.append(
                    f'<p class="structured-block algorithm-line" data-algorithm-line="true" data-source-part="algorithm-{line_index}"{num_attr}{style_attr} {attrs}>{rendered_ln}</p>'
                )
            if alg_parts:
                return "\n".join(alg_parts)
        escaped = html_mod.escape(text).replace("\n", "<br>")
        return f'<p class="structured-block algorithm-block" data-algorithm-line="true" {attrs}>{escaped}</p>'

    if ctype == "equation":
        meta = block.get("metadata") or {}
        formula = block.get("formula") or meta.get("formula")
        formula_attr = ""
        if formula:
            formula_attr = f' data-formula="{html_mod.escape(json.dumps(formula), quote=True)}"'
            return f'<div class="equation-block structured-block" {attrs}{formula_attr}>{html_mod.escape(text)}</div>'
        if meta.get("reconstruction") == "unresolved_formula":
            src = source_image(block.get("image_data") or meta.get("image_data"))
            if src:
                return f'<div class="equation-block structured-block" data-source-crop="true" {attrs}><img src="{html_mod.escape(src, quote=True)}" alt="Complex formula for source review" style="max-width:100%;margin:4px 0;" /></div>'
        return f'<div class="equation-block structured-block" {attrs}>{html_mod.escape(text)}</div>'

    meta = block.get("metadata") or {}
    if meta.get("pdf_layout") or meta.get("source_links") or meta.get("inline_marks") or meta.get("discretionary_hyphens"):
        rendered_prose = source_prose_html(text, meta)
        return f'<p class="structured-block" {attrs}>{rendered_prose}</p>'
    escaped = html_mod.escape(text).replace("\n", "<br>")
    return f'<p class="structured-block" {attrs}>{escaped}</p>'


def build_structured_document(
    template: dict,
    blocks: list[dict],
    mapping_result: dict,
    title: str | None = None,
) -> dict:
    """Assemble template-formatted HTML deterministically preserving 100% of extracted blocks."""
    block_lookup = {b["id"]: b for b in blocks if b.get("id")}
    assignments = mapping_result.get("assignments") or {}
    unassigned_ids = mapping_result.get("unassigned_ids") or []
    duplicates = mapping_result.get("duplicates") or []
    block_map = mapping_result.get("block_map") or {}

    first_name = (blocks[0].get("filename") or blocks[0].get("source_file") or "") if blocks else ""
    doc_title = (title or "").strip() or (
        first_name.rsplit(".", 1)[0] if first_name else template["name"]
    )

    missing_sections: list[dict] = []
    detected_references: list[str] = []

    # Build a block -> section lookup (assignments may be partial).
    bid_to_section: dict[str, str] = {}
    for sid, bids in (assignments or {}).items():
        for bid in (bids or []):
            if isinstance(bid, str):
                bid_to_section[bid] = sid
    for blk in blocks:
        bid = blk.get("id")
        if bid and bid not in bid_to_section and blk.get("assigned_section"):
            bid_to_section[bid] = blk.get("assigned_section")

    title_blocks = [b for b in blocks if b.get("content_type") == "document_title" and b.get("id")]
    if title_blocks:
        if not (title or "").strip():
            doc_title = " ".join(str(title_blocks[0].get("text") or "").split()) or doc_title
        html_parts: list[str] = []
        for tb in title_blocks:
            attrs = _block_attrs(tb, "title")
            text = " ".join(str(tb.get("text") or "").split())
            html_parts.append(f'<h1 class="structured-block" {attrs}>{html_mod.escape(text)}</h1>')
    else:
        html_parts: list[str] = [f"<h1>{html_mod.escape(doc_title)}</h1>"]

    seen_sections: set[str] = set()
    sec_lookup = {s["id"]: s for s in template.get("sections", [])}

    source_only_ids: list[str] = []

    _admin_pattern = re.compile(r'^\s*(?:(?:personal |travel |lunch )?receipt|(?:lunch|travel) receipt|meeting (?:invitation|link|note)|administrative note|unrelated attachment|reminder)\b', re.I)
    duplicates = mapping_result.get("duplicates") or []
    duplicate_ids = exact_duplicate_ids(blocks, duplicates)

    # Group kept blocks by assigned section, preserving source order within each.
    section_blocks: dict[str, list[dict]] = {sid: [] for sid in sec_lookup}
    section_blocks["unassigned-source"] = []
    for blk in blocks:
        bid = blk.get("id")
        if not bid or bid not in block_lookup:
            continue
        if blk.get("content_type") == "document_title":
            continue
        if blk.get("source_only"):
            source_only_ids.append(bid)
            continue
        if blk.get("content_type") == "figure" and (blk.get("metadata") or {}).get("duplicate_of"):
            blk["source_only"] = True
            source_only_ids.append(bid)
            continue
        if not mapping_result.get("preserve_source_order") and (
            _admin_pattern.search(str(blk.get("text") or ""))
            or blk.get("review_kind") == "administrative"
            or "administrative" in str(blk.get("review_reason") or "").lower()
        ):
            if blk.get("content_type") == "figure":
                blk["source_only"] = True
                source_only_ids.append(bid)
                continue
            # Personal/administrative notes stay out of the manuscript body but
            # remain recoverable in the review area; never silently discard them.
            blk["review_only"] = True
            if bid not in unassigned_ids:
                unassigned_ids.append(bid)
            if isinstance(block_map.get(bid), dict):
                block_map[bid]["status"] = "unassigned"
                block_map[bid]["reason"] = "Review: personal/administrative note"
            continue
        if bid in duplicate_ids:
            continue
        sid = bid_to_section.get(bid) or blk.get("assigned_section") or "unassigned-source"
        if (sid == "publication_metadata" or blk.get("content_type") in
                {"publication_metadata", "document_front", "author", "affiliation"}) and not mapping_result.get("preserve_source_order"):
            sid = "publication_metadata"
        elif sid not in sec_lookup and sid != "unassigned-source":
            sid = "unassigned-source"
        blk["assigned_section"] = sid
        section_blocks.setdefault(sid, []).append(blk)

    preserve_source_order = bool(mapping_result.get("preserve_source_order"))
    if preserve_source_order:
        # Preserve & Format: keep the author's original manuscript order. Section
        # headings are emitted when the section changes, never re-sorted into
        # template order.
        current_sid = None
        for blk in blocks:
            bid = blk.get("id")
            if not bid or bid not in block_lookup:
                continue
            if blk.get("content_type") == "document_title" or blk.get("source_only"):
                continue
            if bid in duplicate_ids:
                continue
            sid = bid_to_section.get(bid) or blk.get("assigned_section") or "unassigned-source"
            if sid not in sec_lookup and sid != "unassigned-source":
                sid = "unassigned-source"
            if sid != current_sid:
                if sid == "unassigned-source":
                    html_parts.append(
                        '<h2 data-section-id="unassigned-source" data-unassigned-section="true">Unassigned Source Content</h2>'
                    )
                else:
                    label = sec_lookup.get(sid, {}).get("label", sid)
                    html_parts.append(f'<h2 data-section-id="{html_mod.escape(sid)}">{html_mod.escape(label)}</h2>')
                current_sid = sid
                seen_sections.add(sid)
            html_parts.append(_block_to_html(blk, sid))
            if sid == "references":
                for line in str(blk.get("text") or "").splitlines():
                    if line.strip():
                        detected_references.append(line.strip())
    else:
        # Render explicit bylines with the title. Preserve the remaining
        # publication metadata and the original block identities below.
        metadata = section_blocks.get("publication_metadata", [])
        byline_types = {"author", "affiliation"}
        for blk in metadata:
            if blk.get("content_type") in byline_types:
                html_parts.append(_block_to_html(blk, "publication_metadata"))
        section_blocks["publication_metadata"] = [blk for blk in metadata if blk.get("content_type") not in byline_types]
        # Render sections strictly in template order.
        for sec in template.get("sections", []):
            sid = sec["id"]
            blocks_for_section = section_blocks.get(sid, [])
            if not blocks_for_section:
                req_tag = "Required" if sec.get("required") else "Optional"
                missing_sections.append({"id": sid, "label": sec["label"], "required": bool(sec.get("required"))})
                seen_sections.add(sid)
                html_parts.append(f'<h2 data-section-id="{html_mod.escape(sid)}">{html_mod.escape(sec["label"])}</h2>')
                html_parts.append(f'<p class="missing-placeholder" data-missing-section="{html_mod.escape(sid)}">[MISSING: {html_mod.escape(sec["label"])} ({req_tag}) — No source content mapped to this section.]</p>')
                continue
            seen_sections.add(sid)
            label = sec["label"]
            html_parts.append(f'<h2 data-section-id="{html_mod.escape(sid)}">{html_mod.escape(label)}</h2>')
            for blk in blocks_for_section:
                html_parts.append(_block_to_html(blk, sid))
                if sid == "references":
                    for line in str(blk.get("text") or "").splitlines():
                        if line.strip():
                            detected_references.append(line.strip())

        # Publication metadata (if present in native mode) and Unassigned source content.
        pub_meta_list = section_blocks.get("publication_metadata", [])
        if pub_meta_list:
            seen_sections.add("publication_metadata")
            html_parts.append('<h2 data-section-id="publication_metadata">Publication Metadata</h2>')
            for blk in pub_meta_list:
                html_parts.append(_block_to_html(blk, "publication_metadata"))

        unassigned_list = section_blocks.get("unassigned-source", [])
        if unassigned_list:
            seen_sections.add("unassigned-source")
            html_parts.append(
                '<h2 data-section-id="unassigned-source" data-unassigned-section="true">Unassigned Source Content</h2>'
            )
            for blk in unassigned_list:
                html_parts.append(_block_to_html(blk, "unassigned-source"))

    _preserve_mode = str(mapping_result.get("mode_used") or "") == "preserve"
    # Missing sections (none of their blocks appeared) -> placeholders at end.
    for sec in template["sections"]:
        sid = sec["id"]
        label = sec["label"]
        if sid in seen_sections:
            continue
        if any(bid_to_section.get(bid) == sid for bid in block_lookup):
            continue
        if _preserve_mode:
            continue
        req_tag = "Required" if sec.get("required") else "Optional"
        missing_sections.append({"id": sid, "label": label, "required": bool(sec.get("required"))})
        html_parts.append(f'<h2 data-section-id="{html_mod.escape(sid)}">{html_mod.escape(label)}</h2>')
        html_parts.append(
            f'<p class="missing-placeholder" data-missing-section="{html_mod.escape(sid)}">'
            f'[MISSING: {html_mod.escape(label)} ({req_tag}) — No source content mapped to this section.]'
            f'</p>'
        )

    if not detected_references:
        ref_analysis = analyze_references("\n".join(b.get("text", "") for b in blocks))
        detected_references = ref_analysis.get("reference_entries", [])[:50]

    # Every original source block gets an auditable destination: manuscript,
    # review area, provenance-only layout furniture, or an explicit duplicate.
    block_destinations: dict[str, str] = {}
    ambiguous_ids = mapping_result.get("ambiguous_ids") or []
    for blk in blocks:
        bid = blk.get("id")
        if not bid:
            continue
        if bid in duplicate_ids:
            block_destinations[bid] = "duplicate"
        elif blk.get("source_only"):
            block_destinations[bid] = "source_only"
        elif blk.get("content_type") == "document_title":
            block_destinations[bid] = "manuscript"
        elif blk.get("review_only") or bid in unassigned_ids or bid in ambiguous_ids:
            block_destinations[bid] = "review"
        elif bid in bid_to_section and bid_to_section[bid] in sec_lookup:
            block_destinations[bid] = "manuscript"
        else:
            block_destinations[bid] = "review"
    all_blocks_accounted = (
        len(block_destinations) == len([b for b in blocks if b.get("id")])
        and all(dest in {"manuscript", "review", "duplicate", "source_only"} for dest in block_destinations.values())
    )

    assembled_html = "\n".join(html_parts)
    ledger = audit_assembly(blocks, BeautifulSoup(assembled_html, "html.parser"), unassigned_ids,
                            duplicates, preserve_order=preserve_source_order)
    all_blocks_accounted = all_blocks_accounted and ledger["ok"]
    mapping_result = dict(mapping_result, unassigned_ids=unassigned_ids,
                          all_blocks_accounted=all_blocks_accounted, assembly_integrity=ledger)
    validation = validate_document(template, blocks, mapping_result, assembled_html)

    # Rebuild the canonical SDI against the final assignments so every surface
    # (editor, Ask/Plan, exports) sees the same authoritative representation.
    from research_engine.intelligence.sdi import build_sdi

    sdi = build_sdi(blocks, template, mapping_result)

    return {
        "title": doc_title,
        "template_id": template["id"],
        "template": template,
        "assembled_html": assembled_html,
        "source_only_ids": source_only_ids,
        "blocks": blocks,
        "block_map": block_map,
        "assignments": assignments,
        "missing_sections": missing_sections,
        "unassigned_ids": unassigned_ids,
        "ambiguous_ids": mapping_result.get("ambiguous_ids", []),
        "duplicates": duplicates,
        "references": detected_references[:50],
        "batch_count": mapping_result.get("batch_count", 0),
        "mode_used": mapping_result.get("mode_used", "native"),
        "engine_name": mapping_result.get("engine_name", "RLE"),
        "latency_ms": mapping_result.get("latency_ms", 0.0),
        "all_blocks_accounted": bool(mapping_result.get("all_blocks_accounted", True)),
        "validation": validation,
        "sdi": sdi,
        "block_destinations": block_destinations,
        "source_ledger": ledger,
        "all_blocks_accounted": all_blocks_accounted,
    }


def is_structured_pdf(blocks: list[dict]) -> bool:
    """True when blocks came from the PDF layout extractor."""
    return any(
        isinstance(block.get("metadata"), dict) and block["metadata"].get("pdf_layout")
        for block in blocks
        if isinstance(block, dict)
    )


def is_structured_source(blocks: list[dict]) -> bool:
    """True only for an already-structured manuscript, not scattered notes.

    A stray table or equation in notes must keep running through BGE classification.
    Only layout-extracted publication content (document title/front matter or page
    furniture) or blocks carrying resolved layout heading roles count as a manuscript.
    """
    if not blocks:
        return False
    kinds = {str(block.get("content_type") or "") for block in blocks if isinstance(block, dict)}
    if kinds & _LAYOUT_CONTENT_TYPES:
        return True
    if is_structured_pdf(blocks):
        return True
    # Native Word manuscripts carry real Heading/Title styles. A substantial
    # run of style-tagged headings means the author already structured the
    # document, so source order should be preserved instead of reclassified.
    from research_engine.intelligence.heading_detector import match_heading_role, normalize_heading_text

    styled_headings = sum(
        1 for block in blocks
        if isinstance(block, dict)
        and str(block.get("content_type") or "") in _HEADING_TYPES
        and isinstance(block.get("metadata"), dict)
        and (block["metadata"].get("docx_layout")
             or block["metadata"].get("style_heading_hint")
             or str(block["metadata"].get("style_name") or "").lower().startswith(("heading", "title")))
        and (
            block.get("section_role")
            or block.get("source_heading_role")
            or match_heading_role(normalize_heading_text(str(block.get("text") or "")))
            or str(block["metadata"].get("style_name") or "").lower() == "title"
        )
    )
    if styled_headings >= 3:
        return True
    role_keys = ("section_role", "source_heading_role", "section_heading", "verified_heading")
    resolved = sum(
        1 for block in blocks
        if isinstance(block, dict) and any(block.get(key) for key in role_keys)
    )
    if resolved >= max(1, len(blocks) // 2):
        return True
    # Single structured text/Markdown/HTML document with multiple recognized headings
    sources = {str(b.get("filename") or "") for b in blocks if isinstance(b, dict)} - {"", "Pasted Notes", "Source Notes"}
    if len(sources) == 1:
        headings = sum(
            1 for b in blocks
            if isinstance(b, dict) and (b.get("is_heading_only") or b.get("verified_heading")) and b.get("detected_heading")
        )
        if headings >= 2 and resolved >= 2:
            return True
    return False


def _mapping_from_assignments(template: dict, blocks: list[dict], assignments: dict) -> dict:
    sections = template.get("sections", [])
    normalized: dict[str, list[str]] = {sec["id"]: [] for sec in sections}
    for sid, bids in (assignments or {}).items():
        if sid in normalized and isinstance(bids, list):
            for bid in bids:
                if isinstance(bid, str) and bid not in normalized[sid]:
                    normalized[sid].append(bid)
    kept_ids = {block["id"] for block in blocks}
    for sid in normalized:
        normalized[sid] = [bid for bid in normalized[sid] if bid in kept_ids]
    section_by_block = {bid: sid for sid, bids in normalized.items() for bid in bids}

    unassigned_ids: list[str] = []
    block_map: dict[str, dict] = {}
    for block in blocks:
        bid = block["id"]
        sid = section_by_block.get(bid)
        if sid:
            block["assigned_section"] = sid
        elif block.get("assigned_section") == "title":
            block["assigned_section"] = "title"
        else:
            unassigned_ids.append(bid)
        block_map[bid] = {
            "block_id": bid,
            "section_ids": [sid] if sid else [],
            "candidate_sections": block.get("candidate_sections") or [],
            "classification_score": block.get("classification_score", 0.0),
            "confidence": block.get("confidence", 100 if sid else 0),
            "status": "assigned" if sid else "unassigned",
            "detected_heading": block.get("detected_heading", ""),
            "reason": "User mapping" if sid else "Not mapped to a template section",
        }
    return {
        "block_map": block_map,
        "assignments": normalized,
        "unassigned_ids": unassigned_ids,
        "ambiguous_ids": [],
        "duplicates": [],
        "batch_count": 0,
        "mode_used": "preserve",
        "engine_name": "RLE Preserve & Format",
        "all_blocks_accounted": True,
    }


def preserve_document(
    template: dict,
    blocks: list[dict],
    title: str | None = None,
    assignments: dict | None = None,
) -> dict:
    """Assemble a manuscript while preserving source content and scientific objects.

    Runs the same RLE classification as Intelligent Structuring (so sections and
    review flags are real), keeps page furniture and exact duplicates out of the
    body as provenance-only blocks, and returns the complete response contract.
    """
    from research_engine.intelligence.section_classifier import (
        classify_blocks_rle,
        detect_duplicate_blocks,
    )

    if not blocks:
        return build_structured_document(template, [], {"assignments": {}}, title=title)

    all_blocks = [dict(block) for block in blocks if isinstance(block, dict) and block.get("id")]
    for block in all_blocks:
        if not isinstance(block.get("metadata"), dict):
            block["metadata"] = {}
        # Honor explicit source heading roles and document titles before classification.
        shr = block.get("source_heading_role") or block.get("section_role")
        if shr and shr in {s["id"] for s in template.get("sections", [])}:
            block["assigned_section"] = shr
        elif str(block.get("content_type") or "") == "document_title":
            block["assigned_section"] = "title"
    duplicates = detect_duplicate_blocks(all_blocks)
    duplicate_ids = exact_duplicate_ids(all_blocks, duplicates)

    source_only_ids: list[str] = []
    kept: list[dict] = []
    for block in all_blocks:
        ctype = block.get("content_type")
        if ctype in _SOURCE_ONLY_TYPES:
            block["source_only"] = True
            source_only_ids.append(block["id"])
            continue
        if block["id"] in duplicate_ids:
            # Exact duplicates of any block are kept out of the canvas (preserve
            # provenance only), but the first copy stays assigned.
            block["source_only"] = True
            source_only_ids.append(block["id"])
            continue
        kept.append(block)

    if assignments:
        mapping_result = _mapping_from_assignments(template, kept, assignments)
    else:
        mapping_result = classify_blocks_rle(kept, template)
        # Honor explicit source heading roles / titles without discarding RLE
        # classification for the remaining blocks.
        for block in kept:
            shr = block.get("assigned_section")
            if not shr or shr == "title" or shr not in {s["id"] for s in template.get("sections", [])}:
                continue
            for sid in list(mapping_result.get("assignments", {})):
                if block["id"] in (mapping_result["assignments"].get(sid) or []):
                    mapping_result["assignments"][sid] = [x for x in mapping_result["assignments"][sid] if x != block["id"]]
            mapping_result["assignments"].setdefault(shr, [])
            if block["id"] not in mapping_result["assignments"][shr]:
                mapping_result["assignments"][shr].append(block["id"])
            if block["id"] in (mapping_result.get("unassigned_ids") or []):
                mapping_result["unassigned_ids"] = [x for x in mapping_result["unassigned_ids"] if x != block["id"]]
            if isinstance(mapping_result.get("block_map"), dict) and block["id"] in mapping_result["block_map"]:
                mapping_result["block_map"][block["id"]]["section_ids"] = [shr]
                mapping_result["block_map"][block["id"]]["status"] = "assigned"
        # Blocks carrying review flags stay visible as unmapped source content.
        for block in kept:
            if not block.get("review_reason"):
                continue
            block["review_required"] = True
            bid = block["id"]
            for sid in list(mapping_result.get("assignments", {})):
                if bid in (mapping_result["assignments"].get(sid) or []):
                    mapping_result["assignments"][sid] = [x for x in mapping_result["assignments"][sid] if x != bid]
            if bid not in (mapping_result.get("unassigned_ids") or []):
                mapping_result.setdefault("unassigned_ids", []).append(bid)
        mapping_result["mode_used"] = "preserve"

    # Preserve & Format must retain the author's original manuscript ordering.
    mapping_result["preserve_source_order"] = True
    assembled = build_structured_document(template, kept, mapping_result, title=title)
    assembled["blocks"] = all_blocks
    assembled["source_only_ids"] = source_only_ids
    assembled["unassigned_ids"] = [
        bid for bid in (assembled.get("unassigned_ids") or [])
        if any(str(b.get("id")) == str(bid) and b.get("review_reason") for b in all_blocks)
    ]
    assembled["duplicates"] = duplicates
    assembled["mode_used"] = "preserve"
    assembled["engine_name"] = "RLE Preserve & Format"
    # Merge destinations for blocks that were kept out of the canvas (page
    # furniture and exact duplicates) so every original block is accounted for.
    destinations = dict(assembled.get("block_destinations") or {})
    for block in all_blocks:
        bid = block["id"]
        if bid in duplicate_ids:
            destinations[bid] = "duplicate"
        elif bid in source_only_ids:
            destinations[bid] = "source_only"
        elif bid in (assembled.get("unassigned_ids") or []):
            destinations[bid] = "review"
        else:
            destinations[bid] = "manuscript"
    assembled["block_destinations"] = destinations
    assembled["source_ledger"] = audit_assembly(
        all_blocks, BeautifulSoup(assembled["assembled_html"], "html.parser"),
        assembled["unassigned_ids"], duplicates, preserve_order=True,
    )
    assembled["all_blocks_accounted"] = assembled["source_ledger"]["ok"] and len(destinations) == len(all_blocks)
    from research_engine.intelligence.sdi import build_sdi

    assembled["sdi"] = build_sdi(all_blocks, template, dict(
        mapping_result, duplicates=duplicates, all_blocks_accounted=assembled["all_blocks_accounted"],
    ))
    # Tell the editor whether it can keep the original DOCX package untouched
    # (single .docx source) or must warn that Word content was reconstructed
    # (mixed sources). The frontend pairs this name with the uploaded File.
    source_names = {
        str(b.get("filename") or b.get("source_file") or "").strip()
        for b in all_blocks
    } - {""}
    docx_names = {n for n in source_names if n.lower().endswith(".docx")}
    if len(source_names) == 1 and docx_names:
        assembled["native_docx_source"] = next(iter(docx_names))
    elif docx_names and len(source_names) > 1:
        assembled["native_package_review"] = True
    return assembled


def render_source_block(
    block: dict,
    section_id: str,
    heading_offset: int = 0,
    source_layout: bool = False,
) -> str:
    """Render one source block to HTML, preserving original heading depth."""
    return _block_to_html(block, section_id, heading_offset=heading_offset)


def source_image(value) -> str:
    """Normalize a stored image payload into a usable data URI (or the original value)."""
    if isinstance(value, dict):
        value = value.get("image_data") or value.get("data") or value.get("src") or ""
    if not isinstance(value, str):
        return ""
    value = value.strip()
    if not value:
        return ""
    if value.startswith("data:image/"):
        return value
    if re.fullmatch(r"[A-Za-z0-9+/=\s]+", value) and len(value) > 64:
        return "data:image/png;base64," + re.sub(r"\s+", "", value)
    return value
