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

ALLOWED_EXTENSIONS = {"pdf", "docx", "txt", "md", "rtf", "csv"}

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

    if ext == "pdf":
        if not PDF_OK:
            raise UploadValidationError("PyMuPDF (fitz) is not installed on server for PDF parsing.", status_code=503)
        try:
            doc = fitz.open(stream=content_bytes, filetype="pdf")
            pages = len(doc)
            extracted_pages = [page.get_text() for page in doc]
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
        pages = max(1, len(text.splitlines()) // 40)

    if not text.strip():
        raise UploadValidationError(f"No readable text could be extracted from '{filename}'.", status_code=400)

    word_count = len(re.findall(r'\w+', text))

    return {
        "filename": filename,
        "text": text,
        "type": ext,
        "pages": pages,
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


@app.route("/showcase-video", methods=["GET"])
@app.route("/watermark-removed-i_have_given_you_the_vedio_ju.mp4", methods=["GET"])
def showcase_video():
    target = "watermark-removed-i_have_given_you_the_vedio_ju.mp4"
    if not os.path.exists(os.path.join(BASE_DIR, target)):
        return jsonify({"error": "Showcase video not available"}), 404
    return send_from_directory(BASE_DIR, target, mimetype="video/mp4")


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

    session_id, session_token = SESSIONS.create({
        "text": full_text,
        "files": results,
        "total_words": total_words,
        "original_chars": original_chars,
        "truncated": session_truncated,
    })

    resp = jsonify({
        "session_id": session_id,
        "session_token": session_token,
        "files": results,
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
    """Retrieve stored merged document text for an authenticated session."""
    token = request.headers.get("X-Session-Token") or request.cookies.get("researchai_session_token")
    session, err = SESSIONS.get(session_id, token)
    if err:
        status = 403 if "Unauthorized" in err else 404
        return jsonify({"error": err}), status
    return jsonify({
        "session_id": session_id,
        "files": session.get("files", []),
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


@app.route("/api/generate", methods=["POST"])
def generate():
    """Stream an AI-generated research paper grounded strictly in provided sources."""
    body = request.get_json(force=True) or {}
    text, _, err_resp = resolve_session_text(body, ("text",))
    if err_resp:
        return err_resp
    fmt = body.get("format", "IEEE").upper()
    structured = body.get("structured", {}) or {}
    if not text and not structured:
        return jsonify({"error": "No source notes or structured data provided"}), 400

    prompt_text, context_meta = prepare_prompt_text(text)
    truncation_note = (
        f"\nNOTE: Source material exceeded prompt limit; {context_meta['used_chars']} of {context_meta['original_chars']} chars included.\n"
        if context_meta["truncated"]
        else ""
    )

    format_instructions = {
        "IEEE": "IEEE Transactions format with numbered sections",
        "APA": "APA 7th edition format",
        "MLA": "MLA 9th edition format",
        "NATURE": "Nature journal format with brief, precise language",
        "ACM": "ACM digital library format",
        "CHICAGO": "Chicago style"
    }
    fmt_guide = format_instructions.get(fmt, format_instructions["IEEE"])

    prompt = f"""You are an expert scientific writer. Draft a structured academic paper in {fmt_guide} based STRICTLY on the provided research notes and structured fields.

CRITICAL ANTI-FABRICATION RULES:
- Use ONLY facts, experiments, datasets, metrics, parameters, findings, and references explicitly present in the provided notes.
- NEVER fabricate citations, author names, DOIs, years, experimental numbers, tables, or statistical results.
- Whenever required evidence, literature citations, dataset details, or results are missing from the notes, insert a clear placeholder such as `[MISSING: Citation needed]` or `[MISSING: <specific information not provided in source notes>]`.
- In the References section, include ONLY references explicitly found in the source notes; if none exist, write `[MISSING: No bibliographic references provided in source notes]` and list recommended search topics instead of inventing papers.
- Include a short `## Missing Information & Verification Gaps` section at the end summarizing all gaps detected.{truncation_note}

Structured research data:
- Hypothesis: {structured.get('hypothesis', 'Not specified')}
- Methodology: {structured.get('procedure', 'Not specified')}
- Parameters: {structured.get('parameters', 'Not specified')}
- Results: {structured.get('results', 'Not specified')}
- Conclusion: {structured.get('conclusion', 'Not specified')}
- Keywords: {structured.get('keywords', 'Not specified')}

Source notes:
\"\"\"
{prompt_text}
\"\"\"

Write using Markdown headings (`#` for Title, `##` for major sections: Abstract, Keywords, 1. Introduction, 2. Literature Review, 3. Methodology, 4. Results, 5. Discussion, 6. Conclusion, References, Missing Information & Verification Gaps). Use formal academic language without inventing data."""

    return sse_response(prompt, max_tokens=8192, context_meta=context_meta)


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


@app.route("/api/generate-section", methods=["POST"])
def generate_section():
    """Generate a specific missing section based strictly on document context."""
    body = request.get_json(force=True) or {}
    section = body.get("section", "").strip()
    if not section:
        return jsonify({"error": "No section specified"}), 400
    context, _, err_resp = resolve_session_text(body, ("context", "text"))
    if err_resp:
        return err_resp
    fmt = body.get("format", "IEEE")

    prompt_ctx, ctx_meta = prepare_prompt_text(context)

    section_guides = {
        "abstract": "Write a concise ~200-word abstract summarizing only the research problem, methodology, key results, and conclusions present in the context.",
        "introduction": "Write a comprehensive Introduction covering background, problem motivation, research gap, contributions, and paper organization based on the context.",
        "literature_review": "Write a Literature Review structure based strictly on works mentioned in the context. For missing prior-work citations, insert `[MISSING: Literature citation needed for ...]` instead of fabricating references.",
        "methodology": "Write a detailed Methodology section describing only the research design, data collection, analysis methods, tools, and validation approach present in the context; mark missing details as `[MISSING: ...]`.",
        "results": "Write a Results section presenting only the quantitative findings, comparisons, and metrics found in the context; mark absent metrics as `[MISSING: ...]`.",
        "discussion": "Write a Discussion section interpreting the observed results, implications, and limitations grounded in the context.",
        "conclusion": "Write a Conclusion section summarizing verified contributions, key findings, limitations, and future research directions.",
        "future_scope": "Write a Future Scope section proposing 5-7 specific, actionable research directions extending this work.",
        "references": "Extract and format ONLY the references/citations actually present in the context in proper format. If none are present, state `[MISSING: No references found in source notes]` and list recommended search queries instead of inventing references."
    }

    guide = section_guides.get(section.lower().replace(" ", "_"), f"Write a complete {section} section for a research paper grounded strictly in the provided context.")

    prompt = f"""{guide}

STRICT ANTI-FABRICATION RULE:
- Do NOT invent citations, author names, years, experimental values, or dataset statistics.
- Mark any missing information with `[MISSING: <what is needed>]`.

Format: {fmt}

Research context:
\"\"\"
{prompt_ctx}
\"\"\"

Write only the section content in Markdown, starting directly with a `## <Section Name>` heading. Use formal academic language."""

    return sse_response(prompt, max_tokens=4096, context_meta=ctx_meta)


@app.route("/api/templates", methods=["GET"])
def get_templates():
    """Return available journal/paper templates."""
    templates = [
        {
            "id": "ieee-paper",
            "name": "IEEE Conference Paper",
            "description": "Standard IEEE Transactions format with double-column layout guidelines",
            "format": "IEEE",
            "sections": ["Abstract", "Introduction", "Related Work", "Methodology", "Results", "Conclusion", "References"],
            "icon": "📄"
        },
        {
            "id": "apa-research",
            "name": "APA Research Paper",
            "description": "APA 7th edition format for social sciences and psychology",
            "format": "APA",
            "sections": ["Abstract", "Introduction", "Literature Review", "Method", "Results", "Discussion", "References"],
            "icon": "📋"
        },
        {
            "id": "nature-article",
            "name": "Nature Journal Article",
            "description": "Concise, high-impact format for Nature family journals",
            "format": "Nature",
            "sections": ["Abstract", "Introduction", "Results", "Discussion", "Methods", "References"],
            "icon": "🌿"
        },
        {
            "id": "phd-thesis",
            "name": "PhD Thesis / Dissertation",
            "description": "Comprehensive thesis structure for doctoral research",
            "format": "Thesis",
            "sections": ["Abstract", "Acknowledgements", "Introduction", "Literature Review", "Research Gap", "Methodology", "Results", "Discussion", "Conclusion", "Bibliography", "Appendix"],
            "icon": "🎓"
        },
        {
            "id": "systematic-review",
            "name": "Systematic Literature Review",
            "description": "PRISMA-compliant systematic review structure",
            "format": "Review",
            "sections": ["Abstract", "Introduction", "Search Strategy", "Inclusion Criteria", "Results", "Quality Assessment", "Discussion", "Conclusion"],
            "icon": "🔍"
        },
        {
            "id": "acm-paper",
            "name": "ACM Conference Paper",
            "description": "ACM SIG format for computing conferences",
            "format": "ACM",
            "sections": ["Abstract", "CCS Concepts", "Introduction", "Related Work", "Design", "Implementation", "Evaluation", "Conclusion"],
            "icon": "💻"
        }
    ]
    return jsonify({"templates": templates})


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
    SKIP_TAGS = {"script", "style", "iframe", "object", "embed", "svg"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = _SafeDOMNode("root")
        self._stack = [self.root]
        self._skip_depth = 0

    def handle_starttag(self, tag, attrs):
        t = tag.lower()
        if self._skip_depth > 0:
            if t not in self.VOID_TAGS:
                self._skip_depth += 1
            return
        if t in self.SKIP_TAGS:
            if t not in self.VOID_TAGS:
                self._skip_depth = 1
            return
        attr_map = {k.lower(): (v or "") for k, v in attrs}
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


def _build_docx_bytes(title: str, fmt: str, html_body: str, options: dict) -> bytes:
    if not DOCX_OK:
        raise RuntimeError("python-docx is not installed on the server.")
    from docx import Document as DocxDocument
    from docx.shared import Inches, Pt, RGBColor
    from docx.enum.text import WD_ALIGN_PARAGRAPH

    include_toc = bool(options.get("include_toc", True))
    include_refs = bool(options.get("include_refs", True))
    include_page_nums = bool(options.get("include_page_nums", True))
    include_hdr_ftr = bool(options.get("include_header_footer", True))

    parser = _SimpleHTMLTreeParser()
    parser.feed(html_body or "")
    parser.close()

    nodes = _filter_reference_nodes(parser.root.children, include_refs=include_refs)
    doc = DocxDocument()

    # Configure header / footer
    section = doc.sections[0]
    if include_hdr_ftr:
        hdr_p = section.header.paragraphs[0]
        hdr_p.alignment = WD_ALIGN_PARAGRAPH.RIGHT
        hdr_run = hdr_p.add_run(f"{title} · {fmt}")
        hdr_run.font.size = Pt(9)
        hdr_run.font.color.rgb = RGBColor(100, 116, 139)

    if include_hdr_ftr or include_page_nums:
        ftr_p = section.footer.paragraphs[0]
        ftr_p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        if include_hdr_ftr:
            r1 = ftr_p.add_run("ResearchAI  |  ")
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

    # Document Title & Format subtitle
    title_p = doc.add_heading(title or "Untitled Research Paper", level=0)
    title_p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    sub_p = doc.add_paragraph()
    sub_p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    sub_run = sub_p.add_run(f"Format: {fmt}  ·  Generated {datetime.now().strftime('%Y-%m-%d')}")
    sub_run.italic = True
    sub_run.font.size = Pt(10)
    sub_run.font.color.rgb = RGBColor(100, 116, 139)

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
                        doc.add_picture(io.BytesIO(img_bytes), width=Inches(5.5))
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
                num_cols = max(len(r) for r in rows)
                tbl = doc.add_table(rows=len(rows), cols=num_cols)
                tbl.style = "Table Grid"
                for r_idx, row_cells in enumerate(rows):
                    for c_idx, cell_node in enumerate(row_cells):
                        cell = tbl.cell(r_idx, c_idx)
                        cell_p = cell.paragraphs[0]
                        is_hdr = cell_node.tag == "th" or r_idx == 0
                        _emit_docx_inline_runs(cell_p, cell_node, {"bold": is_hdr})
            return

        if tag in ("p", "div"):
            # Handle embedded images or nested block children inside div/p
            has_nested_block = any(c.tag in ("p", "div", "table", "ul", "ol", "pre", "h1", "h2", "h3", "h4", "img") for c in node.children)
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
        if n.tag == "#text":
            parts.append(html_mod.escape(n.text))
        elif n.tag == "br":
            parts.append("<br>")
        elif n.tag == "hr":
            parts.append("<hr>")
        elif n.tag == "img":
            src = n.attrs.get("src", "")
            if re.match(r'^data:image/(png|jpeg|jpg|gif|webp);base64,[A-Za-z0-9+/=\s]+$', src):
                parts.append(f'<img src="{src}" style="max-width:100%;" />')
        elif n.tag in ("h1", "h2", "h3", "h4", "p", "div", "ul", "ol", "li", "blockquote", "pre", "code", "strong", "b", "em", "i", "u", "s", "table", "thead", "tbody", "tr", "th", "td", "span", "mark", "sub", "sup"):
            inner = _render_nodes_to_safe_html(n.children)
            parts.append(f"<{n.tag}>{inner}</{n.tag}>")
        else:
            parts.append(_render_nodes_to_safe_html(n.children))
    return "".join(parts)


def _build_pdf_bytes(title: str, fmt: str, html_body: str, options: dict) -> bytes:
    if not PDF_OK:
        raise RuntimeError("PyMuPDF (fitz) is not installed on the server.")

    include_toc = bool(options.get("include_toc", True))
    include_refs = bool(options.get("include_refs", True))
    include_page_nums = bool(options.get("include_page_nums", True))
    include_hdr_ftr = bool(options.get("include_header_footer", True))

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

    safe_body_html = _render_nodes_to_safe_html(nodes)
    full_html = f"""<!DOCTYPE html>
<html><head><style>
  body {{ font-family: Georgia, serif; font-size: 11pt; line-height: 1.65; color: #1F2937; }}
  h1 {{ font-size: 18pt; text-align: center; margin: 0 0 6pt; color: #0F172A; }}
  .subtitle {{ text-align: center; font-size: 9.5pt; color: #64748B; font-style: italic; margin-bottom: 14pt; }}
  h2 {{ font-size: 13pt; margin: 14pt 0 6pt; color: #1D4ED8; border-bottom: 1px solid #E2E8F0; padding-bottom: 3pt; }}
  h3 {{ font-size: 11.5pt; margin: 10pt 0 4pt; color: #1E293B; }}
  p {{ margin: 0 0 8pt; }}
  ul, ol {{ margin: 0 0 8pt 18pt; }}
  table {{ width: 100%; border-collapse: collapse; margin: 10pt 0; font-size: 9.5pt; }}
  th, td {{ border: 1px solid #CBD5E1; padding: 5pt 7pt; text-align: left; }}
  th {{ background-color: #F1F5F9; font-weight: bold; }}
  pre {{ background-color: #F8FAFC; border: 1px solid #E2E8F0; padding: 8pt; font-family: monospace; font-size: 9pt; }}
  blockquote {{ border-left: 3px solid #2563EB; padding-left: 10pt; color: #475569; font-style: italic; }}
  .toc {{ background-color: #F8FAFC; padding: 8pt 12pt; border: 1px solid #E2E8F0; margin-bottom: 12pt; }}
</style></head>
<body>
  <h1>{html_mod.escape(title or 'Untitled Research Paper')}</h1>
  <div class="subtitle">Format: {html_mod.escape(fmt)} &middot; {datetime.now().strftime('%Y-%m-%d')}</div>
  {toc_html}
  {safe_body_html}
</body></html>"""

    bio = io.BytesIO()
    story = fitz.Story(full_html)
    writer = fitz.DocumentWriter(bio)
    mediabox = fitz.Rect(0, 0, 595, 842)  # A4
    top_margin = 54 if include_hdr_ftr else 40
    bottom_margin = 54 if (include_hdr_ftr or include_page_nums) else 40
    content_rect = fitz.Rect(46, top_margin, 549, 842 - bottom_margin)

    more = True
    while more:
        dev = writer.begin_page(mediabox)
        more, _ = story.place(content_rect)
        story.draw(dev, None)
        writer.end_page()
    writer.close()

    if include_hdr_ftr or include_page_nums:
        pdf_doc = fitz.open(stream=bio.getvalue(), filetype="pdf")
        total_pages = len(pdf_doc)
        for i, page in enumerate(pdf_doc, start=1):
            if include_hdr_ftr:
                page.insert_text(
                    fitz.Point(46, 32),
                    f"{title[:70]}  ({fmt})",
                    fontsize=8.5,
                    color=(0.39, 0.45, 0.55),
                )
            footer_parts = []
            if include_hdr_ftr:
                footer_parts.append("ResearchAI")
            if include_page_nums:
                footer_parts.append(f"Page {i} of {total_pages}")
            if footer_parts:
                page.insert_text(
                    fitz.Point(46, 822),
                    "  |  ".join(footer_parts),
                    fontsize=8.5,
                    color=(0.39, 0.45, 0.55),
                )
        out_bio = io.BytesIO()
        pdf_doc.save(out_bio)
        pdf_doc.close()
        return out_bio.getvalue()

    return bio.getvalue()


@app.route("/api/export/docx", methods=["POST"])
def export_docx():
    """Generate a genuine OOXML .docx document from editor HTML."""
    body = request.get_json(force=True) or {}
    title = str(body.get("title", "Research Paper")).strip() or "Research Paper"
    fmt = str(body.get("format", "IEEE")).upper()
    html_body = str(body.get("html", ""))
    options = body.get("options") if isinstance(body.get("options"), dict) else {}

    try:
        docx_bytes = _build_docx_bytes(title, fmt, html_body, options)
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
    """Generate a valid A4 PDF document from editor HTML using PyMuPDF."""
    body = request.get_json(force=True) or {}
    title = str(body.get("title", "Research Paper")).strip() or "Research Paper"
    fmt = str(body.get("format", "IEEE")).upper()
    html_body = str(body.get("html", ""))
    options = body.get("options") if isinstance(body.get("options"), dict) else {}

    try:
        pdf_bytes = _build_pdf_bytes(title, fmt, html_body, options)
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
