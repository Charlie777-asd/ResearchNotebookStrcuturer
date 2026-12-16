"""Bound scientific objects by verified PDF geometry before reconstructing cells."""

from collections import Counter
import re
import unicodedata

import fitz


CAPTION = re.compile(r"^(?:table|tab\.|fig(?:ure)?\.?)\s*(?:\d+[a-z]?|[IVXLCDM]+)(?:[ \t]*[.:—–-]|[ \t]*(?:\n|$))\s*", re.I)
ALGORITHM = re.compile(r"^algorithm\s+\d+\s*[:.\-—]?\s+\S", re.I)


def scientific_regions(page, blocks, drawings):
    rules = sorted((p["rect"] for p in drawings if p["rect"].width > 38 and p["rect"].height < 2
                    and p["rect"].y1 < page.rect.height * .97), key=lambda r: r.y0)
    regions = []
    occupied = []
    for caption in sorted(blocks, key=lambda b: b["bbox"][1]):
        text = caption["text"]
        label = ALGORITHM.match(text)
        table = caption["element_kind"] == "table_caption" and CAPTION.match(text)
        if not (label or table):
            continue
        x0, top, x1, bottom = caption["bbox"]
        candidates = [r for r in rules if min(r.x1, x1) > max(r.x0, x0) and not any(old.contains(r) for old in occupied)]
        for first in sorted(candidates, key=lambda r: abs(r.y0 - (top if label else bottom))):
            below = first.y0 >= bottom - 1
            if label and not -8 <= first.y0 - top <= 1:
                continue
            if table and not (below and first.y0 - bottom <= 24 or 0 <= top - first.y1 <= 260):
                continue
            aligned = [r for r in rules if abs(r.x0-first.x0) <= 2 and abs(r.x1-first.x1) <= 2]
            if label or below:
                matching = [r for r in aligned if first.y0 <= r.y0 < first.y0 + 420]
                matching = [r for r in matching if not any(
                    b is not caption and b["element_kind"] in {"table_caption", "figure_caption"}
                    and first.y0 < b["bbox"][1] < r.y0 and min(r.x1,b["bbox"][2]) > max(r.x0,b["bbox"][0])
                    for b in blocks)]
            else:
                matching = [r for r in aligned if top-320 <= r.y0 < top]
                if not matching or top - matching[-1].y1 > 22:
                    continue
            minimum = 2 if table and below else 3
            if len(matching) < minimum or matching[-1].y1 - matching[0].y0 < 24:
                continue
            if matching[1].y0 - matching[0].y0 > (90 if table and below else 44):
                continue
            # The next rule with this width can belong to a separate object. A
            # full-width paragraph between rules marks the end of the first one.
            for i in range(2, len(matching)-1):
                if any(b["bbox"][2]-b["bbox"][0] >= first.width*.8 and len(b["text"]) > 110
                       and matching[i].y1+2 <= b["bbox"][1] < matching[i+1].y0-2 for b in blocks):
                    matching = matching[:i+1]
                    break
            rect = fitz.Rect(min(r.x0 for r in matching)-3, matching[0].y0-2,
                             max(r.x1 for r in matching)+3, matching[-1].y1+2) & page.rect
            if any((old & rect).get_area() > 0 for old in occupied):
                continue
            inside = page.get_textbox(rect)
            if label and (not ALGORITHM.match(inside) or not re.search(r"\b(?:input|output|require|ensure|return)\b",inside,re.I)):
                continue
            if table and (ALGORITHM.match(inside) or re.search(r"(?:^|\n)\s*(?:Require|Ensure):", inside)):
                continue
            occupied.append(rect)
            regions.append((rect, "algorithm" if label else "table", caption))
            break
    return regions


def unruled_table_regions(page, geometry, blocks):
    """Use line geometry only near numbered, unmatched table captions."""
    if geometry is None:
        return
    for caption in blocks:
        if caption["element_kind"] != "table_caption" or caption.get("caption_for") or not CAPTION.match(caption["text"]):
            continue
        l, t, r, b = caption["bbox"]
        boundary = min((item["bbox"][1] for item in blocks if item["bbox"][1] > b and
                        min(r,item["bbox"][2]) > max(l,item["bbox"][0]) and
                        (item["element_kind"].endswith("_caption") or len(item["text"]) > 110)), default=b+180)
        if boundary-b < 22:
            continue
        window = (max(0,l-36),b,min(page.rect.width,r+36),min(page.rect.height,boundary))
        for table in geometry.crop(window).find_tables({"vertical_strategy":"text","horizontal_strategy":"lines"}):
            if len(table.rows)<3 or len(table.columns)<2 or table.bbox[1]-b > 20:
                continue
            rect = fitz.Rect(table.bbox)
            if not re.search(r"(?:^|\n)\s*(?:Algorithm\s+\d|Require:|Ensure:)",page.get_textbox(rect),re.I):
                yield rect,"table",caption
                break


def algorithm_lines(geometry, rect):
    lines = geometry.crop(tuple(rect)).extract_text_lines(return_chars=True)
    enriched=[]
    for line in lines:
        chars=[c for c in line["chars"] if c["text"].strip()]
        number=re.match(r"^\d+[:.)]?\s+",line["text"])
        prefix=len(number.group().strip()) if number else 0
        if len(chars)>prefix:
            enriched.append({"text":line["text"],"x":round(chars[prefix]["x0"],2)})
    return enriched


def editable_table(content, page, rect, geometry):
    """Require a stable multi-column grid and independent per-cell glyph coverage."""
    try:
        import camelot
        from pdfplumber.utils import extract_text

        bounds = f"{rect.x0},{page.rect.height-rect.y0},{rect.x1},{page.rect.height-rect.y1}"
        results = camelot.read_pdf(content, pages=str(page.number+1), table_areas=[bounds],
                                   flavor="network", parallel=False, suppress_stdout=True)
        if len(results) != 1:
            return None
        table = results[0]
        rows = [[" ".join(str(value).split()) for value in row] for row in table.data]
        if len(rows) < 3 or len(rows[0]) < 2 or any(len(row) != len(rows[0]) for row in rows):
            return None
        if any(sum(bool(cell) for cell in row) < 2 for row in rows) or any("|" in cell for row in rows for cell in row):
            return None
        source = [(c, (c["x0"]+c["x1"])/2, (c["top"]+c["bottom"])/2) for c in geometry.chars]
        def glyphs(text):
            return "".join(unicodedata.normalize("NFKC", text).split())
        if Counter(glyphs(page.get_textbox(rect))) != Counter(glyphs("".join(cell for row in rows for cell in row))):
            return None
        for grid, row in zip(table.cells, rows):
            for cell, value in zip(grid, row):
                chars = [c for c, x, y in source if cell.x1 <= x < cell.x2
                         and page.rect.height-cell.y2 <= y < page.rect.height-cell.y1]
                observed = extract_text(chars) if chars else ""
                if glyphs(observed) != glyphs(value):
                    return None
    except (ImportError, FileNotFoundError, RuntimeError, ValueError, TypeError, AttributeError, IndexError):
        return None
    return "\n".join("| " + " | ".join(row) + " |" for row in [rows[0], ["---"]*len(rows[0]), *rows[1:]])
