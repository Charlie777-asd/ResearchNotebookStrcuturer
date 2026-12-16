"""Read-only validation and comparisons for experiment records."""

from collections import defaultdict
from decimal import Decimal, InvalidOperation

from research_engine.intelligence.experiment_records import FIELDS, _normalized

PROMPTS = {
    'hypothesis': 'State the proposed relationship or expected outcome before the experiment.',
    'procedure': 'Identify the protocol, materials, steps and evaluation conditions.',
    'parameters': 'Record the settings and units used in this run.',
    'results': 'Record the measured outcomes, units and evaluation scope.',
    'conclusions': 'State the supported conclusion and its scope.',
}


def _key(item):
    return (_normalized(item['name']).casefold(), _normalized(item.get('model', '')).casefold())


def _value(item):
    raw = _normalized(item['value'])
    try:
        number = Decimal(raw)
        if number.is_finite():
            raw = number
    except InvalidOperation:
        pass
    return raw, _normalized(item.get('unit', ''))


def current_fields(record, run, edits):
    fields = {key: [dict(value) for value in run['fields'].get(key, [])] for key in FIELDS}
    for field in FIELDS:
        entries = fields[field]
        trail = edits.get(record['id'] + ':' + run['id'] + ':' + field, [])
        for change in trail:
            key = change['target']
            original = next((item for item in entries if item['id'] == key), None)
            revised = {'id': key, 'name': change['name'], 'value': change['value'], 'unit': change['unit'],
                       'phase': (original or {}).get('phase') or 'unspecified',
                       'model': (original or {}).get('model') or '', 'origin': 'manual', 'evidence': [],
                       'prior_evidence': (original or {}).get('prior_evidence', (original or {}).get('evidence', change.get('basis', []))),
                       'revision_history': [*((original or {}).get('revision_history', [])), change]}
            if original:
                entries[entries.index(original)] = revised
            else:
                entries.append(revised)
    return fields


def validate_experiment_records(snapshot):
    """Describe completeness and uncertainty without updating extraction or edits."""
    reports = {}
    for record in snapshot['experiments']:
        for run in record['runs']:
            fields = current_fields(record, run, snapshot.get('edits', {}))
            original = run['fields']
            missing = [{'field': field, 'prompt': PROMPTS[field]} for field in FIELDS if not fields[field]]
            conflicts = []
            for field in ('parameters', 'results'):
                grouped = defaultdict(list)
                for item in original[field]:
                    grouped[(*_key(item), item['phase'])].append(item)
                for items in grouped.values():
                    if len({_value(item) for item in items}) > 1:
                        conflicts.append({'field': field, 'name': items[0]['name'], 'phase': items[0]['phase'],
                                          'candidates': items})
            disputed = {candidate['id'] for conflict in conflicts for candidate in conflict['candidates']}
            uncertain = {(ref['block_id'], tuple(ref['range'])) for ref in [*run.get('ambiguous', []), *run.get('unsupported', [])]}
            for items in fields.values():
                for entry in items:
                    if entry['origin'] == 'manual':
                        entry['validation'] = 'Manual value needs independent support.'
                    elif entry['id'] in disputed:
                        entry['validation'] = 'Conflicting source values.'
                    elif any((ref['block_id'], tuple(ref['range'])) in uncertain for ref in entry['evidence']):
                        entry['validation'] = 'Source passage needs review.'
                    else:
                        entry['validation'] = 'Source-linked. Scientific validation pending.'
            reports[run['id']] = {
                'fields': fields, 'missing': missing, 'conflicts': conflicts,
                'ambiguous': run.get('ambiguous', []), 'unsupported': run.get('unsupported', []),
                'complete_fields': len(FIELDS) - len(missing),
            }
    return reports


def compare_fields(before, after):
    changes = []
    for field in ('parameters', 'results', 'hypothesis', 'procedure', 'conclusions'):
        left, right = defaultdict(list), defaultdict(list)
        for item in before[field]:
            left[_key(item)].append(item)
        for item in after[field]:
            right[_key(item)].append(item)
        for key in sorted(set(left) | set(right)):
            old, new = left[key], right[key]
            status = ('added' if not old else 'removed' if not new else
                      'unchanged' if {_value(item) for item in old} == {_value(item) for item in new} else 'modified')
            changes.append({'field': field, 'name': (new or old)[0]['name'], 'status': status,
                            'before': old, 'after': new})
    return changes


def experiment_evolution(snapshot, reports, previous=None, pair=None):
    """Compare adjacent identified runs and matching runs from a saved record version."""
    groups = []
    previous = previous or {'experiments': [], 'edits': {}}
    old_runs = {(exp['id'], run['id']): (exp, run) for exp in previous['experiments'] for run in exp['runs']}
    for record in snapshot['experiments']:
        identified = [run for run in record['runs'] if run['identified']]
        for old, new in zip(identified, identified[1:]):
            changes = compare_fields(reports[old['id']]['fields'], reports[new['id']]['fields'])
            groups.append({'experiment_id': record['id'], 'kind': 'runs', 'from': old['label'],
                           'to': new['label'], 'changes': changes})
        for run in record['runs']:
            old = old_runs.get((record['id'], run['id']))
            if old:
                changes = compare_fields(current_fields(*old, previous.get('edits', {})), reports[run['id']]['fields'])
                groups.append({'experiment_id': record['id'], 'kind': 'version', 'from': run['label'],
                               'to': run['label'], 'changes': changes})
    if pair:
        exp = next((item for item in snapshot['experiments'] if item['id'] == pair.get('experiment_id')), None)
        identified = {run['id']: run for run in exp['runs'] if run['identified']} if exp else {}
        left, right = identified.get(pair.get('left')), identified.get(pair.get('right'))
        if left and right and left is not right:
            groups.append({'experiment_id': exp['id'], 'kind': 'runs', 'from': left['label'], 'to': right['label'],
                           'changes': compare_fields(reports[left['id']]['fields'], reports[right['id']]['fields'])})
    return groups


def _format_value(item):
    return ' '.join(part for part in (item['value'], item.get('unit', ''),
                    f"({item.get('phase', 'unspecified')}; {item['origin']})") if part)


def _reference(ref):
    place = [ref['filename'], 'source ' + ref['source_id'], 'block ' + ref['block_id']]
    if ref.get('page'):
        place.append(f"page {ref['page']}")
    if ref.get('passage'):
        place.append(ref['passage'])
    if ref.get('table_cell'):
        place.append(f"table cell {ref['table_cell']}")
    if ref.get('method'):
        place.append(ref['method'])
    if ref.get('reason'):
        place.append(ref['reason'])
    place.append(ref.get('source_status', 'unreviewed'))
    return ' | '.join(place) + '\n      ' + ref['excerpt']


def reproducibility_report(snapshot, reports, comparisons):
    lines = ['STRUCTURA Reproducibility Report', 'Completeness records available fields. Scientific validity requires independent review.', '']
    for experiment in snapshot['experiments']:
        lines.extend([f"{experiment['label']} [{experiment['id']}]", *(_reference(ref) for ref in experiment['identity'])])
        for run in experiment['runs']:
            reviewed = reports[run['id']]
            lines.append(f"  {run['label']} [{run['id']}] · {run['phase']} · {reviewed['complete_fields']}/{len(FIELDS)} fields supplied")
            lines.extend(_reference(ref) for ref in run['identity'])
            for field, entries in reviewed['fields'].items():
                if not entries:
                    lines.append(f"    {field.title()}: Unspecified. {PROMPTS[field]}")
                for item in entries:
                    lines.append(f"    {field.title()} / {item['name']}: {_format_value(item)}")
                    lines.append('      ' + item['validation'])
                    for ref in item['evidence']:
                        lines.append('      Support: ' + _reference(ref))
                    for ref in item.get('prior_evidence', []):
                        lines.append('      Prior value evidence: ' + _reference(ref))
                    for edit in item.get('revision_history', []):
                        lines.append(f"      Manual revision {edit['at']}: {edit['value']} {edit['unit']}".rstrip())
            for finding in reviewed['conflicts']:
                lines.append(f"    Unresolved conflict: {finding['name']} ({finding['phase']})")
                for item in finding['candidates']:
                    lines.append('      ' + _format_value(item))
                    lines.extend('      ' + _reference(ref) for ref in item['evidence'])
            for kind in ('ambiguous', 'unsupported'):
                for ref in reviewed[kind]:
                    lines.append(f"    {kind.title()} evidence: " + _reference(ref))
        lines.append('')
    for comparison in comparisons:
        lines.append(f"{comparison['kind'].title()} comparison [{comparison['experiment_id']}] {comparison['from']} → {comparison['to']}")
        for change in comparison['changes']:
            left, right = [', '.join(_format_value(item) for item in change[side]) or 'Unspecified' for side in ('before', 'after')]
            lines.append(f"  {change['status'].title()} · {change['field']} / {change['name']} · {left} → {right}")
    return '\n'.join(lines) + '\n'
