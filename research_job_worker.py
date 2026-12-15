"""Run Flask ingest and structuring handlers in an isolated worker subprocess.

Protocol (owned by research_jobs.ParseJobs):
  - Supervisor sends one JSON line per job on stdin: [absolute_folder, kind, request_id, session_auth]
  - For upload/import/template the supervisor has already staged the files in
    the folder and written input.json: [{"path": staged_name, "filename": orig}]
  - For structure the supervisor wrote the request body verbatim to input.json
  - This worker writes progress.json while running, then result.json and
    status.json ({"status": <http status>}) so the supervisor can terminate
    the job. Job state itself is owned exclusively by the supervisor.
"""

import json
import os
from pathlib import Path
import sys
import threading
import time
import logging
from observability import configure, correlation, event, request_id

import psutil
from research_jobs import ANALYSIS_ROUTES


def _atomic_write(path, data: bytes):
    """Write bytes atomically, recreating the parent dir and retrying.

    The previous implementation only retried tmp.replace() and silently
    dropped progress writes when the temp dir raced with cleanup, which
    surfaced as FileNotFoundError on progress.tmp.
    """
    tmp = path.with_name(path.name + ".tmp")
    last_error = None
    for attempt in range(10):
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            with open(tmp, "wb") as stream:
                stream.write(data)
                stream.flush()
            os.replace(tmp, path)
            return
        except OSError as error:  # FileNotFoundError / PermissionError included
            last_error = error
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
            time.sleep(0.02 * (attempt + 1))
    raise last_error


def write_json(path, value):
    _atomic_write(Path(path), json.dumps(value).encode("utf-8"))


def watch(parent_pid):
    parent = psutil.Process(int(parent_pid))

    def watch_parent():
        while parent.is_running():
            time.sleep(1)
        os._exit(1)

    threading.Thread(target=watch_parent, daemon=True).start()


def run_job(folder, kind, session_auth=()):
    path = Path(folder)
    started = time.monotonic()

    def progress(stage, **info):
        event("worker.stage", since=started, kind=kind, stage=stage)
        try:
            write_json(path / "progress.json", {"stage": stage, **info})
        except OSError as error:  # progress is best-effort; result/status below are not
            event("worker.progress_failed", level=logging.WARNING, exc=True)

    status = 500
    headers = {}
    data = cache_key = None
    try:
        progress("Loading parser")
        from flask import request
        from werkzeug.datastructures import FileStorage, MultiDict
        from server import app

        app.config["RESEARCH_JOB_PROGRESS"] = progress
        manifest = path / "input.json"

        with app.app_context():
            if kind in {"upload", "import", "template"}:
                payload = json.loads(manifest.read_text(encoding="utf-8"))
                progress("Reading sources", files=len(payload))
                endpoint = {
                    "upload": "/api/upload-multi",
                    "import": "/api/import-document",
                    "template": "/api/import-template",
                }[kind]
                field = "files" if kind == "upload" else "file"
                # Ingress already staged these files; dispatch the same route
                # with the staged bytes instead of a second multipart parse.
                uploads = MultiDict()
                streams = []
                try:
                    for item in payload:
                        stream = open(path / item["path"], "rb")
                        streams.append(stream)
                        uploads.add(field, FileStorage(stream, filename=item["filename"]))
                    with app.test_request_context(endpoint, method="POST", headers={"X-Request-Id":request_id.get()}):
                        request.files = uploads
                        response = app.full_dispatch_request()
                finally:
                    for stream in streams:
                        stream.close()
            elif kind == "structure" or kind.startswith("export/") or kind in ANALYSIS_ROUTES:
                progress("Rendering export" if kind.startswith("export/") else "Processing document")
                request_headers = {"X-Request-Id":request_id.get()}
                if session_auth:
                    header, cookie = session_auth
                    if header:
                        request_headers["X-Session-Token"] = header
                    if cookie:
                        request_headers["Cookie"] = "researchai_session_token=" + cookie
                with manifest.open("rb") as body, app.test_request_context(
                    "/api/structure-research" if kind == "structure" else "/api/" + kind, method="POST", input_stream=body, content_length=manifest.stat().st_size, content_type="application/json", headers=request_headers
                ):
                    response = app.full_dispatch_request()
            else:
                raise ValueError(f"Unknown job kind '{kind}'")

        progress("Preparing result")
        export = kind.startswith("export/")
        limit = (32 if export else int(os.environ.get("RESEARCH_JOB_RESULT_MB", "16"))) * 1024**2
        status = response.status_code
        with response, (path / "result.part").open("wb") as output:
            for chunk in response.iter_encoded():
                if output.tell() + len(chunk) > limit:
                    action = "Export" if export else "Draft" if kind == "structure" else "Extracted text and images"
                    data = json.dumps({"error": f"{action} exceeds the {limit // 1024**2} MiB result limit. "
                                      "Compress embedded images or split the document. Your originals are unchanged."}).encode()
                    status = 413
                    break
                output.write(chunk)
        if data is None:
            os.replace(path / "result.part", path / "result.json")
            if status == 200:
                cache_key = getattr(response, "session_cache_key", None)
            if export or kind in ANALYSIS_ROUTES:
                headers = {key: response.headers[key] for key in ("Content-Type", "Content-Disposition")
                           if key in response.headers}
    except Exception:
        # Never leave the job without terminal files: the supervisor would
        # otherwise poll until its deadline. Log the traceback (stderr is
        # inherited by the supervisor process) and write a failed result.
        event("worker.failed", level=logging.ERROR, exc=True, since=started)
        data = json.dumps({"error": "Processing failed in the background parser. Retry when ready."}).encode("utf-8")
        status = 500
        headers = {}

    try:
        if data is not None:
            _atomic_write(path / "result.json", data)
        write_json(path / "status.json", {"status": status, "headers": headers, "session": cache_key})
    except OSError:
        event("worker.failed", level=logging.ERROR, exc=True, since=started)
        raise
    event("worker.complete", since=started, status=status)


def serve(parent_pid):
    watch(parent_pid)
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            folder, kind, *ids = json.loads(line)
            if kind not in ANALYSIS_ROUTES and kind not in ("template", "upload", "import", "structure", "export/pdf", "export/docx", "export/rtf"):
                raise ValueError()
            request_id.set(correlation(ids[0] if ids else None))
        except (ValueError, TypeError):
            event("worker.invalid_input", level=logging.WARNING)
            continue
        run_job(folder, kind, ids[1] if len(ids) > 1 else ())
        del ids, line


if __name__ == "__main__":
    configure()
    if sys.argv[1] == "--serve":
        serve(sys.argv[2])
    else:
        folder, kind, parent = sys.argv[1:]
        watch(parent)
        run_job(folder, kind)
