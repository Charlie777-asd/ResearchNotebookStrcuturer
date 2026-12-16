"""RLE AI Dock assistant package (Ask, Plan, Agent Coming Soon, Provider/External Interfaces)."""

from research_engine.assistant.ask_engine import answer_question, recognize_ask_intent
from research_engine.assistant.plan_engine import generate_improvement_plan
from research_engine.assistant.provider_interface import EXTERNAL_WORKSPACES, FUTURE_PROVIDERS
from research_engine.assistant.agent_interface import COMING_SOON_AGENT_SPEC

__all__ = [
    "COMING_SOON_AGENT_SPEC",
    "EXTERNAL_WORKSPACES",
    "FUTURE_PROVIDERS",
    "answer_question",
    "generate_improvement_plan",
    "recognize_ask_intent",
]
