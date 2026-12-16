"""Project academic decisions onto the selected template in source order."""
from __future__ import annotations

from research_engine.intelligence.academic_roles import PARENTS
from research_engine.intelligence.heading_detector import normalize_heading_text

_DESTINATIONS = {
    "abstract": ("abstract", "executive_summary", "introduction"),
    "keywords": ("keywords",),
    "background_motivation": ("introduction", "problem_statement", "case_context"),
    "problem_statement": ("problem_statement", "introduction"),
    "research_gap": ("research_gaps", "related_work", "introduction"),
    "research_objectives": ("objectives", "introduction", "problem_statement", "methodology"),
    "literature_related_work": ("related_work", "search_strategy", "introduction", "discussion"),
    "data_collection": ("search_strategy", "methodology", "experimental_setup"),
    "dataset_description": ("experimental_setup", "methodology"),
    "dataset_preparation": ("experimental_setup", "methodology"),
    "training_experimental_procedure": ("experimental_setup", "methodology"),
    "evaluation_methodology": ("evaluation_methodology", "methodology", "experimental_setup"),
    "architecture_implementation": ("methodology", "experimental_setup"),
    "experimental_results": ("results", "taxonomy", "discussion"),
    "interpretation": ("discussion", "taxonomy", "conclusion"),
    "limitations": ("limitations", "discussion", "conclusion"),
    "future_work": ("future_work", "conclusion", "discussion"),
    "conclusion": ("conclusion", "discussion"),
    "references": ("references", "appendix"),
    "citations": ("references",),
    "acknowledgements": ("acknowledgements",),
    "supplementary_material": ("appendix",),
}
_METADATA = {"publication_metadata", "authors", "affiliations"}


def _section_for_role(role, destinations):
    for profile in _DESTINATIONS.get(role, _DESTINATIONS.get(PARENTS.get(role), ())):
        if profile in destinations:
            return destinations[profile]
    return ""


def plan_document(blocks, decisions, sections, choices, links):
    assignments = {section["id"]: [] for section in sections}
    labels = {section["id"]: section["label"] for section in sections}
    headings = {normalize_heading_text(label): sid for sid, label in labels.items()}
    destinations = dict(zip(assignments, assignments))
    for section, profiles in zip(sections, choices):
        for profile in profiles:
            destinations.setdefault(profile, section["id"])

    planned = {}
    for block, decision in zip(blocks, decisions):
        bid = block["id"]
        role = decision["primary_role"]
        heading = str(block.get("detected_heading") or "")
        exact_section = headings.get(normalize_heading_text(heading))
        section = _section_for_role(role, destinations)
        if exact_section and (decision["role_source"] == "source_heading" or
                              block.get("is_heading_only") or block.get("verified_heading")):
            section = exact_section
        if role in _METADATA:
            section = "publication_metadata"
        elif role == "title":
            section = "title"
        if decision["status"] != "assigned" or block.get("source_only"):
            section = ""
        options = []
        for candidate in decision["role_candidates"]:
            sid = _section_for_role(candidate["role"], destinations)
            if sid and all(option["section_id"] != sid for option in options):
                options.append({"section_id": sid, "label": labels[sid], "score": candidate["score"]})
        planned[bid] = {
            **decision, "block_id": bid, "section_ids": [section] if section else [],
            "candidate_sections": options[:3], "detected_heading": heading,
            "review_required": not section and not block.get("source_only"),
        }

    # Native captions follow their explicitly linked object, including when
    # default academic routing would otherwise place them in another section.
    by_id = {block["id"]: block for block in blocks}
    for bid, entry in planned.items():
        block = by_id[bid]
        kind = block.get("content_type")
        if kind not in {"figure_caption", "table_caption", "caption"} or block.get("review_reason"):
            continue
        allowed = {"table"} if kind == "table_caption" else {"figure"} if kind == "figure_caption" else {"table", "figure"}
        related = [planned[other] for other in links.get(bid, ()) if other in by_id
                   and by_id[other].get("content_type") in allowed and planned[other]["section_ids"]]
        if len(related) == 1:
            entry["section_ids"] = related[0]["section_ids"][:]
            entry["status"] = "assigned"
            entry["review_required"] = False

    unassigned, ambiguous = [], []
    for block in blocks:
        bid = block["id"]
        entry = planned[bid]
        section = next(iter(entry["section_ids"]), "")
        if section in assignments:
            assignments[section].append(bid)
        if not section and not block.get("source_only"):
            unassigned.append(bid)
            if entry["status"] == "ambiguous":
                ambiguous.append(bid)
            elif entry["status"] == "assigned":
                entry["status"] = "unassigned"
                entry["reason"] = "No compatible template section for this academic role."
        block.update({
            "assigned_section": section, "status": entry["status"],
            "candidate_sections": entry["candidate_sections"], "confidence": entry["confidence"],
            "classification_score": entry["classification_score"], "review_required": entry["review_required"],
        })
    return assignments, planned, unassigned, ambiguous
