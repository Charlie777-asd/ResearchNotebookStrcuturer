"""Evaluate fixed, original academic passages via native classification and assembly."""
import argparse
from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path
import sys
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))



def metrics(rows):
    confusion = defaultdict(Counter)
    for row in rows:
        confusion[row["expected"]][row["predicted"]] += 1
    roles = sorted(set(confusion) | {row["predicted"] for row in rows})
    per_role = {}
    for role in roles:
        true = sum(confusion[role].values())
        predicted = sum(counts[role] for counts in confusion.values())
        correct = confusion[role][role]
        per_role[role] = {
            "support": true,
            "precision": correct / predicted if predicted else 0,
            "recall": correct / true if true else 0,
            "f1": 2 * correct / (true + predicted) if true + predicted else 0,
        }
    accepted = [row for row in rows if row["accepted"]]
    scores = [(r["score"], r["expected"] == r["predicted"]) for r in accepted]
    bins = [[(s, c) for s, c in scores if min(4, int(s * 5)) == i] for i in range(5)]
    ece = sum(abs(sum(s - c for s, c in b)) for b in bins) / len(scores) if scores else None
    return {
        "count": len(rows),
        "accuracy": sum(r["expected"] == r["predicted"] for r in rows) / len(rows),
        "macro_f1": sum(per_role[role]["f1"] for role in roles if per_role[role]["support"]) / len({r["expected"] for r in rows}),
        "automatic_coverage": len(accepted) / len(rows),
        "abstention_rate": 1 - len(accepted) / len(rows),
        "accepted_accuracy": sum(c for _, c in scores) / len(scores) if scores else None,
        "accepted_ece_policy_score": ece,
        "per_role": per_role,
        "confusion": {role: dict(+counts) for role, counts in confusion.items()},
    }


def main():
    from bs4 import BeautifulSoup
    from native_classifier import classify_source_blocks_native
    from research_engine.structuring.document_builder import build_structured_document
    from templates_library import get_template

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--without-bge", action="store_true", help="Compare the same policy with its lexical fallback.")
    args = parser.parse_args()
    fixture = ROOT / "tests/fixtures/academic_holdout.json"
    corpus = json.loads(fixture.read_text(encoding="utf-8-sig"))
    rows, documents = [], []
    template = get_template("ieee")
    for doc in corpus["documents"]:
        blocks = []
        for i, (expected, content, *detail) in enumerate(doc["items"]):
            detail = detail[0] if detail else ""
            native = detail in {"equation", "reference"}
            blocks.append({"id": f'{doc["id"]}-{i}', "text": content, "filename": doc["id"], "page": 1,
                           "position": i, "content_type": detail if native else "paragraph",
                           "detected_heading": "" if native else detail})
        if args.without_bge:
            with patch("research_engine.intelligence.semantic_service.SEMANTIC_SERVICE.is_available", return_value=False):
                mapping = classify_source_blocks_native(blocks, template)
        else:
            mapping = classify_source_blocks_native(blocks, template)
        result = build_structured_document(template, blocks, mapping, title=doc["id"])
        by_id = {b["source_id"]: b for b in mapping["sdi"]["blocks"]}
        for block, (expected, *_rest) in zip(blocks, doc["items"]):
            record = by_id[block["id"]]
            role = record["academic_role"]
            assigned = record["status"] == "assigned"
            if not assigned and role not in {"non_academic", "unspecified"}:
                role = "unspecified"
            rows.append({"id": block["id"], "expected": expected, "predicted": role,
                         "accepted": assigned, "score": record["confidence"] / 100,
                         "discipline": doc["discipline"], "kind": doc["kind"]})
        expected_order = [section["id"] for section in template["sections"]]
        layout = BeautifulSoup(result["assembled_html"], "html.parser")
        output_order = [node["data-section-id"] for node in layout.select("h2[data-section-id]")
                        if node["data-section-id"] in expected_order]
        documents.append({"id": doc["id"], "ledger": result["source_ledger"],
                          "ordered_sections": list(result["assignments"]) == expected_order,
                          "html_order_matches_template": output_order == expected_order,
                          "review_count": len(result["unassigned_ids"])})
    report = {"lexical_only": args.without_bge, "sha256": hashlib.sha256(fixture.read_bytes()).hexdigest(), "overall": metrics(rows),
              "by_discipline": {k: metrics([r for r in rows if r["discipline"] == k]) for k in sorted({r["discipline"] for r in rows})},
              "by_kind": {k: metrics([r for r in rows if r["kind"] == k]) for k in sorted({r["kind"] for r in rows})},
              "documents": documents, "predictions": rows}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: val for k, val in report["overall"].items() if k not in {"per_role", "confusion"}}, indent=2))


if __name__ == "__main__":
    main()
