"""Academic invariants exercised independently of the frozen evaluation examples."""
from copy import deepcopy
from io import BytesIO
import random
import unittest
from unittest.mock import patch

from bs4 import BeautifulSoup
from docx import Document
import fitz
from PIL import Image

from research_engine.assistant.ask_engine import answer_question
from research_engine.extraction.ocr_extractor import _readable_lines
from research_engine.intelligence.evidence_index import build_evidence_index
from research_engine.intelligence.sdi import _context_links
from research_engine.intelligence.section_classifier import classify_blocks_rle
from research_engine.preprocessing.sentence_segmenter import statement_spans
from research_engine.retrieval.chunk_manager import build_source_blocks
from research_engine.structuring.document_builder import build_structured_document
from research_engine.validation.source_ledger import audit_assembly
from research_jobs import ParseJobs
from server import app
from templates_library import get_template


def block(bid, text, kind="paragraph", **extra):
    return {"id": bid, "text": text, "content_type": kind, "filename": "notes.txt", "page": 1, **extra}


class AcademicArchitectureTests(unittest.TestCase):
    def test_role_and_accounting_invariants_across_shuffled_inputs_and_templates(self):
        seed = random.Random(913)
        evidence = get_template("ieee")
        for index in range(8):
            reading = f"{seed.uniform(0.001, 20):.4f}"
            runs = [
                block("p", f"The final configuration {seed.choice(['Rho', 'Sable', 'Juniper'])} achieved {reading} ms latency."),
                block("e", "u(x) = ½ρv²", "equation"),
                block("r", "Reminder: send the reimbursement form."),
                block("u", "Maybe item four?"),
            ]
            a = classify_blocks_rle(deepcopy(runs), evidence)
            seed.shuffle(runs)
            other = get_template(seed.choice(["general", "apa", "technical_report"]))
            b = classify_blocks_rle(runs, other)
            for bid in ("p", "e", "r", "u"):
                self.assertEqual(a["block_map"][bid]["primary_role"], b["block_map"][bid]["primary_role"], index)
            output = build_structured_document(other, runs, b, title="Sample record")
            self.assertTrue(output["source_ledger"]["ok"], output["source_ledger"])
            self.assertIn(reading, output["assembled_html"])
            self.assertNotIn("reimbursement", output["assembled_html"])
            self.assertIn("r", b["unassigned_ids"])
            self.assertIn("u", b["unassigned_ids"])

    def test_source_identity_and_raw_source_boundaries(self):
        files = [{"filename": "east.txt", "text": "The first sensor registered 0.00 kPa."},
                 {"filename": "west.txt", "text": "The second sensor registered 1.11 kPa."}]
        first, second = build_source_blocks(files), build_source_blocks(files[::-1])
        self.assertEqual(first[0]["source_identity"], second[1]["source_identity"])
        self.assertNotEqual(first[0]["id"], second[1]["id"])
        merged = "\n".join(f"=== SOURCE {i}: {item['filename']} (type=txt, pages=1, words=6) ===\n"
                           f"{item['text']}\n=== END SOURCE {i} ===" for i, item in enumerate(files, 1))
        recovered = build_source_blocks(raw_text=merged)
        self.assertEqual([(b["filename"], b["text"]) for b in recovered],
                         [(item["filename"], item["text"]) for item in files])

    def test_paragraph_keeps_lossless_spans_and_distinguishes_statement_roles(self):
        text = "We hypothesized that A = (3.020 × 2) [4]. The probe registered 3.020 mV. We did not evaluate dropouts."
        spans = statement_spans(text)
        self.assertEqual("".join(text[start:end] for start, end in spans), text)
        self.assertEqual(len(spans), 3)
        records = classify_blocks_rle([block("p", text)], get_template("general"))["sdi"]["blocks"]
        statements = records[0]["statements"]
        self.assertEqual([row["role"] for row in statements], ["hypothesis", "measurements", "limitations"])
        self.assertTrue(statements[-1]["negation_present"])
        self.assertEqual(records[0]["text"], text)

    def test_foreign_sources_and_different_object_labels_do_not_create_links(self):
        source = [
            block("x", "Table 3. Water levels.", "table", doc_id="doc-one"),
            block("y", "Table 3 shows 9 m.", doc_id="doc-two"),
            block("z", "Table 8 shows 2 m.", doc_id="doc-one"),
        ]
        self.assertEqual(_context_links(source), {})

    def test_assembly_check_detects_changed_values_and_foreign_and_duplicate_ids(self):
        blocks = [block("p", "Value was exactly 0.0300 mV.")]
        markup = '''<p data-block-id="p" data-source="notes.txt" data-page="1">Value was exactly 0.030 mV.</p>
                    <p data-block-id="alien">Unsupported value.</p>
                    <p data-block-id="p" data-source="notes.txt" data-page="2">Repeated.</p>'''
        ledger = audit_assembly(blocks, BeautifulSoup(markup, "html.parser"))
        self.assertFalse(ledger["ok"])
        for key in ("numerical_mismatch_ids", "repeated_output_ids", "broken_source_location_ids"):
            self.assertEqual(ledger[key], ["p"])
        self.assertEqual(ledger["foreign_anchor_ids"], ["alien"])

    def test_placeholders_never_become_evidence_and_table_cells_stay_associated(self):
        text = "[MISSING: Results — add 89% accuracy.]"
        for html in [f'<div class="validation-warning"><p>{text}</p></div>', f'<em>{text}</em>', text]:
            result = answer_question("What was the accuracy?", html_content=html)
            self.assertFalse(result["found"])
            self.assertFalse(result["citations"])
        self.assertEqual(build_evidence_index([block("p", text)]), [])
        table = ('<table data-block-id="T" data-source="notes.txt" data-page="3"><tr><th>Station</th>'
                 '<th>Conductance (μS/cm)</th></tr><tr><td>South probe</td><td>071.00</td></tr>'
                 '<tr><td>North probe</td><td>404.01</td></tr></table>')
        result = answer_question("What was conductance for South probe?", html_content=table)
        self.assertTrue(result["found"])
        self.assertIn("071.00", result["answer"])
        self.assertNotIn("404.01", result["answer"])
        self.assertEqual(result["citations"][0]["block_id"], "T")

    def test_semantic_model_fault_leaves_original_and_review_available(self):
        notes = [block("r", "The vessel registered 0.0400 kPa at the downstream outlet."),
                 block("z", "Any updates on that?")]
        with patch("research_engine.intelligence.semantic_service.SEMANTIC_SERVICE.is_available", return_value=False):
            template = get_template("general")
            plan = classify_blocks_rle(notes, template)
            output = build_structured_document(template, notes, plan)
        self.assertIn("0.0400 kPa", output["assembled_html"])
        self.assertIn("z", output["unassigned_ids"])
        self.assertTrue(output["source_ledger"]["ok"])

    def test_cross_format_roles_and_values_survive_import_and_structure(self):
        prose = "The core registered 3.020 kPa before the first load change."
        document = Document()
        document.add_paragraph(prose)
        word = BytesIO()
        document.save(word)
        with fitz.open() as pdf:
            page = pdf.new_page()
            page.insert_text((60, 60), prose)
            encoded_pdf = pdf.tobytes()
        client = app.test_client()
        roles = []
        for name, data in [("a.txt", prose.encode()), ("b.docx", word.getvalue()), ("c.pdf", encoded_pdf)]:
            response = client.post("/api/upload-multi", data={"files": (BytesIO(data), name)})
            self.assertEqual(response.status_code, 200)
            reply = client.post("/api/structure-research", json={"blocks": response.json["blocks"], "mode": "native"})
            self.assertEqual(reply.status_code, 200, reply.json)
            self.assertTrue(reply.json["all_blocks_accounted"])
            records = [b for b in reply.json["sdi"]["blocks"] if "3.020" in b["text"]]
            self.assertEqual(len(records), 1)
            roles.append(records[0]["academic_role"])
            self.assertIn("3.020 kPa", reply.json["assembled_html"])
        self.assertEqual(roles, ["experimental_results"] * 3)

    def test_cancelled_job_retains_admission_until_input_cleanup(self):
        jobs = ParseJobs()
        current = jobs.reserve("structure")
        staged = current.path / "input.json"
        staged.write_text("{}", encoding="utf-8")
        with patch("research_jobs.threading.Thread") as runner:
            jobs.start(current)
        runner.return_value.start.assert_called_once()
        jobs.cancel_job(current)
        self.assertIsNone(jobs.reserve("structure"))
        jobs._run(current)
        self.assertFalse(staged.exists())
        self.assertEqual(jobs.snapshot(current)["state"], "cancelled")
        retry = jobs.reserve("structure")
        self.assertIsNotNone(retry)
        for job in (current, retry):
            jobs.abandon(job)

    def test_uncertain_scan_preserves_page_image(self):
        image = BytesIO()
        Image.new("RGB", (312, 404), "ivory").save(image, "PNG")
        with fitz.open() as pdf:
            page = pdf.new_page(width=312, height=404)
            page.insert_image(page.rect, stream=image.getvalue())
            data = pdf.tobytes()
        uncertain = {"text": ["Unclear", "89.00"], "conf": ["90", "11"],
                     "block_num": [1, 1], "par_num": [1, 1], "line_num": [1, 1]}
        text, warning = _readable_lines(uncertain)
        self.assertFalse(text)
        with patch("research_engine.extraction.pdf_extractor.ocr_pdf_page", return_value=(text, warning)):
            response = app.test_client().post("/api/upload-multi", data={"files": (BytesIO(data), "scan.pdf")})
        self.assertEqual(response.status_code, 200)
        figures = [b for b in response.json["blocks"] if b.get("image_data")]
        self.assertEqual(len(figures), 1)
        self.assertTrue(figures[0].get("review_reason"))
