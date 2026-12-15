# STRUCTURA candidate verification

Work is confined to the standalone queue and template candidate. No repository, original project, live service, deployment, credentials or training data were changed.

## Implementation and diagnosis

* The three failing service tests shared a Python interpreter with direct engine tests. It retained roughly 239 MB before adding the worker. Combined samples reached 430,915,584, 432,566,272 and 430,141,440 bytes, tripping the 430 MB guard. The service fixtures now run each complete case in a clean interpreter when earlier tests imported scikit-learn. The parent and worker remain subject to their original limits. The legacy immediate-admission tests explicitly use a zero-length queue. Separate tests exercise the production queue.
* The model interface used an expression that treated the TF-IDF fallback as an available BGE encoder. The capability result now depends on the model, runtime, tokenizer and semantic service asset and load status. No BGE assets are bundled here. Offline lexical processing remains available.
* A single supervisor serializes heavy operations. Locked reservations preserve arrival order even when staging finishes out of order. A stalled upload cannot hold a slot indefinitely. Queued work starts as soon as the previous worker releases capacity, independent of downloads and visits. Ordinary editing is local. Asynchronous analysis and exports use the existing endpoint with `Prefer: respond-async`. Legacy synchronous callers receive a retry response when busy. Polling and cancellation require the private job token. A separate random submission secret protects retries after a lost acknowledgement. Treat both headers as secrets.
* Waiting time uses the median of up to 40 recent processing durations, preferring the same job type. A cold queue has no estimate. Queue timeout starts at reservation, worker time starts at dispatch and result retention is 600 seconds. The browser resumes a matching pending operation when the user retries in the same tab. A service restart requires resubmission. No durable cross-instance queue is provided.
* The 384 MiB budget charges staged requests, multipart spooling, maximum results, metadata allowances, finished files and cached sessions. A separate 64 MiB free-space floor applies. Each job reserves 16 MiB plus overhead for its result, or 32 MiB for an export. Disk capacity can limit admission before 20 waiters. Open files, native parser scratch space and other applications also consume disk.
* Direct templates and switches use the same source builder. The original blocks and input title travel with the saved document. Source-backed switches save a version, build from original blocks, review the target and mount a fresh editor with fresh measurements. Editor-only changes remain recoverable in Versions. General-format native Word manuscripts can keep the original package when no missing sections are inserted. A custom imported layout or an older draft without canonical sources keeps the existing text and requires confirmation for layout-only changes. Reimport originals to enable complete source restructuring.
* Section coverage excludes headings alone, placeholder text, source-only material, duplicates and absent mappings. Selected gaps receive an ordered heading and an empty editable paragraph. The Word conversion now transfers provenance from nested figure wrappers and drops whitespace-only padding. The browser checks scroll each virtualized page into view before measuring the rendered body.
* Local browser fixtures close their loopback servers by ending the input stream so Python can release temporary directories. A hard process kill may leave files until the temporary volume is recycled. Use a private ephemeral volume.

## Production settings

Use a single Gunicorn worker and three gthread threads as configured in `render.yaml`. Keep the existing origin, feedback, Vercel Analytics and secrets configuration. These are the capacity settings for Render.

```dotenv
MAX_UPLOAD_MB=50
MAX_UPLOAD_FILES=20
MAX_SESSIONS=20
RESEARCH_MAX_PDF_PAGES=100
RESEARCH_PDF_WORK_UNITS=auto
RESEARCH_JOB_MEMORY_MB=250
RESEARCH_SERVICE_MEMORY_MB=430
RESEARCH_JOB_RESULT_MB=16
SESSION_TTL_SECONDS=3600
RESEARCH_REQUIRE_JOBS=1
RESEARCH_MAX_QUEUED_JOBS=20
RESEARCH_QUEUE_TTL_SECONDS=900
RESEARCH_QUEUE_STORAGE_MB=384
OMP_NUM_THREADS=1
OPENBLAS_NUM_THREADS=1
```

For both static hosts retain `RESEARCH_API_ORIGIN=https://researchnotebookstrcuturer.onrender.com`. Set `FRONTEND_BASE_PATH=/ResearchNotebookStrcuturer/` only for Pages. Vercel uses its normal root path and production environment. No new secret or service is required.

## Integration and rollback

1. Preserve the current branch, environment and any uncommitted edits in a separate backup before integration. This candidate has no Git metadata. The supplied change list compares against the candidate as received. It cannot include the earlier contributor's entire difference from the live release.
2. Compare the candidate sources with the intended release in a disposable integration branch. Reconcile the prior queue and template changes, then review the listed files individually. Do not copy the entire directory. Exclude `output`, `node_modules`, compiled assets, `web-build`, local environments, personal files and caches. Keep the existing npm script allowlist and lockfiles.
3. With the locked dependencies installed, build the editor with `npm --prefix frontend/casual-docs run build`. Run `python -m unittest discover -v -s tests`. Set `QA_CHROME` to a local Chromium executable. Run `node --test tests/test_frontend.mjs tests/test_citations.mjs tests/test_template_layout.mjs tests/test_deployment.mjs tests/test_section_review.cjs`. Build each static target separately with `node scripts/build-static.mjs` and run `node --test tests/test_pages_build.mjs` after each. Run the local browser acceptance scripts with the synthetic fixtures described below.
4. Before promoting a release, verify memory and temporary space under the real Linux service limits, credentials and cross-origin requests in staging. Check representative documents and all selected headings in mobile Safari and Chrome. Check refresh, a cancelled wait, restoring a saved edit, a private feedback submission and each export format. No live browser or cloud checks were performed here.
5. For rollback, stop accepting new submissions and drain or cancel outstanding jobs. Return both services and the Pages artifact to the prior verified revision and restore the prior environment. Set `RESEARCH_MAX_QUEUED_JOBS=0` to temporarily disable waiting on the candidate. Keep browser drafts and original files. The local `output/prechange` copies restore only this candidate's starting point. No database rollback is needed.

## Verified results on Windows, 15 December 2026

| Check | Result |
| --- | --- |
| Python unittest discovery | 130 passed, 0 failed, 2 skipped out of 132 |
| Frontend and native pagination tests | 22 passed, 0 failed, 0 skipped |
| Local Chromium production-job workflows | 20 passed, 0 failed |
| Local Chromium draft recovery workflows | 3 passed, 0 failed |
| Source-first template matrix | 10 direct, 90 unique directed switches and 4 repeat switches passed |
| Static production checks | Vercel 4/4, GitHub Pages 4/4 at /ResearchNotebookStrcuturer/ |
| Concurrent admissions | One active slot, 20 accepted waiters, 2 excess submissions refused. All admitted jobs finished in order without overlap. |
| Peak sampled worker RSS under load | 209,051,648 bytes (209.05 MB) |
| Peak sampled combined service RSS under load | 314,208,256 bytes (314.21 MB) |
| 100-page digital PDF | Extraction passed. Worker 100,093,952 bytes, service 203,415,552 bytes. The boundary test rejected 101 pages. |
| Staging capacity | Five 50 MiB files staged, 262,144,230 bytes including manifests. The sixth reservation was refused. Cancellation removed all five directories. |
| Exports | Markdown, LaTeX, HTML, TXT, RTF, DOCX and PDF downloads passed. The unedited native Word round trip was byte-identical. |

Previously failing tests now passing

* `test_serial_admission_same_name_order_and_retry`
* `test_analysis_then_structuring_in_release_fallback`
* `test_production_worker_and_editable_exports`

The only skipped tests were `test_king_saud_objects_and_numbers` (`QA_JOURNAL_PDF`) and `test_published_journal_round_trip` (`RLE_JOURNAL_PDF`). The specific external manuscripts were absent. No replacements were used.

The queue tests cover out-of-order staging, contention, overflow, token isolation, duplicate requests, low disk space, expiry, cancellation, worker exit, deadline and memory kill followed by successful retry. The load fixture reserves one structure job, submits 22 small text requests simultaneously and releases the staged head. The separate maximum-size test exercises disk staging and admission. The results do not imply full 50 MiB parsing for every format. RSS samples at approximately 75 ms intervals cover the worker tree and web process. Windows cannot measure the Linux Gunicorn master, Render cgroup overhead or cloud throttling. Actual peaks between samples can be higher.

The matrix used the local Flask classifier, Word bridge and Chromium editor with local Flask export handling. The production supervisor path was tested separately in the 20 workflows and service tests. Baselines for the 44-block mixed fixture were IEEE 2 pages, APA 7, ACM 3, General Research Paper 4, Literature Review 4, Technical Report 3, University Project Report 5, Thesis and Dissertation 8, Case Study 5 and Custom Blank Document 5. Every transition verified canonical source, assignments, text, citation style, font, margins, columns, table, image, native equation, references, 44 source IDs, page dimensions, painted page bodies and page boundaries against direct creation. IEEE to APA matched direct APA. Two repeated IEEE to APA cycles also matched. This synthetic fixture does not establish universal fidelity or publisher certification.

The mobile dialog checks covered Back, Escape, defaults, select all, deselect all, a subset and continuing without gaps. The mobile workflow reopened an edited draft, cancelled a change, rebuilt APA with selected headings and restored the previous edit. Scanned pages survived review, editor reload and DOCX export as images. No OCR was performed.

Raw evidence is in the local `output` directory. The final logs use the prefix `final-`. Template pairs are recorded in `template-matrix.json` and the browser report is in `browser/browser-results.json`. To reproduce, run `node tests/test_template_matrix.cjs` with local defaults. For `node tests/test_roundtrip_browser.cjs`, set the production job environment and point `QA_OUTPUT` at the candidate's `output/browser`, which contains a synthetic `word-fixture.docx` with a title and six heading sections. Point `QA_SCAN_PDF` to `scan-7.pdf` there. The draft suite uses `node tests/test_draft_browser.cjs` with the candidate Flask server listening on loopback at `QA_PORT`. The tests use the installed Chromium browser. No native iOS, Android or hosted production behavior is asserted.

## Exact changed files relative to the supplied candidate

* .env.example
* QUEUE-TEMPLATE-REVIEW.md
* frontend/casual-docs/editor.mjs
* index.html
* render.yaml
* research_engine/intelligence/model_interface.py
* research_jobs.py
* server.py
* static/css/styles.css
* static/js/ai-assistant.js
* static/js/ai-dock.js
* static/js/app.js
* static/js/editor.js
* static/js/export.js
* static/js/workflow.js
* tests/loopback_server.py (new)
* tests/service_case.py (new)
* tests/test_capacity.py
* tests/test_deployment.mjs
* tests/test_deployment.py
* tests/test_draft_browser.cjs
* tests/test_frontend.mjs
* tests/test_queue_service.py (new)
* tests/test_rle_comprehensive.py
* tests/test_roundtrip_browser.cjs
* tests/test_section_review.cjs (new)
* tests/test_template_matrix.cjs (new)
