"""
research_engine/assistant/plan_engine.py — Native Validation-Grounded Improvement Plan + Optional Qwen Explanations.
"""

from __future__ import annotations

from research_engine.intelligence.model_interface import MODEL_MANAGER
from research_engine.validation.validators import validate_document


def generate_improvement_plan(
    template: dict,
    blocks: list[dict] | None = None,
    mapping_result: dict | None = None,
    html_content: str = "",
    use_qwen: bool = False,
) -> dict:
    """
    Generate categorized actionable improvement plan strictly from authoritative native validation.
    """
    val = validate_document(template, blocks, mapping_result, html_content)
    issues = val.get("issues", [])
    checks = val.get("checks", [])

    categories = {
        "critical_issues": [],
        "recommended_improvements": [],
        "formatting_improvements": [],
        "additional_suggestions": [],
    }
    for idx, issue in enumerate(issues):
        cat = issue.get("category") or "recommended_improvements"
        if cat not in categories:
            cat = "recommended_improvements"
        categories[cat].append({
            "id": f"plan_{idx + 1}_{issue.get('code', 'item')}",
            "title": issue.get("title") or issue.get("code", "Issue"),
            "description": issue.get("message", ""),
            "severity": issue.get("severity", "info"),
            "location": issue.get("location", "Document"),
            "resolution": issue.get("action", ""),
            "expected_effect": issue.get("expected_effect", ""),
            "source": "native_validator",
        })

    qwen_summary = ""
    qwen_meta = {"used_qwen": False}
    if use_qwen and issues and MODEL_MANAGER.has_qwen_files() and not MODEL_MANAGER._qwen_disabled_reason:
        bullet_list = "\n".join(f"- [{i.get('severity')}] {i.get('title')}: {i.get('message')}" for i in issues[:8])
        sys_p = "Summarize these native document validation findings into 2 concise, helpful sentences without inventing any new issues."
        q_txt, _, q_meta = MODEL_MANAGER.generate_qwen_text(sys_p, bullet_list, max_tokens=160)
        qwen_meta = q_meta
        if q_txt:
            qwen_summary = q_txt

    return {
        "template_id": template.get("id"),
        "template_name": template.get("name"),
        "summary": val.get("summary", {}),
        "valid": val.get("valid", True),
        "categories": categories,
        "passed_checks": checks,
        "qwen_summary": qwen_summary,
        "qwen_meta": qwen_meta,
    }
