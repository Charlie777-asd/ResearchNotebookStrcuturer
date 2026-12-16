"""Conservative display math reconstruction from native glyphs and rules."""

from dataclasses import dataclass
from statistics import median
import unicodedata

from .native_objects import baselines, region_glyphs, symbol


@dataclass
class Atom:
    x: float
    end: float
    value: list
    sub: list | None = None
    sup: list | None = None
    sub_end: float = 0
    sup_end: float = 0

    def node(self):
        return ['script', self.value, self.sub, self.sup] if self.sub or self.sup else self.value


def _token(glyph):
    value = symbol(glyph)
    if any(not c.isprintable() or '\ue000' <= c <= '\uf8ff' or c == '\ufffd' for c in value):
        raise ValueError('Unmapped math glyph')
    name = unicodedata.name(value,'') if len(value)==1 else ''
    variant = ('bold' if 'CMBX' in glyph.font or name.startswith('MATHEMATICAL BOLD ') else
               'script' if 'CMSY' in glyph.font and value.isascii() and value.isupper() or 'SCRIPT CAPITAL' in name else
               'italic' if 'CMMI' in glyph.font or name.startswith('MATHEMATICAL ITALIC ') else 'plain')
    if name.startswith(('MATHEMATICAL BOLD ','MATHEMATICAL ITALIC ')) or 'SCRIPT CAPITAL' in name:
        value = unicodedata.normalize('NFKC',value)
    return ['text', value, variant]


def _flat(chars):
    return ['row', *(_token(g) for g in sorted(chars, key=lambda g: round(g.x, 1)))]


def _layout(chars, rules, depth=0):
    if not chars or depth > 6:
        raise ValueError('Invalid formula region')
    chars = list(chars)
    size = max(g.size for g in chars)
    groups = baselines([g for g in chars if g.size >= size*.9 and 'CMEX' not in g.font])
    if not groups:
        raise ValueError('No formula baseline')
    baseline = median(g.y for g in max(groups, key=len))
    atoms = []

    def consume(selected):
        rejected = set(selected)
        chars[:] = [g for g in chars if g not in rejected]

    # Wider rules are fractions. Rules joined to a radical are its vinculum.
    radicals = {rule: next((g for g in chars if g.text == '√' and abs(g.end-rule[0]) < 1.4
                            and -2 < g.y-rule[1] < g.size*1.05), None) for rule in rules}
    consumed_rules = set()
    for rule in sorted(rules, key=lambda r: r[0]-r[2]):
        left, y, right = rule
        if rule in consumed_rules or radicals[rule] is not None:
            continue
        scope = [g for g in chars if g.x >= left-.7 and g.end <= right+.85 and abs(g.y-y) < size*1.85]
        above = [g for g in scope if g.y < y-1.2]
        below = [g for g in scope if g.y > y+.5]
        if not above or not below:
            continue  # Rule is not a fraction separator (e.g., underline or baseline rule)
        # Baseline-adjacent chars within scope are surrounding text, not fraction parts.
        # Use only above/below glyphs for the fraction numerator/denominator.
        inner = [r for r in rules if r not in consumed_rules and r != rule
                 and left-.5 <= r[0] < r[2] <= right+.5 and r[2]-r[0] < right-left-1
                 and min(g.y for g in above + below) < r[1] < max(g.y for g in above + below)]
        if any(abs(r[1]-y) < 1.2 for r in inner):
            raise ValueError('Overlapping formula rules')
        atoms.append(Atom(left, right, ['fraction', _layout(above, [r for r in inner if r[1] < y], depth+1),
                                        _layout(below, [r for r in inner if r[1] > y], depth+1)]))
        consumed_rules.update(inner)
        consume(above + below)
    for (left, y, right), radical in radicals.items():
        if (left,y,right) in consumed_rules or radical is None or radical not in chars:
            continue
        scope = [g for g in chars if left-.4 <= g.x and g.end <= right+.85 and 1 < g.y-y < size*1.85]
        atoms.append(Atom(radical.x, right, ['root', _layout(scope, [], depth+1)]))
        consume([radical, *scope])

    for g in list(chars):
        if symbol(g) not in ('∑','⋃') or g not in chars:
            continue
        limits = [h for h in chars if h.size < g.size*.9 and abs(h.y-baseline) > g.size*.66
                  and g.x-g.size*.85 < (h.x+h.end)/2 < g.end+g.size*.75]
        upper = [h for h in limits if h.y < baseline]
        lower = [h for h in limits if h.y > baseline]
        if lower and symbol(max(lower,key=lambda h:h.x)) in ('=','∈','≤','≥','<','>'):
            last = max(lower,key=lambda h:h.x)
            rest = sorted((h for h in chars if h not in limits and abs(h.y-last.y)<1
                           and h.size < g.size*.9 and 0<=h.x-last.end<g.size*.75),key=lambda h:h.x)
            if not rest:
                raise ValueError('Incomplete summation limit')
            lower.extend(rest)
            limits.extend(rest)
        atoms.append(Atom(min([g.x, *(h.x for h in limits)]), max([g.end, *(h.end for h in limits)]),
                          ['limits', symbol(g), _flat(lower) if lower else None, _flat(upper) if upper else None]))
        consume([g, *limits])

    # TeX extension-font pieces share a horizontal origin. Require a complete
    # top/bottom pair before collapsing them into one delimiter.
    pieces = {'\uf8eb': ('(', '\uf8ed'), '\uf8f6': (')', '\uf8f8'), '\r': ('‖', '\r')}
    for g in sorted(chars, key=lambda c:c.y):
        if 'CMEX' not in g.font or g.text not in pieces or g not in chars:
            continue
        char, tail = pieces[g.text]
        end = next((h for h in chars if h.font == g.font and h.text == tail and h.y > g.y+1
                    and abs(h.x-g.x) < .5), None)
        if end is None:
            raise ValueError('Incomplete delimiter')
        atoms.append(Atom(g.x, g.end, ['text', char, 'plain']))
        consume([g, end])

    primary = [g for g in chars if abs(g.y-baseline)<=1.25]
    atoms.extend(Atom(g.x, g.end, _token(g)) for g in primary)
    atoms.sort(key=lambda atom: round(atom.x, 1))
    consume(primary)
    for group in baselines(chars):
        for g in sorted(group, key=lambda c:c.x):
            index = next((i for i in range(len(atoms)-1, -1, -1) if atoms[i].x < g.x-.42), None)
            if index is None or g.size >= size*.9:
                raise ValueError('Ambiguous baseline or script')
            current = atoms[index]
            attr = 'sup' if g.y < baseline else 'sub'
            end = attr + '_end'
            if g.x - max(current.end,getattr(current,end)) > size*.48:
                raise ValueError('Detached formula script')
            previous = getattr(current, attr) or ['row']
            setattr(current, attr, [*previous, _token(g)])
            setattr(current,end,g.end)
    return ['row', *(a.node() for a in atoms)]


def display_formula(glyphs, rect, paths):
    """Return a tree only when every glyph has a supported geometric role."""
    chars = region_glyphs(glyphs, rect)
    if not 2 <= len(chars) <= 300:
        return None
    # These operators or built-up delimiters need their own layout evidence.
    # A linear row would misrepresent their scopes, limits or matrix entries.
    if any(c in '∫∬∭∮⨌⎛⎜⎝⎡⎢⎣⎧⎨⎩⎫⎬⎭' for glyph in chars for c in symbol(glyph)):
        return None
    # Fraction bars may extend slightly beyond the text-derived region.
    # Relax only horizontal rule containment, never glyph or vertical scope.
    rule_rect = rect + (-2, 0, 2, 0)
    rules = [(r.x0,r.y0,r.x1) for p in paths if rule_rect.contains((r := p['rect']).tl)
             and rule_rect.contains(r.br) and 3 <= r.width <= rect.width*.65 and r.height <= 1.0]
    try:
        return _layout(chars, list(dict.fromkeys(rules)))
    except ValueError:
        return None
