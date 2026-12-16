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
            "code": issue.get("code", "item"),
            "title": issue.get("title") or issue.get("code", "Issue"),
            "description": issue.get("message", ""),
            "severity": issue.get("severity", "info"),
            "location": issue.get("location", "Document"),
            "resolution": issue.get("action", ""),
            "expected_effect": issue.get("expected_effect", ""),
            "source": "native_validator",
        })

    # SDI-derived completeness, conflicts and review items. These are additive to
    # the native validator and never fabricate missing content.
    try:
        from research_engine.intelligence.sdi import build_sdi

        sdi = (mapping_result or {}).get("sdi") or (
            build_sdi(blocks or [], template, mapping_result or {}) if (blocks or (mapping_result or {}).get("assignments")) else {}
        )
    except Exception:  # noqa: BLE001
        sdi = {}

    existing_codes = {str(item.get("code", "")) for cat in categories.values() for item in cat if item.get("code")}
    if "missing_required_sections" not in existing_codes:
        for section in sdi.get("sections", []):
            if section.get("required") and not section.get("present"):
                key = f"sdi_missing_{section.get('section_id')}"
                categories["critical_issues"].append({
                    "id": key,
                    "code": "missing_required_sections",
                    "title": f"Missing required section: {section.get('label')}",
                    "description": "No source content is mapped to this required template section.",
                    "severity": "critical",
                    "location": section.get("label"),
                    "resolution": "Add or map source content, or confirm the section is intentionally empty.",
                    "expected_effect": "Completes the template's required structure.",
                    "source": "sdi",
                })

    review = sdi.get("review") or {}
    if review.get("ambiguous_ids") and "ambiguous_blocks" not in existing_codes:
        categories["recommended_improvements"].append({
            "id": "sdi_ambiguous_blocks",
            "code": "ambiguous_blocks",
            "title": f"{len(review['ambiguous_ids'])} ambiguous block(s) need review",
            "description": "These blocks have competing section evidence and were retained for manual review.",
            "severity": "warning",
            "location": ", ".join(review["ambiguous_ids"][:8]),
            "resolution": "Assign each block to the correct section in the editor.",
            "expected_effect": "Removes ambiguity without losing source content.",
            "source": "sdi",
        })
    if review.get("unassigned_ids") and "unassigned_blocks" not in existing_codes:
        categories["recommended_improvements"].append({
            "id": "sdi_unassigned_blocks",
            "code": "unassigned_blocks",
            "title": f"{len(review['unassigned_ids'])} unassigned block(s)",
            "description": "Source content is preserved but not mapped to a template section.",
            "severity": "warning",
            "location": ", ".join(review["unassigned_ids"][:8]),
            "resolution": "Map or intentionally exclude each block.",
            "expected_effect": "Ensures no source content is silently lost.",
            "source": "sdi",
        })
    conflicts = [record for record in sdi.get("evidence", []) if record.get("conflict")]
    if conflicts and "conflicting_evidence" not in existing_codes:
        categories["critical_issues"].append({
            "id": "sdi_conflicting_evidence",
            "code": "conflicting_evidence",
            "title": f"{len(conflicts)} conflicting numerical evidence item(s)",
            "description": "The same metric has different values in the source; both are retained for verification.",
            "severity": "critical",
            "location": ", ".join(sorted({str(c.get('metric')) for c in conflicts})),
            "resolution": "Verify which measurement is final before publication.",
            "expected_effect": "Prevents publishing conflicting numbers.",
            "source": "sdi",
        })

    qwen_summary = ""
    qwen_meta = {"used_qwen": False}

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
