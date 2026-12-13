"""One bounded parser worker for the single-instance server."""

from dataclasses import dataclass, field
from contextlib import suppress
import json
import os
from pathlib import Path
import logging
import secrets
import subprocess
import sys
from tempfile import TemporaryDirectory
import threading
import time
from contextvars import copy_context
from observability import event, request_id

import psutil


def service_memory_bytes(worker_rss=0):
    """Include the web process and, in containers, the Gunicorn master and siblings."""
    rss = psutil.Process().memory_info().rss + worker_rss
    if sys.platform == "linux":
        for folder, usage, maximum, inactive in (
            ("/sys/fs/cgroup", "memory.current", "memory.max", "inactive_file"),
            ("/sys/fs/cgroup/memory", "memory.usage_in_bytes", "memory.limit_in_bytes", "total_inactive_file"),
        ):
            try:
                root = Path(folder)
                # Ignore an unlimited host cgroup on a developer machine.
                if int((root / maximum).read_text()) > 1024**3:
                    continue
                stats = dict(line.split() for line in (root / "memory.stat").read_text().splitlines())
                return max(rss, int((root / usage).read_text()) - int(stats.get(inactive, 0)))
            except (OSError, ValueError):
                continue
    return rss


@dataclass
class ParseJob:
    kind: str
    directory: TemporaryDirectory
    token: str = field(default_factory=lambda:secrets.token_urlsafe(24))
    id: str = field(default_factory=lambda:secrets.token_hex(16))
    state: str = "starting"
    error: str = ""
    error_code: str = ""
    started: float = field(default_factory=time.monotonic)
    finished: float = 0
    peak_rss_bytes: int = 0
    peak_service_bytes: int = 0
    response_headers: dict = field(default_factory=dict)
    dispatched: bool = False
    cancel: threading.Event = field(default_factory=threading.Event)

    @property
    def path(self):
        return Path(self.directory.name)


class ParseJobs:
    def __init__(self):
        self.lock = threading.Lock()
        self.active = None
        self.foreground = False
        self.jobs = {}
        self.worker = None
        self.retiring = False
        self.idle_timer = None

    def _discard(self, job):
        if self.jobs.get(job.id) is job and job.finished:
            try:
                job.directory.cleanup()
            except OSError:
                return
            self.jobs.pop(job.id, None)

    def reserve(self, kind):
        with self.lock:
            now = time.monotonic()
            for job in list(self.jobs.values()):
                if job.finished and (now-job.finished > 600 or len(self.jobs)>=4):
                    self._discard(job)
            if self.active or self.foreground or len(self.jobs)>=4:
                return None
            job = ParseJob(kind, TemporaryDirectory(prefix="researchai-job-"))
            self.jobs[job.id] = self.active = job
            return job

    def start_foreground(self):
        with self.lock:
            if self.active or self.foreground:
                return False
            if not self._close_worker():
                return False
            self.foreground = True
            return True

    def release_foreground(self):
        with self.lock:
            self.foreground = False

    def cancel_job(self, job):
        with self.lock:
            job.cancel.set()
            if job.state in ("starting", "queued", "running", "ready"):
                job.state = "cancelled"
                job.error = "Processing cancelled. Retry when ready."
                job.error_code = "cancelled"
                # The runner owns admission until the worker stops and its
                # staged files are cleared. A retry cannot reuse a dying worker.
                if self.active is not job or not job.dispatched:
                    job.finished = job.finished or time.monotonic()
                if self.active is job and not job.dispatched:
                    self.active = None
            try:
                (job.path / "result.json").unlink(missing_ok=True)
            except OSError:
                pass

    def abandon(self, job):
        with self.lock:
            job.finished = time.monotonic()
            self.active = None
            self._discard(job)

    def get(self, job_id, token):
        with self.lock:
            job = self.jobs.get(job_id)
            if job and job.finished and time.monotonic()-job.finished > 600:
                self._discard(job)
                return None
            return job if job and token and secrets.compare_digest(job.token,token) else None

    def snapshot(self, job):
        with self.lock:
            state, error, code = job.state, job.error, job.error_code
            elapsed = round(1000*((job.finished or time.monotonic())-job.started))
        try:
            progress = json.loads((job.path/"progress.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            progress = {"stage":"Starting parser"}
        return {"id":job.id,"state":state,"progress":progress,"elapsed_ms":elapsed,
                "peak_rss_bytes":job.peak_rss_bytes, **({"error":error,"code":code} if error else {})}

    def start(self, job):
        with self.lock:
            if self.active is not job or job.cancel.is_set() or job.dispatched:
                return
            job.dispatched = True
            threading.Thread(target=copy_context().run, args=(self._run, job), daemon=True).start()

    def run_export(self, job):
        # Keep the public export response synchronous, but run its renderer
        # in the same monitored worker and admission slot as uploads.
        self._run(job)
        return self.open_result(job)

    def _checkout_worker(self):
        with self.lock:
            if self.idle_timer:
                self.idle_timer.cancel()
                self.idle_timer = None
            if self.retiring or not self.worker or self.worker.poll() is not None:
                if not self._close_worker():
                    raise OSError("Previous parser is still stopping")
                env = {**os.environ,"RESEARCH_JOB_WORKER":"1","OPENBLAS_NUM_THREADS":"1",
                       "OMP_NUM_THREADS":"1","MKL_NUM_THREADS":"1","PYTHONUNBUFFERED":"1","PYTHONIOENCODING":"utf-8"}
                env.pop("STRUCTURA_PULSE_SERVICE_ROLE_KEY", None)
                self.worker = subprocess.Popen(
                    [sys.executable,"-u","-m","research_job_worker","--serve",str(os.getpid())],
                    stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=None, env=env)
                # Structured events flush directly to inherited stderr. Discard noisy parser stdout.
            return self.worker

    def _close_worker(self):
        # Keep a failed termination out of circulation and retry it at admission.
        if self.idle_timer:
            self.idle_timer.cancel()
            self.idle_timer = None
        worker = self.worker
        if not worker:
            return True
        self.retiring = True
        if worker.poll() is None:
            try:
                for child in psutil.Process(worker.pid).children(recursive=True):
                    try:
                        child.kill()
                    except psutil.Error:
                        continue
            except psutil.Error:
                pass
            with suppress(OSError):
                worker.kill()
        try:
            worker.wait(timeout=5)
        except (OSError, subprocess.TimeoutExpired):
            return False
        if worker.stdin:
            with suppress(OSError):
                worker.stdin.close()
        self.worker = None
        self.retiring = False
        return True

    def _expire_worker(self, worker):
        with self.lock:
            if self.active is None and self.worker is worker:
                self._close_worker()

    def _run(self, job):
        state, error = "failed", "Processing failed. The original file is still available for retry."
        error_code = "worker_failed"
        worker = None
        try:
            if job.cancel.is_set():
                state, error = "cancelled", "Processing cancelled. Retry when ready."
                error_code = "cancelled"
                return
            service_limit = int(os.environ.get("RESEARCH_SERVICE_MEMORY_MB","0")) * 1000000
            if service_limit and service_memory_bytes() + 64000000 >= service_limit:
                state, error, error_code = "failed", "Service memory limit reached. Retry shortly.", "resource_limit"
                return
            worker = self._checkout_worker()
            with self.lock:
                if not job.cancel.is_set():
                    job.state = "running"
            deadline = time.monotonic() + int(os.environ.get("RESEARCH_JOB_SECONDS","300"))
            limit = int(os.environ.get("RESEARCH_JOB_MEMORY_MB","390"))*1000000
            worker.stdin.write((json.dumps([str(job.path), job.kind, request_id.get()])+"\n").encode("ascii"))
            worker.stdin.flush()
            while worker.poll() is None:
                if job.cancel.wait(.075 if service_limit else .22):
                    state, error = "cancelled", "Processing cancelled. Retry when ready."
                    error_code = "cancelled"
                    break
                if time.monotonic() >= deadline:
                    stage = self.snapshot(job)["progress"].get("stage","Processing")
                    error = f"Processing timed out during {stage.lower()}. Your source is available to retry."
                    error_code = "deadline"
                    break
                try:
                    process = psutil.Process(worker.pid)
                    memory = process.memory_info().rss
                    for child in process.children(recursive=True):
                        try:
                            memory += child.memory_info().rss
                        except psutil.NoSuchProcess:
                            continue
                    job.peak_rss_bytes = max(job.peak_rss_bytes,memory)
                    if service_limit:
                        job.peak_service_bytes = max(job.peak_service_bytes, service_memory_bytes(memory))
                    if memory > limit or (service_limit and job.peak_service_bytes >= service_limit):
                        error = "Processing reached the memory limit. Try fewer pages or a smaller file."
                        error_code = "resource_limit"
                        break
                except psutil.NoSuchProcess:
                    pass
                if all((job.path/name).is_file() for name in ("result.json","status.json")):
                    if job.cancel.is_set():
                        state, error = "cancelled", "Processing cancelled. Retry when ready."
                        error_code = "cancelled"
                    else:
                        state, error = "ready", ""
                    break
        except (OSError, ValueError, psutil.Error):
            event("job.failed", level=logging.ERROR, exc=True, kind=job.kind)
        finally:
            if job.cancel.is_set():
                state, error = "cancelled", "Processing cancelled. Retry when ready."
                error_code = "cancelled"
            if state != "ready":
                with self.lock:
                    if self.worker is worker:
                        self._close_worker()
            try:
                for file in job.path.iterdir():
                    retained = {"result.json","status.json","progress.json"} if state == "ready" else {"progress.json"}
                    if file.name not in retained:
                        file.unlink(missing_ok=True)
            except OSError:
                pass  # The expiry handler retries cleanup after open handles close.
            with self.lock:
                if job.cancel.is_set():
                    state, error = "cancelled", "Processing cancelled. Retry when ready."
                    error_code = "cancelled"
                job.state, job.error, job.finished = state, error, time.monotonic()
                job.error_code = error_code if error else ""
                if self.active is job:
                    self.active = None
                if state == "ready" and self.worker is worker:
                    idle_seconds = 10 if service_limit else 90
                    self.idle_timer = threading.Timer(idle_seconds,self._expire_worker,args=(worker,))
                    self.idle_timer.daemon = True
                    self.idle_timer.start()
            event("job.finished", since=job.started, kind=job.kind, state=state, peak_rss_bytes=job.peak_rss_bytes,
                  peak_service_bytes=job.peak_service_bytes, code=job.error_code,
                  level=logging.INFO if state == "ready" else logging.WARNING)
            timer = threading.Timer(600,self.expire,args=(job,))
            timer.daemon = True
            timer.start()

    def expire(self, job):
        with self.lock:
            self._discard(job)

    def open_result(self, job):
        """Pin a result before admission or expiry can unlink its pathname."""
        with self.lock:
            if self.jobs.get(job.id) is not job or job.state != "ready":
                return None
            try:
                metadata = json.loads((job.path/"status.json").read_text(encoding="utf-8"))
                status = metadata["status"]
                job.response_headers = metadata.get("headers", {})
                if not isinstance(status,int) or not 200 <= status <= 599:
                    return None
                return (job.path/"result.json").open("rb"), status
            except (OSError, ValueError, TypeError, KeyError):
                return None
