"""PyMuPDF-powered PDF extractor preserving blocks, font typography, coords, tables, and image metadata."""

from __future__ import annotations

import base64
import hashlib
import os
import re
import statistics

try:
    import fitz
    PDF_OK = True
except ImportError:
    PDF_OK = False

from research_engine.document_text import clean_extraction
from research_engine.extraction.ocr_extractor import is_tesseract_available, ocr_pdf_page
from research_engine.extraction.pdf_layout import (
    LIGATURES,
    reading_order,
    separate_publication_material,
)
from research_engine.extraction.table_image_extractor import CAPTION_FIG_RE, CAPTION_TBL_RE
from research_engine.extraction.native_objects import (
    algorithm_rows,
    banded_table_grid,
    page_glyphs,
    table_grid,
)
from research_engine.extraction.pdf_formula import display_formula
from research_engine.extraction.pdf_regions import scientific_regions
from research_engine.structuring.native_math import formula_text
from research_engine.intelligence.heading_detector import (
    KNOWN_HEADING_ALIASES,
    match_heading_role,
    normalize_heading_text,
)


def _cluster_drawing_figures(page, drawings, table_rects, text_blocks):
    """Cluster non-table vector drawing boxes into candidate figure regions."""
    pw, ph = float(page.rect.width), float(page.rect.height)
    link_rects = []
    try:
        link_rects = [fitz.Rect(lk["from"]) for lk in (page.get_links() or []) if lk.get("from")]
    except Exception:
        link_rects = []

    raw_rects = []
    for d in drawings or []:
        r = d.get("rect")
        if not r:
            continue
        rect = fitz.Rect(r)
        # Skip off-page bleed/sidebar gradient slices and background hairline rules
        if rect.x0 < -1.0 or rect.x1 > pw + 1.0:
            continue
        if rect.height <= 0.8 and rect.width > 60 and d.get("color") is None:
            fill = d.get("fill")
            if isinstance(fill, (tuple, list)) and len(fill) >= 3 and min(fill[:3]) > 0.7:
                continue
        is_thin = rect.height <= 1.8 or rect.width <= 1.8
        if rect.is_empty or rect.width < 1 or rect.height < 1:
            # Lines have width or height near 0; pad slightly if >= 12pt long
            if max(rect.width, rect.height) < 12:
                continue
            rect = fitz.Rect(rect.x0 - 1, rect.y0 - 1, rect.x1 + 1, rect.y1 + 1)
        if rect.width > pw * 0.92 and rect.height > ph * 0.85:
            continue
        # Skip hyperlink underlines overlaid on running text/references
        if is_thin and link_rects and any((lr + (-2, -2, 2, 4)).intersects(rect) for lr in link_rects):
            continue
        # Skip rules inside (or on the border of) detected tables
        if any(((tr + (-8, -8, 8, 8)) & rect).get_area() > rect.get_area() * 0.5 for tr in table_rects):
            continue
        raw_rects.append((rect, is_thin))

    clusters: list[tuple[fitz.Rect, int, int]] = []
    for rect, is_thin in raw_rects:
        padded = rect + (-5, -5, 5, 5)
        merged_idx = None
        for idx, (crect, cnt, non_thin_cnt) in enumerate(clusters):
            if (crect + (-5, -5, 5, 5)).intersects(padded):
                clusters[idx] = (crect | rect, cnt + 1, non_thin_cnt + (0 if is_thin else 1))
                merged_idx = idx
                break
        if merged_idx is None:
            clusters.append((rect, 1, 0 if is_thin else 1))

    # Iteratively merge overlapping clusters
    changed = True
    while changed:
        changed = False
        new_clusters = []
        used = set()
        for i, (ri, ci, nti) in enumerate(clusters):
            if i in used:
                continue
            cur_r, cur_c, cur_nt = ri, ci, nti
            for j in range(i + 1, len(clusters)):
                if j in used:
                    continue
                rj, cj, ntj = clusters[j]
                if (cur_r + (-5, -5, 5, 5)).intersects(rj + (-5, -5, 5, 5)):
                    cur_r = cur_r | rj
                    cur_c += cj
                    cur_nt += ntj
                    used.add(j)
                    changed = True
            new_clusters.append((cur_r, cur_c, cur_nt))
        clusters = new_clusters

    figures = []
    for rect, count, non_thin_count in clusters:
        if count < 2 and rect.width < 120:
            continue
        if rect.width < 28 or rect.height < 20:
            continue
        # Ignore clusters made solely of stacked horizontal underlines without non-thin shapes
        if non_thin_count == 0 and count < 4:
            continue
        # Exclude pure thin horizontal rule stacks (like formula bars)
        if rect.height < 24 and count <= 2:
            continue
        # Skip drawing clusters sitting vertically inside a detected table row band (overhanging table rules)
        if any(
            rect.y0 >= tr.y0 - 8 and rect.y1 <= tr.y1 + 8
            and min(rect.x1, tr.x1 + 160) > max(rect.x0, tr.x0 - 160)
            for tr in table_rects
        ):
            continue
        clipped = rect & page.rect
        # Never swallow a figure_caption inside a figure frame; trim the bottom above the caption.
        for tb in text_blocks or []:
            if tb.get("element_kind") != "figure_caption":
                continue
            cx0, cy0, cx1, cy1 = tb["bbox"]
            if (
                clipped.y0 < cy0 < clipped.y1
                and cy1 >= clipped.y1 - 24
                and min(clipped.x1, cx1) > max(clipped.x0, cx0)
            ):
                clipped = fitz.Rect(clipped.x0, clipped.y0, clipped.x1, max(clipped.y0 + 10, cy0 - 2))
        if clipped.height >= 20 and clipped.width >= 28:
            figures.append(clipped)
    return figures


def _text_elements(page, page_idx: int, filename: str = "document.pdf", font_sizes: list[float] | None = None) -> list[dict]:
    """Extract text elements from a PDF page, splitting horizontally separated column fragments."""
    p_dict = page.get_text("dict", flags=fitz.TEXTFLAGS_DICT & ~fitz.TEXT_PRESERVE_IMAGES) or {}
    out: list[dict] = []
    for b in p_dict.get("blocks", []):
        if b.get("type") != 0:
            continue
        raw_lines = [ln for ln in b.get("lines", []) if any((sp.get("text") or "").strip() for sp in ln.get("spans", []))]
        if not raw_lines:
            continue
        line_groups: list[list[dict]] = []
        for ln in raw_lines:
            lb = ln.get("bbox") or b.get("bbox")
            placed = False
            for grp in line_groups:
                gx0 = min((g.get("bbox") or lb)[0] for g in grp)
                gx1 = max((g.get("bbox") or lb)[2] for g in grp)
                if min(gx1, lb[2]) >= max(gx0, lb[0]) - 18:
                    grp.append(ln)
                    placed = True
                    break
            if not placed:
                line_groups.append([ln])

        for grp in line_groups:
            gx0 = min((ln.get("bbox") or b.get("bbox"))[0] for ln in grp)
            gy0 = min((ln.get("bbox") or b.get("bbox"))[1] for ln in grp)
            gx1 = max((ln.get("bbox") or b.get("bbox"))[2] for ln in grp)
            gy1 = max((ln.get("bbox") or b.get("bbox"))[3] for ln in grp)
            bbox = (gx0, gy0, gx1, gy1)
            lines_text: list[str] = []
            block_sizes: list[float] = []
            bold_chars = 0
            italic_chars = 0
            total_chars = 0
            block_fonts: set[str] = set()
            source_lines_raw: list[str] = []
            prev_ln_bbox = None
            for ln in grp:
                spans_txt: list[str] = []
                for sp in ln.get("spans", []):
                    stxt = (sp.get("text") or "").translate(LIGATURES)
                    if not stxt:
                        continue
                    spans_txt.append(stxt)
                    sz = float(sp.get("size") or 11.0)
                    block_sizes.append(sz)
                    if font_sizes is not None:
                        font_sizes.append(sz)
                    stripped_len = len(stxt.strip())
                    total_chars += stripped_len
                    flags = int(sp.get("flags") or 0)
                    fname = str(sp.get("font") or "").lower()
                    if fname:
                        block_fonts.add(str(sp.get("font") or ""))
                    if (flags & 16) or "bold" in fname or "black" in fname or fname.endswith(("bo", "-b", "_b")):
                        bold_chars += stripped_len
                    if (flags & 2) or "italic" in fname or "oblique" in fname or fname.endswith(("it", "bo")):
                        italic_chars += stripped_len
                joined_ln = "".join(spans_txt).strip()
                if joined_ln:
                    source_lines_raw.append(joined_ln)
                    lb = ln.get("bbox") or bbox
                    if (
                        lines_text
                        and prev_ln_bbox is not None
                        and abs(lb[1] - prev_ln_bbox[1]) <= 3.5
                        and lb[0] >= prev_ln_bbox[2] - 4.0
                    ):
                        lines_text[-1] = lines_text[-1] + " " + joined_ln
                        prev_ln_bbox = (prev_ln_bbox[0], min(prev_ln_bbox[1], lb[1]), max(prev_ln_bbox[2], lb[2]), max(prev_ln_bbox[3], lb[3]))
                    else:
                        lines_text.append(joined_ln)
                        prev_ln_bbox = lb

            para_txt = "\n".join(lines_text).strip()
            if not para_txt:
                continue
            avg_size = statistics.mean(block_sizes) if block_sizes else 11.0
            is_bold = (bold_chars / max(1, total_chars)) >= 0.65
            is_italic = (italic_chars / max(1, total_chars)) >= 0.65
            kind = "text"
            if CAPTION_FIG_RE.match(para_txt):
                kind = "figure_caption"
            elif CAPTION_TBL_RE.match(para_txt):
                kind = "table_caption"
            elif len(lines_text) <= 2 and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_()]*\s*=\s*[^=\n]+", para_txt) and not re.search(r"\b(?:to|and|or|for|of|the|with|from|in)\b", para_txt, re.I):
                kind = "equation"
            out.append({
                "text": para_txt,
                "filename": filename,
                "page": page_idx,
                "avg_font_size": round(avg_size, 2),
                "is_bold": is_bold,
                "is_italic": is_italic,
                "bbox": tuple(round(float(v), 1) for v in bbox),
                "element_kind": kind,
                "pdf_layout": True,
                "_fonts": block_fonts,
                "_source_lines": source_lines_raw,
            })
    return out


_MATH_FRAG_RE = re.compile(r"[\uf8eb-\uf8f8\r∑⋃√∫\x02]|6{4,}|7{4,}|^[A-Za-z_][A-Za-z0-9_()]*\s*[=¼]\s*|^ð\d+Þ$")


def _is_math_candidate(blk: dict, body_font: float = 10.5) -> bool:
    kind = blk.get("element_kind")
    txt = str(blk.get("text") or "").strip()
    if not txt or len(txt) > 120:
        return False
    if re.search(r"https?://|doi\.org", txt, re.I):
        return False
    if kind == "equation":
        return True
    if kind != "text":
        return False
    if blk.get("is_bold") and re.match(r"^(?:\d+(?:\.\d+)*|[IVXLCDM]+)\.?\s+[A-Za-z]", txt):
        return False
    # Ignore numbered prose/list bullets that contain full English sentences
    if re.match(r"^\d+[.)]\s+", txt) and len(re.findall(r"\b[a-z]{3,}\b", txt)) >= 3:
        return False
    fonts = blk.get("_fonts") or set()
    if len(re.findall(r"\b[a-z]{3,}\b", txt)) >= 4 and not re.search(r"6{4,}|7{4,}|\x02", txt) and not any(f.startswith("AdvP4C4E") for f in fonts):
        return False
    if any(f.startswith(("CMEX", "CMSY", "AdvP4C4E")) for f in fonts):
        return True
    if _MATH_FRAG_RE.search(txt):
        return True
    lines = [ln for ln in txt.splitlines() if ln.strip()]
    if len(lines) <= 4 and len(txt.split()) <= 8 and float(blk.get("avg_font_size") or body_font) <= body_font * 0.85:
        if any(ch in txt for ch in "=+-/()[]{}0123456789") or re.fullmatch(r"[A-Za-z0-9_.\s]+", txt):
            return True
    return False


def _has_math_structure(tree) -> bool:
    if not isinstance(tree, list) or not tree:
        return False
    kind = tree[0]
    if kind in ("fraction", "root", "limits", "script"):
        return True
    if kind == "text":
        return len(tree) > 1 and str(tree[1]) in ("=", "∑", "⋃", "√", "∈", "≤", "≥", "∫", "−", "‖")
    return any(_has_math_structure(child) for child in tree[1:])


def _display_equations(page, page_idx: int, blocks: list[dict], drawings: list[dict], glyph_loader, filename: str = "document.pdf", excluded_rects: list | None = None) -> None:
    """Cluster display math & unresolved matrix fragments into structured equations in-place."""
    if not blocks:
        return
    pw = float(page.rect.width)
    try:
        link_rects = [fitz.Rect(lk["from"]) for lk in (page.get_links() or []) if lk.get("from")]
    except Exception:
        link_rects = []
    box_rects = [
        fitz.Rect(d["rect"])
        for d in (drawings or [])
        if d.get("rect") and d["rect"].width > 8 and d["rect"].height > 8
    ]
    # 1. Identify fraction/radical rules that may bind nearby text/math blocks
    frac_rules = []
    for d in (drawings or []):
        r = d.get("rect")
        if not r or not (3 <= r.width <= pw * 0.65) or r.height > 1.2:
            continue
        rr = fitz.Rect(r)
        if link_rects and any((lr + (-2, -2, 2, 4)).intersects(rr) for lr in link_rects):
            continue
        if excluded_rects and any((er + (-4, -4, 4, 4)).intersects(rr) for er in excluded_rects):
            continue
        # Exclude connector lines touching figure boxes
        if box_rects and any(
            (abs(rr.x0 - br.x1) <= 2 or abs(rr.x1 - br.x0) <= 2)
            and br.y0 - 2 <= rr.y0 <= br.y1 + 2
            for br in box_rects
        ):
            continue
        frac_rules.append(rr)

    def rule_binds(blk: dict) -> list[int]:
        txt = str(blk.get("text") or "").strip()
        if re.search(r"https?://|doi\.org", txt, re.I):
            return []
        if blk.get("is_bold") and len(txt.split()) >= 2 and not any(ch in txt for ch in "=+-/∑√"):
            return []
        bx0, by0, bx1, by1 = blk["bbox"]
        hits = []
        for idx_r, rr in enumerate(frac_rules):
            if min(bx1, rr.x1 + 12) >= max(bx0, rr.x0 - 12) and rr.y0 - 22 <= by1 and by0 <= rr.y1 + 22:
                hits.append(idx_r)
        return hits

    cand_indices = [
        i for i, b in enumerate(blocks)
        if _is_math_candidate(b) or (
            b.get("element_kind") == "text"
            and len(b.get("text", "")) <= 60
            and not re.search(r"\b(?:References|Introduction|Abstract|Discussion|Conclusion|Preprocessing)\b", b.get("text", ""), re.I)
            and rule_binds(b)
        )
    ]
    if not cand_indices:
        return

    # Group candidate indices by vertical/horizontal proximity or shared fraction rules
    groups: list[list[int]] = []
    for idx in cand_indices:
        b = blocks[idx]
        bx0, by0, bx1, by1 = b["bbox"]
        brules = set(rule_binds(b))
        matched = []
        for g_idx, grp in enumerate(groups):
            for other_i in grp:
                ob = blocks[other_i]
                ox0, oy0, ox1, oy1 = ob["bbox"]
                orules = set(rule_binds(ob))
                same_col = (min(bx1, ox1) >= max(bx0, ox0) - 160)
                vert_close = (max(by0, oy0) - min(by1, oy1) <= 13.5)
                if (brules & orules) or (same_col and vert_close):
                    # Ensure no non-candidate prose block separates them vertically in same column
                    lo_y, hi_y = min(by0, oy0), max(by1, oy1)
                    blocked = any(
                        j not in cand_indices
                        and blocks[j].get("element_kind") in ("text", "heading", "table", "figure", "algorithm")
                        and lo_y + 2 < blocks[j]["bbox"][1] and blocks[j]["bbox"][3] < hi_y - 2
                        and min(blocks[j]["bbox"][2], max(bx1, ox1)) > max(blocks[j]["bbox"][0], min(bx0, ox0))
                        and len(blocks[j].get("text", "").split()) >= 6
                        for j in range(len(blocks))
                    )
                    if not blocked:
                        matched.append(g_idx)
                        break
        if not matched:
            groups.append([idx])
        else:
            first_g = matched[0]
            groups[first_g].append(idx)
            for other_g in reversed(matched[1:]):
                groups[first_g].extend(groups[other_g])
                del groups[other_g]

    glyphs = None
    remove_indices: set[int] = set()
    replacements: list[tuple[int, dict]] = []

    for grp in groups:
        grp = sorted(set(grp))
        grp_blocks = [blocks[i] for i in grp]
        x0 = min(b["bbox"][0] for b in grp_blocks)
        y0 = min(b["bbox"][1] for b in grp_blocks)
        x1 = max(b["bbox"][2] for b in grp_blocks)
        y1 = max(b["bbox"][3] for b in grp_blocks)
        rect = fitz.Rect(x0 - 1.5, y0 - 1.5, x1 + 1.5, y1 + 1.5) & page.rect
        has_rules = any(rule_binds(b) for b in grp_blocks)
        has_special = any(
            _MATH_FRAG_RE.search(b.get("text", ""))
            or any(f.startswith(("CMEX", "CMSY", "AdvP4C4E")) for f in (b.get("_fonts") or ()))
            for b in grp_blocks
        )
        if len(grp_blocks) == 1 and not has_rules and not has_special:
            # Keep simple single-line equations (e.g., y = 2x + 1) as-is without calling display_formula
            continue

        if glyphs is None:
            glyphs = glyph_loader() if callable(glyph_loader) else (glyph_loader or [])
        tree = display_formula(glyphs, rect, drawings)
        if tree is not None and _has_math_structure(tree):
            remove_indices.update(grp)
            replacements.append((grp[0], {
                "text": formula_text(tree),
                "filename": grp_blocks[0].get("filename") or filename,
                "page": page_idx,
                "avg_font_size": grp_blocks[0].get("avg_font_size", 10.0),
                "is_bold": False,
                "bbox": tuple(round(float(v), 1) for v in (rect.x0, rect.y0, rect.x1, rect.y1)),
                "element_kind": "equation",
                "formula": tree,
                "reconstruction": "native_formula",
                "pdf_layout": True,
            }))
        elif len(grp_blocks) >= 4 or any(
            re.search(r"6{4,}|7{4,}|\x02|[∫⎛⎜⎝⎡⎢⎣⎧⎨⎩⎫⎬⎭]", b.get("text", ""))
            or any(f.startswith("AdvP4C4E") for f in (b.get("_fonts") or ()))
            for b in grp_blocks
        ):
            # Unresolved complex formula / matrix: preserve every original fragment & page crop
            try:
                clip = (rect + (-2, -2, 2, 2)) & page.rect
                png_bytes = page.get_pixmap(clip=clip, dpi=144).tobytes("png")
                img_uri = "data:image/png;base64," + base64.b64encode(png_bytes).decode("ascii")
            except Exception:
                img_uri = ""
            remove_indices.update(grp)
            fragments = [
                {"text": ln.strip(), "bbox": b["bbox"]}
                for b in grp_blocks
                for ln in (b.get("_source_lines") or str(b.get("text") or "").splitlines())
                if ln.strip()
            ] or [{"text": b["text"], "bbox": b["bbox"]} for b in grp_blocks]
            replacements.append((grp[0], {
                "text": "\n".join(b["text"] for b in grp_blocks),
                "filename": grp_blocks[0].get("filename") or filename,
                "page": page_idx,
                "avg_font_size": grp_blocks[0].get("avg_font_size", 10.0),
                "is_bold": False,
                "bbox": tuple(round(float(v), 1) for v in (rect.x0, rect.y0, rect.x1, rect.y1)),
                "element_kind": "equation",
                "reconstruction": "unresolved_formula",
                "source_fragments": fragments,
                "review_reason": "Complex formula or matrix structure; verify against original source.",
                "image_data": img_uri,
                "pdf_layout": True,
            }))

    if replacements:
        rep_map = dict(replacements)
        new_blocks = []
        for idx, blk in enumerate(blocks):
            if idx in rep_map:
                new_blocks.append(rep_map[idx])
            elif idx not in remove_indices:
                new_blocks.append(blk)
        blocks[:] = new_blocks


def page_image(page, images, info, drawings):
    """Reuse an untransformed full-page JPEG. Render composite pages including annotations."""
    rect = page.rect
    if (len(images) == len(info) == 1 and not page.rotation and not drawings
            and not page.first_annot and not page.first_widget and not images[0][1]
            and images[0][8] == "DCTDecode" and info[0].get("colorspace") in (1, 3)
            and not info[0].get("has-mask") and not page.get_xobjects()):
        transform = info[0].get("transform", ())
        expected = (rect.width, 0, 0, rect.height, rect.x0, rect.y0)
        if (len(transform) == 6 and all(abs(a-b) < .1 for a,b in zip(transform, expected))
                and page.parent.xref_get_key(images[0][0], "Decode")[0] == "null"
                and not re.search(rb"\b(?:W|gs)\b", page.read_contents())):
            raw = page.parent.xref_stream_raw(images[0][0])
            if raw and raw.startswith(b"\xff\xd8") and len(raw) <= 4 * 1024**2:
                return "data:image/jpeg;base64," + base64.b64encode(raw).decode("ascii")
    scale = min(2.25, (4_000_000 / max(1, rect.get_area())) ** .5)
    pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False)
    raw = pix.tobytes("jpeg", jpg_quality=90)
    return "data:image/jpeg;base64," + base64.b64encode(raw).decode("ascii")


def _scan_blocks(page, images, info, drawings, filename, page_idx, warnings):
    uri = page_image(page, images, info, drawings)
    text, warning = ocr_pdf_page(page)
    common = dict(filename=filename, page=page_idx, avg_font_size=10.0, is_bold=False,
                  bbox=tuple(page.rect), pdf_layout=True)
    blocks = [dict(common, text="", element_kind="figure", image_data=uri,
                   review_reason="Image-only PDF page. Check the original before using OCR text.")]
    if text:
        blocks[0]["source_only"] = True
        blocks.append(dict(common, text=text, element_kind="ocr_text"))
    else:
        warnings.append(f"Page {page_idx} has no text layer. The original page image is available for review. "
                        "Handwriting recognition is unavailable. Use Preview original to review or transcribe it.")
    if warning and warning not in warnings:
        warnings.append(warning)
    return blocks


def extract_pdf(file_bytes: bytes | os.PathLike, filename: str = "document.pdf", page_budget=None, progress=None) -> dict:
    """
    Extract rich page-aware blocks, detected tables, vector/raster figures, equations,
    typography hints, reading order, and scanned-page images.
    """
    if not PDF_OK:
        return {"ok": False, "error": "PyMuPDF (fitz) is not installed.", "elements": [], "warnings": []}

    elements: list[dict] = []
    warnings: list[str] = []
    pages_list: list[dict] = []
    font_sizes: list[float] = []

    try:
        doc = (fitz.open(file_bytes, filetype="pdf") if isinstance(file_bytes, os.PathLike)
               else fitz.open(stream=file_bytes, filetype="pdf"))
    except Exception:
        return {
            "ok": False,
            "error": f"Unable to parse PDF '{filename}'. The file may be corrupted or encrypted.",
            "elements": [],
            "warnings": [],
        }

    try:
        if getattr(doc, "is_encrypted", False):
            return {
                "ok": False,
                "error": f"PDF '{filename}' is password-protected or encrypted.",
                "elements": [],
                "warnings": [],
            }

        if page_budget is not None:
            try:
                _budget = int(page_budget)
            except (TypeError, ValueError):
                _budget = None
            if _budget is not None:
                if _budget < 1:
                    doc.close()
                    return {"ok": False, "error": f"PDF page limit exceeded for '{filename}': no pages remaining in batch budget.", "elements": [], "warnings": []}
                page_count = doc.page_count
                if page_count > _budget:
                    doc.close()
                    return {"ok": False, "error": f"PDF page limit exceeded for '{filename}': {page_count} pages > {_budget} allowed.", "elements": [], "warnings": []}

        # Normal pages each get a unit, plus a shared allowance for oversized
        # media, numerous objects and dense vector pages. Keep explicit operator limits.
        setting = os.getenv("RESEARCH_PDF_WORK_UNITS", "auto")
        work_budget = int(setting) if setting.isdigit() else doc.page_count * 4 + 32
        work_used = 0
        image_chars = 0
        image_limit = int(os.getenv("RESEARCH_JOB_RESULT_MB", "16")) * 1024**2
        pages_for_layout: list[tuple[float, float, list[dict]]] = []
        image_count = table_count = scanned_pages = 0

        for page_idx, page in enumerate(doc, start=1):
            if progress:
                progress("Reading PDF", page=page_idx, pages=doc.page_count)
            imgs = page.get_images(full=True) or []
            area = page.rect.get_area()
            pixels = sum(im[2] * im[3] for im in imgs)
            work_used += max(1, round(area / 500000)) + (pixels + 3999999)//4000000 + len(imgs)//8
            if work_used > work_budget or pixels > 64_000_000 or area > 12_000_000:
                return {"ok":False, "error":f"PDF processing budget exceeded at page {page_idx}. "
                        "Reduce the resolution of large images or split the PDF at this page.",
                        "elements":[], "warnings":[]}

            drawings = page.get_drawings() or []
            work_used += len(drawings)//500
            if work_used > work_budget:
                return {"ok":False, "error":f"PDF processing budget exceeded at page {page_idx}. "
                        "Simplify vector graphics or split the PDF here.", "elements":[], "warnings":[]}
            page_text = _text_elements(page, page_idx, filename=filename, font_sizes=font_sizes)
            img_infos = page.get_image_info() or []
            if not page_text and (img_infos or drawings or page.first_annot):
                # An image-only page can also be made of tiles or pen strokes.
                # Keep one visual, never a second copy of every component.
                image_count += len(img_infos)
                scanned_pages += 1
                try:
                    blocks = _scan_blocks(page, imgs, img_infos, drawings, filename, page_idx, warnings)
                except Exception:
                    return {"ok":False, "error":f"Could not preserve page {page_idx}. Re-save the PDF and retry.",
                            "elements":[], "warnings":[]}
                image_chars += len(blocks[0]["image_data"])
                if image_chars > image_limit:
                    return {"ok":False, "error":f"Page images exceed the result budget at page {page_idx}. "
                            "Split the PDF here or use a searchable PDF.", "elements":[], "warnings":[]}
                pages_for_layout.append((float(page.rect.width), float(page.rect.height), blocks))
                fitz.TOOLS.store_shrink(100)
                continue
            page_text_blocks: list[dict] = []
            page_table_blocks: list[dict] = []
            table_rects: list[fitz.Rect] = []

            # 1. Extract tables first so prose inside table cells is not duplicated
            if drawings and hasattr(page, "find_tables"):
                try:
                    found_tabs = page.find_tables()
                    for tab in getattr(found_tabs, "tables", []):
                        rows = tab.extract() or []
                        non_empty_rows = [
                            [re.sub(r"\s+", " ", str(c or "").strip()) for c in r]
                            for r in rows
                            if any(str(c or "").strip() for c in r)
                        ]
                        if len(non_empty_rows) >= 2:
                            table_count += 1
                            trect = fitz.Rect(tab.bbox) if getattr(tab, "bbox", None) else None
                            if trect:
                                table_rects.append(trect)
                            md_lines = [
                                "| " + " | ".join(non_empty_rows[0]) + " |",
                                "| " + " | ".join("---" for _ in non_empty_rows[0]) + " |",
                            ]
                            for r in non_empty_rows[1:]:
                                padded = (r + [""] * len(non_empty_rows[0]))[: len(non_empty_rows[0])]
                                md_lines.append("| " + " | ".join(padded) + " |")
                            md_table = "\n".join(md_lines)
                            page_table_blocks.append({
                                "text": md_table,
                                "filename": filename,
                                "page": page_idx,
                                "avg_font_size": 10.0,
                                "is_bold": False,
                                "bbox": tuple(round(float(v), 1) for v in tab.bbox) if getattr(tab, "bbox", None) else (0.0, 0.0, 0.0, 0.0),
                                "element_kind": "table",
                                "rows": non_empty_rows,
                                "table_cells": [[{"text": c} for c in r] for r in non_empty_rows],
                                "pdf_layout": True,
                            })
                except Exception:
                    pass

            # 2. Extract text blocks, splitting horizontally separated column fragments
            page_text_blocks = [
                tb for tb in page_text
                if not any(
                    (tr & fitz.Rect(tb["bbox"])).get_area() > max(1.0, fitz.Rect(tb["bbox"]).get_area()) * 0.55
                    for tr in table_rects
                )
            ]

            # 2b. Protect horizontal-rule academic tables & boxed algorithms
            glyphs_cache = None

            def get_glyphs():
                nonlocal glyphs_cache
                if glyphs_cache is None:
                    glyphs_cache = page_glyphs(page)
                return glyphs_cache

            try:
                sci_regions = scientific_regions(page, page_text_blocks, drawings)
            except Exception:
                sci_regions = []
            non_figure_rects = list(table_rects)
            for srect, skind, _scap in sci_regions:
                non_figure_rects.append(srect)
                if skind == "algorithm":
                    alg_lines = algorithm_rows(get_glyphs(), srect)
                    if alg_lines:
                        page_table_blocks.append({
                            "text": "\n".join(ln["text"] for ln in alg_lines),
                            "filename": filename,
                            "page": page_idx,
                            "avg_font_size": 10.0,
                            "is_bold": False,
                            "bbox": tuple(round(float(v), 1) for v in (srect.x0, srect.y0, srect.x1, srect.y1)),
                            "element_kind": "algorithm",
                            "source_lines": alg_lines,
                            "preserve_lines": True,
                            "pdf_layout": True,
                        })
                        page_text_blocks = [
                            tb for tb in page_text_blocks
                            if (srect & fitz.Rect(tb["bbox"])).get_area() <= max(1.0, fitz.Rect(tb["bbox"]).get_area()) * 0.55
                        ]
                    continue
                if skind != "table":
                    continue
                already_tab = any((fitz.Rect(tb["bbox"]) & srect).get_area() > max(1.0, srect.get_area()) * 0.35 for tb in page_table_blocks if tb.get("bbox"))
                table_rects.append(srect)
                if already_tab:
                    continue
                grid = table_grid(get_glyphs(), srect) or banded_table_grid(get_glyphs(), srect, drawings)
                if grid:
                    table_count += 1
                    rows_flat: list[list[str]] = []
                    for row in grid:
                        flat: list[str] = []
                        for cell in row:
                            cs = max(1, int(cell.get("colspan") or 1))
                            flat.append(re.sub(r"\s+", " ", str(cell.get("text") or "").strip()))
                            flat.extend([""] * (cs - 1))
                        rows_flat.append(flat)
                    max_w = max((len(r) for r in rows_flat), default=1)
                    norm_rows = [(r + [""] * max_w)[:max_w] for r in rows_flat]
                    md_lines = [
                        "| " + " | ".join(norm_rows[0]) + " |",
                        "| " + " | ".join("---" for _ in norm_rows[0]) + " |",
                    ]
                    for r in norm_rows[1:]:
                        md_lines.append("| " + " | ".join(r) + " |")
                    page_table_blocks.append({
                        "text": "\n".join(md_lines),
                        "filename": filename,
                        "page": page_idx,
                        "avg_font_size": 10.0,
                        "is_bold": False,
                        "bbox": tuple(round(float(v), 1) for v in (srect.x0, srect.y0, srect.x1, srect.y1)),
                        "element_kind": "table",
                        "rows": norm_rows,
                        "table_cells": grid,
                        "pdf_layout": True,
                    })
                    page_text_blocks = [
                        tb for tb in page_text_blocks
                        if tb.get("element_kind") != "text"
                        or (srect & fitz.Rect(tb["bbox"])).get_area() <= max(1.0, fitz.Rect(tb["bbox"]).get_area()) * 0.55
                    ]
                    continue
                if hasattr(page, "find_tables"):
                    try:
                        sub_tabs = page.find_tables(
                            clip=(srect + (-2, -2, 2, 2)) & page.rect,
                            vertical_strategy="text",
                            horizontal_strategy="text",
                        )
                        for tab in getattr(sub_tabs, "tables", []):
                            rows = tab.extract() or []
                            non_empty_rows = [
                                [re.sub(r"\s+", " ", str(c or "").strip()) for c in r]
                                for r in rows
                                if any(str(c or "").strip() for c in r)
                            ]
                            if len(non_empty_rows) >= 2:
                                table_count += 1
                                md_lines = [
                                    "| " + " | ".join(non_empty_rows[0]) + " |",
                                    "| " + " | ".join("---" for _ in non_empty_rows[0]) + " |",
                                ]
                                for r in non_empty_rows[1:]:
                                    padded = (r + [""] * len(non_empty_rows[0]))[: len(non_empty_rows[0])]
                                    md_lines.append("| " + " | ".join(padded) + " |")
                                page_table_blocks.append({
                                    "text": "\n".join(md_lines),
                                    "filename": filename,
                                    "page": page_idx,
                                    "avg_font_size": 10.0,
                                    "is_bold": False,
                                    "bbox": tuple(round(float(v), 1) for v in (srect.x0, srect.y0, srect.x1, srect.y1)),
                                    "element_kind": "table",
                                    "rows": non_empty_rows,
                                    "table_cells": [[{"text": c} for c in r] for r in non_empty_rows],
                                    "pdf_layout": True,
                                })
                                page_text_blocks = [
                                    tb for tb in page_text_blocks
                                    if tb.get("element_kind") != "text"
                                    or (srect & fitz.Rect(tb["bbox"])).get_area() <= max(1.0, fitz.Rect(tb["bbox"]).get_area()) * 0.55
                                ]
                                break
                    except Exception:
                        pass

            # 2c. Cluster display equations & unresolved matrices from remaining text fragments
            _display_equations(page, page_idx, page_text_blocks, drawings, get_glyphs, filename=filename, excluded_rects=non_figure_rects)

            # 3. Extract vector drawing figures and pair with figure captions
            try:
                if img_infos:
                    img_infos = page.get_image_info(xrefs=True) or []
            except Exception:
                img_infos = []
            valid_raster_rects = []
            for inf in img_infos:
                ibbox = inf.get("bbox")
                if not ibbox:
                    continue
                rr = fitz.Rect(ibbox) & page.rect
                pw_px, ph_px = int(inf.get("width") or 0), int(inf.get("height") or 0)
                if not rr.is_empty and rr.width >= 36 and rr.height >= 28 and not (pw_px and ph_px and (pw_px < 48 or ph_px < 48)):
                    valid_raster_rects.append(rr)

            fig_rects = _cluster_drawing_figures(page, drawings, non_figure_rects, page_text_blocks)
            page_figure_blocks: list[dict] = []
            consumed_text_ids: set[int] = set()
            for frect in fig_rects:
                # If a drawing box simply frames an embedded raster figure, let step 4 extract the original raster image.
                wrapped_rasters = [rr for rr in valid_raster_rects if (frect & rr).get_area() >= rr.get_area() * 0.75]
                if len(wrapped_rasters) == 1:
                    rr = wrapped_rasters[0]
                    outside_text = any(
                        tb["element_kind"] == "text"
                        and (frect & fitz.Rect(tb["bbox"])).get_area() > max(1.0, fitz.Rect(tb["bbox"]).get_area()) * 0.55
                        and (rr & fitz.Rect(tb["bbox"])).get_area() < max(1.0, fitz.Rect(tb["bbox"]).get_area()) * 0.2
                        for tb in page_text_blocks
                    )
                    if not outside_text:
                        continue
                inside_texts = []
                for idx_tb, tb in enumerate(page_text_blocks):
                    if tb["element_kind"] != "text":
                        continue
                    tbrect = fitz.Rect(tb["bbox"])
                    if (frect & tbrect).get_area() > max(1.0, tbrect.get_area()) * 0.55:
                        inside_texts.append(tb["text"])
                        consumed_text_ids.add(idx_tb)
                clip = (frect + (-4, -4, 4, 4)) & page.rect
                try:
                    png_bytes = page.get_pixmap(clip=clip, dpi=144).tobytes("png")
                    img_uri = "data:image/png;base64," + base64.b64encode(png_bytes).decode("ascii")
                    digest = hashlib.sha1(png_bytes).hexdigest()[:16]
                except Exception:
                    img_uri = ""
                    digest = ""
                caption_blk = min(
                    (
                        tb for tb in page_text_blocks
                        if tb["element_kind"] == "figure_caption"
                        and not tb.get("_paired")
                        and 0 <= tb["bbox"][1] - frect.y1 <= 45
                        and min(frect.x1, tb["bbox"][2]) > max(frect.x0, tb["bbox"][0]) - 30
                    ),
                    key=lambda tb: abs(tb["bbox"][1] - frect.y1),
                    default=None,
                )
                fig_text_parts = list(inside_texts)
                cap_txt = ""
                review_reason = None
                if caption_blk:
                    caption_blk["_paired"] = True
                    cap_txt = caption_blk["text"]
                else:
                    review_reason = "Uncaptioned figure or diagram; review original placement."
                fig_blk = {
                    "text": "\n".join(fig_text_parts).strip(),
                    "filename": filename,
                    "page": page_idx,
                    "avg_font_size": 10.0,
                    "is_bold": False,
                    "bbox": tuple(round(float(v), 1) for v in (clip.x0, clip.y0, clip.x1, clip.y1)),
                    "element_kind": "figure",
                    "image_data": img_uri,
                    "asset_hash": digest,
                    "caption_text": cap_txt,
                    "pdf_layout": True,
                }
                if review_reason:
                    fig_blk["review_reason"] = review_reason
                page_figure_blocks.append(fig_blk)
                image_count += 1

            if consumed_text_ids:
                page_text_blocks = [tb for i, tb in enumerate(page_text_blocks) if i not in consumed_text_ids]

            # 4. Embedded raster images / OCR fallback for image-only pages
            if imgs:
                image_count += len(imgs)
            existing_fig_rects = [fitz.Rect(fb["bbox"]) for fb in page_figure_blocks if fb.get("bbox")]
            for inf in img_infos:
                ibbox = inf.get("bbox")
                if not ibbox:
                    continue
                rrect = fitz.Rect(ibbox) & page.rect
                pw_px = int(inf.get("width") or 0)
                ph_px = int(inf.get("height") or 0)
                # Ignore tiny UI/CC badge icons (e.g., 9x12pt icons)
                if rrect.is_empty or rrect.width < 36 or rrect.height < 28 or (pw_px and ph_px and (pw_px < 48 or ph_px < 48)):
                    continue
                if any((tr & rrect).get_area() > max(1.0, rrect.get_area()) * 0.45 for tr in table_rects):
                    continue
                if any((fr & rrect).get_area() > max(1.0, rrect.get_area()) * 0.4 for fr in existing_fig_rects):
                    continue
                clip = (rrect + (-2, -2, 2, 2)) & page.rect
                img_uri = ""
                digest = ""
                xref = inf.get("xref")
                if xref:
                    try:
                        ex = doc.extract_image(xref)
                        raw_img = ex.get("image") if isinstance(ex, dict) else None
                        ext = str((ex or {}).get("ext") or "png").lower()
                        if raw_img and ext in ("png", "jpeg", "jpg"):
                            if ex.get("smask"):
                                pix = fitz.Pixmap(doc, xref)
                                mask = fitz.Pixmap(doc, ex["smask"])
                                rgba = fitz.Pixmap(pix, mask)
                                raw_img = rgba.tobytes("png")
                                ext = "png"
                            mime = "image/jpeg" if ext in ("jpeg", "jpg") else f"image/{ext}"
                            img_uri = f"data:{mime};base64," + base64.b64encode(raw_img).decode("ascii")
                            digest = hashlib.sha1(raw_img).hexdigest()[:16]
                    except Exception:
                        img_uri = ""
                if not img_uri:
                    try:
                        png_bytes = page.get_pixmap(clip=clip, dpi=144).tobytes("png")
                        img_uri = "data:image/png;base64," + base64.b64encode(png_bytes).decode("ascii")
                        digest = hashlib.sha1(png_bytes).hexdigest()[:16]
                    except Exception:
                        img_uri = ""
                        digest = ""
                caption_blk = min(
                    (
                        tb for tb in page_text_blocks
                        if tb["element_kind"] == "figure_caption"
                        and not tb.get("_paired")
                        and (-35 <= tb["bbox"][1] - rrect.y1 <= 65 or -35 <= rrect.y0 - tb["bbox"][3] <= 35)
                        and min(rrect.x1, tb["bbox"][2]) > max(rrect.x0, tb["bbox"][0]) - 60
                    ),
                    key=lambda tb: min(abs(tb["bbox"][1] - rrect.y1), abs(rrect.y0 - tb["bbox"][3])),
                    default=None,
                )
                cap_txt = ""
                review_reason = None
                if caption_blk:
                    caption_blk["_paired"] = True
                    cap_txt = caption_blk["text"]
                else:
                    review_reason = "Uncaptioned figure or diagram; review original placement."
                fig_blk = {
                    "text": "",
                    "filename": filename,
                    "page": page_idx,
                    "avg_font_size": 10.0,
                    "is_bold": False,
                    "bbox": tuple(round(float(v), 1) for v in (clip.x0, clip.y0, clip.x1, clip.y1)),
                    "element_kind": "figure",
                    "image_data": img_uri,
                    "asset_hash": digest,
                    "caption_text": cap_txt,
                    "pdf_layout": True,
                }
                if review_reason:
                    fig_blk["review_reason"] = review_reason
                page_figure_blocks.append(fig_blk)
                existing_fig_rects.append(clip)

            page_blocks = [*page_text_blocks, *page_table_blocks, *page_figure_blocks]

            image_chars += sum(len(b.get("image_data") or "") for b in page_blocks)
            if image_chars > image_limit:
                return {"ok":False, "error":f"Figures exceed the result budget at page {page_idx}. "
                        "Split the PDF here or compress embedded images.", "elements":[], "warnings":[]}
            if imgs:
                fitz.TOOLS.store_shrink(100)

            # Split inline "Abstract: <content>" before layout classification so
            # separate_publication_material sees "Abstract" as opening_y.
            expanded_page_blocks: list[dict] = []
            for blk in page_blocks:
                if blk.get("element_kind") == "text":
                    inline_abs = re.match(r"^(abstract)\s*[:.—-]\s*(.+)$", blk.get("text", ""), re.I | re.S)
                    if inline_abs:
                        bx0, by0, bx1, by1 = blk["bbox"]
                        mid_y = round((by0 + by1) / 2.0, 1)
                        expanded_page_blocks.append({
                            **blk,
                            "text": "Abstract",
                            "bbox": (bx0, by0, bx1, mid_y),
                            "element_kind": "text",
                            "style_heading_hint": True,
                            "verified_heading": True,
                        })
                        expanded_page_blocks.append({
                            **blk,
                            "text": inline_abs.group(2).strip(),
                            "bbox": (bx0, mid_y, bx1, by1),
                            "element_kind": "text",
                        })
                        continue
                expanded_page_blocks.append(blk)

            ordered_blocks = reading_order(expanded_page_blocks, float(page.rect.width))
            pages_for_layout.append((float(page.rect.width), float(page.rect.height), ordered_blocks))

        body_median_font = statistics.median(font_sizes) if font_sizes else 11.0
        separate_publication_material(pages_for_layout, body_median_font)

        doc_title = ""
        doc_byline = ""
        raw_blocks: list[dict] = []
        current_role = ""
        top_heading_sizes = [
            b["avg_font_size"]
            for _, _, pblocks in pages_for_layout
            for b in pblocks
            if b.get("element_kind") == "text"
            and KNOWN_HEADING_ALIASES.get(normalize_heading_text(b["text"]))
        ]
        top_size_floor = min(top_heading_sizes) if top_heading_sizes else body_median_font * 1.18

        for page_idx, (_, _, pblocks) in enumerate(pages_for_layout, start=1):
            page_text_parts: list[str] = []
            for blk in pblocks:
                blk.pop("_paired", None)
                blk.pop("_fonts", None)
                blk.pop("_source_lines", None)
                kind = blk.get("element_kind", "text")
                txt = blk.get("text", "")
                if kind == "document_title" and not doc_title:
                    doc_title = txt
                elif kind == "document_front" and not doc_byline:
                    doc_byline = txt

                # Split inline "Abstract: <content>" into heading + paragraph
                if kind == "text":
                    inline_abs = re.match(r"^(abstract)\s*[:.—-]\s*(.+)$", txt, re.I | re.S)
                    if inline_abs:
                        abs_hd = {
                            **blk,
                            "text": "Abstract",
                            "element_kind": "heading",
                            "heading_level": 1,
                            "section_role": "abstract",
                            "style_heading_hint": True,
                            "verified_heading": True,
                        }
                        abs_body = {
                            **blk,
                            "text": inline_abs.group(2).strip(),
                            "element_kind": "text",
                        }
                        raw_blocks.extend([abs_hd, abs_body])
                        page_text_parts.extend(["Abstract", abs_body["text"]])
                        current_role = "abstract"
                        continue

                if kind == "text":
                    norm_h = normalize_heading_text(txt)
                    matched_role = match_heading_role(norm_h) if len(txt) <= 90 and "\n" not in txt else None
                    sz = float(blk.get("avg_font_size") or body_median_font)
                    is_short_line = len(txt) <= 90 and "\n" not in txt
                    if matched_role and (sz >= body_median_font * 1.05 or blk.get("is_bold") or re.match(r"^(?:\d+(?:\.\d+)*|[IVXLCDM]+)\.?\s+", txt)):
                        blk["element_kind"] = "heading"
                        blk["heading_level"] = 1 if sz >= top_size_floor - 0.5 else 2
                        blk["section_role"] = matched_role
                        blk["style_heading_hint"] = True
                        blk["verified_heading"] = True
                        current_role = matched_role
                    elif is_short_line and (sz >= body_median_font * 1.18 or ((blk.get("is_bold") or blk.get("is_italic")) and sz >= body_median_font * 1.04)):
                        blk["element_kind"] = "heading"
                        blk["heading_level"] = 1 if sz >= top_size_floor - 0.5 else 2
                        if current_role:
                            blk["section_role"] = current_role
                        blk["style_heading_hint"] = True
                        blk["verified_heading"] = True

                raw_blocks.append(blk)
                if txt and kind not in ("page_header", "page_footer", "publication_metadata"):
                    page_text_parts.append(txt)

            merged_page_text = "\n\n".join(page_text_parts).strip()
            if merged_page_text or any(b.get("image_data") for b in pblocks):
                pages_list.append({"page": page_idx, "text": merged_page_text})

        # Join wrapped reference continuation lines (hanging indents) while preserving source_rects.
        joined_blocks: list[dict] = []
        in_refs = False
        for blk in raw_blocks:
            if blk.get("element_kind") == "heading":
                in_refs = (blk.get("section_role") == "references")
                joined_blocks.append(blk)
                continue
            if (
                in_refs
                and blk.get("element_kind") == "text"
                and joined_blocks
                and joined_blocks[-1].get("element_kind") == "text"
                and joined_blocks[-1].get("page") == blk.get("page")
                and blk.get("bbox")
                and joined_blocks[-1].get("bbox")
                and float(blk["bbox"][0]) > float(joined_blocks[-1]["bbox"][0]) + 10.0
                and -2.0 <= float(blk["bbox"][1]) - float(joined_blocks[-1]["bbox"][3]) <= 12.0
            ):
                prev = joined_blocks[-1]
                prev["text"] = str(prev.get("text") or "") + "\n" + str(blk.get("text") or "")
                rects = prev.setdefault("source_rects", [tuple(prev["bbox"])])
                rects.append(tuple(blk["bbox"]))
                continue
            joined_blocks.append(blk)
        elements = joined_blocks

        if image_count > 0:
            warnings.append(
                f"{image_count} embedded figure/image(s) detected in '{filename}'."
            )
        if scanned_pages > 0 and not is_tesseract_available() and not any("no text layer" in w for w in warnings):
            warnings.append(
                f"{scanned_pages} page(s) appear image-only without an embedded text layer; "
                "Tesseract OCR is not installed in this environment."
            )
        if not pages_list and not elements:
            return {
                "ok": False,
                "error": f"No extractable text layer found in '{filename}' (scanned or image-only PDF).",
                "elements": [],
                "warnings": warnings,
            }

        return clean_extraction({
            "ok": True,
            "filename": filename,
            "text": "\n\n".join(p["text"] for p in pages_list if p["text"]),
            "pages": doc.page_count,
            "pages_list": pages_list,
            "elements": elements,
            "metadata": {
                "pdf_type": "image-only" if scanned_pages == doc.page_count else "mixed" if scanned_pages else "digital",
                "image_only_pages": scanned_pages,
                "title": doc_title,
                "byline": doc_byline,
                "pdf_layout": True,
            },
            "table_count": table_count,
            "image_count": image_count,
            "body_font_size": round(body_median_font, 2),
            "warnings": warnings,
        })
    finally:
        try:
            doc.close()
        except Exception:
            pass


def _rect_overlap(a, b):
    if not (isinstance(a, (tuple, list)) and isinstance(b, (tuple, list))):
        return False
    if len(a) < 4 or len(b) < 4:
        return False
    ax0, ay0, ax1, ay1 = (float(v) for v in a[:4])
    bx0, by0, bx1, by1 = (float(v) for v in b[:4])
    return ax0 < bx1 and bx0 < ax1 and ay0 < by1 and by0 < ay1


def _rect_area(r):
    if not (isinstance(r, (tuple, list))) or len(r) < 4:
        return 0.0
    try:
        return max(0.0, float(r[2]) - float(r[0])) * max(0.0, float(r[3]) - float(r[1]))
    except (TypeError, ValueError):
        return 0.0


def _join_body_fragments(blocks, tolerance=10):
    result = []
    for blk in blocks or []:
        new = dict(blk)
        bbox = new.get("bbox")
        if bbox is not None and "source_rects" not in new:
            new["source_rects"] = [tuple(bbox)]
        if not result:
            result.append(new)
            continue
        prev = result[-1]
        prev_bbox = prev.get("bbox")
        cur_bbox = new.get("bbox")
        same_page = new.get("page", prev.get("page")) == prev.get("page")
        is_continuation = (
            new.get("element_kind") == "text"
            and prev.get("element_kind") == "text"
            and same_page
            and prev_bbox is not None
            and cur_bbox is not None
            and float(cur_bbox[0]) > float(prev_bbox[0]) + float(tolerance)
        )
        if is_continuation:
            prev["text"] = str(prev.get("text") or "") + "\n" + str(new.get("text") or "")
            rects = prev.setdefault("source_rects", [])
            if not rects and prev_bbox is not None:
                rects.append(tuple(prev_bbox))
            if cur_bbox is not None:
                rects.append(tuple(cur_bbox))
        else:
            result.append(new)
    return result


def _preserve_overlapping_inline_math(blocks, image_finder):
    try:
        images = image_finder() if callable(image_finder) else (image_finder or [])
    except Exception:
        images = []
    for blk in blocks or []:
        if blk.get("element_kind") != "text":
            continue
        bb = blk.get("bbox")
        if not bb:
            continue
        overlaps_small = False
        for other in blocks or []:
            if other is blk:
                continue
            ob = other.get("bbox")
            if not ob:
                continue
            if _rect_overlap(bb, ob) and _rect_area(ob) < _rect_area(bb):
                overlaps_small = True
                break
        if overlaps_small:
            existing = str(blk.get("review_reason") or "")
            if "original paragraph" not in existing:
                blk["review_reason"] = (existing + " original paragraph").strip()
            blk.pop("image_data", None)
    for blk in blocks or []:
        if blk.get("element_kind") == "text" and not blk.get("image_data"):
            blk.pop("image_data", None)
    return None
