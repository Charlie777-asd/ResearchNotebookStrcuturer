"""Targeted regression tests for SDI evidence, Ask grounding and source integrity."""

import os
import sys
import unittest
from pathlib import Path

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

from structuring_engine import extract_source_blocks, assemble_structured_document  # noqa: E402
from templates_library import get_template  # noqa: E402
from research_engine.assistant.ask_engine import answer_question  # noqa: E402
from research_engine.intelligence.evidence_index import (  # noqa: E402
    build_evidence_index,
    lookup_evidence,
)
from research_engine.intelligence.section_classifier import classify_blocks_rle  # noqa: E402
from research_engine.retrieval.context_retriever import indexable_chunks_from_editor  # noqa: E402

FIXTURES = Path(BASE_DIR) / "tests" / "fixtures"


def _blocks(name: str) -> list[dict]:
    text = (FIXTURES / f"{name}.txt").read_text(encoding="utf-8")
    return extract_source_blocks(raw_text=text)


def _ask(question: str, blocks: list[dict]) -> dict:
    return answer_question(question, blocks=blocks, context_scope="source_documents", use_qwen=False)


class EvidenceIndexTests(unittest.TestCase):
    def test_cybersecurity_evidence_values_units_and_provenance(self):
        blocks = _blocks("cybersecurity_manuscript")
        evidence = build_evidence_index(blocks)
        by_key = {(r["metric"], r["value"]): r for r in evidence}

        self.assertEqual(by_key[("accuracy", 97.2)]["unit"], "%")
        self.assertEqual(by_key[("f1", 0.963)]["unit"], "")
        self.assertEqual(by_key[("latency", 7.4)]["unit"], "ms")
        self.assertEqual(by_key[("fpr", 3.9)]["unit"], "%")
        self.assertEqual(by_key[("memory", 148.0)]["unit"], "MB")
        self.assertEqual(by_key[("disk_storage", 12.6)]["unit"], "MB")
        self.assertEqual(by_key[("cleaned_flows", 2136400.0)]["kind"], "dataset_count")
        self.assertEqual(by_key[("final_attributes", 32.0)]["value"], 32.0)
        self.assertEqual(by_key[("epochs", 46.0)]["status"], "final")
        self.assertEqual(by_key[("batch_size", 64.0)]["value"], 64.0)
        self.assertEqual(by_key[("learning_rate", 0.0003)]["value"], 0.0003)

        absolute = next(r for r in evidence if r["metric"] == "absolute_fpr_reduction")
        relative = next(r for r in evidence if r["metric"] == "relative_fpr_reduction")
        self.assertEqual(absolute["unit"], "percentage points")
        self.assertEqual(absolute["change_type"], "absolute")
        self.assertEqual(relative["unit"], "%")
        self.assertEqual(relative["change_type"], "relative")

        # Native table evidence carries row, column, model and source block.
        table = next(
            r for r in evidence
            if r["metric"] == "fpr" and r["table_row"] is not None and r["model"] == "Random Forest"
        )
        self.assertEqual(table["model"], "Random Forest")
        self.assertEqual(table["table_row"], 2)
        self.assertEqual(table["table_col"], 3)
        self.assertTrue(table["source_block_id"])

    def test_heldout_evidence_generalizes(self):
        blocks = _blocks("heldout_scientific_manuscript")
        evidence = build_evidence_index(blocks)
        by_metric = {r["metric"]: r for r in evidence}
        self.assertEqual(by_metric["sensitivity"]["value"], 94.6)
        self.assertEqual(by_metric["specificity"]["value"], 91.2)
        self.assertEqual(by_metric["lod"]["value"], 0.42)
        self.assertEqual(by_metric["lod"]["unit"], "mg/L")
        cleaned = [r for r in evidence if r["metric"] == "cleaned_samples"]
        self.assertEqual([r["value"] for r in cleaned], [1280.0])
        self.assertNotIn(260.0, [r["value"] for r in cleaned])

    def test_evidence_rebuilds_from_edited_editor_table(self):
        html = (
            '<h2>Results</h2>'
            '<table data-block-id="T1"><thead><tr><th>Model</th><th>FPR (%)</th></tr></thead>'
            '<tbody><tr><td>Random Forest</td><td>3.9</td></tr></tbody></table>'
        )
        chunks = indexable_chunks_from_editor(html)
        evidence = build_evidence_index(chunks)
        match = lookup_evidence("What is the Random Forest FPR?", evidence)
        self.assertEqual(match[0]["value"], 3.9)

        edited = html.replace("<td>3.9</td>", "<td>2.7</td>")
        edited_chunks = indexable_chunks_from_editor(edited)
        edited_evidence = build_evidence_index(edited_chunks)
        edited_match = lookup_evidence("What is the Random Forest FPR?", edited_evidence)
        self.assertEqual(edited_match[0]["value"], 2.7)


class AskRegressionTests(unittest.TestCase):
    def test_all_cybersecurity_questions(self):
        blocks = _blocks("cybersecurity_manuscript")
        cases = [
            ("What is the final accuracy?", ["97.2%"]),
            ("What is the final macro F1?", ["0.963"]),
            ("What is the final latency?", ["7.4 ms"]),
            ("Which model has the lowest latency?", ["2.1 ms", "Signature-based"]),
            ("What is the Random Forest false positive rate?", ["3.9%"]),
            ("How many cleaned network flows remained?", ["2,136,400"]),
            ("How many final attributes were used?", ["32"]),
            ("How many final epochs?", ["46"]),
            ("What learning rate and batch size were used?", ["0.0003", "64"]),
            ("What memory and disk size does the model require?", ["148 MB", "12.6 MB"]),
            ("What was the absolute FPR reduction?", ["4.6 percentage points"]),
            ("What was the relative FPR reduction?", ["71.9%"]),
        ]
        for question, expected in cases:
            with self.subTest(question=question):
                result = _ask(question, blocks)
                self.assertTrue(result["found"], result["answer"])
                for token in expected:
                    self.assertIn(token, result["answer"])

        negative = _ask("Was zero-day attack detection evaluated?", blocks)
        self.assertFalse(negative["found"])
        self.assertIn("No supporting experimental evidence", negative["answer"])

    def test_heldout_questions_and_negative_evidence(self):
        blocks = _blocks("heldout_scientific_manuscript")
        cases = [
            ("What sensitivity did the finalized sensor achieve?", ["94.6%"]),
            ("What is the specificity?", ["91.2%"]),
            ("What is the limit of detection?", ["0.42 mg/L"]),
            ("How many cleaned samples remained?", ["1,280"]),
            ("What is the unit cost of the electrochemical sensor?", ["38 USD"]),
        ]
        for question, expected in cases:
            with self.subTest(question=question):
                result = _ask(question, blocks)
                self.assertTrue(result["found"], result["answer"])
                for token in expected:
                    self.assertIn(token, result["answer"])
        cost = _ask("What is the unit cost of the electrochemical sensor?", blocks)
        self.assertNotIn("1,450", cost["answer"])

        negative = _ask("Was winter deployment evaluated?", blocks)
        self.assertFalse(negative["found"])
        self.assertIn("No supporting experimental evidence", negative["answer"])


class ClassificationAndIntegrityTests(unittest.TestCase):
    def test_cybersecurity_roles_relationships_and_destinations(self):
        blocks = _blocks("cybersecurity_manuscript")
        template = get_template("ieee")
        result = classify_blocks_rle(blocks, template)
        self.assertTrue(result["all_blocks_accounted"])

        expected = {
            "B2": "abstract",
            "B3": "keywords",
            "B4": "introduction",
            "B5": "related_work",
            "B6": "methodology",
            "B12": "experimental_setup",
            "B13": "results",
            "B14": "results",
            "B17": "discussion",
            "B18": "conclusion",
            "B19": "references",
        }
        for bid, section in expected.items():
            with self.subTest(block=bid):
                self.assertIn(section, result["block_map"][bid]["section_ids"])

        # Equation stays with its definition; table stays with its introduction.
        self.assertIn("B10", blocks[8]["sdi"]["relationships"]["related_block_ids"])
        self.assertIn("B13", blocks[13]["sdi"]["relationships"]["related_block_ids"])

        assembled = assemble_structured_document(template, blocks, result, title="cyber")
        self.assertTrue(assembled["all_blocks_accounted"])
        self.assertEqual(set(assembled["block_destinations"]), {b["id"] for b in blocks})
        self.assertEqual(assembled["block_destinations"]["B20"], "review")
        review_texts = [item["text"] for item in assembled["sdi"]["review"]["items"]]
        self.assertTrue(any("Personal reminder" in text for text in review_texts))

    def test_duplicate_and_personal_note_are_explicitly_recorded(self):
        note = "Personal reminder: book the lab projector for Thursday and buy coffee."
        duplicate = "The final model achieved 97.2% accuracy on the held-out test set."
        blocks = extract_source_blocks(
            raw_text="\n\n".join([duplicate, duplicate, note])
        )
        template = get_template("ieee")
        result = classify_blocks_rle(blocks, template)
        assembled = assemble_structured_document(template, blocks, result, title="integrity")

        self.assertTrue(assembled["all_blocks_accounted"])
        destinations = assembled["block_destinations"]
        self.assertEqual(len(destinations), len(blocks))
        self.assertEqual(list(destinations.values()).count("duplicate"), 1)
        self.assertEqual(destinations[blocks[-1]["id"]], "review")
        self.assertIn(blocks[-1]["id"], assembled["unassigned_ids"])

    def test_role_boundaries_and_preliminary_vs_final_numeric_fidelity(self):
        cases = [
            ("B1", "The recorded traffic variables included vehicle speed and lane occupancy, while prediction error was quantified using MAE and RMSE.", "methodology"),
            ("B2", "These comparative findings suggest that recurrent gating captures rush-hour transitions better than static baselines, though linear regression remains faster to retrain.", "discussion"),
            ("B3", "However, evaluation was confined to urban arterial intersections; the system has not been deployed in live controllers, and no measured fuel or congestion benefits were observed.", "discussion"),
            ("B4", "Potential benefits include smoother corridor throughput if coupled with adaptive signal timing.", "discussion"),
            ("B5", "Future testing across regional freeway interchanges and integration with municipal signal controllers will be pursued.", "conclusion"),
        ]
        tpl = get_template("general")
        blocks = [{"id": bid, "text": txt, "filename": "traffic.txt", "page": 1, "content_type": "paragraph"} for bid, txt, _ in cases]
        blocks.append({"id": "B6", "text": "Reminder: book seminar room 204 and submit the travel receipt.", "filename": "traffic.txt", "page": 1, "content_type": "paragraph"})
        res = classify_blocks_rle(blocks, tpl)
        self.assertTrue(res["all_blocks_accounted"])
        for bid, _, expected in cases:
            with self.subTest(block=bid):
                self.assertIn(expected, res["block_map"][bid]["section_ids"])
        self.assertEqual(res["block_map"]["B6"]["status"], "unassigned")
        self.assertIn("B6", res["unassigned_ids"])

        # Preliminary 91.8% / 40 epochs vs final 93.4% / 50 epochs remain distinct.
        num_blocks = extract_source_blocks(
            raw_text=(
                "The preliminary LSTM model reached 91.8% accuracy at 40 epochs. "
                "After tuning, the final LSTM model achieved 93.4% accuracy at 50 epochs.\n\n"
                "| Model | Accuracy (%) | Epochs |\n"
                "| Preliminary LSTM | 91.8 | 40 |\n"
                "| Final LSTM | 93.4 | 50 |"
            )
        )
        p_acc = _ask("What was the preliminary accuracy?", num_blocks)
        f_acc = _ask("What was the final accuracy?", num_blocks)
        p_ep = _ask("How many preliminary epochs were used?", num_blocks)
        f_ep = _ask("How many final epochs were used?", num_blocks)
        self.assertIn("91.8", p_acc["answer"])
        self.assertIn("93.4", f_acc["answer"])
        self.assertIn("40", p_ep["answer"])
        self.assertIn("50", f_ep["answer"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
