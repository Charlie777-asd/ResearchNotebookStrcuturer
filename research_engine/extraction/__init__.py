"""Unified document extraction facade for RLE."""

from research_engine.extraction.pdf_extractor import extract_pdf
from research_engine.extraction.docx_extractor import extract_docx
from research_engine.extraction.text_extractor import extract_text_format
from research_engine.extraction.ocr_extractor import is_tesseract_available
from research_engine.extraction.table_image_extractor import classify_element_type

__all__ = [
    "extract_pdf",
    "extract_docx",
    "extract_text_format",
    "is_tesseract_available",
    "classify_element_type",
]
