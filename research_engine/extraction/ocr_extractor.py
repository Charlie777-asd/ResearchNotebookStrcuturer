"""OCR availability inspection and optional scanned-PDF fallback handler."""

from __future__ import annotations

import shutil


def is_tesseract_available() -> bool:
    """Return True only when both Tesseract executable and pytesseract are present."""
    if not shutil.which("tesseract"):
        return False
    try:
        import pytesseract  # noqa: F401
        return True
    except ImportError:
        return False


def ocr_pdf_page(page) -> tuple[str, str | None]:
    """
    Attempt OCR on an image-only PDF page if Tesseract + pytesseract are installed.
    Returns (extracted_text, warning_or_none).
    """
    if not is_tesseract_available():
        return "", (
            "Scanned or image-only PDF page detected, and Tesseract OCR is not installed on this system. "
            "No text layer could be recovered; supply an OCR-processed PDF or paste the text directly."
        )
    try:
        import io
        from PIL import Image
        import pytesseract

        pix = page.get_pixmap(dpi=200)
        img = Image.open(io.BytesIO(pix.tobytes("png")))
        txt = pytesseract.image_to_string(img) or ""
        return txt.strip(), None if txt.strip() else "OCR ran on scanned page but produced no readable text."
    except Exception as exc:
        return "", f"OCR fallback failed cleanly: {type(exc).__name__}"
