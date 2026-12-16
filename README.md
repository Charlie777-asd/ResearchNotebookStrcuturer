# STRUCTURA

**Order in every idea.** STRUCTURA is a source-first research workspace with academic templates, a native Document Editor, and deterministic Intelligent Structuring. It runs on a local or configured Flask backend and requires no AI API keys or paid inference.

Preserve & Format retains the order of a structured manuscript. Intelligent Structuring organizes supplied evidence and flags duplicates, conflicts, and unclear content. Source Compare shows the original file beside the working document.

---

## Core Architecture (Zero Cloud AI Dependency)

1. **Research Language Engine (`research_engine/`)**
   - **Extraction (`extraction/`)**: Multi-format parser for PDF (`PyMuPDF` typography + tables + scanned-PDF warnings + optional Tesseract OCR fallback), DOCX (`python-docx` headings/lists/tables/order), TXT, MD, CSV, RTF, and HTML (`BeautifulSoup4` + `charset-normalizer`).
   - **Preprocessing (`preprocessing/`)**: Text normalization, paragraph/sentence segmentation (`spaCy` blank English sentencizer with academic abbreviation guards), and quantitative/citation metadata extraction.
   - **Intelligence (`intelligence/`)**: Deterministic 8-stage section classifier combining heading cues, structural heuristics, domain vocabulary, and model-free TF-IDF and LSA similarity, TextRank summarization, and keyphrase extraction.
   - **Retrieval & Indexing (`retrieval/`)**: Hybrid `BM25Okapi` lexical and ONNX semantic retrieval builds an index from the selected document scope for each request. User passages are not shared across requests.
   - **Validation (`validation/`)**: Missing required sections, unassigned/ambiguous blocks, `rapidfuzz` duplicate detection, heading hierarchy, caption checks, inline typography consistency, and IEEE/APA citation-vs-reference cross-checks.

2. **Integrated AI Dock (`Ask | Plan | Agent | External AI Workspace`)**
   - **Ask Mode**: Document-grounded Q&A citing exact blocks/sections from your live editor document or uploaded sources, with click-to-navigate citations and confirmation-gated Copy/Insert/Append (Ctrl+Z undoable).
   - **Plan Mode**: Validation-grounded categorized improvement checklist (`Critical Issues`, `Recommended Improvements`, `Formatting Improvements`, `Additional Suggestions`) with `Navigate`, `Mark reviewed`, and `Dismiss`.
   - **Agent Mode (Coming Soon)**: Preview card outlining planned multi-step document workflows.
   - **External AI Workspace**: The [optional browser companion](browser-extension/README.md) pairs the workspace with ChatGPT or Gemini in supported Chrome versions. Users can also open either provider and arrange the tabs manually.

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

Native RLE uses TF-IDF and extractive summaries without external keys or model weights. For the optional table recognizer, install `requirements-tables.txt` and enable `RESEARCH_EDITABLE_TABLES`. Uncertain scientific content stays editable where the source supports it and is flagged for source review.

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

By default an upload is limited to 50 MiB, 20 files, and 500,000 extracted characters. A request over the extracted-text limit is rejected so the user can submit smaller source batches. Upload sessions expire after one hour and require their session token.

The customizable DOCX, PDF, and RTF exports support tables and manual page breaks. Native Casual Docs export preserves Word equations in imported DOCX files. Equations cropped during PDF extraction remain images. LaTeX is a source export with inline bibliography text and image placeholders. Image-only PDF extraction depends on an optional server-side Tesseract installation.

---

## Document Editor

Build the browser bundle once before starting Flask.

```bash
npm ci --prefix frontend/casual-docs
npm run build --prefix frontend/casual-docs
```

STRUCTURA opens and edits manuscripts in its native document editor. A failed open offers retry, source download, and recovery. **Export → Editable DOCX** and **Export → PDF as edited** use the active document layout. The export dialog also provides the customizable formats. SDK license notices are in `frontend/casual-docs/licenses`.

**Research tools**

- APA and IEEE previews use original sample text rendered by the PDF exporter. Format details link to publisher guidance. The profiles cover selected rules and the venue’s template remains the submission authority.
- Import a macro-free DOCX or DOTX under 4 MiB from **Research → Research Templates** to apply supported page layout, Normal style and heading sizes. The importer leaves template body content, header text and theme assets in the original Word file.
- **Research → Citation manager** imports BibTeX and RIS locally and formats linked citations using APA or Vancouver. Update managed citations after moving them. The bibliography previews cited records and prompts for manual editing when a References section already exists. Keep the citation library in the same browser profile. Licenses and source links are in `frontend/casual-docs/licenses/CITATIONS-NOTICE.txt`.
- Research DNA searches document anchors and opens Source Compare at an available original. A PDF anchor with verified coordinates highlights its original region. DOCX uses Casual Docs in viewing mode. Plain text and Markdown show their source text, CSV shows a read-only grid and raster images have independent zoom. Originals are retained in this browser for each project. Source Compare also accepts local attachments that stay separate from the manuscript.
- **AI Companion** opens the official ChatGPT or Gemini website in Chrome Split View when the optional extension supports it. Other browsers can open the same websites in tabs. See [Companion setup](browser-extension/README.md).
- **Equation and chemistry** uses the existing KaTeX renderer with `mhchem` and the Casual Docs math node. It supports entered formulas and preserves uncertain extracted PDF equations as source crops. Native PDF printing and editable DOCX are the fidelity paths for native equations. Customized HTML-based export has more limited support for complex Word objects.

The [JATS 1.4](https://jats.nlm.nih.gov/publishing/tag-library/1.4/) audit treats article metadata, references and linked scientific objects as distinct from body prose. Native Word handling retains authored equations, merged cells and supported notes and links. Native RLE preserves uncertain PDF figures, tables, algorithms and formulas visually and keeps their source anchors. Funding, ethics, competing interests, contributions, availability, supplementary materials and biographies can retain their source headings. Contributor identity fields, supplementary package relationships, automatic figure numbering and full JATS XML interchange are outside this coverage.

## Key API Endpoints

| Method | Endpoint | Description |
|--------|----------|-------------|
| `GET` | `/` | Landing page (Experience A animations & Guided Workflow) |
| `GET` | `/workspace` | Document-first research workspace |
| `GET` | `/api/health` | Native RLE status and process memory |
| `GET` | `/api/templates` | Lists all 10 deterministic academic templates |
| `GET` | `/api/samples` | Lists all 10 built-in demonstration research datasets |
| `POST` | `/api/upload-multi` | Extracts text & blocks across multi-file uploads |
| `POST` | `/api/extract-blocks` | Extracts verbatim blocks from pasted text |
| `POST` | `/api/structure-research` | Auto, Intelligent Structuring, Preserve & Format, or Manual Organization |
| `POST` | `/api/assemble-document` | Deterministic assembly from block assignments |
| `POST` | `/api/import-document` | Format-preserving import with explicit warnings |
| `POST` | `/api/analyze` | Local RLE document structure & metadata analysis |
| `POST` | `/api/validate-document` | Structural, hierarchy, caption & reference validation |
| `POST` | `/api/ai-dock/status` | AI Dock Ask/Plan/Agent status & memory telemetry |
| `POST` | `/api/ai-dock/ask` | Grounded document Q&A with clickable source citations |
| `POST` | `/api/ai-dock/plan` | Validation-grounded categorized improvement plan |
| `POST` | `/api/export/docx` | OOXML `.docx` export |
| `POST` | `/api/export/pdf` | Paginated `.pdf` export |
| `POST` | `/api/export/rtf` | Clean `.rtf` export |

---

## Running Tests

```bash
python scripts/run_regressions.py
```

See [the cross-format regression guide](REGRESSION.md) for browser checks and format limits.

### Free-tier pilot

Render uses the Free web-service profile in `render.yaml` with one Gunicorn worker. Set `CORS_ORIGINS` to the exact frontend origin. Build the optional noncommercial Vercel frontend with `RESEARCH_API_ORIGIN` set to the HTTPS backend origin. The static build serves local PDF.js and loads English OCR only when requested. The browser sends documents to Render directly.

Parsing jobs share one slot and accept up to 20 files totaling 50 MiB. The Render profile allows 100 PDF pages per batch subject to adaptive complexity and a 16 MiB serialized result budget. The existing memory and timeout limits still apply. A job is disposable across restarts. The browser keeps the source for retries and for comparing uncertain equations. See [release preparation](RELEASE.md) for setup, limits and release gates.

PyMuPDF is retained for source rendering and PDF export under **GNU AGPLv3**. STRUCTURA itself is licensed under **GNU AGPLv3** (see [`LICENSE`](LICENSE) and [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md)), with source code available at [GitHub](https://github.com/Charlie777-asd/ResearchNotebookStrcuturer). The Vercel Hobby plan is [personal/noncommercial](https://vercel.com/legal/terms). Set workspace billing controls or omit payment details on Render to prevent quota overages from producing charges.
