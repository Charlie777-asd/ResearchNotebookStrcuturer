"""Project experiment records from SDI fields without modifying source blocks."""

from collections import defaultdict
from hashlib import sha256
import re
from unicodedata import normalize

from .sdi import build_sdi

FIELDS = ('hypothesis', 'procedure', 'parameters', 'results', 'conclusions')
_IGNORED = {'page_header', 'page_footer', 'reference', 'references', 'publication_metadata', 'source_break'}
_MARKER = re.compile(r'^\s*(?:#{1,6}\s+)?(?P<key>experiment\s+id|experiment|run(?:\s+id)?|hypothesis|procedure|methods?|parameters?|results?|conclusions?)\b(?P<tail>.*)$', re.I)
_RUN = re.compile(r'([\w][\w.-]{0,63})(?:\s*[—–: -]+\s*(preliminary|final|baseline))?', re.I)
_ROLES = {
    'architecture_implementation': 'procedure', 'training_experimental_procedure': 'procedure',
    'evaluation_methodology': 'procedure', 'data_collection': 'procedure', 'dataset_preparation': 'procedure',
    'experimental_results': 'results', 'conclusion': 'conclusions',
}


def _normalized(text):
    return ' '.join(normalize('NFC', str(text)).split())


def _id(*parts):
    return sha256('\x1f'.join(parts).encode()).hexdigest()[:24]


def _source_key(block):
    return (str(block.get('filename') or block.get('source_file') or 'Original notes'),
            str(block.get('source_index') or 1))


def _fragments(block):
    """Return heading markers and contiguous passages with offsets in the source block."""
    text = block.get('text') or ''
    if block.get('content_type') == 'table':
        yield None, text, 0, len(text)
        return
    plain_start = 0
    offset = 0
    for line in text.splitlines(keepends=True):
        match = _MARKER.fullmatch(line.rstrip('\r\n'))
        if match:
            key = ' '.join(match['key'].lower().split())
            tail = match['tail'].strip()
            value = tail.lstrip(':–—').strip()
            heading = not tail or tail.startswith((':', '–', '—'))
            if key.startswith('run'):
                heading = bool(_RUN.fullmatch(value))
            elif key == 'experiment':
                heading = heading or bool(re.fullmatch(r'[\w.-]{1,32}\s*[:–—]\s*.+', value))
            if heading:
                if offset > plain_start:
                    yield None, text[plain_start:offset], plain_start, offset
                yield key, value, offset, offset + len(line.rstrip('\r\n'))
                plain_start = offset + len(line)
        offset += len(line)
    if plain_start < len(text):
        yield None, text[plain_start:], plain_start, len(text)


def _values(experiment, run):
    return experiment['runs'].setdefault(run.casefold(), {'label': run or 'Unspecified run', 'identified': bool(run),
        'phase': 'unspecified', 'fields': {key: [] for key in FIELDS}})


def extract_experiment_records(blocks, assignments=None):
    """Group only explicit experiment IDs or source-local headings, with exact-copy aliases."""
    by_source = defaultdict(list)
    for block in blocks:
        if block.get('content_type') not in _IGNORED and (block.get('text') or block.get('table_cells')):
            by_source[_source_key(block)].append(block)
    assignment = {str(bid): key for key, ids in (assignments or {}).items() for bid in ids}
    aliases = {}
    experiments = {}
    projected = []
    context = {}
    for source, items in by_source.items():
        fingerprint = _id(_normalized(' '.join(b.get('text') or '' for b in items)))
        source_scope = aliases.setdefault(fingerprint, _id(*source))
        experiment_key = 'source:' + source_scope
        label = source[0]
        run, phase, field = '', 'unspecified', ''
        identity = []
        occurrences = defaultdict(int)
        for block in items:
            for marker, raw, start, end in _fragments(block):
                evidence = {'source_id': _id(*source), 'block_id': str(block['id']), 'filename': source[0],
                    'source_index': source[1], 'page': block.get('page'), 'passage': block.get('source_location') or '',
                    'range': [start, end], 'excerpt': (block.get('text') or '')[start:end].strip(),
                    'source_status': block.get('status') or 'unreviewed',
                    'region': {key: block.get('metadata', {}).get(key) for key in ('bbox', 'source_rects')
                               if block.get('metadata', {}).get(key)}}
                if marker in ('experiment', 'experiment id') and raw:
                    label = _normalized(raw)
                    identity_label = label.casefold()
                    if marker == 'experiment id':
                        experiment_key = 'explicit:' + identity_label
                    else:
                        occurrences[identity_label] += 1
                        experiment_key = f'source:{source_scope}:{identity_label}:{occurrences[identity_label]}'
                    run, phase, field = '', 'unspecified', ''
                    identity = [evidence]
                    continue
                if marker and marker.startswith('run'):
                    match = _RUN.fullmatch(raw)
                    run, phase, field = match[1], (match[2] or 'unspecified').lower(), ''
                    experiment = experiments.setdefault(experiment_key, {'label': label, 'runs': {}, 'identity': []})
                    experiment['identity'].extend(ref for ref in identity if ref not in experiment['identity'])
                    record = _values(experiment, run)
                    record['phase'] = phase
                    record.setdefault('identity', []).append(evidence)
                    continue
                if marker:
                    field = {'parameter': 'parameters', 'result': 'results', 'conclusion': 'conclusions',
                             'method': 'procedure', 'methods': 'procedure'}.get(marker, marker)
                if re.fullmatch(r'\s*(?:unspecified|not (?:reported|recorded|provided|available)|n/a|unknown)\.?\s*', raw, re.I):
                    continue
                if not raw.strip() and not block.get('table_cells'):
                    continue
                pid = f"passage-{len(projected) + 1}"
                fragment = {**block, 'id': pid, 'text': raw.strip()}
                fragment['assigned_section'] = assignment.get(str(block['id']), block.get('assigned_section'))
                if marker or start:
                    fragment.pop('detected_heading', None)
                projected.append(fragment)
                context[pid] = (experiment_key, label, run, phase, field, evidence, identity, bool(marker))
                if marker and field in {'hypothesis', 'procedure', 'conclusions'}:
                    field = ''

    sdi = build_sdi(projected, None, None)
    indexed = defaultdict(list)
    for item in sdi['evidence']:
        indexed[item['source_block_id']].append(item)
    for item in sdi['blocks']:
        exp_key, label, run, phase, field, evidence, identity, explicit = context[item['source_id']]
        experiment = experiments.setdefault(exp_key, {'label': label, 'runs': {}, 'identity': []})
        experiment['identity'].extend(ref for ref in identity if ref not in experiment['identity'])
        record = _values(experiment, run)
        if phase != 'unspecified':
            record['phase'] = phase
        text = item['text']
        for value in indexed[item['source_id']]:
            kind = value['kind']
            group = 'parameters' if kind in ('parameter', 'dataset_count') else 'results' if kind == 'metric' else None
            if group:
                ref = {**evidence, 'method': 'Evidence Index',
                       'table_cell': [value['table_row'], value['table_col']] if value['table_row'] is not None else None}
                status = phase if value['status'] == 'unspecified' else value['status']
                unit = value['unit']
                if kind == 'metric' and unit and not value.get('unit_explicit'):
                    record.setdefault('unsupported', []).append({**ref, 'reason': "The source does not state a unit for " + value['metric'] + "."})
                    unit = ''
                _append(record, group, value['metric'], value['value_text'], unit, status, ref,
                        value['model'] if group == 'results' else '')
        inferred = _ROLES.get(item['academic_role']) if item['role_source'] in {'template_mapping', 'assignment', 'heading', 'evidence_role', 'template_section', 'section_mapping'} else None
        group = field if field in FIELDS else inferred
        if group and text and (group not in ('results', 'parameters') or not indexed[item['source_id']]):
            if group == 'parameters' and not re.match(r'^[\w][\w /-]{0,60}\s*[:=]\s*\S', text):
                record.setdefault('unsupported', []).append({**evidence, 'method': 'Explicit field'})
            else:
                key, separator, value = text.partition('=') if group == 'parameters' and '=' in text else text.partition(':')
                series = [[key.strip(), value.strip()]] if group == 'parameters' and separator else [[group, text]]
                for name, value in series:
                    _append(record, group, name, value, '', phase, {**evidence, 'method':
                            'Explicit field' if field else 'SDI role', 'explicit': bool(field or explicit)})
        if item['status'] == 'ambiguous':
            record.setdefault('ambiguous', []).append(evidence)

    output = []
    for key, exp in experiments.items():
        runs = exp['runs']
        if '' in runs and any(runs[key]['identified'] for key in runs if key):
            shared = runs['']['fields']
            for run in (item for item in runs.values() if item['identified']):
                for field in ('hypothesis', 'procedure'):
                    if not run['fields'][field]:
                        run['fields'][field] = list(shared[field])
            if not any(shared[field] for field in ('parameters', 'results', 'conclusions')):
                del runs['']
        active = [run for run in runs.values() if run['identified'] or any(run['fields'].values()) or run.get('unsupported')]
        if active:
            rid = 'exp-' + _id(key)
            for run in active:
                run['id'] = 'run-' + _id(rid, run['label'].casefold())
                run['identity'] = list({(ref['block_id'], tuple(ref['range'])): ref for ref in run.get('identity', [])}.values())
            output.append({'id': rid, 'label': exp['label'], 'identity': exp['identity'], 'runs': active})
    return {'experiments': output, 'edits': {}}


def _append(run, group, metric, value, unit, phase, evidence, model=''):
    entries = run['fields'][group]
    signature = (_normalized(metric).casefold(), _normalized(value), unit, phase, model.casefold())
    for entry in entries:
        if entry['id'] == _id(group, *signature):
            if evidence not in entry['evidence']:
                entry['evidence'].append(evidence)
            return
    entries.append({'id': _id(group, *signature), 'name': metric, 'value': value, 'unit': unit,
                    'phase': phase, 'model': model, 'evidence': [evidence], 'origin': 'extracted'})
