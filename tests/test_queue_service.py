"""Production-profile acceptance tests with real Flask staging and parser processes."""
import io
import os
import time
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch
import threading

import server
from research_jobs import ParseJobs
from service_case import ServiceCase


class QueueService(ServiceCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, RESEARCH_REQUIRE_JOBS="1", RESEARCH_JOB_WORKER="0",
            RESEARCH_MAX_QUEUED_JOBS="20", RESEARCH_QUEUE_TTL_SECONDS="900", MAX_SESSIONS="20",
            RESEARCH_QUEUE_STORAGE_MB="384", RESEARCH_JOB_MEMORY_MB="250", RESEARCH_SERVICE_MEMORY_MB="430",
            RESEARCH_JOB_RESULT_MB="16", SESSION_TTL_SECONDS="3600", RESEARCH_MAX_PDF_PAGES="100",
            RESEARCH_PDF_WORK_UNITS="auto", OMP_NUM_THREADS="1", OPENBLAS_NUM_THREADS="1"))
        self.jobs = ParseJobs()
        self.enterContext(patch.object(server,"PARSE_JOBS",self.jobs))
        self.client = server.app.test_client()

    def tearDown(self):
        j = self.jobs
        with j.lock:
            j._close_worker()
            if j.session_timer:
                j.session_timer.cancel()
            for job in j.jobs.values():
                if job.expiry:
                    job.expiry.cancel()
                job.directory.cleanup()
            if j.session_dir:
                j.session_dir.cleanup()

    def wait(self, predicate):
        deadline = time.monotonic()+90
        while not predicate() and time.monotonic()<deadline:
            time.sleep(.025)
        self.assertTrue(predicate())

    def test_concurrent_fifo_and_private_replay(self):
        j = self.jobs
        first = j.reserve("structure")
        (first.path/"input.json").write_text('{"text":"Control reading 33.4 units."}')
        barrier = threading.Barrier(22)

        def submit(i):
            barrier.wait(timeout=20)
            return server.app.test_client().post("/api/jobs/upload",
                headers={"X-Submission-Id":format(i+1,"032x")},
                data={"files":(io.BytesIO(("Sample number %d." % i).encode()),"same.txt")})

        with ThreadPoolExecutor(max_workers=22) as pool:
            responses = list(pool.map(submit,range(22)))
        self.assertEqual(sorted(r.status_code for r in responses), [202]*20+[429]*2)
        self.assertEqual(len(j.waiting),20)
        expected = [first]+list(j.waiting)
        for i,response in enumerate(responses):
            if response.status_code==202:
                replay = self.client.post("/api/jobs/upload",headers={"X-Submission-Id":format(i+1,"032x")})
                self.assertEqual(replay.json,response.json)
        for position, job in enumerate(expected[1:],1):
            self.assertEqual(j.snapshot(job)["queue_position"],position)
            for action in ("status","result"):
                url = "/api/jobs/"+job.id+"/"+action
                headers = {"X-Job-Token":first.token}
                self.assertEqual(self.client.get(url,headers=headers).status_code,404)
                if action=="status":
                    self.assertEqual(self.client.delete(url,headers=headers).status_code,404)
        self.assertFalse(j.start_foreground())
        self.assertEqual(self.client.post("/api/export/pdf",json={}).status_code,429)
        self.assertEqual(self.client.get("/api/health").status_code,200)
        j.start(first)
        self.wait(lambda:first.finished)
        self.assertGreater(j.snapshot(expected[-1])["eta_seconds"],0)
        self.wait(lambda:expected[-1].finished)
        self.assertTrue(all(job.state=="ready" for job in expected), [job.error_code for job in expected])
        for a,b in zip(expected,expected[1:]):
            self.assertLessEqual(a.finished,b.running_since)
        for i, r in enumerate(responses):
            if r.status_code!=202:
                continue
            with self.client.get("/api/jobs/"+r.json["id"]+"/result", headers={"X-Job-Token":r.json["token"]}) as result:
                self.assertEqual(result.status_code,200)
                self.assertEqual(result.json["blocks"][0]["text"],"Sample number %d." % i)
        print("MEASURE active=1 queued=20 rejected=2 worker_bytes=%d service_bytes=%d" % (
            max(job.peak_rss_bytes for job in expected),max(job.peak_service_bytes for job in expected)),flush=True)

    def test_no_duplicate_while_staging_or_running(self):
        j = self.jobs
        self.assertTrue(j.start_foreground())
        barrier = threading.Barrier(8)
        def reserve(_):
            barrier.wait(timeout=20)
            return j.admit("upload", 500, "unique-private-digest")
        with ThreadPoolExecutor(max_workers=8) as pool:
            attempts = list(pool.map(reserve, range(8)))
        self.assertEqual(sum(not replay for _, replay in attempts),1)
        self.assertEqual(len(j.waiting),1)
        job = j.waiting[0]
        j.start(job)
        self.assertEqual(j.admit("upload",500,"unique-private-digest"),(job, True))
        self.assertIsNone(j.get(job.id, "é"))
        self.assertEqual(j.admit("structure",500,"unique-private-digest"),(None, True))
        self.assertIsNone(j.snapshot(job)["eta_seconds"])
        j.cancel_job(job)
        j.release_foreground()
        self.assertFalse(job.path.exists())

    def test_bounded_storage_and_cleanup(self):
        j = self.jobs
        self.assertTrue(j.start_foreground())
        size = 50*1024**2
        block = b"a"*1024**2
        for _ in range(5):
            import tempfile
            with tempfile.TemporaryFile() as source:
                for _ in range(50):
                    source.write(block)
                source.seek(0)
                r = self.client.post("/api/jobs/upload",data={"files":(source,"same.txt")})
                self.assertEqual(r.status_code,202)
        paths = [job.path for job in j.waiting]
        staged = sum(x.stat().st_size for p in paths for x in p.iterdir())
        self.assertGreaterEqual(staged,size*5)
        self.assertIsNone(j.admit("upload",size)[0])
        self.assertTrue(all(j.snapshot(job)["state"]=="queued" for job in j.waiting))
        for job in list(j.waiting):
            j.cancel_job(job)
        self.assertFalse(any(p.exists() for p in paths))
        print("MEASURE staged_bytes=%d uploads=5 sixth_rejected=true remaining=0" % staged,flush=True)
        with patch("research_jobs.shutil.disk_usage") as disk:
            disk.return_value.free = 63*1024**2
            self.assertIsNone(j.reserve("upload"))
        self.assertIsNotNone(j.reserve("upload"))

    def test_maximum_page_count_in_production_worker(self):
        import fitz
        with fitz.open() as pdf:
            for i in range(100):
                pdf.new_page().insert_text((65,105), "Field reading %d reported %d unique units." % (i+1,i*19+17))
            payload = pdf.tobytes()
        ticket = self.client.post("/api/jobs/upload",data={"files":(io.BytesIO(payload),"readings.pdf")})
        self.assertEqual(ticket.status_code,202)
        job = self.jobs.get(ticket.json["id"],ticket.json["token"])
        self.wait(lambda:job.finished)
        self.assertEqual(job.state,"ready",job.error_code)
        with self.client.get("/api/jobs/"+job.id+"/result",headers={"X-Job-Token":job.token}) as response:
            self.assertEqual(response.status_code,200)
            data = response.json
            self.assertEqual(data["files"][0]["pages"],100)
            self.assertIn("1898 unique units",data["merged_text"])
        print("MEASURE pages=100 worker_bytes=%d service_bytes=%d" % (
            job.peak_rss_bytes,job.peak_service_bytes),flush=True)

    def test_expire_cancel_crash_timeout_and_recovery(self):
        j = self.jobs
        stalled = j.reserve("upload")
        def start():
            r = self.client.post("/api/jobs/structure",json={"text":"Reading of 23 units."})
            self.assertEqual(r.status_code,202)
            return j.get(r.json["id"],r.json["token"])
        cancelled, expired, crashed = start(),start(),start()
        j.cancel_job(cancelled)
        j._expire_waiting(expired)
        self.assertEqual(expired.error_code,"queue_expired")
        self.assertFalse(expired.path.exists() or cancelled.path.exists())
        j._expire_waiting(stalled)
        self.wait(lambda:crashed.state=="running")
        j.worker.kill()
        self.wait(lambda:crashed.finished)
        self.assertEqual(crashed.error_code,"worker_failed")
        for name,value,code in (("RESEARCH_JOB_SECONDS","0","deadline"),("RESEARCH_JOB_MEMORY_MB","1","resource_limit")):
            with patch.dict(os.environ,{name:value}):
                job = start()
                self.wait(lambda:job.finished)
                self.assertEqual(job.error_code,code)
                self.assertIsNone(j.worker)
        retry = start()
        r = self.client.post("/api/export/rtf",headers={"Prefer":"respond-async"},json={"html":"<p>Reading</p>"})
        self.assertEqual(r.status_code,202)
        export = j.get(r.json["id"],r.json["token"])
        self.assertEqual(j.snapshot(export)["queue_position"],1)
        self.wait(lambda:export.finished)
        self.assertEqual(retry.state,"ready")
        with self.client.get("/api/jobs/"+export.id+"/result",headers={"X-Job-Token":export.token}) as response:
            self.assertEqual(response.mimetype,"application/rtf")
            self.assertIn(b"Reading",response.data)
