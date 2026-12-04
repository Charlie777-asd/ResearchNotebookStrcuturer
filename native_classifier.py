"""
native_classifier.py — Canonical Compatibility Facade over RLE (`research_engine`).

All classification, heading detection, duplicate detection, and document validation
now execute through the modular Research Language Engine (`research_engine`).
Zero external AI API dependencies.
"""

from __future__ import annotations

from research_engine.intelligence.heading_detector import detect_heading, normalize_heading_text
from research_engine.intelligence.section_classifier import (
    CANONICAL_PROFILES,
    classify_blocks_rle,
    detect_duplicate_blocks,
    resolve_section_roles,
)
from research_engine.validation.validators import validate_document


def detect_block_heading(text: str) -> tuple[str, bool]:
    """Return `(heading_display, is_heading_only)` via RLE multi-signal heading detector."""
    hd, is_only, _ = detect_heading(text)
    return hd, is_only


def classify_source_blocks_native(
    blocks: list[dict],
    template: dict,
    config: dict | None = None,
) -> dict:
    """Delegate directly to RLE's 8-stage hybrid classification pipeline (MiniLM + Rules + TF-IDF)."""
    return classify_blocks_rle(blocks, template, config=config)


def validate_structured_document(
    template: dict,
    blocks: list[dict] | None = None,
    mapping_result: dict | None = None,
    html_content: str = "",
) -> dict:
    """Delegate directly to RLE's native structural, hierarchy, duplicate, and reference validator."""
    return validate_document(template, blocks, mapping_result, html_content)


__all__ = [
    "CANONICAL_PROFILES",
    "classify_source_blocks_native",
    "detect_block_heading",
    "detect_duplicate_blocks",
    "normalize_heading_text",
    "resolve_section_roles",
    "validate_structured_document",
]
