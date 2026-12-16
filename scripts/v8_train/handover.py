"""Package the public training workflow and record the actual prepared corpus."""
from __future__ import annotations

import argparse
from pathlib import Path
import json
from zipfile import ZIP_DEFLATED, ZipFile

from .common import file_digest, write_json

ROOT = Path(__file__).resolve().parents[2]
README = "STRUCTURA-V8-TRAINING-PLAN.md"
WORKFLOW = "structura-v8-workflow.zip"
PUBLIC_DATA = "structura-v8-public-corpus.zip"
SOURCE_REVIEW = [
    {"id": "pmc-open-access", "eligible_stage": "train, weak-label review queues, candidate independent sourcing",
     "source": "https://pmc.ncbi.nlm.nih.gov/tools/pmcaws/",
     "discovery": "https://www.ebi.ac.uk/europepmc/webservices/rest/search",
     "rights": "Recorded explicit per-article CC BY 1.0–4.0 or CC0 1.0 URLs. Original attribution retained.",
     "status": "included when the stored XML passes verification"},
    {"id": "pubmed-rct", "source": "https://github.com/Franck-Dernoncourt/pubmed-rct", "status": "excluded",
     "rights": "Public benchmark origin reviewed. Underlying abstracts lack per-item verified reuse rights in the local copy."},
    {"id": "csabstruct", "source": "https://github.com/allenai/sequential_sentence_classification", "status": "excluded",
     "rights": "Repository Apache-2.0 notice observed. The individual abstract text was not independently cleared."},
    {"id": "scicite", "source": "https://github.com/allenai/scicite", "status": "excluded",
     "rights": "Repository Apache-2.0 notice observed. Citation snippets have no V8 source-level redistribution attestation.",
     "notes": "Citation-intent supervision differs from primary passage roles."},
    {"id": "arxiv", "source": "https://info.arxiv.org/help/license/index.html", "status": "investigated, not imported",
     "rights": "Exact per-version CC BY or CC0 required. Default arXiv distribution license is not sufficient for this corpus."},
    {"id": "elsevier-oa-cc-by", "source": "https://elsevier.digitalcommonsdata.com/datasets/zm33cdndxs/1",
     "doi": "10.17632/zm33cdndxs.1", "rights": "Publisher dataset declared CC BY 4.0.",
     "status": "archive blocked; non-imported alternative", "archive_bytes": 1009309999,
     "archive_sha256": "5317d628f09690207cbc68adc12d21c94d8fbeec6a1d106663cda9577f901249"},
    {"id": "protocols-io", "source": "https://www.protocols.io/help/getting-started/understanding-public-and-private-content-on-protoc",
     "status": "investigated, not imported",
     "rights": "Public published protocols are CC BY. Access and rights checks apply separately to each record and linked material."},
    {"id": "structura-supplement", "source": "data/academic-model/corpus.txt",
     "status": "optional, only original training split", "rights": "Repository AGPLv3.",
     "eligible_stage": "training only", "notes": "141 original authored examples. The prior 59-passage regression set is excluded."},
]


def pack(path, records):
    temp = path.with_suffix(".tmp")
    with ZipFile(temp, "w", ZIP_DEFLATED, compresslevel=5) as archive:
        for source, name in records:
            archive.write(source, name)
    with ZipFile(temp) as archive:
        if archive.testzip() is not None:
            raise ValueError("Package CRC verification failed.")
    temp.replace(path)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prepared", type=Path, required=True)
    parser.add_argument("--out", type=Path, default=ROOT / "output/v8")
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    files = sorted((ROOT / "scripts/v8_train").glob("*.py"))
    files += [ROOT / entry for entry in ("LICENSE", "requirements-v8-train.txt", "STRUCTURA-V8-TRAINING.ipynb",
              README, "STRUCTURA-V8-MODEL-CARD.md", "data/academic-model/corpus.txt")]
    pack(args.out / WORKFLOW, [(file, file.relative_to(ROOT).as_posix()) for file in files])
    prepared_files = ("source-documents.jsonl", "train.weak.jsonl", "dev.pool.jsonl", "test.pool.jsonl", "DATASET-REALIZATION.json")
    corpus_package = None
    summary = None
    if (args.prepared / "DATASET-REALIZATION.json").exists():
        pack(args.out / PUBLIC_DATA, [(args.prepared / file, "prepared/" + file) for file in prepared_files])
        corpus_package = {"path": f"output/v8/{PUBLIC_DATA}", "sha256": file_digest(args.out / PUBLIC_DATA)}
        summary = json.loads((args.prepared / "DATASET-REALIZATION.json").read_text(encoding="utf-8"))
    manifest = {
        "version": "structura-v8-1", "status": "corpus prepared; independent annotation pending" if summary else "corpus acquisition pending",
        "realization": summary, "sources": SOURCE_REVIEW, "prepared_snapshot": args.prepared.resolve().relative_to(ROOT).as_posix(),
        "source_document_ledger": (args.prepared / "source-documents.jsonl").resolve().relative_to(ROOT).as_posix(),
        "per_source_fields": ["id", "title", "authors", "doi", "source_url", "acquisition_url", "acquired_at_utc",
                              "license_url", "raw_sha256", "annotation_method", "family_id", "split"],
        "public_corpus_package": corpus_package,
        "workflow_package": {"path": f"output/v8/{WORKFLOW}", "sha256": file_digest(args.out / WORKFLOW)},
        "reviewed_development_passages": 0, "sealed_final_passages": 0,
        "train_target_passages": [20000, 50000], "development_target_passages": [2000, 5000],
        "independent_test_target_passages": [1000, 2000],
    }
    write_json(ROOT / "DATASET-MANIFEST.json", manifest)


if __name__ == "__main__":
    main()
