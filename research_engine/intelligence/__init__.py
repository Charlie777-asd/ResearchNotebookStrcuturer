"""RLE intelligence package exports."""

from research_engine.intelligence.heading_detector import detect_heading, normalize_heading_text, match_heading_role
from research_engine.intelligence.semantic_encoder import SemanticEncoder, pairwise_cosine
from research_engine.intelligence.keyword_extractor import extract_keywords
from research_engine.intelligence.summarizer import extractive_summarize
from research_engine.intelligence.model_interface import MODEL_MANAGER, ModelManager
from research_engine.intelligence.section_classifier import (
    CANONICAL_PROFILES,
    classify_blocks_rle,
    detect_duplicate_blocks,
    resolve_section_roles,
)

__all__ = [
    "CANONICAL_PROFILES",
    "SemanticEncoder",
    "ModelManager",
    "MODEL_MANAGER",
    "classify_blocks_rle",
    "detect_duplicate_blocks",
    "detect_heading",
    "extract_keywords",
    "extractive_summarize",
    "match_heading_role",
    "normalize_heading_text",
    "pairwise_cosine",
    "resolve_section_roles",
]
