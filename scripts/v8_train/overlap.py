"""Cross-split semantic overlap screening and human adjudication."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import csv
import hashlib
from itertools import combinations
import json
from pathlib import Path

import numpy as np

from .common import REVISIONS, STUDENT, file_digest, load_rows, words, write_json, write_rows


def inputs(train, dev, test):
    paths = {"train": train, "dev": dev, "test": test}
    groups = {split: load_rows(path) for split, path in paths.items()}
    families = {}
    for split, rows in groups.items():
        if not rows or any(row["split"] != split for row in rows):
            raise ValueError(f"Missing or misrouted {split} corpus.")
        for row in rows:
            if families.setdefault(row["family_id"], split) != split:
                raise ValueError("A source family crosses split boundaries.")
    return groups, {f"{name}_pool_sha256" if name != "train" else "train_sha256": file_digest(path)
                    for name, path in paths.items()}


def lexical_candidates(groups):
    """Find exact or near-exact reused prose across splits, without model inference."""
    postings = defaultdict(list)
    owners, references = {}, []
    for split in ("train", "dev", "test"):
        for row in groups[split]:
            tokens = words(row["text"])
            signature = " ".join(tokens)
            if signature in owners and owners[signature] != split:
                raise ValueError("An exact normalized passage occurs across corpus splits.")
            owners[signature] = split
            if len(tokens) < 20:
                continue
            # Deterministic bottom hashes give a compact inverted index.
            # Ignore signatures occurring in >12 passages during triage so
            # generic references and boilerplate cannot generate giant cliques.
            shingles = frozenset(hashlib.blake2s(" ".join(tokens[i:i+5]).encode(), digest_size=8).digest()
                                 for i in range(len(tokens)-4))
            index = len(references)
            references.append((split, row))
            for score in sorted(shingles)[:12]:
                bucket = postings[score]
                if len(bucket) <= 12:
                    bucket.append(index)
    pair_counts = Counter()
    for bucket in postings.values():
        if 2 <= len(bucket) <= 12:
            for i, j in combinations(bucket, 2):
                if references[i][0] != references[j][0]:
                    pair_counts[i, j] += 1
    for (i, j), count in pair_counts.items():
        if count < 3:
            continue
        right, a = references[i]
        left, b = references[j]
        original = [words(item["text"]) for item in (a, b)]
        first, second = ({tuple(tokens[k:k+5]) for k in range(len(tokens)-4)} for tokens in original)
        resemblance = len(first & second) / min(len(first), len(second))
        if resemblance >= .65:
            yield candidate(left, b, right, a, "lexical", resemblance)


def candidate(left, a, right, b, signal, similarity):
    return {"pair": f"{a['id']}--{b['id']}", "left": a["id"], "right": b["id"],
            "left_family": a["family_id"], "right_family": b["family_id"],
            "left_text": a["text"], "right_text": b["text"], "left_url": a["source_url"], "right_url": b["source_url"],
            "score": round(float(similarity), 6), "signal": signal, "left_split": left, "right_split": right}


def save_review(out, matches):
    """Preserve every hit and issue one adjudication row per family pair."""
    counts = {}
    def records():
        for row in matches:
            key = f"{row['left_family']}--{row['right_family']}"
            group = counts.setdefault(key, {"family_pair": key, "left_family": row["left_family"],
                "right_family": row["right_family"], "left_url": row["left_url"], "right_url": row["right_url"],
                "left_split": row["left_split"], "right_split": row["right_split"],
                "semantic_hits": 0, "lexical_hits": 0, "max_semantic": 0., "max_lexical": 0.})
            signal = row["signal"]
            group[signal + "_hits"] += 1
            group["max_" + signal] = max(group["max_" + signal], row["score"])
            yield {**row, "family_pair": key}

    output = out / "candidates.jsonl"
    write_rows(output, records())
    order = sorted(counts.values(), key=lambda row: (-row["max_lexical"], -row["max_semantic"], row["family_pair"]))
    with (out / "candidate-review.csv").open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, ["family_pair", "left_family", "right_family", "left_url", "right_url",
            "left_split", "right_split", "semantic_hits", "lexical_hits", "max_semantic", "max_lexical", "disposition"])
        writer.writeheader()
        writer.writerows(order)
    return {"family_pairs": len(order), "semantic_hits": sum(x["semantic_hits"] for x in order),
            "lexical_hits": sum(x["lexical_hits"] for x in order), "candidates_sha256": file_digest(output)}


def lexical_scan(train, dev, test, out):
    groups, identity = inputs(train, dev, test)
    out.mkdir(parents=True, exist_ok=True)
    result = save_review(out, lexical_candidates(groups))
    report = {"identity": identity, "complete": False, "lexical_screen_complete": True, **result,
              "passages": {k: len(v) for k, v in groups.items()}}
    write_json(out / "OVERLAP-SCAN.json", report)
    print(json.dumps(report, indent=2), flush=True)


def load_vectors(groups, cache, upstream, revision):
    prior = json.loads((cache / "OVERLAP-SCAN.json").read_text(encoding="utf-8"))
    identity = prior["identity"]
    if (any(identity.get(key) != value for key, value in upstream.items())
            or identity.get("model") != STUDENT or identity.get("revision") != revision
            or not identity.get("transform", "").startswith("unlabelled target-only frozen mean pooling")):
        raise ValueError("Cached vectors do not match the pinned encoder and prepared corpus hashes.")
    arrays = {}
    for split, rows in groups.items():
        path = cache / f"{split}.vectors.npy"
        data = np.load(path, mmap_mode="r", allow_pickle=False)
        if data.shape != (len(rows), 384) or data.dtype != np.float32 or not np.isfinite(data).all():
            raise ValueError(f"Invalid {split} embedding matrix.")
        arrays[split] = data
    return arrays


def embed(groups, out, upstream, revision):
    import torch
    from transformers import AutoModel, AutoTokenizer

    if not torch.cuda.is_available():
        raise RuntimeError("Fresh MiniLM overlap embeddings require a CUDA runtime.")
    receipt = out / "OVERLAP-SCAN.json"
    identity = {**upstream, "model": STUDENT, "revision": revision,
                "transform": "unlabelled target-only frozen mean pooling with corpus centering"}
    if receipt.exists():
        previous = json.loads(receipt.read_text(encoding="utf-8"))["identity"]
        if any(identity.get(key) != previous.get(key) for key in identity):
            raise ValueError("Existing embedding checkpoint is for a different corpus or encoder.")
    write_json(receipt, {"identity": identity, "complete": False})
    missing = [split for split in groups if not (out / f"{split}.vectors.npy").exists()]
    if missing:
        tokenizer = AutoTokenizer.from_pretrained(STUDENT, revision=revision, trust_remote_code=False)
        model = AutoModel.from_pretrained(STUDENT, revision=revision, trust_remote_code=False).eval().to("cuda")
        for split in missing:
            rows = groups[split]
            embeddings = []
            for start in range(0, len(rows), 24):
                batch = tokenizer([r["text"] for r in rows[start:start+24]], truncation=True,
                                  max_length=512, padding=True, return_tensors="pt").to("cuda")
                with torch.inference_mode():
                    hidden = model(**batch).last_hidden_state.float()
                    mask = batch["attention_mask"].unsqueeze(-1)
                    vectors = (hidden * mask).sum(dim=1) / mask.sum(dim=1).clamp_min(1)
                embeddings.append(vectors.cpu().numpy())
            path = out / f"{split}.vectors.npy"
            with path.with_suffix(".tmp").open("wb") as stream:
                np.save(stream, np.concatenate(embeddings), allow_pickle=False)
            path.with_suffix(".tmp").replace(path)
            print(f"Overlap embeddings: {split} {len(rows)} passages", flush=True)
    return load_vectors(groups, out, upstream, revision)


def semantic_scan(train, dev, test, out, revision, threshold, cache=None):
    import torch
    from itertools import chain

    groups, upstream = inputs(train, dev, test)
    if revision != REVISIONS[STUDENT]:
        raise ValueError("Use the registered MiniLM revision for frozen semantic screening.")
    out.mkdir(parents=True, exist_ok=True)
    arrays = load_vectors(groups, cache, upstream, revision) if cache else embed(groups, out, upstream, revision)
    device = "cuda" if torch.cuda.is_available() else "cpu"
    tensors = {name: torch.from_numpy(np.array(values)).to(device) for name, values in arrays.items()}
    mean = sum(x.sum(0) for x in tensors.values()) / sum(len(s) for s in tensors.values())
    projected = {key: torch.nn.functional.normalize(value - mean, dim=1) for key, value in tensors.items()}
    counts = {}
    def semantic_hits():
        for left, right in (("dev", "train"), ("test", "train"), ("test", "dev")):
            print(f"Screening {left} against {right}", flush=True)
            total = 0
            for start in range(0, len(projected[left]), 128):
                cos = projected[left][start:start+128] @ projected[right].T
                indexes = torch.nonzero(cos >= threshold, as_tuple=True)
                values = cos[indexes].cpu().tolist()
                for i, j, similarity in zip(indexes[0].cpu().tolist(), indexes[1].cpu().tolist(), values):
                    total += 1
                    yield candidate(left, groups[left][start+i], right, groups[right][j], "semantic", similarity)
            counts[f"{left}:{right}"] = total

    result = save_review(out, chain(semantic_hits(), lexical_candidates(groups)))
    identity = {**upstream, "model": STUDENT, "revision": revision, "threshold": threshold,
                "transform": "unlabelled target-only frozen mean pooling with corpus centering",
                "review_unit": "document_family_pair", "protocol": "grouped-2"}
    write_json(out / "OVERLAP-SCAN.json", {"identity": identity, "complete": True,
        "counts_by_split_pair": counts, **result})
    print(json.dumps(result, indent=2), flush=True)


def clear(folder, review, reviewer, output):
    scan = json.loads((folder / "OVERLAP-SCAN.json").read_text(encoding="utf-8"))
    matches = folder / "candidates.jsonl"
    if not scan.get("complete") or scan["candidates_sha256"] != file_digest(matches):
        raise ValueError("Semantic scan is incomplete or no longer matches the candidate list.")
    with matches.open(encoding="utf-8") as stream:
        expected = {json.loads(line)["family_pair"] for line in stream if line.strip()}
    decisions = {}
    if not reviewer.strip():
        raise ValueError("Reviewer attribution is required.")
    if review:
        with review.open(encoding="utf-8-sig", newline="") as stream:
            for row in csv.DictReader(stream):
                group = row["family_pair"]
                if group in decisions or row["disposition"] not in {"distinct", "duplicate"}:
                    raise ValueError("Each family pair requires one distinct or duplicate decision covering all listed passages.")
                decisions[group] = row["disposition"]
    if expected != set(decisions):
        raise ValueError("Every family pair needs adjudication before this run is cleared.")
    leaks = sum(value == "duplicate" for value in decisions.values())
    if leaks:
        write_json(output.with_name("OVERLAP-REJECTIONS.json"), {"confirmed_leaks": leaks,
            "duplicate_family_pairs": sorted(k for k,v in decisions.items() if v == "duplicate"),
            "semantic_scan_sha256": file_digest(folder / "OVERLAP-SCAN.json")})
        raise SystemExit("Confirmed cross-split duplicates require regrouping before use.")
    write_json(output, {**scan["identity"], "semantic_scan_sha256": file_digest(folder / "OVERLAP-SCAN.json"),
        "review_sha256": file_digest(review) if review else None, "reviewer_id": reviewer,
        "reviewed_candidates": len(decisions), "confirmed_leaks": 0})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    scan = sub.add_parser("scan")
    lex = sub.add_parser("lexical")
    for cli in (scan, lex):
        for flag in ("train", "dev", "test", "out"):
            cli.add_argument("--" + flag, required=True, type=Path)
    scan.add_argument("--vectors-from", type=Path)
    scan.add_argument("--revision", required=True)
    scan.add_argument("--threshold", type=float, default=.90)
    finish = sub.add_parser("clear")
    finish.add_argument("--folder", required=True, type=Path)
    finish.add_argument("--review", type=Path)
    finish.add_argument("--reviewer", required=True)
    finish.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    if args.command == "scan":
        if not .85 <= args.threshold <= .90:
            parser.error("Use the registered .90 threshold or a stricter-review .85–.90 screen.")
        semantic_scan(args.train, args.dev, args.test, args.out, args.revision, args.threshold, args.vectors_from)
    elif args.command == "lexical":
        lexical_scan(args.train, args.dev, args.test, args.out)
    else:
        clear(args.folder, args.review, args.reviewer, args.output)


if __name__ == "__main__":
    main()
