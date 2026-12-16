"""Blinded document-level review, adjudication and a separately sealed test."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import csv
import json
from pathlib import Path

from .common import LABELS, QUALIFIERS, digest, file_digest, load_rows, write_json, write_rows

KEYS = ["id", "text_hash", "document_id", "discipline", "document_type", "source_url",
        "source_locator", "headings", "previous", "text", "next", "role", "secondary_roles", "qualifiers", "spans_json"]


def spreadsheet_text(value):
    return "'" + value if value.startswith(("=", "+", "-", "@", "\t", "\r")) else value


def packet(pool, output, target):
    rows = load_rows(pool)
    if not rows:
        raise ValueError("This review pool has no passages.")
    groups = defaultdict(list)
    for row in rows:
        groups[row["document_id"]].append(row)
    selected = []
    by_topic = defaultdict(list)
    for doc, document_rows in groups.items():
        by_topic[document_rows[0]["discipline"]].append(doc)
    for documents in by_topic.values():
        documents.sort(key=lambda value: digest(["review-v1", value]))
    # Interleave disciplines and complete document blocks. A target is a lower
    # bound when the available pool supports it, never a partial document cut.
    while len(selected) < target and any(by_topic.values()):
        for topic in sorted(by_topic):
            if len(selected) >= target:
                break
            if by_topic[topic]:
                selected.extend(sorted(groups[by_topic[topic].pop(0)], key=lambda row: row["order"]))
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=KEYS)
        writer.writeheader()
        for item in selected:
            row = {key: str(item.get(key, "")) for key in KEYS if key in item}
            row["headings"] = " > ".join(item["headings"])
            row["text_hash"] = digest(item["text"])
            writer.writerow({key: spreadsheet_text(value) for key, value in row.items()})
    write_json(output.with_suffix(".packet.json"), {"pool_sha256": file_digest(pool), "packet_sha256": file_digest(output),
        "ids": [row["id"] for row in selected], "documents": len({row["document_id"] for row in selected}),
        "split": selected[0]["split"], "labels_in_packet": False})
    print(f"Review packet: {len(selected)} passages from {len({r['document_id'] for r in selected})} documents")


def _list(raw):
    return sorted({x.strip() for x in raw.split("|") if x.strip()})


def _annotation(row, evidence):
    role = row["role"].strip()
    secondaries = _list(row.get("secondary_roles", ""))
    qualifiers = _list(row.get("qualifiers", ""))
    spans = json.loads(row.get("spans_json") or "[]")
    if role not in LABELS or not set(secondaries) <= set(LABELS) - {role} or not set(qualifiers) <= QUALIFIERS:
        raise ValueError(f"Invalid role or qualifier: {row['id']}")
    end = 0
    for span in spans:
        if not (set(span) == {"start", "end", "role"} and
                isinstance(span["start"], int) and isinstance(span["end"], int) and
                end <= span["start"] < span["end"] <= len(evidence["text"]) and span["role"] in LABELS):
            raise ValueError(f"Invalid or overlapping role span: {row['id']}")
        end = span["end"]
    return {"label": role, "secondary_roles": secondaries, "qualifiers": qualifiers, "role_spans": spans}


def _reviews(path, expected, allow_partial=False):
    result = {}
    with path.open(encoding="utf-8-sig", newline="") as stream:
        for row in csv.DictReader(stream):
            ident = row["id"]
            if ident not in expected or row["text_hash"] != digest(expected[ident]["text"]) or ident in result:
                raise ValueError(f"Wrong or duplicate anchor in {path.name}: {ident}")
            if not row["role"].strip() and allow_partial:
                continue
            result[ident] = _annotation(row, expected[ident])
    if not allow_partial and set(result) != set(expected):
        raise ValueError(f"Expected complete labels in {path.name}.")
    return result


def reconcile(pool, packet_manifest, a, b, out, reviewers, resolution=None):
    if len(reviewers) != (3 if resolution else 2) or len({name.strip().casefold() for name in reviewers}) != len(reviewers):
        raise ValueError("Each reviewer and adjudicator needs a distinct identifier.")
    if file_digest(a) == file_digest(b) and a.resolve() == b.resolve():
        raise ValueError("Supply two independently completed files.")
    packet_record = json.loads(packet_manifest.read_text(encoding="utf-8-sig"))
    if file_digest(pool) != packet_record["pool_sha256"]:
        raise ValueError("The review packet belongs to a different corpus snapshot.")
    pool_rows = {row["id"]: row for row in load_rows(pool)}
    candidates = {key: pool_rows[key] for key in packet_record["ids"]}
    first, second = _reviews(a, candidates), _reviews(b, candidates)
    misses = {key: item for key, item in candidates.items() if first[key] != second[key]}
    resolved = _reviews(resolution, misses) if resolution else {}
    if misses and not resolution:
        # The adjudicator can compare reviewers' entries locally by ID.
        write_rows(out.with_suffix(".conflicts.jsonl"), (
            dict(item, reviewer_a=first[key], reviewer_b=second[key], text_hash=digest(item["text"]))
            for key, item in misses.items()))
        raise SystemExit(f"Resolve {len(misses)} disagreements before sealing.")
    results = [dict(item, **(resolved.get(key, first[key]) | {"annotation": "adjudicated"}))
               for key, item in candidates.items()]
    n = len(results)
    agreements = sum(first[key]["label"] == second[key]["label"] for key in candidates)
    marginal_a = Counter(r["label"] for r in first.values())
    marginal_b = Counter(r["label"] for r in second.values())
    expected = sum(marginal_a[k] * marginal_b[k] for k in LABELS) / n**2
    write_rows(out, results)
    write_json(out.with_suffix(".review.json"), {
        "pool_sha256": file_digest(pool), "adjudicated_sha256": file_digest(out), "passages": n,
        "documents": len({row["document_id"] for row in results}), "reviewer_ids": reviewers,
        "review_inputs": [file_digest(a), file_digest(b)] + ([file_digest(resolution)] if resolution else []),
        "primary_agreement": agreements / n, "cohen_kappa": (agreements / n - expected) / (1 - expected) if expected < 1 else None,
        "adjudicated_disagreements": len(misses), "support": dict(Counter(row["label"] for row in results)),
        "split": packet_record["split"],
    })


def seal(reviewed, audit, out):
    summary = json.loads(reviewed.with_suffix(".review.json").read_text(encoding="utf-8"))
    gate = json.loads(audit.read_text(encoding="utf-8"))
    rows = load_rows(reviewed)
    if (summary["adjudicated_sha256"] != file_digest(reviewed) or summary["split"] != "test" or
            any(row["split"] != "test" or row["annotation"] != "adjudicated" for row in rows) or len(rows) < 1000):
        raise ValueError("Require at least 1,000 independently adjudicated test passages and verified metadata.")
    if gate.get("test_pool_sha256") != summary["pool_sha256"] or gate.get("confirmed_leaks") != 0:
        raise ValueError("Require a cleared semantic overlap audit for this exact test pool.")
    if out.exists():
        raise FileExistsError("The sealed evaluation receipt already exists. Use a fresh path for a fresh test.")
    write_json(out, {"sealed_sha256": file_digest(reviewed), "review_sha256": file_digest(reviewed.with_suffix(".review.json")),
                     "audit_sha256": file_digest(audit), "train_sha256": gate["train_sha256"],
                     "test_pool_sha256": gate["test_pool_sha256"], "passages": len(rows), "documents": summary["documents"]})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    pack = sub.add_parser("packet")
    pack.add_argument("pool", type=Path)
    pack.add_argument("output", type=Path)
    pack.add_argument("--target", type=int, default=1500)
    resolve = sub.add_parser("reconcile")
    for name in ("pool", "packet_manifest", "first", "second", "output"):
        resolve.add_argument(name, type=Path)
    resolve.add_argument("--reviewers", nargs="+", required=True)
    resolve.add_argument("--resolution", type=Path)
    sealed = sub.add_parser("seal")
    for name in ("reviewed", "audit", "output"):
        sealed.add_argument(name, type=Path)
    args = parser.parse_args()
    if args.command == "packet":
        packet(args.pool, args.output, args.target)
    elif args.command == "reconcile":
        reconcile(args.pool, args.packet_manifest, args.first, args.second, args.output, args.reviewers, args.resolution)
    else:
        seal(args.reviewed, args.audit, args.output)


if __name__ == "__main__":
    main()
