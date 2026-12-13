# STRUCTURA V7 — Release Notes & Operations Guide

**Version:** STRUCTURA V7 Final Production Stabilization
**Release Date:** 2026-12-10
**Verified Baseline:** `74/74` runnable backend tests (`2` external-fixture journal tests skipped), `45/45` `repair_tests`, `10/10` JS tests, `7/7` Chromium E2E workflows (`FINAL_REG_EXIT=0`), `18/18` (`100%`) cross-domain Ask accuracy, `0.9491` 9-domain manuscript Macro-F1, peak backend RSS `172.3 MB`.

---

## 1. Defects Fixed in V7

### Phase 1 — Cleanup, Secrets Hygiene & Bounded Caches
- Removed `72` disposable items (`models/qwen/`, `models/minilm/`, redundant `model.onnx`, `tmp*`, `backups/`, `web-build/`, `artifacts/`, disposable `output/*`, stale agent directories, `*.bak`, `__pycache__/`, `*.pyc`), reducing folder size from `1,849.94 MB` to `795.60 MB` (`96.96 MB` excluding `.git/` and dev `node_modules/`).
- Updated `.gitignore` to block caches, temp uploads, generated artifacts, and secrets.
- Added 7-day cache expiration alongside the 50-doc SQLite cap in `research_engine/retrieval/lexical_index.py`.

### Phase 2 — Backend Foundation & API Contracts
- Enforced strict nested JSON type validation, finite numeric checks (`math.isfinite`), page dimension (`100–500 mm`), printable box (`>= 30 mm`), column (`1–2`), gap (`0–30 mm`), and typography ranges in `research_engine/request_validation.py`.
- Added `HtmlDepthError` (`MAX_DEPTH = 100` -> HTTP 422), safe invalid-base64 image placeholder rendering (`[Image unavailable: ...]`), and guaranteed upload stream closure across `/api/import-document`, `/api/import-template`, and export endpoints in `server.py`.
- Fixed `preserve` structuring rejection (`mode='preserve'`), fixed `/api/structure-preview` manual mode routing (`classify_source_blocks_manual`), removed dead Qwen calls from `ask_engine.py` and `plan_engine.py`, restored `EXTERNAL_WORKSPACES` metadata in `ai_dock.py`, and ensured deterministic `code` fields + resolved-issue clearing in `plan_engine.py`.
- Eliminated the job cancellation race in `research_jobs.py` (`cancel_job()`) and `DELETE /api/jobs/<job_id>/status`.

### Phase 3 — Document Extraction & Source Integrity
- Fixed mixed-encoding UTF-8 + stray-byte decoding (`decode_bytes_clean`) and structured element extraction (`html`, `md`, `txt`, `csv`) in `research_engine/extraction/text_extractor.py`, preserving `# Markdown heading` raw markers while cleaning display headings in `document_builder.py`.
- Extracted native Office Math (`read_office_math` -> `formula`), raster figure `asset_hash`, and spanned `table_cells` (`colspan`/`rowspan` via `w:gridSpan`/`w:vMerge` without `python-docx` `itertext()` text triplication) in `research_engine/extraction/docx_extractor.py`.
- Integrated multi-column reading order, masthead separation, drawing figure clustering, caption pairing, and scanned-PDF image fallback without text fabrication in `research_engine/extraction/pdf_extractor.py`.
- Wired `review_excerpts()` in `chunk_manager.py` with structured-heading guards in `research_evidence.py` so cohesive manuscript sections (`Abstract`, `Related Work`, subheadings) retain original IDs and relationships.

### Phase 4 & 5 — BGE, SDI, Classification & Structuring Workflows
- Confirmed lazy `BAAI/bge-small-en-v1.5` INT8 ONNX (`dim=384`, `cpu_threads=2`, zero PyTorch imports at runtime).
- Added standard cross-domain heading aliases (`protocol`, `prior art`, `related research`, `apparatus`, `cohort`, `model formulation`, `optimization model`) in `research_engine/intelligence/heading_detector.py` and verified all 4 workflows (Intelligent Structuring, Preserve & Format, Manual Organization, Blank Editor).

### Phase 6 — Ask & Research Intelligence
- Prevented substring metric collisions (`"ram"` inside `"ceramic"`, `"ms"` inside `"systems"`) in `ask_engine.py` using whole-word boundaries, enforced empty-selection and live-HTML scope isolation (`indexable_chunks_from_editor` leaf `<div>` + `allow_block_fallback` in `context_retriever.py`), and added query-biased sentence selection for extractive answers.
- Expanded `evidence_index.py` with pre-metric modifier support (`"94.5% recovery efficiency"`), `dropped to` / `to` verbs, `relative to ... final` clause status ownership, and generalized subject table headers (`decoder`, `treatment`, `chemistry`, etc.).

### Phase 7, 8 & 9 — Casual Docs, Research Tools, Templates & Storage
- Upgraded `/api/convert-citations` in `server.py` for strictly bibliography-grounded APA <-> IEEE body+reference conversion without inventing unmatched entries.
- Delegated `/api/import-template` to `word_template.read_word_template` with full internal `.xml`/`.rels` well-formedness verification.
- Verified Casual Docs sole-editor integration, IndexedDB (`researchai_native_documents`) autosave/version history, and truthful `QuotaExceededError` handling in `versions.js` / `editor.mjs`.

### Phase 10 — Export Engine (All 7 Formats)
- Upgraded `_build_docx_bytes`: `editor_bridge` `w14:paraId` `sources` anchor map, 1-col Title + `CONTINUOUS` 2-col body split, `office_math()` native OMML, `<sub>`/`<sup>` `w:vertAlign`, `w:gridSpan`/`w:vMerge`, `w:bookmarkStart`/`w:hyperlink`, `data-source-footer` external rels, CMYK JPEG -> PNG conversion, figure+caption `w:keepLines`, heading `w:keepNext`, 2-col table width fitting, clean headers without spurious `GENERAL`.
- Upgraded `_build_pdf_bytes`: zero default `<body>` margin, `editor_pagination` per-sheet output, oversized table cell scaling, `0.75 * px` image sizing, `break-inside: avoid` keep-together, and `fitz.Story.element_positions` URI + GOTO hyperlink annotations.
- Verified RTF, Markdown, LaTeX, HTML, and TXT exports via backend routes and `static/js/export.js`.

---

## 2. Startup Instructions

### Prerequisites
- Python 3.11+ (`pip install -r requirements.txt`)
- Local BGE INT8 assets present in `models/bge-small-en-v1.5/` (already bundled in release ZIP)

### Run Locally (Windows PowerShell)
```powershell
python -m pip install -r requirements.txt
python server.py
```
Open `http://127.0.0.1:5050` (landing page) or `http://127.0.0.1:5050/workspace` (Casual Docs editor).

### Run Verification Suite
```powershell
$env:PYTHONPATH=".;tests"
python scripts/run_regressions.py
python -m unittest discover -s repair_tests -v
```
For full Chromium browser roundtrip checks (`Playwright` + `npm install` inside root & `frontend/casual-docs`):
```powershell
$env:QA_CHROME="C:\Program Files\Google\Chrome\Application\chrome.exe"
python scripts/run_regressions.py --browser
```

---

## 3. Rollback Instructions

A complete external snapshot of the pre-V7 repository state was captured prior to cleanup and modifications:
- Backup location: `C:\Users\ADMIN\Desktop\STRUCTURA_BACKUP_PRE_V7\repo\`
- Captured Git metadata: `C:\Users\ADMIN\Desktop\STRUCTURA_BACKUP_PRE_V7\git_status_pre_v7.txt` and `git_diff_pre_v7.patch`.

To roll back the working directory cleanly:
1. Stop any running `python server.py` process.
2. Restore files from `C:\Users\ADMIN\Desktop\STRUCTURA_BACKUP_PRE_V7\repo\` (excluding `node_modules/` if keeping the existing build dependencies) or inspect `git diff` against the V6 HEAD commit and apply `git checkout -- <path>`.

---

## 4. Production Deployment Checklist

- [ ] Set `CORS_ORIGINS` environment variable to exact HTTPS production origins (do not leave loopback defaults if publicly hosted).
- [ ] Run WSGI server with bounded concurrency (see `render.yaml`: single Gunicorn worker `--workers 1 --threads 4 --timeout 120` to keep RSS well under `400–512 MB`).
- [ ] Confirm `RESEARCH_JOB_MEMORY_MB` (`390` default) and `MAX_UPLOAD_MB` (`50` default) match target host limits.
- [ ] Verify offline/local asset presence (`models/bge-small-en-v1.5/onnx/model_quantized.onnx`, `static/casual-docs/dist/editor.js`, `static/casual-docs/dist/editor.css`) — no runtime internet downloads occur.
- [ ] If loading Chrome Companion (`browser-extension/`), update `workspaceOrigins` in `browser-extension/background.js` and `host_permissions` / `content_scripts.matches` in `browser-extension/manifest.json` for your HTTPS production origin.
- [ ] Review PyMuPDF (`AGPL-3.0` / commercial) and Casual Docs licensing terms for your distribution model.
- [ ] Run `python scripts/run_regressions.py` on the target Linux container/host before cutover (Windows loopback passes do not replace Linux target testing).
