"""One privacy-safe stream for HTTP, parser and application events."""
import atexit
from contextvars import ContextVar
from datetime import datetime, timezone
import hashlib
import json
import logging
import os
import re
import secrets
import sys
import time
import traceback

import psutil

request_id = ContextVar("request_id", default="-")
started = ContextVar("request_started", default=None)
_boot = time.monotonic()
_sampled_at = 0
_process = None
_worker = os.getenv("RESEARCH_JOB_WORKER") == "1"
_log = logging.getLogger("researchai")


def correlation(value):
    return value if re.fullmatch(r"(?:[a-fA-F0-9]{16,32}|[a-fA-F0-9]{8}(?:-[a-fA-F0-9]{4}){3}-[a-fA-F0-9]{12})", value or "") else secrets.token_hex(12)


def template_name(value):
    from templates_library import TEMPLATES
    return value if isinstance(value, str) and value in TEMPLATES else "custom"


class EventFormatter(logging.Formatter):
    def __init__(self, structured):
        super().__init__()
        self.structured = structured

    def format(self, record):
        # Never interpolate arbitrary log messages, exception text, source lines or locals.
        data = dict(timestamp=datetime.fromtimestamp(record.created, timezone.utc).isoformat(timespec="milliseconds"),
                    severity=record.levelname, module=record.module,
                    event=getattr(record, "event_name", "runtime.diagnostic"),
                    request_id=request_id.get(), duration_ms=getattr(record, "elapsed", 0))
        data.update(getattr(record, "metrics", {}))
        if record.exc_info and record.exc_info[0]:
            data["error_type"] = record.exc_info[0].__name__
            data["traceback"] = [f"{frame.name}:{frame.lineno}" for frame in
                                 traceback.extract_tb(record.exc_info[2], limit=-12)]
        if self.structured:
            return json.dumps(data, separators=(",", ":"))
        prefix = f"{data.pop('timestamp')} {data.pop('severity')} {data.pop('module')} {data.pop('event')}"
        return prefix + " " + " ".join(f"{key}={value}" for key, value in data.items())


def event(name, *, level=logging.INFO, since=None, exc=False, **fields):
    if not _log.isEnabledFor(level):
        return
    start = since if since is not None else started.get()
    duration = round((time.monotonic() - start) * 1000, 2) if start is not None else 0
    _log.log(level, name, exc_info=exc, stacklevel=2,
             extra={"event_name":name, "metrics":fields, "elapsed":duration})


def configure():
    level = os.getenv("LOG_LEVEL", "INFO").upper()
    if level not in {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}:
        level = "INFO"
    structured = os.getenv("LOG_FORMAT", "json" if os.getenv("RENDER") else "console").lower() == "json"
    root = logging.getLogger()
    handler = next((h for h in root.handlers if getattr(h, "structura_stream", False)), None)
    if handler is None:
        # Worker stdout is reserved for parser output. StreamHandler flushes after every record.
        handler = logging.StreamHandler(sys.stderr if _worker else sys.stdout)
        handler.structura_stream = True
        logging.basicConfig(handlers=[handler], level=level, force=True)
        atexit.register(event, "worker.shutdown" if _worker else "server.shutdown", since=_boot)
    handler.setFormatter(EventFormatter(structured))
    root.setLevel(level)
    # Werkzeug access lines contain literal paths and query strings. Flask emits route patterns below.
    logging.getLogger("werkzeug").setLevel(logging.WARNING)
    logging.getLogger("waitress").setLevel(logging.WARNING)
    logging.captureWarnings(True)


def classification_stats(assembled):
    return dict(
        assigned=sum(len(ids or []) for ids in (assembled.get("assignments") or {}).values()),
        unassigned=len(assembled.get("unassigned_ids") or []),
        ambiguous=len(assembled.get("ambiguous_ids") or []),
        duplicates=len(assembled.get("duplicates") or []),
    )


def monitor():
    global _sampled_at, _process
    now = time.monotonic()
    if now - _sampled_at < 60:
        return
    _sampled_at = now
    try:
        if _process is None or _process.pid != os.getpid():
            _process = psutil.Process()
        event("process.sample", rss_bytes=_process.memory_info().rss,
              cpu_percent=_process.cpu_percent(interval=None), pid=os.getpid())
    except (psutil.Error, OSError):
        event("process.unavailable", level=logging.DEBUG)


def begin_request(req, g):
    g.structura_started = time.monotonic()
    incoming = req.headers.get("X-Request-Id", "").strip()
    # Preserve the public request-ID contract. Use an opaque correlation key
    # for free-form client IDs so user-supplied names never enter logs.
    if re.fullmatch(r"[A-Za-z0-9._-]{8,48}", incoming):
        g.request_id = incoming
        key = correlation(incoming)
        if key != incoming:
            key = hashlib.sha256(incoming.encode("ascii")).hexdigest()[:24]
    else:
        g.request_id = key = correlation(None)
    g.log_tokens = (request_id.set(key), started.set(g.structura_started))
    event("api.start", level=logging.DEBUG)


def finish_request(req, response):
    route = req.url_rule.rule if req.url_rule else "/api/unknown"
    status = response.status_code
    level = logging.ERROR if status >= 500 else logging.WARNING if status >= 400 else logging.INFO
    method = req.method if req.method in {"GET","POST","PUT","DELETE","HEAD","OPTIONS","PATCH"} else "OTHER"
    event("api.response", level=level, method=method, route=route, status=status)
    if route.startswith("/api/export/") and method == "POST":
        event("export.complete" if status < 400 else "export.failed", level=level,
              format=route.rsplit("/", 1)[-1], status=status)
    if route == "/api/pulse/feedback" and method == "POST":
        event("feedback.submission", level=level, status=status, saved=status == 201)
    if method == "POST" and route in {"/api/upload-multi","/api/import-document","/api/import-template"}:
        event("upload.complete" if status < 400 else "upload.failed", level=level, status=status)
    monitor()


def end_request(g):
    tokens = g.pop("log_tokens", None)
    if tokens:
        request_id.reset(tokens[0])
        started.reset(tokens[1])
