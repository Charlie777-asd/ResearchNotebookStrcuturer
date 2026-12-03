# ResearchAI – Document-First Research Workspace

A Google Docs-inspired academic document editor paired with a deterministic academic template library and a source-preserving research structuring engine built on Flask, Vanilla JavaScript, and the Google Gemini API.

ResearchAI is **not** an automated paper generator: manual editing works cleanly offline, imported documents are never rewritten automatically, and research structuring classifies your original source paragraphs verbatim with full file/page traceability.

---

## Primary Workspace Modes

1. **Mode A · Blank Document (`/workspace?mode=blank`)**
   - Opens a clean, offline-capable document editor with no AI dependency.
   - Includes `File`, `Edit`, `View`, `Insert`, `Format`, `Tools`, `Research`, and `Help` menus, rich-text toolbar (font family, font size, bold/italic/underline/strike, colors, alignment, line spacing, lists, indentation, hyperlinks, tables, images, equations, code blocks, page breaks, zoom), page setup controls (A4/Letter, margins, 1/2 columns, headers/footers), safe DOM Find & Replace, undo/redo, and local version snapshots.

2. **Mode B · Structure Research Content (`/workspace?mode=structure`)**
   - Upload multiple `.pdf`, `.docx`, `.txt`, `.md`, `.rtf`, `.csv`, or `.html` files (`POST /api/upload-multi`) or paste raw notes directly. Legacy binary `.doc` files are rejected with clear guidance.
   - `structuring_engine.py` splits source text into uniquely identified blocks (`B1`, `B2`, ...) preserving filename and page number.
   - `POST /api/structure-research` sends source blocks in bounded batches (`MAX_BATCH_BLOCKS=50`, `MAX_BATCH_CHARS=24000`) to Gemini JSON classification to map block IDs to template section IDs without generating replacement paragraphs.
   - The backend validates returned IDs, detects duplicate assignments and unassigned blocks, explicitly marks absent sections as `[MISSING: ...]`, and assembles verbatim source paragraphs with click-to-inspect source traceability (`#traceBar`).
   - Users can reassign blocks across sections and reassemble deterministically (`POST /api/assemble-document`) without any AI call.

3. **Mode C · Edit Existing Document (`/workspace?mode=import`)**
   - Imports `.docx`, `.pdf`, `.md`, `.html`, `.rtf`, or `.txt` manuscripts (`POST /api/import-document`) directly into the editor without rewriting text.
   - Preserves supported headings, inline formatting, lists, tables, and raster images, while displaying explicit warnings for unsupported formatting (Word OMML equations, charts/textboxes, PDF multi-column/vector flattening).

---

## Deterministic Academic Template Library

Defined in `templates_library.py` separately from AI prompts:

- `ieee` — IEEE-Style Research Paper (Letter, 2-column, Georgia / Times New Roman)
- `apa` — APA-Style Academic Paper (Letter, 1-column, double-spaced)
- `acm` — ACM-Style Research Paper (Letter, 2-column)
- `general` — General Research Paper (A4, 1-column)
- `literature_review` — Literature Review
- `technical_report` — Technical Report
- `university_report` — University Project Report
- `thesis` — Thesis and Dissertation
- `case_study` — Case Study
- `custom_blank` — Custom Blank Document

> Templates model representative academic layout conventions (page size, margins, typography, columns, section ordering, and citation rules); always verify final publisher-specific class/style files before journal submission.

---

## Project Structure

```text
Research-Notebook-Structurer/
├── index.html                  # Landing page with 3 workspace modes & 10 templates
├── workspace.html              # Google Docs-style document editor workspace
├── server.py                   # Flask backend, upload/import, structuring & export APIs
├── templates_library.py        # 10 deterministic academic template definitions
├── structuring_engine.py       # Source block extraction, batched classification & assembly
├── wsgi.py                     # Production WSGI entry point
├── requirements.txt            # Python dependencies
├── .env.example                # Environment configuration template
├── sample_notes.txt            # Sample research notes for testing
├── static/
│   ├── css/
│   │   ├── styles.css          # Shared design tokens, modals, toasts, tree, chat
│   │   ├── home.css            # Landing page styles
│   │   └── workspace.css       # Workspace chrome, menubar, page canvas, drawers
│   └── js/
│       ├── app.js              # Core workspace controller, modes, templates & mapping UI
│       ├── editor.js           # Rich editor, HTML sanitizer, clean export DOM, find/replace
│       ├── upload.js           # Multi-file upload handler with source block previews
│       ├── document-tree.js    # Template section & completion tree renderer
│       ├── ai-assistant.js     # Structuring, reassembly, opt-in review & chat client
│       ├── export.js           # DOCX, PDF, Markdown, LaTeX, HTML & TXT clean exports
│       └── versions.js         # Version snapshots & local autosave recovery
└── tests/
    ├── test_backend.py         # Backend API, security, structuring, import & export tests
    └── test_frontend.mjs       # Frontend editor, sanitizer, layout & export tests
```

---

## Local Development Setup

### 1. Install Dependencies

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate
# macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
```

### 2. Configure Environment

```bash
cp .env.example .env
```

Edit `.env` and set a valid `GEMINI_API_KEY` from Google AI Studio if you plan to use Mode B AI classification or the optional review assistant. Mode A manual editing, Mode C import, deterministic mapping reassembly, and exports work without an API key.

### 3. Run Locally

```bash
python server.py
```

By default, `server.py` binds to `127.0.0.1:5050` with `FLASK_DEBUG=false`. Open `http://127.0.0.1:5050` in your browser.

---

## Production WSGI Deployment

Do **not** run Flask's built-in development server in production. Use `wsgi.py` with a production WSGI server:

**Linux / macOS (Gunicorn):**
```bash
gunicorn -w 1 --threads 8 -b 0.0.0.0:5050 --timeout 180 wsgi:application
```

**Windows (Waitress):**
```bash
waitress-serve --host=127.0.0.1 --port=5050 --threads=8 wsgi:application
```

### Architecture & Format Limitations

- **Single-worker process recommended (`-w 1 --threads 8`):** Uploaded source sessions live in `BoundedSessionStore` in process memory (`MAX_SESSIONS=100`, `SESSION_TTL_SECONDS=3600`). Multi-worker hosting without a shared store causes session misses.
- **Browser editor pagination vs. export pagination:** The in-browser `contenteditable` editor renders a continuous paper-framed canvas with CSS column layout (`column-count`) and manual `.page-break` dividers; true physical pagination occurs during `.docx` (`python-docx`) and `.pdf` (`PyMuPDF`) export.
- **Model context budget:** Structuring (`POST /api/structure-research`) batches source blocks so large multi-file sets are classified across batches without silent truncation. Analysis/review endpoints respect `MAX_PROMPT_INPUT_CHARS` (default `120000`) and flag truncation via `context_meta.truncated`.
- **Export & Import notes:**
  - All exports call `EDITOR.getCleanHTML()` on the frontend and strip internal UI/traceability markers (`data-block-id`, `find-highlight`, `.page-break-label`, buttons) on the backend.
  - `.tex` export emits standalone LaTeX source with commented placeholders for data-URI images (`% \includegraphics{...}`).
  - `.docx` inline equations export as monospace text runs rather than native Office MathML (OMML).

---

## API Endpoints

| Method | Endpoint | Description |
|--------|----------|-------------|
| `GET` | `/` | Landing page |
| `GET` | `/workspace` | Document-first research workspace |
| `GET` | `/api/health` | Verifies Gemini API key & model availability |
| `GET` | `/api/templates` | Lists all 10 deterministic academic templates |
| `POST` | `/api/upload-multi` | Extracts text & source blocks from uploaded files |
| `GET` | `/api/session/<session_id>` | Token-authenticated session retrieval |
| `POST` | `/api/structure-research` | Classifies source blocks into template sections verbatim |
| `POST` | `/api/assemble-document` | Deterministic backend assembly from edited mappings (zero AI) |
| `POST` | `/api/import-document` | Mode C format-preserving import with warnings |
| `POST` | `/api/analyze` | Structured JSON document analysis |
| `POST` | `/api/rewrite` | Streams opt-in section preview / citation conversion (SSE) |
| `POST` | `/api/chat` | Streams secondary Q&A assistant response (SSE) |
| `POST` | `/api/quality-score` | Structured 100-point peer-review JSON score |
| `POST` | `/api/export/docx` | Generates genuine OOXML `.docx` with template layout |
| `POST` | `/api/export/pdf` | Generates paginated `.pdf` with template layout |

---

## Running Tests

```bash
python -m unittest discover -s tests -v
node --test tests/test_frontend.mjs
```
