# Release preparation

## Local installation

Use Python 3.11 and Node.js 22 or newer. From the repository root, run:

```text
python -m pip install -r requirements.txt
npm ci --prefix frontend/casual-docs
npm run build --prefix frontend/casual-docs
python server.py
```

Open `http://127.0.0.1:5050`. Copy `.env.example` to `.env` for explicit settings. Run `python scripts/run_regressions.py`. The [regression guide](REGRESSION.md) describes the optional Chrome harness and source fixtures.

## Release checklist

- Run the automated suite and inspect the native PDF and DOCX samples, source links, page boundaries and the five additional export formats.
- Test the hosted configuration on Linux at the actual memory and CPU limits. The defaults are one parser job at a time, 20 files per upload, 50 MiB combined, 100 aggregate PDF pages, adaptive work units per document, 250 MB worker and 430 MB service limits, 16 MiB of serialized result data and a 300-second parser deadline. PDF work units account for page area and raster pixels. Adjust `RESEARCH_MAX_PDF_PAGES` and `RESEARCH_PDF_WORK_UNITS` within the documented code bounds after measurement. The parser also enforces individual page and image safety limits.
- Confirm a PyMuPDF distribution route and audit the release package's corresponding source, license notices, fonts, image rights and bundled dependency notices. Keep private fixtures and generated research exports out of the release archive.

The local release checks passed 59 Python and 11 JavaScript tests. Chrome exported the complete CMDS paper in all seven formats. Independent inspection found all 33 source internal destinations in both native PDF routes and in the Word package, including the four previously missing Word-to-PDF links. All four reconstructed figures and captions shared pages in the new PDF and shared paragraphs with `keepLines` in its DOCX. The hosted profile was exercised locally with the 13-page source and has not been deployed.

## Licensing decision

PyMuPDF is offered under AGPLv3 or commercial terms. The zero-fee route requires the owner's approval and a confirmed AGPL-compliant distribution plan for the covered work, including the license and notices, corresponding source, and the applicable network source offer. Obtain written confirmation of the applicable obligations before public distribution. A commercial Artifex agreement is the alternative if the covered application must stay closed. No project license or dependency was changed. [PyMuPDF licensing](https://pymupdf.io/licensing) · [GNU AGPLv3](https://www.gnu.org/licenses/agpl-3.0.html)

| Component | License or packaging item |
| --- | --- |
| Backend | Flask, python-dotenv, lxml, pypdf, scikit-learn, SciPy, NetworkX and psutil use BSD-family terms. Flask-CORS, python-docx, Beautiful Soup, charset-normalizer, pdfplumber and RapidFuzz use MIT terms. Pillow uses MIT-CMU. Rank-BM25 uses Apache 2.0. NumPy includes notices for bundled code. Waitress uses ZPL 2.1 and Gunicorn uses MIT. |
| Editor and preview | Casual Docs repository Apache 2.0 and upstream editor MIT. React, ProseMirror, KaTeX, esbuild and Papa Parse use MIT terms. PDF.js, Tesseract.js and the English tessdata-fast weights use Apache 2.0. Preserve the bundled PDF.js third-party and font notices. |
| Citations and assets | Citation.js uses MIT. Preserve the existing citeproc-js CPAL 1.0 option and CSL styles' CC BY-SA 3.0 attribution. Material Symbols use Apache 2.0. Confirm redistribution rights for repository-specific images and templates. |
| STRUCTURA type | Fraunces, Manrope, IBM Plex Mono and STIX Two Math are self-hosted under the SIL Open Font License 1.1. Keep the four notices alongside the font binaries in `static/fonts/`. |
| Optional extraction | Camelot uses MIT. PDFium bindings ship under Apache 2.0 or BSD-3-Clause with native third-party notices. Keep optional components out of the base release unless needed. |

See the [editor notices](frontend/casual-docs/licenses/NOTICE.txt), [citation notices](frontend/casual-docs/licenses/CITATIONS-NOTICE.txt) and local `static/pdf-tools` notices. Inspect the final environment's transitive notices and binary distributions before publishing.

## Known limits

- Unfamiliar PDF equations retain source-linked fragments for review. Native Word retains its supported OMML. PDF is fixed layout. RTF, Markdown, HTML, LaTeX and TXT preserve subsets of the scientific document. TXT emits tab-separated table columns with empty merge positions. LaTeX exports text and supported expressions without bundling image files.
- Reconstructed figures and associated captions travel as one pagination unit. Opening an existing Word file in Preserve & Format retains the author's original package and layout. Oversized exhibits, unassociated captions and unusual Word floating objects need source review.
- Internal links can be restored only when the document contains a verified source destination. Broken or ambiguous original anchors require review. The local tests do not establish production hosting compatibility.
