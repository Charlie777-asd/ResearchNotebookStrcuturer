"""
ai_dock.py — Modular, Policy-Compliant Optional AI Dock Architecture.

Completely isolated from the native research structuring engine.
Enforces strict provider eligibility, honest connection states, zero fallback
to application-owned `.env` API credits, zero credential persistence on disk,
and explicit user consent for transmitted document context.
"""

from __future__ import annotations

import json
import os
import secrets
import threading
import time
from collections import OrderedDict

import requests


DOCK_TOKEN_TTL_SECONDS = 3600
MAX_DOCK_SESSIONS = 100


class _DockCredentialStore:
    """In-memory bounded ephemeral token store for user-owned AI Dock sessions."""

    def __init__(self, max_items: int = MAX_DOCK_SESSIONS, ttl_seconds: int = DOCK_TOKEN_TTL_SECONDS):
        self._lock = threading.Lock()
        self._data: OrderedDict[str, dict] = OrderedDict()
        self._max_items = max_items
        self._ttl = ttl_seconds

    def _prune(self, now: float) -> None:
        expired = [k for k, v in self._data.items() if v["expires_at"] <= now]
        for k in expired:
            del self._data[k]

    def create(self, provider_id: str, credential: str, models: list[str], account_label: str) -> str:
        token = secrets.token_urlsafe(32)
        now = time.time()
        with self._lock:
            self._prune(now)
            while len(self._data) >= self._max_items:
                self._data.popitem(last=False)
            self._data[token] = {
                "provider_id": provider_id,
                "credential": credential,
                "models": models,
                "account_label": account_label,
                "expires_at": now + self._ttl,
            }
        return token

    def get(self, token: str, provider_id: str) -> tuple[dict | None, str | None]:
        if not token:
            return None, "Not connected. Connect an eligible user-owned account first."
        now = time.time()
        with self._lock:
            self._prune(now)
            item = self._data.get(token)
            if not item:
                return None, "Authentication expired or disconnected. Please reconnect."
            if item["provider_id"] != provider_id:
                return None, "Token does not match selected provider."
            item["expires_at"] = now + self._ttl
            self._data.move_to_end(token)
            return dict(item), None

    def delete(self, token: str) -> bool:
        if not token:
            return False
        with self._lock:
            return self._data.pop(token, None) is not None


DOCK_STORE = _DockCredentialStore()


class BaseProviderAdapter:
    """Modular adapter contract for optional external AI Dock providers."""

    provider_id: str = ""
    display_name: str = ""
    auth_mode: str = "oauth"
    docs_url: str = ""

    def status_info(self, dock_token: str = "") -> dict:
        raise NotImplementedError

    def connect(self, payload: dict) -> tuple[dict, int]:
        raise NotImplementedError

    def stream_chat(self, cred_record: dict, model: str, system_prompt: str, user_prompt: str):
        raise NotImplementedError


class ChatGPTProviderAdapter(BaseProviderAdapter):
    """
    OpenAI 'Sign in with ChatGPT' (OAuth 2.0 + PKCE) adapter.

    Eligibility note: Official subscription allowance usage (chatgpt.tokens.use.direct)
    requires an official OpenAI OAuth client_id (`oaiapp_...`) registered via
    developers.openai.com with approved redirect URIs. Without official client registration,
    status accurately reports `integration_pending_approval`.
    """

    provider_id = "chatgpt"
    display_name = "ChatGPT (Sign in with ChatGPT)"
    auth_mode = "oauth_pkce"
    docs_url = "https://developers.openai.com/"

    def status_info(self, dock_token: str = "") -> dict:
        client_id = (os.getenv("OPENAI_OAUTH_CLIENT_ID") or "").strip()
        if not client_id:
            return {
                "id": self.provider_id,
                "name": self.display_name,
                "auth_mode": self.auth_mode,
                "state": "integration_pending_approval",
                "state_label": "Integration Pending Approval",
                "eligible": False,
                "models": [],
                "docs_url": self.docs_url,
                "policy_note": (
                    "Requires an official OpenAI OAuth client ID (oaiapp_...) and partner/open-source "
                    "plan-usage approval from developers.openai.com. Consumer web sessions/cookies are never scraped."
                ),
            }
        # Client ID configured, but interactive OAuth callback handler is not active in local single-user mode
        return {
            "id": self.provider_id,
            "name": self.display_name,
            "auth_mode": self.auth_mode,
            "state": "integration_pending_approval",
            "state_label": "OAuth Callback Approval Required",
            "eligible": False,
            "models": [],
            "docs_url": self.docs_url,
            "policy_note": "OAuth PKCE redirect registration and token verifier must be finalized for deployment host.",
        }

    def connect(self, payload: dict) -> tuple[dict, int]:
        info = self.status_info()
        return {
            "error": info["policy_note"],
            "state": info["state"],
            "docs_url": self.docs_url,
        }, 501

    def stream_chat(self, cred_record: dict, model: str, system_prompt: str, user_prompt: str):
        yield json.dumps({"error": "ChatGPT OAuth integration is pending official client approval."})


class GeminiOAuthAdapter(BaseProviderAdapter):
    """
    Google Consumer Subscription OAuth probe (strictly disabled by Google policy).
    """

    provider_id = "gemini_oauth"
    display_name = "Gemini (Google Consumer Subscription OAuth)"
    auth_mode = "oauth_consumer"
    docs_url = "https://ai.google.dev/gemini-api/docs/billing"

    def status_info(self, dock_token: str = "") -> dict:
        return {
            "id": self.provider_id,
            "name": self.display_name,
            "auth_mode": self.auth_mode,
            "state": "provider_unavailable",
            "state_label": "Provider Unavailable (Unsupported by Google Policy)",
            "eligible": False,
            "models": [],
            "docs_url": self.docs_url,
            "policy_note": (
                "Google prohibits third-party apps from drawing on consumer Google AI Pro/Ultra subscription "
                "quotas via OAuth. Use your own Google AI Studio API key (BYOK) instead."
            ),
        }

    def connect(self, payload: dict) -> tuple[dict, int]:
        info = self.status_info()
        return {
            "error": info["policy_note"],
            "state": info["state"],
            "docs_url": self.docs_url,
        }, 403

    def stream_chat(self, cred_record: dict, model: str, system_prompt: str, user_prompt: str):
        yield json.dumps({"error": self.status_info()["policy_note"]})


class GeminiBYOKAdapter(BaseProviderAdapter):
    """
    Google Gemini — Bring Your Own Key (User-Authorized Google AI Studio Quota).

    Strictly uses ONLY the key explicitly submitted by the user during this session.
    Never falls back to server-side `.env` GEMINI_API_KEY credits.
    """

    provider_id = "gemini_byok"
    display_name = "Google Gemini (Your Own AI Studio Key)"
    auth_mode = "user_api_key"
    docs_url = "https://ai.google.dev/gemini-api/docs/api-key"

    def status_info(self, dock_token: str = "") -> dict:
        rec, _ = DOCK_STORE.get(dock_token, self.provider_id)
        if rec:
            return {
                "id": self.provider_id,
                "name": self.display_name,
                "auth_mode": self.auth_mode,
                "state": "connected",
                "state_label": f"Connected ({rec['account_label']})",
                "eligible": True,
                "models": rec["models"],
                "docs_url": self.docs_url,
                "policy_note": "Using your own Google AI Studio quota in ephemeral memory only. App credits are never used.",
            }
        return {
            "id": self.provider_id,
            "name": self.display_name,
            "auth_mode": self.auth_mode,
            "state": "not_connected",
            "state_label": "Not Connected",
            "eligible": True,
            "models": [],
            "docs_url": self.docs_url,
            "policy_note": "Enter your personal Google AI Studio API key to chat with Gemini using your own allowance.",
        }

    def connect(self, payload: dict) -> tuple[dict, int]:
        raw_key = str((payload or {}).get("api_key") or "").strip()
        if not raw_key or len(raw_key) < 12:
            return {
                "error": "Please enter a valid personal Google AI Studio API key.",
                "state": "connection_error",
            }, 400

        # Validate live against Google Models endpoint before claiming connected
        try:
            resp = requests.get(
                "https://generativelanguage.googleapis.com/v1beta/models",
                headers={"x-goog-api-key": raw_key},
                timeout=12,
            )
            if resp.status_code in (400, 401, 403):
                err_msg = "Authentication failed: invalid or unauthorized Gemini API key."
                try:
                    j = resp.json()
                    if isinstance(j, dict) and j.get("error", {}).get("message"):
                        err_msg = j["error"]["message"]
                except Exception:
                    pass
                return {"error": err_msg, "state": "auth_expired"}, 401
            if resp.status_code == 429:
                return {"error": "Google API usage/rate limit reached for this key.", "state": "usage_limit_reached"}, 429
            resp.raise_for_status()
            data = resp.json()
            models = []
            for m in data.get("models", []):
                if "generateContent" in m.get("supportedGenerationMethods", []):
                    short = m["name"].replace("models/", "")
                    if "gemini" in short.lower():
                        models.append(short)
            if not models:
                models = ["gemini-2.0-flash", "gemini-1.5-flash"]
        except requests.RequestException as exc:
            return {
                "error": f"Could not verify Gemini key: {exc}",
                "state": "connection_error",
            }, 502

        masked = f"key ••••{raw_key[-4:]}"
        token = DOCK_STORE.create(self.provider_id, raw_key, models[:12], masked)
        return {
            "provider_id": self.provider_id,
            "state": "connected",
            "state_label": f"Connected ({masked})",
            "dock_token": token,
            "models": models[:12],
            "account_label": masked,
        }, 200

    def stream_chat(self, cred_record: dict, model: str, system_prompt: str, user_prompt: str):
        api_key = cred_record["credential"]
        target_model = model or (cred_record["models"][0] if cred_record["models"] else "gemini-2.0-flash")
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{target_model}:streamGenerateContent?alt=sse"
        body = {
            "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
            "generationConfig": {"temperature": 0.4, "maxOutputTokens": 2048},
        }
        if system_prompt:
            body["systemInstruction"] = {"parts": [{"text": system_prompt}]}

        try:
            with requests.post(
                url,
                headers={"Content-Type": "application/json", "x-goog-api-key": api_key},
                json=body,
                stream=True,
                timeout=60,
            ) as resp:
                if resp.status_code in (401, 403):
                    yield f"data: {json.dumps({'error': 'Authentication expired or rejected by Gemini.', 'state': 'auth_expired'})}\n\n"
                    return
                if resp.status_code == 429:
                    yield f"data: {json.dumps({'error': 'Usage limit reached for your Gemini key.', 'state': 'usage_limit_reached'})}\n\n"
                    return
                if resp.status_code >= 400:
                    yield f"data: {json.dumps({'error': f'Gemini API returned HTTP {resp.status_code}.', 'state': 'connection_error'})}\n\n"
                    return

                for line in resp.iter_lines(decode_unicode=True):
                    if not line or not line.startswith("data: "):
                        continue
                    raw = line[6:].strip()
                    if not raw:
                        continue
                    try:
                        chunk = json.loads(raw)
                        text = chunk["candidates"][0]["content"]["parts"][0]["text"]
                        if text:
                            yield f"data: {json.dumps({'token': text})}\n\n"
                    except (KeyError, IndexError, json.JSONDecodeError):
                        continue
                yield f"data: {json.dumps({'done': True})}\n\n"
        except requests.RequestException as exc:
            yield f"data: {json.dumps({'error': f'Connection error: {exc}', 'state': 'connection_error'})}\n\n"


ADAPTERS: dict[str, BaseProviderAdapter] = {
    "chatgpt": ChatGPTProviderAdapter(),
    "gemini_oauth": GeminiOAuthAdapter(),
    "gemini_byok": GeminiBYOKAdapter(),
}


def list_providers(dock_tokens: dict[str, str] | None = None) -> list[dict]:
    """Return status metadata for all modular AI Dock providers."""
    tokens = dock_tokens or {}
    return [adapter.status_info(tokens.get(pid, "")) for pid, adapter in ADAPTERS.items()]


def get_adapter(provider_id: str) -> BaseProviderAdapter | None:
    return ADAPTERS.get((provider_id or "").strip().lower())

