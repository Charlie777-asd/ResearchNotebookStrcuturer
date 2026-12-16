"""Coordinate-based ordering and publication furniture detection for PDFs."""

from __future__ import annotations

import re
import unicodedata
from collections import Counter
from statistics import median

from research_engine.intelligence.heading_detector import KNOWN_HEADING_ALIASES, normalize_heading_text


PUBLICATION_LABEL = re.compile(
    r"^(?:open access\b|research article\b|(?:citation|editor|received|accepted|published|"
    r"peer review history|copyright|data availability(?: statement)?|funding|competing interests"
    r"|conflicts? of interest)\s*:)", re.I,
)
FRONT_FURNITURE = re.compile(
    r"^(?:contents lists available\b|journal homepage\s*:|article history\s*:|"
    r"production and hosting by\b|peer review under responsibility\b|"
    r"(?:©|\x01)\s*\d{4}\b|article under the .* license\b)", re.I,
)
SPACED_ABSTRACT = re.compile(r"^a\s+b\s+s\s+t\s+r\s+a\s+c\s+t$", re.I)
LIGATURES = str.maketrans({chr(i): unicodedata.normalize("NFKC", chr(i)) for i in range(0xFB00, 0xFB07)})


def vertical_key(block):
    x0, y0, _, _ = block["bbox"]
    return round(y0, 1), x0


def _column_cut(blocks, width):
    body = [b["bbox"] for b in blocks if b["element_kind"] == "text"
            and b["bbox"][2] - b["bbox"][0] >= width * 0.16]
    best = (0, 0, 0)
    for cut in {r[0] - 5 for r in body}:
        left = [r for r in body if r[2] <= cut - 3]
        right = [r for r in body if r[0] >= cut + 3]
        # A gutter needs text lanes occupying the same vertical band. Staggered
        # full-width material and short indented paragraphs are not columns.
        aligned = sum(any(min(a[3], b[3]) > max(a[1], b[1]) for b in right) for a in left)
        if aligned:
            score = (min(len(left), len(right)), aligned, cut)
            best = max(best, score)
    return best[2] if best[0] else None


def reading_order(blocks, width):
    """Read each column top-to-bottom between objects spanning the gutter."""
    ordered = sorted(blocks, key=vertical_key)
    cut = _column_cut(ordered, width)
    if cut is None:
        return ordered
    result, left, right = [], [], []
    for block in ordered:
        x0, _, x1, _ = block["bbox"]
        if x1 <= cut:
            left.append(block)
        elif x0 >= cut:
            right.append(block)
        else:
            result.extend(reading_order(left, width))
            result.extend(reading_order(right, width))
            result.append(block)
            left, right = [], []
    return result + reading_order(left, width) + reading_order(right, width)


def _margin_kind(block, height):
    _, top, _, bottom = block["bbox"]
    if bottom <= height * 0.085:
        return "page_header"
    if top >= height * 0.91:
        return "page_footer"
    return ""


def _margin_lines(block):
    return {re.sub(r"\d+", "#", " ".join(line.casefold().split()))
            for line in block["text"].splitlines() if line.strip()}


def _merge_margin(blocks, kind):
    parts = sorted([b for b in blocks if b["element_kind"] == kind], key=vertical_key)
    if len(parts) < 2:
        return
    boxes = [b["bbox"] for b in parts]
    blocks[:] = [b for b in blocks if b["element_kind"] != kind]
    blocks.append({
        **parts[0], "text": "\n".join(b["text"] for b in parts),
        "bbox": (min(r[0] for r in boxes), min(r[1] for r in boxes),
                 max(r[2] for r in boxes), max(r[3] for r in boxes)),
    })


def separate_publication_material(pages, body_font):
    """Tag repeated margin text and front-matter sidebars without discarding them."""
    repeated = Counter()
    for _, height, blocks in pages:
        repeated.update({(kind, line) for b in blocks if (kind := _margin_kind(b, height))
                         for line in _margin_lines(b)})

    for page_number, (width, height, blocks) in enumerate(pages, 1):
        for block in blocks:
            margin = _margin_kind(block, height)
            page_number_label = margin == "page_footer" and re.fullmatch(
                r"(?:page\s+)?\d+(?:\s*(?:/|of)\s*\d+)?", block["text"].strip(), re.I,
            )
            if page_number_label or (margin and any(repeated[margin, line] > 1 for line in _margin_lines(block))):
                block["element_kind"] = margin
        _merge_margin(blocks, "page_header")
        _merge_margin(blocks, "page_footer")
        if page_number > 2:
            continue

        prose = [b for b in blocks if b["element_kind"] == "text"]
        abstract = next((b for b in prose if SPACED_ABSTRACT.fullmatch(b["text"])), None)
        if abstract:
            abstract["text"] = "Abstract"
        starts = [b["bbox"][0] for b in prose if b["bbox"][2] - b["bbox"][0] >= width * 0.45]
        main_start = median(starts) if starts else 0
        sidebar = main_start >= width * 0.22 and any(
            b["bbox"][2] <= main_start + 2 and PUBLICATION_LABEL.match(b["text"]) for b in prose
        )
        introduction_y = min((b["bbox"][1] for b in prose
                              if KNOWN_HEADING_ALIASES.get(normalize_heading_text(b["text"])) == "introduction"),
                             default=height*.54)
        opening_y = min(
            (b["bbox"][1] for b in prose
             if KNOWN_HEADING_ALIASES.get(normalize_heading_text(b["text"])) in {"abstract", "introduction"}
             or re.match(r"^keywords\s*:", b["text"], re.I)),
            default=0,
        )
        candidates = [b for b in prose if page_number == 1 and b["bbox"][1] < (opening_y or height * .26)
                     and (abstract or b["bbox"][0] >= main_start - 12)
                     and (opening_y or b["bbox"][2] - b["bbox"][0] >= width * .38)
                     and b["avg_font_size"] >= body_font * 1.35
                     and len(b["text"].split()) >= 2 and not FRONT_FURNITURE.match(b["text"])]
        # In a masthead followed by a separate article, the article title is
        # supported by a byline adjacent to it and downstream of the imprint.
        imprint_end = max((b["bbox"][3] for b in prose if FRONT_FURNITURE.match(b["text"])
                           and b["bbox"][3] < opening_y and b["bbox"][1] < height*.24), default=0)
        title = max((b for b in candidates if b["bbox"][1] >= imprint_end),
                    key=lambda b: b["avg_font_size"], default=None)
        if title:
            following = []
            last = title
            for block in sorted((b for b in prose if title["bbox"][1] < b["bbox"][1] < opening_y), key=vertical_key):
                a, b = last["bbox"], block["bbox"]
                if not (-title["avg_font_size"]*.35 <= b[1]-a[3] <= title["avg_font_size"]*.7
                        and b[1]-a[1] >= title["avg_font_size"]*.75
                        and abs(title["avg_font_size"]-block["avg_font_size"]) <= .5
                        and min(abs(a[0]-b[0]), abs((a[0]+a[2]-b[0]-b[2])/2)) <= width*.035):
                    break
                following.append(block)
                last = block
            if following:
                parts = [title, *following]
                title["text"] = " ".join(" ".join(p["text"].split()) for p in parts)
                boxes = [p["bbox"] for p in parts]
                title["source_rects"] = boxes
                title["bbox"] = (min(r[0] for r in boxes), min(r[1] for r in boxes), max(r[2] for r in boxes), max(r[3] for r in boxes))
                blocks[:] = [block for block in blocks if block not in following]
        byline = min((b for b in prose if title and b in blocks and b is not title
                      and -1 <= b["bbox"][1] - title["bbox"][3] <= body_font * 2.25
                      and min(abs(b["bbox"][0] - title["bbox"][0]),
                              abs(b["bbox"][0]+b["bbox"][2]-title["bbox"][0]-title["bbox"][2])/2) <= 6
                      and 2 <= len(b["text"].split()) <= 32
                      and b["bbox"][1] < (opening_y or height*.34)
                      and not PUBLICATION_LABEL.match(b["text"]) and not FRONT_FURNITURE.match(b["text"])),
                     key=vertical_key, default=None)
        for block in blocks:
            if block is title:
                block["element_kind"] = "document_title"
            elif block is byline:
                block["element_kind"] = "document_front"
            elif block is abstract:
                continue
            elif (FRONT_FURNITURE.match(block["text"])
                  or (imprint_end and block["element_kind"] == "figure"
                      and not block.get("caption_text") and block["bbox"][1] < opening_y)
                  or (page_number == 1 and block["element_kind"] == "figure"
                      and not block.get("caption_text")
                      and block["bbox"][2] - block["bbox"][0] <= 45
                      and block["bbox"][3] - block["bbox"][1] <= 45)
                  or (title and imprint_end and block["bbox"][3] <= title["bbox"][1])
                  or (block["element_kind"] == "figure" and not block.get("caption_text") and title
                      and FRONT_FURNITURE.search(block["text"]))
                  or (abstract and block["element_kind"] == "text"
                      and abstract["bbox"][1]-2 <= block["bbox"][1] < introduction_y
                      and block["bbox"][2] < abstract["bbox"][0]-3
                      and not re.match(r"^keywords\s*:", block["text"], re.I))):
                block["element_kind"] = "publication_metadata"
            elif block["element_kind"] in {"text", "figure"} and (
                (sidebar and block["bbox"][2] <= main_start + 2)
                or (title and title["bbox"][1] <= block["bbox"][1] < opening_y
                    and block["bbox"][0] >= main_start - 12)
                or PUBLICATION_LABEL.match(block["text"])
            ):
                centered_front_matter = (title and page_number == 1 and block["element_kind"] == "text"
                    and title["bbox"][3] <= block["bbox"][1] < opening_y
                    and not PUBLICATION_LABEL.match(block["text"])
                    and (abs(block["bbox"][0]+block["bbox"][2]-width) <= width*.12
                         or (byline and byline["bbox"][1] < block["bbox"][1] < byline["bbox"][3] + 65
                             and abs(block["bbox"][0]-byline["bbox"][0]) < 6)))
                block["element_kind"] = "document_front" if centered_front_matter else "publication_metadata"
            elif (byline and block["element_kind"] == "text"
                  and byline["bbox"][3] <= block["bbox"][1] < opening_y
                  and abs(byline["bbox"][0]-block["bbox"][0]) <= 6):
                block["element_kind"] = "document_front"
