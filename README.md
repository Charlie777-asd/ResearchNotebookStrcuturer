# 🔬 ResearchAI – Research Notebook Structurer

Transform raw research notes, PDFs, and DOCX manuscripts into structured, publication-ready academic papers using Flask and the Google Gemini API.

---

## ✨ Features

- **Multi-File Ingestion:** Upload multiple `.pdf`, `.docx`, `.txt`, `.md`, `.rtf`, or `.csv` files with preserved source boundaries (`=== SOURCE i: filename ===`). Legacy binary `.doc` files are rejected with clear conversion guidance.
- **Bounded Expiring Sessions:** Uploaded document text is stored in a thread-safe, token-isolated, TTL-expiring in-memory `BoundedSessionStore` (never unbounded memory).
- **Semantic Structure Analysis:** Classifies 22+ research sections, detects gaps, and populates the interactive Research Structure Tree.
- **Grounded AI Paper & Section Generation:** Streams full papers or missing sections (SSE) strictly grounded in provided notes, inserting `[MISSING: ...]` placeholders instead of fabricating citations or experimental data.
- **Rich-Text Research Editor:** Supports headings, lists, tables, equations, embedded images, code blocks, safe DOM text-node Find & Replace, undo/redo, local version snapshots, autosave recovery, and unsaved-changes warnings.
- **100-Point Peer-Review Quality Score:** Structured JSON evaluation across 9 academic dimensions with schema validation.
- **Multi-Format Export:** Genuine `.docx` (`python-docx`), A4 `.pdf` (`PyMuPDF` with `jsPDF` fallback), DOM-parsed `.md` and `.tex` (LaTeX), `.html`, and `.txt` honoring Table of Contents, References, Page Numbers, and Header/Footer options.

---

## 📁 Project Structure

```
Research-Notebook-Structurer/
├── index.html                  # Landing page
├── workspace.html              # Full research editor workspace
├── server.py                   # Flask API backend + Gemini + DOCX/PDF export
├── wsgi.py                     # Production WSGI entry point
├── requirements.txt            # Python dependencies
├── .env.example                # Environment configuration template
├── sample_notes.txt            # Sample research notes for testing
├── static/
│   ├── css/
│   │   ├── styles.css          # Shared design tokens, modals, toasts, tree, chat
│   │   ├── home.css            # Landing page styles
│   │   └── workspace.css       # Workspace grid, editor canvas, mobile drawers
│   └── js/
│       ├── app.js              # Core workspace controller & navigation
│       ├── editor.js           # Rich editor, HTML sanitizer, DOM find/replace
│       ├── upload.js           # Multi-file upload handler
│       ├── document-tree.js    # Research structure tree renderer
│       ├── ai-assistant.js     # SSE streaming & Gemini API client
│       ├── export.js           # DOCX, PDF, Markdown, LaTeX, HTML, TXT export
│       └── versions.js         # Version snapshots & autosave recovery
└── tests/
    ├── test_backend.py         # Backend API, security, upload, export tests
    └── test_frontend.mjs       # Frontend editor, sanitizer, export tests
```

---

## 🚀 Local Development Setup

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

Edit `.env` and set a valid `GEMINI_API_KEY` from [Google AI Studio](https://aistudio.google.com/).

### 3. Run Locally

```bash
python server.py
```

By default, `server.py` binds to `127.0.0.1:5050` with `FLASK_DEBUG=false`. Open `http://127.0.0.1:5050` in your browser.

---

## 🏭 Production WSGI Deployment

Do **not** run Flask's built-in development server in production. Use `wsgi.py` with a production WSGI server:

**Linux / macOS (Gunicorn):**
```bash
gunicorn -w 1 --threads 8 -b 0.0.0.0:5050 --timeout 180 wsgi:application
```

**Windows (Waitress):**
```bash
waitress-serve --host=127.0.0.1 --port=5050 --threads=8 wsgi:application
```

### Hosting Requirements & Limitations
- **Single-worker process recommended (`-w 1 --threads 8`):** Upload sessions are kept in `BoundedSessionStore` in process memory (`MAX_SESSIONS=100`, `SESSION_TTL_SECONDS=3600`). Running multiple worker processes without an external store (e.g., Redis) causes cross-worker session misses.
- **Reverse proxy:** Place behind Nginx/Caddy with TLS (`HTTPS`), set `TRUST_PROXY=true` if behind a proxy, and set `CORS_ORIGINS` to your exact public origin(s).
- **Model context budget:** Inputs up to `MAX_PROMPT_INPUT_CHARS` (default `120000`) are sent in full; larger inputs are proportionally excerpted across source files and explicitly flagged via `context_meta.truncated`.
- **Export limitations:**
  - `.tex` export outputs standalone LaTeX source with comments for embedded data-URI images (`% \includegraphics{...}`) since `.tex` is a single text file.
  - `.docx` inline equations render as monospace text runs rather than native Office MathML (OMML).
  - Client-side `jsPDF` fallback (only used if `/api/export/pdf` fails) uses standard PDF Helvetica fonts.

---

## 🔌 API Endpoints

| Method | Endpoint | Description |
|--------|----------|-------------|
| `GET` | `/` | Landing page |
| `GET` | `/workspace` | Research workspace editor |
| `GET` | `/api/health` | Verifies Gemini API key & model availability |
| `POST` | `/api/upload-multi` | Extracts & merges text from multiple uploaded files |
| `GET` | `/api/session/<session_id>` | Token-authenticated session retrieval |
| `POST` | `/api/analyze` | Structured JSON document analysis |
| `POST` | `/api/generate` | Streams grounded academic paper (SSE) |
| `POST` | `/api/rewrite` | Streams section rewrite/citation/gap action (SSE) |
| `POST` | `/api/chat` | Streams research assistant response (SSE) |
| `POST` | `/api/quality-score` | Structured 100-point peer-review JSON score |
| `POST` | `/api/generate-section` | Streams a missing section (SSE) |
| `GET` | `/api/templates` | Lists available journal templates |
| `POST` | `/api/export/docx` | Generates genuine OOXML `.docx` document |
| `POST` | `/api/export/pdf` | Generates A4 `.pdf` document |

---

## 🧪 Running Tests

```bash
python -m unittest discover -s tests -v
node --test tests/test_frontend.mjs
```
