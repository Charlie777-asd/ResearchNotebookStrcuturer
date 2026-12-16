"""
templates_library.py — Deterministic Academic & Research Template Library.

Templates are stored completely independently from AI prompts and define
section ordering, required/optional flags, page geometry, typography,
column layout, headers/footers, page numbering, and citation rules.

Note on standards compliance:
These templates approximate common layout conventions (margins, fonts,
column count, and section ordering) for HTML/DOCX/PDF editing and export.
They do not claim official publisher LaTeX .cls or proprietary Word template
certification.
"""

from copy import deepcopy


def _sec(sec_id: str, label: str, required: bool, description: str) -> dict:
    return {
        "id": sec_id,
        "label": label,
        "required": required,
        "description": description,
    }


TEMPLATES: dict[str, dict] = {
    "ieee": {
        "id": "ieee",
        "name": "IEEE-Style Research Paper",
        "short_name": "IEEE-Style",
        "icon": "📄",
        "description": "Double-column engineering/CS layout with numbered sections and bracketed [n] citations.",
        "compliance_note": "IEEE conference draft settings checked against IEEEtran guidance. Confirm the paper size, metadata and layout with your venue.",
        "guideline_url": "https://conferences.ieeeauthorcenter.ieee.org/write-your-paper/authoring-tools-and-templates/",
        "page": {
            "size": "Letter",
            "width_mm": 215.9,
            "height_mm": 279.4,
            "margins_mm": {"top": 19.0, "right": 15.9, "bottom": 25.4, "left": 15.9},
        },
        "typography": {
            "font_family": "'Times New Roman', Times, serif",
            "docx_font": "Times New Roman",
            "body_size_pt": 10.0,
            "line_spacing": 1.15,
            "paragraph_spacing_pt": 4.0,
            "heading_sizes_pt": {"h1": 18.0, "h2": 11.0, "h3": 10.0},
        },
        "layout": {"columns": 2, "column_gap_mm": 4.2},
        "header_footer": {
            "show_header": False,
            "header_text": "",
            "show_footer": False,
            "footer_text": "",
            "show_page_numbers": False,
            "page_number_position": "center",
        },
        "citation_style": {
            "name": "IEEE",
            "in_text_rule": "Sequential numbered citations in square brackets, e.g., [1], [2].",
            "reference_rule": "Ordered by appearance: [n] A. Author, 'Title,' Venue, Year.",
        },
        "sections": [
            _sec("abstract", "Abstract", True, "Concise 150–250 word summary of problem, methods, and key findings."),
            _sec("keywords", "Index Terms / Keywords", True, "4–6 technical indexing terms."),
            _sec("introduction", "I. Introduction", True, "Background, motivation, problem definition, and contributions."),
            _sec("related_work", "II. Related Work", False, "Review of prior literature and comparative gaps."),
            _sec("methodology", "III. Methodology", True, "System model, experimental design, algorithms, or analytical framework."),
            _sec("experimental_setup", "IV. Experimental Setup", False, "Datasets, hardware/software parameters, and evaluation metrics."),
            _sec("results", "V. Results", True, "Quantitative measurements, tables, and observed outcomes."),
            _sec("discussion", "VI. Discussion", False, "Interpretation of results, trade-offs, and limitations."),
            _sec("conclusion", "VII. Conclusion", True, "Summary of findings and future directions."),
            _sec("acknowledgements", "Acknowledgements", False, "Funding agencies and contributor acknowledgements."),
            _sec("references", "References", True, "Numbered bibliographic references cited in the text."),
            _sec("appendix", "Appendix", False, "Supplementary proofs, parameters, or raw tables."),
        ],
    },
    "apa": {
        "id": "apa",
        "name": "APA-Style Academic Paper",
        "short_name": "APA-Style",
        "icon": "📋",
        "description": "Single-column double-spaced social/behavioral sciences layout with author-date citations.",
        "compliance_note": "APA 7 student layout settings verified against the APA setup guide. Review title-page fields, headings and references for the assignment.",
        "guideline_url": "https://apastyle.apa.org/style-grammar-guidelines/paper-format",
        "page": {
            "size": "Letter",
            "width_mm": 215.9,
            "height_mm": 279.4,
            "margins_mm": {"top": 25.4, "right": 25.4, "bottom": 25.4, "left": 25.4},
        },
        "typography": {
            "font_family": "'Times New Roman', Times, serif",
            "docx_font": "Times New Roman",
            "body_size_pt": 12.0,
            "line_spacing": 2.0,
            "paragraph_spacing_pt": 0.0,
            "heading_sizes_pt": {"h1": 12.0, "h2": 12.0, "h3": 12.0},
        },
        "layout": {"columns": 1, "column_gap_mm": 0.0},
        "header_footer": {
            "show_header": False,
            "header_text": "",
            "show_footer": False,
            "footer_text": "",
            "show_page_numbers": True,
            "page_number_position": "top-right",
        },
        "citation_style": {
            "name": "APA",
            "in_text_rule": "Author-date citations in parentheses, e.g., (Smith & Lee, 2024).",
            "reference_rule": "Alphabetical by first author: Author, A. A. (Year). Title. Journal.",
        },
        "sections": [
            _sec("abstract", "Abstract", True, "Brief summary of research purpose, participants/methods, results, and implications."),
            _sec("keywords", "Keywords", False, "3–5 descriptive keywords."),
            _sec("introduction", "Introduction", True, "Problem context, literature integration, hypotheses/objectives."),
            _sec("literature_review", "Literature Review", False, "Synthesis of prior theoretical and empirical studies."),
            _sec("methodology", "Method", True, "Participants, materials/apparatus, research design, and procedure."),
            _sec("results", "Results", True, "Statistical analyses, descriptive metrics, and test outcomes."),
            _sec("discussion", "Discussion", True, "Interpretation, theoretical/practical implications, limitations, future research."),
            _sec("references", "References", True, "Alphabetized APA-style reference list."),
            _sec("appendix", "Appendix", False, "Instruments, questionnaires, or supplementary tables."),
        ],
    },
    "acm": {
        "id": "acm",
        "name": "ACM-Style Research Paper",
        "short_name": "ACM-Style",
        "icon": "💻",
        "description": "Double-column computing conference layout with CCS Concepts and numbered references.",
        "compliance_note": "Approximates ACM SIGCHI/sigconf double-column layout; not official acmart .cls.",
        "page": {
            "size": "Letter",
            "width_mm": 215.9,
            "height_mm": 279.4,
            "margins_mm": {"top": 19.0, "right": 19.0, "bottom": 25.4, "left": 19.0},
        },
        "typography": {
            "font_family": "Georgia, 'Times New Roman', serif",
            "docx_font": "Georgia",
            "body_size_pt": 10.0,
            "line_spacing": 1.15,
            "paragraph_spacing_pt": 4.0,
            "heading_sizes_pt": {"h1": 18.0, "h2": 11.5, "h3": 10.0},
        },
        "layout": {"columns": 2, "column_gap_mm": 6.3},
        "header_footer": {
            "show_header": True,
            "header_text": "ACM-Style Paper",
            "show_footer": True,
            "footer_text": "",
            "show_page_numbers": True,
            "page_number_position": "center",
        },
        "citation_style": {
            "name": "ACM",
            "in_text_rule": "Numeric bracketed citations [1] or author + [1].",
            "reference_rule": "Alphabetical or appearance-ordered numbered entries with full venue.",
        },
        "sections": [
            _sec("abstract", "Abstract", True, "Concise summary of problem, approach, and key results."),
            _sec("ccs_concepts", "CCS Concepts", False, "ACM Computing Classification System descriptors."),
            _sec("keywords", "Keywords", True, "Comma-separated keywords."),
            _sec("introduction", "1. Introduction", True, "Motivation, research questions, and summary of contributions."),
            _sec("related_work", "2. Related Work", False, "Prior computing systems, algorithms, and HCI/empirical work."),
            _sec("design", "3. System Design & Architecture", True, "Design goals, system architecture, and implementation details."),
            _sec("evaluation", "4. Evaluation & Results", True, "Study setup, benchmarks, and empirical findings."),
            _sec("discussion", "5. Discussion & Limitations", False, "Implications, threats to validity, and limitations."),
            _sec("conclusion", "6. Conclusion", True, "Summary and future directions."),
            _sec("references", "References", True, "Formatted bibliographic references."),
        ],
    },
    "general": {
        "id": "general",
        "name": "General Research Paper",
        "short_name": "General",
        "icon": "📝",
        "description": "Clean single-column A4 academic paper suitable across disciplines.",
        "compliance_note": "Standard single-column A4 academic layout.",
        "page": {
            "size": "A4",
            "width_mm": 210.0,
            "height_mm": 297.0,
            "margins_mm": {"top": 25.4, "right": 25.4, "bottom": 25.4, "left": 25.4},
        },
        "typography": {
            "font_family": "Georgia, 'Times New Roman', serif",
            "docx_font": "Georgia",
            "body_size_pt": 11.0,
            "line_spacing": 1.5,
            "paragraph_spacing_pt": 6.0,
            "heading_sizes_pt": {"h1": 18.0, "h2": 14.0, "h3": 12.0},
        },
        "layout": {"columns": 1, "column_gap_mm": 0.0},
        "header_footer": {
            "show_header": True,
            "header_text": "",
            "show_footer": True,
            "footer_text": "",
            "show_page_numbers": True,
            "page_number_position": "center",
        },
        "citation_style": {
            "name": "Standard",
            "in_text_rule": "Consistent numbered [n] or author-year citations.",
            "reference_rule": "Complete author, title, venue, and year entries.",
        },
        "sections": [
            _sec("abstract", "Abstract", True, "Overview of objectives, methods, results, and conclusions."),
            _sec("keywords", "Keywords", False, "Key domain terms."),
            _sec("introduction", "1. Introduction", True, "Context, problem statement, hypothesis, and objectives."),
            _sec("literature_review", "2. Literature Review", False, "Related background studies."),
            _sec("methodology", "3. Methodology", True, "Materials, parameters, and experimental procedure."),
            _sec("results", "4. Results", True, "Observed outcomes, measurements, and tables."),
            _sec("discussion", "5. Discussion", False, "Interpretation and limitations."),
            _sec("conclusion", "6. Conclusion", True, "Final conclusions and future scope."),
            _sec("references", "References", True, "Cited literature sources."),
        ],
    },
    "literature_review": {
        "id": "literature_review",
        "name": "Literature Review",
        "short_name": "Lit Review",
        "icon": "📚",
        "description": "Structured survey and synthesis template with search strategy and research gap analysis.",
        "compliance_note": "Structured review layout inspired by PRISMA-style narrative synthesis.",
        "page": {
            "size": "A4",
            "width_mm": 210.0,
            "height_mm": 297.0,
            "margins_mm": {"top": 25.4, "right": 25.4, "bottom": 25.4, "left": 25.4},
        },
        "typography": {
            "font_family": "Georgia, 'Times New Roman', serif",
            "docx_font": "Georgia",
            "body_size_pt": 11.0,
            "line_spacing": 1.5,
            "paragraph_spacing_pt": 6.0,
            "heading_sizes_pt": {"h1": 18.0, "h2": 14.0, "h3": 12.0},
        },
        "layout": {"columns": 1, "column_gap_mm": 0.0},
        "header_footer": {
            "show_header": True,
            "header_text": "Literature Review",
            "show_footer": True,
            "footer_text": "",
            "show_page_numbers": True,
            "page_number_position": "center",
        },
        "citation_style": {
            "name": "APA / Author-Year",
            "in_text_rule": "Cite each reviewed study explicitly by author and year or key.",
            "reference_rule": "Full bibliographic details for every included primary source.",
        },
        "sections": [
            _sec("abstract", "Abstract", True, "Scope, review methodology, key themes, and synthesis conclusions."),
            _sec("introduction", "1. Introduction & Scope", True, "Domain background, review questions, and rationale."),
            _sec("search_strategy", "2. Search & Inclusion Criteria", True, "Databases, search terms, inclusion/exclusion rules."),
            _sec("thematic_synthesis", "3. Thematic Synthesis", True, "Comparative grouping of reviewed works and methodologies."),
            _sec("research_gaps", "4. Identified Research Gaps", True, "Open problems, contradictions, and methodological limitations."),
            _sec("conclusion", "5. Conclusion & Future Agenda", True, "Summary of state of the art and recommended directions."),
            _sec("references", "References", True, "All reviewed primary and secondary sources."),
        ],
    },
    "technical_report": {
        "id": "technical_report",
        "name": "Technical Report",
        "short_name": "Tech Report",
        "icon": "⚙️",
        "description": "Engineering and R&D technical report with executive summary, architecture, and benchmarks.",
        "compliance_note": "Standard single-column sans-serif engineering technical report layout.",
        "page": {
            "size": "A4",
            "width_mm": 210.0,
            "height_mm": 297.0,
            "margins_mm": {"top": 22.0, "right": 22.0, "bottom": 22.0, "left": 22.0},
        },
        "typography": {
            "font_family": "'Inter', Arial, sans-serif",
            "docx_font": "Calibri",
            "body_size_pt": 10.5,
            "line_spacing": 1.4,
            "paragraph_spacing_pt": 6.0,
            "heading_sizes_pt": {"h1": 18.0, "h2": 13.5, "h3": 11.5},
        },
        "layout": {"columns": 1, "column_gap_mm": 0.0},
        "header_footer": {
            "show_header": True,
            "header_text": "Technical Report",
            "show_footer": True,
            "footer_text": "",
            "show_page_numbers": True,
            "page_number_position": "right",
        },
        "citation_style": {
            "name": "IEEE / Numeric",
            "in_text_rule": "Bracketed references [1] for standards, specs, and external tools.",
            "reference_rule": "Numbered list of specifications, papers, and documentation.",
        },
        "sections": [
            _sec("executive_summary", "Executive Summary", True, "High-level summary of technical objectives, solution, and key metrics."),
            _sec("introduction", "1. Introduction & Requirements", True, "Problem scope, constraints, and technical requirements."),
            _sec("architecture", "2. System Architecture & Design", True, "Components, interfaces, data flow, and design decisions."),
            _sec("implementation", "3. Implementation Details", False, "Protocols, parameters, configuration, and tooling."),
            _sec("evaluation", "4. Evaluation & Benchmarks", True, "Test environment, quantitative metrics, and performance results."),
            _sec("risks_limitations", "5. Risks & Limitations", False, "Failure modes, security considerations, and operational bounds."),
            _sec("conclusion", "6. Conclusion & Recommendations", True, "Actionable recommendations and next steps."),
            _sec("references", "References", False, "Technical standards, internal docs, and external sources."),
            _sec("appendix", "Appendix", False, "Schemas, logs, or parameter tables."),
        ],
    },
    "university_report": {
        "id": "university_report",
        "name": "University Project Report",
        "short_name": "Project Report",
        "icon": "🏫",
        "description": "Coursework and capstone project report covering objectives, design, testing, and outcomes.",
        "compliance_note": "General academic coursework layout; verify institution-specific cover-page rules.",
        "page": {
            "size": "A4",
            "width_mm": 210.0,
            "height_mm": 297.0,
            "margins_mm": {"top": 25.4, "right": 25.4, "bottom": 25.4, "left": 30.0},
        },
        "typography": {
            "font_family": "'Inter', Arial, sans-serif",
            "docx_font": "Calibri",
            "body_size_pt": 11.0,
            "line_spacing": 1.5,
            "paragraph_spacing_pt": 6.0,
            "heading_sizes_pt": {"h1": 18.0, "h2": 14.0, "h3": 12.0},
        },
        "layout": {"columns": 1, "column_gap_mm": 0.0},
        "header_footer": {
            "show_header": True,
            "header_text": "Project Report",
            "show_footer": True,
            "footer_text": "",
            "show_page_numbers": True,
            "page_number_position": "center",
        },
        "citation_style": {
            "name": "IEEE / APA",
            "in_text_rule": "Consistent numeric [n] or author-year citations.",
            "reference_rule": "Ordered bibliography of texts, papers, and documentation.",
        },
        "sections": [
            _sec("abstract", "Abstract", True, "Summary of the project goal, approach, and final outcome."),
            _sec("acknowledgements", "Acknowledgements", False, "Advisors, lab support, and collaborators."),
            _sec("introduction", "1. Introduction", True, "Project background and problem motivation."),
            _sec("objectives", "2. Objectives & Scope", True, "Specific deliverables and scope boundaries."),
            _sec("methodology", "3. Design & Methodology", True, "Tools, methods, and system/experimental design."),
            _sec("implementation", "4. Implementation", False, "Execution steps, modules, and experimental apparatus."),
            _sec("results", "5. Testing & Results", True, "Validation tests, outputs, and analysis."),
            _sec("conclusion", "6. Conclusion & Future Work", True, "Summary of outcomes and potential extensions."),
            _sec("references", "References", True, "Cited literature and resources."),
            _sec("appendix", "Appendix", False, "Additional figures, data sheets, or code listings."),
        ],
    },
    "thesis": {
        "id": "thesis",
        "name": "Thesis and Dissertation",
        "short_name": "Thesis",
        "icon": "🎓",
        "description": "Long-form graduate thesis layout with wider binding left margin and formal chapter structure.",
        "compliance_note": "Standard single-column dissertation layout with 31.75mm binding left margin.",
        "page": {
            "size": "A4",
            "width_mm": 210.0,
            "height_mm": 297.0,
            "margins_mm": {"top": 25.4, "right": 25.4, "bottom": 25.4, "left": 31.75},
        },
        "typography": {
            "font_family": "Georgia, 'Times New Roman', serif",
            "docx_font": "Georgia",
            "body_size_pt": 11.5,
            "line_spacing": 1.8,
            "paragraph_spacing_pt": 6.0,
            "heading_sizes_pt": {"h1": 20.0, "h2": 15.0, "h3": 12.5},
        },
        "layout": {"columns": 1, "column_gap_mm": 0.0},
        "header_footer": {
            "show_header": True,
            "header_text": "",
            "show_footer": True,
            "footer_text": "",
            "show_page_numbers": True,
            "page_number_position": "center",
        },
        "citation_style": {
            "name": "University / Harvard / IEEE",
            "in_text_rule": "Consistent thesis-wide citation style.",
            "reference_rule": "Complete bibliography ordered according to chosen style.",
        },
        "sections": [
            _sec("abstract", "Abstract", True, "Comprehensive thesis abstract."),
            _sec("acknowledgements", "Acknowledgements", False, "Advisor, committee, and funding acknowledgements."),
            _sec("introduction", "Chapter 1: Introduction", True, "Background, motivation, thesis statement, and chapter overview."),
            _sec("literature_review", "Chapter 2: Literature Review", True, "Detailed critical survey of prior research."),
            _sec("research_gap", "Chapter 3: Research Gap & Problem Formulation", True, "Formal research questions, hypotheses, and gap definition."),
            _sec("methodology", "Chapter 4: Research Methodology", True, "Theoretical framework, datasets, procedures, and validation plan."),
            _sec("implementation", "Chapter 5: Implementation & Experimental Setup", False, "System realization, protocols, and test conditions."),
            _sec("results", "Chapter 6: Results & Analysis", True, "Empirical findings, statistical analysis, and comparisons."),
            _sec("discussion", "Chapter 7: Discussion", True, "Broader significance, limitations, and validity threats."),
            _sec("conclusion", "Chapter 8: Conclusion & Future Scope", True, "Contributions summary and future research directions."),
            _sec("references", "Bibliography / References", True, "Complete list of cited works."),
            _sec("appendix", "Appendix", False, "Supplementary proofs, surveys, and raw data."),
        ],
    },
    "case_study": {
        "id": "case_study",
        "name": "Case Study",
        "short_name": "Case Study",
        "icon": "🔍",
        "description": "Focused empirical or clinical/organizational case study structure.",
        "compliance_note": "Single-column case study layout.",
        "page": {
            "size": "A4",
            "width_mm": 210.0,
            "height_mm": 297.0,
            "margins_mm": {"top": 25.4, "right": 25.4, "bottom": 25.4, "left": 25.4},
        },
        "typography": {
            "font_family": "'Inter', Arial, sans-serif",
            "docx_font": "Calibri",
            "body_size_pt": 11.0,
            "line_spacing": 1.5,
            "paragraph_spacing_pt": 6.0,
            "heading_sizes_pt": {"h1": 18.0, "h2": 13.5, "h3": 11.5},
        },
        "layout": {"columns": 1, "column_gap_mm": 0.0},
        "header_footer": {
            "show_header": True,
            "header_text": "Case Study",
            "show_footer": True,
            "footer_text": "",
            "show_page_numbers": True,
            "page_number_position": "center",
        },
        "citation_style": {
            "name": "APA / Standard",
            "in_text_rule": "Cite contextual evidence and comparative cases.",
            "reference_rule": "List cited case records, reports, and articles.",
        },
        "sections": [
            _sec("summary", "Executive Summary", True, "Concise overview of the subject, problem, and outcome."),
            _sec("background", "1. Background & Context", True, "Setting, subject profile, and baseline conditions."),
            _sec("problem_statement", "2. Problem Statement", True, "Core challenge, diagnostic indicators, and constraints."),
            _sec("approach", "3. Intervention & Methodology", True, "Actions taken, experimental/operational parameters, and timeline."),
            _sec("findings", "4. Observations & Findings", True, "Measured outcomes and qualitative/quantitative evidence."),
            _sec("discussion", "5. Discussion & Lessons Learned", True, "Transferable insights, limitations, and caveats."),
            _sec("conclusion", "6. Conclusion", True, "Final takeaway and recommended follow-up."),
            _sec("references", "References", False, "Supporting documentation and literature."),
        ],
    },
    "custom_blank": {
        "id": "custom_blank",
        "name": "Custom Blank Document",
        "short_name": "Blank",
        "icon": "✨",
        "description": "Clean blank A4 document with full word-processor formatting and no preset sections.",
        "compliance_note": "Neutral blank A4 canvas; works 100% offline without AI.",
        "page": {
            "size": "A4",
            "width_mm": 210.0,
            "height_mm": 297.0,
            "margins_mm": {"top": 25.4, "right": 25.4, "bottom": 25.4, "left": 25.4},
        },
        "typography": {
            "font_family": "Georgia, 'Times New Roman', serif",
            "docx_font": "Georgia",
            "body_size_pt": 11.0,
            "line_spacing": 1.6,
            "paragraph_spacing_pt": 6.0,
            "heading_sizes_pt": {"h1": 18.0, "h2": 14.0, "h3": 12.0},
        },
        "layout": {"columns": 1, "column_gap_mm": 0.0},
        "header_footer": {
            "show_header": True,
            "header_text": "",
            "show_footer": True,
            "footer_text": "",
            "show_page_numbers": True,
            "page_number_position": "center",
        },
        "citation_style": {
            "name": "Custom",
            "in_text_rule": "User-defined citation style.",
            "reference_rule": "User-defined reference formatting.",
        },
        "sections": [
            _sec("abstract", "Abstract", False, "Optional summary."),
            _sec("introduction", "Introduction", False, "Optional opening section."),
            _sec("body", "Main Content", False, "Primary document body."),
            _sec("conclusion", "Conclusion", False, "Optional closing section."),
            _sec("references", "References", False, "Optional bibliography."),
        ],
    },
}


def _normalize_template(tpl: dict) -> dict:
    t = deepcopy(tpl)
    t.setdefault("page", {}).setdefault("orientation", "portrait")
    # Explicit layout semantics travel with the existing registry, including custom overrides.
    layout = t["layout"]
    layout.update(title_columns=1, title_page=t["id"] == "apa",
                  page_break_sections=[section["id"] for section in t["sections"]
                      if (t["id"] == "thesis" and (section["label"].startswith("Chapter ") or
                                                  section["id"] in {"references", "appendix"}))
                      or (t["id"] == "apa" and section["id"] in {"introduction", "references", "appendix"})])
    if t["id"] == "apa":
        t["typography"].update(first_line_mm=12.7, reference_hanging_mm=12.7)
    t["preview_outline"] = [s["label"] for s in t.get("sections", [])]
    return t


def list_templates() -> list[dict]:
    """Return deep copies of all deterministic templates in display order."""
    return [_normalize_template(t) for t in TEMPLATES.values()]


def get_template(template_id: str) -> dict | None:
    """Return a single template definition by ID (or alias), or None."""
    key = (template_id or "").strip().lower().replace("-", "_")
    aliases = {
        "ieee_paper": "ieee",
        "apa_research": "apa",
        "acm_paper": "acm",
        "phd_thesis": "thesis",
        "systematic_review": "literature_review",
        "blank": "custom_blank",
        "blank_document": "custom_blank",
    }
    key = aliases.get(key, key)
    tpl = TEMPLATES.get(key)
    return _normalize_template(tpl) if tpl else None

