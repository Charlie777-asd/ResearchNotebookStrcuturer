# STRUCTURA V8 training plan

**December 13, 2026 IST**

The 59-passage synthetic set remains a regression fixture. Training, model selection, and release evaluation use a separate, registered corpus. The V8 application files and current app startup are preserved. [Recoverable pre-training checkpoint](backups/structura-v8-pre-training-2026-12-13.zip)

## Corpus and licensing

Read [DATASET-MANIFEST.json](DATASET-MANIFEST.json) for source decisions, measured counts, and the location and checksum of the article ledger. Training candidates come from the official PMC Cloud XML archive, discovered with license-filtered Europe PMC queries. Ingestion checks the article-level CC BY or CC0 URL and records title, authors, DOI, acquisition URL and time, XML hash, family, and split. Bibliographic facts and eligible article prose are extracted with a source locator. Embedded third-party objects, figures, tables, and clearly credited reused passages stay outside the training pool. Additional author or third-party restrictions require separate review. The 15 discipline names are discovery strata. Annotators use the actual content to verify discipline when reporting comparative results. [PMC Cloud access](https://pmc.ncbi.nlm.nih.gov/tools/pmcaws/) · [PMC copyright](https://pmc.ncbi.nlm.nih.gov/about/copyright/) · [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) · [CC0](https://creativecommons.org/publicdomain/zero/1.0/)

- PubMed RCT abstracts, CSAbstruct and SciCite remain excluded from V8 training. The publication or repository metadata establish their provenance or annotation availability. V8 has no per-item reuse attestation for the full text quoted in those corpora. SciCite's citation-intent annotations answer a different question from this ontology. [PubMed RCT](https://github.com/Franck-Dernoncourt/pubmed-rct) · [CSAbstruct repository](https://github.com/allenai/sequential_sentence_classification) · [SciCite repository](https://github.com/allenai/scicite)
- arXiv requires a reuse license for the specific article version. Its default distribution permission alone does not establish that. The publisher's explicitly CC-BY cross-disciplinary Elsevier corpus is a viable expansion source. The official file metadata was accessible, and the archive range fetch returned HTTP 403 here. Published protocols.io material has CC BY terms, while privately stored and externally hosted protocols have separate permissions. These sources currently contribute zero prepared rows. [arXiv license options](https://info.arxiv.org/help/license/index.html) · [Elsevier OA CC-BY Corpus](https://elsevier.digitalcommonsdata.com/datasets/zm33cdndxs/1) · [Published protocols](https://www.protocols.io/help/getting-started/understanding-public-and-private-content-on-protoc)
- The earlier 141 original synthetic training passages remain an optional supplement for informal notes, negation, ambiguity and other hard cases. The training command requires a substantive public corpus and a reviewed development split. The synthetic development/test portions are outside the V8 training and release path.

## Annotation protocol

The 16 primary role IDs stay compatible with RLE/SDI. The role codebook is in [common.py](scripts/v8_train/common.py). Annotate a passage’s main scientific function. When two functions are present, record secondary roles or exact character spans. Enter secondary roles and qualifiers separated by `|`, using the registered keys. For optional segmentation, enter `[{"start": 0, "end": 42, "role": "research_objectives"}]` with zero-based, half-open character offsets. Keep negation, uncertainty, planned, prior/current, preliminary, final, corrected, theoretical, observational and hypothesis as qualifiers where relevant. Do not turn missing evidence into a negative finding.

Examples of annotation decisions:

- A sentence that reports a threshold observed in a trial is a finding. A sentence that uses a threshold to stop training is a procedure. A sentence about scoring error belongs to evaluation methodology.
- A cited paper's result belongs to related work when the passage's function is to describe that prior work. An author using the citation to explain a current observation may use interpretation as the primary role and prior work as a qualifier.
- Mark a passage that merely records a planned run as future work or research objectives according to its function. A future run supplies no observed result.
- Use `unspecified` when the source gives too little context for a reproducible classification. Keep genuine administrative text as `non_academic`.

**Remaining human annotation.** Give separate copies of each blinded packet to two reviewers. Keep the source text and hashes intact. Hide weak and model-generated labels. Resolve disagreements with a third reviewer. The script reports per-role support, raw agreement, Cohen's κ and counts adjudicated disagreements. Development should reach the proposed 2,000–5,000 passages with support across all 16 roles. A 200-passage minimum with five examples per role is only the command's technical floor. The final gate requires at least 1,000 independently reviewed real passages, aiming for 1,000–2,000, plus full scientific-document cases for native structure and source integrity.

If the first packets lack roles, extend independent annotation within the same preassigned splits using eligible sources and report the final role counts. Use a fresh snapshot and new held-out registry if family membership or split assignments change. Retain the old 59 examples only as regression evidence. The supervised preparation records weak section mappings as weak and preserves their lower training weight. Reviewer decisions remain the evaluation authority.

Document families group matching DOIs, normalized titles, shared substantive paragraphs and near-duplicate word shingles before splitting. Exact repeated passages are removed with held-out priority. The frozen MiniLM overlap scan proposes semantic matches from unlabeled passages. Review all flagged pairs, group or exclude confirmed leaks, and regenerate the split before clearing it. The scan threshold and coverage are recorded. It screens for paraphrases rather than guaranteeing their absence.

## Model gates and compute

| Stage | Selected experimental candidate and decision rule | Planning estimate |
| --- | --- | --- |
| Frozen teacher | Qwen2.5-7B-Instruct, NF4, constrained choice over 16 registered roles. An independently reviewed development set determines whether teacher supervision can be used. The pilot gates are 80% accuracy, 0.72 macro-F1, 50% classifiable coverage and 90% accepted accuracy. Only roles with at least five accepted reviewed examples and 90% accepted accuracy can contribute soft targets. | Estimate 7–12 GiB peak GPU memory. At 0.3–1.5 seconds per passage, 20,000 scored passages require about 1.7–8.3 GPU hours. The notebook logs timing and resumes completed shards. |
| Supervised reference | RoBERTa-base provides a comparable contextual reference to DeBERTa. Its publisher checkpoint has SafeTensors, and it supports the same sequence windows. | Estimate 6–12 GiB with small batches. About 1–4 GPU hours for a full reference run, depending on windows and the actual corpus. |
| Specialized student | MiniLM-L12-H384. Compare 256 and 512 tokens on the same 25% of training families. Continue with 50% and 100% using the selected window, then use seeds 13, 41 and 79 on the full run. Evaluate by development macro-F1, overall accuracy and selective performance. Use independently reviewed development data for calibration and stopping. | Estimate 3–8 GiB. About 30–150 minutes per full seed on a T4, or roughly 2–9 GPU hours for the staged student program. |
| CPU artifact | Export FP32, check the source checkpoint and token IDs, then dynamically quantize linear weights to INT8. Re-score each artifact with the same source input and labels. Compare release candidates inside the existing RLE/SDI pipeline. | Local and deployment-host latency and RSS require measurement. The complete process-tree target remains approximately 390 MiB. |

These are provisioning estimates, not measured GPU results. Free GPU session duration and quota vary. The notebook writes teacher shards, Transformer checkpoints, model/optimizer state, model-selection receipts and timing to persistent storage. [Colab resource limits](https://research.google.com/colaboratory/faq.html)

The input transform keeps the contiguous target intact across one or more windows, preserves its explicit boundary, and adds source headings and immediate same-section context in the available budget. The training, local CPU scoring and prospective runtime contract use the same token IDs, padding and label order. CPU scoring uses ONNX Runtime and the saved fast tokenizer. Probabilities are calibrated on the registered development set. The independent scoring receipt locks both ONNX hashes, preprocessing and RLE code. A candidate first has to improve against both baseline paths on development while preserving source integrity.

## Notebook execution and recovery

1. Open [STRUCTURA-V8-TRAINING.ipynb](STRUCTURA-V8-TRAINING.ipynb). Copy [the workflow archive](output/v8/structura-v8-workflow.zip) and [the prepared public corpus](output/v8/structura-v8-public-corpus.zip) to the private notebook workspace. On Colab set **Runtime → Change runtime type → T4 GPU** and use the mounted `MyDrive/STRUCTURA-V8` folder. On Kaggle mount a private input named `structura-v8` and enable GPU and internet for public dependencies.
2. Run setup and corpus cells. If using the supplied snapshot, retain its corpus instead of reacquiring before annotation. Blind packets can be created locally with the commands below, then supplied to reviewers. Run overlap screening, adjudicate candidate links and reconcile reviewed development labels. Keep the final labels and seal on the independent evaluator’s machine.
3. Run the teacher benchmark, eligible supervision, student and export cells. An interrupted Colab run resumes after mounting the same folder and re-running the same cell with the same dataset, seed, flags and budgets. Teacher shards and the last complete training checkpoint are reused. On Kaggle retain a private output version and restore its `STRUCTURA-V8` directory at the same working path.
4. Bring the selected ONNX directory and development receipts back to the integrated desktop repository. Run the development comparison below. Freeze only a better integrated INT8 candidate with intact source accounting. The evaluator then imports the sealed final set and runs the final comparison. A changed candidate after examining final results requires a fresh independently sealed test.

```powershell
$base = 'output/v8/corpus/prepared'
python -m scripts.v8_train.review packet "$base/dev.pool.jsonl" output/v8/reviews/dev.blind.csv --target 2500
python -m scripts.v8_train.review packet "$base/test.pool.jsonl" output/v8/reviews/test.blind.csv --target 1500
python -m scripts.v8_train.review reconcile "$base/test.pool.jsonl" output/v8/reviews/test.blind.packet.json output/v8/evaluator/reviewer-a.csv output/v8/evaluator/reviewer-b.csv output/v8/evaluator/test.adjudicated.jsonl --reviewers reviewer-a reviewer-b
python -m scripts.v8_train.review seal output/v8/evaluator/test.adjudicated.jsonl output/v8/audit/CLEARED.json output/v8/evaluator/SEALED.json
python -m scripts.v8_train.evaluate development --data output/v8/reviews/dev.adjudicated.jsonl --artifact output/v8/selected-onnx --out output/v8/desktop-development.json
python -m scripts.v8_train.evaluate freeze --data output/v8/desktop-development.json --artifact output/v8/selected-onnx --out output/v8/FROZEN.json
python -m scripts.v8_train.evaluate final --data output/v8/evaluator/test.adjudicated.jsonl --seal output/v8/evaluator/SEALED.json --frozen output/v8/FROZEN.json --artifact output/v8/selected-onnx --out output/v8/evaluator/V8-FINAL.json
```

To rebuild public data in an internet-enabled environment, run `python -m scripts.v8_train.corpus acquire --source output/v8/corpus/pmc-cloud --per-topic 48 --transport pmc-s3` then `python -m scripts.v8_train.corpus prepare --source output/v8/corpus/pmc-cloud --out output/v8/corpus/prepared`.

If reconciliation emits a conflict file, put the adjudicator's decisions for those IDs into a copy of the review CSV. Re-run reconciliation with `--reviewers reviewer-a reviewer-b adjudicator-c --resolution <path-to-csv>`. Keep all three review files and the receipt with the independent evaluator.

The final report must include 95% accuracy, 0.93 macro-F1, 90% coverage and 98% accuracy among auto-placed passages as explicit gates, with document-family confidence intervals and all denominators. Full-document checks include the native editor, PS-9, versioning, seven exporters, provenance, exact numeric and scientific-object preservation, loader, cancellation and recovery. Verify the complete running server and worker under the production memory target. These remain release gates even if the classification experiment passes.
