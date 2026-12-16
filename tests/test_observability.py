"""Check correlation and the boundary between user input and event metadata."""
import io
import json
import logging
import os
import unittest
from unittest.mock import patch

import observability as obs
import server


class EventTests(unittest.TestCase):
    def setUp(self):
        root = logging.getLogger()
        self.out = io.StringIO()
        handler = next(h for h in root.handlers if getattr(h, "structura_stream", False))
        for target, key, value in ((handler, "stream", self.out), (handler, "formatter", obs.EventFormatter(True))):
            p = patch.object(target, key, value)
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(root.setLevel, root.level)
        root.setLevel(logging.DEBUG)
        self.client = server.app.test_client()

    def records(self):
        self.assertNotIn("PRIVATE", self.out.getvalue())
        return [json.loads(line) for line in self.out.getvalue().splitlines()]

    def test_upload_and_traceback(self):
        with patch.dict(os.environ, {"RESEARCH_REQUIRE_JOBS":"0"}):
            response = self.client.post("/api/upload-multi?query=PRIVATE", data={
                "files": (io.BytesIO(b"PRIVATE material about a synthetic test. " * 5), "PRIVATE.txt")
            }, headers={"Authorization":"Bearer PRIVATE", "X-Request-Id":"PRIVATE"})
        self.assertEqual(response.status_code, 200)
        trace = response.headers["X-Request-Id"]
        self.assertNotEqual(trace, "PRIVATE")
        self.assertEqual(obs.request_id.get(), "-")
        try:
            raise ValueError("PRIVATE")
        except ValueError:
            obs.event("test.error", level=logging.ERROR, exc=True)
        logging.getLogger("thirdparty").warning("PRIVATE")
        records = self.records()
        result = [e for e in records if e["event"] == "api.response"]
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["route"], "/api/upload-multi")
        self.assertTrue(result[0]["duration_ms"] >= 0)
        self.assertEqual(result[0]["request_id"], trace)
        extracted = next(e for e in records if e["event"] == "extraction.complete")
        self.assertEqual(extracted["request_id"], trace)
        self.assertEqual(extracted["format"], "txt")
        self.assertTrue(any(e.get("traceback") and e["error_type"]=="ValueError" for e in records))

    def test_frontend_feedback_and_exports(self):
        self.assertEqual(self.client.post("/api/events/editor",json={
            "action":"template_switched","previous":"ieee","template":"PRIVATE","text":"PRIVATE"
        }).status_code, 204)
        self.assertEqual(self.client.post("/api/events/editor", json={"action":"PRIVATE"}).status_code,400)
        with patch("pulse_api._settings",return_value=("PRIVATE","PRIVATE")), patch("pulse_api._allow",return_value=True), patch("pulse_api._insert",side_effect=OSError("PRIVATE")):
            self.assertEqual(self.client.post("/api/pulse/feedback",json={
                "name":"PRIVATE","rating":4,"comment":"PRIVATE PRIVATE"}).status_code,502)
        self.assertEqual(self.client.post("/api/export/rtf",json={"title":"PRIVATE","html":"PRIVATE"}).status_code,200)
        events = {r["event"]:r for r in self.records()}
        self.assertEqual(events["frontend.template_switched"]["template"], "custom")
        self.assertEqual(events["feedback.submission"]["status"], 502)
        self.assertIn("supabase.failed",events)
        self.assertEqual(events["export.complete"]["format"],"rtf")

    def test_levels_and_one_handler(self):
        root = logging.getLogger()
        for level in ("DEBUG","INFO","WARNING","ERROR","CRITICAL"):
            with patch.dict(os.environ, LOG_LEVEL=level, LOG_FORMAT="console"):
                obs.configure()
                obs.configure()
                obs.event("test.level", level=getattr(logging,level))
        self.assertEqual(self.out.getvalue().count("test.level"),5)
        self.assertEqual(sum(bool(getattr(h,"structura_stream",False)) for h in root.handlers),1)
