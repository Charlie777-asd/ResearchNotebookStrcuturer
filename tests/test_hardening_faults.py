"""Production hardening, security, and fault-injection tests."""

from __future__ import annotations

import io
import zipfile
import unittest
from unittest.mock import patch

import numpy as np

from research_engine.config import PULSE_CONFIG, STRUCTURA_PULSE_ENABLED
from research_engine.extraction.docx_extractor import MAX_DOCX_ENTRIES, extract_docx
from research_engine.request_validation import parse_json_object, validate_layout_config
from research_engine.retrieval.semantic_index import SemanticIndex
from research_jobs import ParseJobs
from server import app


def _make_docx_zip(entries: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, data in entries.items():
            zf.writestr(name, data)
    return buf.getvalue()


class HardeningAndFaultInjectionTests(unittest.TestCase):
    def setUp(self):
        self.client = app.test_client()

    def test_pulse_disabled_and_security_headers(self):
        self.assertFalse(STRUCTURA_PULSE_ENABLED)
        self.assertFalse(PULSE_CONFIG["enabled"])
        resp = self.client.get("/api/health", headers={"X-Request-Id": "audit-req-01"})
        self.assertEqual(resp.status_code, 200)
        data = resp.get_json()
        self.assertEqual(data["status"], "ok")
        self.assertFalse(data["pulse"]["enabled"])
        self.assertEqual(data["pulse"]["status"], "disabled")
        self.assertEqual(resp.headers.get("X-Request-Id"), "audit-req-01")
        self.assertEqual(resp.headers.get("X-Content-Type-Options"), "nosniff")
        self.assertEqual(resp.headers.get("X-Frame-Options"), "SAMEORIGIN")

    def test_docx_corrupted_zip_slip_xxe_macro_and_entry_limits(self):
        empty_res = extract_docx(b"", "empty.docx")
        self.assertFalse(empty_res["ok"])

        bad_res = extract_docx(b"not-a-zip-stream", "broken.docx")
        self.assertFalse(bad_res["ok"])

        slip = _make_docx_zip({
            "word/document.xml": b"<w:document/>",
            "../../evil.txt": b"pwn",
        })
        slip_res = extract_docx(slip, "slip.docx")
        self.assertFalse(slip_res["ok"])
        self.assertIn("Unsafe archive path", slip_res["error"])

        macro = _make_docx_zip({
            "word/document.xml": b"<w:document/>",
            "word/vbaProject.bin": b"MZ...",
        })
        macro_res = extract_docx(macro, "macro.docm")
        self.assertFalse(macro_res["ok"])
        self.assertIn("Macro-enabled", macro_res["error"])

        xxe = _make_docx_zip({
            "word/document.xml": b'<?xml version="1.0"?><!DOCTYPE foo [<!ENTITY xxe SYSTEM "file:///etc/passwd">]><w:document/>',
        })
        xxe_res = extract_docx(xxe, "xxe.docx")
        self.assertFalse(xxe_res["ok"])
        self.assertIn("Unsafe XML entity", xxe_res["error"])

        many_entries = {"word/document.xml": b"<w:document/>"}
        for i in range(MAX_DOCX_ENTRIES + 2):
            many_entries[f"custom/{i}.txt"] = b"x"
        many_res = extract_docx(_make_docx_zip(many_entries), "bomb.docx")
        self.assertFalse(many_res["ok"])
        self.assertIn("maximum entry limit", many_res["error"])

    def test_mixed_source_upload_preserves_valid_and_reports_corrupt(self):
        resp = self.client.post(
            "/api/upload-multi",
            data={
                "files": [
                    (io.BytesIO(b"The experiment measured 42.5 mg/L yield across 3 trials."), "valid_notes.txt"),
                    (io.BytesIO(b"corrupt-pdf-bytes"), "broken.pdf"),
                ]
            },
            content_type="multipart/form-data",
        )
        self.assertEqual(resp.status_code, 200)
        payload = resp.get_json()
        self.assertTrue(payload["blocks"])
        self.assertTrue(any(b["filename"] == "valid_notes.txt" for b in payload["blocks"]))
        files = {f["filename"]: f for f in payload.get("files", [])}
        self.assertEqual(files["valid_notes.txt"]["status"], "ok")
        self.assertEqual(files["broken.pdf"]["status"], "error")

    def test_semantic_index_missing_model_and_dimension_mismatch_fallback(self):
        idx = SemanticIndex()
        idx.fit(["We measured stomatal conductance in maize leaves under drought stress."])
        scores = idx.score_query("stomatal conductance in maize")
        self.assertEqual(len(scores), 1)
        with patch.object(idx._encoder, "encode_query", return_value=np.ones((1, 999), dtype=np.float32)):
            fallback = idx.score_query("mismatch")
        self.assertEqual(fallback, [0.0])

    def test_request_validation_nesting_and_layout_bounds(self):
        nested = "{" * 70 + '"a":1' + "}" * 70
        with self.assertRaises(ValueError):
            parse_json_object(nested)
        with self.assertRaises(ValueError):
            validate_layout_config({"page": {"width_mm": float("nan")}})
        with self.assertRaises(ValueError):
            validate_layout_config({"page": {"width_mm": 150, "margins_mm": {"left": 70, "right": 70}}})

    def test_sanitized_internal_error_hides_raw_exception(self):
        prev_testing = app.testing
        prev_prop = app.config.get("PROPAGATE_EXCEPTIONS")
        app.testing = False
        app.config["PROPAGATE_EXCEPTIONS"] = False
        try:
            with patch("server.validate_structured_document", side_effect=RuntimeError("SECRET_TOKEN_SHOULD_NOT_LEAK")):
                resp = self.client.post("/api/validate-document", json={"template_id": "ieee", "blocks": [], "html": "<p>Test</p>"})
            self.assertEqual(resp.status_code, 500)
            body = resp.get_json()
            self.assertEqual(body["code"], "internal_error")
            self.assertTrue(body.get("request_id"))
            self.assertNotIn("SECRET_TOKEN_SHOULD_NOT_LEAK", str(body))
        finally:
            app.testing = prev_testing
            if prev_prop is None:
                app.config.pop("PROPAGATE_EXCEPTIONS", None)
            else:
                app.config["PROPAGATE_EXCEPTIONS"] = prev_prop

    def test_parse_jobs_cancellation_and_cleanup(self):
        jobs = ParseJobs()
        job = jobs.reserve("pdf")
        self.assertIsNotNone(job)
        jobs.cancel_job(job)
        self.assertTrue(job.cancel.is_set())
        self.assertEqual(job.state, "cancelled")
        self.assertIsNone(jobs.active)
        jobs._discard(job)
        self.assertNotIn(job.id, jobs.jobs)


if __name__ == "__main__":
    unittest.main()
