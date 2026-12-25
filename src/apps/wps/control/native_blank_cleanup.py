"""Read-only eligibility and source projection for WPS redundant blank paragraphs.

The writer is deliberately not called here. Host deletion must separately prove
that its bound, one-position range is exactly a paragraph delimiter (\r).
"""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections import Counter
from copy import deepcopy
from dataclasses import dataclass
import re

from docx.enum.style import WD_STYLE_TYPE
from docx.oxml.ns import qn
from docx.text.paragraph import Paragraph
from lxml import etree

from docxtool.document.engine.render_provenance import wps_navigation_bookmark
from docxtool.document.source_tape import utf16_length

_P = qn("w:p")
_PPR = qn("w:pPr")
_PSTYLE = qn("w:pStyle")
_R = qn("w:r")
_RPR = qn("w:rPr")
_T = qn("w:t")
_RSID = frozenset(qn("w:" + key) for key in ("rsidR", "rsidRDefault", "rsidRPr", "rsidP"))
# Explicit paragraph controls that would make a blank other than the ordinary
# default, including section, pagination, frames, tables, revision and list
# properties. The actual allowed default-style subset is intentionally smaller.
_DEFAULT_PROPERTIES = frozenset(qn("w:" + key) for key in (
    "jc", "ind", "spacing", "snapToGrid", "contextualSpacing", "widowControl",
    "wordWrap", "kinsoku", "overflowPunct", "topLinePunct", "autoSpaceDE", "autoSpaceDN", "adjustRightInd",
))
_ANCHOR_PROPERTIES = _DEFAULT_PROPERTIES | {_PSTYLE, qn("w:rPr")}
_MARK_CONTROLS = frozenset(qn("w:" + key) for key in (
    "rPrChange", "ins", "del", "moveFrom", "moveTo", "vanish", "webHidden", "specVanish", "rStyle", "rtl",
))


@dataclass(frozen=True)
class BlankDeletion:
    source_index: int
    host_paragraph_index: int
    range_start: int
    range_end: int


def _node_has_payload(node):
    # python-docx exposes derived text on CT_P/CT_R rather than lexical XML text.
    return bool((etree._Element.text.__get__(node) or "").strip() or (node.tail or "").strip())


def _ordinary_default_style(document):
    style = document.styles.default(WD_STYLE_TYPE.PARAGRAPH)
    if style is None or style._element.find(qn("w:basedOn")) is not None:
        return None
    styles = document.styles._element
    default = styles.find("/".join(qn("w:" + key) for key in ("docDefaults", "pPrDefault", "pPr")))
    direct = style._element.find(_PPR)
    for ppr in (default, direct):
        if ppr is not None and (
            any(child.tag not in _DEFAULT_PROPERTIES or len(child) for child in ppr)
            or ppr.attrib or _node_has_payload(ppr)
        ):
            return None
    # Explicitly hidden/default moved paragraph endings have no trustworthy
    # one-visible-line interpretation, even in a sequence of empty paragraphs.
    defaults = styles.find("/".join(qn("w:" + key) for key in ("docDefaults", "rPrDefault", "rPr")))
    if any(child is not None and any(node.tag in _MARK_CONTROLS for node in child)
           for child in (defaults, style._element.find(_RPR))):
        return None
    return style.style_id


def _ordinary_blank(element, default_style):
    """Exact marker-only source paragraph, not a paragraph of spaces/tabs."""
    if (default_style is None or element is None or element.tag != _P or set(element.attrib) - _RSID
            or _node_has_payload(element)):
        return False
    for child in element:
        if child.tag == _PPR:
            if child.attrib or _node_has_payload(child) or len(child) > 1:
                return False
            if len(child):
                pstyle = child[0]
                if (pstyle.tag != _PSTYLE or len(pstyle) or _node_has_payload(pstyle)
                        or dict(pstyle.attrib) != {qn("w:val"): default_style}):
                    return False
        elif child.tag == _R:
            # WPS or an OOXML producer may represent a truly empty Run.
            # Do not erase Run annotations, attributes, or a text-space.
            if child.attrib or _node_has_payload(child) or any(
                item.tag != _T or item.attrib or item.text or len(item) or _node_has_payload(item)
                for item in child
            ):
                return False
        else:
            return False
    return len(element.findall(_PPR)) <= 1


def _safe_anchor(paragraph):
    # The caller establishes the recognized role. This check keeps a
    # relationship/field, list, page break or another structural boundary
    # from being treated as an ordinary neighboring paragraph.
    if not paragraph.text.strip() or _node_has_payload(paragraph._p):
        return False
    for child in paragraph._p:
        if child.tag == _PPR:
            if any(item.tag not in _ANCHOR_PROPERTIES
                   or item.tag == _RPR and any(node.tag in _MARK_CONTROLS for node in item) for item in child):
                return False
        elif child.tag == _R:
            if any(item.tag not in {_RPR, _T}
                   or item.tag == _RPR and any(node.tag in _MARK_CONTROLS for node in item) for item in child):
                return False
        else:
            return False
    return True


def _bound_row(row, paragraph, selected):
    values = (row.get("host_paragraph_index"), row.get("range_start"), row.get("range_end"))
    if not all(type(value) is int and value >= 0 for value in values):
        return None
    index, start, end = values
    if (row.get("story_type") != "main" or row.get("is_in_table") is not False
            or row.get("is_table_row_end") or row.get("_terminal_section_break")
            or row.get("inline_picture_offsets") or row.get("raw_text") != paragraph.text
            or (selected is not None and index not in selected) or end - start != utf16_length(paragraph.text) + 1):
        return None
    return index, start, end


def plan_redundant_blank_deletions(document, host_rows, *, body_anchor_indexes, protected_indexes=(),
                                    selected_host_indexes=None, retain=1):
    """Return approved structural candidates as original positions, high to low.

    host_rows are the main-story rows already bound to top-level paragraphs.
    body_anchor_indexes come from trusted recognition/render provenance, not
    user-provided plaintext. Unknown roles and protected indexes are excluded.
    The last empty paragraph in every cluster remains, so deleting any
    candidate only merges into another equivalent empty paragraph.
    """
    if type(retain) is not int or retain < 1:
        raise ValueError("WPS_BLANK_RETAIN_INVALID")
    safe_style = _ordinary_default_style(document)
    paragraphs = document.paragraphs
    if safe_style is None or len(host_rows) != len(paragraphs):
        return ()
    anchors, protected = set(body_anchor_indexes), set(protected_indexes)
    selected = None if selected_host_indexes is None else set(selected_host_indexes)
    # Consecutive paragraph indices are insufficient: a table or a content
    # control between them is a real physical join barrier.
    by_element = {p._p: i for i, p in enumerate(paragraphs)}
    positions = []
    left, blanks = None, []
    for element in document._element.body:
        index = by_element.get(element)
        if index is None or index in protected:
            left, blanks = None, []
            continue
        if _ordinary_blank(element, safe_style):
            if left is not None:
                blanks.append(index)
            continue
        anchor = index in anchors and _safe_anchor(paragraphs[index])
        if anchor and left is not None and len(blanks) > retain:
            indexes = (left, *blanks, index)
            bounds = [_bound_row(host_rows[i], paragraphs[i], selected) for i in indexes]
            if all(bound is not None for bound in bounds) and all(
                current[0] + 1 == following[0] and current[2] == following[1]
                for current, following in zip(bounds, bounds[1:])
            ):
                positions.extend(BlankDeletion(i, *bound) for i, bound in zip(blanks[:-retain], bounds[1:]))
        left, blanks = (index if anchor else None), []
    return tuple(reversed(positions))


def project_body_after_blank_deletions(document, deletions):
    """Clone the body minus the planned markers, without editing the document.

    The caller can rebind surviving source indexes against this projection, or
    compare it with supplied post-deletion XML in an independent fixture.
    """
    result = deepcopy(document._element.body)
    cloned = result.findall(_P)
    safe_style = _ordinary_default_style(document)
    previous = len(cloned)
    for item in deletions:
        if (type(item.source_index) is not int or not 0 < item.source_index < min(previous, len(cloned) - 1)
                or not _ordinary_blank(cloned[item.source_index], safe_style)
                or not _ordinary_blank(cloned[item.source_index].getnext(), safe_style)):
            raise ValueError("WPS_BLANK_SOURCE_MAPPING")
        result.remove(cloned[item.source_index])
        previous = item.source_index
    return result


_PARA_ID = qn("w14:paraId")
_HINT = qn("w:hint")
_HEX = re.compile(r"[0-9A-Fa-f]{8}\Z", re.ASCII)
_LANG = re.compile(r"[A-Za-z]{2,8}(?:-[A-Za-z0-9]{1,8})*\Z", re.ASCII)
_BOOKMARK_TAGS = {qn("w:bookmarkStart"), qn("w:bookmarkEnd")}


@dataclass(frozen=True)
class TitleBlankDeletion:
    source_index: int
    host_index: int
    start: int
    end: int
    para_id: str | None
    title_index: int
    side: str


def _paragraph_id(p):
    raw = p.get(_PARA_ID)
    if raw is None:
        return None
    if _HEX.fullmatch(raw) is None or not 0 < int(raw, 16) < 0x80000000:
        raise ValueError("invalid_paraId")
    return raw.upper()


def _title_blank_id_counts(body):
    values = []
    for p in body.iter(_P):
        try:
            value = _paragraph_id(p)
        except ValueError:
            continue  # An unrelated malformed annotation is not an eligible deletion.
        if value is not None:
            values.append(value)
    return Counter(values)


def _only_empty_marker_metadata(mark):
    if mark.attrib or _node_has_payload(mark):
        return False
    tags = [c.tag for c in mark]
    if len(tags) != len(set(tags)):
        return False
    for prop in mark:
        if len(prop) or _node_has_payload(prop):
            return False
        if prop.tag == qn("w:rFonts"):
            if set(prop.attrib) != {_HINT} or prop.get(_HINT) not in {"default", "eastAsia", "cs"}:
                return False
        elif prop.tag == qn("w:lang"):
            if (
                not prop.attrib
                or set(prop.attrib) - {qn("w:" + a) for a in ("val", "eastAsia", "bidi")}
                or not all(_LANG.fullmatch(v) for v in prop.attrib.values())
            ):
                return False
        else:
            return False
    return True


def _title_blank_paragraph(element, default_style, ids):
    try:
        ident = _paragraph_id(element)
    except ValueError:
        return False
    if ident is not None and ids[ident] != 1:
        return False
    # Passage is an eligibility projection, not editing the source. An extra
    # object/control/spacing/rPr child or literal whitespace remains blocking.
    clone = deepcopy(element)
    clone.attrib.pop(_PARA_ID, None)
    ppr = clone.find(_PPR)
    if ppr is not None:
        marks = ppr.findall(_RPR)
        if marks:
            if len(marks) != 1 or not _only_empty_marker_metadata(marks[0]):
                return False
            ppr.remove(marks[0])
    return _ordinary_blank(clone, default_style)


def _title_blank_anchor(paragraph):
    if _safe_anchor(paragraph):
        return True
    element = paragraph._p
    idx = wps_navigation_bookmark(list(element))
    if idx is None or sum(node.tag in _BOOKMARK_TAGS for node in element.iter()) != 2:
        return False
    ident = element[idx].get(qn("w:id"))
    root = element.getroottree().getroot()
    if any(sum(x.get(qn("w:id")) == ident for x in root.iter(tag)) != 1 for tag in _BOOKMARK_TAGS):
        return False
    if sum(x.get(qn("w:name")) == "_GoBack" for x in root.iter(qn("w:bookmarkStart"))) != 1:
        return False
    clone = deepcopy(element)
    del clone[idx : idx + 2]
    return _safe_anchor(Paragraph(clone, paragraph._parent))


def _protected_title_blank_blocks(body):
    """Keep marker-only rows inside an existing cross-paragraph anchored range."""
    pairs = {
        qn("w:" + kind + suffix): (kind, suffix == "Start")
        for kind in ("bookmark", "commentRange", "perm", "moveFromRange", "moveToRange")
        for suffix in ("Start", "End")
    }
    stories = {qn("w:" + name) for name in ("txbxContent", "footnote", "endnote")}
    active = Counter()
    field = qn("w:fldChar")
    field_depth = 0
    protected = set()
    for block in body:
        if field_depth or active:
            protected.add(block)
        for item in block.iter():
            if item.tag != field and item.tag not in pairs:
                continue
            if any(parent.tag in stories for parent in item.iterancestors()):
                continue
            if item.tag == field:
                kind = item.get(qn("w:fldCharType"))
                if kind == "begin":
                    field_depth += 1
                elif kind == "end" and field_depth:
                    field_depth -= 1
            elif item.tag in pairs:
                kind, entering = pairs[item.tag]
                entry = (kind, item.get(qn("w:id")))
                if entering:
                    active[entry] += 1
                elif active.get(entry, 0) > 1:
                    active[entry] -= 1
                else:
                    active.pop(entry, None)
    return protected



def plan_title_adjacent_blanks(
    doc, rows, *, title2_indexes, selected_host_indexes=None, protected_indexes=()
):
    """Find only the blank immediately before/after each proven physical title2.

    Input roles are authoritative post-recognition source indexes. A heading
    style, short text or visual repagination must not broaden that role or the
    immutable original host selection. Each planned deletion is a single
    UTF-16 paragraph marker, not a run deletion or paragraph-format edit.
    """
    if not title2_indexes:
        return ()
    ps = doc.paragraphs
    if not ps or len(ps) != len(rows):
        return ()
    default = _ordinary_default_style(doc)
    if default is None:
        return ()
    body = doc._element.body
    covered_blocks = _protected_title_blank_blocks(body)
    ids = _title_blank_id_counts(body)
    index = {p._p: i for i, p in enumerate(ps)}
    selected = None if selected_host_indexes is None else set(selected_host_indexes)
    protected = set(protected_indexes)
    found = {}
    for h in sorted(set(i for i in title2_indexes if type(i) is int)):
        if not 0 <= h < len(ps) or h in protected or not _title_blank_anchor(ps[h]):
            continue
        head = ps[h]._p
        if _bound_row(rows[h], ps[h], selected) is None:
            continue
        for side, e in (("before", head.getprevious()), ("after", head.getnext())):
            if e not in index or e in covered_blocks:
                continue
            k = index[e]
            if k in found or k in protected or not _title_blank_paragraph(e, default, ids):
                continue
            # Never straddle a physical section/story/object boundary; ensure
            # marker joins into the following known ordinary paragraph, not a
            # table or a protected row. A potentially redundant run is handled
            # only at its directly adjacent edge, not by this rule globally.
            before, after = e.getprevious(), e.getnext()
            if before not in index or after not in index:
                continue
            left_index, right_index = index[before], index[after]
            if left_index in protected or right_index in protected:
                continue
            if not (
                _title_blank_anchor(ps[right_index]) or _title_blank_paragraph(after, default, ids)
            ):
                continue
            bs = [
                _bound_row(rows[n], ps[n], selected if n in (h, k) else None)
                for n in (left_index, k, right_index)
            ]
            if any(b is None for b in bs):
                continue
            if any(a[0] + 1 != b[0] or a[2] != b[1] for a, b in zip(bs, bs[1:])):
                continue
            host, start, end = bs[1]
            if end - start != 1:
                continue
            found[k] = TitleBlankDeletion(k, host, start, end, _paragraph_id(e), h, side)
    return tuple(found[i] for i in sorted(found, reverse=True))


def project_body_after_title_blank_deletions(doc, operations):
    """Return a clone of the exact source body with approved markers removed."""
    body = deepcopy(doc._element.body)
    paras = body.findall(_P)
    sources = doc.paragraphs
    ids = _title_blank_id_counts(doc._element.body)
    default = _ordinary_default_style(doc)
    prior = len(paras)
    for op in operations:
        if not isinstance(op, TitleBlankDeletion):
            raise ValueError("WPS_TITLE_BLANK_SOURCE_MAPPING")
        i = op.source_index
        anchor = op.title_index
        if (
            type(i) is not int
            or type(anchor) is not int
            or not 0 < i < min(prior, len(paras) - 1)
            or not 0 <= anchor < len(paras)
            or op.end != op.start + 1
            or op.side not in ("before", "after")
            or anchor != i + (1 if op.side == "before" else -1)
            or not _title_blank_anchor(sources[anchor])
            or not _title_blank_paragraph(sources[i]._p, default, ids)
            or _paragraph_id(sources[i]._p) != op.para_id
        ):
            raise ValueError("WPS_TITLE_BLANK_SOURCE_MAPPING")
        source = sources[i]._p
        anchor_node = sources[anchor]._p
        if (source.getnext() if op.side == "before" else source.getprevious()) is not anchor_node:
            raise ValueError("WPS_TITLE_BLANK_SOURCE_MAPPING")
        body.remove(paras[i])
        prior = i
    return body


def project_host_rows_after_title_blank_deletions(rows, operations):
    """Expected binding of surviving main-story rows from the original selection.

    This does not make original COM references safe to reuse. The host must
    collect and compare fresh live rows after deletion. Use persisted original
    source indexes to map a selection, never a new set of visible page numbers.
    """
    targets = {d.host_index: d for d in operations}
    offsets = sorted(d.start for d in operations)
    ends = sorted(d.end for d in operations)
    indexes = sorted(targets)
    if (
        len(indexes) != len(offsets)
        or len(offsets) != len(set(offsets))
        or any(d.end != d.start + 1 for d in operations)
    ):
        raise ValueError("WPS_TITLE_BLANK_HOST_MAPPING")
    seen = set()
    result = []
    last_index = -1
    for row in rows:
        i, s, e = (row[k] for k in ("host_paragraph_index", "range_start", "range_end"))
        if (
            row.get("story_type") != "main"
            or not all(type(v) is int and v >= 0 for v in (i, s, e))
            or s > e
            or i <= last_index
        ):
            raise ValueError("WPS_TITLE_BLANK_HOST_MAPPING")
        last_index = i
        if i in targets:
            op = targets[i]
            if (
                i in seen
                or (s, e, row["raw_text"], row["is_in_table"]) != (op.start, op.end, "", False)
                or row.get("_terminal_section_break")
                or row.get("is_table_row_end")
                or row.get("inline_picture_offsets")
            ):
                raise ValueError("WPS_TITLE_BLANK_HOST_MAPPING")
            seen.add(i)
            continue
        if bisect_left(offsets, e) != bisect_right(ends, s):
            raise ValueError("WPS_TITLE_BLANK_HOST_MAPPING")
        new_index = i - bisect_left(indexes, i)
        new = dict(
            row,
            host_paragraph_index=new_index,
            range_start=s - bisect_right(ends, s),
            range_end=e - bisect_right(ends, e),
        )
        for key in ("story_paragraph_index", "host_paragraph_id"):
            if key in new:
                if key == "story_paragraph_index":
                    new[key] = row[key] - bisect_left(indexes, i)
                else:
                    new[key] = f"main:{new_index:06d}"
        result.append(new)
    if seen != set(targets):
        raise ValueError("WPS_TITLE_BLANK_HOST_MAPPING")
    return result


def verify_title_blank_only_projection(original, actual, deletions):
    """Exact pre-format structural receipt: no unrelated body or ID changed.

    In a combined format transaction this check belongs immediately after the
    isolated structural writes and before formatting. For later formatted
    readback use the projected body as the reference for permitted changes.
    """
    expected = project_body_after_title_blank_deletions(original, deletions)
    if etree.tostring(expected, method="c14n", exclusive=True) != etree.tostring(
        actual._element.body, method="c14n", exclusive=True
    ):
        raise ValueError("WPS_TITLE_BLANK_READBACK_MISMATCH")


def verify_formatted_title_blank_projection(original, actual, deletions):
    """Return the exact projected source body for normal formatted readback.

    Body structure, offsets, formatting, headers and footers still go
    through the existing verifier using this source. Before that comparison,
    confirm the actual surviving IDs and top-level body text match precisely.
    """
    projected = project_body_after_title_blank_deletions(original, deletions)
    if tuple(p.get(_PARA_ID) for p in projected.iter(_P)) != tuple(
        p.get(_PARA_ID) for p in actual._element.body.iter(_P)
    ):
        raise ValueError("WPS_TITLE_BLANK_READBACK_MISMATCH")
    if [Paragraph(p, original._body).text for p in projected.findall(_P)] != [
        p.text for p in actual.paragraphs
    ]:
        raise ValueError("WPS_TITLE_BLANK_READBACK_MISMATCH")
    return projected


def remap_title_blank_source_indexes(indexes, deletions):
    removed = sorted(edit.source_index for edit in deletions)
    removed_set = set(removed)
    return tuple(i - bisect_left(removed, i) for i in indexes if i not in removed_set)
