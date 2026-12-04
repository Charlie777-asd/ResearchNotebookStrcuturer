"""
ai_dock.py — Redesigned AI Dock Facade (Ask | Plan | Agent Coming Soon | External Workspace).

Uses only local RLE engines (Hybrid Retrieval + Extractive Summarizer + Validator +
optional bounded sequential Qwen2.5-0.5B-Instruct Q4_K_M enhancement).
Zero external AI API inference requests, zero API keys required.
"""

from __future__ import annotations

from research_engine.assistant import (
    COMING_SOON_AGENT_SPEC,
    EXTERNAL_WORKSPACES,
    FUTURE_PROVIDERS,
    answer_question,
    generate_improvement_plan,
)
from research_engine.intelligence.model_interface import MODEL_MANAGER


def get_ai_dock_status() -> dict:
    return {
        "engine": "Research Language Engine (RLE)",
        "modes": {
            "ask": {"enabled": True, "label": "Ask", "description": "Document-grounded Q&A via RLE retrieval"},
            "plan": {"enabled": True, "label": "Plan", "description": "Actionable validation improvement plan"},
            "agent": COMING_SOON_AGENT_SPEC,
        },
        "capabilities": MODEL_MANAGER.get_capabilities(),
        "external_workspaces": EXTERNAL_WORKSPACES,
        "future_providers": FUTURE_PROVIDERS,
    }


__all__ = [
    "COMING_SOON_AGENT_SPEC",
    "EXTERNAL_WORKSPACES",
    "FUTURE_PROVIDERS",
    "MODEL_MANAGER",
    "answer_question",
    "generate_improvement_plan",
    "get_ai_dock_status",
]
