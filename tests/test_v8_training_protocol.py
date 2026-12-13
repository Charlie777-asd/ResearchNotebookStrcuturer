"""V8 protocol tests use local filesystem fixtures and avoid network/W&B."""
from copy import deepcopy
import csv
import gzip
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np

from scripts.v8_train.common import LABELS, digest, encode_context, file_digest, load_rows, write_json, write_rows
from scripts.v8_train.corpus import parse_article, prepare
from scripts.v8_train.metrics import evaluate, select_policy
from scripts.v8_train.overlap import candidate, clear, save_review
from scripts.v8_train.review import packet, reconcile
from scripts.v8_train.student import aggregate

XML = '''<article article-type="research-article" xml:lang="en"
 xmlns:xlink="http://www.w3.org/1999/xlink">
 <front><article-meta>
 <article-id pub-id-type="pmc">{ident}</article-id>
 <article-id pub-id-type="doi">{doi}</article-id>
 <title-group><article-title>{title}</article-title></title-group>
 <contrib-group><contrib contrib-type="author"><name><surname>Example</surname><given-names>Author</given-names></name></contrib></contrib-group>
 <permissions><license xlink:href="{license}"/></permissions>
 </article-meta></front>
 <body><sec><title>Results</title><p>{passage}</p>
 <table-wrap><table><tr><td>Table content is excluded from prose preparation.</td></tr></table></table-wrap>
 </sec></body></article>'''
LICENSE = "https://creativecommons.org/licenses/by/4.0/"
TEXT = "The measured export delay was 13.25 seconds, and the revised setting did not affect the second observed outcome."


def row(i, role, split="dev"):
    return {"id": f"note-{i}", "document_id": f"document-{i // 2}", "family_id": f"family-{i // 2}",
            "order": i, "headings": ["Results"], "source_locator": f"body/{i}", "text": TEXT + str(i),
            "source_url": "https://pmc.ncbi.nlm.nih.gov/articles/PMC100/", "split": split,
            "discipline": "architecture", "document_type": "research-article", "label": role}


class FakeTokenizer:
    def encode(self, value, **kwargs):
        return [ord(c) for c in value]

    def num_special_tokens_to_add(self, pair=False):
        return 2

    def build_inputs_with_special_tokens(self, value):
        return [1, *value, 2]


class V8ProtocolTests(unittest.TestCase):
    def test_overlap_groups_family_pairs_and_requires_independent_disposition(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            a, b = row(1, None, "dev"), row(2, None, "train")
            matches = (candidate("dev", dict(a, id=f"target-{i}"), "train", b, "semantic", .92)
                       for i in range(20001))
            result = save_review(root, matches)
            self.assertEqual(result["semantic_hits"], 20001)
            self.assertEqual(result["family_pairs"], 1)
            self.assertEqual(len(load_rows(root / "candidates.jsonl")), 20001)
            state = root / "OVERLAP-SCAN.json"
            write_json(state, {"identity": {"protocol": "grouped-2"}, "complete": False, **result})
            receipt = root / "CLEARED.json"
            with self.assertRaises(ValueError):
                clear(root, None, "independent-r1", receipt)
            write_json(state, {"identity": {"protocol": "grouped-2"}, "complete": True, **result})
            review = root / "candidate-review.csv"
            with review.open(encoding="utf-8-sig", newline="") as handle:
                item = next(csv.DictReader(handle))
            for disposition in ("duplicate", "distinct"):
                item["disposition"] = disposition
                with review.open("w", encoding="utf-8-sig", newline="") as handle:
                    writer = csv.DictWriter(handle, item.keys())
                    writer.writeheader()
                    writer.writerow(item)
                if disposition == "duplicate":
                    with self.assertRaises(SystemExit):
                        clear(root, review, "independent-r1", receipt)
                    self.assertFalse(receipt.exists())
                else:
                    clear(root, review, "independent-r1", receipt)
                    self.assertEqual(json.loads(receipt.read_text(encoding="utf-8"))["reviewed_candidates"], 1)

    def test_license_rejects_unverified_restrictive_and_entity_payloads(self):
        fields = dict(ident="PMC123", doi="10.10/example", title="Role study title with distinct subject", passage=TEXT)
        valid = XML.format(**fields, license=LICENSE).encode()
        self.assertEqual(parse_article(valid)[1]["license_url"], LICENSE)
        for rejected in ("", LICENSE.replace("/by/", "/by-nc/"), "https://example.org/creativecommons.org/licenses/by/4.0/",
                         "https://creativecommons.org/licenses/by-nd/4.0/"):
            with self.subTest(license=rejected), self.assertRaises(ValueError):
                parse_article(XML.format(**fields, license=rejected).encode())
        with self.assertRaises(ValueError):
            parse_article(b'<!DOCTYPE article [<!ENTITY x SYSTEM "file:///tmp/x">]>' + valid)

    def test_prepare_keeps_aliases_in_one_family_and_withholds_gold_fields(self):
        with TemporaryDirectory() as tmp:
            source, prepared = Path(tmp) / "raw", Path(tmp) / "prepared"
            (source / "xml").mkdir(parents=True)
            docs = []
            for j in range(12):
                ident = f"PMC{100 + j}"
                doi = f"10.1234/{max(1,j)}"
                article = XML.format(ident=ident, doi=doi, title=f"Research topic on building note {j}",
                    passage=TEXT.replace("export delay", f"route target {j}").replace("13.25", str(j + .25)), license=LICENSE).encode()
                relpath = "xml/" + ident + ".xml.gz"
                (source / relpath).write_bytes(gzip.compress(article))
                _, fields = parse_article(article)
                docs.append(dict(fields, id=ident, source_url=f"https://pmc.ncbi.nlm.nih.gov/articles/{ident}/",
                                 file=relpath, raw_sha256=digest(article), discipline_query="architecture"))
            write_rows(source / "catalog.jsonl", docs)
            prepare(source, prepared)
            index = {doc["id"]: doc for doc in load_rows(prepared / "source-documents.jsonl")}
            self.assertEqual(index["PMC100"]["family_id"], index["PMC101"]["family_id"])
            self.assertEqual(index["PMC100"]["split"], index["PMC101"]["split"])
            tests = load_rows(prepared / "test.pool.jsonl")
            self.assertTrue(tests)
            self.assertTrue(all(row["label"] is None for row in tests))
            self.assertTrue(all("Table content" not in row["text"] for row in tests))

    def test_review_receipt_attests_two_files_and_computes_agreement(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            pool, review_file = root / "dev.pool.jsonl", root / "blind.csv"
            write_rows(pool, [row(i, None) for i in range(4)])
            packet(pool, review_file, 4)
            with review_file.open(encoding="utf-8-sig", newline="") as stream:
                entries = list(csv.DictReader(stream))
            for i, item in enumerate(entries):
                item["role"] = LABELS[i]
            for path in [root / "a.csv", root / "b.csv"]:
                with path.open("w", encoding="utf-8-sig", newline="") as stream:
                    writer = csv.DictWriter(stream, entries[0])
                    writer.writeheader()
                    writer.writerows(entries)
            out = root / "dev.adjudicated.jsonl"
            reconcile(pool, review_file.with_suffix(".packet.json"), root / "a.csv", root / "b.csv", out, ["reviewer-a", "reviewer-b"])
            receipts = json.loads(out.with_suffix(".review.json").read_text())
            self.assertEqual(receipts["primary_agreement"], 1)
            self.assertEqual(receipts["cohen_kappa"], 1)
            self.assertEqual(receipts["adjudicated_sha256"], file_digest(out))
            with self.assertRaises(ValueError):
                reconcile(pool, review_file.with_suffix(".packet.json"), root / "a.csv", root / "b.csv", out, ["a", "A"])

    def test_context_preserves_every_target_token_at_both_window_sizes(self):
        for size in [256, 512]:
            context = {"text": "¤" * 1300, "previous": "p" * 3000, "next": "n" * 3000, "headings": ["Results"]}
            windows = encode_context(FakeTokenizer(), context, size)
            self.assertTrue(all(len(item["input_ids"]) <= size for item in windows))
            self.assertEqual(sum(item["input_ids"].count(ord("¤")) for item in windows), 1300)
            self.assertEqual(encode_context(FakeTokenizer(), deepcopy(context), size), windows)

    def test_metrics_do_not_drop_uncertain_content_or_count_it_as_placed(self):
        gold = [row(i, role) for i, role in enumerate(LABELS * 15)]
        logits = np.stack([np.eye(len(LABELS))[LABELS.index(x["label"])] * 6 for x in gold])
        policy = select_policy(gold, logits)
        from scripts.v8_train.metrics import softmax
        final = evaluate(gold, softmax(logits, policy["temperature"]), threshold=policy["threshold"], bootstrap=30)
        self.assertEqual(final["accuracy"], 1)
        self.assertEqual(final["classifiable_coverage"], 1)
        self.assertLess(final["accepted"], len(gold))
        self.assertEqual(final["family_bootstrap_95"]["accuracy"], [1., 1.])
        pooled = aggregate([[1., 3.], [2., 4.], [3., 7.]], np.array([0, 1, 0]), 2)
        np.testing.assert_equal(pooled, [[2., 5.], [2., 4.]])


if __name__ == "__main__":
    unittest.main()
