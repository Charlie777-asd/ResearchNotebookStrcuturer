"""Compare CPU artifacts and the real RLE/SDI pipeline on one registered protocol."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from contextlib import contextmanager, nullcontext
import json
from pathlib import Path
from statistics import median
import subprocess
import sys
from tempfile import TemporaryDirectory
import threading
import time
from unittest.mock import patch

import numpy as np
import psutil

from .common import LABELS, file_digest, load_rows, write_json
from .export import CpuRoles
from .metrics import EXCLUDED, evaluate as score_metrics, select_policy, softmax
from .teacher import reviewed_development

MODES = ("baseline_bge", "baseline_lexical", "student_fp32", "student_int8",
         "integrated_fp32", "integrated_int8")
PROTECTED_ROLES = {"administrative", "title", "publication_metadata", "references", "mathematical_definition"}
GATES = {"accuracy": .95, "macro_f1": .93, "classifiable_coverage": .90, "accepted_accuracy": .98}
ROOT = Path(__file__).resolve().parents[2]


def sources_hash():
    files = [
        "scripts/v8_train/common.py", "scripts/v8_train/export.py", "scripts/v8_train/evaluate.py",
        "scripts/v8_train/metrics.py", "research_engine/intelligence/academic_roles.py",
        "research_engine/intelligence/section_classifier.py", "research_engine/intelligence/sdi.py",
        "research_engine/structuring/document_planner.py", "research_engine/structuring/document_builder.py",
        "research_engine/validation/source_ledger.py", "templates_library.py",
    ]
    return {file: file_digest(ROOT / file) for file in files}


@contextmanager
def memory_sample():
    stop = threading.Event()
    peak = {"rss_mib": 0.0, "process_tree_mib": 0.0}
    proc = psutil.Process()

    def sample():
        while not stop.is_set():
            try:
                rss = proc.memory_info().rss / 2**20
                children = 0
                for p in proc.children(recursive=True):
                    try:
                        children += p.memory_info().rss / 2**20
                    except psutil.Error:
                        continue
                peak["rss_mib"] = max(peak["rss_mib"], rss)
                peak["process_tree_mib"] = max(peak["process_tree_mib"], rss + children)
            except psutil.Error:
                break
            stop.wait(.02)
    thread = threading.Thread(target=sample, daemon=True)
    thread.start()
    try:
        yield peak
    finally:
        stop.set()
        thread.join()


def _rle_prob(projection):
    role = projection.get("academic_role") or projection.get("primary_role")
    if role == "administrative":
        role = "non_academic"
    top = role if role in LABELS else "unspecified"
    raw = float(projection.get("confidence") or 0) / 100
    confidence = max(1/len(LABELS) + .0001, min(1., raw))
    probabilities = np.full(len(LABELS), (1 - confidence) / (len(LABELS) - 1))
    probabilities[LABELS.index(top)] = confidence
    return probabilities


def _runtime(rows, learner=None, learned_policy=None, lexical=False):
    from bs4 import BeautifulSoup
    from research_engine.intelligence import section_classifier as rle
    from research_engine.intelligence import semantic_service
    from research_engine.intelligence.academic_roles import PARENTS, statement_scope
    from research_engine.structuring.document_builder import build_structured_document
    from research_engine.structuring.document_planner import _section_for_role
    from templates_library import get_template

    template = get_template("ieee")
    section_profiles = {}
    for section in template["sections"]:
        for role in [section["id"], *rle.resolve_section_roles(section)]:
            section_profiles.setdefault(role, section["id"])
    registered = rle.infer_academic_roles
    positions = {row["id"]: i for i, row in enumerate(rows)}
    grouped = defaultdict(list)
    baseline_backends = Counter()
    for row in rows:
        grouped[row["document_id"]].append(row)

    def infer(blocks, config=None):
        decisions = registered(blocks, config)
        baseline_backends.update(str(decision.get("classification_backend") or "unreported") for decision in decisions)
        if learner is None:
            return decisions
        probabilities = softmax(learner.predict([block["v8_context"] for block in blocks]), learned_policy["temperature"])
        for block, base, distribution in zip(blocks, decisions, probabilities):
            if (block.get("review_reason") or block.get("review_only") or block.get("source_only")
                    or base["primary_role"] in PROTECTED_ROLES
                    or base["role_source"] in {"source_heading", "native_object", "explicit_label"}):
                continue
            i = int(distribution.argmax())
            score, learned = float(distribution[i]), LABELS[i]
            if score < learned_policy["threshold"] or i in EXCLUDED:
                continue
            base.update(primary_role=learned, academic_role=PARENTS.get(learned, learned), status="assigned",
                        confidence=int(round(100 * score)), classification_score=round(100 * score, 1),
                        reason="Measured candidate used in the isolated V8 comparison",
                        classification_backend="v8-evaluation", **statement_scope(block["text"], learned))
            base["role_candidates"] = [{"role": LABELS[index], "score": float(100 * distribution[index]),
                                         "signal": "calibrated_candidate"} for index in np.argsort(-distribution)[:4]]
            for role_span in base.get("statements", []):
                if role_span.get("role") == "unspecified":
                    role_span["role"] = learned
            base["v8_probabilities"] = distribution.tolist()
        return decisions

    rss_before = psutil.Process().memory_info().rss / 2**20
    probabilities = np.empty((len(rows), len(LABELS)))
    accepted = np.zeros(len(rows), dtype=bool)
    quality = {"documents": 0, "fully_accounted": 0, "provenance_violations": 0, "evidence_warning_hits": 0,
               "ledger_failures": {}, "projection_correct": 0, "projection_count": 0}
    durations = []
    backends = Counter()
    fallback = patch.object(semantic_service.SEMANTIC_SERVICE, "is_available", return_value=False) if lexical else nullcontext()
    if not lexical and not semantic_service.SEMANTIC_SERVICE.is_available():
        raise ValueError("The BGE comparison requires the provisioned production BGE assets.")
    with fallback, patch.object(rle, "infer_academic_roles", side_effect=infer), memory_sample() as memory:
        for doc, entries in grouped.items():
            ordered = sorted(entries, key=lambda row: row["order"])
            blocks = [{"id": r["id"], "source_identity": r["id"], "doc_id": doc,
                       "filename": doc, "source_location": r["source_locator"], "text": r["text"],
                       "position": r["order"], "content_type": "paragraph",
                       "detected_heading": next(iter(reversed(r["headings"])), ""), "v8_context": r}
                      for r in ordered]
            begin = time.perf_counter()
            mapped = rle.classify_blocks_rle(blocks, template)
            outcome = build_structured_document(template, blocks, mapped, title=doc)
            durations.append((time.perf_counter() - begin) * 1000)
            quality["documents"] += 1
            ledger = outcome["source_ledger"]
            if ledger["ok"] and outcome["all_blocks_accounted"]:
                quality["fully_accounted"] += 1
            else:
                quality["ledger_failures"][doc] = ledger
            known = {block["id"] for block in blocks}
            for source in outcome["sdi"]["blocks"]:
                if source["source_id"] not in known or source["provenance"].get("source_identity") != source["source_id"]:
                    quality["provenance_violations"] += 1
            for claim in outcome["sdi"].get("evidence", []):
                if str(claim.get("source_block_id")) not in known:
                    quality["evidence_warning_hits"] += 1
            html = BeautifulSoup(outcome["assembled_html"], "html.parser")
            placements = {tag["data-block-id"]: tag.get("data-section") for tag in html.find_all(attrs={"data-block-id": True})}
            for row in ordered:
                index = positions[row["id"]]
                decision = mapped["block_map"][row["id"]]
                backends[decision.get("classification_backend", "unreported")] += 1
                p = decision.get("v8_probabilities")
                probabilities[index] = p if p is not None else _rle_prob(decision)
                accepted[index] = decision["status"] == "assigned" and row["id"] not in outcome["unassigned_ids"]
                gold = _section_for_role(row["label"], section_profiles)
                if gold:
                    quality["projection_count"] += 1
                    quality["projection_correct"] += placements.get(row["id"]) == gold or (accepted[index] and
                        gold in decision["section_ids"] and outcome["block_destinations"].get(row["id"]) == "duplicate")
    n = quality["projection_count"]
    quality["role_to_template_projection_accuracy"] = quality["projection_correct"] / n if n else None
    quality["role_backend_counts"] = dict(backends)
    quality["base_role_backend_counts"] = dict(baseline_backends)
    if not lexical and not any("bge" in backend.casefold() for backend in baseline_backends):
        if any("fallback" in backend.casefold() for backend in baseline_backends):
            raise ValueError("The intended BGE comparison used only lexical fallback.")
        quality["backend_note"] = "Source structure resolved this batch without BGE-dependent decisions."
    quality["scope"] = "Review-packet paragraphs with original headings. Separate full-document scientific object fixtures remain required."
    return probabilities, accepted, quality, {"median_document_ms": median(durations), "p95_document_ms": float(np.quantile(durations, .95)),
                                              "rss_start_mib": rss_before, **memory}


def manual_scores(model, rows):
    times, batches = [], []
    with memory_sample() as peaks:
        for row in rows:
            start = time.perf_counter()
            batches.append(model.predict([row])[0])
            times.append((time.perf_counter() - start) * 1000)
    return np.asarray(batches), {"cold_load_ms": model.cold_ms, "median_passage_ms": median(times),
                                 "p95_passage_ms": float(np.quantile(times,.95)), **peaks}


def score_candidate(mode, rows, artifact, phase, policies):
    with memory_sample() as total:
        model = CpuRoles(artifact, mode.split("_")[1]) if mode.startswith(("student_", "integrated_")) else None
        if mode.startswith("student_"):
            logits, perf = manual_scores(model, rows)
            key = mode.split("_")[1]
            if phase == "development":
                policies[key] = select_policy(rows, logits)
            policy = policies[key]
            probabilities = softmax(logits, policy["temperature"])
            results = score_metrics(rows, probabilities, threshold=policy["threshold"], bootstrap=2000)
        else:
            p, accept, quality, perf = _runtime(rows, model, policies.get(mode.split("_")[1]), lexical=mode.endswith("lexical"))
            results = score_metrics(rows, p, acceptance=accept, bootstrap=2000)
            results["structure"] = quality
            if mode.startswith("baseline"):
                results["calibration_note"] = "ECE of a legacy policy score, not a fitted probability."
        results["performance"] = dict(perf, whole_stage_peak=dict(total))
        if model is not None:
            results["performance"]["onnx_bytes"] = model.contract["bytes"][mode.split("_")[1]]
    return results, policies


def compare(data_path, artifact, phase, policy_file=None, inference_only=False):
    policies = {} if phase == "development" else policy_file["policies"]
    reports = {}
    with TemporaryDirectory(prefix="structura-v8-cpu-") as directory:
        request, result = Path(directory) / "mode.json", Path(directory) / "result.json"
        for mode in (("student_fp32", "student_int8") if inference_only else MODES):
            write_json(request, {"data": str(data_path.resolve()), "artifact": str(artifact.resolve()),
                                 "phase": phase, "mode": mode, "policies": policies})
            subprocess.run([sys.executable, "-m", "scripts.v8_train.evaluate", "_score", str(request), str(result)],
                           cwd=ROOT, check=True)
            response = json.loads(result.read_text(encoding="utf-8"))
            reports[mode], policies = response["report"], response["policies"]
            print(f"{mode}: {reports[mode]['accuracy']:.3f} accuracy, {reports[mode]['macro_f1']:.3f} macro-F1",
                  flush=True)
    return policies, reports


def prefreeze(development_report, artifact, output):
    saved = json.loads(development_report.read_text(encoding="utf-8"))
    reports = saved["reports"]
    if saved["phase"] != "development" or not set(MODES) <= set(reports):
        raise ValueError("Freeze requires a full development comparison in the integrated workspace.")
    if saved["sources"] != sources_hash() or saved["artifact_sha256"] != file_digest(artifact / "CONTRACT.json"):
        raise ValueError("Production code or ONNX contract changed since development scoring.")
    challenger = reports["integrated_int8"]
    baselines = [reports["baseline_bge"], reports["baseline_lexical"]]
    if (challenger["accuracy"] <= max(item["accuracy"] for item in baselines) or
            challenger["macro_f1"] < max(item["macro_f1"] for item in baselines) or
            any(challenger["structure"][key] for key in ("provenance_violations", "evidence_warning_hits", "ledger_failures"))):
        raise ValueError("No INT8 integration gain with preserved integrity on development. Keep the existing engine.")
    if output.exists():
        raise FileExistsError("The candidate was already frozen. A changed configuration needs a new receipt and final protocol.")
    write_json(output, {"phase": "frozen_before_final", "candidate": "integrated_int8",
                        "development_sha256": saved["dataset_sha256"], "development_report_sha256": file_digest(development_report),
                        "artifact_sha256": saved["artifact_sha256"], "policies": saved["policies"], "sources": saved["sources"]})


def main():
    if sys.argv[1:2] == ["_score"]:
        payload = json.loads(Path(sys.argv[2]).read_text(encoding="utf-8"))
        report, policies = score_candidate(payload["mode"], load_rows(payload["data"]), Path(payload["artifact"]),
                                           payload["phase"], payload["policies"])
        write_json(Path(sys.argv[3]), {"report": report, "policies": policies})
        return
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=["development", "model-development", "freeze", "final"])
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--artifact", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--frozen", type=Path)
    parser.add_argument("--seal", type=Path)
    args = parser.parse_args()
    if args.phase == "freeze":
        prefreeze(args.data, args.artifact, args.out)
        return
    contract = json.loads((args.artifact / "CONTRACT.json").read_text(encoding="utf-8"))
    fingerprint = file_digest(args.artifact / "CONTRACT.json")
    data_hash = file_digest(args.data)
    frozen = None
    if args.phase == "final":
        if not args.frozen or not args.seal or args.out.exists():
            parser.error("Final scoring requires a pre-frozen artifact, sealed review receipt, and a new result path.")
        frozen = json.loads(args.frozen.read_text(encoding="utf-8"))
        seal = json.loads(args.seal.read_text(encoding="utf-8"))
        if (seal["sealed_sha256"] != data_hash or seal["audit_sha256"] != contract["audit_sha256"] or
                seal["train_sha256"] != contract["train_sha256"] or frozen["artifact_sha256"] != fingerprint or
                frozen["sources"] != sources_hash() or frozen["development_sha256"] != contract["development_sha256"]):
            raise ValueError("Candidate, source code or independently sealed test changed.")
        rows = load_rows(args.data)
        if len(rows) < 1000 or any(r["split"] != "test" or r["annotation"] != "adjudicated" for r in rows):
            raise ValueError("The final benchmark requires 1,000+ adjudicated passages.")
    else:
        rows = reviewed_development(args.data)
        if contract["development_sha256"] != data_hash:
            raise ValueError("Use the development population registered for this model.")
    policies, reports = compare(args.data, args.artifact, "final" if args.phase == "final" else "development",
                                frozen, inference_only=args.phase == "model-development")
    projection = reports.get("integrated_int8", {})
    result = {"phase": args.phase, "dataset_sha256": data_hash, "artifact_sha256": fingerprint, "policies": policies,
              "reports": reports, "sources": None if args.phase == "model-development" else sources_hash()}
    if args.phase == "final":
        result["numeric_gates"] = {key: projection[key] is not None and projection[key] >= value for key, value in GATES.items()}
        result["source_gates"] = {key: not projection["structure"][key]
                                  for key in ("ledger_failures", "provenance_violations", "evidence_warning_hits", "unsupported_placements")
                                  if key in projection["structure"]}
        result["source_gates"]["unsupported_placements"] = projection["unsupported_placements"] == 0
        result["production_memory_and_regression"] = "pending full deployment-host and scientific-object verification"
    write_json(args.out, result)


if __name__ == "__main__":
    main()
