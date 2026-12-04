"""
research_engine — Independent Research Language Engine (RLE) & Native AI Dock Suite.

Zero external AI API / Gemini inference dependency.
"""

from research_engine.config import FIXED_MODELS_REGISTRY
from research_engine.extraction import extract_pdf, extract_docx, extract_text_format, is_tesseract_available
from research_engine.intelligence import MODEL_MANAGER, classify_blocks_rle, detect_duplicate_blocks, detect_heading
from research_engine.retrieval import HybridContextRetriever, build_source_blocks, indexable_chunks_from_editor
from research_engine.structuring import build_structured_document, analyze_references
from research_engine.validation import validate_document
from research_engine.assistant import (
    COMING_SOON_AGENT_SPEC,
    EXTERNAL_WORKSPACES,
    FUTURE_PROVIDERS,
    answer_question,
    generate_improvement_plan,
)

__all__ = [
    "COMING_SOON_AGENT_SPEC",
    "EXTERNAL_WORKSPACES",
    "FIXED_MODELS_REGISTRY",
    "FUTURE_PROVIDERS",
    "HybridContextRetriever",
    "MODEL_MANAGER",
    "analyze_references",
    "answer_question",
    "build_source_blocks",
    "build_structured_document",
    "classify_blocks_rle",
    "detect_duplicate_blocks",
    "detect_heading",
    "extract_docx",
    "extract_pdf",
    "extract_text_format",
    "generate_improvement_plan",
    "indexable_chunks_from_editor",
    "is_tesseract_available",
    "validate_document",
]
