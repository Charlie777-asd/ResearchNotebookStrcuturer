# STRUCTURA V8 noon release handoff

**December 13, 2026 IST · About 18 minutes · Path B · Existing 1.0 Public Beta staged for approval**

## Model work and release decision

- Verified the frozen corpus hashes and ran a lexical overlap screen over all 38,380 passages. The normalised exact check found zero cross-split duplicates. The near-duplicate screen produced 14 passage hits in 14 family pairs. Preliminary notes identify shared disclosures, funding and publishing text, and references. The dispositions remain blank. [Receipt](output/v8/noon/lexical-audit/OVERLAP-SCAN.json) · [Triage](output/v8/noon/lexical-audit/preliminary-triage.csv)
- The GPU scanner now preserves every passage hit and writes one adjudication row per source-family pair. The registered 0.90 semantic cutoff stays in place and all lexical hits are included. An executable test passed with 20,001 hits in one family pair and verified that incomplete or positive overlap findings cannot issue clearance. The three cached MiniLM arrays can be reused only with matching corpus and encoder metadata. [Focused Colab notebook](STRUCTURA-V8-TRAINING.ipynb) · [Replacement workflow ZIP](output/v8/noon/structura-v8-workflow.zip)
- The attached brief reported a Colab T4 and interrupted semantic scan. This session could neither access that browser session nor verify its checkpoints. No completed development reviews were present in the available workspace. The final test's 1,553-passage packet remained unlabeled in training and no final scores were produced.
- The focused GPU notebook checks the existing corpus, reuses the old overlap vectors where present, then runs one MiniLM GPU update and FP32/INT8 export as a smoke test. After independent review and overlap clearance it benchmarks the Qwen NF4 teacher. One 256-token MiniLM run starts only when the teacher and its approved training targets qualify. The actual GPU smoke, teacher scores, student weights and trained ONNX exports are pending. Local CPU training was not used.

The application has a recoverable [pre-training checkpoint](backups/structura-v8-pre-training-2026-12-13.zip). The [staged Public Beta ZIP](output/v8/noon/STRUCTURA-1.0-Public-Beta.zip) preserves the editor, source review, PS-9, versioning and seven exporters. It ships the existing role-first lexical fallback with Pulse disabled and asks users to review suggested placements. The historical 62.7% result is from 59 synthetic passages and does not establish beta accuracy on submitted documents. The release ZIP excludes corpora, notebooks, GPU requirements, experimental weights, backups and local environment files. Its UI offers the corresponding source ZIP and bundled notices. Public deployment remains subject to owner approval.

## Verification

- The staged server served the source ZIP with the expected checksum, enforced its configured CORS origin, and returned Pulse disabled. The staged TF-IDF profile peaked at **321.3 MiB** for the combined Windows server and parser process tree. Warm one-paragraph processing took 0.98 s. The 600-paragraph job took 22.18 s with source accounting. Concurrent admission returned 202 and 429. Cancellation and retry succeeded and a corrupt import recovered on the next job. Cold startup took 29.15 s during other verification work. [Stage checks](output/v8/noon/beta-staged-smoke.json) · [Resource measurements](output/v8/noon/beta-performance.json)
- The consolidated suites passed 106 Python and 10 JavaScript tests. Two optional journal PDFs were unavailable. Chrome passed the native editor, reload/restart, responsive layouts, mixed imports, PS-9, cancellation, and all seven exports. The staged frontend passed a clean dependency install, editor rebuild and static build. Exact Render/Linux installation and process-tree verification remain pending a hosted smoke test. [Regression log](output/v8/noon/final-regression.log) · [Browser results](output/v8/noon/browser/browser-results.json) · [Frontend build receipt](output/v8/noon/frontend-build.json)

## Resume V8

Place the replacement workflow ZIP in the existing private Colab folder and open the focused notebook on the existing free T4. Keeping the same `MyDrive/STRUCTURA-V8` folder preserves the existing `audit/`, `corpus/` and `runs/` state. The grouped scan writes `audit-grouped/OVERLAP-SCAN.json`, `candidates.jsonl` and `candidate-review.csv`; GPU smoke and teacher/student checkpoints go under `runs/`. If this session is to finish the scan, supply the notebook link or the three `*.vectors.npy` files and `audit/OVERLAP-SCAN.json`.

### Fastest independent development review

1. Unzip the [offline review kit](output/v8/noon/development-review/development-review-kit.zip). Send `reviewer-A.html` and `reviewer-B.html` to two people to work simultaneously in separate browser profiles or devices. The same 240 passages from 69 development documents appear in each copy, sampled before annotation across section strata and disciplines. The interface displays the passage, source link, context and ontology. Role fields start blank. Each reviewer exports their own completed CSV. [Offline browser check](output/v8/noon/offline-review-test.log)
2. Copy both reviewer CSVs and `development-quick.blind.packet.json` to `MyDrive/STRUCTURA-V8/reviews`, or reconcile locally with the command below. If there are conflicts, the adjudicator receives only those passages. If the reviewed set has fewer than five examples for any role, extend it with a predetermined development-only extension and reissue the matching packet. The teacher requires at least 200 complete readings. The quick packet is for development only.
3. Keep independent final review with its evaluator. The [training-only queue](output/v8/noon/development-review/training-weak-review.csv) samples existing heading suggestions for rapid review, sorted by least-supported roles. These suggestions remain weak training labels. Supervision from Qwen is released only after the teacher gate. [Training label counts](output/v8/noon/development-review/training-assistance.json)

```powershell
$prep = 'output/v8/corpus/prepared'
$review = 'output/v8/noon/development-review'
python -m scripts.v8_train.review reconcile "$prep/dev.pool.jsonl" "$review/development-quick.blind.packet.json" "$review/dev-review-a.csv" "$review/dev-review-b.csv" "$review/dev.adjudicated.jsonl" --reviewers reviewer-a reviewer-b
python -m scripts.v8_train.review_pack --disputes "$review/dev.adjudicated.conflicts.jsonl" --out "$review/dev-resolution.csv"
```

After the adjudicator completes the conflict CSV, re-run the same reconciliation command with `--reviewers reviewer-a reviewer-b adjudicator-c --resolution "$review/dev-resolution.csv"`. Use the reconciled development file for the teacher and leave the independent final labels with the evaluator. The [training plan](STRUCTURA-V8-TRAINING-PLAN.md) has the full protocol.

## Deployment after approval

Extract the beta ZIP to a clean directory. Use **that directory** as the source for Render and Vercel. Link Render to the revision of the staged source through its dashboard and retain `autoDeployTrigger: off`. This handoff leaves the existing remote untouched. [Render Blueprint fields](https://render.com/docs/blueprint-spec)

Render build and start commands:

```bash
pip install --only-binary=:all: -r requirements.txt
gunicorn --workers 1 --threads 4 --timeout 60 --bind 0.0.0.0:$PORT server:app
```

Set `CORS_ORIGINS` to the exact HTTPS Vercel origin. The staged blueprint provides `PYTHON_VERSION=3.11.9`, `STRUCTURA_PULSE_ENABLED=0`, `HF_HUB_OFFLINE=1`, `RESEARCH_REQUIRE_JOBS=1`, `MAX_UPLOAD_MB=12`, `MAX_UPLOAD_FILES=4`, `RESEARCH_MAX_PDF_PAGES=24`, `RESEARCH_PDF_WORK_UNITS=32`, `MAX_SESSIONS=4`, `RESEARCH_JOB_MEMORY_MB=390`, `OPENBLAS_NUM_THREADS=1` and `OMP_NUM_THREADS=1`. Render supplies `PORT`. A linked service can use the commands below. [Render CLI](https://render.com/docs/cli)

```text
render blueprints validate render.yaml
render deploys create <linked-service-id> --commit <approved-staged-commit> --wait --confirm
```

In the Vercel project, set the Production variable `RESEARCH_API_ORIGIN` to the exact HTTPS Render origin, with no path. Deploy from the clean extracts using the staged `vercel.json`. [Vercel CLI](https://vercel.com/docs/cli/deploy)

```text
npx vercel link
npx vercel --prod
```

Record production health, actual Render/Linux peak process-tree RSS, CORS, source download, and one upload → structure → review → save/reopen → export run before announcing the beta. The public footer links the checksummed corresponding source archive.
