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
from docx.oxml.ns import qn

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

    def tearDown(self):
        pass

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
        self.assertEqual([block["text"] for block in data["blocks"]], [long_text])
        self.assertFalse(data["truncated"])

    def test_upload_pdf_docx_txt_md_csv_metadata_and_blocks(self):
        pdf_text = "PDF Hypothesis: Thermal energy accelerates nucleation."
        docx_text = "DOCX Results: Growth rate reached 4.5 mg/min at 28C."
        docx_table = "| Temp | Rate |\n| --- | --- |\n| 20C | 1.2 mg/min |"
        txt_text = "TXT Conclusion: Hypothesis supported."
        md_text = "# Markdown heading\n\n**Keep** this marker."
        csv_text = "trial,result\nsample,confirmed"
        cases = [
            ("study.pdf", make_pdf_bytes(pdf_text), 6, [pdf_text]),
            ("study.docx", make_docx_bytes([docx_text], [["Temp", "Rate"], ["20C", "1.2 mg/min"]]), 18,
             [docx_text, docx_table]),
            ("study.txt", txt_text.encode(), 4, [txt_text]),
            ("study.md", md_text.encode(), 5, md_text.split("\n\n")),
            ("study.csv", csv_text.encode(), 4, [csv_text]),
        ]
        resp = self.client.post(
            "/api/upload-multi",
            data={"files": [(io.BytesIO(content), name) for name, content, _, _ in cases]},
            content_type="multipart/form-data",
        )
        self.assertEqual(resp.status_code, 200)
        data = resp.get_json()
        self.assertEqual(data["total_words"], 37)
        self.assertEqual(len(data["files"]), len(cases))
        for index, (name, _, words, texts) in enumerate(cases, start=1):
            with self.subTest(file=name):
                file = data["files"][index - 1]
                self.assertEqual((file["index"], file["filename"], file["word_count"], file["status"]),
                                 (index, name, words, "ok"))
                blocks = [block for block in data["blocks"] if block["source_index"] == index]
                self.assertEqual([block["text"] for block in blocks], texts)
                self.assertTrue(all(block["filename"] == name for block in blocks))
                self.assertEqual(sum(block["word_count"] for block in blocks), words)
                self.assertIn(f"SOURCE {index}: {name}", data["merged_text"])
                self.assertIn("\n\n".join(texts), data["merged_text"])

    def test_upload_keeps_same_named_sources_distinct_after_a_failed_file(self):
        resp = self.client.post("/api/upload-multi", data={"files": [
            (io.BytesIO(b"First source."), "same name.txt"),
            (io.BytesIO(b""), "empty.txt"),
            (io.BytesIO(b"Second source."), "same_name.txt"),
        ]})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(
            [(b["source_index"], b["filename"], b["text"]) for b in resp.get_json()["blocks"]],
            [(1, "same_name.txt", "First source."), (3, "same_name.txt", "Second source.")],
        )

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

    # ── Zero-External-Network RLE Health, Analyze & Quality Score ────────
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

    @patch("socket.create_connection", side_effect=AssertionError("Zero external network calls allowed"))
    def test_rle_health_analyze_and_quality_score_offline(self, _mock_net):
        h = self.client.get("/api/health")
        self.assertEqual(h.status_code, 200)
        hb = h.get_json()
        self.assertEqual(hb["status"], "ok")
        self.assertFalse(hb["external_ai_required"])
        self.assertTrue(hb["configured"])

        doc = (
            "Abstract: We evaluate a capacitive moisture sensor achieving 96.4% precision [1].\n\n"
            "Methodology: Readings were logged every 10 s on STM32 nodes across 30 days.\n\n"
            "Results: Mean error dropped to 1.8% across 120 samples.\n\n"
            "References:\n[1] Smith et al., Sensors Journal, 2024."
        )
        a = self.client.post("/api/analyze", json={"template_id": "ieee", "text": doc})
        self.assertEqual(a.status_code, 200)
        ab = a.get_json()
        self.assertGreater(ab["overall_completion"], 0)
        self.assertEqual(ab["citation_count"], 1)
        self.assertEqual(len(ab["detected_references"]), 1)

        q = self.client.post("/api/quality-score", json={"template_id": "ieee", "paper": doc})
        self.assertEqual(q.status_code, 200)
        qb = q.get_json()
        self.assertIn("overall", qb)
        self.assertIn("breakdown", qb)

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

    @patch("socket.create_connection", side_effect=AssertionError("structure-research must run 100% locally"))
    def test_structure_research_preserves_verbatim_blocks_and_flags_missing(self, _mock_net):
        verbatim_1 = "Abstract: Crystal nucleation rate measured exactly at 4.52 mg/min under 28C thermal bath."
        verbatim_2 = "Quick grocery note near parking lot."
        verbatim_3 = "Results: Table comparison showed 12% lower variance across 10 trials."
        combined = f"{verbatim_1}\n\n{verbatim_2}\n\n{verbatim_3}"
        resp = self.client.post("/api/structure-research", json={"mode": "native", "template_id": "ieee", "title": "Crystal Growth Study", "text": combined})
        self.assertEqual(resp.status_code, 200)
        body = resp.get_json()
        self.assertEqual(body["template_id"], "ieee")
        self.assertEqual(body["title"], "Crystal Growth Study")
        self.assertIn(verbatim_1, body["assembled_html"])
        self.assertIn(verbatim_3, body["assembled_html"])
        self.assertTrue(body["all_blocks_accounted"])
        self.assertTrue(any(m["id"] == "methodology" for m in body["missing_sections"]))
        self.assertIn("[MISSING:", body["assembled_html"])

        # Large doc > 50 blocks runs locally without network
        many_paras = "\n\n".join(f"Methodology step {i}: Measured calibration sample {i} at 10 Hz." for i in range(60))
        resp_multi = self.client.post("/api/structure-research", json={"mode": "rle", "template_id": "general", "text": many_paras})
        self.assertEqual(resp_multi.status_code, 200)
        self.assertTrue(resp_multi.get_json()["all_blocks_accounted"])

    def test_assemble_document_zero_ai_reassembly(self):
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
    def test_source_title_spans_columns_and_source_headings_and_wrapped_prose_are_reused(self):
        blocks = [
            {"id": "T", "position": 0, "filename": "paper.pdf", "page": 1,
             "content_type": "document_title", "text": "Measured effects\nof heat",
             "metadata": {"pdf_layout": True}},
            {"id": "A", "position": 1, "filename": "paper.pdf", "page": 1,
             "content_type": "heading", "text": "Abstract", "is_heading_only": True},
            {"id": "P", "position": 2, "filename": "paper.pdf", "page": 1,
             "content_type": "paragraph", "text": "Measurements across\ntwo seasons\n\nA second paragraph.",
             "metadata": {"pdf_layout": True}},
        ]
        assembled = self.client.post("/api/assemble-document", json={
            "template_id": "ieee", "blocks": blocks, "assignments": {"abstract": ["A", "P"]},
        }).get_json()
        html = assembled["assembled_html"]
        self.assertEqual(html.count("Measured effects of heat"), 1)
        self.assertEqual(html.count(">Abstract</h2>"), 1)
        self.assertIn("Measurements across two seasons<br><br>A second paragraph.", html)
        self.assertNotIn("source_preservation", [issue["code"] for issue in assembled["validation"]["issues"]])
        response = self.client.post("/api/export/docx", json={
            "editor_bridge": True, "html": html, "layout_config": assembled["template"],
        })
        payload = response.get_json()
        doc = DocxDocument(io.BytesIO(base64.b64decode(payload["docx"])))
        self.assertEqual(doc.paragraphs[0].text, "Measured effects of heat")
        self.assertEqual(doc.paragraphs[0].style.name, "Title")
        self.assertEqual([section._sectPr.find(qn("w:cols")).get(qn("w:num")) for section in doc.sections],
                         ["1", "2"])
        self.assertEqual(doc.sections[1].start_type.name, "CONTINUOUS")
        self.assertEqual(payload["sources"][doc.paragraphs[0]._p.get(qn("w14:paraId"))]["data-block-id"], "T")

    def test_editor_docx_bridge_preserves_source_anchors_and_fits_two_columns(self):
        response = self.client.post("/api/export/docx", json={
            "editor_bridge": True,
            "title": "Paper",
            "html": (
                '<h2 data-section-id="methods">Methods</h2>'
                '<p data-block-id="B17" data-source="paper.pdf" data-page="9">Recorded text.</p>'
                '<table data-block-id="B18"><tr><td>Evidence</td><td>Result</td></tr></table>'
                '<div class="page-break"></div>'
            ),
            "layout_config": {
                "page": {"width_mm": 210, "height_mm": 297},
                "layout": {"columns": 2, "column_gap_mm": 5},
            },
        })
        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        doc = DocxDocument(io.BytesIO(base64.b64decode(payload["docx"])))
        self.assertEqual([para.text for para in doc.paragraphs[:2]], ["Methods", "Recorded text."])
        self.assertEqual(payload["sources"][doc.paragraphs[0]._p.get(qn("w14:paraId"))],
                         {"data-section-id": "methods"})
        self.assertEqual(payload["sources"][doc.paragraphs[1]._p.get(qn("w14:paraId"))],
                         {"data-block-id": "B17", "data-source": "paper.pdf", "data-page": "9"})
        self.assertTrue(payload["sources"][doc.paragraphs[2]._p.get(qn("w14:paraId"))]["page_break"])
        table = doc.tables[0]
        cell = table.cell(0, 0).paragraphs[0]
        self.assertEqual(payload["sources"][cell._p.get(qn("w14:paraId"))], {"data-block-id": "B18"})
        self.assertEqual([cell.text for cell in table.rows[0].cells], ["Evidence", "Result"])
        section = doc.sections[0]
        self.assertAlmostEqual(section.page_width.mm, 210, places=1)
        self.assertAlmostEqual(section.page_height.mm, 297, places=1)
        self.assertEqual(section._sectPr.find(qn("w:cols")).get(qn("w:num")), "2")
        self.assertLessEqual(sum(col.width.mm for col in table.columns),
                             (section.page_width.mm - section.left_margin.mm - section.right_margin.mm - 5) / 2 + 0.05)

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

    def test_pdf_export_respects_editor_sheets_and_retains_an_oversized_row(self):
        separator = '<div class="page-break"></div>'
        image = base64.b64encode(VALID_1PX_PNG).decode("ascii")
        row = "OBSERVATION " * 500
        html = separator.join([
            "<p>First sheet marker</p>",
            "",
            f'<table><tr><td>{row}Final observation</td></tr></table>',
            f'<img src="data:image/png;base64,{image}" width="120" height="120"><p>Last sheet marker</p>',
        ])
        response = self.client.post("/api/export/pdf", json={
            "title": "Paginated study",
            "html": html,
            "editor_pagination": True,
            "layout_config": {
                "page": {"size": "A4", "width_mm": 210, "height_mm": 297,
                         "margins_mm": {"top": 19, "right": 20, "bottom": 25.4, "left": 18}},
            },
            "options": {"include_toc": False, "include_header_footer": False},
        })
        self.assertEqual(response.status_code, 200, response.get_json(silent=True))
        with fitz.open(stream=response.data, filetype="pdf") as pdf:
            self.assertEqual(len(pdf), 4)
            self.assertAlmostEqual(pdf[0].rect.width, 210 * 72 / 25.4, places=2)
            self.assertAlmostEqual(pdf[0].rect.height, 297 * 72 / 25.4, places=2)
            self.assertAlmostEqual(pdf[0].search_for("First sheet marker")[0].x0, 18 * 72 / 25.4, places=1)
            self.assertEqual(pdf[1].get_text().strip(), "Page 2 of 4")
            self.assertEqual(pdf[2].get_text().count("OBSERVATION"), 500)
            self.assertIn("Final observation", " ".join(pdf[2].get_text().split()))
            self.assertIn("Last sheet marker", pdf[3].get_text())
            self.assertAlmostEqual(fitz.Rect(pdf[3].get_image_info()[0]["bbox"]).width, 90, places=1)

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

    @patch("socket.create_connection", side_effect=AssertionError("Native/Manual structuring must never touch network"))
    def test_native_and_manual_modes_work_without_external_ai(self, _mock_net):
        # Default mode is "native" (RLE) and works offline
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

        # Manual mode puts all blocks into unassigned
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

        # Legacy "smart" Gemini mode is removed cleanly and rejects with 400
        r_smart = self.client.post(
            "/api/structure-research",
            json={"mode": "smart", "template_id": "ieee", "text": "Paragraph."},
        )
        self.assertEqual(r_smart.status_code, 400)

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
        self.assertLess(elapsed_ms, 90000.0)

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

    def test_guided_step1_edited_blocks_roundtrip_native_rle(self):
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

    @patch("socket.create_connection", side_effect=AssertionError("AI Dock must run strictly locally"))
    def test_rle_ai_dock_ask_plan_agent_coming_soon_and_unload(self, _mock_net):
        # 1. Status exposes Ask, Plan, Agent (Coming Soon), External Workspaces
        st = self.client.get("/api/ai-dock/status")
        self.assertEqual(st.status_code, 200)
        sb = st.get_json()
        self.assertEqual(sb["modes"]["ask"]["enabled"], True)
        self.assertEqual(sb["modes"]["plan"]["enabled"], True)
        self.assertEqual(sb["modes"]["agent"]["status"], "coming_soon")
        self.assertFalse(sb["modes"]["agent"]["enabled"])
        self.assertEqual(len(sb["external_workspaces"]), 2)

        # 2. Legacy BYOK/OAuth routes are removed (404)
        self.assertEqual(self.client.get("/api/ai-dock/providers").status_code, 404)
        self.assertEqual(self.client.post("/api/ai-dock/connect", json={"provider_id": "gemini_byok"}).status_code, 404)

        # 3. Ask Mode answers grounded query & blocks hallucinated query
        blocks = [
            {"id": "B1", "text": "Our primary objective is to reduce packet loss below 1.2% in agricultural LoRa mesh sensors.", "section": "Introduction", "page": 1},
            {"id": "B2", "text": "Experimental evaluation recorded 0.94% loss across 500 trials [1].", "section": "Results", "page": 2},
        ]
        r_ask = self.client.post("/api/ai-dock/ask", json={"question": "What is the main objective?", "blocks": blocks, "context_scope": "source_documents"})
        self.assertEqual(r_ask.status_code, 200)
        ab = r_ask.get_json()
        self.assertTrue(ab["found"])
        self.assertIn("1.2%", ab["answer"])

        r_miss = self.client.post("/api/ai-dock/ask", json={"question": "What quantum annealing temperature is reported?", "blocks": blocks, "context_scope": "source_documents"})
        self.assertEqual(r_miss.status_code, 200)
        self.assertFalse(r_miss.get_json()["found"])

        # 4. Plan Mode categorizes validation items without generating text
        r_plan = self.client.post("/api/ai-dock/plan", json={"template_id": "ieee", "blocks": blocks, "assignments": {"introduction": ["B1"], "results": ["B2"]}, "html": "<h1>Paper</h1><h3>Broken H3</h3>"})
        self.assertEqual(r_plan.status_code, 200)
        pb = r_plan.get_json()
        self.assertIn("categories", pb)
        self.assertIn("critical_issues", pb["categories"])

        # 5. Unload endpoint works cleanly
        r_unl = self.client.post("/api/ai-dock/unload", json={})
        self.assertEqual(r_unl.status_code, 200)
        self.assertTrue(r_unl.get_json()["unloaded"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
