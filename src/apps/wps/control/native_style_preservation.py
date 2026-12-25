"""Read-back proof for WPS-only numeric reindexing of protected style references."""
from collections import Counter
from copy import deepcopy

from docx.enum.style import WD_STYLE_TYPE
from docx.opc.constants import CONTENT_TYPE as CT, RELATIONSHIP_TYPE as RT
from docx.oxml.ns import qn


_VALUE = qn("w:val")
_STYLE_ID = qn("w:styleId")
_STYLE_TYPE = qn("w:type")
_STYLE_NAME = qn("w:name")
_REFERENCE_TYPES = {qn("w:" + tag): kind for tag, kind in (
    ("pStyle", "paragraph"), ("rStyle", "character"), ("tblStyle", "table"),
)}
_STYLE_EDGES = {qn("w:" + tag) for tag in ("basedOn", "link", "next")}
_DEFAULT = qn("w:default")
_NUMBERING = qn("w:numbering")
_LEVEL_STYLE = qn("w:pStyle")
_ABSTRACT = qn("w:abstractNum")
_LEVEL = qn("w:lvl")


def _numbering_level_style(element):
    level = element.getparent()
    abstract = level.getparent() if level is not None and level.tag == _LEVEL else None
    root = abstract.getparent() if abstract is not None and abstract.tag == _ABSTRACT else None
    return element.tag == _LEVEL_STYLE and root is not None and root.tag == _NUMBERING


def _reference_value(element):
    return element.get(_VALUE) if not len(element) and not element.text and set(element.attrib) == {_VALUE} else None


def protected_style_roots(element, document):
    """Style references and any implicit body default used by untouched paragraphs."""
    for node in element.iter():
        if node.tag in _REFERENCE_TYPES and (value := _reference_value(node)):
            yield value
    if any(p.find(qn("w:pPr") + "/" + qn("w:pStyle")) is None for p in element.iter(qn("w:p"))):
        default = document.styles.default(WD_STYLE_TYPE.PARAGRAPH)
        if default is not None:
            yield default.style_id


def equivalent_wps_style_renumbering(left, right, source, actual, before, after, fingerprint, *,
                                    source_part=None, actual_part=None, part_signature):
    """Authorize only a bijection of observed numeric IDs with identical definitions."""
    pending, paired, reverse = [], {}, {}
    changed = False

    def bind(old, new, expected=None):
        nonlocal changed
        if old not in before or new not in after:
            return False
        left_style, right_style = before[old], after[new]
        kind = left_style.get(_STYLE_TYPE)
        if not kind or kind != right_style.get(_STYLE_TYPE) or (expected and kind != expected):
            return False
        if old in paired:
            return paired[old] == new
        if new in reverse:
            return False
        if old != new:
            if not all(0 < len(key) <= 10 and key.isascii() and key.isdecimal() and int(key) > 0
                       for key in (old, new)):
                return False
            a, b = left_style.findall(_STYLE_NAME), right_style.findall(_STYLE_NAME)
            if len(a) != 1 or len(b) != 1 or not (name := _reference_value(a[0])) or _reference_value(b[0]) != name:
                return False
            pair = kind, name.casefold()
            if any(names[pair] != 1 for names in name_counts):
                return False
            changed = True
        paired[old], reverse[new] = new, old
        pending.append((left_style, right_style))
        return True

    def compare(a, b, part_a, part_b, *, definition=False, numbering=False):
        a, b = deepcopy(a), deepcopy(b)
        if definition:
            b.set(_STYLE_ID, a.get(_STYLE_ID))
        for n, m in zip(a.iter(), b.iter()):
            if n.tag != m.tag:
                return False
            if numbering and not (_numbering_level_style(n) and _numbering_level_style(m)):
                continue
            if n.tag in _REFERENCE_TYPES or (definition and n.tag in _STYLE_EDGES):
                one, two = _reference_value(n), _reference_value(m)
                if not one or not two or not bind(one, two, _REFERENCE_TYPES.get(n.tag)):
                    return False
                m.set(_VALUE, one)
        return fingerprint(a, part_a) == fingerprint(b, part_b)

    def count_names(mapping):
        return Counter(
            (style.get(_STYLE_TYPE), name.casefold()) for style in mapping.values()
            for n in style.findall(_STYLE_NAME) if (name := _reference_value(n))
        )

    name_counts = tuple(count_names(x) for x in (before, after))
    if not compare(left, right, source_part or source.part, actual_part or actual.part):
        return False
    implicit = any(p.find(qn("w:pPr") + "/" + qn("w:pStyle")) is None for p in left.iter(qn("w:p")))
    if implicit:
        defaults = [[sid for sid, el in styles.items()
                     if el.get(_STYLE_TYPE) == "paragraph" and el.get(_DEFAULT) in ("1", "true", "on")]
                    for styles in (before, after)]
        if any(len(styles) != 1 for styles in defaults) or not bind(defaults[0][0], defaults[1][0], "paragraph"):
            return False

    def verify_bound_definitions():
        while pending:
            a, b = pending.pop()
            if not compare(a, b, source.part._styles_part, actual.part._styles_part, definition=True):
                return False
        return True

    if not verify_bound_definitions() or not changed:
        return False

    def defaults(document):
        part = document.part._styles_part
        return [fingerprint(node, part) for node in document.styles.element.findall(qn("w:docDefaults"))]

    def globals_for(document):
        return [rel for rel in document.part.rels.values() if rel.reltype in (RT.THEME, RT.NUMBERING)]

    old_globals, new_globals = (globals_for(doc) for doc in (source, actual))
    if (defaults(source) != defaults(actual)
            or [r.reltype for r in old_globals] != [r.reltype for r in new_globals]
            or any(r.is_external for r in old_globals + new_globals)):
        return False
    for a, b in zip(old_globals, new_globals):
        part_a, part_b = a.target_part, b.target_part
        if part_signature(part_a) == part_signature(part_b):
            continue
        # Native WPS can update an existing list level's paragraph style ID
        # as part of the same style reindex. No list/level/override or style
        # dependency may otherwise change. This is not list compaction.
        if (a.reltype != RT.NUMBERING or sum(r.reltype == RT.NUMBERING for r in old_globals) != 1
                or a.rId != b.rId or a.target_ref != b.target_ref or part_a.partname != part_b.partname
                or part_a.content_type != CT.WML_NUMBERING or part_b.content_type != CT.WML_NUMBERING
                or part_a.rels or part_b.rels):
            return False
        left_numbering, right_numbering = (getattr(part, "element", None) for part in (part_a, part_b))
        if (left_numbering is None or right_numbering is None
                or left_numbering.tag != _NUMBERING or right_numbering.tag != _NUMBERING
                or not compare(left_numbering, right_numbering, part_a, part_b, numbering=True)):
            return False
    return verify_bound_definitions()
