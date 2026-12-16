"""OCR availability inspection and optional scanned-PDF fallback handler."""

from __future__ import annotations

from collections import defaultdict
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

        area = max(1.0, float(page.rect.width) * float(page.rect.height))
        dpi = max(1, min(200, int(72 * (4_000_000 / area) ** 0.5)))
        pix = page.get_pixmap(dpi=dpi)
        with Image.open(io.BytesIO(pix.tobytes("png"))) as image:
            words = pytesseract.image_to_data(image, output_type=pytesseract.Output.DICT, timeout=8)
        return _readable_lines(words)
    except Exception as exc:
        return "", f"OCR fallback failed cleanly: {type(exc).__name__}"


def _readable_lines(data: dict) -> tuple[str, str | None]:
    lines = defaultdict(list)
    characters = reliable_characters = 0
    for i, word in enumerate(data["text"]):
        word = word.strip()
        if not word:
            continue
        length = sum(char.isalnum() for char in word)
        characters += length
        if float(data["conf"][i]) >= 65:
            reliable_characters += length
        key = tuple(data[field][i] for field in ("block_num", "par_num", "line_num"))
        lines[key].append(word)
    if not characters or reliable_characters / characters < 0.80:
        return "", "OCR did not recover sufficiently reliable text; compare the preserved page image."
    return "\n".join(" ".join(words) for words in lines.values()), None
