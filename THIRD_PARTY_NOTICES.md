# Third-Party Licenses & Attribution Notices — STRUCTURA

STRUCTURA is released under the **GNU Affero General Public License v3.0 (AGPLv3)** (see [`LICENSE`](LICENSE)).  
Corresponding Source Repository: <https://github.com/Charlie777-asd/ResearchNotebookStrcuturer>

## 1. Python Backend Dependencies (`requirements.txt`)
| Component | Version | License | Role / Preservation Notes |
|---|---:|---|---|
| **PyMuPDF** (`fitz`) | 1.28.0 | **GNU AGPLv3** / Artifex Commercial | PDF extraction, rendering, and paginated PDF export; retains producer & AGPL obligations cleanly under STRUCTURA's AGPLv3 release. |
| **ONNX Runtime** | 1.32.0 | MIT License | CPU-only INT8 semantic inference |
| **python-docx** | 1.2.0 | MIT License | Native OOXML `.docx` reading and export |
| **Flask** | 3.1.3 | BSD-3-Clause | Web application server & WSGI app |
| **BeautifulSoup4** | 4.15.0 | MIT License | HTML parsing and sanitization |
| **tokenizers** | 0.23.3 | Apache-2.0 | Fast HuggingFace BGE tokenizer |
| **numpy** | 2.4.6 | BSD-3-Clause | Vector math & linear classification head |
| **rapidfuzz** | 3.14.7 | MIT License | Duplicate block similarity matching |
| **psutil** | 7.2.2 | BSD-3-Clause | Runtime memory telemetry |

## 2. Frontend & Document Editor Assets
- **Casual Editor (`@casualoffice/docs` v1.4.2):** Apache-2.0 with inlined `docx-editor/` (MIT License, Copyright 2024 EigenPal / 2026 Casual Editor contributors), React 18.3.1 (MIT), ProseMirror (MIT), KaTeX 0.17.0 (MIT). Full notice preserved at `static/casual-docs/dist/licenses/NOTICE.txt` and `frontend/casual-docs/licenses/NOTICE.txt`.
- **Citation Engine (`@citation-js/*` v0.7.21 + citeproc-js + CSL):** Open-source notices preserved at `static/casual-docs/dist/licenses/CITATIONS-NOTICE.txt`.
- **PDF.js & WebAssembly codecs:** Apache-2.0 / permissive notices preserved under `static/pdf-tools/pdfjs/` (`LICENSE`, `LICENSE_QCMS`, `LICENSE_OPENJPEG`, `LICENSE_JBIG2`, `LICENSE_QUICKJS`, `LICENSE_FOXIT`, `LICENSE_LIBERATION`).
- **Tesseract.js (optional client OCR):** Apache-2.0 / MIT notices preserved under `static/pdf-tools/ocr/`.
- **Fonts (`static/fonts/` & Material Symbols):** Bundled local font & icon licenses retained alongside distribution.

## 3. Research Models & Training Data Rights
- **Semantic Encoder (`BAAI/bge-small-en-v1.5` INT8 ONNX, 32.241 MB):** MIT License (`models/bge-small-en-v1.5/config.json`, `tokenizer.json`). Quantized locally for CPU inference; zero runtime weights downloaded from external servers.
- **Academic Classifier Weights (`models/academic_classifier.json`, 0.038 MB):** Linear head weights generated in-repo (`scripts/train_academic_classifier.py`) over **PubMed RCT** (`data/pubmed_rct/`), which is excluded from runtime production packaging and retains attribution to Dernoncourt & Lee (2017) / NLM public dataset terms.
