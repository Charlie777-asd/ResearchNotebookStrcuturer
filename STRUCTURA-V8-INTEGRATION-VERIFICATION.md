# STRUCTURA V8 integration and release verification

**December 13, 2026 IST · Corpus and workflow prepared · Model and release gates pending**

The prepared corpus contains **38,380 real passages from 719 openly licensed articles** across 15 discovery strata. It comes from the official PMC Cloud mirror. Article-level license, citation, acquisition, checksums, split and label provenance are in the [dataset manifest](DATASET-MANIFEST.json) and [source ledger](output/v8/corpus/prepared/source-documents.jsonl). The source manifest and both package archives passed checksum verification.

| Split | Documents | Passages | Label status |
| --- | ---: | ---: | --- |
| Training | 569 | 30,518 | 8,384 weak heading labels, 22,134 unlabeled |
| Development pool | 75 | 4,179 | Unlabeled candidate passages |
| Independent test pool | 75 | 3,683 | Unlabeled candidate passages |

All 719 registered source families occupy one split. Every prepared target is unique after normalization. The corpus excluded 161 exact repeated passages. Frozen-model paraphrase screening and independent adjudication remain pending. Pool sizes describe available passages. They do not count independently reviewed labels.

| Weak training role | Support |
| --- | ---: |
| architecture implementation | 0 |
| background motivation | 2,684 |
| conclusion | 750 |
| data collection | 68 |
| dataset preparation | 23 |
| evaluation methodology | 13 |
| experimental results | 390 |
| future work | 29 |
| interpretation | 1,223 |
| limitations | 103 |
| literature related work | 116 |
| non academic | 398 |
| references | 2,280 |
| research objectives | 21 |
| training experimental procedure | 286 |
| unspecified | 0 |
| Unlabeled | 22,134 |

## Data quality and human work

The [blinded development packet](output/v8/reviews/dev.blind.csv) contains 2,507 passages from 40 documents. The [blinded test packet](output/v8/reviews/test.blind.csv) contains 1,553 passages from 32 documents. Give each packet independently to two reviewers and adjudicate disagreements with a third. Keep the final label file outside training and use the exact immutable pool hashes. Final packet discipline and role labels need reviewer verification. Private documents stay local.

A training-only spot check found methodological prose under Results and future-work language under Discussion. Heading-derived roles are weighted as weak supervision and never enter development or test as gold labels. No reviewer agreement has been measured. The outlined role audit also covers minority-role support, negation, numerical corrections and mixed passages. Genuine publicly licensed informal notebooks remain a coverage gap. The existing original notes are an optional training supplement.

## Measured workflow and application checks

- Consolidated application regression ran 107 Python tests with two journal fixtures skipped, and all ten JavaScript tests passed. The V8 protocol tests covered article-level licensing, family assignment, blinded labels, reviewer provenance, target-preserving windows and selective metrics. [Application regression](output/v8/application-regression.log) · [Protocol tests](output/v8/protocol-tests.log)
- 195 application files matched the recoverable checkpoint byte for byte. The current role-first engine, native editor, source-linked PS-9, versioning, scientific validation, Pulse-disabled configuration and exporters remain in place. Previous browser coverage remains in the [existing verification report](STRUCTURA-ACADEMIC-ENGINE.md). [Checkpoint comparison](output/v8/runtime-checkpoint-comparison.json)
- An isolated RLE lexical comparison exercised a source-anchored paragraph and its template projection. The portable tokenizer, PyTorch-to-ONNX FP32 parity and INT8 CPU inference ran on an **untrained export fixture**. This measures packaging compatibility. It yields no academic classification or compression claim about the prospective V8 model. [Export fixture record](output/v8/export-smoke.json) · [Corpus verification](output/v8/corpus-verification.json)

## Model and release decision

Qwen2.5-7B-Instruct is the registered frozen teacher. MiniLM is the student architecture. RoBERTa-base is the supervised capacity reference. Official public model revisions and licenses are pinned in the [model card](STRUCTURA-V8-MODEL-CARD.md). Teacher accuracy, distillation, trained ONNX artifacts, full-pipeline candidate comparison and target-host resource verification remain pending. The local workstation has CPU-only PyTorch. Hosted execution follows independently reviewed development labels and the overlap audit. The GPU memory and duration estimates are documented in the [training plan](STRUCTURA-V8-TRAINING-PLAN.md).

The historical 62.7% role-first result on 59 synthetic passages remains a regression reference. V8 has zero independent adjudicated final labels at this checkpoint. Its accuracy, macro-F1, coverage, accepted accuracy, calibration, confidence intervals, scientific-object checks and whole-server memory gate remain unmeasured for a trained V8 model. No model was adopted and no deployment was performed.

## Handover

1. Complete blind review and semantic overlap clearance. The review packets and public training corpus are prepared. Keep adjudicated final labels in the independent evaluator’s workspace.
2. Follow the [training notebook](STRUCTURA-V8-TRAINING.ipynb) using [the workflow ZIP](output/v8/structura-v8-workflow.zip) and [the public corpus ZIP](output/v8/structura-v8-public-corpus.zip). The notebook supports persistent checkpoint recovery. Run teacher evaluation before using any teacher labels.
3. Compare FP32 and INT8 on reviewed development data, then run the same-role comparison through the real RLE/SDI path. Freeze only an integrated improvement before scoring the sealed final set. Measure the complete server and parser-worker tree and rerun the scientific and editor regressions before adopting a model.

Application startup from the integrated repository:

```powershell
Set-Location -LiteralPath 'C:\Users\ADMIN\Desktop\Research Notebook Structurer'
$env:STRUCTURA_PULSE_ENABLED = '0'
$env:HF_HUB_OFFLINE = '1'
python server.py
```

Deliverables include the root plan, notebook, manifest and model card, the training-only package under `scripts/v8_train/`, `requirements-v8-train.txt`, the protocol test, and data and receipts under `output/v8/`. The [baseline backup](backups/structura-v8-pre-training-2026-12-13.zip) remains recoverable.
