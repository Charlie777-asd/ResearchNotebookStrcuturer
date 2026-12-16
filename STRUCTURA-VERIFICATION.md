# STRUCTURA V7 — Automated Verification Report

> **December 13, 2026 V8 checkpoint.** The [V8 integration verification](STRUCTURA-V8-INTEGRATION-VERIFICATION.md) records the licensed corpus, workflow tests, and pending annotation, training and release gates.

> **December 12, 2026 academic engine verification.** The new independent 95% accuracy gate remains unmet. The current [academic engine report](STRUCTURA-ACADEMIC-ENGINE.md) records the measured 62.7% result, model comparisons, regression evidence, and training handover. The remainder of this file records the earlier V7 verification.


**Run Date:** 2026-12-10
**Environment:** Windows (Python 3.11.9, Node v24.15.0, Google Chrome / Playwright headless & loopback server)
**Overall Release Status:** PASS (0 failures, 0 errors across all runnable automated suites; 2 external-fixture journal tests skipped)

---

## 1. Automated Test Counts & Outcomes

| Suite / Command | Total Run | Passed | Failed | Errors | Skipped | Notes |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| `python scripts/run_regressions.py --browser` (Python unit + API tests) | 76 | 74 | 0 | 0 | 2 | Skipped: `test_king_saud_objects_and_numbers` (`QA_JOURNAL_PDF` unset) and `test_published_journal_round_trip` (`RLE_JOURNAL_PDF` unset) |
| Built-in RLE 10-sample classification benchmark (inside `test_rle_comprehensive`) | 57 | 57 | 0 | 0 | 0 | `100.00%` block accuracy |
| `python -m unittest discover -s repair_tests -v` | 45 | 45 | 0 | 0 | 0 | Completed in `0.350s` |
| JavaScript tests (`test_frontend.mjs`, `test_citations.mjs`) | 10 | 10 | 0 | 0 | 0 | Completed in `1,874ms` (post-final-edit run) |
| Real Chromium workflows (`tests/test_roundtrip_browser.cjs`) | 7 workflows | 7 | 0 | 0 | 0 | All sub-assertions (20 workflow checks) passed |
| Cross-domain Ask probe (9 domains × 2 questions) | 18 | 18 | 0 | 0 | 0 | `100.0%` factual accuracy |
| Cross-domain held-out manuscript classification (9 domains, 50 blocks) | 50 | 48 | — | — | — | `96.0%` accuracy, `0.9491` Macro-F1 across 9 section labels |

---

## 2. Real Chromium Browser Workflows Verified (`test_roundtrip_browser.cjs`)

1. **Functional Workspace (`Functional workspace` — PASS):**
   - Verified Casual Docs is the sole active editor (`#editorContent` count = 0).
   - Edited title, typed multi-paragraph scientific content, waited for IndexedDB autosave (`#autosaveStatus[data-state="saved"]`).
   - Ran **Engine Structuring** preview (`#organizeDialog`), verified preview did not prematurely mutate live editor text, applied moves.
   - Ran **Manual Structuring** reorder and applied moves.
   - Reloaded browser page and confirmed full content persisted and restored cleanly.
   - Verified 2 pre-structuring Version checkpoints, restored version #1.
   - Simulated `QuotaExceededError` on `researchai_projects`, verified truthful `#autosaveStatus[data-state="failed"]` UI state, cleared fault, saved cleanly.
   - Imported `.bib` citations via Citation Manager, inserted citation, appended bibliography.
   - Queried **Ask** (`What was the observed mean or percentage increase?`) -> grounded reply containing `12.375`; ran **Plan** -> `Regenerate Plan`; inspected **Research DNA** and custom templates.
2. **Native Word Roundtrip (`Native Word` — PASS):**
   - Guided upload of multi-section DOCX (`fixture_docx` containing headings, Office Math equation, merged `colspan`/`rowspan` table, embedded PNG figure, footer) -> opened via Preserve & Format in Casual Docs.
   - Unedited DOCX download verified **byte-for-byte identical** to original upload.
   - Printed paginated PDF (`window.open` / `.layout-page`).
   - Inserted edit (`Verified saved revision.`), autosaved, reloaded browser, reopened edited package, exported edited DOCX.
3. **Direct Imports & All 7 Export Formats (`Native imports and downloads` — PASS):**
   - Direct import into Casual Docs verified for `txt`, `md`, `html`, `rtf`, and `csv`.
   - Verified browser downloads for all 7 supported export formats from CSV import: **Markdown (`.md`)**, **LaTeX (`.tex`)**, **HTML (`.html`)**, **Plain Text (`.txt`)**, **RTF (`.rtf`)**, **DOCX (`.docx`)**, and **PDF (`.pdf`)**.
4. **Mixed Independent Sources & Source Compare (`Mixed independent sources` — PASS):**
   - Uploaded two independent PDFs alongside valid + corrupt CSV handling, verified native append, provenance retention, narrow **Source Compare** viewport switching, and scanned-PDF page preview.
5. **Legacy Storage Migration & Restart (`Legacy draft and Chrome restart` — PASS):**
   - Verified legacy HTML project migration into IndexedDB (`researchai_native_documents`) and intact reopening after full Chrome restart.
6. **Responsive UI/UX (`Responsive application` — PASS):**
   - Verified STRUCTURA landing hero, Quiet Scholar palette, upload controls, primary Casual Docs editor, and Export dialog across desktop and narrow viewports.
7. **Asynchronous Job Cancellation & Retry (`Upload cancellation` — PASS):**
   - Started background upload job, clicked `Cancel processing`, verified `DELETE /api/jobs/<id>/status` returned `200`, polled `/status` confirmed deterministic `state === "cancelled"` (`code === "cancelled"`), source file remained queued cleanly, and immediate retry succeeded.

---

## 3. Classification & Ask Intelligence Measurements

### Academic Classification
- **Built-in 10-sample suite (`test_rle_comprehensive`):** `57/57` (`100.00%`).
- **Held-out 9-domain manuscript evaluation** (50 blocks across Agriculture, Healthcare, Cybersecurity, Battery Systems, Quantum Computing, Transportation, Environmental Monitoring, Materials Science, and Energy Systems using standard academic headings + unheaded domain prose):
  - **Accuracy:** `48/50` (`96.0%`)
  - **Macro-F1 (9 labels):** `0.9491` (exceeds `>= 0.90` target)
  - Remaining 2 misses: `Battery Systems` (`II. Materials and Methods` classified as `experimental_setup`) and `Environmental Monitoring` (`2. Apparatus` classified as `methodology`).
- **Boundary Stress Test (26 isolated unheaded single-sentence blocks from 9 domains concatenated without headings or document flow):**
  - **Accuracy:** `12/26` (`46.15%`), **Macro-F1:** `0.4850`.
  - **Limitation:** When isolated domain-specific single sentences lack section headings and intra-document neighbor flow, RLE's conservative confidence threshold leaves ambiguous sentences `unassigned` rather than forcing incorrect assignments.

### Ask Research Intelligence (9-Domain Cross-Domain Benchmark)
- **Measured Accuracy:** **`18/18` (`100.0%`)** across Agriculture, Healthcare, Cybersecurity, Battery Systems, Quantum Computing, Transportation, Environmental Monitoring, Materials Science, and Energy Systems (exceeds `>= 95%` target).
- Coverage verified: single/multi-metric questions, table column/row lookup across non-ML subject headers (`Treatment`, `Chemistry`, `Decoder`), dataset counts (`1,620 cleaned records`, `140 urban intersections`), training parameters (`128 batch size, 35 epochs`), relative vs baseline distinction, negative evidence (`No supporting experimental evidence`), and out-of-scope rejection (`found: False`).

---

## 4. Memory & Performance Measurements (`scratch/measure_v7.py`)

Measured inside a fresh Python process (`psutil.Process.memory_info().rss`) with ONNX Runtime CPU-only BAAI/bge-small-en-v1.5 INT8 (`cpu_threads=2`):

| Measurement | Observed Value | Budget / Target |
| --- | ---: | --- |
| Cold Process RSS | `17.0 MB` | — |
| Post-Flask Import RSS | `110.1 MB` | — |
| Post-Ask + BGE Inference RSS | `167.8 MB` | — |
| **Peak Backend RSS (Ask + Structuring + BGE)** | **`172.3 MB`** | **`< 400 MB` (PASS)** |
| Ask Latency (cold / warm avg) | `32.0 ms` / `58.4 ms` | Interactive |
| Structuring Latency (cold / warm) | `1,284.2 ms` / `56.5 ms` | Interactive |

---

## 5. Folder Size & Cleanup Summary

| Metric | Size |
| --- | ---: |
| Pre-V7 Workspace Size | `1,849.94 MB` |
| Post-V7 Cleaned Workspace Size (with dev `node_modules` for builds) | `795.60 MB` |
| Cleaned Source + Runtime Assets (excluding `.git/` and `node_modules/`) | `96.96 MB` |

Disposable artifacts removed during Phase 1 & post-verification cleanup:
- Unused / abandoned model directories: `models/qwen/`, `models/minilm/`, uncompressed `models/bge-small-en-v1.5/onnx/model.onnx` (kept active `model_quantized.onnx`, tokenizer, licenses, and `models/academic_classifier.json`).
- Abandoned/stale build & backup folders: `tmp/`, `tmp*/`, `backups/`, `web-build/`, `artifacts/`, old screenshots & generated files in `output/` (`output/CMDS-verification.md` preserved), `.freebuff/`, `.kilo/`, `.loopcode/`, `*.bak`, `server.log`, `__pycache__/`, and `*.pyc`.

---

## 6. Known Limitations & Unverified Scope

1. **External Journal Regression Fixtures Skipped:** `test_king_saud_objects_and_numbers` (`QA_JOURNAL_PDF`) and `test_published_journal_round_trip` (`RLE_JOURNAL_PDF`) were skipped because those external PDF files are not bundled in the repository.
2. **Scanned OCR Availability:** Tested fallback (`test_image_only_page_survives_when_ocr_is_unavailable`) preserves scanned page images safely without fabricating text; Tesseract binary was not bundled/enabled on this host.
3. **Unheaded Single-Sentence Isolation:** Arbitrary unheaded single sentences disconnected from document structure yield `0.4850` Macro-F1 due to intentional conservative unassigned gating.
4. **Chrome Native Split View API & Extension Web Store:** Extension manifest V3, origin gating, and adjacent-tab manual fallback were audited in source (`browser-extension/`, `static/js/ai-dock.js`), while Chrome's experimental `chrome.tabs.createSplit` behavior depends on desktop Chrome build flags and requires interactive browser testing with an unpacked extension (`QA_COMPANION=1`).
5. **Production Hosting / Licensing:** Windows loopback testing does not substitute for Linux Gunicorn verification (`render.yaml`). Verify AGPL/commercial licensing compliance for PyMuPDF (`https://pymupdf.io/licensing`) and Casual Docs (`https://casualoffice.org/license/`) prior to public SaaS hosting.
