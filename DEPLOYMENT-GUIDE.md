# STRUCTURA V1.0 Public Beta deployment

Use repository `Charlie777-asd/ResearchNotebookStrcuturer`, branch `release/structura-v1.0`, project root `.` for both services. Keep the public AGPL source and third-party notices available with the release. Browser IndexedDB drafts are specific to each origin.

## Render

Use the [Blueprint](render.yaml) on the release branch, Python runtime, Free plan, one instance. For an existing manually configured web service, update the build, start and environment settings in its dashboard. Pushing a Blueprint file alone does not reconfigure a manual service.

Use the following build command.

```sh
python -m pip install --only-binary=:all: -r requirements-render.txt && python -m pip check && npm --prefix frontend/casual-docs ci --no-audit --no-fund && npm --prefix frontend/casual-docs run build && python -c "from wsgi import application; assert application.test_client().get('/api/health').status_code == 200"
```

Use the following start command. Render supplies `PORT`. Set the health check to `/api/health`.

```sh
gunicorn --workers 1 --worker-class gthread --threads 3 --timeout 120 --bind 0.0.0.0:$PORT wsgi:application
```

The Blueprint sets these values. Mirror them on a manual service.

```dotenv
LOG_LEVEL=INFO
LOG_FORMAT=json
PYTHONUNBUFFERED=1
NODE_VERSION=24.15.0
PYTHON_VERSION=3.11.9
RESEARCH_REQUIRE_JOBS=1
MAX_UPLOAD_MB=50
MAX_UPLOAD_FILES=20
RESEARCH_MAX_PDF_PAGES=100
RESEARCH_PDF_WORK_UNITS=auto
MAX_SESSIONS=20
RESEARCH_JOB_MEMORY_MB=250
RESEARCH_SERVICE_MEMORY_MB=430
RESEARCH_JOB_RESULT_MB=16
SESSION_TTL_SECONDS=3600
MALLOC_ARENA_MAX=2
RLE_CPU_THREADS=1
STRUCTURA_SEMANTIC_CPU_THREADS=1
TOKENIZERS_PARALLELISM=false
OPENBLAS_NUM_THREADS=1
OMP_NUM_THREADS=1
STRUCTURA_PULSE_ENABLED=1
```

Enter these three values in Render's environment settings. Replace the example origins with real ones without trailing slashes. For multiple trusted frontends use comma-separated origins. Never use a wildcard. Use the same Supabase project and private feedback RPC as the working local installation.

| Render variable | Value |
|---|---|
| `CORS_ORIGINS` | `https://your-production-domain.vercel.app` |
| `STRUCTURA_PULSE_URL` | `https://your-project-ref.supabase.co` |
| `STRUCTURA_PULSE_SERVICE_ROLE_KEY` | The existing server-side Supabase secret, entered privately on Render |

If the frontend URL is unknown, use the Render origin initially. Update CORS and restart once the production Vercel domain is assigned. No database migration is needed for the existing working project.

One Gunicorn worker owns the job/session store. A single monitored subprocess handles upload, import, structuring, manuscript preview, analysis, Ask, Plan and server-side export. Other document operations share admission control. Health checks, polling and cancellation remain available. The memory thresholds are decimal MB. The monitor samples parser RSS and combined service usage, including the web process and Linux cgroup usage where available. Sampling cannot guarantee protection against a sudden allocation. Use smaller batches after a 413. Wait for the current operation after a 429. Retry after startup or a 503. A restart invalidates server jobs and temporary sessions. Save important documents in the browser or export them.

Check the deployed limits under `/api/health` after changing settings. The 50 MiB limit covers file bytes and the 100-page PDF budget spans the batch. Text is limited to 500,000 extracted characters including source boundaries. The adaptive per-PDF budget uses page area, embedded pixels and drawing density. A 16 MiB serialized result and 32 MiB export ceiling still apply. An image-heavy PDF can reach those ceilings before the page limit. The editor's Word conversion returns base64 within the export ceiling. Template uploads and individual inline images retain separate safeguards.

The parser reuses eligible full-page JPEGs and renders composites at bounded resolution. Image-only pages remain reviewable. Use Preview original to check OCR or transcribe handwriting. The browser retains up to 20 originals totaling 50 MiB per project subject to storage availability. The five-document browser library is independent of the 20 server upload sessions. Token-protected results use private temporary disk storage. Sessions expire after an hour of inactivity or earlier under capacity pressure, with least recently accessed sessions removed first.

Run `python -m unittest discover -s tests -p test_capacity.py` locally. Run the worker budget tests in a fresh Python process, separately from in-process research tests that load the optional model in the web process. Point `STRUCTURA_SEMANTIC_MODEL_DIR` at an empty directory during the model-free release check if local weights are installed. Render needs no model override. Before raising limits on another service, check the peak worker and total service metrics under realistic input. To roll back, redeploy the previous release on Render and Vercel and restore its environment values. The previous manual profile used 12 MiB, four files, four sessions, 24 PDF pages, 32 work units and a 390 MB job guard. For a Git rollback use `git revert <capacity-commit>` on the release branch and push the revert. Do not roll back the database.

The repo excludes local weights. The default deployment uses local fallback processing without downloading models during startup. Check `capabilities.bge_available` and `tesseract_available` before relying on optional semantic or server OCR features. Validate memory again before provisioning any weights.

## Vercel

Select Other, Node.js 24.x, production branch `release/structura-v1.0`. Keep project root at the repository root. [vercel.json](vercel.json) defines the commands.

- Install with `npm --prefix frontend/casual-docs ci --no-audit --no-fund`.
- Build with `npm --prefix frontend/casual-docs run build && node scripts/build-static.mjs`.
- Publish `web-build` with clean URLs enabled.
- Set only `RESEARCH_API_ORIGIN=https://your-service.onrender.com` for production before building. Set it for previews too if using them. Rebuild after changing it. Never configure Supabase secrets here.

The frontend calls Render directly. No Flask template processing or Vercel function is required. Upload only the release source. Never upload the local environment, caches or private documents.

## Manual verification

1. After both deployments start, run `python scripts/smoke_test_prod.py https://your-service.onrender.com https://your-production-domain.vercel.app` with your real domains. Check the API origin, health, CORS, workspace and template count.
2. In a browser open the homepage and workspace after the backend has idled. Check sample downloads and fonts. Upload a non-sensitive PDF, check progress, cancel and retry. Try a second concurrent submission and an oversized file. Confirm the next small job succeeds.
3. Structure the sample, switch templates, save and reopen. Exercise all seven exports, including print and customized layout. Verify feedback with a test submission and check the private Supabase record.
4. Review Render memory and structured logs during processing. Check for startup, matched request IDs, job peaks, exports and feedback status without submitted text, filenames or credentials. Confirm no secrets in the public build.
5. If needed, roll back the Render service and promote the preceding compatible Vercel deployment.
