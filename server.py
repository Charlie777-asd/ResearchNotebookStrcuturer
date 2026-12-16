#!/usr/bin/env python3
"""
Research Notebook Structurer – Independent Backend Server
Powered by Research Language Engine (RLE) via Flask (Zero External AI API Dependency)
"""

import json, re, io, os, sys, uuid, time, secrets, hashlib, hmac, threading, base64, socket, logging, html as html_mod
from collections import OrderedDict
from datetime import datetime
from html.parser import HTMLParser

from flask import Flask, request, jsonify, Response, stream_with_context, send_from_directory, send_file
from flask_cors import CORS
from werkzeug.exceptions import RequestEntityTooLarge, BadRequest
from werkzeug.utils import secure_filename

from observability import configure, event, begin_request, finish_request, end_request, template_name, classification_stats

# ── Load .env ────────────────────────────────────────────────────────────────
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
ENV_PATH = os.path.join(BASE_DIR, ".env")
ENV_LOADED = False
try:
    from dotenv import load_dotenv
    if os.path.exists(ENV_PATH) and os.getenv("RESEARCH_JOB_WORKER") != "1":
        ENV_LOADED = load_dotenv(ENV_PATH, override=False)
except ImportError:
    pass

configure()
_engine_start = time.monotonic()
event("engine.initializing")
from templates_library import list_templates, get_template
from native_classifier import (
    classify_source_blocks_native,
    detect_block_heading,
    validate_structured_document,
)
import ai_dock
from samples_library import list_samples, get_sample, get_sample_file_path
from structuring_engine import (
    extract_source_blocks,
    classify_source_blocks_manual,
    assemble_structured_document,
)
from research_engine.extraction import (
    extract_pdf,
    extract_docx,
    extract_text_format,
    is_tesseract_available,
)
from research_engine.extraction.text_extractor import _strip_rtf
from research_engine.structuring.document_builder import (
    is_structured_source,
    preserve_document,
)
from research_engine.intelligence.keyword_extractor import extract_keywords
from research_engine.intelligence.summarizer import extractive_summarize
from research_engine.preprocessing.language_metadata import extract_document_metadata
from research_engine.structuring.reference_mapper import analyze_references
from research_jobs import ANALYSIS_ROUTES, ParseJobs, service_memory_bytes, session_key
from pathlib import Path
from research_engine.config import BGE_ONNX_PATH, BGE_TOKENIZER_PATH


# ── Optional Document Parsers ────────────────────────────────────────────────
try:
    import fitz  # PyMuPDF
    PDF_OK = True
except ImportError:
    PDF_OK = False

try:
    from docx import Document as DocxDocument
    DOCX_OK = True
except ImportError:
    DOCX_OK = False

PARSE_JOBS = ParseJobs()

event("engine.imported", since=_engine_start, pdf=PDF_OK, docx=DOCX_OK)

# ── App Setup ────────────────────────────────────────────────────────────────
app = Flask(
    __name__,
    static_folder=os.path.join(BASE_DIR, "static"),
        static_url_path="/static",

)

from research_engine.experiment_api import experiment_api

app.register_blueprint(experiment_api)

from pulse_api import pulse_api, feedback_configured

app.register_blueprint(pulse_api)

# Restrict CORS to configured origins (default: localhost / 127.0.0.1 dev origins)
_raw_origins = os.environ.get("CORS_ORIGINS", "http://localhost:5050,http://127.0.0.1:5050")
ALLOWED_ORIGINS = [o.strip().rstrip("/") for o in _raw_origins.split(",") if o.strip()]
CORS(app, resources={r"/api/.*": {"origins": [re.compile(re.escape(o)+r"\Z") for o in ALLOWED_ORIGINS]}},
     supports_credentials=False, expose_headers=["X-Request-Id", "Retry-After"], always_send=False)


@app.before_request
def log_api_start():
    if request.path.startswith("/api/"):
        from flask import g
        begin_request(request, g)
        if (request.method != "POST" or not request.url_rule or os.getenv("RESEARCH_JOB_WORKER") == "1"
                or os.getenv("RESEARCH_REQUIRE_JOBS") != "1"):
            return
        route = request.url_rule.rule
        if route in {"/api/upload-multi", "/api/import-document", "/api/import-template", "/api/structure-research"}:
            return _job_rejected("Use the background job endpoint for this operation.", 409)
        kind = route.removeprefix("/api/")
        if kind.startswith("export/") or kind in ANALYSIS_ROUTES:
            if kind in ANALYSIS_ROUTES:
                ceiling = int(os.getenv("RESEARCH_SERVICE_MEMORY_MB", "0")) * 1000000
                if ceiling and service_memory_bytes() + 64000000 >= ceiling:
                    return _job_rejected("Service memory limit reached. Retry shortly.", 503)
            return _supervised_request(kind)
        if route.startswith(("/api/jobs/", "/api/events/", "/api/pulse/")) or route == "/api/ai-dock/ask/cancel":
            return
        if not PARSE_JOBS.start_foreground():
            return _job_rejected("Document processing is busy. Retry shortly.", 429)
        g.foreground = True
        ceiling = int(os.getenv("RESEARCH_SERVICE_MEMORY_MB", "0")) * 1000000
        if ceiling and service_memory_bytes() + 64000000 >= ceiling:
            return _job_rejected("Service memory limit reached. Retry shortly.", 503)


@app.teardown_request
def clear_request_log_context(_error):
    from flask import g
    if g.pop("foreground", False):
        PARSE_JOBS.release_foreground()
    end_request(g)


@app.after_request
def add_security_headers(response):
    from flask import g
    if hasattr(g, "request_id"):
        response.headers.setdefault("X-Request-Id", g.request_id)
        response.headers["Cache-Control"] = "no-store"
        if response.status_code in (429, 503):
            response.headers.setdefault("Retry-After", "8")
        if os.getenv("RESEARCH_JOB_WORKER") != "1" or not request.path.startswith("/api/export/"):
            finish_request(request, response)

    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    return response


# ── Configuration ────────────────────────────────────────────────────────────
MAX_UPLOAD_MB          = int(os.environ.get("MAX_UPLOAD_MB", "50"))
MAX_UPLOAD_FILES       = int(os.environ.get("MAX_UPLOAD_FILES", "20"))
MAX_SESSIONS           = int(os.environ.get("MAX_SESSIONS", "20"))
SESSION_TTL_SEC        = int(os.environ.get("SESSION_TTL_SECONDS", "3600"))
MAX_SESSION_CHARS      = int(os.environ.get("MAX_SESSION_CHARS", "500000"))
MAX_PROMPT_INPUT_CHARS = int(os.environ.get("MAX_PROMPT_INPUT_CHARS", "120000"))

ALLOWED_EXTENSIONS = {"pdf", "docx", "txt", "md", "rtf", "csv", "html", "htm"}

# Multipart boundaries are not document bytes. Enforce the exact combined
# file limit during staging and leave a small, bounded allowance for framing.
UPLOAD_BYTES = MAX_UPLOAD_MB * 1024**2
app.config["MAX_CONTENT_LENGTH"] = UPLOAD_BYTES + 128 * 1024
app.config["MAX_FORM_PARTS"] = max(32, MAX_UPLOAD_FILES + 4)


def processing_response(payload):
    if os.getenv("RESEARCH_JOB_WORKER") != "1":
        return jsonify(payload)
    encoder = json.JSONEncoder(ensure_ascii=False, separators=(",", ":"))
    return Response(encoder.iterencode(payload), mimetype="application/json")


def draft_response(draft, body):
    # Only clients that still hold the exact input bytes opt in. Never replace
    # a modified image, generated figure, or an ambiguous duplicate block ID.
    if body.get("reuse_input_images") is True and isinstance(body.get("blocks"), list):
        inputs = body["blocks"]
        indices = {b.get("id"): i for i, b in enumerate(inputs) if isinstance(b.get("id"), str)}
        if len(indices) == len(inputs):
            for block in draft.get("blocks", []):
                index = indices.get(block.get("id"))
                if index is not None and block.get("image_data") and block["image_data"] == inputs[index].get("image_data"):
                    block.pop("image_data")
                    block["input_image_index"] = index
    return processing_response(draft)


def staged_pdf(file, ext):
    # Only use the worker-owned file handle, never a client-supplied filename.
    if ext == "pdf" and os.getenv("RESEARCH_JOB_WORKER") == "1":
        name = getattr(file.stream, "name", None)
        if isinstance(name, str):
            return Path(name)
    return None


class UploadValidationError(ValueError):
    """Typed upload validation error carrying an HTTP status code."""
    def __init__(self, message: str, status_code: int = 400):
        super().__init__(message)
        self.status_code = status_code


@app.errorhandler(RequestEntityTooLarge)
def handle_file_too_large(_e):
    return jsonify({"error": f"Upload exceeds maximum allowed size of {MAX_UPLOAD_MB} MB."}), 413


@app.errorhandler(BadRequest)
def handle_bad_request(error):
    if request.path.startswith('/api/'):
        return jsonify({'error': error.description}), 400
    return error


def read_json_object():
    from research_engine.request_validation import parse_json_object
    try:
        return parse_json_object(request.get_data(cache=os.getenv("RESEARCH_JOB_WORKER") != "1"))
    except ValueError as exc:
        raise BadRequest(str(exc)) from exc


@app.errorhandler(404)
def handle_not_found(_e):
    if request.path.startswith("/api/"):
        return jsonify({"error": "Not found"}), 404
    return ("""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<meta name="theme-color" content="#F3EFE6">
<title>Page unavailable — STRUCTURA</title>
<link rel="icon" type="image/svg+xml" href="/static/images/mark.svg">
<link rel="stylesheet" href="/static/css/styles.css">
<link rel="stylesheet" href="/static/css/editorial.css">
</head><body class="home-page">
<div class="structura-error"><main>
<div class="error-brand"><img src="/static/images/mark.svg" alt="" width="28" height="28"><span>STRUCTURA</span></div>
<h1 style="font-family:var(--editorial-serif);font-size:32px;font-weight:450;margin:14px 0 8px;color:var(--ink);">Page unavailable</h1>
<p style="color:var(--stone);line-height:1.6;">The page you requested could not be found. Your saved drafts remain stored safely in your browser.</p>
<div style="display:flex;gap:10px;flex-wrap:wrap;margin-top:16px;">
  <a class="btn btn-primary btn-sm" href="/">Return to STRUCTURA</a>
  <a class="btn btn-secondary btn-sm" href="/?view=dashboard">Open Research Desk</a>
</div>
</main></div></body></html>"""), 404


class BoundedSessionStore:
    """Thread-safe, bounded, TTL-expiring session store with token isolation."""

    def __init__(self, max_sessions: int = 100, ttl_seconds: int = 3600):
        self._max_sessions = max(1, max_sessions)
        self._ttl_seconds = max(60, ttl_seconds)
        self._lock = threading.Lock()
        self._data: OrderedDict[str, dict] = OrderedDict()

    def _purge_expired_locked(self, now: float) -> None:
        expired = [k for k, v in self._data.items() if v["expires_at"] <= now]
        for k in expired:
            del self._data[k]

    @staticmethod
    def _hash_token(token: str) -> str:
        return hashlib.sha256(token.encode("utf-8")).hexdigest()

    def create(self, payload: dict) -> tuple[str, str]:
        session_id = str(uuid.uuid4())
        session_token = secrets.token_urlsafe(32)
        now = time.time()
        entry = {
            **payload,
            "token_hash": self._hash_token(session_token),
            "created_at": now,
            "expires_at": now + self._ttl_seconds,
        }
        with self._lock:
            self._purge_expired_locked(now)
            while len(self._data) >= self._max_sessions:
                self._data.popitem(last=False)
            self._data[session_id] = entry
        return session_id, session_token

    def get(self, session_id: str, session_token: str | None) -> tuple[dict | None, str | None]:
        """Return (session_dict, error_reason)."""
        if not session_id:
            return None, "Missing session_id"
        if isinstance(session_id, str) and session_id.startswith("job-"):
            if not isinstance(session_token, str) or not session_token:
                return None, "Unauthorized session access"
            session = PARSE_JOBS.load_session(session_key(session_id, session_token))
            return (session, None) if session else (None, "Session not found or expired")
        now = time.time()
        with self._lock:
            self._purge_expired_locked(now)
            entry = self._data.get(session_id)
            if not entry:
                return None, "Session not found or expired"
            if not session_token or not hmac.compare_digest(
                entry["token_hash"], self._hash_token(session_token)
            ):
                return None, "Unauthorized session access"
            self._data.move_to_end(session_id)
            entry["expires_at"] = now + self._ttl_seconds
            return {k: v for k, v in entry.items() if k != "token_hash"}, None

    def count(self) -> int:
        with self._lock:
            self._purge_expired_locked(time.time())
            return len(self._data)


SESSIONS = BoundedSessionStore(max_sessions=MAX_SESSIONS, ttl_seconds=SESSION_TTL_SEC)


def prepare_prompt_text(text: str, max_chars: int = MAX_PROMPT_INPUT_CHARS) -> tuple[str, dict]:
    """
    Prepare document text for Gemini prompts without silent truncation.
    If text exceeds max_chars, preserves proportional segments across multi-file
    === SOURCE: ... === sections and returns explicit truncation metadata.
    """
    if not text:
        return "", {"truncated": False, "original_chars": 0, "used_chars": 0, "max_chars": max_chars}

    orig_len = len(text)
    if orig_len <= max_chars:
        return text, {
            "truncated": False,
            "original_chars": orig_len,
            "used_chars": orig_len,
            "max_chars": max_chars,
        }

    # Proportionally preserve multi-source boundaries if present
    marker = "=== SOURCE:"
    if marker in text:
        raw_parts = re.split(r'(?==== SOURCE:)', text)
        parts = [p for p in raw_parts if p.strip()]
        if len(parts) > 1:
            per_part_budget = max(500, (max_chars - 200) // len(parts))
            kept = []
            for p in parts:
                if len(p) <= per_part_budget:
                    kept.append(p)
                else:
                    kept.append(p[:per_part_budget] + "\n[...source excerpt truncated due to model context limit...]")
            combined = "\n\n".join(kept)[:max_chars]
            return combined, {
                "truncated": True,
                "original_chars": orig_len,
                "used_chars": len(combined),
                "max_chars": max_chars,
            }

    clipped = text[:max_chars]
    return clipped, {
        "truncated": True,
        "original_chars": orig_len,
        "used_chars": len(clipped),
        "max_chars": max_chars,
    }


def resolve_session_text(body: dict, field_names: tuple[str, ...] = ("text",)) -> tuple[str, dict | None, tuple | None]:
    """
    Extract text from request body or authenticated session_id.
    Returns (text, session_meta_or_none, error_response_tuple_or_none).
    """
    for field in field_names:
        val = body.get(field)
        if isinstance(val, str) and val.strip():
            return val.strip(), None, None

    session_id = body.get("session_id")
    if session_id:
        token = (
            request.headers.get("X-Session-Token")
            or body.get("session_token")
            or request.cookies.get("researchai_session_token")
        )
        session, err = SESSIONS.get(session_id, token)
        if err:
            status = 403 if "Unauthorized" in err else 404
            return "", None, (jsonify({"error": err}), status)
        return session.get("text", "").strip(), session, None

    return "", None, None

# ── Text Extraction Helper ──────────────────────────────────────────────────
def sanitize_upload_filename(raw_name: str) -> str:
    """Return a safe filename while preserving extension."""
    cleaned = secure_filename(raw_name or "")
    if not cleaned:
        ext = os.path.splitext(raw_name or "")[1].lower()
        ext = ext if re.match(r'^\.[a-z0-9]{1,8}$', ext) else ".txt"
        cleaned = f"document_{uuid.uuid4().hex[:8]}{ext}"
    return cleaned


def extract_text_from_file(f, page_budget=None) -> dict:
    """
    Validate and extract text and metadata from an uploaded file.
    Rejects unsupported extensions (including legacy .doc) and empty files.
    """
    raw_name = getattr(f, 'filename', '') or 'document.txt'
    filename = sanitize_upload_filename(raw_name)
    ext = os.path.splitext(filename)[1].lower().strip('.')

    if ext == "doc":
        raise UploadValidationError(
            "Legacy .doc binary format is not supported. Please save/convert as .docx, .pdf, or .txt.",
            status_code=400,
        )
    if ext not in ALLOWED_EXTENSIONS:
        raise UploadValidationError(
            f"Unsupported file type '.{ext}'. Allowed formats: {', '.join(sorted(ALLOWED_EXTENSIONS))}.",
            status_code=400,
        )

    extraction_start = time.monotonic()
    staged = staged_pdf(f, ext)
    content_bytes = staged or f.read()
    size = staged.stat().st_size if staged else len(content_bytes)
    event("extraction.start", format=ext, size_bytes=size)
    if ext in {"txt", "md", "csv"} and size > 4 * MAX_SESSION_CHARS + 4:
        raise UploadValidationError("Text source exceeds the session budget. Split it into smaller files.", status_code=413)
    if hasattr(f, 'seek'):
        f.seek(0)

    if not size:
        raise UploadValidationError(f"Uploaded file '{filename}' is empty.", status_code=400)

    warnings: list[str] = []
    elements: list[dict] = []
    file_metadata: dict = {}

    if ext == "pdf":
        res = extract_pdf(content_bytes, filename=filename, page_budget=page_budget,
                          progress=app.config.get("RESEARCH_JOB_PROGRESS"))
        if not res.get("ok"):
            raise UploadValidationError(res.get("error") or f"Could not parse PDF '{filename}'.", status_code=400)
        text = res["text"]
        pages = int(res.get("pages") or 1)
        pages_list = res.get("pages_list") or []
        elements = res.get("elements") or []
        file_metadata = res.get("metadata") or {}
        warnings.extend(res.get("warnings") or [])
    elif ext == "docx":
        res = extract_docx(content_bytes, filename=filename)
        if not res.get("ok"):
            raise UploadValidationError(res.get("error") or f"Could not parse DOCX '{filename}'.", status_code=400)
        text = res["text"]
        pages = int(res.get("pages") or 1)
        pages_list = res.get("pages_list") or []
        elements = res.get("elements") or []
        file_metadata = res.get("metadata") or {}
        warnings.extend(res.get("warnings") or [])
    else:
        res = extract_text_format(content_bytes, filename=filename)
        if not res.get("ok"):
            raise UploadValidationError(res.get("error") or f"Could not extract text from '{filename}'.", status_code=400)
        text = res["text"]
        pages = int(res.get("pages") or 1)
        pages_list = res.get("pages_list") or []
        elements = res.get("elements") or []
        file_metadata = res.get("metadata") or {}
        warnings.extend(res.get("warnings") or [])

    if not text.strip() and not elements:
        raise UploadValidationError(f"No readable text could be extracted from '{filename}'.", status_code=400)

    word_count = len(re.findall(r'\w+', text))
    event("extraction.complete", since=extraction_start, format=ext, size_bytes=size, pages=pages)

    return {
        "filename": filename,
        "text": text,
        "type": ext,
        "pages": pages,
        "pages_list": pages_list,
        "elements": elements,
        "metadata": file_metadata,
        "word_count": word_count,
        "warnings": warnings,
    }


# ── Local RLE Helper Functions ───────────────────────────────────────────────

# External cloud LLM helpers completely removed; RLE runs locally with zero API keys.


def _clamp_int(val, low: int, high: int, default: int = 0) -> int:
    try:
        return max(low, min(high, int(round(float(val)))))
    except (TypeError, ValueError):
        return default


def _str_list(val, max_items: int = 20) -> list[str]:
    if not isinstance(val, list):
        return []
    return [str(x).strip() for x in val[:max_items] if str(x).strip()]


def parse_and_validate_json(raw_text: str) -> dict:
    """Parse JSON safely from text."""
    try:
        data = json.loads(raw_text)
        if isinstance(data, dict):
            return data
    except json.JSONDecodeError:
        pass
    json_match = re.search(r'\{[\s\S]*\}', raw_text)
    if not json_match:
        raise ValueError("Input did not contain a valid JSON object")
    data = json.loads(json_match.group())
    if not isinstance(data, dict):
        raise ValueError("JSON root must be an object")
    return data


def validate_analysis_response(data: dict) -> dict:
    sections_out = []
    for sec in (data.get("sections") if isinstance(data.get("sections"), list) else []):
        if not isinstance(sec, dict):
            continue
        sections_out.append({
            "id": str(sec.get("id", "")).strip() or "section",
            "label": str(sec.get("label", "Section")).strip(),
            "present": bool(sec.get("present", False)),
            "completion": _clamp_int(sec.get("completion"), 0, 100, 0),
            "confidence": _clamp_int(sec.get("confidence"), 0, 100, 0),
            "word_count": max(0, _clamp_int(sec.get("word_count"), 0, 1000000, 0)),
            "summary": str(sec.get("summary", "")).strip(),
            "issues": _str_list(sec.get("issues"), 10),
            "suggestions": _str_list(sec.get("suggestions"), 10),
        })
    return {
        "title": str(data.get("title", "Untitled Research Paper")).strip(),
        "document_type": str(data.get("document_type", "research paper")).strip(),
        "overall_completion": _clamp_int(data.get("overall_completion"), 0, 100, 0),
        "sections": sections_out,
        "missing_sections": _str_list(data.get("missing_sections"), 30),
        "duplicate_content": _str_list(data.get("duplicate_content"), 20),
        "citation_count": max(0, _clamp_int(data.get("citation_count"), 0, 10000, 0)),
        "figure_count": max(0, _clamp_int(data.get("figure_count"), 0, 10000, 0)),
        "table_count": max(0, _clamp_int(data.get("table_count"), 0, 10000, 0)),
        "equation_count": max(0, _clamp_int(data.get("equation_count"), 0, 10000, 0)),
        "detected_references": _str_list(data.get("detected_references"), 20),
        "keywords": _str_list(data.get("keywords"), 20),
        "research_domain": str(data.get("research_domain", "General")).strip(),
    }


def validate_quality_score_response(data: dict) -> dict:
    bd = data.get("breakdown") if isinstance(data.get("breakdown"), dict) else {}
    validated_bd = {
        "structure_completeness": _clamp_int(bd.get("structure_completeness"), 0, 15, 0),
        "citation_quality": _clamp_int(bd.get("citation_quality"), 0, 10, 0),
        "novelty": _clamp_int(bd.get("novelty"), 0, 15, 0),
        "grammar_language": _clamp_int(bd.get("grammar_language"), 0, 10, 0),
        "academic_tone": _clamp_int(bd.get("academic_tone"), 0, 10, 0),
        "methodology": _clamp_int(bd.get("methodology"), 0, 15, 0),
        "result_clarity": _clamp_int(bd.get("result_clarity"), 0, 10, 0),
        "logical_flow": _clamp_int(bd.get("logical_flow"), 0, 10, 0),
        "reference_consistency": _clamp_int(bd.get("reference_consistency"), 0, 5, 0),
    }
    recs_out = []
    for rec in (data.get("recommendations") if isinstance(data.get("recommendations"), list) else []):
        if not isinstance(rec, dict):
            continue
        prio = str(rec.get("priority", "Medium")).strip().capitalize()
        if prio not in ("High", "Medium", "Low"):
            prio = "Medium"
        recs_out.append({
            "priority": prio,
            "action": str(rec.get("action", "")).strip(),
            "section": str(rec.get("section", "")).strip(),
        })
    return {
        "overall": _clamp_int(data.get("overall"), 0, 100, sum(validated_bd.values())),
        "breakdown": validated_bd,
        "grade": str(data.get("grade", "B")).strip()[:3],
        "journal_readiness": str(data.get("journal_readiness", "Needs Revision")).strip(),
        "strengths": _str_list(data.get("strengths"), 10),
        "critical_issues": _str_list(data.get("critical_issues"), 10),
        "recommendations": recs_out[:15],
        "estimated_acceptance_chance": str(data.get("estimated_acceptance_chance", "")).strip(),
    }


def sse_text_response(text: str, meta: dict = None):
    """Stream local RLE output over SSE cleanly for legacy streaming consumers."""
    def gen():
        if meta:
            yield f"data: {json.dumps({'meta': meta, 'done': False})}\n\n"
        for i in range(0, len(text), 48):
            yield f"data: {json.dumps({'token': text[i:i+48], 'done': False})}\n\n"
        yield f"data: {json.dumps({'token': '', 'done': True})}\n\n"
    return Response(
        stream_with_context(gen()),
        mimetype="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
    )


# ── Routes ───────────────────────────────────────────────────────────────────

@app.route("/", methods=["GET"])
@app.route("/index.html", methods=["GET"])
def index():
    return send_from_directory(BASE_DIR, "index.html")


@app.route("/workspace", methods=["GET"])
@app.route("/workspace.html", methods=["GET"])
def workspace():
    return send_from_directory(BASE_DIR, "workspace.html")


@app.errorhandler(Exception)
def handle_unexpected_error(exc):
    from werkzeug.exceptions import HTTPException
    from flask import g
    if isinstance(exc, HTTPException):
        return exc
    req_id = getattr(g, "request_id", None) or secrets.token_hex(6)
    event("api.exception", level=logging.ERROR, exc=True)
    if request.path.startswith("/api/"):
        return jsonify({
            "error": "Unexpected internal error while processing your request. Your active manuscript remains preserved.",
            "code": "internal_error",
            "request_id": req_id,
        }), 500
    return ("Unexpected internal error.", 500)


@app.post("/api/events/editor")
def editor_event():
    # Only bounded, non-content fields. A client report is not a server exception.
    if not request.content_length or request.content_length > 256:
        return "", 413
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return "", 400
    action = data.get("action")
    if action not in ("template_selected", "template_switched", "template_failed", "export_ready", "export_failed", "print_opened"):
        return "", 400
    metrics = {"template": template_name(data.get("template"))}
    if action.startswith("template_"):
        metrics["previous"] = template_name(data.get("previous"))
    else:
        fmt = data.get("format")
        if fmt not in ("pdf", "docx", "rtf", "latex", "md", "markdown", "html", "txt"):
            return "", 400
        metrics["format"] = fmt
    elapsed = data.get("elapsed")
    if type(elapsed) is int and 0 <= elapsed <= 3600000:
        metrics["client_ms"] = elapsed
    event("frontend." + action, level=logging.WARNING if action.endswith("_failed") else logging.INFO, **metrics)
    return "", 204


@app.route("/api/health", methods=["GET"])
def health():
    from flask import g
    semantic = bool(os.path.isfile(BGE_ONNX_PATH) and os.path.isfile(BGE_TOKENIZER_PATH)
                    and ai_dock.MODEL_MANAGER.get_capabilities()["bge_available"])
    pulse = feedback_configured()
    engine = "BAAI/bge-small-en-v1.5 INT8 ONNX (CPU)" if semantic else "Local TF-IDF"
    return jsonify({
        "status": "ok", "configured": True, "engine": engine, "model": engine,
        "external_ai_required": False, "request_id": getattr(g, "request_id", None),
        "tesseract_available": is_tesseract_available(),
        "limits": {"upload_mib": MAX_UPLOAD_MB, "files": MAX_UPLOAD_FILES,
                   "pdf_pages": int(os.getenv("RESEARCH_MAX_PDF_PAGES", "100")),
                   "sessions": MAX_SESSIONS, "worker_mb": int(os.getenv("RESEARCH_JOB_MEMORY_MB", "390")),
                   "result_mib": int(os.getenv("RESEARCH_JOB_RESULT_MB", "16")),
                   "queued_jobs": PARSE_JOBS.queue_limit},
        "pulse": {"configured": pulse, "enabled": pulse, "status": "enabled" if pulse else "disabled"},
        "capabilities": {"engine": engine, "active": semantic, "bge_available": semantic,
                         "cpu_threads": int(os.getenv("RLE_CPU_THREADS", "2"))},
    })


# ── Job API ─────────────────────────────────────────────────────────────────
# Contract (supervisor-owned, see research_jobs.py):
#   reserve(kind) -> stage files as source-{i} + input.json -> start(job)
#   (spawns the research_job_worker subprocess; the parent thread only polls
#   result.json/status.json and terminates the job). Status is token-gated.

def _session_auth():
    # Preserve header > body > cookie precedence. Forward only a valid token,
    # over private worker stdin, never the complete cookie/header collection.
    def valid(value):
        return value if value and re.fullmatch(r"[\w-]{1,128}", value, re.ASCII) else ""
    return valid(request.headers.get("X-Session-Token")), valid(request.cookies.get("researchai_session_token"))


def _job_accepted(job):
    event("job.accepted", kind=job.kind)
    return jsonify({"id": job.id, "token": job.token, "state": job.state}), 202


def _job_rejected(message, status=400):
    event("job.rejected", level=logging.WARNING, status=status)
    return jsonify({"error": message}), status


def _reserve_request(kind, synchronous=False):
    import hashlib
    key = request.headers.get("X-Submission-Id", "")
    if key and not re.fullmatch(r"[0-9a-f]{32,64}", key):
        return None, _job_rejected("Invalid submission key.")
    digest = hashlib.sha256(key.encode("ascii")).hexdigest() if key else ""
    size = request.content_length
    if size is None:
        size = app.config["MAX_CONTENT_LENGTH"]
    if size > app.config["MAX_CONTENT_LENGTH"]:
        return None, _job_rejected("Document exceeds the upload limit.", 413)
    job, replay = PARSE_JOBS.admit(kind, size, digest if not synchronous else "", synchronous)
    if job is None:
        return None, _job_rejected("Document processing is busy or at capacity. Retry shortly.", 429)
    return (None, _job_accepted(job)) if replay else (job, None)


def _stage_files(kind, field):
    """Shared ingest for upload/import/template kinds.

    Returns (job, None) on success or (None, error_response). The reserved
    job is abandoned (temp dir cleaned, active slot freed) on any failure,
    so validation errors never leak a stuck "starting" job.
    """
    job, error = _reserve_request(kind)
    if error:
        return None, error
    try:
        files = [f for f in request.files.getlist(field) if getattr(f, "filename", "")]
    except Exception:
        PARSE_JOBS.abandon(job)
        raise
    if not files:
        PARSE_JOBS.abandon(job)
        return None, _job_rejected("No files uploaded")
    if kind == "upload" and len(files) > MAX_UPLOAD_FILES:
        PARSE_JOBS.abandon(job)
        return None, _job_rejected(f"Too many files. Maximum allowed per upload is {MAX_UPLOAD_FILES}.")
    manifest = []
    total_size = 0
    for index, upload in enumerate(files):
        filename = sanitize_upload_filename(getattr(upload, "filename", ""))
        ext = os.path.splitext(filename)[1].lower().strip(".")
        allowed = {"docx", "dotx"} if kind == "template" else ALLOWED_EXTENSIONS
        if ext == "doc" or ext not in allowed:
            PARSE_JOBS.abandon(job)
            return None, _job_rejected(f"Unsupported file type '.{ext}'. Allowed formats: {', '.join(sorted(allowed))}.")
        staged = f"source-{index}"
        try:
            with open(job.path / staged, "wb") as handle:
                upload.save(handle)
                size = handle.tell()
            upload.close()
            total_size += size
            if total_size > UPLOAD_BYTES:
                PARSE_JOBS.abandon(job)
                return None, _job_rejected(f"Choose files totaling at most {MAX_UPLOAD_MB} MiB.", 413)
        except OSError:
            event("job.staging_failed", level=logging.ERROR, exc=True, kind=kind)
            PARSE_JOBS.abandon(job)
            return None, _job_rejected("Failed to stage uploaded file.", 500)
        manifest.append({"path": staged, "filename": filename})
        event("upload.staged", kind=kind, format=ext, size_bytes=size)
    try:
        (job.path / "input.json").write_text(json.dumps(manifest), encoding="utf-8")
    except OSError:
        event("job.manifest_failed", level=logging.ERROR, exc=True, kind=kind)
        PARSE_JOBS.abandon(job)
        return None, _job_rejected("Failed to stage uploaded file.", 500)
    return job, None


@app.route("/api/jobs/upload", methods=["POST"])
def jobs_upload():
    """Upload files for a structuring job. Returns 202 with job id and token."""
    job, error = _stage_files("upload", "files")
    if error:
        return error
    PARSE_JOBS.start(job)
    return _job_accepted(job)


@app.route("/api/jobs/import", methods=["POST"])
def jobs_import():
    """Import a single existing document as a background job."""
    job, error = _stage_files("import", "file")
    if error:
        return error
    PARSE_JOBS.start(job)
    return _job_accepted(job)


@app.route("/api/jobs/template", methods=["POST"])
def jobs_template():
    """Import a .docx/.dotx template as a background job."""
    job, error = _stage_files("template", "file")
    if error:
        return error
    PARSE_JOBS.start(job)
    return _job_accepted(job)

@app.route("/api/jobs/<job_id>/status", methods=["GET", "DELETE"])
def jobs_status(job_id):
    """Get job status (X-Job-Token required). DELETE cancels the job."""
    job = PARSE_JOBS.get(job_id, request.headers.get("X-Job-Token"))
    if job is None:
        return jsonify({"error": "Job not found"}), 404
    if request.method == "DELETE":
        PARSE_JOBS.cancel_job(job)
        event("job.cancel", kind=job.kind)
        return jsonify({"state": "cancelled"}), 200
    payload = PARSE_JOBS.snapshot(job)
    event("job.poll", level=logging.DEBUG, state=payload["state"])
    return jsonify(payload)

@app.route("/api/jobs/structure", methods=["POST"])
def jobs_structure():
    """Start a structure job with a JSON payload (stored verbatim as input.json)."""
    job, error = _reserve_request("structure")
    if error:
        return error
    try:
        # Keep untrusted JSON parsing in the limited worker. A second full
        # deserialization in the web process doubled peak memory on image jobs.
        import shutil
        with (job.path / "input.json").open("wb") as output:
            shutil.copyfileobj(request.stream, output, length=65536)
        if not (job.path / "input.json").stat().st_size:
            raise ValueError()
    except (ValueError, RecursionError):
        PARSE_JOBS.abandon(job)
        return _job_rejected("Structure payload must be a JSON object.")
    except OSError:
        event("job.manifest_failed", level=logging.ERROR, exc=True)
        PARSE_JOBS.abandon(job)
        return _job_rejected("Failed to stage structure payload.", 500)
    except Exception:
        PARSE_JOBS.abandon(job)
        raise
    job.session_auth = _session_auth()
    PARSE_JOBS.start(job)
    return _job_accepted(job)

@app.route("/api/jobs/<job_id>/result", methods=["GET"])
def jobs_result(job_id):
    """Stream the finished job result with its stored HTTP status."""
    job = PARSE_JOBS.get(job_id, request.headers.get("X-Job-Token"))
    if job is None:
        return jsonify({"error": "Job not found"}), 404
    opened = PARSE_JOBS.open_result(job)
    if opened is None:
        snap = PARSE_JOBS.snapshot(job)
        return jsonify({"error": snap.get("error") or "Job result is not available yet.", "state": snap["state"]}), 409
    stream, status = opened
    event("job.result", kind=job.kind, status=status)
    from werkzeug.wsgi import wrap_file
    return Response(wrap_file(request.environ, stream, buffer_size=65536), status=status,
                    headers=job.response_headers or {"Content-Type": "application/json"}, direct_passthrough=True)


@app.route("/api/upload-multi", methods=["POST"])
def upload_multi():
    """Extract and merge text from multiple uploaded files with source boundaries."""
    files = request.files.getlist("files")
    if not files:
        return jsonify({"error": "No files uploaded"}), 400
    if len(files) > MAX_UPLOAD_FILES:
        return jsonify({"error": f"Too many files. Maximum allowed per upload is {MAX_UPLOAD_FILES}."}), 400

    results = []
    sources_for_blocks = []
    merged_text = []
    total_words = 0

    raw_max_pages = os.environ.get("RESEARCH_MAX_PDF_PAGES", "100")
    remaining_pdf_pages = None
    if raw_max_pages is not None:
        try:
            remaining_pdf_pages = int(raw_max_pages)
        except (TypeError, ValueError):
            remaining_pdf_pages = None

    image_chars = text_chars = 0
    for idx, f in enumerate(files, start=1):
        safe_name = sanitize_upload_filename(getattr(f, "filename", "unknown"))
        ext = os.path.splitext(safe_name)[1].lower().strip(".")
        try:
            budget = remaining_pdf_pages if ext == "pdf" else None
            content = f.read() if hasattr(f, 'read') else b''
            size = len(content)
            if ext in {"txt", "md", "csv"} and size > 4 * MAX_SESSION_CHARS + 4:
                return jsonify({"error":"Text source exceeds the session budget. Split it into smaller files.", "original_chars": size, "limit": MAX_SESSION_CHARS}), 413
            f.seek(0) if hasattr(f, 'seek') else None
            budget = remaining_pdf_pages if ext == "pdf" else None
            result = extract_text_from_file(f, page_budget=budget)
            image_chars += sum(len(b.get("image_data") or "") for b in result.get("elements", []))
            text_chars += len(result["text"])
            if image_chars > int(os.getenv("RESEARCH_JOB_RESULT_MB", "16")) * 1024**2:
                return jsonify({"error":"Combined page images exceed the review budget. Upload fewer PDFs at once."}), 413
            if text_chars > MAX_SESSION_CHARS:
                return jsonify({"error":f"Text exceeds {MAX_SESSION_CHARS:,} characters. Split the source into batches."}), 413
            if ext == "pdf" and remaining_pdf_pages is not None:
                remaining_pdf_pages = max(0, remaining_pdf_pages - int(result.get("pages") or 1))
            results.append({
                "index": idx,
                "filename": result["filename"],
                "type": result["type"],
                "pages": result["pages"],
                "word_count": result["word_count"],
                "char_count": len(result["text"]),
                "metadata": result.get("metadata") or {},
                "warnings": result.get("warnings", []),
                "status": "ok"
            })
            sources_for_blocks.append({
                "filename": result["filename"],
                "source_index": idx,
                "pages_list": result.get("pages_list", []),
                "elements": result.get("elements", []),
                "use_elements": bool(result.get("elements")),
                "text": result["text"],
            })
            merged_text.append(
                f"=== SOURCE {idx}: {result['filename']} (type={result['type']}, pages={result['pages']}, words={result['word_count']}) ===\n"
                f"{result['text']}\n"
                f"=== END SOURCE {idx}: {result['filename']} ==="
            )
            total_words += result["word_count"]
        except UploadValidationError as e:
            event("extraction.rejected", level=logging.WARNING, format=ext if ext in ALLOWED_EXTENSIONS else "unsupported")
            results.append({
                "index": idx,
                "filename": safe_name,
                "status": "error",
                "error": str(e)
            })
        except Exception as e:
            event("extraction.failed", level=logging.ERROR, exc=True)
            results.append({
                "index": idx,
                "filename": safe_name,
                "status": "error",
                "error": "Could not read this file. Re-save it without encryption or try another format."
            })
        finally:
            f.close()

    if not any(r["status"] == "ok" for r in results):
        first_err = next((r.get("error") for r in results if r.get("error")), "All uploaded files failed to process")
        return jsonify({"error": first_err, "files": results}), 400

    full_text = "\n\n".join(merged_text)
    original_chars = len(full_text)
    session_truncated = False
    if original_chars > MAX_SESSION_CHARS:
        return jsonify({"error": "Extracted text exceeds the session limit; split the upload into smaller batches.", "original_chars": original_chars, "limit": MAX_SESSION_CHARS}), 413

    source_blocks = extract_source_blocks(sources=sources_for_blocks)

    worker = os.getenv("RESEARCH_JOB_WORKER") == "1"
    if worker:
        # The supervisor retains the completed result on disk, even after this
        # worker exits. Do not retain another copy of all source images here.
        session_id, session_token = "job-" + uuid.uuid4().hex, secrets.token_urlsafe(32)
    else:
        session_id, session_token = SESSIONS.create({
            "text": full_text, "files": results, "blocks": source_blocks,
            "total_words": total_words, "original_chars": original_chars, "truncated": False,
        })

    resp = processing_response({
        "session_id": session_id,
        "session_token": session_token,
        "files": results,
        "blocks": source_blocks,
        "total_words": total_words,
        "total_chars": len(full_text),
        "original_chars": original_chars,
        "truncated": session_truncated,
        "merged_text": full_text,
        "merged_text_preview": full_text[:2000],
    })
    if worker:
        resp.session_cache_key = session_key(session_id, session_token)
    resp.set_cookie(
        "researchai_session_token",
        session_token,
        httponly=True,
        samesite="Lax",
        max_age=SESSION_TTL_SEC,
    )
    return resp


@app.route("/api/session/<session_id>", methods=["GET"])
def get_session(session_id):
    """Retrieve stored merged document text and source blocks for an authenticated session."""
    token = request.headers.get("X-Session-Token") or request.cookies.get("researchai_session_token")
    session, err = SESSIONS.get(session_id, token)
    if err:
        status = 403 if "Unauthorized" in err else 404
        return jsonify({"error": err}), status
    return jsonify({
        "session_id": session_id,
        "files": session.get("files", []),
        "blocks": session.get("blocks", []),
        "total_words": session.get("total_words", 0),
        "total_chars": len(session.get("text", "")),
        "truncated": session.get("truncated", False),
        "text": session.get("text", ""),
    })


@app.route("/api/analyze", methods=["POST"])
def analyze():
    """
    Deterministic RLE document analysis: classifies sections locally, detects missing
    sections, counts citations/tables/figures/equations, and extracts grounded summaries.
    """
    body = read_json_object()
    text, _, err_resp = resolve_session_text(body, ("text",))
    if err_resp:
        return err_resp
    if not text:
        return jsonify({"error": "No text provided"}), 400

    template_id = str(body.get("template_id") or "general").strip()
    template = get_template(template_id) or get_template("general")
    blocks = extract_source_blocks(raw_text=text)
    mapping = classify_source_blocks_native(blocks, template)
    val = validate_structured_document(template, blocks, mapping, "")
    meta = extract_document_metadata(blocks)
    ref_texts = [b.get("text", "") for b in blocks if b.get("assigned_section") == "references" or "ref" in (b.get("detected_heading") or "").lower()]
    ref_info = analyze_references(text, ref_texts)
    kws = extract_keywords([text], top_k=12)

    block_by_id = {b["id"]: b for b in blocks}
    sections_out = []
    present_count = 0
    for sec in template.get("sections", []):
        bids = mapping.get("assignments", {}).get(sec["id"], [])
        sec_blocks = [block_by_id[bid] for bid in bids if bid in block_by_id]
        sec_text = "\n\n".join(b.get("text", "") for b in sec_blocks)
        wc = len(re.findall(r"\w+", sec_text))
        is_present = bool(sec_blocks)
        if is_present:
            present_count += 1
        avg_conf = int(round(sum(b.get("confidence", 0) for b in sec_blocks) / max(1, len(sec_blocks)))) if sec_blocks else 0
        summary_res = extractive_summarize(sec_text, max_sentences=2) if sec_text.strip() else {"summary": ""}
        summary_text = summary_res.get("summary", "")
        sections_out.append({
            "id": sec["id"],
            "label": sec["label"],
            "present": is_present,
            "completion": min(100, 50 + min(50, wc // 2)) if is_present else 0,
            "confidence": avg_conf,
            "word_count": wc,
            "summary": summary_text if summary_text else (f"Missing {sec['label']} section." if sec.get("required") else ""),
            "issues": [] if is_present or not sec.get("required") else [f"Required section '{sec['label']}' missing or unassigned."],
            "suggestions": [f"Add or assign content to '{sec['label']}'." ] if (not is_present and sec.get("required")) else [],
        })

    first_heading = next((b.get("text") for b in blocks if b.get("is_heading_only")), "")
    title = first_heading[:120] if first_heading else "Untitled Research Document"
    overall_completion = int(round(100 * present_count / max(1, len(template.get("sections", [])))))
    cite_total = len(ref_info.get("in_text_numeric_citations", [])) + len(ref_info.get("in_text_author_year_citations", []))
    table_count = sum(1 for b in blocks if "|" in b.get("text", "") and "---" in b.get("text", ""))
    fig_count = len(re.findall(r"\b(?:fig(?:ure)?\.?\s*\d+)\b", text, re.IGNORECASE))
    eq_count = len(re.findall(r"(?:\$\$[\s\S]+?\$\$|\\begin\{equation\}|\bEq(?:uation)?\.?\s*\(?\d+\)?)", text, re.IGNORECASE))

    return jsonify(validate_analysis_response({
        "title": title,
        "document_type": template.get("name", "research paper"),
        "overall_completion": overall_completion,
        "sections": sections_out,
        "missing_sections": val.get("missing_required_sections", []),
        "duplicate_content": [d.get("text_preview", "") for d in mapping.get("duplicates", [])],
        "citation_count": cite_total,
        "figure_count": fig_count,
        "table_count": table_count,
        "equation_count": eq_count,
        "detected_references": ref_info.get("reference_entries", [])[:10],
        "keywords": kws,
        "research_domain": "Academic Research",
    }))


@app.route("/api/extract-blocks", methods=["POST"])
def extract_blocks_route():
    """
    Deterministic block extraction (Step 2 of guided workflow) without running
    any classifier or calling Gemini.
    """
    body = read_json_object()
    session_id = body.get("session_id")
    session_data = None
    if session_id:
        token = (
            request.headers.get("X-Session-Token")
            or body.get("session_token")
            or request.cookies.get("researchai_session_token")
        )
        session_data, err = SESSIONS.get(session_id, token)
        if err:
            status = 403 if "Unauthorized" in err else 404
            return jsonify({"error": err}), status

    raw_text = str(body.get("text") or "").strip()
    sources = body.get("sources") if isinstance(body.get("sources"), list) else None
    if session_data and not raw_text and not sources:
        blocks = session_data.get("blocks") or extract_source_blocks(
            sources=session_data.get("sources"),
            raw_text=session_data.get("text", ""),
        )
    else:
        blocks = extract_source_blocks(sources=sources, raw_text=raw_text)

    if not blocks:
        return jsonify({"error": "No extractable content provided."}), 400

    return jsonify({
        "blocks": blocks,
        "block_count": len(blocks),
        "total_words": sum(b.get("word_count", 0) for b in blocks),
        "total_chars": sum(b.get("char_count", 0) for b in blocks),
    })


@app.route("/api/structure-research", methods=["POST"])
def structure_research():
    """
    Source-preserving research structuring engine supporting:
      - "native" / "rle" (default): RLE 8-stage AI-independent Python NLP/MiniLM/heading classifier
      - "manual": leaves all blocks in unassigned panel for manual placement
    """
    body = read_json_object()
    template_id = str(body.get("template_id", "general")).strip()
    template = get_template(template_id)
    if not template:
        return jsonify({"error": f"Unknown template '{template_id}'"}), 400

    mode = str(body.get("mode", "native")).strip().lower()
    auto_mode = mode == "auto"
    if mode in ("rle", "auto"):
        mode = "native"
    if mode not in ("native", "manual", "preserve"):
        return jsonify({"error": f"Unsupported structuring mode '{mode}'. Use 'native' (RLE), 'preserve', or 'manual'."}), 400

    title = str(body.get("title", "")).strip() or None
    session_id = body.get("session_id")
    session_data = None
    if session_id:
        token = (
            request.headers.get("X-Session-Token")
            or body.get("session_token")
            or request.cookies.get("researchai_session_token")
        )
        session_data, err = SESSIONS.get(session_id, token)
        if err:
            status = 403 if "Unauthorized" in err else 404
            return jsonify({"error": err}), status

    raw_text = str(body.get("text") or "").strip()
    sources = body.get("sources") if isinstance(body.get("sources"), list) else None
    provided_blocks = body.get("blocks") if isinstance(body.get("blocks"), list) else None

    if provided_blocks is not None:
        from research_engine.request_validation import validate_blocks_payload
        try:
            validate_blocks_payload(provided_blocks)
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400
        blocks = []
        active_hd_by_file = {}
        for pos, pb in enumerate(provided_blocks):
            txt = str(pb.get("text") or "").strip()
            if not txt and not str(pb.get("image_data") or ""):
                continue
            fname = str(pb.get("filename") or pb.get("source_file") or "Source Notes")
            bid = str(pb.get("id") or f"B{pos + 1}")
            hd_here, is_hd_only = detect_block_heading(txt)
            source_key = (pb.get("source_index") or 0, fname)
            eff_hd = hd_here or str(pb.get("detected_heading") or "") or active_hd_by_file.get(source_key, "")
            if is_hd_only:
                active_hd_by_file[source_key] = hd_here
            blk_item = {
                "id": bid,
                "text": txt,
                "filename": fname,
                "position": int(pb.get("position", pos)),
                "page": int(pb.get("page") or 1),
                "content_type": str(pb.get("content_type") or "paragraph"),
                "table_cells": pb.get("table_cells") if isinstance(pb.get("table_cells"), list) else None,
                "image_data": str(pb.get("image_data") or ""),
                "metadata": pb.get("metadata") if isinstance(pb.get("metadata"), dict) else {},
                "detected_heading": eff_hd,
                "is_heading_only": bool(pb.get("is_heading_only", is_hd_only)),
                "candidate_sections": [],
                "classification_score": 0.0,
                "confidence": 0,
                "status": "pending",
                "word_count": len(re.findall(r"\w+", txt)),
                "char_count": len(txt),
            }
            for extra_key in ("source_heading_role", "section_role", "heading_level", "review_reason", "caption_text", "source_only", "source_index", "evidence_role", "verified_heading",
                              "doc_id", "source_identity", "source_position", "source_location", "formula"):
                if extra_key in pb and pb[extra_key] is not None:
                    blk_item[extra_key] = pb[extra_key]
            blocks.append(blk_item)
    elif session_data and not raw_text and not sources:
        blocks = session_data.get("blocks") or extract_source_blocks(
            sources=session_data.get("sources"),
            raw_text=session_data.get("text", ""),
        )
    else:
        blocks = extract_source_blocks(sources=sources, raw_text=raw_text)

    if not blocks:
        return jsonify({"error": "No source content provided to structure."}), 400

    t0 = time.perf_counter()
    try:
        event("template.selected", template=template_name(template_id), blocks=len(blocks))
        # Guided flow sends mode:"auto": an already-structured manuscript
        # (native Word/PDF layout) is preserved in source order instead of
        # being re-classified into sections. Explicit "native"/"rle" keeps
        # the classifier; "manual" stays manual.
        if mode == "preserve" or (auto_mode and mode == "native" and is_structured_source(blocks)):
            assembled = preserve_document(template, blocks, title=title)
            assembled["latency_ms"] = round((time.perf_counter() - t0) * 1000.0, 2)
            event("engine.preserved", since=t0, blocks=len(blocks), **classification_stats(assembled))
            return draft_response(assembled, body)
        event("engine.classifying", blocks=len(blocks))
        if mode == "manual":
            mapping_result = classify_source_blocks_manual(blocks, template)
        else:
            mapping_result = classify_source_blocks_native(blocks, template)

        mapping_result["latency_ms"] = round((time.perf_counter() - t0) * 1000.0, 2)
        event("engine.assembling", blocks=len(blocks))
        assembled = assemble_structured_document(template, blocks, mapping_result, title=title)
        assembled["pipeline_revision"] = "academic-sdi-20261212"
        event("engine.complete", since=t0, template=template_name(template_id),
              mode="manual" if mode == "manual" else "native", blocks=len(blocks),
              **classification_stats(assembled))
        return draft_response(assembled, body)
    except ValueError as e:
        event("engine.failed", level=logging.WARNING, exc=True)
        return jsonify({"error": str(e)}), 502
    except Exception as e:
        event("engine.failed", level=logging.ERROR, exc=True)
        return jsonify({"error": "Research structuring failed"}), 500


@app.route("/api/assemble-document", methods=["POST"])
def assemble_document_route():
    """
    Deterministic backend document assembly from user-adjusted block-to-section mappings.
    Requires no Gemini API access.
    """
    body = read_json_object()
    template_id = str(body.get("template_id", "general")).strip()
    template = get_template(template_id)
    if not template:
        return jsonify({"error": f"Unknown template '{template_id}'"}), 400

    blocks = body.get("blocks") if isinstance(body.get("blocks"), list) else []
    from research_engine.request_validation import validate_blocks_payload
    try:
        validate_blocks_payload(blocks)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    assignments = body.get("assignments") if isinstance(body.get("assignments"), dict) else {}
    title = str(body.get("title", "")).strip() or None

    assigned_map: dict[str, list[str]] = {}
    for b in blocks:
        bid = b.get("id")
        if bid:
            assigned_map[bid] = []
    for sid, bids in assignments.items():
        if isinstance(bids, list):
            for bid in bids:
                if bid in assigned_map and sid not in assigned_map[bid]:
                    assigned_map[bid].append(sid)

    unassigned_ids = [bid for bid, secs in assigned_map.items() if not secs]
    duplicates = [
        {
            "block_id": bid,
            "section_ids": secs,
            "text_preview": next((b.get("text", "")[:160] for b in blocks if b.get("id") == bid), ""),
        }
        for bid, secs in assigned_map.items()
        if len(secs) > 1
    ]
    mapping_result = {
        "block_map": {
            bid: {"block_id": bid, "section_ids": secs, "confidence": 100 if secs else 0, "reason": "User mapping"}
            for bid, secs in assigned_map.items()
        },
        "assignments": assignments,
        "unassigned_ids": unassigned_ids,
        "duplicates": duplicates,
        "batch_count": 0,
    }
    event("engine.assembling", template=template_name(template_id), blocks=len(blocks))
    assembled = assemble_structured_document(template, blocks, mapping_result, title=title)
    event("engine.complete", template=template_name(template_id), mode="manual", blocks=len(blocks),
          **classification_stats(assembled))
    return jsonify(assembled)


@app.route("/api/import-document", methods=["POST"])
def import_document():
    """
    Mode C — Import an existing document (.docx, .pdf, .html, .md, .txt, .rtf)
    preserving structure and formatting wherever technically supported,
    without automatically rewriting any content, and returning clear warnings
    for unsupported formatting elements.
    """
    if "file" not in request.files:
        return jsonify({"error": "No file uploaded"}), 400
    f = request.files["file"]
    raw_name = getattr(f, "filename", "") or "document.txt"
    filename = sanitize_upload_filename(raw_name)
    ext = os.path.splitext(filename)[1].lower().strip(".")

    if ext == "doc":
        return jsonify({
            "error": "Legacy .doc binary format is not supported. Please convert to .docx, .pdf, or .txt."
        }), 400
    if ext not in ALLOWED_EXTENSIONS:
        return jsonify({
            "error": f"Unsupported file type '.{ext}'. Allowed: {', '.join(sorted(ALLOWED_EXTENSIONS))}."
        }), 400

    staged = staged_pdf(f, ext)
    content_bytes = staged or f.read()
    size = staged.stat().st_size if staged else len(content_bytes)
    event("import.start", format=ext if ext in ALLOWED_EXTENSIONS or ext == "dotx" else "unsupported",
          size_bytes=size)
    try:
        f.close()
    except Exception:
        pass
    if not size:
        return jsonify({"error": f"Uploaded file '{filename}' is empty."}), 400

    warnings: list[str] = []
    html_parts: list[str] = []
    title = os.path.splitext(filename)[0].replace("_", " ").replace("-", " ").strip() or "Imported Document"
    pages = 1
    source_pages = []
    plain_text = ""

    if ext == "docx":
        if not DOCX_OK:
            return jsonify({"error": "python-docx is not installed on server for DOCX import."}), 503
        try:
            from docx.oxml.ns import qn
            from research_engine.extraction.docx_extractor import _validate_docx_archive
            archive_error = _validate_docx_archive(content_bytes, filename)
            if archive_error:
                return jsonify({"error": archive_error}), 400
            doc = DocxDocument(io.BytesIO(content_bytes))

            # Detect unsupported Word structures for explicit user warnings
            has_headers_footers = any(
                any(p.text.strip() for p in sec.header.paragraphs) or any(p.text.strip() for p in sec.footer.paragraphs)
                for sec in doc.sections
            )
            if has_headers_footers:
                warnings.append("Word section headers/footers are configured separately in Page Setup and were not merged into body text.")

            body_xml = doc.element.body
            if body_xml.xpath(".//*[local-name()='oMath' or local-name()='oMathPara']"):
                warnings.append("Native Word OMML equations detected; equation formatting may not be preserved verbatim.")
            if body_xml.xpath(".//*[local-name()='drawing' or local-name()='pict']"):
                # Try extracting inline images; warn about vector shapes/charts
                if body_xml.xpath(".//*[local-name()='chart' or local-name()='wsp' or local-name()='txbxContent']"):
                    warnings.append("Embedded Word charts, vector shapes, or text boxes cannot be reconstructed in HTML.")

            # Extract embedded raster images by relationship ID
            rId_to_data_uri: dict[str, str] = {}
            for rel in doc.part.rels.values():
                if "image" in (rel.reltype or ""):
                    try:
                        img_part = rel.target_part
                        ctype = (img_part.content_type or "image/png").lower()
                        if ctype in ("image/png", "image/jpeg", "image/jpg", "image/gif", "image/webp"):
                            b64 = base64.b64encode(img_part.blob).decode("ascii")
                            rId_to_data_uri[rel.rId] = f"data:{ctype};base64,{b64}"
                        else:
                            warnings.append(f"Unsupported embedded image type ({ctype}) omitted.")
                    except Exception:
                        warnings.append("An embedded image could not be extracted.")

            def render_docx_runs(para) -> str:
                buf = []
                # Check for embedded blip images inside runs
                for blip in para._p.xpath(".//*[local-name()='blip']"):
                    embed_id = blip.get(qn("r:embed"))
                    if embed_id and embed_id in rId_to_data_uri:
                        buf.append(f'<img src="{rId_to_data_uri[embed_id]}" alt="Imported figure" style="max-width:100%;margin:8px 0;" />')
                for run in para.runs:
                    txt = html_mod.escape(run.text or "")
                    if not txt:
                        continue
                    if run.bold:
                        txt = f"<strong>{txt}</strong>"
                    if run.italic:
                        txt = f"<em>{txt}</em>"
                    if run.underline:
                        txt = f"<u>{txt}</u>"
                    if run.font and run.font.strike:
                        txt = f"<s>{txt}</s>"
                    buf.append(txt)
                return "".join(buf)

            from docx.table import Table
            from docx.text.paragraph import Paragraph

            list_mode = None  # None | 'ul' | 'ol'
            list_items: list[str] = []

            def flush_list():
                nonlocal list_mode, list_items
                if list_mode and list_items:
                    html_parts.append(f"<{list_mode}>" + "".join(list_items) + f"</{list_mode}>")
                list_mode = None
                list_items = []

            para_map = {p._p: p for p in doc.paragraphs}
            table_map = {t._tbl: t for t in doc.tables}
            plain_chunks = []

            for child in doc.element.body:
                if child in para_map:
                    p = para_map[child]
                    style_name = (p.style.name if p.style else "") or ""
                    inner = render_docx_runs(p)
                    raw_p_text = p.text.strip()
                    if raw_p_text:
                        plain_chunks.append(raw_p_text)

                    if not inner.strip():
                        flush_list()
                        continue

                    low_style = style_name.lower()
                    if low_style.startswith("title"):
                        flush_list()
                        title = raw_p_text or title
                        html_parts.append(f"<h1>{inner}</h1>")
                    elif low_style.startswith("heading 1"):
                        flush_list()
                        html_parts.append(f"<h2>{inner}</h2>")
                    elif low_style.startswith("heading 2"):
                        flush_list()
                        html_parts.append(f"<h3>{inner}</h3>")
                    elif low_style.startswith("heading"):
                        flush_list()
                        html_parts.append(f"<h4>{inner}</h4>")
                    elif "list bullet" in low_style:
                        if list_mode == "ol":
                            flush_list()
                        list_mode = "ul"
                        list_items.append(f"<li>{inner}</li>")
                    elif "list number" in low_style:
                        if list_mode == "ul":
                            flush_list()
                        list_mode = "ol"
                        list_items.append(f"<li>{inner}</li>")
                    else:
                        flush_list()
                        html_parts.append(f"<p>{inner}</p>")
                elif child in table_map:
                    flush_list()
                    tbl = table_map[child]
                    from docx.oxml.ns import qn as _qn
                    rows_data: list[list[dict]] = []
                    vmerge_anchors: dict[int, tuple[int, int]] = {}
                    for r_i, tr in enumerate(tbl._tbl.tr_lst):
                        cell_tag = "th" if r_i == 0 else "td"
                        row_cells_out: list[dict] = []
                        row_txt = []
                        col_idx = 0
                        for tc in tr.tc_lst:
                            tcPr = tc.tcPr
                            cs = 1
                            vm_val = None
                            if tcPr is not None:
                                gs_el = tcPr.find(_qn("w:gridSpan"))
                                if gs_el is not None:
                                    try:
                                        cs = max(1, int(gs_el.get(_qn("w:val")) or 1))
                                    except (TypeError, ValueError):
                                        cs = 1
                                vm_el = tcPr.find(_qn("w:vMerge"))
                                if vm_el is not None:
                                    vm_val = vm_el.get(_qn("w:val")) or "continue"
                            c_raw = re.sub(
                                r"\s+",
                                " ",
                                " ".join("".join(t_el.text or "" for t_el in p_el.findall(f".//{_qn('w:t')}")) for p_el in tc.findall(_qn("w:p"))).strip(),
                            )
                            if vm_val == "continue" and col_idx in vmerge_anchors:
                                ar, ac_i = vmerge_anchors[col_idx]
                                rows_data[ar][ac_i]["rowspan"] = rows_data[ar][ac_i].get("rowspan", 1) + 1
                            else:
                                entry = {"tag": cell_tag, "text": c_raw, "colspan": cs, "rowspan": 1}
                                if vm_val == "restart":
                                    vmerge_anchors[col_idx] = (r_i, len(row_cells_out))
                                else:
                                    vmerge_anchors.pop(col_idx, None)
                                row_cells_out.append(entry)
                                if c_raw:
                                    row_txt.append(c_raw)
                            col_idx += cs
                        if any(row_txt):
                            plain_chunks.append(" | ".join(row_txt))
                        rows_data.append(row_cells_out)
                    if rows_data:
                        rows_html = []
                        for r_cells in rows_data:
                            c_strs = []
                            for ce in r_cells:
                                sp = ""
                                if ce["colspan"] > 1:
                                    sp += f' colspan="{ce["colspan"]}"'
                                if ce["rowspan"] > 1:
                                    sp += f' rowspan="{ce["rowspan"]}"'
                                escaped_c = html_mod.escape(ce["text"]) or "&nbsp;"
                                c_strs.append(f'<{ce["tag"]}{sp}>{escaped_c}</{ce["tag"]}>')
                            rows_html.append("<tr>" + "".join(c_strs) + "</tr>")
                        html_parts.append("<table>" + "".join(rows_html) + "</table>")

            flush_list()
            plain_text = "\n\n".join(plain_chunks)
            pages = max(1, len(plain_chunks) // 10)
        except Exception:
            return jsonify({"error": f"DOCX package is damaged: could not import '{filename}'."}), 400

    elif ext == "pdf":
        if not PDF_OK:
            return jsonify({"error": "PyMuPDF (fitz) is not installed on server for PDF import."}), 503
        try:
            from research_engine.extraction.pdf_extractor import page_image
            doc = fitz.open(staged, filetype="pdf") if staged else fitz.open(stream=content_bytes, filetype="pdf")
            if doc.needs_pass:
                return jsonify({"error": "Unlock the encrypted PDF before importing it."}), 400
            pages = len(doc)
            limit = int(os.environ.get("RESEARCH_MAX_PDF_PAGES", "100"))
            if limit and pages > limit:
                doc.close()
                return jsonify({"error": f"PDF page limit exceeded. Import at most {limit} pages."}), 413
            warnings.append("PDF import preserves text paragraphs and page boundaries; complex multi-column layouts, fonts, and vector tables cannot be reconstructed 1:1.")
            page_texts = []
            media_chars = 0
            progress = app.config.get("RESEARCH_JOB_PROGRESS")
            for p_idx, page in enumerate(doc, start=1):
                if progress:
                    progress("Importing PDF", page=p_idx, pages=pages)
                if p_idx > 1:
                    html_parts.append('<div class="page-break" contenteditable="false"><span class="page-break-label">Page Break</span></div>')
                blocks = page.get_text("blocks", flags=fitz.TEXTFLAGS_BLOCKS & ~fitz.TEXT_PRESERVE_IMAGES)
                info = page.get_image_info()
                if sum(b["width"] * b["height"] for b in info) > 64_000_000 or page.rect.get_area() > 12_000_000:
                    return jsonify({"error": f"Reduce the resolution of PDF page {p_idx} before importing."}), 413
                if not any(b[4].strip() for b in blocks) and (info or page.get_drawings() or page.first_annot):
                    uri = page_image(page, page.get_images(full=True), info, page.get_drawings())
                    media_chars += len(uri)
                    if media_chars > int(os.getenv("RESEARCH_JOB_RESULT_MB", "16")) * 1024**2:
                        return jsonify({"error": f"Page images exceed the import budget at page {p_idx}. Split here."}), 413
                    html_parts.append(f'<p><img src="{uri}" alt="Source page {p_idx}"></p>')
                    warnings.append(f"Page {p_idx} has no text layer. Preserved as an image. Handwriting recognition is unavailable.")
                    fitz.TOOLS.store_shrink(100)
                    continue
                # Preserve raster figures alongside editable text in source order.
                for image in info:
                    clip = fitz.Rect(image["bbox"]) & page.rect
                    if not clip.is_empty:
                        blocks.append((*clip, None))
                p_chunks = []
                for blk in sorted(blocks, key=lambda b: (round(b[1], 1), round(b[0], 1))):
                    if blk[4] is None:
                        clip = fitz.Rect(blk[:4])
                        scale = min(2, (4_000_000 / max(1, clip.get_area())) ** .5)
                        raw = page.get_pixmap(matrix=fitz.Matrix(scale, scale), clip=clip).tobytes("jpeg", jpg_quality=90)
                        uri = "data:image/jpeg;base64," + base64.b64encode(raw).decode("ascii")
                        media_chars += len(uri)
                        if media_chars > int(os.getenv("RESEARCH_JOB_RESULT_MB", "16")) * 1024**2:
                            return jsonify({"error": f"Figures exceed the import budget at page {p_idx}. Split here."}), 413
                        html_parts.append(f'<p><img src="{uri}" alt="Figure from page {p_idx}"></p>')
                        fitz.TOOLS.store_shrink(100)
                        continue
                    txt = (blk[4] or "").strip() if len(blk) >= 5 else ""
                    if not txt:
                        continue
                    p_chunks.append(txt)
                    escaped = html_mod.escape(txt).replace("\n", "<br>")
                    html_parts.append(f"<p>{escaped}</p>")
                if p_chunks:
                    page_texts.append("\n\n".join(p_chunks))
                    source_pages.append({"page": p_idx, "text": page_texts[-1]})
            plain_text = "\n\n".join(page_texts)
            if not plain_text and not media_chars:
                return jsonify({"error":"PDF has no readable text or page images."}), 400
        except Exception:
            return jsonify({"error": f"Could not import PDF '{filename}'. The file may be corrupted or encrypted."}), 400
        finally:
            if "doc" in locals() and not doc.is_closed:
                doc.close()

    else:
        raw_txt = ""
        for enc in ["utf-8", "utf-8-sig", "latin-1", "cp1252"]:
            try:
                raw_txt = content_bytes.decode(enc)
                break
            except UnicodeDecodeError:
                continue
        if not raw_txt:
            raw_txt = content_bytes.decode("utf-8", errors="ignore")

        if ext in ("html", "htm"):
            p = _SimpleHTMLTreeParser()
            p.feed(raw_txt)
            p.close()
            html_parts.append(_render_nodes_to_safe_html(p.root.children))
            plain_text = _node_plain_text(p.root)
            warnings.append("Imported HTML was sanitized to remove scripts, styles, and unsupported interactive tags.")
        elif ext == "rtf":
            plain_text = _strip_rtf(raw_txt)
            for line_block in re.split(r"\n\s*\n+", plain_text.replace("\r\n", "\n")):
                blk = line_block.strip()
                if blk:
                    html_parts.append(f"<p>{html_mod.escape(blk).replace(chr(10), '<br>')}</p>")
        elif ext == "md":
            plain_text = raw_txt
            found_h1 = False
            # Preserve markdown structure deterministically on backend
            for line_block in re.split(r"\n\s*\n+", raw_txt.replace("\r\n", "\n")):
                blk = line_block.strip()
                if not blk:
                    continue
                hm = re.match(r"^(#{1,4})\s+(.+)$", blk)
                if hm:
                    lvl = min(4, len(hm.group(1)))
                    if lvl == 1 and not found_h1:
                        title = hm.group(2).strip()
                        found_h1 = True
                    html_parts.append(f"<h{lvl}>{html_mod.escape(hm.group(2))}</h{lvl}>")
                else:
                    html_parts.append(f"<p>{html_mod.escape(blk).replace(chr(10), '<br>')}</p>")
        else:
            plain_text = raw_txt
            for line_block in re.split(r"\n\s*\n+", raw_txt.replace("\r\n", "\n")):
                blk = line_block.strip()
                if blk:
                    html_parts.append(f"<p>{html_mod.escape(blk).replace(chr(10), '<br>')}</p>")
        pages = max(1, len(plain_text.splitlines()) // 40)

    if not plain_text.strip() and not html_parts:
        return jsonify({"error": f"No readable content found in '{filename}'."}), 400

    source = {"filename": filename, "text": plain_text}
    if source_pages:
        source["pages_list"] = source_pages
    event("import.extracted", pages=pages, size_bytes=size)
    original_passages = extract_source_blocks(sources=[source]) if plain_text.strip() else []

    return processing_response({
        "filename": filename,
        "type": ext,
        "title": title,
        "blocks": original_passages,
        "html": "\n".join(html_parts),
        "text": plain_text,
        "pages": pages,
        "word_count": len(re.findall(r"\w+", plain_text)),
        "warnings": warnings,
    })


@app.route("/api/import-template", methods=["POST"])
def import_template():
    """
    Import a template (.docx or .dotx) returning page width, typography settings,
    and warnings for unsupported structures. Does NOT copy content into the body.
    """
    if "file" not in request.files:
        return jsonify({"error": "No file uploaded"}), 400
    f = request.files["file"]
    raw_name = getattr(f, "filename", "") or "template.docx"
    filename = sanitize_upload_filename(raw_name)
    ext = os.path.splitext(filename)[1].lower().strip(".")

    if ext not in ("docx", "dotx"):
        return jsonify({"error": f"Unsupported template type '.{ext}'. Allowed: .docx, .dotx."}), 400
    if not DOCX_OK:
        return jsonify({"error": "python-docx is not installed on server for template import."}), 503

    content_bytes = f.read()
    event("import.start", format=ext if ext in ALLOWED_EXTENSIONS or ext == "dotx" else "unsupported",
          size_bytes=len(content_bytes))
    try:
        f.close()
    except Exception:
        pass
    if not content_bytes:
        return jsonify({"error": f"Uploaded file '{filename}' is empty."}), 400

    try:
        from research_engine.structuring.word_template import read_word_template
        tpl_data = read_word_template(content_bytes)
        page = dict(tpl_data["page"])
        w_mm = round(float(page.get("width_mm", 210)), 1)
        h_mm = round(float(page.get("height_mm", 297)), 1)
        if abs(w_mm - 210) <= 1.0 and abs(h_mm - 297) <= 1.0:
            page["size"] = "A4"
        elif (abs(w_mm - 215.9) <= 1.0 and abs(h_mm - 279.4) <= 1.0) or (round(w_mm) == 216 and round(h_mm) == 279):
            page["size"] = "Letter"
        typography = dict(tpl_data["typography"])
        raw_pt = typography.get("body_size_pt", 11)
        typography["body_size_pt"] = int(raw_pt) if float(raw_pt).is_integer() else float(raw_pt)
        typography["page_width_mm"] = page["width_mm"]
        typography["page_height_mm"] = page["height_mm"]
        layout = dict(tpl_data["layout"])
        layout.setdefault("paragraph_spacing_pt", typography.get("paragraph_spacing_pt", 6))

        return jsonify({
            "filename": filename,
            "type": ext,
            "page": page,
            "layout": layout,
            "page_width_mm": page["width_mm"],
            "page_height_mm": page["height_mm"],
            "typography": typography,
            "warnings": list(tpl_data.get("warnings") or []),
        })
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    except Exception:
        return jsonify({"error": f"Could not import template '{filename}'. The file may be corrupted."}), 400


@app.route("/api/structure-preview", methods=["POST"])
def structure_preview():
    """
    Preview structured document output without running the full RLE classifier.
    Returns block-to-section assignments using a lightweight pass, preserving
    all source blocks for user adjustment before final structuring.
    """
    body = read_json_object()
    template_id = str(body.get("template_id", "general")).strip()
    template = get_template(template_id)
    if not template:
        return jsonify({"error": f"Unknown template '{template_id}'"}), 400

    mode = str(body.get("mode", "native")).strip().lower()
    auto_mode = mode == "auto"
    if mode in ("rle", "auto"):
        mode = "native"
    if mode not in ("native", "manual", "preserve"):
        return jsonify({"error": f"Unsupported structuring mode '{mode}'. Use 'native' (RLE), 'preserve', or 'manual'."}), 400

    title = str(body.get("title", "")).strip() or None
    session_id = body.get("session_id")
    session_data = None
    if session_id:
        token = (
            request.headers.get("X-Session-Token")
            or body.get("session_token")
            or request.cookies.get("researchai_session_token")
        )
        session_data, err = SESSIONS.get(session_id, token)
        if err:
            status = 403 if "Unauthorized" in err else 404
            return jsonify({"error": err}), status

    raw_text = str(body.get("text") or "").strip()
    sources = body.get("sources") if isinstance(body.get("sources"), list) else None
    provided_blocks = body.get("blocks") if isinstance(body.get("blocks"), list) else None

    if provided_blocks is not None:
        from research_engine.request_validation import validate_blocks_payload
        try:
            validate_blocks_payload(provided_blocks)
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400
        blocks = []
        for pos, pb in enumerate(provided_blocks):
            txt = str(pb.get("text") or "").strip()
            if not txt and not str(pb.get("image_data") or ""):
                continue
            fname = str(pb.get("filename") or pb.get("source_file") or "Source Notes")
            bid = str(pb.get("id") or f"B{pos + 1}")
            blk_item = {
                "id": bid,
                "text": txt,
                "filename": fname,
                "position": int(pb.get("position", pos)),
                "page": int(pb.get("page") or 1),
                "content_type": str(pb.get("content_type") or "paragraph"),
                "table_cells": pb.get("table_cells") if isinstance(pb.get("table_cells"), list) else None,
                "image_data": str(pb.get("image_data") or ""),
                "metadata": pb.get("metadata") if isinstance(pb.get("metadata"), dict) else {},
                "detected_heading": str(pb.get("detected_heading", "")),
                "is_heading_only": bool(pb.get("is_heading_only", False)),
                "candidate_sections": [],
                "classification_score": 0.0,
                "confidence": 0,
                "status": "pending",
                "word_count": len(re.findall(r"\w+", txt)),
                "char_count": len(txt),
            }
            for extra_key in ("source_heading_role", "section_role", "heading_level", "review_reason", "caption_text", "source_only", "source_index", "evidence_role", "verified_heading",
                              "doc_id", "source_identity", "source_position", "source_location", "formula"):
                if extra_key in pb and pb[extra_key] is not None:
                    blk_item[extra_key] = pb[extra_key]
            blocks.append(blk_item)
    elif session_data and not raw_text and not sources:
        blocks = session_data.get("blocks") or extract_source_blocks(
            sources=session_data.get("sources"),
            raw_text=session_data.get("text", ""),
        )
    else:
        blocks = extract_source_blocks(sources=sources, raw_text=raw_text)

    if not blocks:
        return jsonify({"error": "No source content provided to structure."}), 400

    event("template.selected", template=template_name(template_id), blocks=len(blocks))
    if mode == "manual":
        mapping_result = classify_source_blocks_manual(blocks, template)
        event("engine.assembling", blocks=len(blocks))
        assembled = assemble_structured_document(template, blocks, mapping_result, title=title)
    elif mode == "preserve" or (auto_mode and is_structured_source(blocks)):
        assembled = preserve_document(template, blocks, title=title)
    else:
        from research_engine.intelligence.section_classifier import classify_blocks_rle
        mapping_result = classify_blocks_rle(blocks, template)
        event("engine.assembling", blocks=len(blocks))
        assembled = assemble_structured_document(template, blocks, mapping_result, title=title)
    event("engine.preview", template=template_name(template_id), blocks=len(blocks), **classification_stats(assembled))
    # Trim to preview fields only
    preview = {
        "title": assembled.get("title", ""),
        "template_id": assembled.get("template_id", template_id),
        "assembled_html": assembled.get("assembled_html", ""),
        "source_only_ids": assembled.get("source_only_ids", []),
        "unassigned_ids": assembled.get("unassigned_ids", []),
        "ambiguous_ids": assembled.get("ambiguous_ids", []),
        "duplicates": assembled.get("duplicates", []),
        "assignments": assembled.get("assignments", {}),
        "block_map": assembled.get("block_map", {}),
        "all_blocks_accounted": assembled.get("all_blocks_accounted", True),
        "missing_sections": assembled.get("missing_sections", []),
        "references": assembled.get("references", []),
        "block_count": len(blocks),
        "mode_used": assembled.get("mode_used", "native"),
        "engine_name": assembled.get("engine_name", "RLE"),
    }
    return jsonify(preview)


@app.route("/api/convert-citations", methods=["POST"])
def convert_citations():
    """
    Convert citation format in provided text (APA <-> IEEE) strictly using existing
    references parsed from the document. Never fabricates missing bibliography entries.
    Unmatched inline citations remain unchanged and are reported.
    """
    body = read_json_object()
    text = str(body.get("text", "")).strip()
    direction = str(body.get("direction", "apa-ieee")).strip().lower()

    if not text:
        return jsonify({"error": "No text provided"}), 400

    ref_match = re.search(r'(?im)^(References|Bibliography|Works Cited)\s*\r?\n([\s\S]*)$', text)
    if not ref_match:
        return jsonify({
            "converted_text": text,
            "direction": direction,
            "converted_count": 0,
            "unmatched_citations": [],
            "warnings": ["No References section found; citations left unchanged without fabricating bibliography entries."],
        })

    body_text = text[:ref_match.start()]
    ref_heading = ref_match.group(1)
    ref_lines = [line.strip() for line in ref_match.group(2).splitlines() if line.strip()]

    converted_count = 0
    unmatched: list[str] = []
    converted_refs: list[str] = []

    if direction == "apa-ieee":
        lookup: dict[tuple[str, str], int] = {}
        next_num = 1
        for line in ref_lines:
            existing_num = re.match(r'^\[(\d+)\]\s*(.+)$', line)
            if existing_num:
                num = int(existing_num.group(1))
                rest = existing_num.group(2).strip()
                out_line = line
            else:
                num = next_num
                rest = line
                out_line = f"[{num}] {rest}"
                converted_count += 1
            next_num = max(next_num, num) + 1
            converted_refs.append(out_line)
            yr_m = re.search(r'\(((?:19|20)\d{2})[a-z]?\)', rest)
            if yr_m:
                before_yr = rest[:yr_m.start()].strip()
                first_author = before_yr.split(',')[0].strip() if ',' in before_yr else (before_yr.split()[0] if before_yr.split() else '')
                surname = re.sub(r'[^a-zA-Z\-]', '', first_author.split()[-1] if first_author.split() else '').lower()
                if surname:
                    lookup[(surname, yr_m.group(1))] = num

        def _replace_apa_inline(match: re.Match) -> str:
            nonlocal converted_count
            author = re.sub(r'[^a-zA-Z\-]', '', match.group(1)).lower()
            year = match.group(2)[:4]
            if (author, year) in lookup:
                converted_count += 1
                return f"[{lookup[(author, year)]}]"
            unmatched.append(match.group(0))
            return match.group(0)

        new_body = re.sub(
            r'\(([A-Z][A-Za-z\'\-]+)(?:\s+(?:et\s+al\.|(?:&|and)\s+[A-Z][A-Za-z\'\-]+))?,\s*((?:19|20)\d{2}[a-z]?)(?:,\s*[^)]+)?\)',
            _replace_apa_inline,
            body_text,
        )
    elif direction == "ieee-apa":
        lookup_num: dict[str, tuple[str, str]] = {}
        for line in ref_lines:
            num_m = re.match(r'^\[(\d+)\]\s*(.+)$', line)
            if not num_m:
                converted_refs.append(line)
                continue
            num_str = num_m.group(1)
            rest = num_m.group(2).strip()
            converted_refs.append(rest)
            converted_count += 1
            yr_m = re.search(r'\(((?:19|20)\d{2})[a-z]?\)', rest)
            if yr_m:
                before_yr = rest[:yr_m.start()].strip()
                first_author = before_yr.split(',')[0].strip() if ',' in before_yr else (before_yr.split()[-1] if before_yr.split() else '')
                surname = first_author.split()[-1] if first_author.split() else first_author
                if surname:
                    lookup_num[num_str] = (surname.strip('.,'), yr_m.group(1))

        def _replace_ieee_inline(match: re.Match) -> str:
            nonlocal converted_count
            num_str = match.group(1)
            if num_str in lookup_num:
                converted_count += 1
                surname, year = lookup_num[num_str]
                return f"({surname}, {year})"
            unmatched.append(match.group(0))
            return match.group(0)

        new_body = re.sub(r'\[(\d+)\]', _replace_ieee_inline, body_text)
    else:
        new_body = body_text
        converted_refs = ref_lines

    new_text = new_body + f"{ref_heading}\n" + "\n".join(converted_refs)
    return jsonify({
        "converted_text": new_text,
        "direction": direction,
        "converted_count": converted_count,
        "unmatched_citations": unmatched,
    })


@app.route("/api/rewrite", methods=["POST"])
def rewrite():
    """Local RLE selection analysis / extractive condensation / explanation (no generative rewrite fabrication)."""
    body = read_json_object()
    section_text = body.get("text", "").strip()
    if not section_text:
        return jsonify({"error": "No section text provided"}), 400
    action = str(body.get("action") or "explain").strip().lower()
    if action in ("compress", "summarize"):
        summ = extractive_summarize(section_text, max_sentences=3)
        out = summ.get("summary") or section_text
    elif action == "detect_missing":
        res = ai_dock.answer_question("What is missing or needs attention in this text?", attached_text=section_text, context_scope="selected_text", use_qwen=False)
        out = res.get("answer", "")
    else:
        res = ai_dock.answer_question(f"Explain the key points of this passage ({action})", attached_text=section_text, context_scope="selected_text", use_qwen=False)
        out = res.get("answer", "")
    return sse_text_response(out or section_text)


@app.route("/api/chat", methods=["POST"])
def chat():
    """Stream local RLE Ask response for backwards compatibility."""
    body = read_json_object()
    message = body.get("message", "").strip()
    document_context = body.get("document_context", "")
    if not document_context and body.get("session_id"):
        resolved, _, err_resp = resolve_session_text(body, ())
        if err_resp:
            return err_resp
        document_context = resolved
    if not message:
        return jsonify({"error": "No message provided"}), 400
    res = ai_dock.answer_question(
        question=message,
        attached_text=document_context,
        context_scope="selected_text" if document_context else "current_document",
        use_qwen=bool(body.get("use_qwen", True)),
    )
    return sse_text_response(res.get("answer", ""))


@app.route("/api/quality-score", methods=["POST"])
def quality_score():
    """Deterministic RLE structural quality score grounded strictly in validation rules."""
    body = read_json_object()
    paper, _, err_resp = resolve_session_text(body, ("paper", "text"))
    if err_resp:
        return err_resp
    if not paper:
        return jsonify({"error": "No paper text provided"}), 400

    template_id = str(body.get("template_id") or "general").strip()
    template = get_template(template_id) or get_template("general")
    blocks = extract_source_blocks(raw_text=paper)
    mapping = classify_source_blocks_native(blocks, template)
    val = validate_structured_document(template, blocks, mapping, "")
    ref_texts = [b.get("text", "") for b in blocks if b.get("assigned_section") == "references" or "ref" in (b.get("detected_heading") or "").lower()]
    ref_info = analyze_references(paper, ref_texts)

    total_req = max(1, sum(1 for s in template.get("sections", []) if s.get("required")))
    missing_req = len(val.get("missing_required_sections", []))
    struct_score = max(0, int(round(15 * (total_req - missing_req) / total_req)))
    cite_total = len(ref_info.get("in_text_numeric_citations", [])) + len(ref_info.get("in_text_author_year_citations", []))
    cite_score = min(10, cite_total * 2)
    ref_score = 5 if not ref_info.get("uncited_reference_numbers") and not ref_info.get("missing_reference_numbers") else 2
    issues = val.get("issues", [])
    overall = max(25, min(95, 55 + struct_score * 2 + cite_score - len(issues) * 4))
    grade = "A" if overall >= 85 else ("B+" if overall >= 75 else ("B" if overall >= 65 else "C"))

    return jsonify(validate_quality_score_response({
        "overall": overall,
        "breakdown": {
            "structure_completeness": struct_score,
            "citation_quality": cite_score,
            "novelty": 10,
            "grammar_language": 8,
            "academic_tone": 8,
            "methodology": 12 if "methodology" in mapping.get("assignments", {}) and mapping["assignments"]["methodology"] else 6,
            "result_clarity": 8 if "results" in mapping.get("assignments", {}) and mapping["assignments"]["results"] else 4,
            "logical_flow": 8,
            "reference_consistency": ref_score,
        },
        "grade": grade,
        "journal_readiness": "Needs Minor Revision" if missing_req == 0 and len(issues) <= 2 else "Needs Major Revision",
        "strengths": [c.get("title", "") for c in val.get("checks", []) if c.get("passed")][:5],
        "critical_issues": [i.get("message", "") for i in issues][:5],
        "recommendations": [
            {"priority": "High" if i.get("severity") == "error" else "Medium", "action": i.get("action", ""), "section": i.get("location", "")}
            for i in issues[:8]
        ],
        "estimated_acceptance_chance": "Local RLE structural assessment only",
    }))


@app.route("/api/templates", methods=["GET"])
def get_templates():
    """Return all deterministic academic/research templates."""
    return jsonify({"templates": list_templates()})


@app.route("/api/validate-document", methods=["POST"])
def validate_document_route():
    """Run native deterministic validation checks on editor HTML & block mappings without AI."""
    body = read_json_object()
    template_id = str(body.get("template_id") or "general").strip()
    template = get_template(template_id) or get_template("general")
    blocks = body.get("blocks") if isinstance(body.get("blocks"), list) else []
    from research_engine.request_validation import validate_blocks_payload
    try:
        validate_blocks_payload(blocks)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    assignments = body.get("assignments") if isinstance(body.get("assignments"), dict) else {}
    unassigned_ids = body.get("unassigned_ids") if isinstance(body.get("unassigned_ids"), list) else []
    ambiguous_ids = body.get("ambiguous_ids") if isinstance(body.get("ambiguous_ids"), list) else []
    html_content = str(body.get("html") or "")
    mapping_result = {
        "assignments": assignments,
        "unassigned_ids": unassigned_ids,
        "ambiguous_ids": ambiguous_ids,
    }
    report = validate_structured_document(template, blocks, mapping_result, html_content)
    return jsonify(report)


# ── RLE AI Dock Routes (Ask | Plan | Agent Coming Soon | External Workspace) ─

@app.route("/api/ai-dock/status", methods=["GET"])
def ai_dock_status():
    """Return RLE model capabilities, active memory usage, and AI Dock mode specs."""
    return jsonify(ai_dock.get_ai_dock_status())


@app.route("/api/ai-dock/ask", methods=["POST"])
def ai_dock_ask():
    """Answer user questions strictly from live document/selection context using Hybrid RLE Retrieval."""
    body = read_json_object()
    question = str(body.get("question") or body.get("message") or "").strip()
    if not question:
        return jsonify({"error": "Question cannot be empty."}), 400

    template_id = str(body.get("template_id") or "general").strip()
    template = get_template(template_id) or get_template("general")
    blocks = body.get("blocks") if isinstance(body.get("blocks"), list) else []
    from research_engine.request_validation import validate_blocks_payload
    try:
        validate_blocks_payload(blocks)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    assignments = body.get("assignments") if isinstance(body.get("assignments"), dict) else {}
    unassigned_ids = body.get("unassigned_ids") if isinstance(body.get("unassigned_ids"), list) else []
    ambiguous_ids = body.get("ambiguous_ids") if isinstance(body.get("ambiguous_ids"), list) else []
    html_content = str(body.get("html") or "")
    context_scope = str(body.get("context_scope") or "current_document").strip()
    attached_text = str(body.get("attached_context") or "").strip()
    use_qwen = bool(body.get("use_qwen", True))

    result = ai_dock.answer_question(
        question=question,
        html_content=html_content,
        blocks=blocks,
        template=template,
        mapping_result={
            "assignments": assignments,
            "unassigned_ids": unassigned_ids,
            "ambiguous_ids": ambiguous_ids,
        },
        context_scope=context_scope,
        attached_text=attached_text,
        use_qwen=use_qwen,
    )
    return jsonify(result)


@app.route("/api/ai-dock/ask/cancel", methods=["POST"])
def ai_dock_ask_cancel():
    """Cancel any active local Qwen inference loop cleanly."""
    ai_dock.MODEL_MANAGER.cancel_generation()
    return jsonify({"cancelled": True})


@app.route("/api/ai-dock/plan", methods=["POST"])
def ai_dock_plan():
    """Generate categorized actionable document improvement plan grounded in native validation."""
    body = read_json_object()
    template_id = str(body.get("template_id") or "general").strip()
    template = get_template(template_id) or get_template("general")
    blocks = body.get("blocks") if isinstance(body.get("blocks"), list) else []
    from research_engine.request_validation import validate_blocks_payload
    try:
        validate_blocks_payload(blocks)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    assignments = body.get("assignments") if isinstance(body.get("assignments"), dict) else {}
    unassigned_ids = body.get("unassigned_ids") if isinstance(body.get("unassigned_ids"), list) else []
    ambiguous_ids = body.get("ambiguous_ids") if isinstance(body.get("ambiguous_ids"), list) else []
    html_content = str(body.get("html") or "")
    use_qwen = bool(body.get("use_qwen", False))

    plan = ai_dock.generate_improvement_plan(
        template=template,
        blocks=blocks,
        mapping_result={
            "assignments": assignments,
            "unassigned_ids": unassigned_ids,
            "ambiguous_ids": ambiguous_ids,
        },
        html_content=html_content,
        use_qwen=use_qwen,
    )
    return jsonify(plan)


@app.route("/api/ai-dock/unload", methods=["POST"])
def ai_dock_unload():
    """Explicitly unload loaded MiniLM/Qwen runtimes from RAM."""
    ai_dock.MODEL_MANAGER.unload_all()
    return jsonify({"unloaded": True, "capabilities": ai_dock.MODEL_MANAGER.get_capabilities()})


# ── Phase 3: Document Export Helpers & Routes ────────────────────────────────

class HtmlDepthError(ValueError):
    """Raised when HTML nesting exceeds safe limits."""


class _SafeDOMNode:
    __slots__ = ("tag", "attrs", "children", "text")

    def __init__(self, tag: str = "", attrs: dict | None = None, text: str = ""):
        self.tag = tag
        self.attrs = attrs or {}
        self.children: list[_SafeDOMNode] = []
        self.text = text


class _SimpleHTMLTreeParser(HTMLParser):
    VOID_TAGS = {"br", "hr", "img"}
    SKIP_TAGS = {"script", "style", "iframe", "object", "embed", "svg", "button"}
    MAX_DEPTH = 100

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = _SafeDOMNode("root")
        self._stack = [self.root]
        self._skip_depth = 0

    def handle_starttag(self, tag, attrs):
        if len(self._stack) > self.MAX_DEPTH:
            raise HtmlDepthError("HTML document exceeds maximum nesting depth.")
        t = tag.lower()
        attr_map = {k.lower(): (v or "") for k, v in attrs}
        cls_tokens = set(attr_map.get("class", "").split())
        if self._skip_depth > 0:
            if t not in self.VOID_TAGS:
                self._skip_depth += 1
            return
        if t in self.SKIP_TAGS or "ui-only" in cls_tokens or "source-badge" in cls_tokens or "page-break-label" in cls_tokens:
            if t not in self.VOID_TAGS:
                self._skip_depth = 1
            return
        node = _SafeDOMNode(tag=t, attrs=attr_map)
        self._stack[-1].children.append(node)
        if t not in self.VOID_TAGS:
            self._stack.append(node)

    def handle_endtag(self, tag):
        t = tag.lower()
        if self._skip_depth > 0:
            if t not in self.VOID_TAGS:
                self._skip_depth -= 1
            return
        for i in range(len(self._stack) - 1, 0, -1):
            if self._stack[i].tag == t:
                del self._stack[i:]
                break

    def handle_data(self, data):
        if self._skip_depth > 0 or not data:
            return
        self._stack[-1].children.append(_SafeDOMNode(tag="#text", text=data))


def _node_plain_text(node: _SafeDOMNode) -> str:
    if node.tag == "#text":
        return node.text
    if node.tag == "br":
        return "\n"
    return "".join(_node_plain_text(c) for c in node.children)


def _filter_reference_nodes(nodes: list[_SafeDOMNode], include_refs: bool) -> list[_SafeDOMNode]:
    if include_refs:
        return nodes
    filtered = []
    skipping_refs = False
    ref_heading_re = re.compile(r'^(?:\d+\.?\s*)?(?:references|bibliography|works cited)\b', re.I)
    for node in nodes:
        if node.tag in ("h1", "h2", "h3", "h4"):
            heading_txt = _node_plain_text(node).strip()
            if ref_heading_re.match(heading_txt):
                skipping_refs = True
                continue
            elif skipping_refs and node.tag in ("h1", "h2"):
                skipping_refs = False
        if not skipping_refs:
            filtered.append(node)
    return filtered


def _collect_headings(nodes: list[_SafeDOMNode]) -> list[tuple[int, str]]:
    headings = []
    for node in nodes:
        if node.tag in ("h1", "h2", "h3"):
            txt = _node_plain_text(node).strip()
            if txt:
                headings.append((int(node.tag[1]), txt))
    return headings


def _add_docx_page_number_field(run):
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    fld_begin = OxmlElement("w:fldChar")
    fld_begin.set(qn("w:fldCharType"), "begin")
    instr = OxmlElement("w:instrText")
    instr.set(qn("xml:space"), "preserve")
    instr.text = "PAGE"
    fld_sep = OxmlElement("w:fldChar")
    fld_sep.set(qn("w:fldCharType"), "separate")
    fld_end = OxmlElement("w:fldChar")
    fld_end.set(qn("w:fldCharType"), "end")
    run._r.append(fld_begin)
    run._r.append(instr)
    run._r.append(fld_sep)
    run._r.append(fld_end)


def _collect_referenced_anchors(nodes: list[_SafeDOMNode]) -> set[str]:
    anchors: set[str] = set()
    for n in nodes:
        if n.tag == "a":
            href = (n.attrs.get("href") or "").strip()
            if href.startswith("#") and len(href) > 1:
                anchors.add(href[1:])
        if n.children:
            anchors.update(_collect_referenced_anchors(n.children))
    return anchors


def _add_docx_bookmark_start(paragraph, bm_id: int, name: str):
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    start = OxmlElement("w:bookmarkStart")
    start.set(qn("w:id"), str(bm_id))
    start.set(qn("w:name"), name)
    paragraph._p.append(start)


def _add_docx_bookmark_end(paragraph, bm_id: int):
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    end = OxmlElement("w:bookmarkEnd")
    end.set(qn("w:id"), str(bm_id))
    paragraph._p.append(end)


def _safe_docx_href(href: str) -> str | None:
    if not href:
        return None
    if "\ufffd" in href or any(ord(ch) < 32 for ch in href):
        return None
    low = href.lower()
    if low.startswith(("http://", "https://", "mailto:")):
        return href
    return None


def _add_docx_hyperlink_run(paragraph, target: str, node: _SafeDOMNode, style_flags: dict, is_anchor: bool = False):
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.opc.constants import RELATIONSHIP_TYPE

    h_el = OxmlElement("w:hyperlink")
    if is_anchor:
        h_el.set(qn("w:anchor"), target)
    else:
        r_id = paragraph.part.relate_to(target, RELATIONSHIP_TYPE.HYPERLINK, is_external=True)
        h_el.set(qn("r:id"), r_id)

    link_text = _node_plain_text(node)
    r_el = OxmlElement("w:r")
    r_pr = OxmlElement("w:rPr")
    r_color = OxmlElement("w:color")
    r_color.set(qn("w:val"), "1D4ED8")
    r_u = OxmlElement("w:u")
    r_u.set(qn("w:val"), "single")
    r_pr.append(r_color)
    r_pr.append(r_u)
    if style_flags.get("bold"):
        r_pr.append(OxmlElement("w:b"))
    if style_flags.get("italic"):
        r_pr.append(OxmlElement("w:i"))
    r_el.append(r_pr)
    t_el = OxmlElement("w:t")
    t_el.set(qn("xml:space"), "preserve")
    t_el.text = link_text
    r_el.append(t_el)
    h_el.append(r_el)
    paragraph._p.append(h_el)


def _emit_docx_inline_runs(paragraph, node: _SafeDOMNode, style_flags: dict | None = None):
    from docx.shared import Pt

    flags = dict(style_flags or {})
    if node.tag == "#text":
        txt = node.text
        if txt:
            # Split tabs so OOXML preserves explicit w:tab elements cleanly.
            parts = txt.split("\t")
            for idx, part_txt in enumerate(parts):
                if part_txt:
                    run = paragraph.add_run(part_txt)
                    if flags.get("bold"):
                        run.bold = True
                    if flags.get("italic"):
                        run.italic = True
                    if flags.get("underline"):
                        run.underline = True
                    if flags.get("strike"):
                        run.font.strike = True
                    if flags.get("sub"):
                        run.font.subscript = True
                    if flags.get("sup"):
                        run.font.superscript = True
                    if flags.get("code"):
                        run.font.name = "Courier New"
                        run.font.size = Pt(10)
                if idx < len(parts) - 1:
                    paragraph.add_run().add_tab()
        return

    if node.tag == "br":
        paragraph.add_run("\n")
        return

    if node.tag == "a":
        href = (node.attrs.get("href") or "").strip()
        if href.startswith("#") and len(href) > 1:
            _add_docx_hyperlink_run(paragraph, href[1:], node, flags, is_anchor=True)
            return
        safe_url = _safe_docx_href(href)
        if safe_url:
            _add_docx_hyperlink_run(paragraph, safe_url, node, flags, is_anchor=False)
            return

    next_flags = dict(flags)
    if node.tag in ("strong", "b"):
        next_flags["bold"] = True
    elif node.tag in ("em", "i"):
        next_flags["italic"] = True
    elif node.tag == "u":
        next_flags["underline"] = True
    elif node.tag in ("s", "strike"):
        next_flags["strike"] = True
    elif node.tag == "sub":
        next_flags["sub"] = True
    elif node.tag == "sup":
        next_flags["sup"] = True
    elif node.tag == "code" or "equation" in node.attrs.get("class", ""):
        next_flags["code"] = True

    for child in node.children:
        _emit_docx_inline_runs(paragraph, child, next_flags)


def _set_docx_columns(section, num_cols: int, gap_mm: float = 4.2):
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    sectPr = section._sectPr
    cols = sectPr.find(qn("w:cols"))
    if cols is None:
        cols = OxmlElement("w:cols")
        sectPr.append(cols)
    cols.set(qn("w:equalWidth"), "1")
    cols.set(qn("w:num"), str(max(1, min(2, int(num_cols)))))
    # Twips: 1 mm ~= 56.6929 twips
    cols.set(qn("w:space"), str(int(round(gap_mm * 56.69))))


def _decode_safe_docx_image(node: _SafeDOMNode) -> bytes | None:
    src = node.attrs.get("src", "")
    m = re.match(r'^data:image/(png|jpeg|jpg|gif|webp);base64,([A-Za-z0-9+/=\s]+)$', src)
    if not m:
        return None
    try:
        raw_bytes = base64.b64decode(m.group(2), validate=True)
        if len(raw_bytes) > 10 * 1024 * 1024:
            return None
        from PIL import Image
        with Image.open(io.BytesIO(raw_bytes)) as _im:
            _im.load()
            fmt = (_im.format or "").upper()
            mode = (_im.mode or "").upper()
            # Convert non-JFIF or non-RGB JPEGs (e.g. CMYK) and WebP to PNG so Word renders reliably.
            if fmt == "WEBP" or (fmt == "JPEG" and (mode not in ("RGB", "L") or b"JFIF" not in raw_bytes[:32])):
                out_bio = io.BytesIO()
                converted = _im.convert("RGBA" if mode in ("RGBA", "LA", "PA") else "RGB")
                converted.save(out_bio, format="PNG")
                return out_bio.getvalue()
        return raw_bytes
    except Exception:
        return None


def _docx_source_attrs(node: _SafeDOMNode) -> dict:
    meta = {}
    for key in (
        "data-block-id", "data-section-id", "data-source", "data-page", "data-source-file",
        "data-section", "data-author", "data-span", "data-formula", "data-figure-caption", "data-document-title", "data-keep-next", "data-source-crop",
    ):
        val = (node.attrs.get(key) or "").strip()
        if val:
            meta[key] = val
    return meta


def _layout_parts(nodes, cfg, bridge=False):
    """Identify the front matter from semantic markup, never by rewriting prose."""
    meaningful = [n for n in nodes if n.tag != "#text" or n.text.strip()]
    first = meaningful[0] if meaningful else None
    front = []
    if first and first.tag == "h1" and (bridge or cfg.get("id") or first.attrs.get("data-document-title")
            or "document-title" in first.attrs.get("class", "").split()):
        front.append(first)
        for node in meaningful[1:]:
            role = node.attrs.get("data-section-id") or node.attrs.get("data-section")
            if role in {"author", "authors", "affiliation", "publication_metadata"} or node.attrs.get("data-author"):
                front.append(node)
            else:
                break
    return front


def _build_docx_bytes(title: str, fmt: str, html_body: str, options: dict, layout_config: dict | None = None, editor_bridge: bool = False, sources=None, repairs=None) -> bytes:
    if editor_bridge and sources is None:
        sources = {}
    if not DOCX_OK:
        raise RuntimeError("python-docx is not installed on the server.")
    from docx import Document as DocxDocument
    from docx.shared import Inches, Mm, Pt, RGBColor
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.enum.section import WD_ORIENT, WD_SECTION
    from docx.oxml.ns import qn

    cfg = layout_config or {}
    page_cfg = cfg.get("page") or {}
    typo_cfg = cfg.get("typography") or {}
    col_cfg = cfg.get("layout") or {}
    hf_cfg = cfg.get("header_footer") or {}

    include_toc = bool(options.get("include_toc", False if editor_bridge else True))
    include_refs = bool(options.get("include_refs", True))
    include_page_nums = bool(options.get("include_page_nums", hf_cfg.get("show_page_numbers", False if editor_bridge else True)))
    include_hdr_ftr = bool(options.get("include_header_footer", hf_cfg.get("show_header", False if editor_bridge else True) or hf_cfg.get("show_footer", False if editor_bridge else True)))

    parser = _SimpleHTMLTreeParser()
    parser.feed(html_body or "")
    parser.close()

    nodes = _filter_reference_nodes(parser.root.children, include_refs=include_refs)
    referenced_anchors = _collect_referenced_anchors(nodes)

    doc = DocxDocument()

    def _apply_section_geometry(sec, cols_count: int):
        width_mm = float(page_cfg.get("width_mm") or 210.0)
        height_mm = float(page_cfg.get("height_mm") or 297.0)
        orientation = str(page_cfg.get("orientation") or "portrait").strip().lower()
        if orientation == "landscape":
            if width_mm < height_mm:
                width_mm, height_mm = height_mm, width_mm
            sec.orientation = WD_ORIENT.LANDSCAPE
        else:
            sec.orientation = WD_ORIENT.PORTRAIT
        sec.page_width = Mm(width_mm)
        sec.page_height = Mm(height_mm)
        margins = page_cfg.get("margins_mm") or {}
        sec.top_margin = Mm(float(margins.get("top", 25.4)))
        sec.right_margin = Mm(float(margins.get("right", 25.4)))
        sec.bottom_margin = Mm(float(margins.get("bottom", 25.4)))
        sec.left_margin = Mm(float(margins.get("left", 25.4)))
        _set_docx_columns(sec, cols_count, float(col_cfg.get("column_gap_mm", 4.2)))
        return width_mm, margins

    num_cols = int(col_cfg.get("columns") or 1)
    gap_mm = float(col_cfg.get("column_gap_mm", 4.2))
    section = doc.sections[0]

    # Check if body starts with a full-width document title while body needs 2 columns.
    nonempty_top = [n for n in nodes if n.tag != "#text" or n.text.strip()]
    first_node = nonempty_top[0] if nonempty_top else None
    front = _layout_parts(nodes, cfg, editor_bridge)
    has_doc_title_h1 = bool(front)
    split_title_section = bool(num_cols > 1 and front)
    width_mm, margins = _apply_section_geometry(section, 1 if split_title_section else num_cols)

    normal_style = doc.styles["Normal"]
    docx_font = str(typo_cfg.get("docx_font") or "Georgia")
    body_size_pt = float(typo_cfg.get("body_size_pt") or 11.0)
    line_spacing = float(typo_cfg.get("line_spacing") or 1.5)
    para_spacing_pt = float(typo_cfg.get("paragraph_spacing_pt", 6.0))
    normal_style.font.name = docx_font
    normal_style.font.size = Pt(body_size_pt)
    normal_style.paragraph_format.line_spacing = line_spacing
    normal_style.paragraph_format.space_after = Pt(para_spacing_pt)
    normal_style.paragraph_format.widow_control = True
    sizes = typo_cfg.get("heading_sizes_pt") or {}
    for name, key in (("Title", "h1"), ("Heading 1", "h1"), ("Heading 2", "h2"),
                      ("Heading 3", "h3"), ("Heading 4", "h4")):
        style = doc.styles[name]
        style.font.name = docx_font
        style.font.size = Pt(float(sizes.get(key, body_size_pt)))
        style.font.color.rgb = RGBColor(0, 0, 0)
        style.paragraph_format.keep_with_next = True
        style.paragraph_format.space_after = Pt(para_spacing_pt)
        # Theme attributes take precedence over explicit Word run fonts.
        fonts = style.element.rPr.rFonts
        for attr in ("asciiTheme", "hAnsiTheme"):
            fonts.attrib.pop(qn("w:" + attr), None)
    if cfg.get("id") == "apa":
        doc.styles["Heading 2"].paragraph_format.alignment = WD_ALIGN_PARAGRAPH.CENTER

    # Collect source footer elements cleanly without polluting main body.
    footer_source_nodes: list[_SafeDOMNode] = []
    body_nodes: list[_SafeDOMNode] = []
    for n in nodes:
        if n.tag in ("p", "div") and n.attrs.get("data-source-footer"):
            footer_source_nodes.append(n)
        else:
            body_nodes.append(n)

    # Configure header / footer cleanly (never inject internal template code like GENERAL).
    header_txt = str(hf_cfg.get("header_text") or "").strip() or (title.strip() if title and title.strip() != "Research Paper" else "")
    footer_txt = str(hf_cfg.get("footer_text") or "").strip()
    page_top = hf_cfg.get("page_number_position") == "top-right"
    if include_hdr_ftr and header_txt and hf_cfg.get("show_header", True):
        hdr_p = section.header.paragraphs[0]
        hdr_p.alignment = WD_ALIGN_PARAGRAPH.RIGHT
        hdr_run = hdr_p.add_run(header_txt)
        hdr_run.font.size = Pt(9)
        hdr_run.font.color.rgb = RGBColor(100, 116, 139)

    if include_page_nums and page_top:
        hdr_p = section.header.paragraphs[0]
        hdr_p.alignment = WD_ALIGN_PARAGRAPH.RIGHT
        _add_docx_page_number_field(hdr_p.add_run())
    if include_hdr_ftr or (include_page_nums and not page_top) or footer_source_nodes:
        ftr_p = section.footer.paragraphs[0]
        pos = str(hf_cfg.get("page_number_position") or "center").lower()
        ftr_p.alignment = WD_ALIGN_PARAGRAPH.RIGHT if pos == "right" else WD_ALIGN_PARAGRAPH.CENTER
        if footer_source_nodes:
            for fn_idx, fn in enumerate(footer_source_nodes):
                if fn_idx > 0:
                    ftr_p.add_run("  |  ")
                _emit_docx_inline_runs(ftr_p, fn)
        elif include_hdr_ftr and footer_txt:
            r1 = ftr_p.add_run(f"{footer_txt}  |  ")
            r1.font.size = Pt(9)
            r1.font.color.rgb = RGBColor(100, 116, 139)
        if include_page_nums and not page_top and not footer_source_nodes:
            r_lbl = ftr_p.add_run("Page ")
            r_lbl.font.size = Pt(9)
            r_lbl.font.color.rgb = RGBColor(100, 116, 139)
            r_pg = ftr_p.add_run()
            r_pg.font.size = Pt(9)
            r_pg.font.color.rgb = RGBColor(100, 116, 139)
            _add_docx_page_number_field(r_pg)

    if editor_bridge:
        # Provision both relationships so a later template change can move
        # PAGE fields without editing the ZIP or replacing a source footer.
        section.header.paragraphs[0]._p.set(qn("w14:paraId"), "5A000001")
        if not footer_source_nodes:
            section.footer.paragraphs[0]._p.set(qn("w14:paraId"), "5A000002")

    para_counter = 0
    bm_counter = 0

    def _tag_paragraph(p, attrs_dict: dict | None = None, extra: dict | None = None):
        nonlocal para_counter
        if not editor_bridge:
            return
        meta = dict(attrs_dict or {})
        if extra:
            meta.update(extra)
        if not meta:
            return
        para_counter += 1
        pid = f"{para_counter:08X}"
        p._p.set(qn("w14:paraId"), pid)
        sources[pid] = meta

    def _maybe_add_bookmark(p, node: _SafeDOMNode):
        nonlocal bm_counter
        el_id = (node.attrs.get("id") or "").strip()
        if el_id and el_id in referenced_anchors:
            bm_counter += 1
            _add_docx_bookmark_start(p, bm_counter, el_id)
            return bm_counter
        return None

    # Synthetic title only for non-bridge exports that don't start with <h1>.
    if not editor_bridge:
        first_h1_text = _node_plain_text(first_node).strip() if (first_node and first_node.tag == "h1") else ""
        if not front and not (first_h1_text and title and first_h1_text.lower() == title.strip().lower()):
            if title and title.strip() and title.strip() != "Research Paper":
                title_p = doc.add_heading(title.strip(), level=0)
                title_p.alignment = WD_ALIGN_PARAGRAPH.CENTER

    def insert_toc():
        headings = _collect_headings([node for node in body_nodes if node not in front])
        if include_toc and headings:
            doc.add_heading("Table of Contents", level=2)
            for lvl, htxt in headings:
                indent_prefix = "    " * max(0, lvl - 1)
                toc_p = doc.add_paragraph(f"{indent_prefix}• {htxt}")
                toc_p.paragraph_format.space_after = Pt(2)

    m_left_mm = float(margins.get("left", 25.4))
    m_right_mm = float(margins.get("right", 25.4))
    printable_mm = width_mm - m_left_mm - m_right_mm
    if printable_mm <= gap_mm * (num_cols - 1):
        raise ValueError("Column gap exceeds printable width.")
    col_width_mm = (printable_mm - gap_mm) / 2.0 if num_cols == 2 else printable_mm
    max_img_in = min(col_width_mm / 25.4, 3.0 if num_cols == 2 else 5.5)

    def _extract_img_node(n: _SafeDOMNode) -> _SafeDOMNode | None:
        if n.tag == "img":
            return n
        if n.tag in ("div", "p", "figure"):
            imgs = [c for c in n.children if c.tag == "img"]
            others = [c for c in n.children if c.tag != "img" and (c.tag != "#text" or c.text.strip())]
            if len(imgs) == 1 and not others:
                return imgs[0]
        return None

    def render_table(node: _SafeDOMNode):
        raw_rows: list[list[_SafeDOMNode]] = []
        def collect_rows(n: _SafeDOMNode):
            if n.tag == "tr":
                cells = [c for c in n.children if c.tag in ("th", "td")]
                if cells:
                    raw_rows.append(cells)
            else:
                for c in n.children:
                    collect_rows(c)
        collect_rows(node)
        if not raw_rows:
            return

        # Compute spanned grid placements to support colspan and rowspan accurately.
        occupied: dict[tuple[int, int], tuple[int, int, int, int, _SafeDOMNode]] = {}
        placements: list[tuple[int, int, int, int, _SafeDOMNode]] = []
        max_cols = 0
        for r_idx, row_cells in enumerate(raw_rows):
            c_idx = 0
            for cell_node in row_cells:
                while (r_idx, c_idx) in occupied:
                    c_idx += 1
                try:
                    cs = max(1, min(20, int(cell_node.attrs.get("colspan") or 1)))
                except ValueError:
                    cs = 1
                try:
                    rs = max(1, min(50, int(cell_node.attrs.get("rowspan") or 1)))
                except ValueError:
                    rs = 1
                item = (r_idx, c_idx, rs, cs, cell_node)
                placements.append(item)
                for dr in range(rs):
                    for dc in range(cs):
                        occupied[(r_idx + dr, c_idx + dc)] = item
                c_idx += cs
                max_cols = max(max_cols, c_idx)
        max_cols = max(1, max_cols)

        tbl = doc.add_table(rows=len(raw_rows), cols=max_cols)
        tbl.style = "Table Grid"
        tbl.autofit = False
        per_col_mm = (col_width_mm - 1.0) / max_cols
        for row in tbl.rows:
            for cell in row.cells:
                cell.width = Mm(per_col_mm)
        for col in tbl.columns:
            col.width = Mm(per_col_mm)

        table_attrs = _docx_source_attrs(node)
        for idx_p, (r, c, rs, cs, cell_node) in enumerate(placements):
            top_cell = tbl.cell(r, c)
            top_cell.width = Mm(per_col_mm)
            cell_p = top_cell.paragraphs[0]
            if idx_p == 0 and table_attrs:
                _tag_paragraph(cell_p, table_attrs)
            is_hdr = cell_node.tag == "th" or r == 0
            _emit_docx_inline_runs(cell_p, cell_node, {"bold": is_hdr})
            if rs > 1 or cs > 1:
                end_r = min(len(raw_rows) - 1, r + rs - 1)
                end_c = min(max_cols - 1, c + cs - 1)
                top_cell.merge(tbl.cell(end_r, end_c)).width = Mm(per_col_mm * cs)

    current_section = ""
    def add_image(paragraph, raw):
        from PIL import Image
        with Image.open(io.BytesIO(raw)) as image:
            width, height = image.size
        height_mm = section.page_height.mm - section.top_margin.mm - section.bottom_margin.mm
        inches = min(max_img_in, width / 96, (height_mm - 12) / 25.4 * width / max(1, height))
        paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
        paragraph.add_run().add_picture(io.BytesIO(raw), width=Inches(inches))

    def render_block(node: _SafeDOMNode, is_first_title_h1: bool = False, inherited_source=None):
        nonlocal current_section
        tag = node.tag
        cls_tokens = set(node.attrs.get("class", "").split())

        if tag == "div" and "page-break" in cls_tokens:
            p = doc.add_page_break()
            _tag_paragraph(p, _docx_source_attrs(node), {"page_break": True})
            return

        if node.attrs.get("data-formula"):
            try:
                tree = json.loads(node.attrs["data-formula"])
                from research_engine.structuring.native_math import office_math
                omath = office_math(tree)
                p = doc.add_paragraph()
                _tag_paragraph(p, _docx_source_attrs(node))
                p.alignment = WD_ALIGN_PARAGRAPH.CENTER
                p._p.append(omath)
                return
            except Exception:
                pass

        if tag == "#text":
            if node.text.strip():
                p = doc.add_paragraph(node.text.strip())
                _tag_paragraph(p, _docx_source_attrs(node))
            return

        if tag in ("h1", "h2", "h3", "h4"):
            current_section = node.attrs.get("data-section-id", "")
            txt = _node_plain_text(node).strip()
            if not txt:
                return
            if tag == "h1" and ("document-title" in cls_tokens or is_first_title_h1):
                p = doc.add_heading("", level=0)
                p.alignment = WD_ALIGN_PARAGRAPH.CENTER
            else:
                lvl = min(4, int(tag[1]))
                p = doc.add_heading("", level=lvl)
                p.paragraph_format.keep_with_next = True
                if current_section in col_cfg.get("page_break_sections", []) and len(doc.paragraphs) > 1:
                    p.paragraph_format.page_break_before = True
            bm_id = _maybe_add_bookmark(p, node)
            _emit_docx_inline_runs(p, node)
            if bm_id is not None:
                _add_docx_bookmark_end(p, bm_id)
            _tag_paragraph(p, _docx_source_attrs(node))
            return

        if tag == "hr":
            p = doc.add_paragraph("─" * 40)
            p.alignment = WD_ALIGN_PARAGRAPH.CENTER
            return

        if tag == "img":
            img_bytes = _decode_safe_docx_image(node)
            p = doc.add_paragraph()
            if img_bytes is not None:
                add_image(p, img_bytes)
            else:
                alt = (node.attrs.get("alt") or "Figure").strip() or "Figure"
                p.add_run(f"[Image unavailable: {alt}]")
            # Extracted figures and equation crops carry provenance on their wrapper.
            _tag_paragraph(p, {**(inherited_source or {}), **_docx_source_attrs(node)})
            return

        if tag in ("ul", "ol"):
            style_name = "List Bullet" if tag == "ul" else "List Number"
            for child in node.children:
                if child.tag == "li":
                    lp = doc.add_paragraph(style=style_name)
                    _emit_docx_inline_runs(lp, child)
                    _tag_paragraph(lp, _docx_source_attrs(child) or _docx_source_attrs(node))
            return

        if tag == "pre":
            code_txt = _node_plain_text(node).rstrip()
            if code_txt:
                cp = doc.add_paragraph()
                cp.paragraph_format.left_indent = Inches(0.3)
                run = cp.add_run(code_txt)
                run.font.name = "Courier New"
                run.font.size = Pt(9.5)
                _tag_paragraph(cp, _docx_source_attrs(node))
            return

        if tag == "blockquote":
            bp = doc.add_paragraph()
            bp.paragraph_format.left_indent = Inches(0.4)
            _emit_docx_inline_runs(bp, node, {"italic": True})
            _tag_paragraph(bp, _docx_source_attrs(node))
            return

        if tag == "table":
            render_table(node)
            return

        if tag in ("p", "div", "figure"):
            has_nested_block = any(
                c.tag in ("p", "div", "table", "ul", "ol", "pre", "h1", "h2", "h3", "h4", "img", "figure") or c.attrs.get("data-formula")
                for c in node.children
            )
            if has_nested_block:
                inline_buf = []
                for c in node.children:
                    if c.tag in ("p", "div", "table", "ul", "ol", "pre", "h1", "h2", "h3", "h4", "img", "figure") or c.attrs.get("data-formula"):
                        if any(ic.tag != "#text" or ic.text.strip() for ic in inline_buf):
                            p = doc.add_paragraph()
                            for ic in inline_buf:
                                _emit_docx_inline_runs(p, ic)
                            _tag_paragraph(p, _docx_source_attrs(node))
                        inline_buf = []
                        render_block(c, inherited_source=_docx_source_attrs(node) or inherited_source)
                    else:
                        inline_buf.append(c)
                if inline_buf and any(ic.tag != "#text" or ic.text.strip() for ic in inline_buf):
                    p = doc.add_paragraph()
                    for ic in inline_buf:
                        _emit_docx_inline_runs(p, ic)
                    _tag_paragraph(p, _docx_source_attrs(node))
            else:
                if _node_plain_text(node).strip() or any(c.tag in ("a", "br") for c in node.children):
                    p = doc.add_paragraph()
                    role = node.attrs.get("data-section") or current_section
                    if node in front:
                        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
                    elif role == "references" and typo_cfg.get("reference_hanging_mm"):
                        indent = Mm(typo_cfg["reference_hanging_mm"])
                        p.paragraph_format.left_indent = indent
                        p.paragraph_format.first_line_indent = -indent
                    elif role not in {"abstract", "keywords"} and typo_cfg.get("first_line_mm"):
                        p.paragraph_format.first_line_indent = Mm(typo_cfg["first_line_mm"])
                    if node.attrs.get("data-keep-next"):
                        p.paragraph_format.keep_with_next = True
                    align = node.attrs.get("style", "")
                    if "text-align: center" in align or "text-align:center" in align:
                        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
                    elif "text-align: right" in align or "text-align:right" in align:
                        p.alignment = WD_ALIGN_PARAGRAPH.RIGHT
                    elif "text-align: justify" in align or "text-align:justify" in align:
                        p.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
                    indent_m = re.search(r"margin-left\s*:\s*(\d+(?:\.\d+)?)pt", align, re.I)
                    if indent_m:
                        p.paragraph_format.left_indent = Pt(float(indent_m.group(1)))
                    if node.attrs.get("data-algorithm-line"):
                        p.paragraph_format.space_after = Pt(2)
                        if re.match(r"^Algorithm\s+\d+\s", _node_plain_text(node).strip(), re.I):
                            p.paragraph_format.keep_with_next = True
                    bm_id = _maybe_add_bookmark(p, node)
                    _emit_docx_inline_runs(p, node)
                    if bm_id is not None:
                        _add_docx_bookmark_end(p, bm_id)
                    _tag_paragraph(p, _docx_source_attrs(node))
            return

        for child in node.children:
            render_block(child)

    idx_n = 0
    def switch_columns(count):
        nonlocal col_width_mm, max_img_in
        previous = doc.paragraphs[-1] if doc.paragraphs else None
        body_sec = doc.add_section(WD_SECTION.CONTINUOUS)
        # Attach the boundary to the actual paragraph when possible, avoiding
        # an extra blank line and keeping the editor and Word in agreement.
        boundary = doc.paragraphs[-1]
        if previous is not None and boundary._p.getprevious() is previous._p and previous._p.pPr is not None and previous._p.pPr.sectPr is None:
            previous._p.pPr.append(boundary._p.pPr.sectPr)
            boundary._p.getparent().remove(boundary._p)
        _apply_section_geometry(body_sec, count)
        col_width_mm = (printable_mm - gap_mm * (count - 1)) / count
        max_img_in = col_width_mm / 25.4

    active_columns = 1 if split_title_section else num_cols
    toc_pending = include_toc
    while idx_n < len(body_nodes):
        cur = body_nodes[idx_n]
        is_empty_txt = (cur.tag == "#text" and not cur.text.strip())
        if is_empty_txt:
            idx_n += 1
            continue

        wanted = 1 if cur in front or cur.attrs.get("data-span") == "all" else num_cols
        if wanted != active_columns:
            switch_columns(wanted)
            active_columns = wanted
        if toc_pending and cur not in front:
            insert_toc()
            toc_pending = False
        # Pair figure + immediate caption paragraph into a single keepLines paragraph.
        img_node = _extract_img_node(cur)
        next_node = body_nodes[idx_n + 1] if (idx_n + 1) < len(body_nodes) else None
        if img_node is not None and next_node is not None and (
            next_node.attrs.get("data-figure-caption") or next_node.tag == "figcaption"
        ):
            img_bytes = _decode_safe_docx_image(img_node)
            p = doc.add_paragraph()
            p.paragraph_format.keep_together = True
            if img_bytes is not None:
                add_image(p, img_bytes)
            else:
                alt = (img_node.attrs.get("alt") or "Figure").strip() or "Figure"
                p.add_run(f"[Image unavailable: {alt}]")
            p.add_run("\n")
            _emit_docx_inline_runs(p, next_node)
            _tag_paragraph(p, _docx_source_attrs(cur) or _docx_source_attrs(next_node))
            idx_n += 2
            continue

        is_first_title = (cur is first_node and has_doc_title_h1)
        render_block(cur, is_first_title_h1=is_first_title)
        if front and cur is front[-1] and col_cfg.get("title_page"):
            doc.paragraphs[-1].paragraph_format.keep_with_next = False
            if any(n.tag != "#text" or n.text.strip() for n in body_nodes[idx_n+1:]):
                doc.add_section(WD_SECTION.NEW_PAGE)
        idx_n += 1

    bio = io.BytesIO()
    doc.save(bio)
    return bio.getvalue()


def _render_nodes_to_safe_html(nodes: list[_SafeDOMNode], referenced_anchors: set[str] | None = None) -> str:
    if referenced_anchors is None:
        referenced_anchors = _collect_referenced_anchors(nodes)
    parts: list[str] = []
    idx = 0

    def _is_img_only(n: _SafeDOMNode) -> _SafeDOMNode | None:
        if n.tag == "img":
            return n
        if n.tag in ("div", "p", "figure"):
            imgs = [c for c in n.children if c.tag == "img"]
            others = [c for c in n.children if c.tag != "img" and (c.tag != "#text" or c.text.strip())]
            if len(imgs) == 1 and not others:
                return imgs[0]
        return None

    def _render_one(n: _SafeDOMNode) -> str:
        cls_tokens = set(n.attrs.get("class", "").split())
        if n.tag == "#text":
            return html_mod.escape(n.text)
        if n.tag == "br":
            return "<br>"
        if n.tag == "hr":
            return "<hr>"
        if n.tag == "div" and "page-break" in cls_tokens:
            return '<div style="page-break-before:always;height:0;"></div>'
        if n.tag == "mark" and "find-highlight" in cls_tokens:
            return _render_nodes_to_safe_html(n.children, referenced_anchors)
        if n.tag == "img":
            src = n.attrs.get("src", "")
            alt = (n.attrs.get("alt") or "Figure").strip() or "Figure"
            m = re.match(r'^data:image/(png|jpeg|jpg|gif|webp);base64,([A-Za-z0-9+/=\s]+)$', src)
            valid_img = False
            if m:
                try:
                    raw = base64.b64decode(m.group(2), validate=True)
                    from PIL import Image
                    with Image.open(io.BytesIO(raw)) as _im:
                        _im.verify()
                    valid_img = True
                except Exception:
                    valid_img = False
            if valid_img:
                dim_attrs = []
                for attr_name in ("width", "height"):
                    raw_dim = (n.attrs.get(attr_name) or "").strip()
                    if re.fullmatch(r"\d+(?:\.\d+)?", raw_dim):
                        # Convert CSS pixels (96dpi) to points (72dpi) cleanly for MuPDF Story.
                        pt_val = round(float(raw_dim) * 0.75, 2)
                        dim_attrs.append(f'{attr_name}:{pt_val}pt')
                style_str = ";".join(dim_attrs) if dim_attrs else "max-width:100%"
                return f'<img src="{src}" style="{style_str};" />'
            return f'<p>[Image unavailable: {html_mod.escape(alt)}]</p>'
        if n.tag == "a":
            href = n.attrs.get("href", "").strip()
            inner = _render_nodes_to_safe_html(n.children, referenced_anchors)
            if href.lower().startswith(("http://", "https://", "mailto:", "#")):
                return f'<a href="{html_mod.escape(href)}">{inner}</a>'
            return inner
        if n.tag == "table":
            rows_inner = _render_nodes_to_safe_html(n.children, referenced_anchors)
            plain_len = len(_node_plain_text(n))
            if plain_len > 1500:
                return f'<table style="font-size:6pt;line-height:1.12;margin:2pt 0;">{rows_inner}</table>'
            return f"<table>{rows_inner}</table>"
        if n.tag in ("th", "td"):
            span_attrs = []
            for span_k in ("colspan", "rowspan"):
                sv = (n.attrs.get(span_k) or "").strip()
                if sv.isdigit():
                    span_attrs.append(f' {span_k}="{sv}"')
            inner = _render_nodes_to_safe_html(n.children, referenced_anchors)
            return f'<{n.tag}{"".join(span_attrs)}>{inner}</{n.tag}>'
        if n.tag in ("h1", "h2", "h3", "h4", "p", "div", "ul", "ol", "li", "blockquote", "pre", "code", "strong", "b", "em", "i", "u", "s", "thead", "tbody", "tr", "span", "mark", "sub", "sup", "figcaption"):
            el_id = (n.attrs.get("id") or "").strip()
            id_attr = f' id="{html_mod.escape(el_id)}"' if el_id else ""
            inner = _render_nodes_to_safe_html(n.children, referenced_anchors)
            role = n.attrs.get("_paragraph")
            css = f' class="{role}"' if role in {"byline", "reference", "indented"} else ""
            return f"<{n.tag}{id_attr}{css}>{inner}</{n.tag}>"
        return _render_nodes_to_safe_html(n.children, referenced_anchors)

    while idx < len(nodes):
        cur = nodes[idx]
        nxt = nodes[idx + 1] if (idx + 1) < len(nodes) else None
        # Keep figure + caption OR keep-next + target together across PDF page boundaries.
        if nxt is not None and (
            (_is_img_only(cur) is not None and (nxt.attrs.get("data-figure-caption") or nxt.tag == "figcaption"))
            or cur.attrs.get("data-keep-next")
        ):
            parts.append(
                f'<div style="page-break-inside:avoid;break-inside:avoid;">'
                f'{_render_one(cur)}{_render_one(nxt)}</div>'
            )
            idx += 2
            continue
        parts.append(_render_one(cur))
        idx += 1
    return "".join(parts)


def _split_editor_sheet_nodes(nodes: list[_SafeDOMNode]) -> list[list[_SafeDOMNode]]:
    sheets: list[list[_SafeDOMNode]] = [[]]
    for n in nodes:
        cls_tokens = set(n.attrs.get("class", "").split())
        if n.tag == "div" and "page-break" in cls_tokens:
            sheets.append([])
        else:
            sheets[-1].append(n)
    return sheets


def _build_pdf_bytes(title: str, fmt: str, html_body: str, options: dict, layout_config: dict | None = None, editor_pagination: bool = False) -> bytes:
    if not PDF_OK:
        raise RuntimeError("PyMuPDF (fitz) is not installed on the server.")

    cfg = layout_config or {}
    page_cfg = cfg.get("page") or {}
    typo_cfg = cfg.get("typography") or {}
    col_cfg = cfg.get("layout") or {}
    hf_cfg = cfg.get("header_footer") or {}

    include_toc = bool(options.get("include_toc", True))
    include_refs = bool(options.get("include_refs", True))
    include_page_nums = bool(options.get("include_page_nums", hf_cfg.get("show_page_numbers", True)))
    include_hdr_ftr = bool(options.get("include_header_footer", hf_cfg.get("show_header", True) or hf_cfg.get("show_footer", True)))

    parser = _SimpleHTMLTreeParser()
    parser.feed(html_body or "")
    parser.close()
    nodes = _filter_reference_nodes(parser.root.children, include_refs=include_refs)
    referenced_anchors = _collect_referenced_anchors(nodes)

    body_font = str(typo_cfg.get("font_family") or "Georgia, serif")
    body_pt = float(typo_cfg.get("body_size_pt") or 11.0)
    line_sp = float(typo_cfg.get("line_spacing") or 1.55)

    sizes = typo_cfg.get("heading_sizes_pt") or {}
    space = float(typo_cfg.get("paragraph_spacing_pt", 7))
    css_header = f"""<!DOCTYPE html>
<html><head><style>
  html, body {{ margin: 0; padding: 0; font-family: {body_font}; font-size: {body_pt}pt; line-height: {line_sp}; color: #1F2937; }}
  h1, h2, h3, h4 {{ page-break-after: avoid; color: #111; margin: {space}pt 0; }}
  h1 {{ font-size: {float(sizes.get("h1",18))}pt; text-align: center; }}
  h2 {{ font-size: {float(sizes.get("h2",12.5))}pt; text-align: {"center" if cfg.get("id") == "apa" else "left"}; }}
  h3 {{ font-size: {float(sizes.get("h3",11))}pt; }}
  p {{ margin: 0 0 {space}pt; overflow-wrap: anywhere; }}
  .byline {{ text-align: center; }}
  .reference {{ padding-left: 36pt; text-indent: -36pt; }}
  .indented {{ text-indent: 36pt; }}
  ul, ol {{ margin: 0 0 8pt 16pt; }}
  table {{ width: 100%; border-collapse: collapse; margin: 8pt 0; font-size: 9pt; }}
  th, td {{ border: 1px solid #CBD5E1; padding: 4pt 6pt; text-align: left; }}
  th {{ background-color: #F1F5F9; font-weight: bold; }}
  pre {{ background-color: #F8FAFC; border: 1px solid #E2E8F0; padding: 6pt; font-family: monospace; font-size: 8.5pt; }}
  blockquote {{ border-left: 3px solid #2563EB; padding-left: 8pt; color: #475569; font-style: italic; }}
  .toc {{ background-color: #F8FAFC; padding: 8pt 10pt; border: 1px solid #E2E8F0; margin-bottom: 10pt; }}
</style></head><body>"""

    mm_to_pt = 72.0 / 25.4
    raw_w = float(page_cfg.get("width_mm") or 210.0)
    raw_h = float(page_cfg.get("height_mm") or 297.0)
    orientation = str(page_cfg.get("orientation") or "portrait").strip().lower()
    if orientation == "landscape" and raw_w < raw_h:
        raw_w, raw_h = raw_h, raw_w
    pw = raw_w * mm_to_pt
    ph = raw_h * mm_to_pt
    margins = page_cfg.get("margins_mm") or {}
    m_top = max(44.0 if include_hdr_ftr else 0.0, float(margins.get("top", 20.0)) * mm_to_pt)
    m_bottom = max(44.0 if (include_hdr_ftr or include_page_nums) else 0.0, float(margins.get("bottom", 20.0)) * mm_to_pt)
    m_left = float(margins.get("left", 20.0)) * mm_to_pt
    m_right = float(margins.get("right", 20.0)) * mm_to_pt

    num_cols = int(col_cfg.get("columns") or 1)
    gap_pt = float(col_cfg.get("column_gap_mm", 4.2)) * mm_to_pt

    if num_cols == 2:
        col_w = (pw - m_left - m_right - gap_pt) / 2.0
        col_rects = [
            fitz.Rect(m_left, m_top, m_left + col_w, ph - m_bottom),
            fitz.Rect(m_left + col_w + gap_pt, m_top, pw - m_right, ph - m_bottom),
        ]
    else:
        col_rects = [fitz.Rect(m_left, m_top, pw - m_right, ph - m_bottom)]

    bio = io.BytesIO()
    writer = fitz.DocumentWriter(bio)
    mediabox = fitz.Rect(0, 0, pw, ph)
    pdf_links: list[tuple[int, fitz.Rect, str]] = []
    anchor_targets: dict[str, tuple[int, fitz.Point]] = {}

    def _collect_story_positions(story_obj: fitz.Story, page_idx: int):
        def _on_pos(pos):
            href = getattr(pos, "href", None)
            if href and (pos.open_close & 1):
                pdf_links.append((page_idx, fitz.Rect(pos.rect), str(href)))
            el_id = getattr(pos, "id", None)
            if el_id and (pos.open_close & 1) and str(el_id) not in anchor_targets:
                r_box = fitz.Rect(pos.rect)
                anchor_targets[str(el_id)] = (page_idx, fitz.Point(r_box.x0, r_box.y0))
        story_obj.element_positions(_on_pos)

    if col_rects[0].width <= 0:
        raise ValueError("Column gap exceeds printable width.")
    # Fit explicit pixel dimensions before handing the image to Story. A max-width
    # declaration alone does not override fixed sizes in MuPDF.
    def prepare(node, available):
        if node.tag == "#text":
            # MuPDF ignores overflow-wrap on unbroken identifiers. Insert
            # invisible break opportunities only in the PDF display copy.
            limit = max(2, int(available / max(body_pt, 1)))
            node.text = re.sub(r"\S+", lambda m: "\u200b".join(
                m[0][i:i+limit] for i in range(0, len(m[0]), limit)
            ) if len(m[0]) > limit else m[0], node.text)
            return
        if node.tag == "tr":
            cells = sum(child.tag in ("td","th") for child in node.children)
            available = max(1, available / max(1,cells) - 14)
        if node.tag == "img":
            raw = _decode_safe_docx_image(node)
            if raw:
                from PIL import Image
                with Image.open(io.BytesIO(raw)) as source:
                    w, h = source.size
                requested = str(node.attrs.get("width", ""))
                requested_h = str(node.attrs.get("height", ""))
                if requested.isdigit() and int(requested):
                    scale = int(requested) / w
                elif requested_h.isdigit() and int(requested_h):
                    scale = int(requested_h) / h
                else:
                    scale = 1
                scale = min(scale, available / (.75*w), (ph-m_top-m_bottom-24)/(.75*h))
                node.attrs.update(width=str(round(w*scale, 2)), height=str(round(h*scale, 2)))
        for child in node.children:
            prepare(child, available)

    role = ""
    for node in nodes:
        if node.tag in ("h1", "h2"):
            role = node.attrs.get("data-section-id", "")
        if node.tag == "p" and cfg.get("id") == "apa":
            if role == "references":
                node.attrs["_paragraph"] = "reference"
            elif role not in ("abstract", "keywords", ""):
                node.attrs["_paragraph"] = "indented"
        prepare(node, pw-m_left-m_right if node.attrs.get("data-span") == "all" else col_rects[0].width)

    # Use one flowing story per continuous region. Never drop the remaining
    # text when an edited sheet requires more columns or another physical page.
    page_index = -1
    dev = None
    top = m_top

    def start_page():
        nonlocal dev, page_index, top
        if dev is not None:
            writer.end_page()
        dev = writer.begin_page(mediabox)
        page_index += 1
        top = m_top

    def flow(markup, wide=False):
        nonlocal top
        if not markup.strip():
            return
        story = fitz.Story(f"{css_header}{markup}</body></html>")
        rects = [fitz.Rect(m_left,m_top,pw-m_right,ph-m_bottom)] if wide else col_rects
        while True:
            if dev is None or ph-m_bottom-top < 2*body_pt*line_sp:
                start_page()
            bottom = top
            for region in rects:
                rect = fitz.Rect(region.x0, top, region.x1, region.y1)
                more, used = story.place(rect)
                # An exact line-height multiple can make MuPDF return "done"
                # with the remaining lines below the page. Re-place before draw.
                if not more and used[3] > rect.y1 + .01:
                    rect.y1 -= .05
                    more, used = story.place(rect)
                if not more and used[3] > rect.y1 + max(space, .1):
                    if top > m_top:
                        break
                    raise ValueError("An object is taller than the printable area.")
                _collect_story_positions(story, page_index)
                story.draw(dev, None)
                bottom = max(bottom, used[3])
                if not more:
                    top = bottom
                    return
            if bottom <= top and top == m_top:
                raise ValueError("An object cannot fit in the selected page layout.")
            start_page()

    for sheet_index, sheet in enumerate(_split_editor_sheet_nodes(nodes)):
        if sheet_index or editor_pagination:
            start_page()
        front = _layout_parts(sheet, cfg) if not sheet_index else []
        if front:
            for author in front[1:]:
                author.attrs["_paragraph"] = "byline"
            flow(_render_nodes_to_safe_html(front, referenced_anchors), True)
            sheet = [node for node in sheet if node not in front]
            if col_cfg.get("title_page") and sheet:
                start_page()
        elif not sheet_index and not editor_pagination:
            first = next((n for n in sheet if n.tag != "#text" or n.text.strip()), None)
            if (not first or first.tag != "h1") and title.strip() and title.strip() != "Research Paper":
                flow(f"<h1>{html_mod.escape(title.strip())}</h1>", True)
        pending = []
        prefix = ""
        if not sheet_index and include_toc and not editor_pagination:
            items = "".join(f"<li>{html_mod.escape(text)}</li>" for _, text in _collect_headings(sheet))
            if items:
                prefix = f'<div class="toc"><h2>Table of Contents</h2><ul>{items}</ul></div>'
        for node in sheet:
            span = num_cols > 1 and node.attrs.get("data-span") == "all"
            if span or node.attrs.get("data-section-id") in col_cfg.get("page_break_sections", []):
                flow(prefix + _render_nodes_to_safe_html(pending, referenced_anchors))
                prefix, pending = "", []
                if span:
                    flow(_render_nodes_to_safe_html([node], referenced_anchors), True)
                    continue
                if top > m_top:
                    start_page()
            pending.append(node)
        flow(prefix + _render_nodes_to_safe_html(pending, referenced_anchors))
    if dev is None:
        start_page()
    writer.end_page()
    writer.close()

    header_txt = str(hf_cfg.get("header_text") or "").strip() or (title.strip()[:80] if title and title.strip() and title.strip() != "Research Paper" else "")
    footer_txt = str(hf_cfg.get("footer_text") or "").strip()
    if include_hdr_ftr or include_page_nums or pdf_links:
        pdf_doc = fitz.open(stream=bio.getvalue(), filetype="pdf")
        total_pages = len(pdf_doc)
        for p_idx, l_rect, l_href in pdf_links:
            if not (0 <= p_idx < total_pages) or l_rect.is_empty:
                continue
            if l_href.startswith("#"):
                target_id = l_href[1:]
                if target_id in anchor_targets:
                    dest_page, dest_pt = anchor_targets[target_id]
                    pdf_doc[p_idx].insert_link({
                        "kind": fitz.LINK_GOTO,
                        "from": l_rect,
                        "page": dest_page,
                        "to": dest_pt,
                    })
            elif l_href.lower().startswith(("http://", "https://", "mailto:")):
                pdf_doc[p_idx].insert_link({
                    "kind": fitz.LINK_URI,
                    "from": l_rect,
                    "uri": l_href,
                })
        for i, page in enumerate(pdf_doc, start=1):
            page_top = hf_cfg.get("page_number_position") == "top-right"
            if include_hdr_ftr and header_txt and hf_cfg.get("show_header", True):
                page.insert_text(
                    fitz.Point(m_left, 28),
                    header_txt[:80],
                    fontsize=8.5,
                    color=(0.39, 0.45, 0.55),
                )
            footer_parts = []
            if include_hdr_ftr and footer_txt:
                footer_parts.append(footer_txt)
            if include_page_nums and page_top:
                page.insert_text(fitz.Point(pw - m_right - fitz.get_text_length(str(i), fontsize=body_pt), m_top / 2),
                                 str(i), fontsize=body_pt)
            elif include_page_nums:
                footer_parts.append(f"Page {i} of {total_pages}")
            if footer_parts:
                footer_width = fitz.get_text_length("  |  ".join(footer_parts), fontsize=8.5)
                footer_x = pw - m_right - footer_width if hf_cfg.get("page_number_position") == "right" else (pw - footer_width) / 2
                page.insert_text(
                    fitz.Point(footer_x, ph - min(20, m_bottom / 2)),
                    "  |  ".join(footer_parts),
                    fontsize=8.5,
                    color=(0.39, 0.45, 0.55),
                )
        out_bio = io.BytesIO()
        pdf_doc.save(out_bio)
        pdf_doc.close()
        return out_bio.getvalue()

    return bio.getvalue()


@app.route("/api/samples", methods=["GET"])
def api_list_samples():
    """List the 5 built-in demonstration sample research datasets."""
    return jsonify({"samples": list_samples()})


@app.route("/api/samples/<sample_id>", methods=["GET"])
def api_get_sample(sample_id):
    """
    Return a built-in demonstration sample either as:
      - File download (?download=1&format=txt|docx|pdf)
      - JSON payload with extracted blocks, source files, and expected mappings
    """
    sample = get_sample(sample_id)
    if not sample:
        return jsonify({"error": f"Unknown sample '{sample_id}'"}), 404

    download = request.args.get("download", "").lower() in ("1", "true", "yes")
    fmt = (request.args.get("format") or "txt").strip().lower()
    if download:
        path = get_sample_file_path(sample_id, fmt)
        if not path:
            return jsonify({"error": f"Sample file not available in format '{fmt}'"}), 404
        return send_file(path, as_attachment=True, download_name=f"{sample_id}_sample.{fmt}")

    # Load from disk if format=docx|pdf requested, or directly from structured sources
    sources_for_blocks = []
    if fmt in ("docx", "pdf"):
        path = get_sample_file_path(sample_id, fmt)
        if path:
            with open(path, "rb") as fh:
                fh.name = f"{sample_id}_sample.{fmt}"
                res = extract_text_from_file(fh)
            sources_for_blocks.append({
                "filename": f"{sample_id}_sample.{fmt}",
                "text": res.get("text", ""),
                "pages_list": res.get("pages_list"),
                "elements": res.get("elements"),
                "use_elements": bool(res.get("elements")),
            })
            merged_text = res.get("text", "")
            expected_mappings = {}
    if not sources_for_blocks:
        merged_chunks = []
        expected_mappings = {}
        sources_meta = []
        idx = 1
        for s_idx, src in enumerate(sample["sources"], start=1):
            src_txt = "\n\n".join(p["text"] for p in src["paragraphs"])
            sources_for_blocks.append({"filename": src["filename"], "text": src_txt, "pages_list": [{"page": 1, "text": src_txt}]})
            merged_chunks.append(f"=== SOURCE {s_idx}: {src['filename']} (1 pages) ===\n{src_txt}\n=== END SOURCE {s_idx} ===")
            sources_meta.append({"name": src["filename"], "words": len(src_txt.split()), "chars": len(src_txt), "pages": 1, "type": "txt", "status": "ok"})
            for p in src["paragraphs"]:
                expected_mappings[f"B{idx}"] = p["expected_section"]
                idx += 1
        merged_text = "\n\n".join(merged_chunks)
    else:
        sources_meta = [{"name": f"{sample_id}_sample.{fmt}", "words": len(merged_text.split()), "chars": len(merged_text), "pages": 1, "type": fmt, "status": "ok"}]

    blocks = extract_source_blocks(sources=sources_for_blocks)
    payload = {"files": [s["name"] for s in sources_meta], "blocks": blocks}
    if os.getenv("RESEARCH_REQUIRE_JOBS") == "1":
        sid, token = "job-" + uuid.uuid4().hex, secrets.token_urlsafe(32)
        PARSE_JOBS.cache_sample(session_key(sid, token), {**payload, "merged_text": merged_text})
    else:
        sid, token = SESSIONS.create({**payload, "text": merged_text})
    resp = jsonify({
        "sample": {
            "id": sample["id"],
            "title": sample["title"],
            "short_label": sample["short_label"],
            "category": sample["category"],
            "badge": sample["badge"],
            "is_sample": True,
            "template_id": sample["template_id"],
            "description": sample["description"],
        },
        "session_id": sid,
        "session_token": token,
        "files": sources_meta,
        "blocks": blocks,
        "merged_text": merged_text,
        "expected_mappings": expected_mappings,
    })
    resp.set_cookie("researchai_session_token", token, httponly=True, samesite="Lax")
    return resp


def _build_rtf_bytes(title: str, html_body: str, layout_config=None) -> bytes:
    """Build a valid Rich Text Format (.rtf) document from clean sanitized editor DOM."""
    parser = _SimpleHTMLTreeParser()
    parser.feed(html_body or "")
    parser.close()

    def rtf_esc(text: str) -> str:
        out = []
        for ch in text or "":
            code = ord(ch)
            if ch in ("\\", "{", "}"):
                out.append("\\" + ch)
            elif ch == "\n":
                out.append("\\line ")
            elif code < 128:
                out.append(ch)
            else:
                # RTF uses signed UTF-16 units, including surrogate pairs.
                units = ch.encode("utf-16-le", errors="replace")
                for i in range(0,len(units),2):
                    signed = int.from_bytes(units[i:i+2], "little", signed=True)
                    out.append(f"\\u{signed}?")
        return "".join(out)

    cfg = layout_config or {}
    page, layout, typo = (cfg.get(key, {}) for key in ("page","layout","typography"))
    def twips(mm):
        return round(mm * 1440 / 25.4)
    w, h = page.get("width_mm", 210), page.get("height_mm", 297)
    landscape = page.get("orientation") == "landscape"
    if landscape and w < h:
        w, h = h, w
    margins = page.get("margins_mm", {})
    cols, gap = layout.get("columns", 1), twips(layout.get("column_gap_mm", 4.2))
    size = round(typo.get("body_size_pt", 11)*2)
    font = rtf_esc(typo.get("docx_font", "Georgia").replace(";", ""))
    front = _layout_parts(parser.root.children, cfg)
    parts = [r"{\rtf1\ansi\deff0{\fonttbl{\f0 " + font + r";}{\f1 Courier New;}}",
             rf"\paperw{twips(w)}\paperh{twips(h)}", r"\landscape" if landscape else ""]
    for key in ["left","right","top","bottom"]:
        parts.append(r"\marg" + key[0] + str(twips(margins.get(key, 25.4))))
    paragraph = rf"\pard\f0\fs{size}\sa{round(typo.get('paragraph_spacing_pt',6)*20)}\sl{round(typo.get('line_spacing',1.5)*240)}\slmult1 "
    active_cols = 1 if front else cols
    printable = twips(w - margins.get("left",25.4) - margins.get("right",25.4))
    parts.append(rf"\sectd\cols{active_cols}\colsx{gap} ")
    hf = cfg.get("header_footer", {})
    if hf.get("show_page_numbers"):
        location = hf.get("page_number_position")
        target = "header" if location == "top-right" else "footer"
        alignment = "qr" if location in ("top-right", "right") else "qc"
        parts.append("{\\" + target + "\\pard\\" + alignment + r" \chpgn\par}")
    if not front and title and title != "Research Paper":
        parts.append(r"\pard\qc\b\fs34 " + rtf_esc(title) + r"\b0\par ")
    parts.append(paragraph)

    def walk(node: _SafeDOMNode):
        if node.tag in ("script", "style", "button"):
            return
        if "ui-only" in node.attrs.get("class", "") or "page-break-label" in node.attrs.get("class", ""):
            return
        if "page-break" in node.attrs.get("class", ""):
            parts.append("\\page ")
            return
        if node.tag in ("h1", "h2", "h3", "h4"):
            sz = round(2 * typo.get("heading_sizes_pt", {}).get(node.tag, size / 2))
            txt = _node_plain_text(node).strip()
            if txt:
                align = r"\qc" if node in front or (cfg.get("id") == "apa" and node.tag == "h2") else ""
                parts.append(rf"\pard{align}\keepn\sb160\sa80\b\fs{sz} {rtf_esc(txt)}\b0\par " + paragraph)
            return
        if node.tag in ("ul", "ol"):
            for i, li in enumerate([c for c in node.children if c.tag == "li"], start=1):
                prefix = f"{i}. " if node.tag == "ol" else "\\bullet  "
                parts.append(f"\\pard\\li360\\sa60 {prefix}{rtf_esc(_node_plain_text(li).strip())}\\par ")
            return
        if node.tag == "table":
            rows = []
            def _collect_rows(n):
                if n.tag == "tr":
                    rows.append(n)
                for child in getattr(n, "children", []):
                    _collect_rows(child)
            _collect_rows(node)
            for r in rows:
                cells = [_node_plain_text(c).strip() for c in r.children if c.tag in ("th", "td")]
                if cells:
                    width = (printable - (active_cols-1)*gap)//active_cols
                    parts.append(r"\trowd " + "".join(rf"\cellx{width*i//len(cells)}" for i in range(1,len(cells)+1)))
                    for cell_text in cells:
                        parts.append(r"\pard\intbl " + rtf_esc(cell_text) + r" \cell ")
                    parts.append(r"\row ")
            return
        if node.tag == "img":
            raw = _decode_safe_docx_image(node)
            if not raw:
                parts.append(paragraph + rtf_esc("[Image unavailable: " + (node.attrs.get("alt") or "Figure") + "]") + r"\par ")
                return
            from PIL import Image
            with Image.open(io.BytesIO(raw)) as image:
                iw, ih = image.size
                width = (printable - (active_cols-1)*gap)//active_cols
                height = twips(h - margins.get("top",25.4) - margins.get("bottom",25.4))
                scale = min(15, width/iw, (height-240)/ih)
                kind = "jpegblip" if image.format == "JPEG" else "pngblip"
                if image.format not in ("PNG", "JPEG"):
                    converted = io.BytesIO()
                    image.save(converted, format="PNG")
                    raw = converted.getvalue()
            parts.append(paragraph + r"{\pict" + rf"\{kind}\picw{iw}\pich{ih}\picwgoal{round(iw*scale)}\pichgoal{round(ih*scale)} " + raw.hex() + r"}\par ")
            return
        if node.tag in ("p", "div", "blockquote", "pre", "figcaption"):
            if any(child.tag in ("img", "table", "div", "p") for child in node.children):
                for child in node.children:
                    walk(child)
                return
            txt = _node_plain_text(node).strip()
            if txt:
                pre_style = r"\f1\fs19 " if node.tag == "pre" else ""
                if node in front:
                    pre_style += r"\qc "
                elif role == "references" and typo.get("reference_hanging_mm"):
                    hang = twips(typo["reference_hanging_mm"])
                    pre_style += rf"\li{hang}\fi-{hang} "
                elif role not in ("abstract","keywords","") and typo.get("first_line_mm"):
                    pre_style += rf"\fi{twips(typo['first_line_mm'])} "
                parts.append(paragraph + pre_style + rtf_esc(txt) + r"\par ")
            return
        if node.tag == "#text" and node.text.strip():
            parts.append(rtf_esc(node.text))
        for c in node.children:
            walk(c)

    role = ""
    for top in parser.root.children:
        if top.tag == "#text" and not top.text.strip():
            continue
        needed = 1 if top in front or top.attrs.get("data-span") == "all" else cols
        if needed != active_cols:
            active_cols = needed
            parts.append(rf"\sect\sectd\sbknone\cols{active_cols}\colsx{gap} ")
        if top.tag in ("h1","h2"):
            role = top.attrs.get("data-section-id","")
            if role in layout.get("page_break_sections", []):
                parts.append(r"\page ")
        walk(top)
        if front and top is front[-1] and layout.get("title_page"):
            parts.append(r"\page ")
    parts.append("}")
    return "".join(parts).encode("ascii", errors="ignore")


def _supervised_request(kind):
    """Keep synchronous API responses while isolating analysis and rendering."""
    import shutil
    from werkzeug.wsgi import wrap_file
    if not request.is_json:
        return _job_rejected("This operation requires a JSON document.", 415)
    asynchronous = request.headers.get("Prefer") == "respond-async"
    job, error = _reserve_request(kind, synchronous=not asynchronous)
    if error:
        return error
    try:
        with (job.path / "input.json").open("wb") as output:
            shutil.copyfileobj(request.stream, output, length=65536)
        if kind in ANALYSIS_ROUTES:
            job.session_auth = _session_auth()
        if asynchronous:
            PARSE_JOBS.start(job)
            return _job_accepted(job)
        opened = PARSE_JOBS.run_sync(job)
    except Exception:
        if not job.finished:
            PARSE_JOBS.abandon(job)
        raise
    if opened is None:
        return _job_rejected(job.error or "Processing failed. Retry with a smaller document.",
                             413 if job.error_code == "resource_limit" else 503)
    stream, status = opened
    response = Response(wrap_file(request.environ, stream), status=status,
                        headers=job.response_headers or {"Content-Type": "application/json"})
    response.call_on_close(lambda: PARSE_JOBS.expire(job))
    return response


@app.route("/api/export/rtf", methods=["POST"])
def export_rtf():
    """Generate a portable Rich Text Format (.rtf) document."""
    from research_engine.request_validation import validate_layout_config
    body = read_json_object()
    title = str(body.get("title", "Research Paper")).strip() or "Research Paper"
    html_body = str(body.get("html", ""))
    try:
        cfg = validate_layout_config(body.get("layout_config"))
        event("render.start", template=template_name(cfg.get("id")), format="rtf")
        rtf_bytes = _build_rtf_bytes(title, html_body, cfg)
    except HtmlDepthError as exc:
        return jsonify({"error": str(exc)}), 422
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    except Exception:
        event("render.failed", level=logging.ERROR, exc=True, format="rtf")
        return jsonify({"error": "RTF export failed."}), 500
    safe_name = sanitize_upload_filename(f"{title}.rtf")
    if not safe_name.endswith(".rtf"):
        safe_name += ".rtf"
    return send_file(
        io.BytesIO(rtf_bytes),
        mimetype="application/rtf",
        as_attachment=True,
        download_name=safe_name,
    )


@app.route("/api/export/docx", methods=["POST"])
def export_docx():
    """Generate a genuine OOXML .docx document from editor HTML."""
    from research_engine.request_validation import validate_layout_config
    body = read_json_object()
    title = str(body.get("title", "Research Paper")) or "Research Paper"
    fmt = str(body.get("format", "IEEE")).upper()
    html_body = str(body.get("html", ""))
    options = body.get("options") if isinstance(body.get("options"), dict) else {}
    try:
        layout_config = validate_layout_config(body.get("layout_config"))
        event("render.start", template=template_name(layout_config.get("id")), format=request.endpoint.removeprefix("export_"))
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400

    editor_bridge = bool(body.get("editor_bridge"))
    sources = {} if editor_bridge else None
    repairs = None
    if editor_bridge:
        from research_engine.document_text import TextRepairs
        repairs = TextRepairs()
        from research_engine.document_text import clean_text
        html_body = clean_text(html_body, repairs, html=True)
        title = clean_text(str(body.get("title", "Research Paper")) or "Research Paper", repairs)
        layout_config = dict(layout_config)
        hf_cfg = dict(layout_config.get("header_footer") or {})
        header_text = str(hf_cfg.get("header_text", "")) or ""
        footer_text = str(hf_cfg.get("footer_text", "")) or ""
        hf_cfg["header_text"] = clean_text(header_text, repairs)
        hf_cfg["footer_text"] = clean_text(footer_text, repairs)
        layout_config["header_footer"] = hf_cfg

    try:
        docx_bytes = _build_docx_bytes(title, fmt, html_body, options, layout_config=layout_config or None, editor_bridge=editor_bridge, sources=sources, repairs=repairs)
        safe_name = sanitize_upload_filename(f"{title}.docx")
        if not safe_name.endswith(".docx"):
            safe_name += ".docx"
        if editor_bridge:
            return jsonify({
                "docx": base64.b64encode(docx_bytes).decode("ascii"),
                "sources": sources or {},
                "text_repairs": {"count": repairs.count if repairs else 0, "entries": (repairs.entries if repairs else [])},
            })
        return send_file(
            io.BytesIO(docx_bytes),
            mimetype="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            as_attachment=True,
            download_name=safe_name,
        )
    except HtmlDepthError as e:
        event("render.rejected", level=logging.WARNING, format=request.endpoint.removeprefix("export_"))
        return jsonify({"error": str(e)}), 422
    except ValueError as e:
        event("render.rejected", level=logging.WARNING, format=request.endpoint.removeprefix("export_"))
        return jsonify({"error": str(e)}), 400
    except Exception as e:
        event("render.failed", level=logging.ERROR, exc=True, format="docx")
        return jsonify({"error": f"DOCX export failed: {e}"}), 500


@app.route("/api/export/pdf", methods=["POST"])
def export_pdf():
    """Generate a valid A4/Letter PDF document from editor HTML using PyMuPDF."""
    from research_engine.request_validation import validate_layout_config
    body = read_json_object()
    title = str(body.get("title", "Research Paper")).strip() or "Research Paper"
    fmt = str(body.get("format", "IEEE")).upper()
    html_body = str(body.get("html", ""))
    options = body.get("options") if isinstance(body.get("options"), dict) else {}
    try:
        layout_config = validate_layout_config(body.get("layout_config"))
        event("render.start", template=template_name(layout_config.get("id")), format=request.endpoint.removeprefix("export_"))
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400

    try:
        pdf_bytes = _build_pdf_bytes(
            title,
            fmt,
            html_body,
            options,
            layout_config=layout_config or None,
            editor_pagination=bool(body.get("editor_pagination")),
        )
        safe_name = sanitize_upload_filename(f"{title}.pdf")
        if not safe_name.endswith(".pdf"):
            safe_name += ".pdf"
        return send_file(
            io.BytesIO(pdf_bytes),
            mimetype="application/pdf",
            as_attachment=True,
            download_name=safe_name,
        )
    except HtmlDepthError as e:
        event("render.rejected", level=logging.WARNING, format=request.endpoint.removeprefix("export_"))
        return jsonify({"error": str(e)}), 422
    except ValueError as e:
        event("render.rejected", level=logging.WARNING, format=request.endpoint.removeprefix("export_"))
        return jsonify({"error": str(e)}), 400
    except Exception as e:
        event("render.failed", level=logging.ERROR, exc=True, format="pdf")
        return jsonify({"error": f"PDF export failed: {e}"}), 500


if os.getenv("RESEARCH_JOB_WORKER") != "1":
    event("server.startup", since=_engine_start, runtime="local" if __name__ == "__main__" else "wsgi")

if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding='utf-8')
    except AttributeError:
        pass

    port = int(os.environ.get("PORT", 5050))
    host = os.environ.get("HOST", "127.0.0.1")
    debug = os.environ.get("FLASK_DEBUG", "false").lower() in ("1", "true", "yes")

    caps = ai_dock.MODEL_MANAGER.get_capabilities()
    event("server.listening", port=port, debug=debug, semantic_ready=bool(caps.get("bge_available")))
    app.run(host=host, port=port, debug=debug, threaded=True)
