"""Synthetic capacity, scan preservation and job isolation checks."""
import base64
import io
import os
import time
import unittest
from service_case import ServiceCase
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

import fitz
from PIL import Image

import server
from research_jobs import ParseJobs
from research_engine.extraction.pdf_extractor import extract_pdf


def scanned_pdf(count, mixed=False):
    with fitz.open() as pdf:
        pictures = []
        for i in range(count):
            page = pdf.new_page(width=300, height=400)
            if mixed and i == 1:
                page.insert_text((25, 100), "Independent digital observation.")
                continue
            data = io.BytesIO()
            Image.new("RGB", (900, 1200), (40+i, 100, 130)).save(data, "JPEG")
            pictures.append(data.getvalue())
            page.insert_image(page.rect, stream=pictures[-1])
        return pdf.tobytes(), pictures


class Capacity(ServiceCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {
            "RESEARCH_JOB_WORKER":"0", "RESEARCH_REQUIRE_JOBS":"1", "MAX_SESSIONS":"20",
            "RESEARCH_MAX_PDF_PAGES":"100", "RESEARCH_PDF_WORK_UNITS":"auto",
            "RESEARCH_SERVICE_MEMORY_MB":"430", "RESEARCH_JOB_MEMORY_MB":"250",
            "RESEARCH_JOB_RESULT_MB":"16", "STRUCTURA_PULSE_ENABLED":"0",
        }))
        self.enterContext(patch.dict(os.environ, RESEARCH_MAX_QUEUED_JOBS="0"))
        self.jobs = ParseJobs()
        self.enterContext(patch.object(server, "PARSE_JOBS", self.jobs))
        self.enterContext(patch.object(server, "MAX_UPLOAD_FILES", 20))
        self.client = server.app.test_client()

    def tearDown(self):
        with self.jobs.lock:
            self.jobs._close_worker()
            for timer in (self.jobs.session_timer, self.jobs.idle_timer):
                if timer:
                    timer.cancel()
            for job in list(self.jobs.jobs.values()):
                self.jobs._discard(job)
            if self.jobs.session_dir:
                self.jobs.session_dir.cleanup()

    def parsed(self, start, expected=200):
        self.assertEqual(start.status_code, 202)
        ticket = start.json
        url = "/api/jobs/" + ticket["id"]
        headers = {"X-Job-Token": ticket["token"]}
        job = self.jobs.get(ticket["id"], ticket["token"])
        deadline = time.monotonic() + 80
        while not job.finished and time.monotonic() < deadline:
            time.sleep(.04)
        self.assertEqual(job.state, "ready", job.error_code)
        self.assertEqual(self.client.get(url+"/result").status_code, 404)
        with self.client.get(url+"/result", headers=headers) as response:
            self.assertEqual(response.status_code, expected)
            return response.json

    def test_scan_images_reused_and_session_survives_worker_restart(self):
        raw, original = scanned_pdf(7)
        upload = self.parsed(self.client.post("/api/jobs/upload", data={"files":(io.BytesIO(raw),"scan.pdf")}))
        self.assertEqual(upload["files"][0]["metadata"]["pdf_type"], "image-only")
        self.assertEqual(upload["total_words"], 0)
        self.assertEqual([b["page"] for b in upload["blocks"]], list(range(1,8)))
        self.assertEqual([base64.b64decode(b["image_data"].split(",")[1]) for b in upload["blocks"]], original)
        with self.jobs.lock:
            self.jobs._close_worker()
        url = "/api/session/" + upload["session_id"]
        self.assertNotEqual(self.client.get(url, headers={"X-Session-Token":"wrong"}).status_code, 200)
        restored = self.client.get(url, headers={"X-Session-Token":upload["session_token"]})
        self.assertEqual(restored.json["blocks"], upload["blocks"])
        draft = self.parsed(self.client.post("/api/jobs/structure", json={
            "template_id":"general", "mode":"auto", "blocks":upload["blocks"], "reuse_input_images":True}))
        self.assertEqual([b["input_image_index"] for b in draft["blocks"]], list(range(7)))
        self.assertFalse(any(b.get("image_data") for b in draft["blocks"]))
        self.assertEqual(draft["assembled_html"].count("data:image/jpeg"), 7)
        imported = self.parsed(self.client.post("/api/jobs/import",data={"file":(io.BytesIO(raw),"scan.pdf")}))
        self.assertEqual(imported["html"].count("data:image/jpeg"), 7)
        self.assertFalse(imported["text"])
        for path in self.jobs._session_root().iterdir():
            os.utime(path, (1, 1))
        self.assertEqual(self.client.get(url, headers={"X-Session-Token":upload["session_token"]}).status_code, 404)

    def test_mixed_and_composite_pages(self):
        raw, _ = scanned_pdf(3, mixed=True)
        result = extract_pdf(raw)
        self.assertEqual(result["metadata"]["pdf_type"], "mixed")
        self.assertIn("Independent", result["text"])
        self.assertEqual([b["page"] for b in result["elements"] if b.get("image_data")], [1,3])
        with fitz.open(stream=raw, filetype="pdf") as pdf:
            pdf[0].draw_line((20,10),(250,320),width=4)
            marked = extract_pdf(pdf.tobytes())
        self.assertNotEqual(result["elements"][0]["image_data"], marked["elements"][0]["image_data"])

    def test_serial_admission_same_name_order_and_retry(self):
        with ThreadPoolExecutor(max_workers=8) as pool:
            contenders = list(pool.map(lambda _:self.jobs.reserve("upload"), range(8)))
        accepted = [j for j in contenders if j]
        self.assertEqual(len(accepted), 1)
        self.jobs.abandon(accepted[0])
        items = [(io.BytesIO(f"Reading {i} from this station.".encode()), "same.txt") for i in range(20)]
        data = self.parsed(self.client.post("/api/jobs/upload",data={"files":items}))
        self.assertEqual([b["source_index"] for b in data["blocks"]],list(range(1,21)))
        self.assertEqual(len(set(b["id"] for b in data["blocks"])),20)
        rejected = self.client.post("/api/jobs/upload", data={"files":[(io.BytesIO(b"x"),"same.txt") for _ in range(21)]})
        self.assertEqual(rejected.status_code,400)
        self.assertIsNone(self.jobs.active)
        bad = self.parsed(self.client.post("/api/jobs/structure",data=b"{broken",content_type="application/json"),400)
        self.assertIn("JSON",bad["error"])
        ok = self.parsed(self.client.post("/api/jobs/structure",json={"text":"Pasted trial. A measured value of 17.2."}))
        self.assertIn("17.2",ok["assembled_html"])

    def test_twenty_sessions_refresh_and_isolate(self):
        urls = []
        for i in range(20):
            data = self.parsed(self.client.post("/api/jobs/upload", data={
                "files": (io.BytesIO(f"Measurement {i} from a private sample.".encode()),"note.txt")}))
            urls.append(("/api/session/"+data["session_id"], {"X-Session-Token":data["session_token"]}))
        self.assertEqual(len(list(self.jobs._session_root().iterdir())), 20)
        for i, (url, headers) in enumerate(urls):
            session = self.client.get(url, headers=headers)
            self.assertEqual(session.status_code, 200)
            self.assertIn(f"Measurement {i} ", session.json["text"])
        self.assertNotEqual(self.client.get(urls[0][0], headers=urls[1][1]).status_code, 200)
        self.client.get(urls[0][0], headers=urls[0][1])
        self.parsed(self.client.post("/api/jobs/upload",data={"files":(io.BytesIO(b"Next trial."),"next.txt")}))
        self.assertEqual(len(list(self.jobs._session_root().iterdir())), 20)
        self.assertEqual(self.client.get(urls[0][0], headers=urls[0][1]).status_code, 200)

    def test_limit_rejection_releases_slot_and_preserves_retry(self):
        with patch.object(server, "UPLOAD_BYTES", 8):
            result = self.client.post("/api/jobs/upload",data={
                "files":[(io.BytesIO(b"12345"),"a.txt"), (io.BytesIO(b"67890"),"b.txt")]})
        self.assertEqual(result.status_code, 413)
        self.assertIsNone(self.jobs.active)
        with fitz.open() as doc:
            for _ in range(101):
                doc.new_page()
            data = doc.tobytes()
        rejected = self.parsed(self.client.post("/api/jobs/upload",data={"files":(io.BytesIO(data),"too-many.pdf")}),400)
        self.assertIn("100", rejected["error"])
        result = self.parsed(self.client.post("/api/jobs/upload",data={"files":(io.BytesIO(b"retry"),"ok.txt")}))
        self.assertEqual(result["blocks"][0]["text"],"retry")

    def test_analysis_then_structuring_in_release_fallback(self):
        # Render builds do not contain the optional local model weights.
        with patch.dict(os.environ, {"STRUCTURA_SEMANTIC_MODEL_DIR":str(self.jobs._session_root() / "absent")}):
            data = self.parsed(self.client.post("/api/jobs/upload",data={
                "files":(io.BytesIO(b"Digital measurements showed 17.2 units."),"source.txt")}))
            payload = {"template_id":"general", "session_id":data["session_id"]}
            headers = {"X-Session-Token":data["session_token"]}
            for route in ("structure-preview", "analyze", "quality-score"):
                with self.client.post("/api/"+route, json=payload, headers=headers) as response:
                    self.assertEqual(response.status_code, 200, route)
                    self.assertTrue(response.json)
            draft = self.parsed(self.client.post("/api/jobs/structure",json=payload,headers=headers))
            self.assertIn("17.2",draft["assembled_html"])
