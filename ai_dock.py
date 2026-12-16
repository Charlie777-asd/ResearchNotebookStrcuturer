"""ai_dock.py — Redesigned AI Dock Facade (Ask | Plan | Agent Coming Soon | External Workspace).

Uses local RLE retrieval, extractive summaries, and validation.
Zero external AI API inference requests, zero API keys required.
BGE-only semantic encoder: BAAI/bge-small-en-v1.5 INT8 ONNX (CPU).
"""

from __future__ import annotations

from research_engine.assistant.agent_interface import COMING_SOON_AGENT_SPEC
from research_engine.assistant.ask_engine import answer_question
from research_engine.assistant.plan_engine import generate_improvement_plan
from research_engine.assistant.provider_interface import EXTERNAL_WORKSPACES, FUTURE_PROVIDERS
from research_engine.intelligence.model_interface import MODEL_MANAGER


def get_ai_dock_status() -> dict:
    return {
        "engine": "Research Language Engine (RLE)",
        "modes": {
            "agent": dict(COMING_SOON_AGENT_SPEC),
            "ask": {"enabled": True, "label": "Ask", "description": "Document-grounded Q&A via RLE retrieval"},
            "plan": {"enabled": True, "label": "Plan", "description": "Actionable validation improvement plan"},
        },
        "capabilities": MODEL_MANAGER.get_capabilities(),
        "external_workspaces": [dict(w) for w in EXTERNAL_WORKSPACES],
        "future_providers": [dict(p) for p in FUTURE_PROVIDERS if p.get("id") != "local_qwen"],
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
