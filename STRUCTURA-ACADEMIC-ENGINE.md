# STRUCTURA academic engine verification

**December 12, 2026 (IST) · Integrated desktop repository · Production gate unmet**

## Architecture decision

The previous classifier scored template sections first and SDI derived academic roles from the selected layout. For lightly headed prose, that coupled the scientific interpretation to template choice and overstated uncertain assignments. The sentence-based review pass also handled formats differently, and the assembly ledger used a set of anchors, which hid repeated rendering. Ask could index a warning through its empty-document fallback or return both rows of a table in response to a named-row question.

- Retained the format adapters, BGE INT8 service, existing academic head, evidence index, Casual Docs and native Word package, PS-9, version history, Source Compare, and existing exporters. Pulse remained disabled on the local application.
- Added a role-first ontology with hierarchical provisional roles, source-scoped headings, bounded semantic inference, source-order statements with offsets, and explicit uncertain or unsupported content. The template planner consumes role decisions and structural links. Metadata preserves its own destination. Manual and Preserve & Format keep source order and original authoring decisions.
- SDI includes stable source and parent identities, source coordinates where available, local passage offsets, ordered objects, and references to retained native payloads. It records role candidates, processing state, and source-linked review. Exact duplicates and source-only objects remain traceable.
- Added independent assembly checks for source identifiers and provenance, unexpected repeated anchors, text and numeric changes, native formulas and table spans, metadata placement, and duplicate template headings. Uncertain scans retain an image. Ask excludes generated warnings and reads explicitly identified flat-table cells with their source.
- Parser cancellation holds admission while a dispatched worker stops and cleans staged input. Retries reuse the existing job API and its resource limit.

## Sealed generalization evaluation

The benchmark contains 59 original synthetic passages in eight document groups and eight disciplines. It was frozen before the architectural implementation. S01–S15 were compatibility fixtures. Accuracy includes every passage, counting abstention on a known role as an error. The reported accepted accuracy covers automatically placed passages only. The five-bin ECE below describes the policy score. Production probability calibration remains pending.

| RLE pipeline | Accuracy | Macro-F1 | Automatic coverage | Accuracy on accepted | Accepted ECE |
| --- | ---: | ---: | ---: | ---: | ---: |
| Integrated baseline | 39.0% | 0.347 | 83.1% | 34.7% | 0.199 |
| Role-first with BGE INT8 | 62.7% | 0.698 | 54.2% | 96.9% (31/32) | 0.127 |
| Same policy with lexical fallback | 62.7% | 0.701 | 52.5% | 100% (31/31) | 0.133 |

All eight final documents passed source accounting and HTML template order. The evaluation JSON contains per-role precision and recall, confusion matrices, discipline and document-type results, and individual predictions. Hard cases include unheaded background material, procedure wording, and distinctions between future work and interpretation. One local BGE rerun changed automatic coverage by one passage while overall accuracy remained 62.7%. The sample is small and author-labelled. A separately annotated corpus of real research documents is still needed for a release claim.

[Baseline evaluation](output/academic-engine/baseline.json) · [Final evaluation](output/academic-engine/final.json) · [Lexical comparison](output/academic-engine/lexical.json)

## Focused model experiment

The open training corpus contains 141 passages from 16 documents. Development contains 41 passages from five separate documents. The 59 sealed passages were scored only after training and calibration. All are original synthetic passages under the repository’s AGPLv3 terms. The corpus includes multiple research disciplines, informal notes, explicit negation, numerical corrections, roles with similar vocabulary, and irrelevant or insufficient-context content. The split checker rejects document overlap and normalized exact or near-duplicate passages across splits. The existing head’s local training report describes its PubMed RCT input as CC BY 4.0. The upstream repository establishes the origin and role coverage. This experiment retains the existing artifact and uses original text for new training. [Upstream PubMed RCT](https://github.com/Franck-Dernoncourt/pubmed-rct)

| Model-only candidate | Accuracy | Macro-F1 | Auto coverage | All-item ECE | Median / p95 CPU | Sampled peak RSS |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Existing BGE INT8 and legacy head | 20.3% | 0.096 | 0% | 0.089 | 19.07 / 29.61 ms | 266.4 MiB |
| Frozen BGE with a new contextual head | 27.1% | 0.229 | 0% | 0.114 | 55.59 / 107.49 ms | 269.1 MiB |
| Small contextual transformer FP32 | 20.3% | 0.120 | 0% | 0.045 | 0.54 / 0.66 ms | 82.7 MiB |
| Small contextual transformer INT8 | 23.7% | 0.136 | 0% | 0.069 | 0.62 / 0.83 ms | 79.1 MiB |

The model-only table counts forced top-role accuracy and separately measures automatic coverage. Temperature and abstention were chosen only on development. Zero coverage means no model met the development policy of at least eight decisions with 90% accepted accuracy. The small transformer’s ONNX artifact went from 1,692,237 to 1,649,139 bytes after dynamic INT8 quantization and was rescored. These are isolated Windows CPU measurements. The frozen control has the highest model-only accuracy locally. Model selection for release retained the existing local runtime and rejected all replacement candidates.

SetFit fine-tuning, pretrained MiniLM fine-tuning, and optional DeBERTa distillation remain pending. The local installation has CPU-only PyTorch, no SetFit/Transformers training stack, and the configured package index returned no SetFit distribution. The workbook has separate training, development selection, FP32/INT8 scoring, and optional teacher cells. Its code and companion archive were validated locally. GPU execution and exported GPU-trained artifacts remain unverified. BGE-small, MiniLM and the optional DeBERTa checkpoint have MIT model cards. Follow their notices when redistributing derived artifacts. [BGE-small](https://huggingface.co/BAAI/bge-small-en-v1.5) · [SetFit documentation](https://huggingface.co/docs/setfit/en/quickstart) · [MiniLM](https://huggingface.co/microsoft/MiniLM-L12-H384-uncased) · [DeBERTa](https://huggingface.co/microsoft/deberta-v3-base)

1. Open [the training notebook](scripts/academic_model_colab.ipynb) in Colab, choose a free GPU runtime, and upload [the companion archive](output/academic-engine/colab-inputs.zip). Kaggle can use the same notebook with a GPU, internet for public dependencies and checkpoints, and the archive mounted as an input.
2. Run setup, split validation, and the SetFit/MiniLM training and development cells. Enable the teacher cell only if the development criteria warrant it. Then run both CPU scoring variants and save the final results archive.
3. To extend the corpus, add one source per document ID, record its source and license, apply the ontology before assigning splits, and keep derivatives or paraphrases in their parent split. Use two reviewers and adjudicate ambiguous labels on a fresh sealed set with independently authored papers and notes. Route privately held or license-unclear material to local preparation and keep it out of hosted training.
4. Require the independent 95% accuracy gate, viable automatic coverage, successful INT8 re-evaluation, and a full server-plus-worker measurement on the target environment before runtime adoption.

Local reproduction from the repository root:

```powershell
$env:HF_HUB_OFFLINE = '1'
python scripts/evaluate_academic.py --output output/academic-engine/final.json
python scripts/academic_model_experiment.py check
python scripts/academic_model_experiment.py legacy
python scripts/academic_model_experiment.py frozen
python scripts/academic_model_experiment.py train-tiny
python scripts/academic_model_experiment.py tiny-fp32
python scripts/academic_model_experiment.py tiny-int8
```

## Compatibility and resources

- Final consolidated regression passed 100 of 102 Python tests and all 10 JavaScript tests. Two journal tests require local PDF fixture paths. A full Chrome run earlier in this pass covered the primary editor, seven exports (PDF, DOCX, RTF, TXT, Markdown, LaTeX, HTML), live upload, responsive widths, mixed imports, cancellation/retry, PS-9, and Pulse against a mocked Supabase. Final targeted Python checks also exercised native figure placement, cancellation ownership, OCR fallback, and provenance.
- Windows loopback measurements taken during other local verification work were 21.00 s server cold start, 31.25 s cold one-paragraph job, 0.37 s warm, and 31.93 s for 600 source paragraphs. Sampled worker peak was 168.4 MiB and combined server-plus-worker peak was 198.8 MiB. A separate first-embedding probe added 55.3 MiB to its process RSS. Concurrent job admission produced HTTP 202 and 429. Cancellation returned 200 and retry admission took 314 ms. A corrupt PDF produced 400, followed by a successful structure job.
- Quantitative tests caught corrupted values, foreign anchors, repeated anchors, row misassociation, and generated-placeholder evidence. Scanned-page recovery was verified with injected unreliable OCR. A real Tesseract run, the two external journal fixtures, larger independently annotated evaluation, and production memory limits remain pending. Exact equation recovery remains limited to reliable native structures or source-linked review. Whole-document verification of scientific claims and multilingual role accuracy remain open.

[Final regression](output/academic-engine/regression-verified.log) · [Browser run](output/academic-engine/browser/browser-results.json) · [Editor screenshot](output/academic-engine/browser/engine-structure-preview.png) · [Performance](output/academic-engine/performance.json) · [Model memory](output/academic-engine/model-memory.json)

## Startup and recovery

```powershell
Set-Location -LiteralPath 'C:\Users\ADMIN\Desktop\Research Notebook Structurer'
$env:STRUCTURA_PULSE_ENABLED = '0'
$env:HF_HUB_OFFLINE = '1'
python server.py
```

Open [the local application](http://127.0.0.1:5050). The [verified baseline ZIP](backups/academic-engine-baseline.zip) contains the pre-change repository files, local model assets, built editor assets and Git baseline metadata. To recover, extract it to a separate folder and compare before replacing current files.

## Files changed in this pass

- Intake and worker files include `server.py`, `research_jobs.py`, `native_classifier.py`, `research_engine/retrieval/chunk_manager.py`, `research_engine/extraction/ocr_extractor.py`, `research_engine/extraction/pdf_extractor.py`, `research_engine/extraction/table_image_extractor.py`.
- SDI and classification files include `research_engine/intelligence/academic_roles.py`, `section_classifier.py`, `trained_classifier.py`, `sdi.py`, `research_evidence.py`, `evidence_index.py`, and `research_engine/preprocessing/sentence_segmenter.py`.
- Planning, validation and retrieval files include `research_engine/structuring/document_planner.py`, `document_builder.py`, `research_engine/validation/source_ledger.py`, `validators.py`, `research_engine/document_text.py`, `research_engine/retrieval/context_retriever.py`, and `research_engine/assistant/ask_engine.py`.
- Verification and experiment files include `tests/test_academic_architecture.py`, `tests/fixtures/academic_holdout.json`, `data/academic-model/corpus.txt`, `scripts/evaluate_academic.py`, `scripts/measure_academic_engine.py`, `scripts/academic_model_experiment.py`, `scripts/academic_model_gpu.py`, `scripts/academic_model_colab.ipynb`, these reports, and results under `output/academic-engine/`.
