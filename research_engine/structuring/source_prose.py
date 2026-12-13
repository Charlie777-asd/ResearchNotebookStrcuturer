"""Render source-evidenced inline formatting without changing the transcript."""

import html as html_mod
import re


def source_prose_html(text, metadata):
    edits = []
    for link in metadata.get('source_links') or ():
        bounds = link.get('range')
        href = link.get('href','')
        if (isinstance(bounds,(list,tuple)) and len(bounds)==2 and all(isinstance(i,int) for i in bounds)
                and 0 <= bounds[0] < bounds[1] <= len(text) and text[bounds[0]:bounds[1]] == link.get('label')
                and (href.lower().startswith(('http://','https://','mailto:')) or re.fullmatch(r'#ra_[a-f\d]{32}',href))):
            edits.append((*bounds,f'<a href="{html_mod.escape(href)}">{html_mod.escape(link["label"])}</a>'))
    for mark in metadata.get('inline_marks') or ():
        if not isinstance(mark, (list, tuple)) or len(mark) != 4:
            continue
        start, end, tag, token = mark
        if (isinstance(start, int) and isinstance(end, int) and 0 <= start < end <= len(text)
                and tag in ("sub", "sup", "em", "strong") and text[start:end] == token):
            edits.append((start, end, f'<{tag}>{html_mod.escape(token)}</{tag}>'))
    for offset in metadata.get('discretionary_hyphens') or ():
        if isinstance(offset, int) and 0 <= offset < len(text)-1 and text[offset:offset+2] == "-\n":
            edits.append((offset, offset+2, ""))
    for match in re.finditer(r'https?://[^\s<>]+(?:\n[A-Za-z0-9%_-]+)?', text):
        first, sep, tail = match[0].partition("\n")
        raw = match[0] if sep and first.endswith(("=", "/", "&")) else first
        raw = raw.rstrip(".,;:)]")
        if '\ufffd' in raw:
            continue
        escaped = html_mod.escape(raw.replace("\n", ""))
        edits.append((match.start(), match.start()+len(raw), f'<a href="{escaped}">{escaped}</a>'))
    for match in re.finditer(r'(?<![\w/@])[\w.+-]+@[\w-]+(?:\.[\w-]+)+',text):
        email = html_mod.escape(match[0])
        edits.append((match.start(),match.end(),f'<a href="mailto:{email}">{email}</a>'))
    output, cursor = [], 0
    for start, end, value in sorted(edits, key=lambda edit: (edit[0], -edit[1])):
        if start >= cursor:
            output.extend((html_mod.escape(text[cursor:start]), value))
            cursor = end
    output.append(html_mod.escape(text[cursor:]))
    html = "".join(output)
    if metadata.get('preserve_lines'):
        return '<br>'.join(re.sub(r'\s+',' ',line).strip() for line in html.split('\n'))
    return "<br><br>".join(re.sub(r"\s+", " ", re.sub(r"(?<=\w)-[ \t]*\n[ \t]*(?=\w)", "-", part)).strip()
                              for part in re.split(r"\n\s*\n", html))


