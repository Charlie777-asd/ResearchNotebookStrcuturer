# Research Notebook Structurer – Independent RLE Research Workspace

A Google Docs-inspired academic document editor paired with a deterministic academic template library and an independent local **Research Language Engine (`RLE`)** built on Flask, Vanilla JavaScript, PyMuPDF, `python-docx`, and ONNX INT8 semantic retrieval — requiring **zero external AI API keys or cloud LLM billing**.

Research Notebook Structurer is **not** an automated paper generator: manual editing works completely offline, imported documents are preserved verbatim, and research structuring classifies your original source paragraphs with full file/page traceability.

---

## Core Architecture (Zero Cloud AI Dependency)

1. **Research Language Engine (`research_engine/`)**
   - **Extraction (`extraction/`)**: Multi-format parser for PDF (`PyMuPDF` typography + tables + scanned-PDF warnings + optional Tesseract OCR fallback), DOCX (`python-docx` headings/lists/tables/order), TXT, MD, CSV, RTF, and HTML (`BeautifulSoup4` + `charset-normalizer`).
   - **Preprocessing (`preprocessing/`)**: Text normalization, paragraph/sentence segmentation (`spaCy` blank English sentencizer with academic abbreviation guards), and quantitative/citation metadata extraction.
   - **Intelligence (`intelligence/`)**: Deterministic 8-stage section classifier combining heading cues, structural heuristics, domain vocabulary, and local `sentence-transformers/all-MiniLM-L6-v2` quantized ONNX (`model_quint8_avx2.onnx`) embeddings (with automatic TF-IDF fallback if model weights are absent), TextRank summarization, and keyphrase extraction.
   - **Retrieval & Indexing (`retrieval/`)**: Hybrid `BM25Okapi` lexical + ONNX semantic context retriever backed by a bounded SQLite cache (`.rle_cache/`).
   - **Validation (`validation/`)**: Missing required sections, unassigned/ambiguous blocks, `rapidfuzz` duplicate detection, heading hierarchy, caption checks, inline typography consistency, and IEEE/APA citation-vs-reference cross-checks.
   - **Low-Memory Model Manager (`model_interface.py`)**: Sequential exclusivity manager (`n_threads <= 2`, strict RAM safety guard `< 420 MB`) keeping memory low for 4 GB laptops. Note: Optional `Qwen2.5-0.5B-Instruct` GGUF enhancement auto-defers cleanly to Native RLE on incompatible/low-RAM hosts (e.g., < 420 MB free physical RAM or `0xc000001d` CPU instruction mismatch on Zen 1 `AMD Ryzen 3 3250U`).

2. **Integrated AI Dock (`Ask | Plan | Agent | External AI Workspace`)**
   - **Ask Mode**: Document-grounded Q&A citing exact blocks/sections from your live editor document or uploaded sources, with click-to-navigate citations and confirmation-gated Copy/Insert/Append (Ctrl+Z undoable).
   - **Plan Mode**: Validation-grounded categorized improvement checklist (`Critical Issues`, `Recommended Improvements`, `Formatting Improvements`, `Additional Suggestions`) with `Navigate`, `Mark reviewed`, and `Dismiss`.
   - **Agent Mode (Coming Soon)**: Preview card outlining planned multi-step document workflows.
   - **External AI Workspace**: Safe browser links to official `https://chatgpt.com` and `https://gemini.google.com` tabs for side-by-side Split View use without storing API credentials.

3. **Three Workspace Modes & Multi-Format Export**
   - **Blank Document** (`/workspace?mode=blank`)
   - **Structure Research Content** (`Guided 4-Step Workflow` -> RLE Classifier or Drag-and-Drop Manual Mode)
   - **Edit Existing Document** (`/workspace?mode=import`)
   - **Exports**: Authentic OOXML `.docx`, paginated `.pdf`, `.rtf`, `.md`, `.tex`, `.html`, and `.txt`.

---

## Deterministic Academic Template Library

Defined in `templates_library.py`:
- `ieee` — IEEE-Style Research Paper (Letter, 2-column)
- `apa` — APA-Style Academic Paper (Letter, 1-column, double-spaced)
- `acm` — ACM-Style Research Paper (Letter, 2-column)
- `general` — General Research Paper (A4, 1-column)
- `literature_review` — Literature Review
- `technical_report` — Technical Report
- `university_report` — University Project Report
- `thesis` — Thesis and Dissertation
- `case_study` — Case Study
- `custom_blank` — Custom Blank Document

---

## Local Development Setup

### 1. Install Dependencies

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate
# macOS/Linux: source .venv/bin/activate
pip install --only-binary=:all: -r requirements.txt
```

### 2. Optional Environment Configuration

```bash
cp .env.example .env
```

No external AI API key is needed. Local models (`models/minilm/` and optional `models/qwen/`) are excluded from Git via `.gitignore`; if omitted, RLE seamlessly uses its offline TF-IDF/NetworkX fallback.

### 3. Run Locally

```bash
python server.py
```

By default, `server.py` binds to `127.0.0.1:5050` with `FLASK_DEBUG=false`. Open `http://127.0.0.1:5050` in your browser.

---

## Production WSGI Deployment

Use `wsgi.py` with a single-worker threaded WSGI server (so in-memory `BoundedSessionStore` remains consistent):

**Windows (Waitress):**
```bash
waitress-serve --host=127.0.0.1 --port=5050 --threads=8 wsgi:application
```

**Linux / macOS (Gunicorn):**
```bash
gunicorn -w 1 --threads 8 -b 0.0.0.0:5050 --timeout 180 wsgi:application
```

---

## Key API Endpoints

| Method | Endpoint | Description |
|--------|----------|-------------|
| `GET` | `/` | Landing page (Experience A animations & Guided Workflow) |
| `GET` | `/workspace` | Document-first research workspace |
| `GET` | `/api/health` | RLE status, local model capabilities & RAM telemetry |
| `GET` | `/api/templates` | Lists all 10 deterministic academic templates |
| `GET` | `/api/samples` | Lists all 10 built-in demonstration research datasets |
| `POST` | `/api/upload-multi` | Extracts text & blocks across multi-file uploads |
| `POST` | `/api/extract-blocks` | Extracts verbatim blocks from pasted text |
| `POST` | `/api/structure-research` | RLE 8-stage classifier (`native` \| `manual`) |
| `POST` | `/api/assemble-document` | Deterministic assembly from block assignments |
| `POST` | `/api/import-document` | Format-preserving import with explicit warnings |
| `POST` | `/api/analyze` | Local RLE document structure & metadata analysis |
| `POST` | `/api/validate-document` | Structural, hierarchy, caption & reference validation |
| `POST` | `/api/ai-dock/status` | AI Dock Ask/Plan/Agent status & memory telemetry |
| `POST` | `/api/ai-dock/ask` | Grounded document Q&A with clickable source citations |
| `POST` | `/api/ai-dock/plan` | Validation-grounded categorized improvement plan |
| `POST` | `/api/ai-dock/unload` | Explicit model memory unload |
| `POST` | `/api/export/docx` | OOXML `.docx` export |
| `POST` | `/api/export/pdf` | Paginated `.pdf` export |
| `POST` | `/api/export/rtf` | Clean `.rtf` export |

---

## Running Tests

```bash
python -m unittest discover -s tests -v
node --test tests/test_frontend.mjs
```
