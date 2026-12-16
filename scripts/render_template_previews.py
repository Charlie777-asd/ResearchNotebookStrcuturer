"""Regenerate first-page previews from locally authored content and the PDF exporter."""

from pathlib import Path

import fitz
from PIL import Image

from server import _build_pdf_bytes
from templates_library import get_template


def main():
    root = Path(__file__).resolve().parents[1] / "static" / "images" / "templates"
    body = ('<h1 data-document-title="true">Measuring Water Quality Across Sites</h1>'
            '<p style="text-align:center">Example author<br>Example department</p>'
            '<h2>Abstract</h2><p>This sample page shows the template’s body text, headings and spacing. '
            'It contains no research findings or citations.</p>'
            '<h2>Method</h2><p>The layout sample shows how text flows across the available '
            'page width, wraps within margins and continues after a section heading.</p>')
    body += "<p>Each paragraph demonstrates one visual pattern. The example records no measurements, claims or conclusions.</p>" * 9
    for template_id in ("ieee", "apa"):
        config = get_template(template_id)
        data = _build_pdf_bytes("Sample page", template_id, body, {"include_toc":False}, config)
        with fitz.open(stream=data, filetype="pdf") as pdf:
            pix = pdf[0].get_pixmap(matrix=fitz.Matrix(.52, .52), alpha=False)
            image = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
            image.save(root / f"{template_id}.webp", quality=86)


if __name__ == "__main__":
    main()
