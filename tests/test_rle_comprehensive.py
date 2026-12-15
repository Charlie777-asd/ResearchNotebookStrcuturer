"""
tests/test_rle_comprehensive.py — Comprehensive Verification Suite for Research Language Engine (RLE).
Covers Extraction (PDF/DOCX/TXT/tables/scanned-PDF fallback), Classification Precision/Recall across
all 10 samples + edge cases (non-research text, inconsistent citations, missing sections, long document),
Hybrid Retrieval + Chunking, Validators, Ask Mode, Plan Mode, Agent Coming Soon, and ModelManager invariants.
"""

import io
import re
from bs4 import BeautifulSoup
import os
import sys
import unittest
from unittest.mock import patch

import fitz
from docx import Document as DocxDocument

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

from samples_library import SAMPLES, get_sample  # noqa: E402
from templates_library import get_template  # noqa: E402
from structuring_engine import extract_source_blocks, assemble_structured_document  # noqa: E402
from research_engine.extraction import extract_pdf, extract_docx, extract_text_format  # noqa: E402
from research_engine.intelligence.section_classifier import classify_blocks_rle, preview_manuscript_sections  # noqa: E402
from research_engine.intelligence.model_interface import MODEL_MANAGER  # noqa: E402
from research_engine.retrieval.chunk_manager import build_source_blocks  # noqa: E402
from research_engine.retrieval.context_retriever import HybridContextRetriever  # noqa: E402
from research_engine.validation.validators import validate_document  # noqa: E402
from research_engine.assistant import (  # noqa: E402
    answer_question,
    generate_improvement_plan,
    COMING_SOON_AGENT_SPEC,
    EXTERNAL_WORKSPACES,
)


class ComprehensiveRLETests(unittest.TestCase):
    def test_01_extraction_pdf_tables_docx_html_and_scanned_fallback(self):
        # Digital PDF with heading & body
        pdf = fitz.open()
        p = pdf.new_page()
        p.insert_text(fitz.Point(72, 72), "Abstract", fontsize=14)
        p.insert_text(fitz.Point(72, 100), "Precision reached 92.8% across 10 trials.", fontsize=11)
        ext_p = extract_pdf(pdf.tobytes(), "digital.pdf")
        pdf.close()
        self.assertTrue(ext_p["ok"])
        self.assertIn("92.8%", ext_p["text"])

        # Scanned/image-only blank PDF triggers clear non-crashing error/warning
        spdf = fitz.open()
        spdf.new_page()  # No text layer
        ext_scan = extract_pdf(spdf.tobytes(), "scanned_empty.pdf")
        spdf.close()
        self.assertFalse(ext_scan["ok"])
        self.assertIn("No extractable text layer", ext_scan["error"])

        # DOCX with Heading + table order preservation
        doc = DocxDocument()
        doc.add_heading("Results", level=1)
        doc.add_paragraph("Observed gain of 18%.")
        tbl = doc.add_table(rows=2, cols=2)
        tbl.cell(0, 0).text = "Model"
        tbl.cell(0, 1).text = "Accuracy"
        tbl.cell(1, 0).text = "RLE"
        tbl.cell(1, 1).text = "96.2%"
        bio = io.BytesIO()
        doc.save(bio)
        ext_d = extract_docx(bio.getvalue(), "metrics.docx")
        self.assertTrue(ext_d["ok"])
        self.assertEqual(ext_d["table_count"], 1)
        self.assertIn("96.2%", ext_d["text"])

        # HTML stripping scripts safely
        ext_h = extract_text_format(b"<html><script>bad()</script><body><p>Clean finding.</p></body></html>", "note.html")
        self.assertTrue(ext_h["ok"])
        self.assertIn("Clean finding.", ext_h["text"])
        self.assertNotIn("bad()", ext_h["text"])

    def test_02_classification_accuracy_across_10_samples_and_integrity(self):
        sample_ids = list(SAMPLES.keys())
        self.assertEqual(len(sample_ids), 10)
        total_expected = 0
        total_correct = 0

        for sid in sample_ids:
            sample = get_sample(sid)
            tpl = get_template(sample["template_id"]) or get_template("general")
            fmt_sources = [
                {"filename": s["filename"], "text": "\n\n".join(p["text"] for p in s["paragraphs"])}
                for s in sample["sources"]
            ]
            blocks = extract_source_blocks(sources=fmt_sources)
            res = classify_blocks_rle(blocks, tpl)
            self.assertTrue(res["all_blocks_accounted"], f"Lost block in {sid}")

            for src in sample["sources"]:
                for p in src["paragraphs"]:
                    exp_sec = p.get("expected_section")
                    if not exp_sec:
                        continue
                    total_expected += 1
                    snippet = p["text"][:35]
                    matched = [b for b in blocks if snippet in b["text"]]
                    if matched:
                        pred_secs = res["block_map"][matched[0]["id"]]["section_ids"]
                        if exp_sec in pred_secs:
                            total_correct += 1

            assembled = assemble_structured_document(tpl, blocks, res, title=sample["title"])
            plain_out = re.sub(r"\s+", " ", BeautifulSoup(assembled["assembled_html"], "html.parser").get_text(" "))
            unassigned_set = set(assembled.get("unassigned_ids", []))
            for b in blocks:
                if b["id"] in unassigned_set:
                    continue
                first_line = b["text"].splitlines()[0].strip()
                norm_snippet = re.sub(r"\s+", " ", first_line)[:30]
                self.assertIn(norm_snippet, plain_out, f"Source content lost for block {b['id']} in {sid}")

        acc = total_correct / max(1, total_expected)
        print(f" [10-sample accuracy: {total_correct}/{total_expected} = {acc:.2%}] ", end="")
        self.assertGreaterEqual(acc, 0.90, f"10-sample classification accuracy too low: {acc:.2%}")

    def test_03_edge_cases_non_research_long_doc_and_inconsistent_refs(self):
        tpl = get_template("ieee")
        # Non-research grocery/chat text must NOT crash and keeps unmatched items safely unassigned
        casual_blocks = extract_source_blocks(raw_text="Buy milk, eggs, and fresh bread tomorrow afternoon.\n\nCall mechanic before Friday.")
        res_cas = classify_blocks_rle(casual_blocks, tpl)
        self.assertTrue(res_cas["all_blocks_accounted"])

        # Long document > 60 blocks with repeated citation inconsistencies
        long_blocks = extract_source_blocks(
            raw_text="\n\n".join(
                ["Abstract: Automated telemetry monitoring study [1], [3], [9]."]
                + [f"Methodology step {i}: Sampled sensor bus at 20 Hz." for i in range(55)]
                + ["References:\n[1] Doe et al., 2023.\n[2] Unused Ref, 2022."]
            )
        )
        res_long = classify_blocks_rle(long_blocks, tpl)
        val = validate_document(tpl, long_blocks, res_long, "<h1>Doc</h1><h3>Gap Header</h3><p>Automated study [1], [3], [9].</p>")
        codes = {i["code"] for i in val["issues"]}
        self.assertTrue("incomplete_references" in codes or "citation_reference_mismatch" in codes)
        self.assertIn("heading_hierarchy", codes)
        self.assertIn("missing_required_sections", codes)

    def test_04_retrieval_chunking_ask_plan_agent_coming_soon_and_model_invariants(self):
        blocks = [
            {"id": "B1", "text": "Objective: Optimize solar inverter thermal efficiency under partial shading.", "section": "Introduction", "filename": "paper.txt", "page": 1},
            {"id": "B2", "text": "Methodology: Dual-loop MPPT PID controller sampled at 500 Hz.", "section": "Methodology", "filename": "paper.txt", "page": 2},
            {"id": "B3", "text": "Results: Conversion efficiency improved to 97.8% vs 91.2% baseline across 40 trials.", "section": "Results", "filename": "paper.txt", "page": 3},
            {"id": "B4", "text": "Limitations: Testing excluded sub-zero ambient temperatures below -10C.", "section": "Discussion", "filename": "paper.txt", "page": 4},
        ]
        chunks = build_source_blocks(raw_text="\n\n".join(b["text"] for b in blocks))
        self.assertEqual(len(chunks), 4)
        for idx, c in enumerate(chunks):
            c["filename"] = blocks[idx]["filename"]
            c["page"] = blocks[idx]["page"]
            c["section_label"] = blocks[idx]["section"]
        retriever = HybridContextRetriever(chunks)
        hits = retriever.retrieve("97.8% conversion efficiency")
        self.assertEqual(hits[0]["id"], "B3")

        # Ask intents: Objective, Methodology, Numerical Results, Summarize, Missing / Non-existent topic
        ans_obj = answer_question("What is the objective?", blocks=blocks, context_scope="source_documents", use_qwen=False)
        self.assertTrue(ans_obj["found"])
        self.assertIn("solar inverter", ans_obj["answer"].lower())

        ans_num = answer_question("What accuracy or efficiency numbers are reported?", blocks=blocks, context_scope="source_documents", use_qwen=False)
        self.assertIn("97.8%", ans_num["answer"])

        ans_sum = answer_question("Summarize this study", blocks=blocks, context_scope="source_documents", use_qwen=False)
        self.assertIn("Extractive Summary", ans_sum["answer"])

        ans_oob = answer_question("What superconducting niobium qubit decoherence rate was observed?", blocks=blocks, context_scope="source_documents", use_qwen=False)
        self.assertFalse(ans_oob["found"])
        self.assertIn("could not be found", ans_oob["answer"].lower())

        # Scope strictly limited to Selected Text
        ans_sel = answer_question("Summarize", context_scope="selected_text", attached_text="Selected only discusses calibration drift of 0.04V.", use_qwen=False)
        self.assertIn("0.04V", ans_sel["answer"])
        self.assertNotIn("97.8%", ans_sel["answer"])

        # Plan Mode & Agent Coming Soon & External Workspaces
        plan = generate_improvement_plan(get_template("ieee"), blocks=blocks, mapping_result={"assignments": {"introduction": ["B1"]}, "unassigned_ids": ["B2"], "ambiguous_ids": []}, html_content="<h3>Subheading</h3>")
        self.assertFalse(plan["valid"])
        self.assertGreater(len(plan["categories"]["critical_issues"]), 0)
        self.assertEqual(COMING_SOON_AGENT_SPEC["status"], "coming_soon")
        self.assertFalse(COMING_SOON_AGENT_SPEC["enabled"])
        self.assertEqual({w["url"] for w in EXTERNAL_WORKSPACES}, {"https://chatgpt.com", "https://gemini.google.com"})

        capabilities = MODEL_MANAGER.get_capabilities()
        from unittest.mock import patch
        with patch.object(MODEL_MANAGER, "has_bge_files", return_value=False):
            fallback = MODEL_MANAGER.get_capabilities()
            self.assertTrue(fallback["tfidf_fallback"])
            self.assertFalse(fallback["semantic_available"])
            self.assertFalse(fallback["bge_available"])
        self.assertEqual(capabilities["semantic_available"], capabilities["bge_available"])
        self.assertEqual(capabilities["bge_available"], not capabilities["tfidf_fallback"])
        self.assertFalse(capabilities["qwen_available"])
        self.assertFalse(capabilities["minilm_available"])
        self.assertGreaterEqual(len(capabilities["models"]), 1)
        bge = next((m for m in capabilities["models"] if m["name"] == "BAAI/bge-small-en-v1.5"), None)
        self.assertIsNotNone(bge)
        self.assertEqual(bge["embedding_dimension"], 384)
        self.assertEqual(bge["max_sequence_length"], 512)
        self.assertEqual(bge["license"], "MIT")

    def test_preview_manuscript_sections_unhashable_roles_fix(self):
        """preview_manuscript_sections must not crash on list-valued roles (TypeError: unhashable type: 'list').

        Regression test for Engine Structuring HTTP 500 at
        server.py:1032 -> preview_manuscript_sections() ->
        section_classifier.py:620 section_index dict key construction.
        """
        template = get_template("ieee")
        paragraphs = [
            {"id": "live-1", "text": "This study proposes a novel graph neural network approach for connected dominating set computation."},
            {"id": "live-2", "text": "Graphs model interconnected systems across science and engineering from social networks to biological pathways."},
            {"id": "live-3", "text": "We evaluated our method on 316 connected graphs with exact brute-force ground truth. The CNN achieves R2 = 0.9744."},
        ]
        # This must not raise TypeError: unhashable type: 'list'
        result = preview_manuscript_sections(paragraphs, template)
        self.assertIsInstance(result, dict)
        self.assertIn("assignments", result)
        self.assertIn("block_map", result)
        # All returned assignments must reference known paragraph IDs
        known_ids = {"live-1", "live-2", "live-3"}
        for bids in result["assignments"].values():
            for bid in bids:
                self.assertIn(bid, known_ids)


if __name__ == "__main__":
    unittest.main(verbosity=2)
