# STRUCTURA V8 model card and licensing notices

**Status on December 13, 2026 IST:** candidate specification. No V8 checkpoint or optimized artifact has passed training or release evaluation.

## Registered models

| Model | Role | Registered revision | Upstream license and artifact |
| --- | --- | --- | --- |
| Qwen/Qwen2.5-7B-Instruct | Frozen NF4 teacher for development evaluation and gated training supervision | `a09a35458c702b33eeacc393d103063234e8bc28` | Apache 2.0, upstream SafeTensors. [Publisher card](https://huggingface.co/Qwen/Qwen2.5-7B-Instruct/tree/a09a35458c702b33eeacc393d103063234e8bc28) |
| FacebookAI/roberta-base | Supervised capacity reference | `e2da8e2f811d1448a5b465c236feacd80ffbac7b` | MIT, upstream SafeTensors. [Publisher card](https://huggingface.co/FacebookAI/roberta-base/tree/e2da8e2f811d1448a5b465c236feacd80ffbac7b) |
| microsoft/MiniLM-L12-H384-uncased | Lightweight student and frozen overlap-screening encoder | `44acabbec0ef496f6dbc93adadea57f376b7c0ec` | MIT, upstream PyTorch weights. Use updated PyTorch for training and SafeTensors for newly saved checkpoints. [Publisher card](https://huggingface.co/microsoft/MiniLM-L12-H384-uncased/tree/44acabbec0ef496f6dbc93adadea57f376b7c0ec) |

Before distributing a final artifact, attach the selected upstream license and copyright notice, article attribution ledger, derived preprocessing notes, application license, measured benchmark, and artifact hashes. The registered software uses the repository's AGPLv3 terms. Article content retains the license stored per source. No redistribution terms are inferred from public access alone. [DATASET-MANIFEST.json](DATASET-MANIFEST.json) · [Application license](LICENSE)

## Output contract

The model proposes a role for English academic passages under the current 16-role ontology. Roles carry scores and optional source-bound context. RLE/SDI remains responsible for deterministic planning, provenance, validation and scientific object preservation. A low-confidence result is reviewed using the original source. The learned classifier cannot rewrite an equation, value, unit, or research claim.

The prospective portable artifacts are `role.fp32.onnx`, `role.int8.onnx`, the checksummed tokenizer directory, and `CONTRACT.json`. The latter pins label order, special tokens, input size, exported hashes and reference checkpoint. On release, attach the pre-frozen dev-derived policy and the production memory profile. The exported inference path uses CPU ONNX Runtime and the fast tokenizer. GPU dependencies remain outside the deployed application.

The planned corpus is English-language and biased toward journal article structure. Independent evaluation should explicitly cover experimental and theoretical disciplines, informal research notes, administrative text, ambiguity, negation and corrections. Verify actual role support and error rates for each slice before releasing.
