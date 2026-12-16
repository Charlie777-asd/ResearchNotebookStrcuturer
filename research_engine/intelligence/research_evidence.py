"""Sentence roles and review evidence for unstructured source excerpts."""

from collections import defaultdict
import re

from research_engine.preprocessing.sentence_segmenter import segment_sentences


RULES = [(role, re.compile(pattern,re.I)) for role,pattern in (
    ('administrative',r'\b(?:receipt|meeting (?:invitation|link|note)|extension cord|bring (?:the|tape|tea|lunch)|clean the lens|book(?:ing)? a room|email the team|buy (?:tape|tea|lunch)|reminder|deadline|administrative note|unrelated attachment)\b'),
    ('missing',r'\b(?:missing calibration certificate|(?:test (?:set )?(?:results|scores)|confusion matrix|author details?|funding|reference\s+\[\d+\])(?=\W|$).{0,32}(?:not (?:yet )?(?:available|recorded)|unavailable|missing|pending))\b'),
    ('conflict',r'\b(?:verify before|conflict|disagrees?|old (?:message|notes?|version)|log says|rating discrepancy)\b'),
    ('conclusion',r'\b(?:future (?:work|research)|intended as|held-out test evaluation|need independent|no evidence yet for|next (?:trial|study)|test with .{1,29}different|further (?:study|validation)|in conclusion|supports the hypothesis|deployment limitations?|limitations of deployment|practical implications?)\b'),
    ('discussion',r'\b(?:leakage|confound\w*|may affect|potential bias|limitations(?! of deployment)|blurred|mixed symptoms?|not laboratory confirmation|not representative|not (?:a )?controlled|not enough (?:data|evidence)|no hyperparameter search|no microbiological tests|trade[- ]?off|implication|suggests?|indicates?|implies?|interpretation)\b'),
    ('results',r'\b(?:validation accuracy|validation scores?|inference latency|per (?:image|sample|record) on|achieved|observed|measured|increased|decreased|outperformed|(?:took|latency)\s+\d|do not call validation|rmse|f1|precision|recall)\b'),
    ('methodology',r'\b(?:collect(?:ed|ion)|(?:train(?:ing)?|validation|test) (?:split|images|samples)|split(?=:)|resize|normaliz\w*|augment\w*|batch size|epochs?|learning rate|random seed|labels? were assigned|calibrat\w*|sampling (?:site|rate|protocol|every)|installed in the pilot|taken sequentially|(?:precision|recall)(?=\s*=)|preprocess\w*|imput\w*|defined (?:as|using)?|variable|formula|confusion matrix)\b'),
    ('experimental_setup',r'\b(?:dataset|testbed|apparatus|equipment|hyperparameter|batch size|learning rate|epoch|test tubes|control group|benchmark|evaluation metric|cross-validation|temperature|interval|duration|hardware|gpu|cpu|participants|samples)\b'),
    ('related_work',r'\b(?:prior work|previous studies|existing approaches|literature|et al\.|survey|taxonom|reviewed|researchers proposed|earlier work|in contrast to|compared with existing|published between|inclusion criteria|screening|synthesis)\b'),
    ('objectives',r'\b(?:objective|specific aim|scope|deliverable|milestone|target|requirements|functional requirement|out of scope|aim(?:s|ed)? to)\b'),
    ('introduction',r'\b(?:goal is to|aim(?:s|ed)? to|objective (?:is|was|of)|research question|hypothes(?:is|ize)|motivation|in recent years|increasingly|challenge)\b'),
)]


MARKDOWN_TABLE = re.compile(r'(?m)^\s*\|[^\n]+\|[ \t]*\n[ \t]*\|(?:[ \t]*:?-{3,}:?[ \t]*\|)+[ \t]*\n(?:[ \t]*\|[^\n]+\|[ \t]*(?:\n|$))+')
CSV_TABLE = re.compile(r'^([^|\n]*(?:\|[^|\n]*)*\n)+', re.MULTILINE)
TSV_TABLE = re.compile(r'^([^\t]*(?:\t[^\t]*)*\n)+', re.MULTILINE)
ALIGNED_TEXT_TABLE = re.compile(r'^\s*\|[^|]*\|[ \t]*\n', re.MULTILINE)


def separate_markdown_tables(blocks):
    for block in blocks:
        if block.get('content_type')!='table':
            yield block
            continue
        text = block.get('text', '')
        filename = block.get('filename', '')
        lower = filename.lower()
        # Determine table type based on content and filename
        is_markdown = bool(MARKDOWN_TABLE.search(text))
        is_csv = lower.endswith('.csv') and CSV_TABLE.search(text)
        is_tsv = lower.endswith('.tsv') and TSV_TABLE.search(text)
        is_aligned = ALIGNED_TEXT_TABLE.search(text)
        # If no table markers found, yield as-is
        if not (is_markdown or is_csv or is_tsv or is_aligned):
            yield block
            continue
        # Split into separate table/paragraph blocks based on type
        if is_markdown:
            tables = list(MARKDOWN_TABLE.finditer(text))
            if not tables or text.strip()==tables[0][0].strip():
                yield block
                continue
            prefix = text[:tables[0].start()].strip()
            suffix = text[tables[-1].end():].strip()
            if len(tables) == 1 and not suffix and len([ln for ln in prefix.splitlines() if ln.strip()]) <= 1:
                yield block
                continue
            edges = sorted({0,len(text),*(offset for table in tables for offset in table.span())})
            for index,(a,b) in enumerate(zip(edges,edges[1:]),1):
                part = text[a:b].strip()
                if part:
                    meta = {**(block.get('metadata') or {}),'source_parent_id':block['id'],'source_text_range':[a,b]}
                    yield {**block,'id':f"{block['id']}-p{index}",'text':part,'metadata':meta,
                           'content_type':'table' if MARKDOWN_TABLE.match(text,a,b) else 'paragraph'}
        elif is_csv:
            # Parse CSV table into rows
            rows = []
            for line in text.splitlines():
                line = line.strip()
                if not line:
                    continue
                cells = [c.strip() for c in line.split(',')]
                if cells and any(cells):
                    rows.append(cells)
            if len(rows) >= 2 and all(len(row) == len(rows[0]) for row in rows):
                meta = {**(block.get('metadata') or {}),'source_parent_id':block['id']}
                yield {**block,'id':f"{block['id']}-c1",'text':text,'metadata':meta,
                       'content_type':'table','table_cells':rows}
            else:
                yield block
                continue
        elif is_tsv:
            # Parse TSV table into rows
            rows = []
            for line in text.splitlines():
                line = line.strip()
                if not line:
                    continue
                cells = [c.strip() for c in line.split('\t')]
                if cells and any(cells):
                    rows.append(cells)
            if len(rows) >= 2 and all(len(row) == len(rows[0]) for row in rows):
                meta = {**(block.get('metadata') or {}),'source_parent_id':block['id']}
                yield {**block,'id':f"{block['id']}-t1",'text':text,'metadata':meta,
                       'content_type':'table','table_cells':rows}
            else:
                yield block
                continue
        elif is_aligned:
            # Parse pipe-delimited table without --- separator
            lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
            pipe_lines = [ln for ln in lines if ln.startswith('|')]
            if len(pipe_lines) >= 2:
                # Extract header from first pipe row
                hdr_cells = [c.strip() for c in pipe_lines[0].strip('|').split('|')]
                # Extract body from remaining pipe rows
                body_cells = []
                for ln in pipe_lines[1:]:
                    row_cells = [c.strip() for c in ln.strip('|').split('|')]
                    body_cells.append(row_cells)
                if len(body_cells) >= 1:
                    meta = {**(block.get('metadata') or {}),'source_parent_id':block['id']}
                    yield {**block,'id':f"{block['id']}-a1",'text':text,'metadata':meta,
                           'content_type':'table','table_cells':[hdr_cells] + body_cells}
                else:
                    yield block
                    continue
            else:
                yield block
                continue


def excerpt_role(text):
    if re.search(r'\b(?:labels?|annotations?) were assigned\b',text,re.I):
        return 'methodology'
    if re.search(r'\b(?:precision|recall)\s*=',text,re.I):
        return 'methodology'
    if re.search(r'\bdefined\b',text,re.I):
        return 'methodology'
    if re.search(r'\b(?:conflict|disagrees?|rating discrepancy|verify before)\b',text,re.I):
        return 'conflict'
    if re.search(r'\b(?:do not call|do not invent|do not infer)\b',text,re.I):
        return 'instruction'
    return next((role for role,pattern in RULES if pattern.search(text)), '')


def review_excerpts(blocks):
    """Retain full original locations while assigning mixed prose by statement."""
    expanded = []
    for block in separate_markdown_tables(blocks):
        meta = block.get('metadata') or {}
        is_docx = meta.get('docx_layout')
        text = block.get('text', '')
        if block.get('content_type') == 'equation':
            block['evidence_role'] = block.get('evidence_role') or 'methodology'
            expanded.append(block)
            continue
        if block.get('content_type') in {'table','figure','references','code'}:
            expanded.append(block)
            continue
        if meta.get('pdf_layout'):
            role = excerpt_role(text)
            if role:
                block['evidence_role'] = role
            expanded.append(block)
            continue
        if not is_docx and not (block.get('filename','').lower().endswith(('.txt','.md')) or block.get('filename')=='Pasted Notes'):
            expanded.append(block)
            continue
        text = block['text']
        parts = segment_sentences(text)
        roles = [excerpt_role(part) for part in parts]
        det_heading = str(block.get('detected_heading') or '').strip()
        first_line = text.splitlines()[0].strip() if text else ''
        if 'administrative' not in roles and not meta.get('docx_layout'):
            from research_engine.intelligence.heading_detector import KNOWN_HEADING_ALIASES, normalize_heading_text
            if (det_heading and (normalize_heading_text(det_heading) in KNOWN_HEADING_ALIASES or re.match(r'^(?:[IVXLCDM]+|\d+(?:\.\d+)*|[A-Z])\.\s+', det_heading))) or (
                first_line and (normalize_heading_text(first_line) in KNOWN_HEADING_ALIASES or re.match(r'^(?:[IVXLCDM]+|\d+(?:\.\d+)*|[A-Z])\.\s+[A-Za-z]', first_line))
            ):
                expanded.append(block)
                continue
        from research_engine.intelligence.heading_detector import match_heading_role, normalize_heading_text
        is_academic_hd = bool(match_heading_role(normalize_heading_text(text)))
        draft_heading = is_docx and not is_academic_hd and not re.search(r'[.!?]$',text) and len(text.split())<=7 and (
            block.get('is_heading_only') or '/' in text or re.match(r'^(?:results|methods)\b',text,re.I))
        if draft_heading:
            expanded.append({**block,'review_reason':'Source notebook label. Review or restore from the original.'})
            continue
        if len(set(roles)-{''})<=1 and not (is_docx and len(parts)>1 and any(roles)):
            role = next((r for r in roles if r), '')
            if role:
                expanded.append({**block,'evidence_role':role})
            else:
                expanded.append(block)
            continue
        cursor = 0
        for number,(part,role) in enumerate(zip(parts,roles),1):
            match = re.compile(r'\s+'.join(map(re.escape,part.split()))).search(text,cursor)
            if not match:
                break
            start,end = match.span()
            marks = [(max(a,start)-start,min(b,end)-start,tag,text[max(a,start):min(b,end)])
                     for a,b,tag,_ in meta.get('inline_marks',[]) if a<end and b>start]
            links = [{**link,'range':[link['range'][0]-start,link['range'][1]-start]} for link in meta.get('source_links',[])
                     if start<=link['range'][0]<link['range'][1]<=end]
            expanded.append({**block,'id':f"{block['id']}-s{number}",'text':match[0],
                             'evidence_role':role,'detected_heading':'','is_heading_only':False,
                             'char_count':len(match[0]),'word_count':len(re.findall(r'\w+',match[0])),
                             'metadata':{**meta,'source_parent_id':block['id'],'source_text_range':[start,end],
                                         'inline_marks':marks,'source_links':links}})
            cursor = match.end()
        if text[cursor:].strip():
            expanded.append({**block,'id':f"{block['id']}-end",'text':text[cursor:],
                             'metadata':{**meta,'source_parent_id':block['id'],'source_text_range':[cursor,len(text)]}})

    review = {'administrative':'Administrative note or unrelated attachment.',
              'missing':'Missing source evidence. Verify before publication.',
              'conflict':'Conflicting source statement. Verify before publication.',
              'instruction':'Source instruction or research caution. Review alongside the related evidence.'}
    seen_assets, results_by_file = {}, defaultdict(list)
    evidence = defaultdict(list)
    previous_by_group = {}
    for block in expanded:
        meta = block.get('metadata') or {}
        if not meta.get('docx_layout') and 'evidence_role' not in block:
            continue
        group = (block.get('source_index'),block.get('filename'))
        role = block.get('evidence_role','')
        if role in review:
            block['review_reason'] = review[role]
            if role=='missing':
                meta['readiness_issue'] = block['text']
            if role == 'missing' and re.search(r'\btest (?:set )?(?:results|scores)\b',block['text'],re.I):
                block['evidence_role'] = 'results'
                block.pop('review_reason')
        if role=='results':
            results_by_file[group].append((meta.get('source_body_index',0),block['id']))
        for match in re.finditer(r'\b(\d+(?:\.\d+)?)\s+epochs?\b',block['text'],re.I):
            evidence[group].append((match[1],block))
        if role=='conflict' and re.search(r'\bepochs?\b',block['text'],re.I):
            for match in re.finditer(r'\b(?:log|notes?|record) says\s+(\d+(?:\.\d+)?)\b',block['text'],re.I):
                evidence[group].append((match[1],block))
        if role=='methodology' and (match := re.fullmatch(r'([A-Za-z]{2,15})\s*=\s*([A-Za-z0-9]+)\s*/\s*\(([A-Za-z0-9]+)\s*([+−-])\s*([A-Za-z0-9]+)\)\.?',block['text'])):
            label, numerator, left, operator, right = match.groups()
            def token(value):
                return ['text',value,'plain']
            block['content_type'] = 'equation'
            meta['formula'] = ['row',*(token(c) for c in label),token('='),
                               ['fraction',token(numerator),['row',token(left),token(operator),token(right)]]]
        asset = meta.get('asset_hash')
        if asset:
            key = (group,asset)
            previous = previous_by_group.get(group,[])
            related = [bid for idx,bid in results_by_file[group] if 0 <= meta.get('source_body_index',0)-idx <= 5]
            if key in seen_assets:
                first = seen_assets[key]
                if related and not first.get('evidence_role'):
                    first['review_reason'] = 'Repeated image bytes. The occurrence associated with results is in the manuscript.'
                    first['metadata']['duplicate_of'] = block['id']
                    block['evidence_role'] = 'results'
                    meta['related_block_ids'] = related
                    seen_assets[key] = block
                else:
                    block['review_reason'] = 'Repeated image bytes. All occurrences are retained in source review.'
                    meta['duplicate_of'] = first['id']
            elif any(b.get('evidence_role')=='administrative' for b in previous):
                block['review_reason'] = review['administrative']
            elif related:
                block['evidence_role'] = 'results'
                meta['related_block_ids'] = related
            elif not block.get('caption_text'):
                block['review_reason'] = 'Figure has no verified caption or nearby experimental result. Review the original placement.'
            seen_assets.setdefault(key,block)
        elif block.get('text'):
            previous = previous_by_group.get(group,[])
            if previous and (previous[-1].get('metadata') or {}).get('source_body_index') != (meta or {}).get('source_body_index'):
                previous = []
            previous_by_group[group] = [*previous,block]
    for entries in evidence.values():
        values = sorted({value for value,_ in entries},key=float)
        if len(values)>1 and any(b.get('evidence_role')=='conflict' for _,b in entries):
            issue = f"Training duration needs verification: {' versus '.join(values)} epochs."
            for _,block in entries:
                block.setdefault('metadata',{})['readiness_issue'] = issue
    for position,block in enumerate(expanded):
        block['position'] = position
    return expanded
