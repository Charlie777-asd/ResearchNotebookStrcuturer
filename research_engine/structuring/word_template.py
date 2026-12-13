"""Read supported layout and style settings from an inert Word package."""

from io import BytesIO
from zipfile import ZipFile

from lxml import etree


NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"


def read_word_template(content):
    def key(name):
        return f"{{{NS}}}{name}"

    def value(node, name, default=None):
        return node.get(key(name), default) if node is not None else default

    def size(node, name, fallback, divisor=20):
        raw = value(node, name)
        return int(raw) / divisor if raw is not None else fallback

    parser = etree.XMLParser(resolve_entities=False, no_network=True, huge_tree=False)
    with ZipFile(BytesIO(content)) as archive:
        paths = archive.namelist()
        if len(paths) != len(set(paths)) or any("vbaproject" in p.lower() for p in paths):
            raise ValueError("Choose a macro-free DOCX or DOTX package.")
        for part_name in paths:
            if part_name.lower().endswith((".xml", ".rels")):
                etree.fromstring(archive.read(part_name), parser)
        media = etree.fromstring(archive.read("[Content_Types].xml"), parser)
        allowed = {f"application/vnd.openxmlformats-officedocument.wordprocessingml.{kind}.main+xml"
                   for kind in ("document", "template")}
        if not any(el.get("PartName") == "/word/document.xml" and el.get("ContentType") in allowed for el in media):
            raise ValueError("The file is not a supported Word document or template.")
        document = etree.fromstring(archive.read("word/document.xml"), parser)
        styles = etree.fromstring(archive.read("word/styles.xml"), parser) if "word/styles.xml" in paths else None
    body = document.find(key("body"))
    if body is None or (section := body.find(key("sectPr"))) is None:
        raise ValueError("The template has no supported page layout.")
    warnings = []
    if len(list(body.iter(key("sectPr")))) > 1:
        warnings.append("Multiple sections use the final section's layout.")
    page = section.find(key("pgSz"))
    width = round(size(page, "w", 210, 1440 / 25.4), 2)
    height = round(size(page, "h", 297, 1440 / 25.4), 2)
    margins = section.find(key("pgMar"))
    margins = {side: round(size(margins, side, 25.4, 1440 / 25.4), 2) for side in ("top", "right", "bottom", "left")}
    if not (100 <= width <= 500 and 100 <= height <= 500 and min(margins.values()) >= 0
            and width-margins["left"]-margins["right"] >= 55 and height-margins["top"]-margins["bottom"] >= 55):
        raise ValueError("The page size or printable margins are outside the supported range.")
    cols = section.find(key("cols"))
    count = int(value(cols, "num", "1"))
    gap = round(size(cols, "space", 4.2, 1440 / 25.4), 2)
    if count not in (1, 2) or (cols is not None and value(cols, "equalWidth") in {"false", "0"}) or not 0 <= gap <= 30:
        raise ValueError("Use one column or two equal-width columns with a gap up to 30 mm.")
    by_id = {value(s, "styleId"): s for s in styles.findall(key("style"))} if styles is not None else {}
    normal = by_id.get("Normal")
    fonts = normal.find(f"{key('rPr')}/{key('rFonts')}") if normal is not None else None
    if fonts is None or not (value(fonts, "ascii") or value(fonts, "hAnsi")):
        warnings.append("No explicit Normal font was found. The layout uses Times New Roman.")
    family = value(fonts, "ascii") or value(fonts, "hAnsi") or "Times New Roman"
    if len(family) > 60 or any(not (ch.isalnum() or ch in " -_") for ch in family):
        raise ValueError("The template uses an unsupported font name.")
    point_size = normal.find(f"{key('rPr')}/{key('sz')}") if normal is not None else None
    font_size = size(point_size, "val", 11, 2)
    spacing = normal.find(f"{key('pPr')}/{key('spacing')}") if normal is not None else None
    if value(spacing, "lineRule") not in {None, "auto"}:
        warnings.append("Fixed or minimum line spacing is replaced with 1.15 line spacing.")
    line_spacing = size(spacing, "line", 1.15, 240) if value(spacing, "lineRule") in {None, "auto"} else 1.15
    paragraph_spacing = size(spacing, "after", 6)
    if not (8 <= font_size <= 36 and .8 <= line_spacing <= 3 and 0 <= paragraph_spacing <= 36):
        raise ValueError("The Normal style uses unsupported font or spacing settings.")
    headings = {}
    for level in range(1, 4):
        style = by_id.get(f"Heading{level}")
        point = style.find(f"{key('rPr')}/{key('sz')}") if style is not None else None
        if point is not None and 8 <= (pt := size(point, "val", 11, 2)) <= 36:
            headings[f"h{level}"] = pt
    warnings.append("Imports page layout and supported Normal and heading settings. Template text, headers, and theme assets stay in the Word file.")
    return {"page": {"size":"Custom", "width_mm":width, "height_mm":height, "margins_mm":margins,
                     "orientation":"landscape" if width > height else "portrait"},
            "layout": {"columns":count, "column_gap_mm":gap},
            "typography": {"font_family":f"'{family}', serif", "docx_font":family, "body_size_pt":font_size,
                           "line_spacing":line_spacing, "paragraph_spacing_pt":paragraph_spacing, "heading_sizes_pt":headings},
            "warnings":warnings}
