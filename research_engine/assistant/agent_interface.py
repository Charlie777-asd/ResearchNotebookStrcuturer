"""Allowlisted Agent Tool Registry Interface (Disabled — Coming Soon in next approved phase)."""

from __future__ import annotations


COMING_SOON_AGENT_SPEC = {
    "title": "Document Agent",
    "status": "coming_soon",
    "enabled": False,
    "description": (
        "An intelligent document assistant that understands your instructions, prepares multi-step editing plans, "
        "and helps transform your document through reviewable changes."
    ),
    "future_capabilities": [
        "Natural-language document editing",
        "Document-wide formatting",
        "Multi-step editing operations",
        "Section rewriting",
        "Table and chart generation",
        "Reference management",
        "Live change previews",
        "Accept and reject changes",
        "Undo and version restoration",
    ],
    "allowlisted_tools": [
        "read_document",
        "find_section",
        "search_content",
        "insert_text",
        "replace_text",
        "move_section",
        "apply_style",
        "create_table",
        "create_chart",
        "validate_document",
        "preview_changes",
        "apply_changes",
        "undo_changes",
    ],
}
