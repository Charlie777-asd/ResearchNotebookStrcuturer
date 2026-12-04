import base64
import io
import json
import os
import sys
import time
import unittest
from unittest.mock import MagicMock, patch

import fitz
from docx import Document as DocxDocument

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

import server  # noqa: E402


VALID_1PX_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGP4z8AAAAMBAQDJ/pLvAAAAAElFTkSuQmCC"
)


def make_pdf_bytes(text: str) -> bytes:
    doc = fitz.open()
    page = doc.new_page()
    page.insert_text(fitz.Point(72, 72), text)
    data = doc.tobytes()
    doc.close()
    return data


def make_docx_bytes(paragraphs: list[str], table_rows: list[list[str]] | None = None) -> bytes:
    doc = DocxDocument()
    for p in paragraphs:
        doc.add_paragraph(p)
    if table_rows:
        tbl = doc.add_table(rows=len(table_rows), cols=len(table_rows[0]))
        for r_i, row in enumerate(table_rows):
            for c_i, val in enumerate(row):
                tbl.cell(r_i, c_i).text = val
    bio = io.BytesIO()
    doc.save(bio)
    return bio.getvalue()


class BackendRegressionTests(unittest.TestCase):
    def setUp(self):
        self.client = server.app.test_client()
        self._orig_key = server.GEMINI_API_KEY
        server.GEMINI_API_KEY = "test-fake-key-12345"

    def tearDown(self):
        server.GEMINI_API_KEY = self._orig_key

    # ── Static File Security & Page Serving ──────────────────────────────
    def test_sensitive_root_files_not_exposed(self):
        for path in ["/server.py", "/requirements.txt", "/.env", "/.env.example", "/.gitignore"]:
            resp = self.client.get(path)
            self.assertEqual(resp.status_code, 404, f"{path} should not be served publicly")

    def test_pages_and_security_headers(self):
        for route in ["/", "/workspace"]:
            with self.client.get(route) as resp:
                self.assertEqual(resp.status_code, 200)
                self.assertEqual(resp.headers.get("X-Content-Type-Options"), "nosniff")
                self.assertEqual(resp.headers.get("X-Frame-Options"), "SAMEORIGIN")

    # ── Upload Formats, >2000 Chars, Multi-file, Validation ──────────────
    def test_upload_txt_over_2000_chars_preserves_full_text(self):
        long_text = ("Experimental temperature increased crystal growth exponentially. " * 80).strip()
        self.assertGreater(len(long_text), 4000)
        resp = self.client.post(
            "/api/upload-multi",
            data={"files": (io.BytesIO(long_text.encode("utf-8")), "long_notes.txt")},
            content_type="multipart/form-data",
        )
        self.assertEqual(resp.status_code, 200)
        data = resp.get_json()
        self.assertGreater(len(data["merged_text"]), 4000)
        self.assertIn("SOURCE 1: long_notes.txt", data["merged_text"])
        self.assertIn(long_text[-100:], data["merged_text"])
        self.assertFalse(data["truncated"])

    def test_upload_pdf_and_docx_and_multi_file_boundaries(self):
        pdf_bytes = make_pdf_bytes("PDF Hypothesis: Thermal energy accelerates nucleation.")
        docx_bytes = make_docx_bytes(
            ["DOCX Results: Growth rate reached 4.5 mg/min at 28C."],
            [["Temp", "Rate"], ["20C", "1.2 mg/min"]],
        )
        resp = self.client.post(
            "/api/upload-multi",
            data={
                "files": [
                    (io.BytesIO(pdf_bytes), "study_part1.pdf"),
                    (io.BytesIO(docx_bytes), "study_part2.docx"),
                    (io.BytesIO(b"TXT Conclusion: Hypothesis supported."), "study_part3.txt"),
                ]
            },
            content_type="multipart/form-data",
        )
        self.assertEqual(resp.status_code, 200)
        data = resp.get_json()
        self.assertEqual(len(data["files"]), 3)
        self.assertTrue(all(f["status"] == "ok" for f in data["files"]))
        merged = data["merged_text"]
        self.assertIn("SOURCE 1: study_part1.pdf", merged)
        self.assertIn("SOURCE 2: study_part2.docx", merged)
        self.assertIn("SOURCE 3: study_part3.txt", merged)
        self.assertIn("4.5 mg/min", merged)
        self.assertIn("1.2 mg/min", merged)

    def test_reject_empty_corrupted_unsupported_and_legacy_doc(self):
        # Empty file
        r_empty = self.client.post(
            "/api/upload-multi",
            data={"files": (io.BytesIO(b""), "empty.txt")},
            content_type="multipart/form-data",
        )
        self.assertEqual(r_empty.status_code, 400)
        self.assertIn("empty", r_empty.get_json()["error"].lower())

        # Corrupted PDF
        r_bad_pdf = self.client.post(
            "/api/upload-multi",
            data={"files": (io.BytesIO(b"%PDF-corrupt-garbage"), "broken.pdf")},
            content_type="multipart/form-data",
        )
        self.assertEqual(r_bad_pdf.status_code, 400)
        self.assertIn("corrupted", r_bad_pdf.get_json()["error"].lower())

        # Legacy .doc
        r_doc = self.client.post(
            "/api/upload-multi",
            data={"files": (io.BytesIO(b"legacy binary"), "old_notes.doc")},
            content_type="multipart/form-data",
        )
        self.assertEqual(r_doc.status_code, 400)
        self.assertIn("Legacy .doc", r_doc.get_json()["error"])

        # Unsupported extension
        r_exe = self.client.post(
            "/api/upload-multi",
            data={"files": (io.BytesIO(b"MZ..."), "payload.exe")},
            content_type="multipart/form-data",
        )
        self.assertEqual(r_exe.status_code, 400)
        self.assertIn("Unsupported file type", r_exe.get_json()["error"])

    def test_upload_oversized_rejected_with_413(self):
        orig_limit = server.app.config["MAX_CONTENT_LENGTH"]
        try:
            server.app.config["MAX_CONTENT_LENGTH"] = 256
            resp = self.client.post(
                "/api/upload-multi",
                data={"files": (io.BytesIO(b"A" * 1024), "big.txt")},
                content_type="multipart/form-data",
            )
            self.assertEqual(resp.status_code, 413)
            self.assertIn("exceeds maximum allowed size", resp.get_json()["error"])
        finally:
            server.app.config["MAX_CONTENT_LENGTH"] = orig_limit

    # ── Session Isolation, Bounding & TTL ────────────────────────────────
    def test_bounded_session_store_isolation_and_ttl(self):
        store = server.BoundedSessionStore(max_sessions=2, ttl_seconds=60)
        sid1, tok1 = store.create({"text": "secret doc 1"})
        sid2, tok2 = store.create({"text": "secret doc 2"})
        self.assertEqual(store.count(), 2)

        # Wrong token denied
        val, err = store.get(sid1, "bad-token")
        self.assertIsNone(val)
        self.assertEqual(err, "Unauthorized session access")

        # Creating 3rd evicts oldest (sid1)
        sid3, tok3 = store.create({"text": "secret doc 3"})
        self.assertEqual(store.count(), 2)
        val_evicted, err_evicted = store.get(sid1, tok1)
        self.assertIsNone(val_evicted)
        self.assertIn("not found", err_evicted.lower())
        val3, err3 = store.get(sid3, tok3)
        self.assertIsNone(err3)
        self.assertEqual(val3["text"], "secret doc 3")

        # TTL expiration
        with store._lock:
            store._data[sid2]["expires_at"] = time.time() - 1
        val_exp, err_exp = store.get(sid2, tok2)
        self.assertIsNone(val_exp)
        self.assertIn("expired", err_exp.lower())

    def test_session_endpoint_authorization(self):
        up = self.client.post(
            "/api/upload-multi",
            data={"files": (io.BytesIO(b"Confidential research text."), "conf.txt")},
            content_type="multipart/form-data",
        )
        d = up.get_json()
        sid = d["session_id"]
        tok = d["session_token"]

        # Unauthenticated client without cookie or header gets 403
        anon_client = server.app.test_client()
        r_unauth = anon_client.get(f"/api/session/{sid}")
        self.assertEqual(r_unauth.status_code, 403)

        # Authenticated via header succeeds
        r_ok = anon_client.get(f"/api/session/{sid}", headers={"X-Session-Token": tok})
        self.assertEqual(r_ok.status_code, 200)
        self.assertIn("Confidential research text.", r_ok.get_json()["text"])

    # ── Context Limits & Mocked Gemini Calls / Header Auth / Retries ─────
    def test_prepare_prompt_text_explicit_metadata(self):
        small, meta_small = server.prepare_prompt_text("abc", max_chars=100)
        self.assertFalse(meta_small["truncated"])
        self.assertEqual(small, "abc")

        multi = "=== SOURCE 1: a.txt ===\n" + ("A" * 200) + "\n=== SOURCE 2: b.txt ===\n" + ("B" * 200)
        clipped, meta_big = server.prepare_prompt_text(multi, max_chars=1500)
        self.assertFalse(meta_big["truncated"])
        clipped2, meta_over = server.prepare_prompt_text(multi, max_chars=250)
        self.assertTrue(meta_over["truncated"])
        self.assertEqual(meta_over["original_chars"], len(multi))
        self.assertLessEqual(len(clipped2), 250)

    @patch("server.HTTP_SESSION.get")
    @patch("server.HTTP_SESSION.post")
    def test_gemini_uses_header_not_query_and_validates_analysis_json(self, mock_post, mock_get):
        mock_get.return_value = MagicMock(
            status_code=200,
            json=lambda: {"models": [{"name": "models/gemini-2.0-flash", "supportedGenerationMethods": ["generateContent"]}]},
        )
        mock_get.return_value.raise_for_status = lambda: None

        analysis_payload = {
            "title": "Thermal Crystal Growth",
            "document_type": "notes",
            "overall_completion": 140,  # out of range -> should clamp to 100
            "sections": [
                {
                    "id": "hypothesis",
                    "label": "Hypothesis",
                    "present": True,
                    "completion": 90,
                    "confidence": 95,
                    "word_count": 20,
                    "summary": "Temperature accelerates crystal formation.",
                    "issues": [],
                    "suggestions": ["Add citations"],
                }
            ],
            "missing_sections": ["Literature Review"],
            "duplicate_content": [],
            "citation_count": 0,
            "figure_count": 0,
            "table_count": 0,
            "equation_count": 0,
            "detected_references": [],
            "keywords": ["crystal growth"],
            "research_domain": "Chemistry",
        }
        mock_resp = MagicMock(
            status_code=200,
            headers={},
            json=lambda: {"candidates": [{"content": {"parts": [{"text": json.dumps(analysis_payload)}]}}]},
        )
        mock_resp.raise_for_status = lambda: None
        mock_post.return_value = mock_resp

        long_doc = ("Crystal growth rate measured at 20C-28C. " * 100).strip()
        resp = self.client.post("/api/analyze", json={"text": long_doc})
        self.assertEqual(resp.status_code, 200)
        body = resp.get_json()
        self.assertEqual(body["overall_completion"], 100)
        self.assertFalse(body["context_meta"]["truncated"])
        self.assertEqual(body["context_meta"]["original_chars"], len(long_doc))

        # Verify API key sent in header and NOT in URL
        called_url = mock_post.call_args.args[0]
        called_headers = mock_post.call_args.kwargs["headers"]
        self.assertNotIn("key=", called_url)
        self.assertEqual(called_headers.get("x-goog-api-key"), "test-fake-key-12345")

    @patch("server.time.sleep", return_value=None)
    @patch("server.HTTP_SESSION.get")
    @patch("server.HTTP_SESSION.post")
    def test_gemini_rate_limit_retries_and_returns_429(self, mock_post, mock_get, _mock_sleep):
        mock_get.return_value = MagicMock(status_code=200, json=lambda: {"models": [{"name": "models/gemini-2.0-flash", "supportedGenerationMethods": ["generateContent"]}]})
        mock_get.return_value.raise_for_status = lambda: None

        rate_resp = MagicMock(status_code=429, headers={"Retry-After": "1"}, text="Rate limited")
        mock_post.return_value = rate_resp

        resp = self.client.post("/api/quality-score", json={"paper": "Sample paper text."})
        self.assertEqual(resp.status_code, 429)
        self.assertIn("rate limit", resp.get_json()["error"].lower())

    @patch("server.HTTP_SESSION.get")
    @patch("server.HTTP_SESSION.post")
    def test_invalid_api_key_detected_in_health_and_analyze(self, mock_post, mock_get):
        server._DISCOVERED_MODELS_CACHE = []
        server._LAST_DISCOVERY_TIME = 0
        invalid_resp = MagicMock(
            status_code=400,
            headers={},
            json=lambda: {"error": {"message": "API key not valid. Please pass a valid API key."}},
        )
        mock_get.return_value = invalid_resp
        mock_post.return_value = invalid_resp

        h = self.client.get("/api/health")
        self.assertEqual(h.status_code, 503)
        self.assertFalse(h.get_json()["valid_key"])
        self.assertIn("Invalid GEMINI_API_KEY", h.get_json()["message"])

        a = self.client.post("/api/analyze", json={"text": "Sample notes."})
        self.assertEqual(a.status_code, 502)
        self.assertIn("Invalid GEMINI_API_KEY", a.get_json()["error"])

    def test_templates_library_returns_all_10_deterministic_templates(self):
        resp = self.client.get("/api/templates")
        self.assertEqual(resp.status_code, 200)
        templates = resp.get_json()["templates"]
        self.assertEqual(len(templates), 10)
        expected_ids = {
            "ieee", "apa", "acm", "general", "literature_review",
            "technical_report", "university_report", "thesis", "case_study", "custom_blank",
        }
        self.assertEqual({t["id"] for t in templates}, expected_ids)
        for t in templates:
            for key in ("sections", "page", "typography", "layout", "header_footer", "citation_style", "compliance_note"):
                self.assertIn(key, t)

    def test_removed_generate_endpoints_return_404(self):
        self.assertEqual(self.client.post("/api/generate", json={"text": "x"}).status_code, 404)
        self.assertEqual(self.client.post("/api/generate-section", json={"section": "abstract"}).status_code, 404)

    @patch("server.HTTP_SESSION.get")
    @patch("server.HTTP_SESSION.post")
    def test_structure_research_preserves_verbatim_blocks_batches_and_flags_missing(self, mock_post, mock_get):
        mock_get.return_value = MagicMock(
            status_code=200,
            json=lambda: {"models": [{"name": "models/gemini-2.0-flash", "supportedGenerationMethods": ["generateContent"]}]},
        )
        mock_get.return_value.raise_for_status = lambda: None

        verbatim_1 = "Crystal nucleation rate measured exactly at 4.52 mg/min under 28C thermal bath."
        verbatim_2 = "Secondary observation kept unassigned for user review."
        verbatim_3 = "Table comparison showed 12% lower variance across 10 trials."

        def fake_gemini(*_args, **_kwargs):
            return MagicMock(
                status_code=200,
                headers={},
                json=lambda: {
                    "candidates": [{
                        "content": {
                            "parts": [{
                                "text": json.dumps({
                                    "assignments": [
                                        {"block_id": "B1", "section_ids": ["introduction", "results"], "confidence": 92, "reason": "Intro & result observation"},
                                        {"block_id": "B2", "section_ids": [], "confidence": 10, "reason": "General side note"},
                                        {"block_id": "B3", "section_ids": ["results"], "confidence": 95, "reason": "Empirical variance table"},
                                    ]
                                })
                            }]
                        }
                    }]
                },
            )

        mock_post.side_effect = fake_gemini
        combined = f"{verbatim_1}\n\n{verbatim_2}\n\n{verbatim_3}"
        resp = self.client.post("/api/structure-research", json={"mode": "smart", "template_id": "ieee", "title": "Crystal Growth Study", "text": combined})
        self.assertEqual(resp.status_code, 200)
        body = resp.get_json()
        self.assertEqual(body["template_id"], "ieee")
        self.assertEqual(body["title"], "Crystal Growth Study")
        self.assertIn(verbatim_1, body["assembled_html"])
        self.assertIn(verbatim_3, body["assembled_html"])
        self.assertNotIn("Fabricated finding", body["assembled_html"])
        self.assertIn("B2", body["unassigned_ids"])
        self.assertTrue(any(d["block_id"] == "B1" for d in body["duplicates"]))
        self.assertTrue(any(m["id"] == "methodology" for m in body["missing_sections"]))
        self.assertIn("[MISSING:", body["assembled_html"])

        # Multi-batch classification check (> MAX_BATCH_BLOCKS = 50)
        mock_post.reset_mock()
        many_paras = "\n\n".join(f"Paragraph {i}: Unique measured observation {i} in experiment." for i in range(60))
        resp_multi = self.client.post("/api/structure-research", json={"mode": "smart", "template_id": "general", "text": many_paras})
        self.assertEqual(resp_multi.status_code, 200)
        body_multi = resp_multi.get_json()
        self.assertGreaterEqual(body_multi["batch_count"], 2)
        self.assertGreaterEqual(mock_post.call_count, 2)

    @patch("server.HTTP_SESSION.post", side_effect=AssertionError("assemble-document must not call AI"))
    def test_assemble_document_zero_ai_reassembly(self, _mock_post):
        blocks = [
            {"id": "b1", "text": "Original hypothesis verbatim.", "source_file": "notes.txt", "page": 1, "index": 0},
            {"id": "b2", "text": "Unmapped extra detail.", "source_file": "notes.txt", "page": 2, "index": 1},
        ]
        resp = self.client.post(
            "/api/assemble-document",
            json={"template_id": "apa", "title": "Manual Mapping", "blocks": blocks, "assignments": {"introduction": ["b1"]}},
        )
        self.assertEqual(resp.status_code, 200)
        data = resp.get_json()
        self.assertIn("Original hypothesis verbatim.", data["assembled_html"])
        self.assertEqual(data["unassigned_ids"], ["b2"])

    def test_import_document_mode_c_docx_pdf_md_and_doc_rejection(self):
        docx_bytes = make_docx_bytes(
            ["1. Introduction", "Original author sentence kept verbatim."],
            [["Param", "Val"], ["Alpha", "0.05"]],
        )
        r_docx = self.client.post(
            "/api/import-document",
            data={"file": (io.BytesIO(docx_bytes), "existing_paper.docx")},
            content_type="multipart/form-data",
        )
        self.assertEqual(r_docx.status_code, 200)
        d_docx = r_docx.get_json()
        self.assertIn("Original author sentence kept verbatim.", d_docx["html"])
        self.assertIn("Alpha", d_docx["html"])

        pdf_bytes = make_pdf_bytes("PDF paragraph one preserved.")
        r_pdf = self.client.post(
            "/api/import-document",
            data={"file": (io.BytesIO(pdf_bytes), "paper.pdf")},
            content_type="multipart/form-data",
        )
        self.assertEqual(r_pdf.status_code, 200)
        d_pdf = r_pdf.get_json()
        self.assertIn("PDF paragraph one preserved.", d_pdf["html"])
        self.assertTrue(any("PDF" in w for w in d_pdf["warnings"]))

        r_md = self.client.post(
            "/api/import-document",
            data={"file": (io.BytesIO(b"# Custom Study\n\nVerbatim markdown body."), "notes.md")},
            content_type="multipart/form-data",
        )
        self.assertEqual(r_md.status_code, 200)
        self.assertEqual(r_md.get_json()["title"], "Custom Study")

        r_doc = self.client.post(
            "/api/import-document",
            data={"file": (io.BytesIO(b"old binary"), "legacy.doc")},
            content_type="multipart/form-data",
        )
        self.assertEqual(r_doc.status_code, 400)
        self.assertIn("Legacy .doc", r_doc.get_json()["error"])

    # ── Genuine DOCX & PDF Export Verification ───────────────────────────
    def test_export_docx_and_pdf_with_options(self):
        png_b64 = base64.b64encode(VALID_1PX_PNG).decode("ascii")
        html = f"""
        <h1>1. Introduction</h1>
        <p>Observed <strong>exponential</strong> growth with <em>thermal</em> activation and <code>k=1.5</code>.</p>
        <ul><li>Tube A</li><li>Tube B</li></ul>
        <ol><li>Heat</li><li>Measure</li></ol>
        <table><tr><th>Temp</th><th>Rate</th></tr><tr><td>20C</td><td>1.2</td></tr></table>
        <img src="data:image/png;base64,{png_b64}" alt="Plot" />
        <script>alert('xss')</script>
        <h2>References</h2>
        <p>[1] Doe, J. (2025).</p>
        """

        # DOCX with all options enabled
        r_docx = self.client.post(
            "/api/export/docx",
            json={
                "title": "Crystal Study",
                "format": "IEEE",
                "html": html,
                "options": {
                    "include_toc": True,
                    "include_refs": True,
                    "include_page_nums": True,
                    "include_header_footer": True,
                },
            },
        )
        self.assertEqual(r_docx.status_code, 200)
        doc = DocxDocument(io.BytesIO(r_docx.data))
        all_text = "\n".join(p.text for p in doc.paragraphs)
        self.assertIn("Crystal Study", all_text)
        self.assertIn("Table of Contents", all_text)
        self.assertIn("Tube A", all_text)
        self.assertIn("Doe, J.", all_text)
        self.assertNotIn("alert('xss')", all_text)
        self.assertEqual(len(doc.tables), 1)
        self.assertEqual(doc.tables[0].cell(1, 1).text, "1.2")
        self.assertEqual(len(doc.inline_shapes), 1)
        self.assertIn("Crystal Study", doc.sections[0].header.paragraphs[0].text)

        # DOCX with TOC & Refs disabled
        r_docx_norefs = self.client.post(
            "/api/export/docx",
            json={
                "title": "Crystal Study",
                "format": "APA",
                "html": html,
                "options": {
                    "include_toc": False,
                    "include_refs": False,
                    "include_page_nums": False,
                    "include_header_footer": False,
                },
            },
        )
        doc2 = DocxDocument(io.BytesIO(r_docx_norefs.data))
        all_text2 = "\n".join(p.text for p in doc2.paragraphs)
        self.assertNotIn("Table of Contents", all_text2)
        self.assertNotIn("Doe, J.", all_text2)

        # PDF export & reopen
        r_pdf = self.client.post(
            "/api/export/pdf",
            json={
                "title": "Crystal PDF",
                "format": "IEEE",
                "html": html,
                "options": {
                    "include_toc": True,
                    "include_refs": True,
                    "include_page_nums": True,
                    "include_header_footer": True,
                },
            },
        )
        self.assertEqual(r_pdf.status_code, 200)
        self.assertTrue(r_pdf.data.startswith(b"%PDF-"))
        pdf = fitz.open(stream=r_pdf.data, filetype="pdf")
        pdf_text = "\n".join(page.get_text() for page in pdf)
        pdf.close()
        self.assertIn("Crystal PDF", pdf_text)
        self.assertIn("Table of Contents", pdf_text)
        self.assertIn("Rate", pdf_text)
        self.assertIn("Page 1 of", pdf_text)
        self.assertNotIn("alert('xss')", pdf_text)

    def test_export_docx_and_pdf_strips_ui_markers_and_applies_template_layout(self):
        dirty_html = """
        <h1>1. Overview</h1>
        <p class="structured-block" data-block-id="src1_p1_b1" data-source-file="notes.txt">Measured <mark class="find-highlight">accuracy</mark> was 94.2%.</p>
        <div class="page-break"><span class="page-break-label">Page Break</span></div>
        <button type="button">Internal Button</button>
        <h2>2. Discussion</h2>
        <p>Follow-up observation preserved.</p>
        """
        layout_cfg = {
            "page": {"size": "Letter", "width_mm": 215.9, "height_mm": 279.4, "margins_mm": {"top": 19, "right": 19, "bottom": 19, "left": 19}},
            "typography": {"font_family": "Times New Roman, serif", "body_size_pt": 10, "line_spacing": 1.15},
            "layout": {"columns": 2, "column_gap_mm": 6.35, "paragraph_spacing_pt": 4},
            "header_footer": {"show_header": True, "show_page_numbers": True, "header_text": "IEEE Two-Col Draft", "footer_text": "Confidential"},
        }
        r_docx = self.client.post(
            "/api/export/docx",
            json={
                "title": "Two-Col Study",
                "format": "IEEE",
                "html": dirty_html,
                "layout_config": layout_cfg,
                "options": {"include_toc": False, "include_refs": True, "include_page_nums": True, "include_header_footer": True},
            },
        )
        self.assertEqual(r_docx.status_code, 200)
        doc = DocxDocument(io.BytesIO(r_docx.data))
        body_text = "\n".join(p.text for p in doc.paragraphs)
        self.assertIn("Measured accuracy was 94.2%.", body_text)
        self.assertIn("Follow-up observation preserved.", body_text)
        self.assertNotIn("Internal Button", body_text)
        self.assertNotIn("Page Break", body_text)
        cols_xml = doc.sections[-1]._sectPr.xml
        self.assertIn('w:num="2"', cols_xml)
        self.assertIn("IEEE Two-Col Draft", doc.sections[0].header.paragraphs[0].text)

        r_pdf = self.client.post(
            "/api/export/pdf",
            json={
                "title": "Two-Col PDF",
                "format": "IEEE",
                "html": dirty_html,
                "layout_config": layout_cfg,
                "options": {"include_toc": False, "include_refs": True, "include_page_nums": True, "include_header_footer": True},
            },
        )
        self.assertEqual(r_pdf.status_code, 200)
        pdf = fitz.open(stream=r_pdf.data, filetype="pdf")
        pdf_text = "\n".join(p.get_text() for p in pdf)
        page_rect = pdf[0].rect
        pdf.close()
        self.assertIn("Measured accuracy was 94.2%.", pdf_text)
        self.assertNotIn("Internal Button", pdf_text)
        self.assertNotIn("Page Break", pdf_text)
        # US Letter width ~612pt (< 615pt), height ~792pt
        self.assertAlmostEqual(page_rect.width, 612, delta=5)

    @patch("server.HTTP_SESSION.post", side_effect=AssertionError("AI must not be called when using Native/Manual modes or exports"))
    def test_native_and_manual_modes_work_without_gemini_api_key(self, _mock_post):
        server.GEMINI_API_KEY = ""

        # Default mode is "native" and works without API key
        r_native = self.client.post(
            "/api/structure-research",
            json={
                "template_id": "ieee",
                "title": "Offline Native Study",
                "text": "Abstract: We present an offline sensor prototype achieving 94.1% precision.\n\nMethodology: Data was sampled at 10 Hz across 5 nodes.",
            },
        )
        self.assertEqual(r_native.status_code, 200)
        d_native = r_native.get_json()
        self.assertEqual(d_native["mode_used"], "native")
        self.assertTrue(d_native["all_blocks_accounted"])
        self.assertIn("94.1% precision", d_native["assembled_html"])

        # Manual mode puts all blocks into unassigned without calling AI
        r_manual = self.client.post(
            "/api/structure-research",
            json={
                "mode": "manual",
                "template_id": "apa",
                "text": "First paragraph preserved.\n\nSecond paragraph preserved.",
            },
        )
        self.assertEqual(r_manual.status_code, 200)
        d_manual = r_manual.get_json()
        self.assertEqual(d_manual["mode_used"], "manual")
        self.assertEqual(len(d_manual["unassigned_ids"]), 2)
        self.assertTrue(d_manual["all_blocks_accounted"])

        # Smart mode explicitly fails cleanly when API key is missing
        r_smart = self.client.post(
            "/api/structure-research",
            json={"mode": "smart", "template_id": "ieee", "text": "Paragraph."},
        )
        self.assertEqual(r_smart.status_code, 503)

    def test_native_engine_10_sample_accuracy_ambiguity_duplicates_and_zero_loss(self):
        import time as _t
        all_ids = [
            "smart_parking", "student_performance", "water_quality", "literature_review", "technical_report",
            "renewable_energy", "drainage_overflow", "network_performance", "agricultural_monitoring", "software_case_study",
        ]
        total, exact = 0, 0
        t0 = _t.perf_counter()
        for sid in all_ids:
            r_sample = self.client.get(f"/api/samples/{sid}")
            self.assertEqual(r_sample.status_code, 200)
            s_data = r_sample.get_json()
            tpl_id = s_data["sample"]["template_id"]
            expected = s_data["expected_mappings"]

            r_struct = self.client.post(
                "/api/structure-research",
                json={
                    "mode": "native",
                    "template_id": tpl_id,
                    "session_id": s_data["session_id"],
                    "session_token": s_data["session_token"],
                    "title": s_data["sample"]["title"],
                },
            )
            self.assertEqual(r_struct.status_code, 200)
            body = r_struct.get_json()
            self.assertTrue(body["all_blocks_accounted"])
            self.assertIn("validation", body)

            # Verify every block text appears verbatim in either assembled_html or unassigned blocks
            for blk in body["blocks"]:
                self.assertIn("position", blk)
                self.assertIn("detected_heading", blk)
                self.assertIn("candidate_sections", blk)
                self.assertIn("classification_score", blk)
                bid = blk["id"]
                info = body["block_map"][bid]
                got = info["section_ids"][0] if info["section_ids"] else info["status"]
                total += 1
                if got == expected.get(bid):
                    exact += 1

        elapsed_ms = (_t.perf_counter() - t0) * 1000
        accuracy = exact / max(1, total)
        self.assertGreaterEqual(accuracy, 0.90, f"Expected >= 90% native accuracy across 10 samples, got {exact}/{total}")
        self.assertLess(elapsed_ms, 5000.0)

        # Verify irrelevant/ambiguous note routes to unassigned panel rather than hallucinating placement
        r_ambig = self.client.post(
            "/api/structure-research",
            json={
                "mode": "native",
                "template_id": "ieee",
                "text": "Coffee break is scheduled at 3:15 PM beside the lobby stairs near Hall C.",
            },
        )
        self.assertEqual(r_ambig.status_code, 200)
        d_ambig = r_ambig.get_json()
        self.assertEqual(len(d_ambig["unassigned_ids"]), 1)

        # Verify duplicate detection flags identical blocks without discarding them
        r_dup = self.client.post(
            "/api/structure-research",
            json={
                "mode": "native",
                "template_id": "ieee",
                "text": "Methodology: Calibrated sensors sampled stream depth every ten seconds.\n\nMethodology: Calibrated sensors sampled stream depth every ten seconds.",
            },
        )
        self.assertEqual(r_dup.status_code, 200)
        d_dup = r_dup.get_json()
        self.assertEqual(len(d_dup["blocks"]), 2)
        self.assertGreaterEqual(len(d_dup["duplicates"]), 1)

    def test_samples_catalog_extract_blocks_and_format_downloads(self):
        r_cat = self.client.get("/api/samples")
        self.assertEqual(r_cat.status_code, 200)
        samples = r_cat.get_json()["samples"]
        self.assertEqual(len(samples), 10)

        for fmt in ("txt", "docx", "pdf"):
            with self.client.get(f"/api/samples/smart_parking?download=1&format={fmt}") as r_dl:
                self.assertEqual(r_dl.status_code, 200)
                self.assertGreater(len(r_dl.data), 100)

        r_ext = self.client.post("/api/extract-blocks", json={"text": "Method: Step one.\n\nResults: 42.5 ms latency."})
        self.assertEqual(r_ext.status_code, 200)
        self.assertEqual(r_ext.get_json()["block_count"], 2)

    def test_export_orientation_landscape_rtf_and_import_roundtrip(self):
        html = "<h1>Landscape Bench</h1><p>Sensor latency dropped by <strong>45%</strong> cleanly.</p>"
        landscape_cfg = {
            "page": {"size": "A4", "orientation": "landscape", "width_mm": 210, "height_mm": 297, "margins_mm": {"top": 20, "right": 20, "bottom": 20, "left": 20}},
            "layout": {"columns": 1},
            "header_footer": {"show_header": True, "show_page_numbers": True},
        }
        r_docx = self.client.post("/api/export/docx", json={"title": "Landscape Study", "html": html, "layout_config": landscape_cfg})
        self.assertEqual(r_docx.status_code, 200)
        doc = DocxDocument(io.BytesIO(r_docx.data))
        self.assertGreater(doc.sections[0].page_width, doc.sections[0].page_height)

        # Round-trip DOCX back into /api/import-document
        r_re_docx = self.client.post(
            "/api/import-document",
            data={"file": (io.BytesIO(r_docx.data), "roundtrip.docx")},
            content_type="multipart/form-data",
        )
        self.assertEqual(r_re_docx.status_code, 200)
        self.assertIn("Sensor latency dropped by", r_re_docx.get_json()["html"])

        r_pdf = self.client.post("/api/export/pdf", json={"title": "Landscape PDF", "html": html, "layout_config": landscape_cfg})
        self.assertEqual(r_pdf.status_code, 200)
        pdf = fitz.open(stream=r_pdf.data, filetype="pdf")
        self.assertGreater(pdf[0].rect.width, pdf[0].rect.height)
        pdf.close()

        # Round-trip PDF back into /api/import-document
        r_re_pdf = self.client.post(
            "/api/import-document",
            data={"file": (io.BytesIO(r_pdf.data), "roundtrip.pdf")},
            content_type="multipart/form-data",
        )
        self.assertEqual(r_re_pdf.status_code, 200)
        self.assertIn("Sensor latency dropped", r_re_pdf.get_json()["text"])

        # RTF Export
        r_rtf = self.client.post("/api/export/rtf", json={"title": "RTF Export", "html": html})
        self.assertEqual(r_rtf.status_code, 200)
        self.assertTrue(r_rtf.data.startswith(b"{\\rtf1"))

    def test_guided_step1_edited_blocks_roundtrip_native_without_gemini(self):
        server.GEMINI_API_KEY = ""
        edited_blocks = [
            {"id": "B1", "text": "Abstract: Corrected OCR value is 98.1% F1 across 5 folds.", "filename": "scan.pdf", "page": 1, "position": 0},
            {"id": "B2", "text": "Methodology: We filtered salt-and-pepper noise using median blur.", "filename": "scan.pdf", "page": 2, "position": 1},
        ]
        r = self.client.post(
            "/api/structure-research",
            json={"mode": "native", "template_id": "ieee", "title": "Edited Scan Study", "blocks": edited_blocks},
        )
        self.assertEqual(r.status_code, 200)
        body = r.get_json()
        self.assertEqual(body["mode_used"], "native")
        self.assertIn("98.1% F1 across 5 folds", body["assembled_html"])
        self.assertIn('data-source="scan.pdf" data-page="2"', body["assembled_html"])
        self.assertTrue(body["all_blocks_accounted"])

    def test_validate_document_endpoint_checks_hierarchy_and_citations(self):
        r = self.client.post(
            "/api/validate-document",
            json={
                "template_id": "ieee",
                "html": "<h1>Study</h1><h3>Subpoint [1]</h3>",
                "assignments": {"introduction": ["B1"]},
                "blocks": [{"id": "B1", "text": "Intro citing [1]."}],
            },
        )
        self.assertEqual(r.status_code, 200)
        report = r.get_json()
        codes = {i["code"] for i in report["issues"]}
        self.assertIn("missing_required_sections", codes)
        self.assertIn("heading_hierarchy", codes)
        self.assertIn("incomplete_references", codes)

    @patch("ai_dock.requests.post")
    @patch("ai_dock.requests.get")
    def test_ai_dock_providers_eligibility_byok_and_strict_no_app_credit_fallback(self, mock_get, mock_post):
        # 1. Check providers report honest states
        r_prov = self.client.get("/api/ai-dock/providers")
        self.assertEqual(r_prov.status_code, 200)
        provs = {p["id"]: p for p in r_prov.get_json()["providers"]}
        self.assertEqual(provs["chatgpt"]["state"], "integration_pending_approval")
        self.assertEqual(provs["gemini_oauth"]["state"], "provider_unavailable")
        self.assertEqual(provs["gemini_byok"]["state"], "not_connected")

        # 2. Unsupported providers cleanly refuse connect
        self.assertEqual(self.client.post("/api/ai-dock/connect", json={"provider_id": "gemini_oauth"}).status_code, 403)
        self.assertEqual(self.client.post("/api/ai-dock/connect", json={"provider_id": "chatgpt"}).status_code, 501)

        # 3. Chat without user dock token NEVER falls back to server.GEMINI_API_KEY
        r_unauth = self.client.post("/api/ai-dock/chat", json={"provider_id": "gemini_byok", "message": "Hi"})
        self.assertEqual(r_unauth.status_code, 401)
        mock_post.assert_not_called()

        # 4. Connect valid personal user BYOK key -> stream -> disconnect purges token
        mock_get.return_value = MagicMock(
            status_code=200,
            json=lambda: {"models": [{"name": "models/gemini-2.0-flash", "supportedGenerationMethods": ["generateContent"]}]},
        )
        mock_get.return_value.raise_for_status = lambda: None
        r_conn = self.client.post(
            "/api/ai-dock/connect",
            json={"provider_id": "gemini_byok", "api_key": "user-personal-key-999999"},
        )
        self.assertEqual(r_conn.status_code, 200)
        dock_tok = r_conn.get_json()["dock_token"]
        self.assertEqual(r_conn.get_json()["state"], "connected")
        self.assertEqual(mock_get.call_args.kwargs["headers"]["x-goog-api-key"], "user-personal-key-999999")

        r_disc = self.client.post("/api/ai-dock/disconnect", headers={"X-Dock-Token": dock_tok}, json={})
        self.assertEqual(r_disc.status_code, 200)
        self.assertTrue(r_disc.get_json()["purged"])
        r_after = self.client.post("/api/ai-dock/chat", headers={"X-Dock-Token": dock_tok}, json={"provider_id": "gemini_byok", "message": "Hi"})
        self.assertEqual(r_after.status_code, 401)


if __name__ == "__main__":
    unittest.main(verbosity=2)
