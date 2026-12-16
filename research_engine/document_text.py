"""Preserve scientific Unicode while recording text that document formats cannot encode."""

import re


_XML_INVALID = re.compile(r'[^\x09\x0A\x0D\x20-\uD7FF\uE000-\uFFFD\U00010000-\U0010FFFF]')
_NUMERIC_REFERENCE = re.compile(r'&#(?:[xX][0-9a-fA-F]+|[0-9]+);?')
_LIMIT = 64
REVIEW_TEXT = 'Uncertain text encoding. Compare the marked characters with the original source.'
_LINK_FIELDS = {'href', 'uri', 'url', 'link_target', 'src'}


class TextRepairs:
    def __init__(self):
        self.count = 0
        self.entries = []

    def add(self, path, offset, codepoint, action='replace'):
        self.count += 1
        if len(self.entries) < _LIMIT:
            self.entries.append({'path': list(path), 'offset': offset, 'codepoint': codepoint, 'action': action})

    def report(self):
        return {'count': self.count, 'entries': self.entries}


def clean_text(value, repairs, path=(), *, html=False):
    def replace(match):
        repairs.add(path, match.start(), f'U+{ord(match[0]):04X}')
        return '\ufffd'

    if html and '&#' in value:
        def reference(match):
            token = match[0][2:].rstrip(';')
            radix = 16 if token[:1].lower() == 'x' else 10
            digits = (token[1:] if radix == 16 else token).lstrip('0') or '0'
            code = int(digits, radix) if len(digits) <= 7 else 0x110000
            if code > 0x10FFFF or _XML_INVALID.fullmatch(chr(code)):
                repairs.add(path, match.start(), f'U+{code:04X}')
                return '\ufffd'
            return match[0]

        # One pass keeps literal and entity offsets relative to the same HTML input.
        return _HTML_INVALID.sub(lambda match: reference(match) if match[0].startswith('&#') else replace(match), value)
    return _XML_INVALID.sub(replace, value)


_HTML_INVALID = re.compile(f'{_NUMERIC_REFERENCE.pattern}|{_XML_INVALID.pattern}')


def clean_document(value, repairs, path=()):
    """Clean JSON-like nested values. Invalid identifiers are rejected at the API boundary."""
    if isinstance(value, str):
        if path and path[-1] in _LINK_FIELDS and _XML_INVALID.search(value):
            for match in _XML_INVALID.finditer(value):
                repairs.add(path, match.start(), f'U+{ord(match[0]):04X}', 'disable_link')
            return ''
        return clean_text(value, repairs, path)
    if isinstance(value, (list, tuple)):
        return [clean_document(item, repairs, (*path, index)) for index, item in enumerate(value)]
    if isinstance(value, dict):
        return {key: clean_document(item, repairs, (*path, key)) for key, item in value.items()}
    return value


def clean_source_item(item, *, block=False):
    repairs = TextRepairs()
    result = clean_document(item, repairs)
    if repairs.count:
        metadata = result.setdefault('metadata', {}) if block else result
        if not isinstance(metadata, dict):
            metadata = result['metadata'] = {}
        metadata['text_repairs'] = repairs.report()
        previous = result.get('review_reason')
        result['review_reason'] = f'{previous} {REVIEW_TEXT}' if previous else REVIEW_TEXT
    return result


def clean_extraction(result):
    if not result.get('ok'):
        return result
    repairs = TextRepairs()
    result = dict(result)
    for key in ('text', 'metadata'):
        if key in result:
            result[key] = clean_document(result[key], repairs, (key,))
    elements = [clean_source_item(item) for item in result.get('elements') or []]
    pages = [clean_source_item(item) for item in result.get('pages_list') or []]
    result['pages_list'] = pages
    result['elements'] = elements
    if repairs.count or any(item.get('text_repairs') for item in elements):
        result['warnings'] = [*result.get('warnings', []), REVIEW_TEXT]
        if repairs.count:
            result['metadata'] = {**(result.get('metadata') or {}), 'text_repairs': repairs.report()}
    return result


# Explicit markers also survive copies from older versions of the editor.
_GENERATED_PROMPT = re.compile(r"^\s*\[(?:MISSING|REQUIRED|OPTIONAL)(?: SECTION)?\s*:", re.I)
GENERATED_EVIDENCE_SELECTOR = (
    ".missing-placeholder,.missing-section-placeholder,.validation-warning,"
    "[data-missing-section],[data-generated],[data-validation-warning],script,style,template"
)


def is_generated_evidence(item):
    if isinstance(item, str):
        return bool(_GENERATED_PROMPT.match(item))
    return bool(item.get("generated") or item.get("is_placeholder") or
                item.get("content_type") in {"validation_warning", "missing_placeholder", "generated_prompt"} or
                _GENERATED_PROMPT.match(str(item.get("text") or "")))
