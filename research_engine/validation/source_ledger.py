"""Source-accounting and assembly checks. Never rewrite scientific content."""
from collections import Counter, defaultdict
import json
import re


def exact_duplicate_ids(blocks, duplicates):
    lookup = {str(b.get("id")): b for b in blocks if b.get("id")}
    result = set()
    protected = {"document_title", "figure", "figure_caption", "table", "table_caption", "equation", "algorithm"}
    for item in duplicates:
        bid, original = str(item.get("block_id")), str(item.get("duplicate_of"))
        a, b = lookup.get(bid), lookup.get(original)
        if not a or not b or bid == original or item.get("kind") != "exact":
            continue
        if a.get("content_type") in protected or b.get("content_type") in protected:
            continue
        if any(block.get("image_data") or block.get("table_cells") or block.get("formula") for block in (a, b)):
            continue
        if (a.get("content_type") == b.get("content_type") and
                a.get("detected_heading") == b.get("detected_heading") and
                str(a.get("text") or "").strip() and a.get("text") == b.get("text")):
            result.add(bid)
    return result


def audit_source_ids(blocks, anchors, review_ids=(), duplicates=()):
    counts = Counter(str(b["id"]) for b in blocks if b.get("id"))
    visible = set(anchors)
    review = set(map(str, review_ids))
    exact = exact_duplicate_ids(blocks, duplicates)
    source_only = {str(b["id"]) for b in blocks if b.get("id") and b.get("source_only")}
    missing = sorted(set(counts) - visible - review - exact - source_only)
    repeated = sorted(key for key, count in counts.items() if count > 1)
    foreign = sorted(visible - set(counts))
    unidentified = len(blocks) - sum(counts.values())
    return {
        "missing_ids": missing, "repeated_source_ids": repeated, "foreign_anchor_ids": foreign,
        "unidentified_count": unidentified, "ok": not (missing or repeated or foreign or unidentified),
    }


def _normalized(text):
    return " ".join(str(text or "").split())


def _positive_int(value):
    try:
        return max(1, int(value or 1))
    except (TypeError, ValueError):
        return 1


def audit_assembly(blocks, soup, review_ids=(), duplicates=(), preserve_order=False):
    """Evaluate fresh assembly, before any edits, against immutable source objects."""
    groups = defaultdict(list)
    for node in soup.select("[data-block-id]"):
        groups[str(node["data-block-id"])].append(node)
    ledger = audit_source_ids(blocks, groups, review_ids, duplicates)
    numeric = re.compile(r"(?<!\w)[−+-]?\d+(?:[.,]\d+)*(?:[Ee][+-]?\d+)?(?:\s*[%‰])?")
    findings = defaultdict(list)

    def issue(code, bid):
        if bid not in findings[code]:
            findings[code].append(bid)

    for block in blocks:
        bid = str(block.get("id") or "")
        nodes = groups.get(bid, [])
        if not nodes:
            continue
        components = [node.get("data-source-part") for node in nodes]
        if len(nodes) > 1 and (None in components or len(set(components)) != len(components)):
            issue("repeated_output_ids", bid)
        original_file = str(block.get("filename") or block.get("source_file") or "Notes")
        source_page = str(block.get("page") or 1)
        if any(node.get("data-source") != original_file or str(node.get("data-page")) != source_page for node in nodes):
            issue("broken_source_location_ids", bid)

        kind = block.get("content_type") or "paragraph"
        meta = block.get("metadata") or {}
        if kind in {"publication_metadata", "document_front", "author", "affiliation"} and not preserve_order:
            if any(node.get("data-section") not in {"publication_metadata", "unassigned-source"} for node in nodes):
                issue("misplaced_metadata_ids", bid)
        if kind == "equation":
            equation = next((node for node in nodes if "equation-block" in node.get("class", [])), None)
            formula = block.get("formula") or meta.get("formula")
            if equation is None or (formula and equation.get("data-formula") != json.dumps(formula)):
                issue("scientific_object_mismatch_ids", bid)
            elif meta.get("reconstruction") == "unresolved_formula" and (block.get("image_data") or meta.get("image_data")):
                if not equation.find("img"):
                    issue("scientific_object_mismatch_ids", bid)
            elif _normalized(equation.get_text()) != _normalized(block.get("text")):
                issue("scientific_object_mismatch_ids", bid)
        elif kind == "figure" and (block.get("image_data") or meta.get("image_data")):
            if not any(node.find("img") for node in nodes):
                issue("scientific_object_mismatch_ids", bid)
        elif kind in {"table", "table_caption"} and (meta.get("table_cells") or block.get("table_cells")):
            table = next((node for node in nodes if node.name == "table"), None)
            expected = meta.get("table_cells") or block["table_cells"]
            if table is None or len(table.find_all("tr")) != len(expected):
                issue("scientific_object_mismatch_ids", bid)
                continue
            for source_row, output_row in zip(expected, table.find_all("tr")):
                cells = output_row.find_all(["td", "th"], recursive=False)
                for original, cell in zip(source_row, cells):
                    original = original if isinstance(original, dict) else {"text": original}
                    value = _normalized(original.get("text"))
                    rendered = _normalized(cell.get_text(" ", strip=True))
                    compact = _normalized(cell.get_text())
                    if value not in {rendered, compact} or any(
                            _positive_int(original.get(axis)) != _positive_int(cell.get(axis)) for axis in ("colspan", "rowspan")):
                        issue("scientific_object_mismatch_ids", bid)
                if len(cells) < len(source_row) or any(cell.get_text(strip=True) for cell in cells[len(source_row):]):
                    issue("scientific_object_mismatch_ids", bid)
        elif kind in {"paragraph", "list", "ocr_text"} and not any(
                meta.get(key) for key in ("inline_marks", "discretionary_hyphens", "source_links")):
            original = _normalized(block.get("text"))
            rendered = " ".join(_normalized(node.get_text(" ", strip=True)) for node in nodes)
            if original != rendered:
                issue("text_mismatch_ids", bid)
                if numeric.findall(original) != numeric.findall(rendered):
                    issue("numerical_mismatch_ids", bid)

    headings = [node["data-section-id"] for node in soup.select("h2[data-section-id]")]
    if not preserve_order:
        for section, count in Counter(headings).items():
            if count > 1:
                issue("duplicate_section_ids", section)
    ledger.update(findings)
    ledger["ok"] = ledger["ok"] and not findings
    return ledger
