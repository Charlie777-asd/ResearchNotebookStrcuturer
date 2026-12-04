#!/usr/bin/env python3
"""
AI Research Workspace – Backend
Powered by Google Gemini API via Flask
"""

import json, re, io, os, sys, uuid, time, secrets, hashlib, hmac, threading, base64, socket, html as html_mod
from collections import OrderedDict
from datetime import datetime
from html.parser import HTMLParser

from flask import Flask, request, jsonify, Response, stream_with_context, send_from_directory, send_file
from flask_cors import CORS
from werkzeug.exceptions import RequestEntityTooLarge
from werkzeug.utils import secure_filename
import requests as req_lib
import urllib3.util.connection as urllib3_cn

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
    classify_source_blocks,
    classify_source_blocks_manual,
    assemble_structured_document,
)

# ── Load .env ────────────────────────────────────────────────────────────────
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
ENV_PATH = os.path.join(BASE_DIR, ".env")
ENV_LOADED = False
try:
    from dotenv import load_dotenv
    if os.path.exists(ENV_PATH):
        ENV_LOADED = load_dotenv(ENV_PATH, override=True)
except ImportError:
    pass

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

# ── App Setup ────────────────────────────────────────────────────────────────
app = Flask(
    __name__,
    static_folder=os.path.join(BASE_DIR, "static"),
    static_url_path="/static",
)

# Restrict CORS to configured origins (default: localhost / 127.0.0.1 dev origins)
_raw_origins = os.environ.get("CORS_ORIGINS", "http://localhost:5050,http://127.0.0.1:5050")
ALLOWED_ORIGINS = [o.strip() for o in _raw_origins.split(",") if o.strip()]
CORS(app, resources={r"/api/*": {"origins": ALLOWED_ORIGINS}}, supports_credentials=False)


@app.after_request
def add_security_headers(response):
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    return response


# ── Configuration ────────────────────────────────────────────────────────────
GEMINI_API_KEY         = os.environ.get("GEMINI_API_KEY", "").strip()
if GEMINI_API_KEY == "your_gemini_api_key_here":
    GEMINI_API_KEY = ""
PREFERRED_MODEL        = os.environ.get("GEMINI_MODEL", "gemini-2.5-flash").strip()
ACTIVE_MODEL           = PREFERRED_MODEL
MAX_UPLOAD_MB          = int(os.environ.get("MAX_UPLOAD_MB", "50"))
MAX_UPLOAD_FILES       = int(os.environ.get("MAX_UPLOAD_FILES", "20"))
MAX_SESSIONS           = int(os.environ.get("MAX_SESSIONS", "100"))
SESSION_TTL_SEC        = int(os.environ.get("SESSION_TTL_SECONDS", "3600"))
MAX_SESSION_CHARS      = int(os.environ.get("MAX_SESSION_CHARS", "500000"))
MAX_PROMPT_INPUT_CHARS = int(os.environ.get("MAX_PROMPT_INPUT_CHARS", "120000"))
GEMINI_TIMEOUT_SEC     = int(os.environ.get("GEMINI_TIMEOUT_SEC", "60"))
GEMINI_STREAM_TIMEOUT  = int(os.environ.get("GEMINI_STREAM_TIMEOUT_SEC", "180"))
GEMINI_MAX_RETRIES     = int(os.environ.get("GEMINI_MAX_RETRIES", "2"))
GEMINI_FORCE_IPV4      = os.environ.get("GEMINI_FORCE_IPV4", "true" if os.name == "nt" else "false").lower() in ("1", "true", "yes")

if GEMINI_FORCE_IPV4:
    urllib3_cn.allowed_gai_family = lambda: socket.AF_INET

HTTP_SESSION = req_lib.Session()

ALLOWED_EXTENSIONS = {"pdf", "docx", "txt", "md", "rtf", "csv", "html", "htm"}

app.config["MAX_CONTENT_LENGTH"] = MAX_UPLOAD_MB * 1024 * 1024


class GeminiAPIError(RuntimeError):
    """Typed upstream Gemini error carrying an appropriate HTTP status code."""
    def __init__(self, message: str, status_code: int = 502):
        super().__init__(message)
        self.status_code = status_code


class UploadValidationError(ValueError):
    """Typed upload validation error carrying an HTTP status code."""
    def __init__(self, message: str, status_code: int = 400):
        super().__init__(message)
        self.status_code = status_code


@app.errorhandler(RequestEntityTooLarge)
def handle_file_too_large(_e):
    return jsonify({"error": f"Upload exceeds maximum allowed size of {MAX_UPLOAD_MB} MB."}), 413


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


def extract_text_from_file(f) -> dict:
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

    content_bytes = f.read()
    if hasattr(f, 'seek'):
        f.seek(0)

    if not content_bytes or len(content_bytes) == 0:
        raise UploadValidationError(f"Uploaded file '{filename}' is empty.", status_code=400)

    text = ""
    pages = 1
    pages_list: list[dict] = []

    if ext == "pdf":
        if not PDF_OK:
            raise UploadValidationError("PyMuPDF (fitz) is not installed on server for PDF parsing.", status_code=503)
        try:
            doc = fitz.open(stream=content_bytes, filetype="pdf")
            pages = len(doc)
            extracted_pages = []
            for p_idx, page in enumerate(doc, start=1):
                p_txt = page.get_text()
                extracted_pages.append(p_txt)
                if p_txt.strip():
                    pages_list.append({"page": p_idx, "text": p_txt})
            text = "\n\n".join(extracted_pages)
        except Exception:
            raise UploadValidationError(f"Could not parse PDF '{filename}'. The file may be corrupted or encrypted.", status_code=400)
    elif ext == "docx":
        if not DOCX_OK:
            raise UploadValidationError("python-docx is not installed on server for DOCX parsing.", status_code=503)
        try:
            doc = DocxDocument(io.BytesIO(content_bytes))
            paragraphs = [p.text for p in doc.paragraphs if p.text.strip()]
            for table in doc.tables:
                for row in table.rows:
                    row_vals = [c.text.strip() for c in row.cells if c.text.strip()]
                    if row_vals:
                        paragraphs.append(" | ".join(row_vals))
            text = "\n\n".join(paragraphs)
            pages = max(1, len(paragraphs) // 10)
            pages_list = [{"page": 1, "text": text}] if text.strip() else []
        except Exception:
            raise UploadValidationError(f"Could not parse DOCX '{filename}'. The file may be corrupted.", status_code=400)
    else:
        for enc in ["utf-8", "utf-8-sig", "latin-1", "cp1252"]:
            try:
                text = content_bytes.decode(enc)
                break
            except UnicodeDecodeError:
                continue
        if not text and content_bytes:
            text = content_bytes.decode("utf-8", errors="ignore")
        if ext in ("html", "htm"):
            p = _SimpleHTMLTreeParser()
            p.feed(text)
            p.close()
            text = _node_plain_text(p.root)
        pages = max(1, len(text.splitlines()) // 40)
        pages_list = [{"page": 1, "text": text}] if text.strip() else []

    if not text.strip():
        raise UploadValidationError(f"No readable text could be extracted from '{filename}'.", status_code=400)

    word_count = len(re.findall(r'\w+', text))

    return {
        "filename": filename,
        "text": text,
        "type": ext,
        "pages": pages,
        "pages_list": pages_list,
        "word_count": word_count
    }


# ── Dynamic Model Adapter ───────────────────────────────────────────────────

_DISCOVERED_MODELS_CACHE = []
_LAST_DISCOVERY_TIME = 0

def fetch_available_models(api_key: str = None, raise_on_auth_error: bool = False) -> list:
    """Fetch available Gemini model names using x-goog-api-key header."""
    global _DISCOVERED_MODELS_CACHE, _LAST_DISCOVERY_TIME
    key = api_key or GEMINI_API_KEY
    if not key:
        return []

    if _DISCOVERED_MODELS_CACHE and (time.time() - _LAST_DISCOVERY_TIME < 300):
        return _DISCOVERED_MODELS_CACHE

    try:
        url = "https://generativelanguage.googleapis.com/v1beta/models"
        r = HTTP_SESSION.get(url, headers={"x-goog-api-key": key}, timeout=(3, 6))
        if r.status_code in (400, 401, 403):
            err_msg = ""
            try:
                err_msg = r.json().get("error", {}).get("message", "")
            except Exception:
                pass
            if r.status_code in (401, 403) or "api key" in err_msg.lower():
                if raise_on_auth_error:
                    raise GeminiAPIError("Invalid GEMINI_API_KEY. Please configure a valid Google Gemini API key.", 503)
                return []
        r.raise_for_status()
        data = r.json()
        models_list = []
        for m in data.get("models", []):
            name = m.get("name", "").split("/")[-1]
            methods = m.get("supportedGenerationMethods", [])
            if "generateContent" in methods and name:
                models_list.append(name)

        if models_list:
            _DISCOVERED_MODELS_CACHE = models_list
            _LAST_DISCOVERY_TIME = time.time()
            return models_list
    except GeminiAPIError:
        raise
    except Exception as e:
        print(f"[model-adapter] Notice: Could not list models ({type(e).__name__})")

    return _DISCOVERED_MODELS_CACHE


_NON_TEXT_MODEL_TOKENS = (
    "-tts", "-image", "gemma-", "embedding", "imagen", "veo",
    "robotics", "computer-use", "customtools", "deep-research", "audio"
)


def _is_text_generation_model(name: str) -> bool:
    low = (name or "").lower()
    return bool(low) and not any(tok in low for tok in _NON_TEXT_MODEL_TOKENS)


def get_candidate_models() -> list:
    """Return a concise, prioritized list (max 4) of text-capable Gemini models."""
    fetched = [m for m in fetch_available_models() if _is_text_generation_model(m)]
    fetched_set = set(fetched)

    preferred_order = [
        ACTIVE_MODEL,
        PREFERRED_MODEL,
        "gemini-2.5-flash",
        "gemini-flash-latest",
        "gemini-2.5-flash-lite",
        "gemini-2.5-pro",
    ]

    candidates = []
    for m in preferred_order:
        if not m or not _is_text_generation_model(m):
            continue
        # If we have a live model list from Google, skip models known to be absent (e.g. deprecated 2.0-flash)
        if fetched_set and m not in fetched_set:
            continue
        if m not in candidates:
            candidates.append(m)

    for m in fetched:
        if m not in candidates:
            candidates.append(m)
        if len(candidates) >= 4:
            break

    if not candidates:
        candidates = ["gemini-2.5-flash", "gemini-flash-latest", "gemini-2.5-flash-lite"]

    return candidates[:4]


def _retry_delay(attempt: int, retry_after_header: str | None = None) -> float:
    if retry_after_header:
        try:
            return min(5.0, max(0.5, float(retry_after_header)))
        except ValueError:
            pass
    return min(5.0, 1.0 * (2 ** attempt))


def call_gemini(
    prompt: str,
    max_tokens: int = 4096,
    temperature: float = 0.4,
    response_mime_type: str | None = None,
    response_schema: dict | None = None,
) -> str:
    """Call Gemini API with x-goog-api-key header, structured JSON support, retries, and fallback."""
    global ACTIVE_MODEL
    if not GEMINI_API_KEY:
        raise GeminiAPIError("GEMINI_API_KEY is not configured. Set it in .env or environment variables.", 503)

    candidates = get_candidate_models()
    last_error = "Unknown error"
    last_status = 502

    for model in candidates:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
        headers = {
            "Content-Type": "application/json",
            "x-goog-api-key": GEMINI_API_KEY,
        }
        gen_config = {
            "temperature": temperature,
            "maxOutputTokens": max_tokens,
        }
        if response_mime_type:
            gen_config["responseMimeType"] = response_mime_type
        if response_schema:
            gen_config["responseSchema"] = response_schema

        payload = {
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": gen_config,
        }

        for attempt in range(GEMINI_MAX_RETRIES + 1):
            try:
                response = HTTP_SESSION.post(url, headers=headers, json=payload, timeout=(10, GEMINI_TIMEOUT_SEC))

                # Retry on rate limit or transient upstream failures
                if response.status_code in (429, 502, 503, 504):
                    last_status = response.status_code
                    last_error = "Gemini API rate limit exceeded" if response.status_code == 429 else f"Upstream HTTP {response.status_code}"
                    if attempt < GEMINI_MAX_RETRIES:
                        time.sleep(_retry_delay(attempt, response.headers.get("Retry-After")))
                        continue
                    break

                if response.status_code in (401, 403):
                    raise GeminiAPIError("Gemini API authentication failed. Verify GEMINI_API_KEY.", 502)

                if response.status_code == 400:
                    err_msg = ""
                    try:
                        err_msg = response.json().get("error", {}).get("message", "")
                    except Exception:
                        pass
                    if "api key" in err_msg.lower():
                        raise GeminiAPIError("Invalid GEMINI_API_KEY. Please configure a valid Google Gemini API key.", 502)
                    if "responseSchema" in gen_config:
                        gen_config.pop("responseSchema", None)
                        continue

                if response.status_code in (400, 404) and len(candidates) > 1:
                    last_status = response.status_code
                    last_error = f"Model '{model}' unavailable (HTTP {response.status_code})"
                    break

                response.raise_for_status()
                data = response.json()
                c_list = data.get("candidates", [])
                if not c_list:
                    raise GeminiAPIError("Gemini returned empty candidates list", 502)
                parts = c_list[0].get("content", {}).get("parts", [])
                if not parts or "text" not in parts[0]:
                    raise GeminiAPIError("Gemini candidate contains no text parts", 502)

                if ACTIVE_MODEL != model:
                    ACTIVE_MODEL = model

                return parts[0]["text"]
            except GeminiAPIError:
                raise
            except req_lib.exceptions.Timeout:
                last_status = 504
                last_error = "Gemini API request timed out"
                if attempt < GEMINI_MAX_RETRIES:
                    time.sleep(_retry_delay(attempt))
                    continue
                break
            except req_lib.exceptions.RequestException as e:
                last_status = 502
                last_error = f"Upstream connection error ({type(e).__name__})"
                if attempt < GEMINI_MAX_RETRIES:
                    time.sleep(_retry_delay(attempt))
                    continue
                break

    raise GeminiAPIError(f"Gemini request failed: {last_error}", last_status)


def stream_gemini(prompt: str, max_tokens: int = 8192, temperature: float = 0.4):
    """Call Gemini streaming API with x-goog-api-key header, bounded retries, and fallback."""
    global ACTIVE_MODEL
    if not GEMINI_API_KEY:
        raise GeminiAPIError("GEMINI_API_KEY is not configured. Set it in .env or environment variables.", 503)

    candidates = get_candidate_models()
    last_error = "Unknown error"
    last_status = 502

    for model in candidates:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:streamGenerateContent?alt=sse"
        headers = {
            "Content-Type": "application/json",
            "x-goog-api-key": GEMINI_API_KEY,
        }
        payload = {
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {
                "temperature": temperature,
                "maxOutputTokens": max_tokens,
            }
        }
        for attempt in range(GEMINI_MAX_RETRIES + 1):
            try:
                response = HTTP_SESSION.post(url, headers=headers, json=payload, stream=True, timeout=(10, GEMINI_STREAM_TIMEOUT))
                if response.status_code in (429, 502, 503, 504):
                    last_status = response.status_code
                    last_error = "Gemini API rate limit exceeded" if response.status_code == 429 else f"Upstream HTTP {response.status_code}"
                    if attempt < GEMINI_MAX_RETRIES:
                        time.sleep(_retry_delay(attempt, response.headers.get("Retry-After")))
                        continue
                    break

                if response.status_code in (401, 403):
                    raise GeminiAPIError("Gemini API authentication failed. Verify GEMINI_API_KEY.", 502)

                if response.status_code == 400:
                    err_msg = ""
                    try:
                        err_msg = response.json().get("error", {}).get("message", "")
                    except Exception:
                        pass
                    if "api key" in err_msg.lower():
                        raise GeminiAPIError("Invalid GEMINI_API_KEY. Please configure a valid Google Gemini API key.", 502)

                if response.status_code in (400, 404) and len(candidates) > 1:
                    last_status = response.status_code
                    last_error = f"Streaming model '{model}' unavailable (HTTP {response.status_code})"
                    break

                response.raise_for_status()

                if ACTIVE_MODEL != model:
                    ACTIVE_MODEL = model

                return response
            except GeminiAPIError:
                raise
            except req_lib.exceptions.Timeout:
                last_status = 504
                last_error = "Gemini streaming request timed out"
                if attempt < GEMINI_MAX_RETRIES:
                    time.sleep(_retry_delay(attempt))
                    continue
                break
            except req_lib.exceptions.RequestException as e:
                last_status = 502
                last_error = f"Upstream connection error ({type(e).__name__})"
                if attempt < GEMINI_MAX_RETRIES:
                    time.sleep(_retry_delay(attempt))
                    continue
                break

    raise GeminiAPIError(f"Gemini streaming failed: {last_error}", last_status)


def make_event_stream(prompt: str, max_tokens: int = 8192, context_meta: dict = None):
    """Generator that yields SSE events from a Gemini streaming call."""
    def generator():
        try:
            if context_meta and context_meta.get("truncated"):
                yield f"data: {json.dumps({'meta': context_meta, 'done': False})}\n\n"
            r = stream_gemini(prompt, max_tokens=max_tokens)
            for raw_line in r.iter_lines():
                if not raw_line:
                    continue
                line = raw_line.decode("utf-8") if isinstance(raw_line, bytes) else raw_line
                if not line.startswith("data: "):
                    continue
                json_str = line[len("data: "):]
                try:
                    chunk = json.loads(json_str)
                    candidates = chunk.get("candidates", [])
                    if not candidates:
                        continue
                    candidate = candidates[0]
                    parts = candidate.get("content", {}).get("parts", [])
                    token = parts[0].get("text", "") if parts else ""
                    finish = candidate.get("finishReason", "")
                    if token:
                        yield f"data: {json.dumps({'token': token, 'done': False})}\n\n"
                    if finish and finish != "":
                        yield f"data: {json.dumps({'token': '', 'done': True})}\n\n"
                        return
                except (json.JSONDecodeError, IndexError, KeyError):
                    continue
            yield f"data: {json.dumps({'token': '', 'done': True})}\n\n"
        except Exception as e:
            print(f"[sse] Stream error: {type(e).__name__}: {e}")
            yield f"data: {json.dumps({'error': str(e), 'done': True})}\n\n"
    return generator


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
    """Parse JSON safely from model text."""
    try:
        data = json.loads(raw_text)
        if isinstance(data, dict):
            return data
    except json.JSONDecodeError:
        pass
    json_match = re.search(r'\{[\s\S]*\}', raw_text)
    if not json_match:
        raise GeminiAPIError("Model did not return a valid JSON object", 502)
    try:
        data = json.loads(json_match.group())
    except json.JSONDecodeError:
        raise GeminiAPIError("Model returned malformed JSON", 502)
    if not isinstance(data, dict):
        raise GeminiAPIError("Model JSON root must be an object", 502)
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


def sse_response(prompt: str, max_tokens: int = 8192, context_meta: dict = None):
    return Response(
        stream_with_context(make_event_stream(prompt, max_tokens, context_meta=context_meta)()),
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


@app.route("/api/health", methods=["GET"])
def health():
    if not GEMINI_API_KEY:
        return jsonify({
            "status": "error",
            "message": "GEMINI_API_KEY is not configured",
            "model": ACTIVE_MODEL,
            "configured": False,
        }), 503
    try:
        models = fetch_available_models(raise_on_auth_error=True)
        candidates = get_candidate_models()
        display_model = candidates[0] if candidates else ACTIVE_MODEL
        return jsonify({
            "status": "ok",
            "configured": True,
            "model": display_model,
            "models": models if models else candidates,
        })
    except GeminiAPIError as e:
        return jsonify({
            "status": "error",
            "configured": True,
            "valid_key": False,
            "message": str(e),
            "model": ACTIVE_MODEL,
        }), 503
    except Exception as e:
        return jsonify({"status": "error", "message": str(e), "model": ACTIVE_MODEL}), 503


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

    for idx, f in enumerate(files, start=1):
        safe_name = sanitize_upload_filename(getattr(f, "filename", "unknown"))
        try:
            result = extract_text_from_file(f)
            results.append({
                "index": idx,
                "filename": result["filename"],
                "type": result["type"],
                "pages": result["pages"],
                "word_count": result["word_count"],
                "char_count": len(result["text"]),
                "status": "ok"
            })
            sources_for_blocks.append({
                "filename": result["filename"],
                "pages_list": result.get("pages_list", []),
                "text": result["text"],
            })
            merged_text.append(
                f"=== SOURCE {idx}: {result['filename']} (type={result['type']}, pages={result['pages']}, words={result['word_count']}) ===\n"
                f"{result['text']}\n"
                f"=== END SOURCE {idx}: {result['filename']} ==="
            )
            total_words += result["word_count"]
        except UploadValidationError as e:
            results.append({
                "index": idx,
                "filename": safe_name,
                "status": "error",
                "error": str(e)
            })
        except Exception as e:
            print(f"[upload-multi] Error processing upload: {type(e).__name__}")
            results.append({
                "index": idx,
                "filename": safe_name,
                "status": "error",
                "error": "Failed to extract text from file"
            })

    if not any(r["status"] == "ok" for r in results):
        first_err = next((r.get("error") for r in results if r.get("error")), "All uploaded files failed to process")
        return jsonify({"error": first_err, "files": results}), 400

    full_text = "\n\n".join(merged_text)
    original_chars = len(full_text)
    session_truncated = False
    if original_chars > MAX_SESSION_CHARS:
        full_text = full_text[:MAX_SESSION_CHARS]
        session_truncated = True

    source_blocks = extract_source_blocks(sources=sources_for_blocks)

    session_id, session_token = SESSIONS.create({
        "text": full_text,
        "files": results,
        "sources": sources_for_blocks,
        "blocks": source_blocks,
        "total_words": total_words,
        "original_chars": original_chars,
        "truncated": session_truncated,
    })

    resp = jsonify({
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
    Deep document analysis: builds the research structure graph.
    Classifies sections, detects missing parts, measures completion.
    """
    body = request.get_json(force=True) or {}
    text, _, err_resp = resolve_session_text(body, ("text",))
    if err_resp:
        return err_resp
    if not text:
        return jsonify({"error": "No text provided"}), 400

    prompt_text, context_meta = prepare_prompt_text(text)
    truncation_note = (
        f"\nNOTE: Input exceeded model prompt limit; analyzing {context_meta['used_chars']} of {context_meta['original_chars']} characters.\n"
        if context_meta["truncated"]
        else ""
    )

    prompt = f"""You are an expert academic document analyst. Analyze ONLY the provided research document and return ONLY a JSON object.
STRICT GROUNDING RULES:
- Base every field strictly on the provided text. Do NOT invent findings, numbers, or citations that are not in the document.
- If a section is absent or incomplete, set "present": false or reflect actual completion and list what is missing in "issues".{truncation_note}

The JSON must have exactly this structure:
{{
  "title": "detected or suggested title",
  "document_type": "research paper / thesis / review / notes / other",
  "overall_completion": 0-100,
  "sections": [
    {{
      "id": "abstract",
      "label": "Abstract",
      "present": true/false,
      "completion": 0-100,
      "confidence": 0-100,
      "word_count": 0,
      "summary": "1-2 sentence summary of this section's content",
      "issues": ["list of detected issues"],
      "suggestions": ["list of improvement suggestions"]
    }}
  ],
  "missing_sections": ["list of section names that are missing"],
  "duplicate_content": ["descriptions of any repeated content detected"],
  "citation_count": 0,
  "figure_count": 0,
  "table_count": 0,
  "equation_count": 0,
  "detected_references": ["up to 5 reference strings found verbatim in the document"],
  "keywords": ["detected keywords"],
  "research_domain": "detected academic domain"
}}

Include ALL of these sections in your analysis (mark present: false if missing):
Abstract, Keywords, Introduction, Literature Review, Research Gap, Problem Statement, 
Objectives, Hypothesis, Methodology, Dataset, Algorithms/Architecture, Implementation, 
Experimental Setup, Results, Discussion, Limitations, Future Scope, Conclusion, 
Acknowledgements, References, Appendix

Document to analyze:
\"\"\"
{prompt_text}
\"\"\"

Return ONLY valid JSON. No markdown, no explanation."""

    try:
        content = call_gemini(
            prompt,
            max_tokens=4096,
            temperature=0.2,
            response_mime_type="application/json",
        )
        result = validate_analysis_response(parse_and_validate_json(content))
        result["context_meta"] = context_meta
        return jsonify(result)
    except GeminiAPIError as e:
        print(f"[analyze] Gemini error ({e.status_code}): {e}")
        return jsonify({"error": str(e)}), e.status_code
    except Exception as e:
        print(f"[analyze] Unexpected error: {type(e).__name__}")
        return jsonify({"error": "Document analysis failed"}), 500


@app.route("/api/extract-blocks", methods=["POST"])
def extract_blocks_route():
    """
    Deterministic block extraction (Step 2 of guided workflow) without running
    any classifier or calling Gemini.
    """
    body = request.get_json(force=True) or {}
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
    Source-preserving research structuring engine supporting 3 modes:
      - "native" (default): AI-independent Python NLP/TF-IDF/heading classifier
      - "smart": explicit opt-in Gemini block-ID classification
      - "manual": leaves all blocks in unassigned panel for manual placement
    """
    body = request.get_json(force=True) or {}
    template_id = str(body.get("template_id", "general")).strip()
    template = get_template(template_id)
    if not template:
        return jsonify({"error": f"Unknown template '{template_id}'"}), 400

    mode = str(body.get("mode", "native")).strip().lower()
    if mode not in ("native", "smart", "manual"):
        return jsonify({"error": f"Unsupported structuring mode '{mode}'. Use 'native', 'smart', or 'manual'."}), 400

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

    if provided_blocks:
        blocks = []
        active_hd_by_file = {}
        for pos, pb in enumerate(provided_blocks):
            if not isinstance(pb, dict):
                continue
            txt = str(pb.get("text") or "").strip()
            if not txt:
                continue
            fname = str(pb.get("filename") or pb.get("source_file") or "Source Notes")
            bid = str(pb.get("id") or f"B{pos + 1}")
            hd_here, is_hd_only = detect_block_heading(txt)
            eff_hd = hd_here or active_hd_by_file.get(fname, "")
            active_hd_by_file[fname] = eff_hd
            blocks.append({
                "id": bid,
                "text": txt,
                "filename": fname,
                "position": int(pb.get("position", pos)),
                "page": int(pb.get("page") or 1),
                "detected_heading": eff_hd,
                "is_heading_only": is_hd_only,
                "candidate_sections": [],
                "classification_score": 0.0,
                "confidence": 0,
                "status": "pending",
                "word_count": len(re.findall(r"\w+", txt)),
                "char_count": len(txt),
            })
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
        if mode == "native":
            mapping_result = classify_source_blocks_native(blocks, template)
        elif mode == "manual":
            mapping_result = classify_source_blocks_manual(blocks, template)
        else:
            mapping_result = classify_source_blocks(blocks, template, call_gemini)

        mapping_result["latency_ms"] = round((time.perf_counter() - t0) * 1000.0, 2)
        assembled = assemble_structured_document(template, blocks, mapping_result, title=title)
        return jsonify(assembled)
    except GeminiAPIError as e:
        print(f"[structure-research] Gemini error ({e.status_code}): {e}")
        return jsonify({"error": str(e)}), e.status_code
    except ValueError as e:
        return jsonify({"error": str(e)}), 502
    except Exception as e:
        print(f"[structure-research] Unexpected error: {type(e).__name__}")
        return jsonify({"error": "Research structuring failed"}), 500


@app.route("/api/assemble-document", methods=["POST"])
def assemble_document_route():
    """
    Deterministic backend document assembly from user-adjusted block-to-section mappings.
    Requires no Gemini API access.
    """
    body = request.get_json(force=True) or {}
    template_id = str(body.get("template_id", "general")).strip()
    template = get_template(template_id)
    if not template:
        return jsonify({"error": f"Unknown template '{template_id}'"}), 400

    blocks = body.get("blocks") if isinstance(body.get("blocks"), list) else []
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
    assembled = assemble_structured_document(template, blocks, mapping_result, title=title)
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

    content_bytes = f.read()
    if not content_bytes:
        return jsonify({"error": f"Uploaded file '{filename}' is empty."}), 400

    warnings: list[str] = []
    html_parts: list[str] = []
    title = os.path.splitext(filename)[0].replace("_", " ").replace("-", " ").strip() or "Imported Document"
    pages = 1
    plain_text = ""

    if ext == "docx":
        if not DOCX_OK:
            return jsonify({"error": "python-docx is not installed on server for DOCX import."}), 503
        try:
            from docx.oxml.ns import qn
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
                    rows_html = []
                    for r_i, row in enumerate(tbl.rows):
                        cell_tag = "th" if r_i == 0 else "td"
                        cells_html = []
                        row_txt = []
                        for cell in row.cells:
                            c_txt = html_mod.escape(cell.text.strip())
                            row_txt.append(cell.text.strip())
                            cells_html.append(f"<{cell_tag}>{c_txt or '&nbsp;'}</{cell_tag}>")
                        if any(row_txt):
                            plain_chunks.append(" | ".join(row_txt))
                        rows_html.append("<tr>" + "".join(cells_html) + "</tr>")
                    if rows_html:
                        html_parts.append("<table>" + "".join(rows_html) + "</table>")

            flush_list()
            plain_text = "\n\n".join(plain_chunks)
            pages = max(1, len(plain_chunks) // 10)
        except Exception:
            return jsonify({"error": f"Could not import DOCX '{filename}'. The file may be corrupted."}), 400

    elif ext == "pdf":
        if not PDF_OK:
            return jsonify({"error": "PyMuPDF (fitz) is not installed on server for PDF import."}), 503
        try:
            doc = fitz.open(stream=content_bytes, filetype="pdf")
            pages = len(doc)
            warnings.append("PDF import preserves text paragraphs and page boundaries; complex multi-column layouts, fonts, and vector tables cannot be reconstructed 1:1.")
            page_texts = []
            for p_idx, page in enumerate(doc, start=1):
                if p_idx > 1:
                    html_parts.append('<div class="page-break" contenteditable="false"><span class="page-break-label">Page Break</span></div>')
                blocks = page.get_text("blocks")
                p_chunks = []
                for blk in sorted(blocks, key=lambda b: (round(b[1], 1), round(b[0], 1))):
                    txt = (blk[4] or "").strip() if len(blk) >= 5 else ""
                    if not txt:
                        continue
                    p_chunks.append(txt)
                    escaped = html_mod.escape(txt).replace("\n", "<br>")
                    html_parts.append(f"<p>{escaped}</p>")
                if p_chunks:
                    page_texts.append("\n\n".join(p_chunks))
            plain_text = "\n\n".join(page_texts)
        except Exception:
            return jsonify({"error": f"Could not import PDF '{filename}'. The file may be corrupted or encrypted."}), 400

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

    return jsonify({
        "filename": filename,
        "type": ext,
        "title": title,
        "html": "\n".join(html_parts),
        "text": plain_text,
        "pages": pages,
        "word_count": len(re.findall(r"\w+", plain_text)),
        "warnings": warnings,
    })


@app.route("/api/rewrite", methods=["POST"])
def rewrite():
    """Stream a rewritten version of a specific section."""
    body = request.get_json(force=True) or {}
    section_text = body.get("text", "").strip()
    if not section_text:
        return jsonify({"error": "No section text provided"}), 400
    section_name = body.get("section", "section")
    action = body.get("action", "rewrite_academic")
    context = body.get("context", "")
    if not context and body.get("session_id"):
        resolved, _, err_resp = resolve_session_text(body, ())
        if err_resp:
            return err_resp
        context = resolved
    fmt = body.get("format", "IEEE")

    prompt_section, sec_meta = prepare_prompt_text(section_text, max_chars=MAX_PROMPT_INPUT_CHARS // 2)
    prompt_context, _ = prepare_prompt_text(context, max_chars=MAX_PROMPT_INPUT_CHARS // 2)

    action_prompts = {
        "rewrite_academic": f"Rewrite the following {section_name} section in formal academic English suitable for {fmt} publication. Improve clarity, precision, and academic tone while preserving all factual content and never inventing data or citations.",
        "improve_clarity": f"Improve the clarity and readability of this {section_name} section. Simplify complex sentences, fix ambiguities, and ensure logical flow. Maintain academic register without adding unverified claims.",
        "reduce_plagiarism": f"Paraphrase and restructure this {section_name} section to reduce similarity with existing literature. Use different sentence structures and vocabulary while preserving factual meaning.",
        "expand": f"Expand this {section_name} section with clearer academic explanation and structure based strictly on the provided text and context. Where additional experimental details or citations would strengthen a claim but are absent, insert `[MISSING: ...]` placeholders instead of fabricating data.",
        "compress": f"Condense this {section_name} section to ~60% of its current length while retaining all critical factual information.",
        "improve_grammar": f"Fix all grammar, spelling, punctuation, and style issues in this {section_name} section. Maintain the author's voice and factual content.",
        "improve_flow": f"Improve the logical flow and transitions in this {section_name} section without adding unsupported claims.",
        "generate_citations": f"Identify every empirical or literature claim in this {section_name} section that requires an academic citation and insert explicit `[CITATION NEEDED: <topic/claim>]` placeholders. Do NOT invent fake author names, years, or references.",
        "convert_apa_ieee": f"Convert existing citations in this text from APA format to IEEE numbered format [n], preserving only citations actually present.",
        "convert_ieee_apa": f"Convert existing citations in this text from IEEE numbered format [n] to APA author-date format, preserving only citations actually present.",
        "explain": f"Provide a detailed plain-English explanation of what this {section_name} section says, including its key claims, methods, and findings.",
        "detect_missing": f"Analyze this {section_name} section and identify: (1) missing information that should be present, (2) unsupported claims lacking evidence or citations, (3) gaps in logic or methodology.",
        "suggest_improvements": f"List 5-7 specific, actionable improvements for this {section_name} section to make it more suitable for top-tier journal publication without fabricating results."
    }

    action_text = action_prompts.get(action, action_prompts["rewrite_academic"])
    ctx_block = f"Context from the full paper:\n\"\"\"\n{prompt_context}\n\"\"\"\n\n" if prompt_context else ""

    prompt = f"""{action_text}

{ctx_block}{section_name} content to process:
\"\"\"
{prompt_section}
\"\"\"

Provide the result directly without any preamble. Never fabricate data, statistics, or citations."""

    return sse_response(prompt, max_tokens=4096, context_meta=sec_meta)


@app.route("/api/chat", methods=["POST"])
def chat():
    """Stream an AI assistant chat response."""
    body = request.get_json(force=True) or {}
    message = body.get("message", "").strip()
    document_context = body.get("document_context", "")
    if not document_context and body.get("session_id"):
        resolved, _, err_resp = resolve_session_text(body, ())
        if err_resp:
            return err_resp
        document_context = resolved
    chat_history = body.get("history", [])

    if not message:
        return jsonify({"error": "No message provided"}), 400

    prompt_ctx, ctx_meta = prepare_prompt_text(document_context, max_chars=MAX_PROMPT_INPUT_CHARS // 2)

    history_text = ""
    if chat_history:
        history_text = "Previous conversation:\n"
        for h in chat_history[-6:]:
            role = "User" if h.get("role") == "user" else "AI"
            history_text += f"{role}: {h.get('content', '')}\n"
        history_text += "\n"

    doc_ctx_block = f"Document context:\n\"\"\"\n{prompt_ctx}\n\"\"\"\n" if prompt_ctx else ""
    prompt = f"""You are an expert academic research assistant embedded in a professional research workspace.
STRICT GROUNDING RULES:
- Base claims about the user's paper strictly on the provided Document context.
- Never fabricate experimental results, metrics, or bibliographic citations. If citations or evidence are missing, mark them clearly as `[MISSING: ...]`.

{history_text}

{doc_ctx_block}

User's request: {message}

Provide a detailed, expert-level academic response."""

    return sse_response(prompt, max_tokens=4096, context_meta=ctx_meta)


@app.route("/api/quality-score", methods=["POST"])
def quality_score():
    """Generate a comprehensive 100-point research quality score."""
    body = request.get_json(force=True) or {}
    paper, _, err_resp = resolve_session_text(body, ("paper", "text"))
    if err_resp:
        return err_resp
    if not paper:
        return jsonify({"error": "No paper text provided"}), 400

    prompt_paper, context_meta = prepare_prompt_text(paper)
    prompt = f"""You are a senior peer reviewer for a top-tier academic journal. Evaluate ONLY the provided research document and return ONLY a JSON object.
Do not invent strengths, citations, or results not present in the text. Penalize missing citations, missing methodology details, or placeholder gaps accurately.

JSON structure:
{{
  "overall": 0-100,
  "breakdown": {{
    "structure_completeness": 0-15,
    "citation_quality": 0-10,
    "novelty": 0-15,
    "grammar_language": 0-10,
    "academic_tone": 0-10,
    "methodology": 0-15,
    "result_clarity": 0-10,
    "logical_flow": 0-10,
    "reference_consistency": 0-5
  }},
  "grade": "A+ / A / B+ / B / C / D / F",
  "journal_readiness": "Ready / Needs Minor Revision / Needs Major Revision / Not Ready",
  "strengths": ["list of 3-5 strengths grounded in the text"],
  "critical_issues": ["list of 3-5 critical issues"],
  "recommendations": [
    {{"priority": "High/Medium/Low", "action": "specific improvement action", "section": "affected section"}}
  ],
  "estimated_acceptance_chance": "X% at top-tier / Y% at mid-tier journals"
}}

Research document:
\"\"\"
{prompt_paper}
\"\"\"

Return ONLY valid JSON."""

    try:
        content = call_gemini(
            prompt,
            max_tokens=2048,
            temperature=0.2,
            response_mime_type="application/json",
        )
        result = validate_quality_score_response(parse_and_validate_json(content))
        result["context_meta"] = context_meta
        return jsonify(result)
    except GeminiAPIError as e:
        print(f"[quality-score] Gemini error ({e.status_code}): {e}")
        return jsonify({"error": str(e)}), e.status_code
    except Exception as e:
        print(f"[quality-score] Unexpected error: {type(e).__name__}")
        return jsonify({"error": "Quality scoring failed"}), 500


@app.route("/api/templates", methods=["GET"])
def get_templates():
    """Return all deterministic academic/research templates."""
    return jsonify({"templates": list_templates()})


@app.route("/api/validate-document", methods=["POST"])
def validate_document_route():
    """Run native deterministic validation checks on editor HTML & block mappings without AI."""
    body = request.get_json(force=True) or {}
    template_id = str(body.get("template_id") or "general").strip()
    template = get_template(template_id) or get_template("general")
    blocks = body.get("blocks") if isinstance(body.get("blocks"), list) else []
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


# ── Optional Policy-Compliant Modular AI Dock ────────────────────────────────

@app.route("/api/ai-dock/providers", methods=["GET"])
def ai_dock_providers():
    """Return connection & policy eligibility states for modular AI Dock providers."""
    dock_token = request.headers.get("X-Dock-Token", "").strip()
    provider_id = request.args.get("provider_id", "").strip().lower()
    tokens = {provider_id: dock_token} if (provider_id and dock_token) else {}
    if dock_token and not provider_id:
        tokens = {"gemini_byok": dock_token, "chatgpt": dock_token}
    return jsonify({"providers": ai_dock.list_providers(tokens)})


@app.route("/api/ai-dock/connect", methods=["POST"])
def ai_dock_connect():
    """Authenticate an eligible user-owned AI Dock provider session (never uses app credits)."""
    body = request.get_json(force=True) or {}
    provider_id = str(body.get("provider_id") or "").strip().lower()
    adapter = ai_dock.get_adapter(provider_id)
    if not adapter:
        return jsonify({"error": f"Unknown provider '{provider_id}'", "state": "provider_unavailable"}), 404
    data, status_code = adapter.connect(body)
    return jsonify(data), status_code


@app.route("/api/ai-dock/disconnect", methods=["POST"])
def ai_dock_disconnect():
    """Immediately purge the ephemeral user-owned AI Dock session credential."""
    body = request.get_json(force=True) or {}
    dock_token = (
        request.headers.get("X-Dock-Token", "").strip()
        or str(body.get("dock_token") or "").strip()
    )
    purged = ai_dock.DOCK_STORE.delete(dock_token)
    return jsonify({"disconnected": True, "purged": purged, "state": "not_connected"})


@app.route("/api/ai-dock/chat", methods=["POST"])
def ai_dock_chat():
    """
    Stream conversational assistance ONLY via verified user-owned dock credentials.
    Explicitly refuses to fall back to application `.env` GEMINI_API_KEY credits.
    """
    body = request.get_json(force=True) or {}
    provider_id = str(body.get("provider_id") or "gemini_byok").strip().lower()
    dock_token = (
        request.headers.get("X-Dock-Token", "").strip()
        or str(body.get("dock_token") or "").strip()
    )
    adapter = ai_dock.get_adapter(provider_id)
    if not adapter:
        return jsonify({"error": "Unsupported AI provider.", "state": "provider_unavailable"}), 404

    cred_rec, err = ai_dock.DOCK_STORE.get(dock_token, provider_id)
    if err or not cred_rec:
        return jsonify({"error": err or "Provider not connected.", "state": "not_connected"}), 401

    message = str(body.get("message") or "").strip()
    if not message:
        return jsonify({"error": "Prompt message cannot be empty."}), 400

    context_scope = str(body.get("context_scope") or "none").strip()
    attached_text = str(body.get("attached_context") or "").strip()
    model = str(body.get("model") or "").strip()

    system_prompt = (
        "You are an optional research writing & formatting assistant integrated into ResearchAI. "
        "Work strictly with the content explicitly shared by the user. Never invent empirical findings, "
        "statistics, or unverified citations."
    )
    if attached_text:
        user_prompt = (
            f"User request: {message}\n\n"
            f"Explicitly attached document context (scope: {context_scope}, {len(attached_text)} chars):\n"
            f'"""\n{attached_text[:30000]}\n"""'
        )
    else:
        user_prompt = message

    def generate():
        yield f"data: {json.dumps({'meta': {'provider_id': provider_id, 'context_scope': context_scope, 'attached_chars': len(attached_text)}})}\n\n"
        for chunk in adapter.stream_chat(cred_rec, model, system_prompt, user_prompt):
            yield chunk

    return Response(stream_with_context(generate()), mimetype="text/event-stream")


# ── Phase 3: Document Export Helpers & Routes ────────────────────────────────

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

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = _SafeDOMNode("root")
        self._stack = [self.root]
        self._skip_depth = 0

    def handle_starttag(self, tag, attrs):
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


def _emit_docx_inline_runs(paragraph, node: _SafeDOMNode, style_flags: dict | None = None):
    from docx.shared import Pt

    flags = dict(style_flags or {})
    if node.tag == "#text":
        txt = node.text
        if txt:
            run = paragraph.add_run(txt)
            if flags.get("bold"):
                run.bold = True
            if flags.get("italic"):
                run.italic = True
            if flags.get("underline"):
                run.underline = True
            if flags.get("strike"):
                run.font.strike = True
            if flags.get("code"):
                run.font.name = "Courier New"
                run.font.size = Pt(10)
        return

    if node.tag == "br":
        paragraph.add_run("\n")
        return

    if node.tag == "a":
        href = node.attrs.get("href", "").strip()
        if href.lower().startswith(("http://", "https://", "mailto:")):
            pass

    next_flags = dict(flags)
    if node.tag in ("strong", "b"):
        next_flags["bold"] = True
    elif node.tag in ("em", "i"):
        next_flags["italic"] = True
    elif node.tag == "u":
        next_flags["underline"] = True
    elif node.tag in ("s", "strike"):
        next_flags["strike"] = True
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
    cols.set(qn("w:num"), str(max(1, min(2, int(num_cols)))))
    # Twips: 1 mm ~= 56.6929 twips
    cols.set(qn("w:space"), str(int(round(gap_mm * 56.69))))


def _build_docx_bytes(title: str, fmt: str, html_body: str, options: dict, layout_config: dict | None = None) -> bytes:
    if not DOCX_OK:
        raise RuntimeError("python-docx is not installed on the server.")
    from docx import Document as DocxDocument
    from docx.shared import Inches, Mm, Pt, RGBColor
    from docx.enum.text import WD_ALIGN_PARAGRAPH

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
    doc = DocxDocument()

    # Apply page geometry, orientation, margins, font, spacing, and columns
    from docx.enum.section import WD_ORIENT
    section = doc.sections[0]
    width_mm = float(page_cfg.get("width_mm") or 210.0)
    height_mm = float(page_cfg.get("height_mm") or 297.0)
    orientation = str(page_cfg.get("orientation") or "portrait").strip().lower()
    if orientation == "landscape":
        if width_mm < height_mm:
            width_mm, height_mm = height_mm, width_mm
        section.orientation = WD_ORIENT.LANDSCAPE
    else:
        section.orientation = WD_ORIENT.PORTRAIT
    section.page_width = Mm(width_mm)
    section.page_height = Mm(height_mm)
    margins = page_cfg.get("margins_mm") or {}
    section.top_margin = Mm(float(margins.get("top") or 25.4))
    section.right_margin = Mm(float(margins.get("right") or 25.4))
    section.bottom_margin = Mm(float(margins.get("bottom") or 25.4))
    section.left_margin = Mm(float(margins.get("left") or 25.4))

    num_cols = int(col_cfg.get("columns") or 1)
    if num_cols > 1:
        _set_docx_columns(section, num_cols, float(col_cfg.get("column_gap_mm") or 4.2))

    normal_style = doc.styles["Normal"]
    docx_font = str(typo_cfg.get("docx_font") or "Georgia")
    body_size_pt = float(typo_cfg.get("body_size_pt") or 11.0)
    line_spacing = float(typo_cfg.get("line_spacing") or 1.5)
    para_spacing_pt = float(typo_cfg.get("paragraph_spacing_pt") or 6.0)
    normal_style.font.name = docx_font
    normal_style.font.size = Pt(body_size_pt)
    normal_style.paragraph_format.line_spacing = line_spacing
    normal_style.paragraph_format.space_after = Pt(para_spacing_pt)

    # Configure header / footer
    header_txt = str(hf_cfg.get("header_text") or "").strip() or f"{title} · {fmt}"
    footer_txt = str(hf_cfg.get("footer_text") or "").strip()
    if include_hdr_ftr:
        hdr_p = section.header.paragraphs[0]
        hdr_p.alignment = WD_ALIGN_PARAGRAPH.RIGHT
        hdr_run = hdr_p.add_run(header_txt)
        hdr_run.font.size = Pt(9)
        hdr_run.font.color.rgb = RGBColor(100, 116, 139)

    if include_hdr_ftr or include_page_nums:
        ftr_p = section.footer.paragraphs[0]
        pos = str(hf_cfg.get("page_number_position") or "center").lower()
        ftr_p.alignment = WD_ALIGN_PARAGRAPH.RIGHT if pos == "right" else WD_ALIGN_PARAGRAPH.CENTER
        if include_hdr_ftr and footer_txt:
            r1 = ftr_p.add_run(f"{footer_txt}  |  ")
            r1.font.size = Pt(9)
            r1.font.color.rgb = RGBColor(100, 116, 139)
        if include_page_nums:
            r_lbl = ftr_p.add_run("Page ")
            r_lbl.font.size = Pt(9)
            r_lbl.font.color.rgb = RGBColor(100, 116, 139)
            r_pg = ftr_p.add_run()
            r_pg.font.size = Pt(9)
            r_pg.font.color.rgb = RGBColor(100, 116, 139)
            _add_docx_page_number_field(r_pg)

    # Document Title (avoid duplicating only when body already starts with matching H1)
    first_nonempty = next((n for n in nodes if n.tag != "#text" or n.text.strip()), None)
    first_h1_text = _node_plain_text(first_nonempty).strip() if (first_nonempty and first_nonempty.tag == "h1") else ""
    if not (first_h1_text and title and first_h1_text.lower() == title.strip().lower()):
        title_p = doc.add_heading(title or "Untitled Research Paper", level=0)
        title_p.alignment = WD_ALIGN_PARAGRAPH.CENTER

    # Optional Table of Contents
    headings = _collect_headings(nodes)
    if include_toc and headings:
        doc.add_heading("Table of Contents", level=2)
        for lvl, htxt in headings:
            indent_prefix = "    " * max(0, lvl - 1)
            toc_p = doc.add_paragraph(f"{indent_prefix}• {htxt}")
            toc_p.paragraph_format.space_after = Pt(2)

    def render_block(node: _SafeDOMNode):
        tag = node.tag
        cls_tokens = set(node.attrs.get("class", "").split())
        if tag == "div" and "page-break" in cls_tokens:
            doc.add_page_break()
            return
        if tag == "#text":
            if node.text.strip():
                doc.add_paragraph(node.text.strip())
            return

        if tag in ("h1", "h2", "h3", "h4"):
            lvl = min(4, int(tag[1]))
            txt = _node_plain_text(node).strip()
            if txt:
                doc.add_heading(txt, level=lvl)
            return

        if tag == "hr":
            p = doc.add_paragraph("─" * 40)
            p.alignment = WD_ALIGN_PARAGRAPH.CENTER
            return

        if tag == "img":
            src = node.attrs.get("src", "")
            m = re.match(r'^data:image/(png|jpeg|jpg|gif|webp);base64,([A-Za-z0-9+/=\s]+)$', src)
            if m:
                try:
                    img_bytes = base64.b64decode(m.group(2), validate=True)
                    if len(img_bytes) <= 10 * 1024 * 1024:
                        max_img_in = 3.0 if num_cols == 2 else 5.5
                        doc.add_picture(io.BytesIO(img_bytes), width=Inches(max_img_in))
                except Exception:
                    doc.add_paragraph("[Embedded figure omitted]")
            return

        if tag in ("ul", "ol"):
            style_name = "List Bullet" if tag == "ul" else "List Number"
            for child in node.children:
                if child.tag == "li":
                    lp = doc.add_paragraph(style=style_name)
                    _emit_docx_inline_runs(lp, child)
            return

        if tag == "pre":
            code_txt = _node_plain_text(node).rstrip()
            if code_txt:
                cp = doc.add_paragraph()
                cp.paragraph_format.left_indent = Inches(0.3)
                run = cp.add_run(code_txt)
                run.font.name = "Courier New"
                run.font.size = Pt(9.5)
            return

        if tag == "blockquote":
            bp = doc.add_paragraph()
            bp.paragraph_format.left_indent = Inches(0.4)
            _emit_docx_inline_runs(bp, node, {"italic": True})
            return

        if tag == "table":
            rows = []
            def collect_rows(n: _SafeDOMNode):
                if n.tag == "tr":
                    cells = [c for c in n.children if c.tag in ("th", "td")]
                    if cells:
                        rows.append(cells)
                else:
                    for c in n.children:
                        collect_rows(c)
            collect_rows(node)
            if rows:
                num_cols_t = max(len(r) for r in rows)
                tbl = doc.add_table(rows=len(rows), cols=num_cols_t)
                tbl.style = "Table Grid"
                for r_idx, row_cells in enumerate(rows):
                    for c_idx, cell_node in enumerate(row_cells):
                        cell = tbl.cell(r_idx, c_idx)
                        cell_p = cell.paragraphs[0]
                        is_hdr = cell_node.tag == "th" or r_idx == 0
                        _emit_docx_inline_runs(cell_p, cell_node, {"bold": is_hdr})
            return

        if tag in ("p", "div"):
            has_nested_block = any(
                c.tag in ("p", "div", "table", "ul", "ol", "pre", "h1", "h2", "h3", "h4", "img")
                for c in node.children
            )
            if has_nested_block:
                inline_buf = []
                for c in node.children:
                    if c.tag in ("p", "div", "table", "ul", "ol", "pre", "h1", "h2", "h3", "h4", "img"):
                        if inline_buf:
                            p = doc.add_paragraph()
                            for ic in inline_buf:
                                _emit_docx_inline_runs(p, ic)
                            inline_buf = []
                        render_block(c)
                    else:
                        inline_buf.append(c)
                if inline_buf:
                    p = doc.add_paragraph()
                    for ic in inline_buf:
                        _emit_docx_inline_runs(p, ic)
            else:
                if _node_plain_text(node).strip():
                    p = doc.add_paragraph()
                    align = node.attrs.get("style", "")
                    if "text-align: center" in align or "text-align:center" in align:
                        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
                    elif "text-align: right" in align or "text-align:right" in align:
                        p.alignment = WD_ALIGN_PARAGRAPH.RIGHT
                    elif "text-align: justify" in align or "text-align:justify" in align:
                        p.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
                    _emit_docx_inline_runs(p, node)
            return

        for child in node.children:
            render_block(child)

    for top_node in nodes:
        render_block(top_node)

    bio = io.BytesIO()
    doc.save(bio)
    return bio.getvalue()


def _render_nodes_to_safe_html(nodes: list[_SafeDOMNode]) -> str:
    parts = []
    for n in nodes:
        cls_tokens = set(n.attrs.get("class", "").split())
        if n.tag == "#text":
            parts.append(html_mod.escape(n.text))
        elif n.tag == "br":
            parts.append("<br>")
        elif n.tag == "hr":
            parts.append("<hr>")
        elif n.tag == "div" and "page-break" in cls_tokens:
            parts.append('<div style="page-break-before:always;height:0;"></div>')
        elif n.tag == "mark" and "find-highlight" in cls_tokens:
            parts.append(_render_nodes_to_safe_html(n.children))
        elif n.tag == "img":
            src = n.attrs.get("src", "")
            if re.match(r'^data:image/(png|jpeg|jpg|gif|webp);base64,[A-Za-z0-9+/=\s]+$', src):
                parts.append(f'<img src="{src}" style="max-width:100%;" />')
        elif n.tag == "a":
            href = n.attrs.get("href", "").strip()
            inner = _render_nodes_to_safe_html(n.children)
            if href.lower().startswith(("http://", "https://", "mailto:", "#")):
                parts.append(f'<a href="{html_mod.escape(href)}">{inner}</a>')
            else:
                parts.append(inner)
        elif n.tag in ("h1", "h2", "h3", "h4", "p", "div", "ul", "ol", "li", "blockquote", "pre", "code", "strong", "b", "em", "i", "u", "s", "table", "thead", "tbody", "tr", "th", "td", "span", "mark", "sub", "sup"):
            inner = _render_nodes_to_safe_html(n.children)
            parts.append(f"<{n.tag}>{inner}</{n.tag}>")
        else:
            parts.append(_render_nodes_to_safe_html(n.children))
    return "".join(parts)


def _build_pdf_bytes(title: str, fmt: str, html_body: str, options: dict, layout_config: dict | None = None) -> bytes:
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

    headings = _collect_headings(nodes)
    toc_html = ""
    if include_toc and headings:
        items = "".join(
            f'<li style="margin-left:{(lvl - 1) * 14}px;">{html_mod.escape(htxt)}</li>'
            for lvl, htxt in headings
        )
        toc_html = f'<div class="toc"><h2>Table of Contents</h2><ul>{items}</ul></div><hr>'

    first_nonempty = next((n for n in nodes if n.tag != "#text" or n.text.strip()), None)
    title_block = "" if (first_nonempty and first_nonempty.tag == "h1") else f"<h1>{html_mod.escape(title or 'Untitled Research Paper')}</h1>"

    body_font = str(typo_cfg.get("font_family") or "Georgia, serif")
    body_pt = float(typo_cfg.get("body_size_pt") or 11.0)
    line_sp = float(typo_cfg.get("line_spacing") or 1.55)
    safe_body_html = _render_nodes_to_safe_html(nodes)

    full_html = f"""<!DOCTYPE html>
<html><head><style>
  body {{ font-family: {body_font}; font-size: {body_pt}pt; line-height: {line_sp}; color: #1F2937; }}
  h1 {{ font-size: 18pt; text-align: center; margin: 0 0 8pt; color: #0F172A; }}
  h2 {{ font-size: 12.5pt; margin: 12pt 0 5pt; color: #1D4ED8; border-bottom: 1px solid #E2E8F0; padding-bottom: 2pt; }}
  h3 {{ font-size: 11pt; margin: 9pt 0 4pt; color: #1E293B; }}
  p {{ margin: 0 0 7pt; }}
  ul, ol {{ margin: 0 0 8pt 16pt; }}
  table {{ width: 100%; border-collapse: collapse; margin: 8pt 0; font-size: 9pt; }}
  th, td {{ border: 1px solid #CBD5E1; padding: 4pt 6pt; text-align: left; }}
  th {{ background-color: #F1F5F9; font-weight: bold; }}
  pre {{ background-color: #F8FAFC; border: 1px solid #E2E8F0; padding: 6pt; font-family: monospace; font-size: 8.5pt; }}
  blockquote {{ border-left: 3px solid #2563EB; padding-left: 8pt; color: #475569; font-style: italic; }}
  .toc {{ background-color: #F8FAFC; padding: 8pt 10pt; border: 1px solid #E2E8F0; margin-bottom: 10pt; }}
</style></head>
<body>
  {title_block}
  {toc_html}
  {safe_body_html}
</body></html>"""

    mm_to_pt = 72.0 / 25.4
    raw_w = float(page_cfg.get("width_mm") or 210.0)
    raw_h = float(page_cfg.get("height_mm") or 297.0)
    orientation = str(page_cfg.get("orientation") or "portrait").strip().lower()
    if orientation == "landscape" and raw_w < raw_h:
        raw_w, raw_h = raw_h, raw_w
    pw = raw_w * mm_to_pt
    ph = raw_h * mm_to_pt
    margins = page_cfg.get("margins_mm") or {}
    m_top = max(44.0 if include_hdr_ftr else 36.0, float(margins.get("top") or 20.0) * mm_to_pt)
    m_bottom = max(44.0 if (include_hdr_ftr or include_page_nums) else 36.0, float(margins.get("bottom") or 20.0) * mm_to_pt)
    m_left = float(margins.get("left") or 20.0) * mm_to_pt
    m_right = float(margins.get("right") or 20.0) * mm_to_pt

    num_cols = int(col_cfg.get("columns") or 1)
    gap_pt = float(col_cfg.get("column_gap_mm") or 4.2) * mm_to_pt

    if num_cols == 2:
        col_w = (pw - m_left - m_right - gap_pt) / 2.0
        col_rects = [
            fitz.Rect(m_left, m_top, m_left + col_w, ph - m_bottom),
            fitz.Rect(m_left + col_w + gap_pt, m_top, pw - m_right, ph - m_bottom),
        ]
    else:
        col_rects = [fitz.Rect(m_left, m_top, pw - m_right, ph - m_bottom)]

    bio = io.BytesIO()
    story = fitz.Story(full_html)
    writer = fitz.DocumentWriter(bio)
    mediabox = fitz.Rect(0, 0, pw, ph)

    more = True
    while more:
        dev = writer.begin_page(mediabox)
        for rect in col_rects:
            more, _ = story.place(rect)
            story.draw(dev, None)
            if not more:
                break
        writer.end_page()
    writer.close()

    header_txt = str(hf_cfg.get("header_text") or "").strip() or f"{title[:70]}  ({fmt})"
    footer_txt = str(hf_cfg.get("footer_text") or "").strip()
    if include_hdr_ftr or include_page_nums:
        pdf_doc = fitz.open(stream=bio.getvalue(), filetype="pdf")
        total_pages = len(pdf_doc)
        for i, page in enumerate(pdf_doc, start=1):
            if include_hdr_ftr:
                page.insert_text(
                    fitz.Point(m_left, 28),
                    header_txt[:80],
                    fontsize=8.5,
                    color=(0.39, 0.45, 0.55),
                )
            footer_parts = []
            if include_hdr_ftr and footer_txt:
                footer_parts.append(footer_txt)
            if include_page_nums:
                footer_parts.append(f"Page {i} of {total_pages}")
            if footer_parts:
                page.insert_text(
                    fitz.Point(m_left, ph - 20),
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
                res = extract_text_from_file(fh.read(), f"{sample_id}_sample.{fmt}")
            sources_for_blocks.append({
                "filename": f"{sample_id}_sample.{fmt}",
                "text": res.get("text", ""),
                "pages_list": res.get("pages_list"),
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
    sid, token = SESSIONS.create({
        "text": merged_text,
        "files": [s["name"] for s in sources_meta],
        "sources": sources_for_blocks,
        "blocks": blocks,
    })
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


def _build_rtf_bytes(title: str, html_body: str) -> bytes:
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
                # RTF unicode escape \uN?
                signed = code if code < 32768 else code - 65536
                out.append(f"\\u{signed}?")
        return "".join(out)

    parts = [
        r"{\rtf1\ansi\deff0{\fonttbl{\f0 Georgia;}{\f1 Courier New;}}",
        r"{\colortbl;\red15\green23\blue42;\red37\green99\blue235;}",
        f"\\pard\\qc\\b\\fs34 {rtf_esc(title or 'Untitled Document')}\\b0\\par\\pard\\fs22\\sa120 ",
    ]

    def walk(node: _SafeDOMNode):
        if node.tag in ("script", "style", "button"):
            return
        if "ui-only" in node.attrs.get("class", "") or "page-break-label" in node.attrs.get("class", ""):
            return
        if "page-break" in node.attrs.get("class", ""):
            parts.append("\\page ")
            return
        if node.tag in ("h1", "h2", "h3", "h4"):
            sz = {"h1": 32, "h2": 28, "h3": 24, "h4": 22}[node.tag]
            txt = _node_plain_text(node).strip()
            if txt:
                parts.append(f"\\pard\\sb160\\sa80\\b\\fs{sz} {rtf_esc(txt)}\\b0\\fs22\\par ")
            return
        if node.tag in ("ul", "ol"):
            for i, li in enumerate([c for c in node.children if c.tag == "li"], start=1):
                prefix = f"{i}. " if node.tag == "ol" else "\\bullet  "
                parts.append(f"\\pard\\li360\\sa60 {prefix}{rtf_esc(_node_plain_text(li).strip())}\\par ")
            return
        if node.tag == "table":
            for r in node.children:
                if r.tag == "tr":
                    cells = [_node_plain_text(c).strip() for c in r.children if c.tag in ("th", "td")]
                    if cells:
                        parts.append(f"\\pard\\sa60 {rtf_esc(' | '.join(cells))}\\par ")
            return
        if node.tag in ("p", "div", "blockquote", "pre"):
            txt = _node_plain_text(node).strip()
            if txt:
                pre_style = "\\f1\\fs19 " if node.tag == "pre" else "\\f0\\fs22 "
                parts.append(f"\\pard\\sa120 {pre_style}{rtf_esc(txt)}\\f0\\fs22\\par ")
            return
        for c in node.children:
            walk(c)

    for top in parser.root.children:
        walk(top)
    parts.append("}")
    return "".join(parts).encode("ascii", errors="ignore")


@app.route("/api/export/rtf", methods=["POST"])
def export_rtf():
    """Generate a portable Rich Text Format (.rtf) document."""
    body = request.get_json(force=True) or {}
    title = str(body.get("title", "Research Paper")).strip() or "Research Paper"
    html_body = str(body.get("html", ""))
    rtf_bytes = _build_rtf_bytes(title, html_body)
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
    body = request.get_json(force=True) or {}
    title = str(body.get("title", "Research Paper")).strip() or "Research Paper"
    fmt = str(body.get("format", "IEEE")).upper()
    html_body = str(body.get("html", ""))
    options = body.get("options") if isinstance(body.get("options"), dict) else {}
    layout_config = body.get("layout_config") if isinstance(body.get("layout_config"), dict) else None

    try:
        docx_bytes = _build_docx_bytes(title, fmt, html_body, options, layout_config=layout_config)
        safe_name = sanitize_upload_filename(f"{title}.docx")
        if not safe_name.endswith(".docx"):
            safe_name += ".docx"
        return send_file(
            io.BytesIO(docx_bytes),
            mimetype="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            as_attachment=True,
            download_name=safe_name,
        )
    except Exception as e:
        print(f"[export-docx] Error: {type(e).__name__}: {e}")
        return jsonify({"error": f"DOCX export failed: {e}"}), 500


@app.route("/api/export/pdf", methods=["POST"])
def export_pdf():
    """Generate a valid A4/Letter PDF document from editor HTML using PyMuPDF."""
    body = request.get_json(force=True) or {}
    title = str(body.get("title", "Research Paper")).strip() or "Research Paper"
    fmt = str(body.get("format", "IEEE")).upper()
    html_body = str(body.get("html", ""))
    options = body.get("options") if isinstance(body.get("options"), dict) else {}
    layout_config = body.get("layout_config") if isinstance(body.get("layout_config"), dict) else None

    try:
        pdf_bytes = _build_pdf_bytes(title, fmt, html_body, options, layout_config=layout_config)
        safe_name = sanitize_upload_filename(f"{title}.pdf")
        if not safe_name.endswith(".pdf"):
            safe_name += ".pdf"
        return send_file(
            io.BytesIO(pdf_bytes),
            mimetype="application/pdf",
            as_attachment=True,
            download_name=safe_name,
        )
    except Exception as e:
        print(f"[export-pdf] Error: {type(e).__name__}: {e}")
        return jsonify({"error": f"PDF export failed: {e}"}), 500


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding='utf-8')
    except AttributeError:
        pass

    port = int(os.environ.get("PORT", 5050))
    host = os.environ.get("HOST", "127.0.0.1")
    debug = os.environ.get("FLASK_DEBUG", "false").lower() in ("1", "true", "yes")

    if GEMINI_API_KEY and ENV_LOADED:
        key_status = "✓ Loaded from .env file"
    elif GEMINI_API_KEY:
        key_status = "✓ Loaded from environment variable (.env file not found)"
    else:
        key_status = "✗ NOT CONFIGURED"

    print("=" * 60)
    print("  AI Research Workspace — Backend Server")
    print("=" * 60)
    print(f"  AI Model     : Google Gemini ({ACTIVE_MODEL})")
    print(f"  API Key      : {key_status}")
    print(f"  Host / Port  : {host}:{port} (debug={debug})")
    print(f"  Max Upload   : {MAX_UPLOAD_MB} MB (max {MAX_UPLOAD_FILES} files)")
    print(f"  PDF Support  : {'✓' if PDF_OK else '✗ PyMuPDF not installed'}")
    print(f"  DOCX Support : {'✓' if DOCX_OK else '✗ python-docx not installed'}")
    print(f"  Listening on : http://{host}:{port}")
    print("=" * 60)
    app.run(host=host, port=port, debug=debug, threaded=True)
