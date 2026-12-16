"""
structuring_engine.py — Source-Preserving RLE Structuring Facade.

Delegates block extraction, RLE hybrid classification, manual review assignment,
and deterministic template-based document assembly cleanly to `research_engine`.
Zero Gemini or external LLM inference dependency.
"""

from __future__ import annotations

from research_engine.intelligence.section_classifier import classify_blocks_rle
from research_engine.retrieval.chunk_manager import build_source_blocks
from research_engine.structuring.document_builder import build_structured_document


def extract_source_blocks(sources: list[dict] | None = None, raw_text: str = "") -> list[dict]:
    """Extract uniquely identified RLE ContentBlocks preserving verbatim source content and metadata."""
    return build_source_blocks(sources=sources, raw_text=raw_text)


def classify_source_blocks_rle(blocks: list[dict], template: dict) -> dict:
    """Run deterministic RLE 8-stage classification with zero external API access."""
    return classify_blocks_rle(blocks, template)


def classify_source_blocks_manual(blocks: list[dict], template: dict) -> dict:
    """Manual Mode: keep every source block in unassigned_ids for user assignment."""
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
        blk["review_required"] = True
        block_map[bid] = {
            "block_id": bid,
            "section_ids": [],
            "candidate_sections": [],
            "classification_score": 0.0,
            "confidence": 0,
            "status": "unassigned",
            "detected_heading": blk.get("detected_heading", ""),
            "reason": "Manual mode — assign to a template section",
        }
    return {
        "block_map": block_map,
        "assignments": assignments,
        "unassigned_ids": unassigned_ids,
        "ambiguous_ids": [],
        "duplicates": [],
        "batch_count": 0,
        "mode_used": "manual",
        "engine_name": "Manual Assignment",
        "all_blocks_accounted": True,
    }


def assemble_structured_document(
    template: dict,
    blocks: list[dict],
    mapping_result: dict,
    title: str | None = None,
) -> dict:
    """Assemble final structured document deterministically preserving 100% of extracted blocks."""
    return build_structured_document(template, blocks, mapping_result, title=title)
