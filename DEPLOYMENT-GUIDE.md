# Zero-Cost Production Deployment Guide — STRUCTURA (AGPLv3)

STRUCTURA operates at **\$0 infrastructure cost** with zero paid AI APIs or databases:
- **Backend:** Render Web Service (Free Plan, Python `3.11.9`, Gunicorn `1` worker / `4` threads, `512 MB` RAM).
- **Frontend:** Vercel Hobby Plan (personal/noncommercial static assets + PDF.js + Casual Docs bundle) **OR** single-provider Render-only Flask fallback (Render serves `/`, `/workspace`, and `/static/*` out of the box if Vercel is skipped).
- **Storage:** Browser-local IndexedDB (origin-scoped; note `localhost`, `127.0.0.1`, and production Vercel URLs hold distinct browser storage stores).
- **Source & License Disclosure:** Licensed under GNU AGPLv3 (`LICENSE`). Ensure the public source repository URL (<https://github.com/Charlie777-asd/ResearchNotebookStrcuturer>) remains reachable and corresponds to the deployed commit.

---

## Step 1 — Deploy Python Backend to Render (Free)
1. Push the approved repository state to GitHub (`Charlie777-asd/ResearchNotebookStrcuturer`).
2. In **Render Dashboard -> New -> Blueprint** (or Web Service), select the repo (uses [`render.yaml`](render.yaml)):
   - **Build Command:** `pip install --only-binary=:all: -r requirements.txt && npm --prefix frontend/casual-docs ci && npm --prefix frontend/casual-docs run build`
   - **Start Command:** `gunicorn --workers 1 --threads 4 --timeout 60 --bind 0.0.0.0:$PORT server:app`
   - **Health Check:** `/api/health`
   - Set `LOG_LEVEL=INFO`, `LOG_FORMAT=json` and `PYTHONUNBUFFERED=1` on Render. Use `LOG_FORMAT=console` in Windows CMD. After startup, check for `server.startup` and `api.response` in the service logs. A request without an incoming ID returns its generated correlation ID in `X-Request-Id`.
   - **Pre-configured Guardrails:** `RESEARCH_REQUIRE_JOBS=1`, `MAX_UPLOAD_MB=12`, `MAX_UPLOAD_FILES=4`, `RESEARCH_MAX_PDF_PAGES=24`, `RESEARCH_PDF_WORK_UNITS=32`, `RESEARCH_JOB_MEMORY_MB=390`, `OPENBLAS_NUM_THREADS=1`, `OMP_NUM_THREADS=1`.
3. Copy your deployed Render HTTPS URL (e.g. `https://structura-backend.onrender.com`).

## Step 2 — Deploy Static Frontend to Vercel Hobby (Optional Split Architecture)
1. Import the same GitHub repository in **Vercel -> New Project** (uses [`vercel.json`](vercel.json)).
2. Add Environment Variable before Build:
   - `RESEARCH_API_ORIGIN=https://<your-render-service>.onrender.com`
3. Vercel runs: `npm --prefix frontend/casual-docs ci && npm --prefix frontend/casual-docs run build && node scripts/build-static.mjs` -> outputs `web-build/`.
4. Copy your deployed Vercel HTTPS URL (e.g. `https://structura.vercel.app`) and set `CORS_ORIGINS=https://structura.vercel.app` on Render (**Environment Variables**), then trigger a manual Render redeploy.
*(Fallback: If deploying Render-only without Vercel, leave `CORS_ORIGINS` set to your Render URL and open `https://<your-render-service>.onrender.com` directly.)*

## Step 3 — Run Post-Deploy Smoke Test
```bash
python scripts/smoke_test_prod.py https://<your-backend>.onrender.com https://<your-frontend>.vercel.app
```

## Rollback Instructions
- **Render:** Render Dashboard -> Events / Deploys -> select prior healthy commit -> **Rollback to this deploy**.
- **Vercel:** Vercel Dashboard -> Deployments -> select previous production deployment -> **Promote to Production**.
- **Local Git:** `git revert <commit>` or restore tagged known-good checkpoint.
