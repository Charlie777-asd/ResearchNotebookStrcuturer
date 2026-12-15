"""No browser, credentials or network required. Exercise the production admission path."""
import io
import os
import time
import unittest
from service_case import ServiceCase
from unittest.mock import patch

import fitz

from research_jobs import ParseJobs
import server


class DeploymentTests(ServiceCase):
    def setUp(self):
        self.client = server.app.test_client()
        self.enterContext(patch.dict(os.environ, RESEARCH_MAX_QUEUED_JOBS="0"))
        self.jobs = ParseJobs()
        self.enterContext(patch("server.PARSE_JOBS", self.jobs))
        self.enterContext(patch.dict(os.environ, {
            "RESEARCH_REQUIRE_JOBS": "1", "RESEARCH_JOB_WORKER": "0",
            "RESEARCH_JOB_MEMORY_MB": "300", "RESEARCH_SERVICE_MEMORY_MB": "430",
            "RESEARCH_MAX_PDF_PAGES": "24", "RESEARCH_PDF_WORK_UNITS": "32",
            "STRUCTURA_PULSE_ENABLED": "0", "STRUCTURA_SEMANTIC_CPU_THREADS": "1",
        }))
        self.addCleanup(self.close_jobs)

    def close_jobs(self):
        with self.jobs.lock:
            self.jobs._close_worker()
            for job in list(self.jobs.jobs.values()):
                self.jobs._discard(job)

    def test_cors_and_no_credentials(self):
        origin = server.ALLOWED_ORIGINS[0]
        for method, path in (("POST","/api/jobs/upload"), ("GET","/api/jobs/a/status"),
                             ("DELETE","/api/jobs/a/status"), ("GET","/api/jobs/a/result"),
                             ("POST","/api/export/docx"), ("POST","/api/pulse/feedback")):
            r = self.client.options(path, headers={"Origin":origin,
                "Access-Control-Request-Method":method,
                "Access-Control-Request-Headers":"Content-Type, X-Job-Token"})
            self.assertEqual(r.status_code, 200)
            self.assertEqual(r.headers["Access-Control-Allow-Origin"], origin)
            self.assertIn(method, r.headers["Access-Control-Allow-Methods"])
            self.assertIn("X-Job-Token", r.headers["Access-Control-Allow-Headers"])
            self.assertNotIn("Access-Control-Allow-Credentials", r.headers)
        r = self.client.get("/api/health",headers={"Origin":origin+".invalid"})
        self.assertNotIn("Access-Control-Allow-Origin",r.headers)
        self.assertEqual(r.headers["Cache-Control"], "no-store")
        self.assertFalse(r.json["pulse"]["enabled"])

    def test_busy_limits_and_recovery(self):
        for endpoint in ("upload-multi","import-document","import-template","structure-research"):
            self.assertEqual(self.client.post("/api/"+endpoint).status_code,409)
        with patch.object(self.jobs,"start"):
            start = self.client.post("/api/jobs/structure",json={"template_id":"ieee"}).json
            for route in ("jobs/upload","jobs/structure","export/pdf","structure-preview"):
                r = self.client.post("/api/"+route,json={})
                self.assertEqual(r.status_code,429)
                self.assertIn("Retry-After",r.headers)
            self.assertEqual(self.client.get("/api/health").status_code,200)
            path = "/api/jobs/"+start["id"]+"/status"
            self.assertEqual(self.client.delete(path).status_code,404)
            self.assertEqual(self.client.delete(path,headers={"X-Job-Token":start["token"]}).status_code,200)
        with patch.object(server.app, "config", server.app.config.copy()):
            server.app.config["MAX_CONTENT_LENGTH"] = 10
            r = self.client.post("/api/jobs/upload",data={"files":(io.BytesIO(b"TEST"),"unit.txt")})
            self.assertEqual(r.status_code,413)
        self.assertIsNone(self.jobs.active)
        with patch("research_jobs.service_memory_bytes",return_value=420000000):
            self.assertEqual(self.client.post("/api/export/pdf",json={}).status_code,413)
        self.assertIsNone(self.jobs.active)
        with patch("server.service_memory_bytes",return_value=420000000):
            self.assertEqual(self.client.post("/api/structure-preview",json={}).status_code,503)
        self.assertFalse(self.jobs.foreground)

    def parsed(self, response):
        self.assertEqual(response.status_code,202)
        job = response.json
        path = "/api/jobs/"+job["id"]
        headers = {"X-Job-Token":job["token"]}
        deadline = time.monotonic()+90
        while time.monotonic()<deadline:
            status = self.client.get(path+"/status",headers=headers).json
            if status["state"] in ("ready","failed","cancelled"):
                break
            time.sleep(.1)
        self.assertEqual(status["state"],"ready",status.get("code"))
        with self.client.get(path+"/result",headers=headers) as response:
            self.assertEqual(response.status_code,200)
            return response.json

    def test_worker_limit_stops_process_and_releases_capacity(self):
        with patch.dict(os.environ, RESEARCH_JOB_MEMORY_MB="1"):
            result = self.client.post("/api/export/pdf", json={"html": "<p>small</p>"})
            self.assertEqual(result.status_code, 413)
            self.assertIn("memory limit", result.json["error"])
        self.assertIsNone(self.jobs.active)
        self.assertIsNone(self.jobs.worker)

    def test_production_worker_and_editable_exports(self):
        with fitz.open() as pdf:
            for _ in range(3):
                pdf.new_page().insert_text((50,70),"The experiment recorded 150 observations in a local trial.")
            payload = pdf.tobytes()
        result = self.parsed(self.client.post("/api/jobs/upload",
            data={"files":(io.BytesIO(payload),"probe.pdf")}))
        self.assertEqual(result["files"][0]["pages"],3)
        doc = self.parsed(self.client.post("/api/jobs/structure",
            json={"template_id":"ieee","blocks":result["blocks"]}))
        self.assertIn("150", doc["assembled_html"])
        for fmt, magic in (("pdf",b"%PDF"),("docx",b"PK"),("rtf",br"{\rtf")):
            with self.client.post("/api/export/"+fmt,json={"html":doc["assembled_html"]}) as r:
                self.assertEqual(r.status_code,200)
                self.assertTrue(r.data.startswith(magic))
                self.assertIn("attachment",r.headers["Content-Disposition"])
        with self.client.post("/api/export/docx",json={"html":"<p>Proof</p>", "editor_bridge":True}) as r:
            self.assertEqual(r.status_code,200)
            self.assertTrue(r.json["docx"].startswith("UEs"))
        self.assertIsNone(self.jobs.active)
