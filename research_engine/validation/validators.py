"""
research_engine/validation/validators.py — Authoritative Native Validation Suite for RLE & Plan Mode.

Inspects structured blocks AND live editor HTML for:
  - Missing required / empty optional sections
  - Unassigned & ambiguous source blocks
  - Exact / near-duplicate paragraphs (using RapidFuzz when installed)
  - Heading hierarchy skips (H1 -> H3) & template ordering
  - Citation vs reference mismatches & broken reference numbering
  - Missing figure / table captions
  - Font / paragraph styling consistency & export compatibility warnings
  - 100% source content preservation invariant
"""

from __future__ import annotations

import re

from bs4 import BeautifulSoup
from research_engine.validation.source_ledger import audit_source_ids

try:
    from rapidfuzz import fuzz
    RAPIDFUZZ_OK = True
except ImportError:
    RAPIDFUZZ_OK = False

from research_engine.intelligence.section_classifier import detect_duplicate_blocks
from research_engine.structuring.reference_mapper import analyze_references


def validate_document(
    template: dict,
    blocks: list[dict] | None = None,
    mapping_result: dict | None = None,
    html_content: str = "",
) -> dict:
    """
    Validate structural, formatting, reference, and source-preservation properties natively.
    Never modifies the document and never invokes any external LLM.
    """
    issues: list[dict] = []
    checks: list[dict] = []
    blocks = blocks or []
    mapping_result = mapping_result or {}
    assignments = mapping_result.get("assignments") or {}
    unassigned_ids = mapping_result.get("unassigned_ids") or []
    ambiguous_ids = mapping_result.get("ambiguous_ids") or []
    duplicates = mapping_result.get("duplicates")
    if duplicates is None:
        duplicates = detect_duplicate_blocks(blocks)

    sections = template.get("sections", [])
    block_lookup = {str(b.get("id")): b for b in blocks if b.get("id")}
    html_text = re.sub(r"<[^>]+>", " ", html_content or "")
    soup = BeautifulSoup(html_content or "", "html.parser") if (html_content or "").strip() else None

    # 1. Required & Empty template sections (from assignments OR live H2 + next content)
    missing_req: list[str] = []
    empty_opt: list[str] = []

    if blocks or assignments:
        for sec in sections:
            sid = sec.get("id", "")
            has_content = bool(assignments.get(sid))
            if not has_content:
                if sec.get("required"):
                    missing_req.append(sec.get("label", sid))
                else:
                    empty_opt.append(sec.get("label", sid))
    elif soup and sections:
        present_h2 = [h.get_text(" ", strip=True).lower() for h in soup.find_all(["h2", "h3"])]
        for sec in sections:
            lbl = sec.get("label", sec.get("id", ""))
            clean_lbl = re.sub(r"^(?:[IVXLCDM]+|\d+)\.\s*", "", lbl, flags=re.IGNORECASE).lower()
            matched = any(clean_lbl in h or h in clean_lbl for h in present_h2)
            # Check if explicit missing-placeholder marker still sits right under section
            has_placeholder = bool(soup.find(attrs={"data-missing-section": sec.get("id", "")}))
            if not matched or has_placeholder:
                if sec.get("required"):
                    missing_req.append(lbl)
                else:
                    empty_opt.append(lbl)

    if missing_req:
        issues.append({
            "severity": "critical",
            "category": "critical_issues",
            "code": "missing_required_sections",
            "title": "Missing Required Research Sections",
            "location": ", ".join(missing_req[:5]),
            "message": f"Missing required template section(s): {', '.join(missing_req)}.",
            "action": "Assign extracted source blocks to these sections or author them before export.",
            "expected_effect": "Brings document structure in line with the selected academic template.",
        })
    elif sections:
        checks.append({"code": "required_sections", "status": "pass", "message": "All required template sections contain content."})

    if empty_opt:
        issues.append({
            "severity": "info",
            "category": "recommended_improvements",
            "code": "empty_optional_sections",
            "title": "Empty Optional Sections",
            "location": ", ".join(empty_opt[:5]),
            "message": f"Empty optional section(s): {', '.join(empty_opt)}.",
            "action": "Remove unused optional headings or add relevant material.",
            "expected_effect": "Eliminates empty placeholder boxes in exported PDF/DOCX.",
        })

    # 2. Unassigned / Review-Required blocks
    if unassigned_ids:
        issues.append({
            "severity": "warning",
            "category": "critical_issues",
            "code": "unassigned_blocks",
            "title": "Unassigned or Ambiguous Source Content",
            "location": f"Mapping Panel ({len(unassigned_ids)} block(s))",
            "message": f"{len(unassigned_ids)} source block(s) ({len(ambiguous_ids)} ambiguous) are preserved for manual review.",
            "action": "Open Mapping in the right panel and assign or discard these blocks intentionally.",
            "expected_effect": "Ensures zero valuable source notes are left out of the manuscript.",
        })
    elif blocks:
        checks.append({"code": "block_assignment", "status": "pass", "message": "Every source block was cleanly routed."})

    # 3. Duplicate content (including RapidFuzz scan on live editor paragraphs if blocks empty)
    if not duplicates and soup:
        live_paras = [p.get_text(" ", strip=True) for p in soup.find_all("p") if len(p.get_text(" ", strip=True)) >= 40]
        seen_live: list[str] = []
        dup_hits = 0
        for lp in live_paras[:150]:
            low = lp.lower()
            if any((fuzz.ratio(low, prev) >= 90 if RAPIDFUZZ_OK else low == prev) for prev in seen_live):
                dup_hits += 1
            seen_live.append(low)
        if dup_hits:
            duplicates = [{"block_id": f"Paragraph ~{i+1}"} for i in range(dup_hits)]

    if duplicates:
        issues.append({
            "severity": "warning",
            "category": "recommended_improvements",
            "code": "duplicate_blocks",
            "title": "Repeated / Duplicate Source Paragraphs Detected",
            "location": ", ".join(str(d.get("block_id", "Block")) for d in duplicates[:5]),
            "message": f"Detected {len(duplicates)} duplicate or near-duplicate block(s); preserved intentionally.",
            "action": "Inspect overlapping paragraphs and merge or remove redundant copies manually.",
            "expected_effect": "Improves manuscript conciseness without silent text deletion.",
        })

    # 4. Heading hierarchy & ordering check
    heading_levels = [int(lvl) for lvl in re.findall(r"<h([1-6])\b", html_content or "", re.IGNORECASE)]
    hierarchy_gaps = []
    for i in range(1, len(heading_levels)):
        if heading_levels[i] - heading_levels[i - 1] > 1:
            hierarchy_gaps.append(f"H{heading_levels[i - 1]} -> H{heading_levels[i]}")
    if hierarchy_gaps:
        issues.append({
            "severity": "warning",
            "category": "formatting_improvements",
            "code": "heading_hierarchy",
            "title": "Heading Hierarchy Skips Levels",
            "location": ", ".join(hierarchy_gaps[:4]),
            "message": f"Skipped heading level transition(s): {', '.join(hierarchy_gaps[:4])}.",
            "action": "Update subheadings so H1 transitions cleanly to H2 before H3.",
            "expected_effect": "Produces an accurate Table of Contents in DOCX/PDF exports.",
        })
    elif heading_levels:
        checks.append({"code": "heading_hierarchy", "status": "pass", "message": "Heading hierarchy is consistent."})

    # 5. References, citations & numbering check
    plain_for_refs = html_text if html_text.strip() else "\n".join(str(b.get("text") or "") for b in blocks)
    ref_texts = [block_lookup[bid]["text"] for bid in assignments.get("references", []) if bid in block_lookup]
    ref_analysis = analyze_references(plain_for_refs, ref_texts)

    if (ref_analysis["in_text_numeric_citations"] or ref_analysis["in_text_author_year_citations"]) and not ref_analysis["reference_entries"]:
        issues.append({
            "severity": "warning",
            "category": "critical_issues",
            "code": "incomplete_references",
            "title": "In-Text Citations Lack Matching References",
            "location": "References Section",
            "message": "In-text citations were detected in the body, but no bibliographic entries are listed under References.",
            "action": "Add corresponding full citations under References (do not invent fake sources).",
            "expected_effect": "Ensures verifiable academic citation integrity.",
        })
    elif ref_analysis["missing_reference_numbers"]:
        miss_str = ", ".join(f"[{n}]" for n in ref_analysis["missing_reference_numbers"][:8])
        issues.append({
            "severity": "warning",
            "category": "recommended_improvements",
            "code": "citation_reference_mismatch",
            "title": "Unmatched Numeric Citation Indices",
            "location": f"Citations {miss_str}",
            "message": f"Citation index/indices {miss_str} appear in text without a matching numbered entry in References.",
            "action": "Verify citation numbers or add the missing bibliography entries.",
            "expected_effect": "Eliminates broken reference links prior to submission.",
        })
    if ref_analysis["numbering_gaps"]:
        issues.append({
            "severity": "info",
            "category": "formatting_improvements",
            "code": "reference_numbering_gap",
            "title": "Sequential Reference Numbering Gap",
            "location": "References",
            "message": f"Reference numbering skips expected sequence index/indices: {ref_analysis['numbering_gaps']}.",
            "action": "Renumber bracketed references sequentially [1], [2], [3]…",
            "expected_effect": "Conforms to sequential numeric citation style.",
        })

    # 6. Figures, tables & formatting / export compatibility
    if soup:
        tables = soup.find_all("table")
        imgs = soup.find_all("img")
        missing_tbl_cap = 0
        for tbl in tables:
            prev_txt = tbl.find_previous_sibling().get_text(" ", strip=True) if tbl.find_previous_sibling() else ""
            if not re.match(r"^(?:Table|Tab\.?)\s*\d+", prev_txt, re.IGNORECASE):
                missing_tbl_cap += 1
        if missing_tbl_cap:
            issues.append({
                "severity": "info",
                "category": "formatting_improvements",
                "code": "missing_table_captions",
                "title": "Tables Without Descriptive Captions",
                "location": f"{missing_tbl_cap} table(s)",
                "message": f"{missing_tbl_cap} table(s) appear without a preceding 'Table N:' caption.",
                "action": "Insert a numbered 'Table 1: ...' caption above each data table.",
                "expected_effect": "Improves figure/table cross-referencing clarity.",
            })
        missing_fig_cap = 0
        for img in imgs:
            nxt_txt = img.find_next_sibling().get_text(" ", strip=True) if img.find_next_sibling() else ""
            alt = (img.get("alt") or "").strip()
            if not re.match(r"^(?:Figure|Fig\.?)\s*\d+", nxt_txt, re.IGNORECASE) and not re.match(r"^(?:Figure|Fig\.?)\s*\d+", alt, re.IGNORECASE):
                missing_fig_cap += 1
        if missing_fig_cap:
            issues.append({
                "severity": "info",
                "category": "formatting_improvements",
                "code": "missing_figure_captions",
                "title": "Images Without Figure Captions",
                "location": f"{missing_fig_cap} image(s)",
                "message": f"{missing_fig_cap} inserted image(s) lack an accompanying 'Figure N:' caption.",
                "action": "Add a descriptive Figure caption beneath each embedded image.",
                "expected_effect": "Meets academic manuscript illustration conventions.",
            })

        inline_fonts = {
            m.lower() for span in soup.find_all(style=True)
            for m in re.findall(r"font-family\s*:\s*([^;\"']+)", span.get("style", ""), re.IGNORECASE)
        }
        if len(inline_fonts) > 2:
            issues.append({
                "severity": "info",
                "category": "formatting_improvements",
                "code": "mixed_inline_fonts",
                "title": "Multiple Mixed Inline Fonts Detected",
                "location": "Document Formatting",
                "message": f"Detected {len(inline_fonts)} mixed inline font families inside body spans.",
                "action": "Use 'Apply Style' or 'Clear Formatting' to standardize body typography.",
                "expected_effect": "Keeps exported PDF & DOCX typography uniform.",
            })

        if soup.find(class_="equation-block") or soup.find(class_="equation"):
            issues.append({
                "severity": "info",
                "category": "additional_suggestions",
                "code": "export_equation_note",
                "title": "Equation Export Compatibility Notice",
                "location": "Equations",
                "message": "Equations export cleanly as monospace runs in DOCX/PDF (native Word OMML is not synthesized).",
                "action": "Inspect exported equations in Word or PDF viewer after download.",
                "expected_effect": "Prevents unexpected symbol layout shifts.",
            })

    # 7. Source content preservation invariant
    if blocks:
        anchors = {str(node["data-block-id"]) for node in soup.select("[data-block-id]")} if soup else set()
        ledger = mapping_result.get("assembly_integrity") or audit_source_ids(blocks, anchors, unassigned_ids, duplicates)
        if not ledger["ok"] or not mapping_result.get("all_blocks_accounted", True):
            issues.append({
                "severity": "error",
                "category": "critical_issues",
                "code": "source_preservation",
                "title": "Source Block Preservation Mismatch",
                "location": "Document Assembly",
                "message": f"Source identity mismatch: {ledger}.",
                "action": "Click Reassemble to restore all extracted source content verbatim.",
                "expected_effect": "Guarantees zero silent data loss.",
            })
        else:
            checks.append({"code": "source_preservation", "status": "pass", "message": f"All {len(block_lookup)} source block identity/identities accounted for. Content fidelity requires separate verification."})

    # Word count & empty document check
    word_count = len(re.findall(r"\w+", plain_for_refs))
    if word_count == 0 and not blocks:
        issues.append({
            "severity": "warning",
            "category": "critical_issues",
            "code": "empty_document",
            "title": "Empty Document",
            "location": "Document Canvas",
            "message": "The current document has no text content yet.",
            "action": "Type notes, import an existing document, or load a sample dataset to analyze.",
            "expected_effect": "Enables validation, retrieval, and structuring.",
        })

    return {
        "valid": not any(i["severity"] == "error" for i in issues),
        "issues": issues,
        "checks": checks,
        "reference_analysis": ref_analysis,
        "summary": {
            "total_blocks": len(blocks),
            "word_count": word_count,
            "missing_required_count": len(missing_req),
            "empty_optional_count": len(empty_opt),
            "unassigned_count": len(unassigned_ids),
            "duplicate_count": len(duplicates),
            "warning_count": sum(1 for i in issues if i["severity"] in ("critical", "warning", "error")),
            "total_findings": len(issues),
        },
    }
