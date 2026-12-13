"""Regression coverage for source preservation and live workspace behavior."""

import io
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

import fitz
from bs4 import BeautifulSoup
from docx import Document
from werkzeug.formparser import default_stream_factory

from research_engine.extraction.text_extractor import extract_text_format
from server import app


class CompletionRegressionTests(unittest.TestCase):
    def setUp(self):
        self.client = app.test_client()

    def test_unseen_source_survives_manual_mapping_and_export(self):
        original = Document()
        original.add_heading("Ceramic probe evaluation", 1)
        original.add_paragraph("Table 1: Calibration under dry air.")
        table = original.add_table(rows=2, cols=2)
        for cell, value in zip((cell for row in table.rows for cell in row.cells),
                               ("Alloy", "Reading", "Sienna", "8.92 V")):
            cell.text = value
        original.add_paragraph("y = 1.97x + 0.08")
        original.add_paragraph("Ledger marker QUARTZ-NOTE-726.")
        incoming = io.BytesIO()
        original.save(incoming)
        incoming.seek(0)
        uploaded = self.client.post("/api/upload-multi", data={"files": (incoming, "ceramic-dry.docx")})
        self.assertEqual(uploaded.status_code, 200, uploaded.get_data(as_text=True))
        received = uploaded.get_json()
        self.assertTrue(any(block["content_type"] == "table" for block in received["blocks"]))

        extracted = self.client.post("/api/extract-blocks", json={
            key: received[key] for key in ("session_id", "session_token")
        })
        self.assertEqual(extracted.status_code, 200)
        mapped = self.client.post("/api/structure-research", json={
            "template_id": "general", "mode": "manual", "blocks": extracted.get_json()["blocks"],
        })
        self.assertEqual(mapped.status_code, 200)
        structured = mapped.get_json()
        self.assertTrue(structured["unassigned_ids"])
        html = structured["assembled_html"]
        self.assertEqual(set(structured["unassigned_ids"]), {
            node["data-block-id"] for node in BeautifulSoup(html, "html.parser").select('[data-block-id]')
        })
        self.assertIn("QUARTZ-NOTE-726", html)
        self.assertIn("<table", html)
        self.assertFalse(any(issue["code"] == "source_preservation" for issue in structured["validation"]["issues"]))

        html = html.replace("QUARTZ-NOTE-726", "QUARTZ-NOTE-927").replace(
            "Table 1: Calibration under dry air.", "Table 1: Calibration at 23 °C."
        )
        payload = {"title": "Ceramic probe evaluation", "html": html,
                   "options": {"include_toc": False, "include_header_footer": False, "include_page_nums": False}}
        saved = {fmt: self.client.post("/api/export/" + fmt, json=payload) for fmt in ("docx", "pdf", "rtf")}
        for fmt, response in saved.items():
            self.assertEqual(response.status_code, 200, fmt)
        docx = Document(io.BytesIO(saved["docx"].data))
        self.assertEqual(docx.tables[0].cell(1, 1).text, "8.92 V")
        doc_text = "\n".join(p.text for p in docx.paragraphs)
        with fitz.open(stream=saved["pdf"].data, filetype="pdf") as pdf:
            pdf_text = "\n".join(page.get_text() for page in pdf)
        rtf_text = extract_text_format(saved["rtf"].data, "ceramic.rtf")["text"]
        self.assertIn("8.92 V", rtf_text)
        self.assertIn("8.92 V", pdf_text)
        self.assertIn(b"\\trowd", saved["rtf"].data)
        for text in (doc_text, pdf_text, rtf_text):
            for token in ("QUARTZ-NOTE-927", "23 °C", "y = 1.97x + 0.08"):
                self.assertIn(token, text)
            self.assertNotIn("QUARTZ-NOTE-726", text)

    def test_upload_limit_rejects_incomplete_text(self):
        with patch("server.MAX_SESSION_CHARS", 120):
            response = self.client.post("/api/upload-multi", data={
                "files": (io.BytesIO(b"Laboratory reading retained. " * 40), "oversize.txt"),
            })
        self.assertEqual(response.status_code, 413)
        self.assertNotIn("session_id", response.get_json())

    def test_multipart_streams_close_after_rejected_upload(self):
        streams = []

        def track(*args, **kwargs):
            stream = default_stream_factory(*args, **kwargs)
            streams.append(stream)
            return stream

        with patch("werkzeug.wrappers.request.default_stream_factory", side_effect=track):
            response = self.client.post("/api/upload-multi", data={
                "files": (io.BytesIO(b"Ceramic measurement. " * 35_000), "large.txt"),
            })
        self.assertEqual(response.status_code, 413)
        self.assertTrue(any(getattr(stream, "_rolled", False) for stream in streams))
        self.assertTrue(all(stream.closed for stream in streams))

    def test_ask_live_and_selected_context_do_not_reuse_sources(self):
        stale = [{"id": "B1", "text": "The original ceramic reading is 7.36 V.", "filename": "original.md"}]
        for scope, html, selected in (
            ("current_document", "<div>The corrected ceramic reading is 9.41 V.</div>", ""),
            ("selected_text", "<p>The ceramic reference was 10.82 V.</p>", "The corrected ceramic reading is 9.41 V."),
        ):
            response = self.client.post("/api/ai-dock/ask", json={
                "question": "What is the corrected ceramic reading?", "context_scope": scope,
                "html": html, "attached_context": selected, "blocks": stale, "use_qwen": False,
            }).get_json()
            self.assertTrue(response["found"])
            self.assertIn("9.41 V", response["answer"])
            self.assertNotIn("7.36 V", response["answer"])
            self.assertNotIn("10.82 V", response["answer"])
            self.assertTrue(response["citations"])
        response = self.client.post("/api/ai-dock/ask", json={
            "question": "What is the ceramic reading?", "context_scope": "current_document", "html": "<p></p>",
            "blocks": stale, "use_qwen": False,
        }).get_json()
        self.assertFalse(response["found"])
        unsupported = self.client.post("/api/ai-dock/ask", json={
            "question": "What qubit decoherence interval was measured on Neptune?",
            "html": "<p>The ceramic interval was measured at 27.51 kΩ.</p>",
            "use_qwen": False,
        }).get_json()
        self.assertFalse(unsupported["found"])
        self.assertFalse(unsupported["citations"])

    def test_independent_clients_use_only_their_own_retrieval_passages(self):
        readings = ["11.729 V", "24.381 V", "37.614 V", "48.952 V"]

        def query(reading):
            with app.test_client() as client:
                result = client.post("/api/ai-dock/ask", json={
                    "context_scope": "current_document",
                    "html": f"<h2>Calibration</h2><p>The ceramic reading is {reading}.</p>",
                    "question": "What is the ceramic reading?",
                    "use_qwen": False,
                })
                self.assertEqual(result.status_code, 200)
                return result.get_json()

        with ThreadPoolExecutor(max_workers=4) as pool:
            replies = list(pool.map(query, readings))
        for index, reply in enumerate(replies):
            self.assertTrue(reply["found"])
            self.assertIn(readings[index], reply["answer"])
            self.assertFalse(any(other in reply["answer"] for other in readings if other != readings[index]))

    def test_citation_conversion_only_uses_existing_references(self):
        response = self.client.post("/api/convert-citations", json={
            "text": "Known (Reed, 2022) and missing (Stone, 2021).\nReferences\nReed, A. (2022). Calibration notes.",
            "direction": "apa-ieee",
        }).get_json()
        self.assertIn("Known [1] and missing (Stone, 2021).", response["converted_text"])
        self.assertIn("[1] Reed, A. (2022).", response["converted_text"])
        reverse = self.client.post("/api/convert-citations", json={
            "text": "Known [1] and missing [6].\nReferences\n[1] Reed, A. (2022). Calibration notes.",
            "direction": "ieee-apa",
        }).get_json()
        self.assertIn("Known (Reed, 2022) and missing [6].", reverse["converted_text"])

    def test_regeneration_removes_fixed_missing_section_issue(self):
        before = self.client.post("/api/ai-dock/plan", json={
            "template_id": "general", "html": "<h2>Introduction</h2><p>The ceramic probe is calibrated.</p>",
        }).get_json()
        items = [item for group in before["categories"].values() for item in group]
        missing = next(item for item in items if item["code"] == "missing_required_sections")
        repeated = self.client.post("/api/ai-dock/plan", json={
            "template_id": "general", "html": "<h2>Introduction</h2><p>The ceramic probe is calibrated.</p>",
        }).get_json()
        self.assertTrue(any(item["id"] == missing["id"] for group in repeated["categories"].values() for item in group))
        sections = self.client.get("/api/templates").get_json()["templates"]
        general = next(template for template in sections if template["id"] == "general")
        html = "".join(f'<h2>{section["label"]}</h2><p>Section notes.</p>' for section in general["sections"])
        fixed = self.client.post("/api/ai-dock/plan", json={"template_id": "general", "html": html}).get_json()
        self.assertFalse(any(item["code"] == "missing_required_sections" for group in fixed["categories"].values() for item in group))
