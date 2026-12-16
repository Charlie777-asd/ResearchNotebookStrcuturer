"""Serialize a bounded, source-derived math tree to native Office Math."""


def formula_text(node):
    kind, *parts = node
    if kind == 'text':
        return parts[0]
    if kind == 'row':
        return ''.join(map(formula_text, parts))
    if kind == 'fraction':
        return f'({formula_text(parts[0])})/({formula_text(parts[1])})'
    if kind == 'root':
        return f'√({formula_text(parts[0])})'
    base, sub, sup = parts
    value = base if kind == 'limits' else formula_text(base)
    return value + (f'_{{{formula_text(sub)}}}' if sub else '') + (f'^{{{formula_text(sup)}}}' if sup else '')


def read_office_math(equation):
    """Recover the supported Office Math subset without accepting source XML as HTML."""
    from docx.oxml.ns import qn

    def property_value(node, *path):
        for key in path:
            node = node.find(qn('m:'+key))
            if node is None:
                return ''
        return node.get(qn('m:val'),'')

    def row(node, depth):
        if depth>15 or node is None:
            raise ValueError('Invalid math tree')
        return ['row', *(item(entry,depth+1) for entry in node)]

    def item(node, depth):
        if depth>15 or not isinstance(node.tag,str):
            raise ValueError('Invalid math component')
        kind = node.tag.split('}',1)[-1]
        def slot(key):
            value = node.find(qn('m:'+key))
            return row(value,depth) if value is not None and len(value) else None
        if kind=='r':
            text = ''.join(t.text or '' for t in node.findall(qn('m:t')))
            if not text:
                raise ValueError('Missing math text')
            style = property_value(node,'rPr','sty')
            script = property_value(node,'rPr','scr')
            variant = 'script' if script=='script' else {'b':'bold','p':'plain','i':'italic'}.get(style,'italic')
            return ['row',*(['text',c,variant] for c in text)]
        if kind=='f':
            return ['fraction',slot('num'),slot('den')]
        if kind=='rad' and not slot('deg'):
            return ['root',slot('e')]
        if kind in ('sSub','sSup','sSubSup'):
            return ['script',slot('e'),slot('sub'),slot('sup')]
        if kind=='nary':
            symbol = property_value(node,'naryPr','chr')
            if symbol in ('∑','⋃'):
                operands = slot('e')
                return ['row',['limits',symbol,slot('sub'),slot('sup')],*([operands] if operands else [])]
        raise ValueError('Unsupported Office Math component')

    if sum(1 for _ in equation.iter())>1300:
        return None
    try:
        tree = row(equation,0)
        office_math(tree)
        return tree
    except (ValueError,TypeError):
        return None


def office_math(tree):
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    def element(name, *children, value=None):
        el = OxmlElement('m:'+name)
        if value is not None:
            el.set(qn('m:val'),value)
        el.extend(children)
        return el

    def slot(name, entry, depth):
        return element(name, *emit(entry,depth+1)) if entry else element(name)

    remaining = 400

    def emit(node, depth):
        nonlocal remaining
        remaining -= 1
        if depth > 15 or remaining < 0 or not isinstance(node,list) or not node:
            raise ValueError('Invalid formula')
        kind, *items = node
        if kind == 'text' and len(items) == 2:
            text, variant = items
            if not isinstance(text,str) or not 1 <= len(text) <= 8 or not text.isprintable():
                raise ValueError('Invalid formula text')
            if variant == 'script':
                props = element('rPr',element('scr',value='script'))
            elif variant in ('bold','italic','plain'):
                props = element('rPr',element('sty',value={'bold':'b','italic':'i','plain':'p'}[variant]))
            else:
                raise ValueError('Invalid formula style')
            value = element('t')
            value.text = text
            return [element('r',props,value)]
        if kind == 'row':
            return [child for item in items for child in emit(item,depth+1)]
        if kind == 'root' and len(items) == 1:
            return [element('rad',element('radPr',element('degHide',value='1')),element('deg'),slot('e',items[0],depth))]
        if kind == 'fraction' and len(items) == 2:
            return [element('f',slot('num',items[0],depth),slot('den',items[1],depth))]
        if kind in ('script','limits') and len(items) == 3:
            base, sub, sup = items
            if kind == 'limits' and base in ('∑','⋃'):
                props = [element('chr',value=base),element('limLoc',value='undOvr')]
                if not sub:
                    props.append(element('subHide',value='1'))
                if not sup:
                    props.append(element('supHide',value='1'))
                return [element('nary',element('naryPr',*props),slot('sub',sub,depth),slot('sup',sup,depth),element('e'))]
            if kind == 'script' and (sub or sup):
                scripts = ([slot('sub',sub,depth)] if sub else []) + ([slot('sup',sup,depth)] if sup else [])
                return [element('sSubSup' if sub and sup else 'sSub' if sub else 'sSup',slot('e',base,depth),*scripts)]
        raise ValueError('Unsupported formula structure')

    return element('oMathPara',element('oMath',*emit(tree,0)))
