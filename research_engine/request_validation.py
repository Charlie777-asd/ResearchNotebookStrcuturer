"""Shared JSON object and payload validation, independent of the web framework."""
import json
import math


def parse_json_object(raw):
    try:
        body = json.loads(raw)
    except (ValueError, UnicodeError, RecursionError) as exc:
        raise ValueError('Malformed JSON request.') from exc
    if not isinstance(body, dict):
        raise ValueError('JSON request must be an object.')
    for field in (
        'text', 'html', 'title', 'question', 'message',
        'selected_text', 'attached_text', 'attached_context',
        'template_id', 'mode', 'format', 'direction', 'context_scope',
    ):
        if field in body and body[field] is not None and not isinstance(body[field], str):
            raise ValueError(f'{field} must be a string.')
    for field in ('options', 'layout_config', 'assignments'):
        if field in body and body[field] is not None and not isinstance(body[field], dict):
            raise ValueError(f'{field} must be an object.')
    for field in ('blocks', 'sources', 'unassigned_ids', 'ambiguous_ids'):
        if field in body and body[field] is not None and not isinstance(body[field], list):
            raise ValueError(f'{field} must be an array.')
    stack = [(body, 0)]
    while stack:
        value, depth = stack.pop()
        if depth > 64:
            raise ValueError('JSON request is nested too deeply.')
        if isinstance(value, dict):
            stack.extend((v, depth + 1) for v in value.values())
        elif isinstance(value, list):
            stack.extend((v, depth + 1) for v in value)
    return body


def _finite_number(val, name: str, min_val: float | None = None, max_val: float | None = None) -> float:
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        if isinstance(val, str):
            try:
                num = float(val)
            except ValueError as exc:
                raise ValueError(f'{name} must be a finite number.') from exc
        else:
            raise ValueError(f'{name} must be a finite number.')
    else:
        num = float(val)
    if not math.isfinite(num):
        raise ValueError(f'{name} must be a finite number.')
    if min_val is not None and num < min_val:
        raise ValueError(f'{name} must be >= {min_val}.')
    if max_val is not None and num > max_val:
        raise ValueError(f'{name} must be <= {max_val}.')
    return num


def validate_layout_config(cfg) -> dict:
    """Validate page, layout, typography, and header_footer settings."""
    if cfg is None:
        return {}
    if not isinstance(cfg, dict):
        raise ValueError('layout_config must be an object.')

    page = cfg.get('page')
    width_mm = 210.0
    height_mm = 297.0
    orientation = 'portrait'
    if page is not None:
        if not isinstance(page, dict):
            raise ValueError('layout_config.page must be an object.')
        if page.get('width_mm') is not None:
            width_mm = _finite_number(page['width_mm'], 'page.width_mm', 100.0, 500.0)
        if page.get('height_mm') is not None:
            height_mm = _finite_number(page['height_mm'], 'page.height_mm', 100.0, 500.0)
        if page.get('orientation') is not None:
            if not isinstance(page['orientation'], str):
                raise ValueError('page.orientation must be a string.')
            orientation = page['orientation'].strip().lower()
            if orientation not in ('portrait', 'landscape'):
                raise ValueError("page.orientation must be 'portrait' or 'landscape'.")
        if orientation == 'landscape' and width_mm < height_mm:
            width_mm, height_mm = height_mm, width_mm
        margins = page.get('margins_mm')
        if margins is not None:
            if not isinstance(margins, dict):
                raise ValueError('page.margins_mm must be an object.')
            m_vals = {}
            for side in ('top', 'right', 'bottom', 'left'):
                if margins.get(side) is not None:
                    m_vals[side] = _finite_number(margins[side], f'page.margins_mm.{side}', 0.0, 250.0)
                else:
                    m_vals[side] = 25.4
            if width_mm - m_vals['left'] - m_vals['right'] < 30.0:
                raise ValueError('Horizontal margins leave insufficient printable page width.')
            if height_mm - m_vals['top'] - m_vals['bottom'] < 30.0:
                raise ValueError('Vertical margins leave insufficient printable page height.')

    layout = cfg.get('layout')
    if layout is not None:
        if not isinstance(layout, dict):
            raise ValueError('layout_config.layout must be an object.')
        if layout.get('columns') is not None:
            cols = layout['columns']
            if isinstance(cols, bool) or not isinstance(cols, int) or cols not in (1, 2):
                raise ValueError('layout.columns must be 1 or 2.')
        if layout.get('column_gap_mm') is not None:
            _finite_number(layout['column_gap_mm'], 'layout.column_gap_mm', 0.0, 30.0)

    typography = cfg.get('typography')
    if typography is not None:
        if not isinstance(typography, dict):
            raise ValueError('layout_config.typography must be an object.')
        if typography.get('body_size_pt') is not None:
            _finite_number(typography['body_size_pt'], 'typography.body_size_pt', 6.0, 72.0)
        if typography.get('line_spacing') is not None:
            _finite_number(typography['line_spacing'], 'typography.line_spacing', 0.8, 4.0)
        if typography.get('paragraph_spacing_pt') is not None:
            _finite_number(typography['paragraph_spacing_pt'], 'typography.paragraph_spacing_pt', 0.0, 72.0)

    hf = cfg.get('header_footer')
    if hf is not None and not isinstance(hf, dict):
        raise ValueError('layout_config.header_footer must be an object.')

    return cfg


def validate_block_metadata(meta) -> None:
    """Validate structured block metadata fields to reject malformed structures."""
    if meta is None:
        return
    if not isinstance(meta, dict):
        raise ValueError('block.metadata must be an object.')

    if 'table_cells' in meta and meta['table_cells'] is not None:
        tc = meta['table_cells']
        if not isinstance(tc, list):
            raise ValueError('metadata.table_cells must be a list of rows.')
        for row in tc:
            if not isinstance(row, list):
                raise ValueError('metadata.table_cells rows must be lists.')
            for cell in row:
                if cell is None or not isinstance(cell, (str, int, float, dict)):
                    raise ValueError('metadata.table_cells contains an invalid cell.')
                if isinstance(cell, dict) and 'text' in cell and cell['text'] is not None and not isinstance(cell['text'], (str, int, float)):
                    raise ValueError('metadata.table_cells cell.text must be a string or number.')

    if 'source_links' in meta and meta['source_links'] is not None:
        links = meta['source_links']
        if not isinstance(links, list):
            raise ValueError('metadata.source_links must be a list.')
        for link in links:
            if not isinstance(link, dict):
                raise ValueError('metadata.source_links entries must be objects.')
            href = link.get('href') or link.get('url')
            if not isinstance(href, str) or not href.strip():
                raise ValueError('metadata.source_links entries must include a valid href.')

    if 'source_lines' in meta and meta['source_lines'] is not None:
        lines = meta['source_lines']
        if not isinstance(lines, list):
            raise ValueError('metadata.source_lines must be a list.')
        for line in lines:
            if isinstance(line, str):
                continue
            if not isinstance(line, dict) or not isinstance(line.get('text'), str):
                raise ValueError('metadata.source_lines entries must be strings or line objects with text and coordinates.')
            has_x = isinstance(line.get('x'), (int, float)) and not isinstance(line.get('x'), bool) and math.isfinite(float(line['x']))
            bbox = line.get('bbox')
            has_bbox = isinstance(bbox, (list, tuple)) and len(bbox) == 4 and all(
                isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(float(v)) for v in bbox
            )
            if not (has_x or has_bbox):
                raise ValueError('metadata.source_lines line objects must include finite x or bbox coordinates.')


def validate_blocks_payload(blocks) -> None:
    if blocks is None:
        return
    if not isinstance(blocks, list):
        raise ValueError('blocks must be an array.')
    for blk in blocks:
        if not isinstance(blk, dict):
            raise ValueError('Each block must be an object.')
        if 'metadata' in blk:
            validate_block_metadata(blk.get('metadata'))
        if 'table_cells' in blk and blk['table_cells'] is not None:
            validate_block_metadata({'table_cells': blk['table_cells']})
