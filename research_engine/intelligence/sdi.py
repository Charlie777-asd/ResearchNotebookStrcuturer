"""Structured Document Intelligence (SDI) canonical representation.

SDI is the single authoritative document representation used by every
STRUCTURA surface: homepage structuring, editor structuring, manual
organization, Preserve & Format, Ask/Plan, Research DNA, citations, source
compare, template mapping and exports.

The representation is intentionally additive: it wraps the existing RLE block
dicts instead of replacing them, so native content, provenance and editor
behaviour are preserved.
"""

from __future__ import annotations

import re

from research_engine.intelligence.academic_roles import ACADEMIC_ROLES
from research_engine.validation.source_ledger import exact_duplicate_ids
from research_engine.intelligence.evidence_index import build_evidence_index

SCHEMA_VERSION = "sdi-1"
SEMANTIC_SCHEMA_VERSION = "academic-1"

CONTENT_TYPES = {
    "paragraph",
    "heading",
    "section_heading",
    "document_title",
    "table",
    "table_caption",
    "equation",
    "figure",
    "figure_caption",
    "caption",
    "reference",
    "references",
    "review_item",
    "list", "list_item",
    "code", "algorithm", "ocr_text", "document_front", "publication_metadata",
    "page_header", "page_footer", "author", "affiliation", "citation",
}

# Template section id -> canonical academic role.
SECTION_ROLE_MAP: dict[str, str] = {
    "abstract": "background_motivation",
    "executive_summary": "background_motivation",
    "keywords": "background_motivation",
    "introduction": "background_motivation",
    "problem_statement": "background_motivation",
    "case_context": "background_motivation",
    "objectives": "research_objectives",
    "related_work": "literature_related_work",
    "search_strategy": "literature_related_work",
    "taxonomy": "literature_related_work",
    "research_gaps": "literature_related_work",
    "methodology": "architecture_implementation",
    "experimental_setup": "training_experimental_procedure",
    "results": "experimental_results",
    "discussion": "interpretation",
    "conclusion": "conclusion",
    "acknowledgements": "non_academic",
    "references": "references",
    "appendix": "non_academic",
    "title_meta": "non_academic",
}

# Evidence-role hints (from research_evidence) -> canonical academic role.
EVIDENCE_ROLE_MAP: dict[str, str] = {
    "introduction": "background_motivation",
    "objectives": "research_objectives",
    "related_work": "literature_related_work",
    "methodology": "architecture_implementation",
    "experimental_setup": "training_experimental_procedure",
    "results": "experimental_results",
    "discussion": "interpretation",
    "conclusion": "conclusion",
    "references": "references",
    "administrative": "non_academic",
    "missing": "non_academic",
    "conflict": "interpretation",
    "instruction": "non_academic",
}

_CONTENT_TYPE_ROLE = {
    "document_title": "title",
    "table": "experimental_results",
    "table_caption": "experimental_results",
    "figure": "experimental_results",
    "figure_caption": "experimental_results",
    "equation": "architecture_implementation",
    "references": "references",
    "reference": "references",
}


def _canonical_content_type(block: dict) -> str:
    ctype = str(block.get("content_type") or "paragraph").strip().lower()
    if ctype in CONTENT_TYPES:
        return ctype
    if ctype in {"title", "document_title"}:
        return "document_title"
    if ctype in {"header", "footer", "page_header", "page_footer"}:
        return "paragraph"
    return "paragraph"


def _academic_role(block: dict, section_id: str | None) -> tuple[str, str]:
    """Return (canonical role, evidence source)."""
    ctype = _canonical_content_type(block)
    if ctype in _CONTENT_TYPE_ROLE:
        return _CONTENT_TYPE_ROLE[ctype], "content_type"
    evidence_role = str(block.get("evidence_role") or "").strip().lower()
    if evidence_role in EVIDENCE_ROLE_MAP:
        return EVIDENCE_ROLE_MAP[evidence_role], "evidence_role"
    if section_id and section_id in SECTION_ROLE_MAP:
        return SECTION_ROLE_MAP[section_id], "section_mapping"
    text = str(block.get("text") or "").lower()
    if re.search(r"\b(?:receipt|meeting invitation|reminder|unrelated attachment|administrative note)\b", text):
        return "non_academic", "text_cue"
    if re.search(r"\b(?:limitation|limited to|threat to validity)\b", text):
        return "limitations", "text_cue"
    if re.search(r"\bfuture (?:work|research|directions)\b", text):
        return "future_work", "text_cue"
    if re.search(r"\b(?:in conclusion|to conclude|conclusion)\b", text):
        return "conclusion", "text_cue"
    return "background_motivation", "fallback"


def _provenance(block: dict) -> dict:
    meta = block.get("metadata") if isinstance(block.get("metadata"), dict) else {}
    return {
        "filename": block.get("filename") or block.get("source_file") or "",
        "source_document_id": block.get("doc_id"),
        "source_identity": block.get("source_identity"),
        "source_position": block.get("source_position"),
        "location": block.get("source_location"),
        "bounding_box": meta.get("bbox"),
        "source_rectangles": meta.get("source_rects"),
        "page": block.get("page"),
        "source_index": block.get("source_index"),
        "source_body_index": meta.get("source_body_index"),
        "source_parent_id": meta.get("source_parent_id"),
        "source_parent_identity": meta.get("source_parent_identity"),
        "source_text_range": meta.get("source_text_range"),
        "asset_hash": meta.get("asset_hash"),
    }


def _context_links(blocks: list[dict]) -> dict[str, list[str]]:
    """Link source-local, explicitly named objects or direct definitions."""
    links: dict[str, list[str]] = {}
    marker = re.compile(r"\b(table|fig(?:ure)?\.?|equation|eq\.?)\s*\(?(\d+(?:[.\-]\d+)*)", re.I)

    def object_label(text):
        match = marker.search(str(text or ""))
        if not match:
            return None
        family = "table" if match[1].lower() == "table" else "figure" if match[1].lower().startswith("fig") else "equation"
        return family, match[2]

    def same_scope(a, b):
        fields = ("doc_id", "source_index", "filename", "source_file")
        if any(a.get(field) != b.get(field) for field in fields if a.get(field) and b.get(field)):
            return False
        ah, bh = a.get("detected_heading"), b.get("detected_heading")
        return not (ah and bh and ah != bh)

    def link(a, b):
        left, right = a.get("id"), b.get("id")
        if left and right and left != right and same_scope(a, b):
            for key, value in ((left, right), (right, left)):
                neighbors = links.setdefault(key, [])
                if value not in neighbors:
                    neighbors.append(value)

    lookup = {block.get("id"): block for block in blocks if isinstance(block, dict)}
    for i, obj in enumerate(blocks):
        if not isinstance(obj, dict):
            continue
        metadata = obj.get("metadata") or {}
        if isinstance(metadata, dict):
            for related in metadata.get("related_block_ids") or ():
                if related in lookup:
                    link(obj, lookup[related])
        kind = obj.get("content_type")
        if kind not in {"figure", "table", "equation", "figure_caption", "table_caption"}:
            continue
        label = object_label(obj.get("caption_text") or obj.get("text"))
        for j in range(max(0, i - 2), min(len(blocks), i + 3)):
            other = blocks[j]
            if j == i or not isinstance(other, dict) or not same_scope(obj, other):
                continue
            other_kind = other.get("content_type")
            other_text = str(other.get("text") or "")
            if label and label == object_label(other.get("caption_text") or other_text):
                if other_kind not in {"heading", "section_heading", "document_title"}:
                    link(obj, other)
            elif kind in {"figure", "table"} and other_kind == kind + "_caption" and abs(j - i) == 1:
                if not label or not object_label(other_text):
                    # An adjacent caption between two plausible objects is ambiguous.
                    rivals = [blocks[k] for k in (j - 1, j + 1) if 0 <= k < len(blocks) and k != i]
                    if not any(isinstance(r, dict) and r.get("content_type") == kind and same_scope(other, r) for r in rivals):
                        link(obj, other)
            elif kind == "equation" and j == i + 1 and other_kind in {None, "paragraph"}:
                if re.match(r"^\s*(?:where|here[, :])\s+.+?\b(?:denotes|represents|is (?:defined as|the))\b", other_text, re.I):
                    link(obj, other)
    return links


def _relationships(
    block: dict,
    section_id: str | None,
    evidence_ids: list[str],
    duplicate_of: str | None,
    links: dict[str, list[str]] | None = None,
) -> dict:
    meta = block.get("metadata") if isinstance(block.get("metadata"), dict) else {}
    related = list(meta.get("related_block_ids") or [])
    for related_id in (links or {}).get(str(block.get("id") or ""), []):
        if related_id not in related:
            related.append(related_id)
    return {
        "section_id": section_id,
        "evidence_ids": evidence_ids,
        "duplicate_of": duplicate_of,
        "related_block_ids": related,
        "table_cells": bool(block.get("table_cells")),
        "caption_text": bool(block.get("caption_text")),
    }


def build_sdi(blocks: list[dict], template: dict | None, mapping_result: dict | None) -> dict:
    """Build the canonical SDI document from RLE blocks + mapping result."""
    mapping_result = mapping_result or {}
    block_map = mapping_result.get("block_map") or {}
    usable_blocks = [block for block in blocks if isinstance(block, dict) and block.get("id")]
    inferred = {}
    if usable_blocks and not any(isinstance(entry, dict) and "primary_role" in entry for entry in block_map.values()):
        from research_engine.intelligence.section_classifier import infer_academic_roles

        inferred = {block["id"]: decision for block, decision in zip(usable_blocks, infer_academic_roles(usable_blocks))}
    duplicates = mapping_result.get("duplicates") or []
    confirmed_duplicates = exact_duplicate_ids(blocks, duplicates)
    duplicate_of = {
        str(item.get("block_id")): str(item.get("duplicate_of"))
        for item in duplicates
        if str(item.get("block_id")) in confirmed_duplicates
    }

    evidence = build_evidence_index(blocks or [])
    evidence_by_block: dict[str, list[str]] = {}
    for record in evidence:
        evidence_by_block.setdefault(str(record.get("source_block_id")), []).append(str(record.get("evidence_id")))
    links = _context_links(blocks or [])

    sdi_blocks: list[dict] = []
    review_items: list[dict] = []
    destinations: dict[str, str] = {}
    for order, block in enumerate(blocks or []):
        if not isinstance(block, dict):
            continue
        bid = str(block.get("id") or "")
        if not bid:
            continue
        info = {**inferred.get(bid, {}), **(block_map.get(bid) or {})}
        section_ids = info.get("section_ids") or []
        section_id = section_ids[0] if section_ids else block.get("assigned_section")
        role, role_source = _academic_role(block, section_id)
        role = info.get("academic_role", role)
        role_source = info.get("role_source", role_source)
        kind = _canonical_content_type(block)
        metadata = block.get("metadata") or {}
        native_fields = tuple(key for key in ("formula", "table_cells", "rows", "image_data", "caption_text")
                              if block.get(key) or metadata.get(key))
        status = info.get("status", block.get("status", "unassigned"))
        # Every source block gets an auditable destination.
        if duplicate_of.get(bid):
            destination = "duplicate"
        elif block.get("source_only"):
            destination = "source_only"
        elif kind in {"publication_metadata", "document_front", "author", "affiliation"} or section_id == "publication_metadata":
            destination = "metadata"
        elif kind == "document_title":
            destination = "manuscript"
        elif block.get("review_only") or status in {"unassigned", "ambiguous"}:
            destination = "review"
        elif section_id:
            destination = "manuscript"
        else:
            destination = "review"
        destinations[bid] = destination
        if destination in {"review", "duplicate"}:
            review_items.append(
                {
                    "block_id": bid,
                    "text": str(block.get("text") or ""),
                    "kind": "duplicate" if destination == "duplicate" else "review",
                    "reason": (
                        f"Duplicate of {duplicate_of.get(bid)}"
                        if destination == "duplicate"
                        else (block.get("review_reason") or info.get("reason") or "Unassigned source content")
                    ),
                }
            )
        sdi_blocks.append(
            {
                "source_id": bid,
                "content_type": kind,
                "source_order": order,
                "source_section": block.get("detected_heading") or "",
                "heading_level": block.get("heading_level"),
                "native_object": {"source_block_id": bid, "fields": native_fields} if native_fields else None,
                "academic_role": role,
                "primary_role": info.get("primary_role", role),
                "secondary_roles": info.get("secondary_roles") or [],
                "role_candidates": info.get("role_candidates") or [],
                "classification_backend": info.get("classification_backend"),
                "confidence_kind": info.get("confidence_kind", "legacy_score"),
                "statements": info.get("statements") or [],
                "scientific_context": {key: info[key] for key in ("scope", "finding_stage", "negation_present", "uncertainty_present") if key in info},
                "role_source": role_source,
                "section_id": section_id,
                "confidence": info.get("confidence", block.get("confidence", 0)),
                "classification_score": info.get("classification_score", block.get("classification_score", 0.0)),
                "status": status,
                "destination": destination,
                "evidence": {
                    "detected_heading": block.get("detected_heading") or "",
                    "reasons": info.get("reason") or "",
                    "content_type": block.get("content_type") or "paragraph",
                    "review_reason": block.get("review_reason") or "",
                },
                "relationships": _relationships(
                    block, section_id, evidence_by_block.get(bid, []), duplicate_of.get(bid), links
                ),
                "provenance": _provenance(block),
                "text": str(block.get("text") or ""),
            }
        )

    # Section completeness / ordering is derived from the template, never fabricated.
    sections = []
    assignments = mapping_result.get("assignments") or {}
    for section in (template or {}).get("sections", []):
        sid = section.get("id")
        sections.append(
            {
                "section_id": sid,
                "label": section.get("label"),
                "required": bool(section.get("required")),
                "role": SECTION_ROLE_MAP.get(sid, "background_motivation"),
                "block_ids": list(assignments.get(sid) or []),
                "present": bool(assignments.get(sid)),
            }
        )

    destination_counts: dict[str, int] = {}
    for destination in destinations.values():
        destination_counts[destination] = destination_counts.get(destination, 0) + 1

    return {
        "schema_version": SCHEMA_VERSION,
        "semantic_schema_version": SEMANTIC_SCHEMA_VERSION,
        "blocks": sdi_blocks,
        "sections": sections,
        "evidence": evidence,
        "review": {
            "unassigned_ids": list(mapping_result.get("unassigned_ids") or []),
            "ambiguous_ids": list(mapping_result.get("ambiguous_ids") or []),
            "duplicates": duplicates,
            "items": review_items,
        },
        "destinations": destinations,
        "destination_counts": destination_counts,
        "all_blocks_accounted": (
            len(destinations) == len([b for b in (blocks or []) if isinstance(b, dict) and b.get("id")])
            and bool(mapping_result.get("all_blocks_accounted", True))
        ),
    }


def attach_sdi(blocks: list[dict], template: dict | None, mapping_result: dict) -> dict:
    """Attach the SDI record to each block and return the document SDI."""
    sdi = build_sdi(blocks, template, mapping_result)
    by_id = {record["source_id"]: record for record in sdi["blocks"]}
    for block in blocks or []:
        if isinstance(block, dict) and block.get("id") in by_id:
            block["sdi"] = by_id[block["id"]]
    return sdi
