"""Source-preserving structured document assembler for RLE."""

from __future__ import annotations

import html as html_mod
import re

from research_engine.structuring.reference_mapper import analyze_references
from research_engine.validation.validators import validate_document


def _block_to_html(block: dict, section_id: str) -> str:
    bid = html_mod.escape(str(block.get("id") or ""))
    src = html_mod.escape(str(block.get("filename") or block.get("source_file") or "Notes"))
    page = int(block.get("page") or 1)
    sec = html_mod.escape(section_id)
    text = str(block.get("text") or "").strip()
    ctype = block.get("content_type", "paragraph")

    # Preserve Markdown tables into clean HTML <table> while keeping any surrounding caption/prose lines intact
    if ctype == "table" and "|" in text and "---" in text:
        all_lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
        pre_lines: list[str] = []
        tbl_lines: list[str] = []
        post_lines: list[str] = []
        in_table = False
        for ln in all_lines:
            if ln.startswith("|"):
                in_table = True
                tbl_lines.append(ln)
            elif not in_table:
                pre_lines.append(ln)
            else:
                post_lines.append(ln)
        if len(tbl_lines) >= 3:
            hdr_cells = [html_mod.escape(c.strip()) for c in tbl_lines[0].strip("|").split("|")]
            body_rows = tbl_lines[2:]
            out_chunks: list[str] = []
            if pre_lines:
                out_chunks.append(
                    f'<p class="structured-block" data-block-id="{bid}" data-source="{src}" data-page="{page}" data-section="{sec}">'
                    + "<br>".join(html_mod.escape(x) for x in pre_lines)
                    + "</p>"
                )
            tbl_html = [
                f'<table class="structured-block" data-block-id="{bid}" data-source="{src}" data-page="{page}" data-section="{sec}">',
                "<thead><tr>" + "".join(f"<th>{c}</th>" for c in hdr_cells) + "</tr></thead><tbody>",
            ]
            for rline in body_rows:
                cells = [html_mod.escape(c.strip()) for c in rline.strip("|").split("|")]
                tbl_html.append("<tr>" + "".join(f"<td>{c}</td>" for c in cells) + "</tr>")
            tbl_html.append("</tbody></table>")
            out_chunks.append("\n".join(tbl_html))
            if post_lines:
                out_chunks.append(
                    f'<p class="structured-block" data-block-id="{bid}" data-source="{src}" data-page="{page}" data-section="{sec}">'
                    + "<br>".join(html_mod.escape(x) for x in post_lines)
                    + "</p>"
                )
            return "\n".join(out_chunks)

    if ctype == "equation":
        escaped = html_mod.escape(text)
        return (
            f'<div class="equation-block structured-block" data-block-id="{bid}" '
            f'data-source="{src}" data-page="{page}" data-section="{sec}">{escaped}</div>'
        )

    escaped = html_mod.escape(text).replace("\n", "<br>")
    return (
        f'<p class="structured-block" data-block-id="{bid}" '
        f'data-source="{src}" data-page="{page}" data-section="{sec}">{escaped}</p>'
    )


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

    html_parts: list[str] = [f"<h1>{html_mod.escape(doc_title)}</h1>"]
    missing_sections: list[dict] = []
    detected_references: list[str] = []

    for sec in template["sections"]:
        sid = sec["id"]
        label = sec["label"]
        assigned_bids = [bid for bid in assignments.get(sid, []) if bid in block_lookup]

        html_parts.append(f'<h2 data-section-id="{html_mod.escape(sid)}">{html_mod.escape(label)}</h2>')

        if assigned_bids:
            for bid in assigned_bids:
                blk = block_lookup[bid]
                blk["assigned_section"] = sid
                html_parts.append(_block_to_html(blk, sid))
                if sid == "references":
                    for line in blk["text"].splitlines():
                        if line.strip():
                            detected_references.append(line.strip())
        else:
            req_tag = "Required" if sec.get("required") else "Optional"
            missing_sections.append({"id": sid, "label": label, "required": bool(sec.get("required"))})
            html_parts.append(
                f'<p class="missing-placeholder" data-missing-section="{html_mod.escape(sid)}">'
                f'[MISSING: {html_mod.escape(label)} ({req_tag}) — No source content mapped to this section.]'
                f'</p>'
            )

    if not detected_references:
        ref_analysis = analyze_references("\n".join(b.get("text", "") for b in blocks))
        detected_references = ref_analysis.get("reference_entries", [])[:50]

    assembled_html = "\n".join(html_parts)
    validation = validate_document(template, blocks, mapping_result, assembled_html)

    return {
        "title": doc_title,
        "template_id": template["id"],
        "template": template,
        "assembled_html": assembled_html,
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
    }
