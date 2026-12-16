"""Future provider-independent interface contract & External Official AI Workspace links."""

from __future__ import annotations


FUTURE_PROVIDERS = [
    {"id": "openrouter", "name": "OpenRouter", "status": "architecture_ready", "active": False},
    {"id": "huggingface", "name": "Hugging Face Inference", "status": "architecture_ready", "active": False},
    {"id": "chatgpt_official", "name": "Sign in with ChatGPT", "status": "architecture_ready", "active": False},
    {"id": "gemini_official", "name": "Official Gemini Integration", "status": "architecture_ready", "active": False},
    {"id": "local_qwen", "name": "Qwen2.5-0.5B-Instruct (Q4_K_M CPU)", "status": "optional_local_enhancer", "active": True},
]

EXTERNAL_WORKSPACES = [
    {
        "id": "chatgpt_web",
        "name": "ChatGPT",
        "url": "https://chatgpt.com",
        "mode": "external_browser_split_view",
        "notes": "Opens official chatgpt.com in a separate browser tab/window (use OS Snap / Edge Split Screen for side-by-side layout). No credentials or document text are transmitted automatically.",
    },
    {
        "id": "gemini_web",
        "name": "Gemini",
        "url": "https://gemini.google.com",
        "mode": "external_browser_split_view",
        "notes": "Opens official gemini.google.com in a separate browser tab/window. Independent of RLE native processing.",
    },
]
