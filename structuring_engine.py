"""
structuring_engine.py — Source-Preserving Research Structuring Engine.

Divides uploaded/pasted research notes into identifiable source blocks,
classifies block IDs into deterministic template sections via Gemini JSON,
validates all identifiers, and assembles the structured document strictly from
the original user-provided content without inventing or altering facts.
"""

import html as html_mod
import json
import re

from native_classifier import (
    classify_source_blocks_native,
    detect_block_heading,
    validate_structured_document,
)


MAX_BATCH_CHARS = 24000
MAX_BATCH_BLOCKS = 50


def _split_text_into_paragraphs(text: str) -> list[str]:
    """Split text into non-empty logical paragraphs/blocks without altering content."""
    if not text or not text.strip():
        return []
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    raw_chunks = re.split(r"\n\s*\n+", normalized)
    blocks: list[str] = []
    for chunk in raw_chunks:
        cleaned = chunk.strip()
        if not cleaned:
            continue
        # If a single giant block exceeds 2000 chars without blank lines, split by lines cleanly
        if len(cleaned) > 2000 and "\n" in cleaned:
            buf: list[str] = []
            buf_len = 0
            for line in cleaned.splitlines():
                if buf and buf_len + len(line) > 1500:
                    blocks.append("\n".join(buf).strip())
                    buf = [line]
                    buf_len = len(line)
                else:
                    buf.append(line)
                    buf_len += len(line) + 1
            if buf:
                tail = "\n".join(buf).strip()
                if tail:
                    blocks.append(tail)
        else:
            blocks.append(cleaned)
    return blocks


def extract_source_blocks(sources: list[dict] | None = None, raw_text: str = "") -> list[dict]:
    """
    Create uniquely identified source blocks from structured file pages or raw text.

    Each block preserves:
      - id: "B1", "B2", ...
      - text: verbatim original text
      - filename: original source filename (or "Pasted Notes")
      - position: 0-based extraction order index
      - page: 1-based page number (int)
      - detected_heading: normalized heading context for this block
      - candidate_sections / classification_score / confidence / status
    """
    blocks: list[dict] = []

    def append_block(para: str, filename: str, page: int, active_heading: str) -> str:
        heading_here, is_heading_only = detect_block_heading(para)
        effective_heading = heading_here or active_heading
        pos = len(blocks)
        blocks.append({
            "id": f"B{pos + 1}",
            "text": para,
            "filename": filename,
            "position": pos,
            "page": page,
            "detected_heading": effective_heading,
            "is_heading_only": is_heading_only,
            "candidate_sections": [],
            "classification_score": 0.0,
            "confidence": 0,
            "status": "pending",
            "word_count": len(re.findall(r"\w+", para)),
            "char_count": len(para),
        })
        return effective_heading

    if sources:
        for src in sources:
            filename = str(src.get("filename") or "Uploaded Document")
            active_heading = ""
            page_entries = src.get("pages_list")
            if isinstance(page_entries, list) and page_entries:
                for p_entry in page_entries:
                    p_num = int(p_entry.get("page") or 1)
                    p_text = str(p_entry.get("text") or "")
                    for para in _split_text_into_paragraphs(p_text):
                        active_heading = append_block(para, filename, p_num, active_heading)
            else:
                full_src_text = str(src.get("text") or "")
                for para in _split_text_into_paragraphs(full_src_text):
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
                for para in _split_text_into_paragraphs(body):
                    active_heading = append_block(para, filename, 1, active_heading)
        else:
            active_heading = ""
            for para in _split_text_into_paragraphs(raw_text):
                active_heading = append_block(para, "Pasted Notes", 1, active_heading)

    return blocks


def _batch_blocks(blocks: list[dict]) -> list[list[dict]]:
    """Group source blocks into bounded batches so no blocks are silently truncated."""
    batches: list[list[dict]] = []
    cur: list[dict] = []
    cur_chars = 0
    for b in blocks:
        b_len = len(b["text"]) + 80
        if cur and (len(cur) >= MAX_BATCH_BLOCKS or cur_chars + b_len > MAX_BATCH_CHARS):
            batches.append(cur)
            cur = []
            cur_chars = 0
        cur.append(b)
        cur_chars += b_len
    if cur:
        batches.append(cur)
    return batches


def _parse_json_object(raw: str) -> dict:
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass
    m = re.search(r"\{[\s\S]*\}", raw or "")
    if not m:
        raise ValueError("Model did not return valid JSON mapping")
    parsed = json.loads(m.group())
    if not isinstance(parsed, dict):
        raise ValueError("Model mapping root must be a JSON object")
    return parsed


def classify_source_blocks(blocks: list[dict], template: dict, call_gemini_fn) -> dict:
    """
    Classify every source block ID into template section IDs using Gemini JSON.
    Never generates replacement paragraphs; validates every returned ID.
    """
    if not blocks:
        return {
            "block_map": {},
            "assignments": {s["id"]: [] for s in template["sections"]},
            "unassigned_ids": [],
            "duplicates": [],
            "batch_count": 0,
        }

    valid_section_ids = {s["id"] for s in template["sections"]}
    valid_block_ids = {b["id"] for b in blocks}

    section_defs = "\n".join(
        f'- "{s["id"]}" ({s["label"]}, {"REQUIRED" if s["required"] else "optional"}): {s["description"]}'
        for s in template["sections"]
    )

    batches = _batch_blocks(blocks)
    block_map: dict[str, dict] = {}

    for batch in batches:
        blocks_payload = [
            {
                "block_id": b["id"],
                "filename": b["filename"],
                "page": b["page"],
                "text": b["text"],
            }
            for b in batch
        ]

        prompt = f"""You are a strict research content classifier.
Your job is ONLY to classify each existing source block ID into the matching section(s) of the "{template['name']}" template.

STRICT RULES:
1. Do NOT rewrite, summarize, paraphrase, expand, or invent any text.
2. Output ONLY JSON mapping existing block_id values to valid section_ids from the template below, or [] if the block does not fit any section ("unassigned").
3. Do NOT invent block_id or section_id names.
4. Assign each block to the single best section_id unless it explicitly spans two distinct sections.

Template Sections:
{section_defs}

Source Blocks (JSON):
{json.dumps(blocks_payload, ensure_ascii=False)}

Return ONLY valid JSON with this exact schema:
{{
  "assignments": [
    {{
      "block_id": "B1",
      "section_ids": ["introduction"],
      "confidence": 0-100,
      "reason": "short classification rationale"
    }}
  ]
}}"""

        raw_resp = call_gemini_fn(
            prompt,
            max_tokens=4096,
            temperature=0.1,
            response_mime_type="application/json",
        )
        parsed = _parse_json_object(raw_resp)
        items = parsed.get("assignments", [])
        if not isinstance(items, list):
            items = []

        for item in items:
            if not isinstance(item, dict):
                continue
            bid = str(item.get("block_id") or "").strip()
            if bid not in valid_block_ids:
                continue
            raw_secs = item.get("section_ids")
            if isinstance(raw_secs, str):
                raw_secs = [raw_secs]
            if not isinstance(raw_secs, list):
                raw_secs = []

            cleaned_secs: list[str] = []
            for sid in raw_secs:
                s_clean = str(sid).strip()
                if s_clean in valid_section_ids and s_clean not in cleaned_secs:
                    cleaned_secs.append(s_clean)

            try:
                conf = max(0, min(100, int(round(float(item.get("confidence", 80))))))
            except (TypeError, ValueError):
                conf = 80

            block_map[bid] = {
                "block_id": bid,
                "section_ids": cleaned_secs,
                "confidence": conf,
                "reason": str(item.get("reason") or "").strip()[:200],
            }

    # Build ordered section assignments, duplicates, and unassigned list
    assignments: dict[str, list[str]] = {s["id"]: [] for s in template["sections"]}
    unassigned_ids: list[str] = []
    duplicates: list[dict] = []

    sec_label_map = {s["id"]: s["label"] for s in template["sections"]}
    for b in blocks:
        bid = b["id"]
        info = block_map.get(bid)
        secs = info["section_ids"] if info else []
        if not secs:
            unassigned_ids.append(bid)
            b["candidate_sections"] = []
            b["classification_score"] = 0.0
            b["confidence"] = 0
            b["status"] = "unassigned"
            if bid not in block_map:
                block_map[bid] = {
                    "block_id": bid,
                    "section_ids": [],
                    "candidate_sections": [],
                    "classification_score": 0.0,
                    "confidence": 0,
                    "status": "unassigned",
                    "detected_heading": b.get("detected_heading", ""),
                    "reason": "Not assigned to any template section",
                }
        else:
            conf = info["confidence"]
            cands = [{"section_id": sid, "label": sec_label_map.get(sid, sid), "score": float(conf)} for sid in secs]
            b["candidate_sections"] = cands
            b["classification_score"] = float(conf)
            b["confidence"] = conf
            b["status"] = "duplicate" if len(secs) > 1 else "assigned"
            info["candidate_sections"] = cands
            info["classification_score"] = float(conf)
            info["status"] = b["status"]
            info["detected_heading"] = b.get("detected_heading", "")
            for sid in secs:
                assignments[sid].append(bid)
            if len(secs) > 1:
                duplicates.append({
                    "block_id": bid,
                    "section_ids": secs,
                    "text_preview": b["text"][:160],
                })

    return {
        "block_map": block_map,
        "assignments": assignments,
        "unassigned_ids": unassigned_ids,
        "ambiguous_ids": [],
        "duplicates": duplicates,
        "batch_count": len(batches),
        "mode_used": "smart",
        "all_blocks_accounted": True,
    }


def classify_source_blocks_manual(blocks: list[dict], template: dict) -> dict:
    """
    Manual Mode: zero automatic classification and zero external AI calls.
    Leaves all extracted blocks in unassigned_ids for user drag-and-drop placement.
    """
    assignments = {s["id"]: [] for s in template.get("sections", [])}
    block_map = {}
    unassigned_ids = []
    for blk in blocks:
        bid = blk["id"]
        unassigned_ids.append(bid)
        blk["candidate_sections"] = []
        blk["classification_score"] = 0.0
        blk["confidence"] = 0
        blk["status"] = "unassigned"
        block_map[bid] = {
            "block_id": bid,
            "section_ids": [],
            "candidate_sections": [],
            "classification_score": 0.0,
            "confidence": 0,
            "status": "unassigned",
            "detected_heading": blk.get("detected_heading", ""),
            "reason": "Manual mode — drag or assign to a template section",
        }
    return {
        "block_map": block_map,
        "assignments": assignments,
        "unassigned_ids": unassigned_ids,
        "ambiguous_ids": [],
        "duplicates": [],
        "batch_count": 0,
        "mode_used": "manual",
        "all_blocks_accounted": True,
    }


def _block_to_html(block: dict, section_id: str) -> str:
    """Render a verbatim source block into clean HTML with non-intrusive traceability attrs."""
    bid = html_mod.escape(str(block.get("id") or ""))
    src = html_mod.escape(str(block.get("filename") or block.get("source_file") or "Notes"))
    page = int(block.get("page") or 1)
    sec = html_mod.escape(section_id)
    text = str(block.get("text") or "").strip()

    # Preserve simple bullet/numbered lines verbatim inside <p> with <br>
    escaped = html_mod.escape(text).replace("\n", "<br>")
    return (
        f'<p class="structured-block" data-block-id="{bid}" '
        f'data-source="{src}" data-page="{page}" data-section="{sec}">{escaped}</p>'
    )


def assemble_structured_document(
    template: dict,
    blocks: list[dict],
    mapping_result: dict,
    title: str | None = None,
) -> dict:
    """
    Assemble the document strictly on the backend using original source blocks
    and deterministic template sections. Marks missing sections explicitly.
    """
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
                html_parts.append(_block_to_html(blk, sid))
                if sid == "references":
                    for line in blk["text"].splitlines():
                        if line.strip():
                            detected_references.append(line.strip())
        else:
            req_tag = "Required" if sec.get("required") else "Optional"
            missing_sections.append({
                "id": sid,
                "label": label,
                "required": bool(sec.get("required")),
            })
            html_parts.append(
                f'<p class="missing-placeholder" data-missing-section="{html_mod.escape(sid)}">'
                f'[MISSING: {html_mod.escape(label)} ({req_tag}) — No source content mapped to this section.]'
                f'</p>'
            )

    # Also detect reference-like lines from any block if references section had none
    if not detected_references:
        ref_re = re.compile(r"^(?:\[\d+\]|\d+\.\s+.+\(\d{4}\)|.+\(\d{4}\)\.)", re.MULTILINE)
        for b in blocks:
            for m in ref_re.findall(b["text"]):
                if m.strip() and m.strip() not in detected_references:
                    detected_references.append(m.strip()[:240])

    assembled_html = "\n".join(html_parts)
    validation = validate_structured_document(template, blocks, mapping_result, assembled_html)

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
        "latency_ms": mapping_result.get("latency_ms", 0.0),
        "all_blocks_accounted": bool(mapping_result.get("all_blocks_accounted", True)),
        "validation": validation,
    }
