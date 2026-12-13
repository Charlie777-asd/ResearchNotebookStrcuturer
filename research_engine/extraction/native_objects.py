"""Reconstruct editable objects from bounded regions of native PDF glyphs."""

from bisect import bisect_right
from collections import Counter
from dataclasses import dataclass
from statistics import median
import re

import fitz

LEGACY_SCIENTIFIC_TOKEN = re.compile(r'(?<!\w)(\d+):(\d+)\s*\x06\s*10(\x03(\d+):(\d+))(?![\w:])')


@dataclass(frozen=True)
class Glyph:
    text: str
    x: float
    end: float
    y: float
    size: float
    font: str


def page_glyphs(page):
    return [Glyph(c['c'], c['origin'][0], c['bbox'][2], c['origin'][1], span['size'], span['font'])
            for block in page.get_text('rawdict', flags=fitz.TEXTFLAGS_TEXT)['blocks']
            for line in block['lines'] for span in line['spans'] for c in span['chars']
            if (c['c'].strip() or c['c'] == '\r' and 'CMEX' in span['font']) and abs(line['dir'][1]) < .1]


def region_glyphs(glyphs, rect):
    return [g for g in glyphs if rect.x0-.5 <= g.x <= rect.x1 and rect.y0 <= g.y <= rect.y1]


def baselines(chars, tolerance=1.1):
    rows = []
    for ch in sorted(chars, key=lambda g:g.y):
        if rows and ch.y - rows[-1][0].y <= tolerance:
            rows[-1].append(ch)
        else:
            rows.append([ch])
    return rows


def symbol(glyph):
    if 'CMEX' in glyph.font:
        return {'S':'⋃', 'X':'∑', '\r':'‖'}.get(glyph.text,glyph.text)
    return glyph.text


def line_text(glyphs, baseline, font_size):
    """Return text and relative script/style ranges, using geometric word spacing."""
    pieces, marks = [], []
    offset = 0
    previous = None
    for glyph in sorted(glyphs,key=lambda g:round(g.x,1)):
        if previous and glyph.x-previous.end > max(1.25,font_size*.17):
            pieces.append(' ')
            offset += 1
        text = symbol(glyph)
        dy = glyph.y-baseline
        tag = ('sup' if dy < 0 else 'sub') if abs(dy)>1.15 and glyph.size < font_size*.89 else ''
        if not tag and re.search(r'cm(?:bx|b)|bold',glyph.font,re.I):
            tag = 'strong'
        if not tag and re.search(r'cmmi|cmti|italic',glyph.font,re.I):
            tag = 'em'
        if tag:
            marks.append((offset,offset+len(text),tag,text))
        pieces.append(text)
        offset += len(text)
        previous = glyph
    return ''.join(pieces), marks


def table_grid(glyphs, rect):
    """Require full-height gutters, a complete header and coverage of each glyph."""
    chars = region_glyphs(glyphs,rect)
    if not 12 <= len(chars) <= 25000:
        return None
    size = median(g.size for g in chars)
    primary = [g for g in chars if g.size>=size*.9]
    rows = baselines(primary, tolerance=1.4)
    if len(rows)<3:
        return None
    # Large gutters traversing every row separate columns. Small gaps inside
    # headers and text do not become columns, even when repeated on one row.
    ordered = sorted((g.x,g.end) for g in chars)
    right = ordered[0][1]
    gutters = []
    for start,end in ordered[1:]:
        if start-right>size*.58:
            gutters.append((start+right)/2)
        right = max(right,end)
    if not 1 <= len(gutters) < 14:
        return None
    points = [median(g.y for g in row) for row in rows]
    assignments = [[[] for _ in range(len(gutters)+1)] for _ in rows]
    column_rows = [[] for _ in assignments[0]]
    for idx, row in enumerate(rows):
        for col in {bisect_right(gutters,(g.x+g.end)/2) for g in row}:
            column_rows[col].append(idx)
    for g in chars:
        column = bisect_right(gutters,(g.x+g.end)/2)
        indexes = column_rows[column]
        if not indexes:
            return None
        idx = min(indexes,key=lambda i:abs(points[i]-g.y))
        if abs(points[idx]-g.y)>size*.62:
            return None
        assignments[idx][column].append(g)
    if any(not cell for cell in assignments[0]):
        return None
    widths = [rect.x0,*gutters,rect.x1]
    results=[]
    for idx, row in enumerate(assignments):
        found = [n for n,cell in enumerate(row) if cell]
        if not found:
            return None
        if len(found)==1:
            # A continuation is supported only by a short baseline gap and a
            # cell immediately above it. Otherwise leave the region for review.
            col = found[0]
            if idx<2 or points[idx]-points[idx-1]>size*1.38 or not results[-1][col]['text']:
                return None
            text, marks = line_text(row[col],points[idx],size)
            prev = results[-1][col]
            offset = len(prev['text'])+1
            prev['text'] += '\n'+text
            prev['marks'].extend((a+offset,b+offset,t,value) for a,b,t,value in marks)
            prev['bbox'][3]=points[idx]+size*.35
            continue
        if idx and (not row[0] or len(found)<2):
            return None
        cells=[]
        for col, cell in enumerate(row):
            text, marks = line_text(cell,points[idx],size)
            cells.append({'text':text,'marks':marks,'bbox':[widths[col],points[idx]-size,widths[col+1],points[idx]+size*.35]})
        results.append(cells)
    expected = Counter(c for g in chars for c in symbol(g) if not c.isspace())
    actual = Counter(c for row in results for cell in row for c in cell['text'] if not c.isspace())
    if actual!=expected:
        return None
    return results


def banded_table_grid(glyphs, rect, paths):
    """Read booktabs-style grids with two matching borders and stable data lanes."""
    chars = region_glyphs(glyphs, rect)
    if not 25 <= len(chars) <= 2500:
        return None
    size = median(g.size for g in chars)
    rules = [p['rect'] for p in paths if p['rect'].height <= 1.5 and rect.contains(p['rect'])]
    full = [r for r in rules if r.width >= rect.width*.9]
    if len(full) < 2 or min(r.y0 for r in full)-rect.y0 > 4 or rect.y1-max(r.y1 for r in full) > 4:
        return None
    # Multiple short rules at the same height can form one continuous divider.
    dividers = []
    for y in sorted({round(r.y0, 1) for r in rules}):
        lane = sorted((r for r in rules if abs(r.y0-y) < .12), key=lambda r:r.x0)
        end = lane[0].x1
        for r in lane[1:]:
            if r.x0 > end+2:
                break
            end = max(end,r.x1)
        if end-lane[0].x0 >= rect.width*.9 and rect.y0+4 < y < rect.y1-4:
            dividers.append(y)
    if len(dividers) != 1:
        return None
    divider = dividers[0]
    body = [g for g in chars if g.y > divider]
    rows = baselines([g for g in body if g.size >= size*.89], tolerance=max(1.4,size*.32))
    if not 2 <= len(rows) <= 35:
        return None

    def tokens(line):
        groups = [[]]
        for g in sorted(line, key=lambda g:g.x):
            if groups[-1] and g.x-groups[-1][-1].end > size*1.2:
                groups.append([])
            groups[-1].append(g)
        return groups

    row_tokens = [tokens(row) for row in rows]
    fullest = max(row_tokens, key=len)
    if not 3 <= len(fullest) <= 12:
        return None
    starts = [group[0].x for group in fullest]
    # Each populated cell starts in the same lane. This excludes broad, uneven
    # prose and figures even if they happen to be between horizontal rules.
    if any(len(lane) < len(starts)-1 or any(
            min(abs(group[0].x-start) for start in starts) > size*.6 for group in lane) for lane in row_tokens):
        return None
    boundaries = [rect.x0, *(x-size*.45 for x in starts[1:]), rect.x1]
    if any(g.end > boundaries[i+1]+.5 for row in row_tokens for group in row
           for i in [min(range(len(starts)), key=lambda j:abs(starts[j]-group[0].x))] for g in group):
        return None
    y_positions = [median(g.y for g in row) for row in rows]
    data = [[[] for _ in starts] for _ in rows]
    for g in body:
        ri = min(range(len(rows)), key=lambda i:abs(y_positions[i]-g.y))
        data[ri][bisect_right(boundaries[1:-1],g.x)].append(g)
    if any(abs(g.y-y) > size*.76 for y,row in zip(y_positions,data) for cell in row for g in cell):
        return None

    def cell(glyph_set, col, stop, top, bottom, baseline=None, **spans):
        parts, marks, offset = [], [], 0
        for line in [glyph_set] if baseline is not None else baselines(glyph_set):
            if not line:
                continue
            value, styles = line_text(line, baseline if baseline is not None else median(g.y for g in line), size)
            parts.append(value)
            marks.extend((a+offset,b+offset,tag,token) for a,b,tag,token in styles)
            offset += len(value)+1
        return {'text':'\n'.join(parts), 'marks':marks,
                'bbox':[boundaries[col],top,boundaries[stop],bottom], **spans}

    header = [g for g in chars if g.y <= divider]
    partial = [r for r in rules if rect.y0+4 < r.y0 < divider-3
               and r.width < rect.width*.85 and abs(r.x0-starts[-2]) < size*1.5
               and r.x1 > starts[-1]+size]
    if len(partial) == 1 and len(starts) >= 4:
        sep, split = partial[0].y0, len(starts)-2
        left = [g for g in header if g.x < boundaries[split]]
        upper = [g for g in header if g not in left and g.y < sep]
        lower = [g for g in header if g not in left and g.y >= sep]
        if not left or not upper or any(not any(boundaries[i] <= g.x < boundaries[i+1] for g in lower)
                                        for i in range(split,len(starts))):
            return None
        result = [[cell(left,0,split,rect.y0,divider,colspan=split,rowspan=2),
                   cell(upper,split,len(starts),rect.y0,sep,colspan=2)],
                  [cell([g for g in lower if boundaries[i] <= g.x < boundaries[i+1]],i,i+1,sep,divider)
                   for i in range(split,len(starts))]]
    else:
        result = [[cell([g for g in header if boundaries[i] <= g.x < boundaries[i+1]],i,i+1,rect.y0,divider)
                   for i in range(len(starts))]]
        if sum(bool(c['text']) for c in result[0]) < len(starts)-1:
            return None
    # A single row label followed by empty slots spans the rows when no
    # horizontal rule splits that label's column.
    merged_label = (bool(partial) and bool(data[0][0]) and all(not row[0] for row in data[1:])
                    and not any(divider < r.y0 < y_positions[-1] and r.x0 < boundaries[1] for r in rules))
    for j,(y,row) in enumerate(zip(y_positions,data)):
        cells = []
        for i,glyph_set in enumerate(row):
            if i == 0 and merged_label and j:
                continue
            spans = {'rowspan':len(data)} if i == 0 and merged_label else {}
            cells.append(cell(glyph_set,i,i+1,y-size,y+size*.4,y,**spans))
        result.append(cells)
    if Counter(c for row in result for item in row for c in item['text'] if not c.isspace()) != Counter(
            c for g in chars for c in symbol(g) if not c.isspace()):
        return None
    for row in result:
        for item in row:
            # Some embedded scientific fonts expose ASCII control codes for
            # multiply/minus and a colon for a decimal dot. Require the exact
            # encoded token and its raised exponent before applying the map.
            match = LEGACY_SCIENTIFIC_TOKEN.fullmatch(item['text'])
            if not match:
                continue
            source = region_glyphs(chars, fitz.Rect(item['bbox']))
            if not any(g.font == 'AdvP4C4E74' and g.text == '\x06' for g in source):
                continue
            exponent = [g for g in source if g.x >= next(g.x for g in source if g.text == '\x03')] if any(
                g.text == '\x03' for g in source) else []
            baseline = max(g.y for g in source)
            if not exponent or max(g.y for g in exponent) >= baseline-1.2:
                continue
            whole, fraction, _, power, decimal = match.groups()
            value = f'{whole}.{fraction} × 10−{power}.{decimal}'
            start = value.index('−')
            item.update(text=value, marks=[(start,len(value),'sup',value[start:])],
                        encoded_source_text=repr(item['text'])[1:-1])
    return result


def ruled_grid(page, rect, paths):
    """Use a verified vector grid for cells with multiple text baselines."""
    edges = [(fitz.Point(x,rect.y0+2),fitz.Point(x,rect.y1-2)) for x in (rect.x0+2,rect.x1-2)]
    try:
        tables = page.find_tables(clip=rect,paths=paths,add_lines=edges).tables
        if len(tables)!=1:
            return None
        table = tables[0]
        rows = table.extract()
    except (RuntimeError,TypeError,ValueError):
        return None
    if len(rows)<2 or len(rows[0])<2 or any(box is None for row in table.rows for box in row.cells):
        return None
    normalized = lambda text: Counter(re.sub(r'\s+','',text))
    if normalized(page.get_textbox(rect)) != normalized(''.join(cell or '' for row in rows for cell in row)):
        return None
    return [[{'text':text or '', 'marks':[], 'bbox':list(box)} for text,box in zip(values,row.cells)]
            for values,row in zip(rows,table.rows)]


def algorithm_rows(glyphs, rect):
    chars = region_glyphs(glyphs,rect)
    if not chars:
        return []
    size = median(g.size for g in chars)
    primary = [g for g in chars if g.size>=size*.9 and 'CMEX' not in g.font]
    groups = baselines(primary)
    points = [median(g.y for g in row) for row in groups]
    rows = [[] for _ in points]
    if not points:
        return []
    for g in chars:
        center = g.y + (size*.72 if 'CMEX' in g.font else 0)
        idx = min(range(len(points)),key=lambda i:abs(points[i]-center))
        rows[idx].append(g)
    lines=[]
    for y,row in zip(points,rows):
        text, marks = line_text(row,y,size)
        ordered = sorted(row,key=lambda g:g.x)
        prefix = re.match(r'^\d+[.:)]\s+',text)
        body = ordered[min(len(prefix[0].strip()),len(row)-1)] if prefix else ordered[0]
        lines.append({'text':text,'marks':marks,'x':round(body.x,2),'y':round(y,2),'numbered':bool(prefix),
                      'number_x':round(ordered[0].x,2)})
    return lines
