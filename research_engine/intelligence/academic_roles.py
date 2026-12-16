"""Academic roles and statement evidence shared by SDI and the document planner."""
from __future__ import annotations

import re

# Existing SDI identifiers stay readable by saved projects and PS-9 clients.
ROLE_BY_PROFILE = {
    "abstract": "abstract", "executive_summary": "abstract", "keywords": "keywords",
    "introduction": "background_motivation", "problem_statement": "background_motivation",
    "case_context": "background_motivation", "objectives": "research_objectives",
    "related_work": "literature_related_work", "research_gaps": "research_gap",
    "search_strategy": "data_collection", "taxonomy": "interpretation",
    "methodology": "architecture_implementation", "experimental_setup": "training_experimental_procedure",
    "results": "experimental_results", "discussion": "interpretation",
    "conclusion": "conclusion", "references": "references", "appendix": "supplementary_material",
    "acknowledgements": "acknowledgements", "title_meta": "publication_metadata",
}
OBJECT_ROLE = {
    "document_title": "title", "document_front": "publication_metadata",
    "publication_metadata": "publication_metadata", "author": "authors", "affiliation": "affiliations",
    "reference": "references", "references": "references", "equation": "mathematical_definition",
    "algorithm": "implementation", "code": "implementation", "citation": "citations",
    "page_header": "publication_metadata", "page_footer": "publication_metadata",
}

# Fine roles are opt-in where the source makes the distinction explicit. The
# parent provides a stable compatibility value for older SDI consumers.
PARENTS = {
    "problem_statement": "background_motivation", "motivation": "background_motivation",
    "research_question": "research_objectives", "hypothesis": "research_objectives",
    "expected_outcome": "research_objectives", "theory": "literature_related_work",
    "materials": "training_experimental_procedure", "participants": "training_experimental_procedure",
    "research_design": "training_experimental_procedure", "parameters": "training_experimental_procedure",
    "dataset_description": "data_collection", "mathematical_definition": "architecture_implementation",
    "implementation": "architecture_implementation", "measurements": "experimental_results",
    "preliminary_findings": "experimental_results", "final_findings": "experimental_results",
    "corrected_findings": "experimental_results", "comparative_evaluation": "experimental_results",
    "negative_findings": "experimental_results", "implications": "interpretation",
    "uncertainty": "limitations", "assumptions": "limitations",
    "administrative": "non_academic",
}
HEADING_ROLES = {
    "problem statement": "problem_statement", "motivation": "motivation",
    "research gap": "research_gap", "research questions": "research_question",
    "research question": "research_question", "hypothesis": "hypothesis", "hypotheses": "hypothesis",
    "theoretical framework": "theory", "study design": "research_design",
    "participants": "participants", "materials": "materials", "equipment": "materials",
    "data collection": "data_collection", "dataset": "dataset_description",
    "data preparation": "dataset_preparation", "evaluation protocol": "evaluation_methodology",
    "parameters": "parameters", "assumptions": "assumptions", "limitations": "limitations",
    "future work": "future_work", "author": "authors", "authors": "authors",
    "affiliation": "affiliations", "affiliations": "affiliations",
}
ACADEMIC_ROLES = tuple(sorted(set(ROLE_BY_PROFILE.values()) | set(OBJECT_ROLE.values()) |
                              set(PARENTS) | set(PARENTS.values()) | set(HEADING_ROLES.values()) |
                              {"data_collection", "dataset_preparation", "evaluation_methodology", "unspecified"}))

# Grammatical/discourse cues identify relationships regardless of the measured
# entity, unit, discipline or model name. Short uncertain fragments remain open.
_DISCOURSE = (
    ("hypothesis", r"\b(?:we|authors?) hypothesi[sz](?:e|ed)\b|^hypothes(?:is|es)\s*[:—]"),
    ("expected_outcome", r"\b(?:we expect(?:ed)?|we predict(?:ed)?) (?:that|to see)\b"),
    ("research_question", r"^(?:can|does|do|did|is|are|will|how|what|whether|why|to what extent)\b.*\?\s*$|\b(?:we (?:asked|sought to determine|wanted to know)|the question is) whether\b"),
    ("evaluation_methodology", r"\b(?:was|were) (?:evaluated|assessed|scored|quantified|rated|appraised|validated) (?:by|with|against|using)\b"),
    ("dataset_preparation", r"\b(?:duplicates? (?:were|was) (?:removed|merged|collapsed)|were (?:deduplicated|cleaned|anonymi[sz]ed|standardi[sz]ed))\b|\b(?:after|by) (?:deduplicating|matching|filtering)\b"),
    ("data_collection", r"\bwe (?:collected|enrolled|queried|recruited|surveyed|transcribed|interviewed)\b|\b(?:were|was) (?:obtained|collected|recruited|sampled|downloaded) from\b"),
    ("mathematical_definition", r"^\s*(?:define|let)\s+\S+.*\b(?:be|as|denote)\b|^\s*where\b.*\b(?:denotes|represents|is defined as)\b"),
    ("prior", r"\b(?:19|20)\d{2}\)\s+(?:reported|treated|used|assumed|described|showed|found|studied|observed|assumes?)\b|^\s*(?:prior|previous|earlier)\s+(?:research|studies|work)\b"),
    ("future_work", r"\b(?:future work|future research|in a subsequent study)\b"),
    ("conclusion", r"^\s*(?:we conclude|in conclusion|to conclude)\b"),
    ("planned", r"\b(?:we (?:plan|intend) to|(?:will|shall) be (?:tested|measured|evaluated|collected|recruited))\b"),
    ("corrected_findings", r"\b(?:corrected|revised) (?:value|estimate|mean|median|measurements?|results?|findings?|count)\b"),
    ("limitations", r"\b(?:only|limited to)\b.{0,80}\b(?:accessible|restricting|generaliz\w*)\b|\b(?:was confined to|were confined to|we did not (?:measure|evaluate|test|include)|threats? to validity|leaves? .*? case open)\b"),
    ("negative_findings", r"\b(?:no|neither)\b.{0,80}\b(?:observed|detected|found|visible|contained|significant difference)\b"),
    ("interpretation", r"\b(?:may|might|could) (?:account for|reflect|explain|indicate|suggest|be due to)\b|\b(?:observations|findings|results) (?:are consistent with|suggest that)\b"),
    ("measurements", r"\b(?:observed|detected|registered|recorded|measured)\s+(?:an?\s+)?[−+]?\d|\b(?:amounted to|differed by)\s+[−+]?\d"),
)
_DISCOURSE = tuple((role, re.compile(pattern, re.I | re.S)) for role, pattern in _DISCOURSE)


def discourse_roles(text: str) -> list[str]:
    return [role for role, pattern in _DISCOURSE if pattern.search(text)]


def statement_scope(text: str, role: str) -> dict:
    # Scope and polarity describe source language. They do not establish that
    # different observations refer to the same entity or supersede one another.
    signals = discourse_roles(text)
    stage = re.search(r"\b(preliminary|initial|interim|final|corrected|revised)\b", text, re.I)
    status = stage.group().lower() if stage else "unspecified"
    return {
        "scope": "prior_work" if "prior" in signals or role == "literature_related_work" else
                 "planned" if "planned" in signals or role == "future_work" else
                 "hypothesis" if role in {"hypothesis", "expected_outcome"} else "unspecified",
        "finding_stage": status if PARENTS.get(role, role) == "experimental_results" else "unspecified",
        "negation_present": bool(re.search(r"\b(?:no|not|never|neither|none|without)\b", text, re.I)),
        "uncertainty_present": bool(re.search(r"\b(?:could|may|might|uncertain|approximately|possibly)\b", text, re.I)),
    }
