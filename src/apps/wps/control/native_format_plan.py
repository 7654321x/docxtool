"""Translate the *rendered* official DOCX to reversible WPS property writes.

No recognition, typography rules, template defaults, or host calls belong here.
Every target must be writable. Source-only decorations can instead be
preserved with a receipt bound to the original, private document snapshot.
"""

from __future__ import annotations

from collections import Counter
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import asdict
from functools import lru_cache
from hashlib import sha256
from io import BytesIO
from math import isfinite
from pathlib import Path
from typing import Any

from docx import Document
from docx.enum.style import WD_STYLE_TYPE
from docx.opc.constants import CONTENT_TYPE as CT, RELATIONSHIP_TYPE as RT
from docx.oxml.ns import qn
from lxml.etree import QName, XMLParser, fromstring, tostring

from docxtool.document.analysis.letterhead import detect_letterhead
from docxtool.document.engine.line_breaks import (
    SOURCE_LAYOUT_DEFAULTS, SourceLayoutError, paragraph_source_layout, source_layout_value,
)
from docxtool.document.engine.render_provenance import (
    RENDERED_PACKAGE_DIGEST, SOURCE_PACKAGE_DIGEST, TRACE_KEY, wps_navigation_bookmark, writable_breaks,
)
from docxtool.document.engine.sections import OFFICIAL_GRID_FONT_SIZE_PT, doc_grid_char_space
from docxtool.document.engine.style_catalog import is_catalog_custom_paragraph_style
from docxtool.document.importing.binding_view import raw_binding_text
from docxtool.document.source_tape import utf16_length

from .native_blank_cleanup import plan_title_adjacent_blanks
from . import native_numbering
from .native_host_binding import isolated_hyperlink_field, isolated_identities, isolated_inline_mark, isolated_leading_empty
from .native_page_box import (
    empty_page_headers, owned_shape_metadata, read_engine_outside_page_boxes, read_new_outside_page_boxes,
    read_owned_page_boxes, verify_native_page_box_parts, wps_page_field_blocker,
)
from .native_row_margins import strip_redundant_wps_row_margins
from .native_style_preservation import equivalent_wps_style_renumbering, protected_style_roots
from .native_table_format import TableFormatError, build_table_plan, project_live_table, project_table


class NativeFormatPlanError(ValueError):
    def __init__(self, code, evidence=None):
        self.code = code
        self.evidence = evidence
        super().__init__(code)


def _require(condition, reason):
    if not condition:
        raise NativeFormatPlanError("WPS_NATIVE_PLAN_" + reason)


@contextmanager
def _plan_location(**location):
    try:
        yield
    except NativeFormatPlanError as exc:
        # Prefer the closest owner. Locations are code labels and indices,
        # never style titles, field values or document text.
        exc.evidence = {**location, **(exc.evidence or {})}
        raise


def _digest(text):
    return sha256(text.encode("utf-8")).hexdigest()


def _name(tag):
    return QName(tag).localname


def _val(node, name="val", default=None):
    _require(node is not None, "PROPERTY_MISSING")
    return node.get(qn("w:" + name), default)


def _flag(raw):
    _require(raw in (None, "1", "true", "on", "0", "false", "off"), "PROPERTY_VALUE")
    return raw not in ("0", "false", "off")


def _num(raw, divisor=1):
    try:
        return int(raw) / divisor if divisor != 1 else int(raw)
    except (ValueError, TypeError, OverflowError) as exc:
        raise NativeFormatPlanError("WPS_NATIVE_PLAN_PROPERTY_VALUE") from exc


def _attrset(node, allowed):
    if not set(node.attrib).issubset({qn("w:" + key) for key in allowed}):
        name = _name(node.tag)
        allowed_labels = {"ind", "spacing", "jc", "docGrid", "pgSz", "pgMar", "rFonts", "color",
                          "contextualSpacing", "pageBreakBefore", "snapToGrid", "outlineLvl", "lang"}
        raise NativeFormatPlanError("WPS_NATIVE_PLAN_PROPERTY_UNSUPPORTED", {
            "property_name": name if name in allowed_labels else "unmapped",
            "property_action": "unsupported_xml_attributes",
        })


_ALIGN = {"left": 0, "center": 1, "right": 2, "both": 3, "distribute": 4}
_PFLAGS = {
    "keepNext": "KeepWithNext", "keepLines": "KeepTogether", "widowControl": "WidowControl",
    "contextualSpacing": "NoSpaceBetweenParagraphsOfSameStyle", "pageBreakBefore": "PageBreakBefore",
    "snapToGrid": "DisableLineHeightGrid",
}
_LINE_BREAK_FLAGS = {"kinsoku": "FarEastLineBreakControl", "overflowPunct": "HangingPunctuation"}


def _line_break_flag(ppr, child, tag):
    # Both are direct CT_OnOff values (including bare = true), not toggles.
    with _plan_location(property_group="paragraph_ooxml", property_name=tag, property_action="read_line_break"):
        _require(len(ppr.findall(child.tag)) == 1 and not len(child) and child.text is None
                 and set(child.attrib) <= {qn("w:val")}, "PARAGRAPH_PROPERTY_UNSUPPORTED")
        return _flag(_val(child))


_LANG_ATTRS = {qn("w:" + k) for k in ("val", "eastAsia", "bidi")}
_MARK_FLAGS = {"b", "bCs", "i", "iCs", "caps", "smallCaps", "strike", "dstrike", "noProof", "snapToGrid"}
_MARK_NUMBERS = {"sz", "szCs", "kern", "position", "spacing"}
_MARK_ATTRIBUTES = {
    "rFonts": {qn("w:" + k) for k in ("hint", "ascii", "eastAsia", "hAnsi", "cs", "asciiTheme",
                                      "eastAsiaTheme", "hAnsiTheme", "cstheme", "csTheme")},
    "lang": _LANG_ATTRS,
    "color": {qn("w:" + k) for k in ("val", "themeColor", "themeTint", "themeShade")},
    "u": {qn("w:" + k) for k in ("val", "color", "themeColor", "themeTint", "themeShade")},
}
_MARK_NAMES = _MARK_FLAGS | _MARK_NUMBERS | set(_MARK_ATTRIBUTES) | {"u", "vertAlign"}
_MARK_DIAGNOSTICS = _MARK_NAMES | {"ins", "del", "moveFrom", "moveTo", "rPrChange", "vanish", "webHidden",
                                   "rtl", "specVanish", "rStyle", "shd", "highlight", "bdr"}
# Flat CT_RPr decorations have no native setter. Unknown scalar extensions
# require a private original-vs-live receipt. Never allow revisions or hidden text.
_MARK_PRESERVE_ONLY = {"outline", "shadow", "emboss", "imprint", "w", "effect", "fitText", "cs",
                       "em", "eastAsianLayout", "oMath", "highlight", "bdr", "shd"}
_WORD_NS = QName(qn("w:val")).namespace
_EXTENSION_NS = {"http://schemas.microsoft.com/office/word/2010/wordml",
                 "http://schemas.microsoft.com/office/word/2012/wordml"}
_NON_DECORATIONS = {
    "ins", "del", "moveFrom", "moveTo", "rPrChange", "pPrChange", "vanish", "webHidden", "specVanish",
    "rtl", "bidi", "rStyle", "pStyle", "numPr", "sectPr", "fldChar", "fldSimple", "instrText", "delText",
    "footnoteReference", "endnoteReference", "commentReference", "drawing", "pict", "object", "sdt",
    "bookmarkStart", "bookmarkEnd", "hyperlink", "t", "r", "p", "tbl", "br", "tab", "pPr", "rPr",
    "textDirection", "framePr", "mirrorIndents", "tabs", "pBdr", "cs", "oMath", "rPrDefault", "pPrDefault",
    "delInstrText", "sym", "permStart", "permEnd", "customXml", "proofErr", "ruby", "subDoc",
    "moveFromRangeStart", "moveFromRangeEnd", "moveToRangeStart", "moveToRangeEnd",
}


def _simple_property(node):
    return not len(node) and not (node.text or "").strip() and not (node.tail or "").strip()


def _flat_metadata(node, *, known_mark=False):
    """Opaque values stay in Python, never become plan keys, setters or diagnostic names."""
    if not isinstance(node.tag, str) or not _simple_property(node):
        return False
    tag = QName(node)
    return (tag.namespace in _EXTENSION_NS | {_WORD_NS} and (known_mark or tag.localname not in _NON_DECORATIONS)
            and all(QName(key).namespace in {_WORD_NS, tag.namespace} for key in node.attrib))


def _opaque_scalar(node, tag):
    # Only source-local Word values with no relationship or children. Do
    # not consume bare unknown switches or arbitrary namespaces as defaults.
    return (tag.namespace == _WORD_NS and tag.localname not in _NON_DECORATIONS
            and set(node.attrib) == {qn("w:val")} and bool(_val(node).strip()) and _simple_property(node))


def _valid_language(node):
    return (_simple_property(node) and set(node.attrib) <= _LANG_ATTRS
            and all(value.strip() for value in node.attrib.values()))


def _language_values(node):
    return {key: value.lower() for key, value in node.attrib.items()}


def _paragraph_mark_values(ppr, *, preserve_unmapped=False, verified_extensions=False):
    """Read direct end-mark values only. Never apply them to any text Run."""
    marks = ppr.findall(qn("w:rPr")) if ppr is not None else []
    if not marks:
        return {}
    mark = marks[0]
    reason = "PARAGRAPH_PROPERTY_UNSUPPORTED"
    values, opaque = {}, {}
    with _plan_location(property_group="paragraph_ooxml", property_name="rPr",
                        property_action="validate_paragraph_mark", observed_count=len(marks)):
        _require(len(marks) == 1 and not mark.attrib and not (mark.text or "").strip()
                 and not (mark.tail or "").strip(), reason)
        for child in mark:
            name = _name(child.tag) if isinstance(child.tag, str) else None
            known = name in _MARK_DIAGNOSTICS and child.tag == qn("w:" + name)
            with _plan_location(observed_part=name if known else "unmapped", observed_count=len(mark)):
                # A mark-only decoration need not be expressible as a Font
                # setter. Allow a flat, relationship-free Word property only
                # on the path that compares its exact identity and attributes
                # with the original snapshot after writing. Never log the tag.
                if verified_extensions and known and name == "rtl":
                    _require(name not in values and _simple_property(child) and set(child.attrib) == {qn("w:val")}
                             and _val(child) in ("off", "false", "0"), reason)
                    values[name] = False
                    continue
                if preserve_unmapped and ((name in _MARK_PRESERVE_ONLY and child.tag == qn("w:" + name))
                                          or (verified_extensions and name not in _MARK_DIAGNOSTICS)):
                    _require(_flat_metadata(child, known_mark=name in _MARK_PRESERVE_ONLY)
                             and child.tag not in opaque, reason)
                    opaque[child.tag] = tuple(sorted(child.attrib.items()))
                    continue
                _require(known and name in _MARK_NAMES and name not in values and _simple_property(child), reason)
                raw = _val(child)
                _require(set(child.attrib) <= _MARK_ATTRIBUTES.get(name, {qn("w:val")}), reason)
                if name in _MARK_FLAGS:
                    _require(raw in (None, "1", "true", "on", "0", "false", "off"), reason)
                    values[name] = _flag(raw)
                elif name in _MARK_NUMBERS:
                    _require(raw and len(raw) <= 11 and raw.isascii()
                             and (raw[1:] if raw.startswith("-") else raw).isdigit(), reason)
                    number = int(raw)
                    _require((name not in ("sz", "szCs") or number > 0) and (name != "kern" or number >= 0), reason)
                    values[name] = number
                else:
                    _require(all(value.strip() for value in child.attrib.values()), reason)
                    if name == "lang":
                        values[name] = _language_values(child)
                        continue
                    if name == "rFonts":
                        _require(_val(child, "hint") in (None, "default", "eastAsia", "cs"), reason)
                    elif name == "color":
                        _require(raw is not None and (raw == "auto" or
                                 (len(raw) == 6 and all(c in "0123456789abcdefABCDEF" for c in raw))), reason)
                        values[name] = {key: (value if key == qn("w:themeColor") else value.lower())
                                        for key, value in child.attrib.items()}
                        continue
                    elif name == "vertAlign":
                        _require(raw in ("baseline", "superscript", "subscript"), reason)
                    elif name == "u":
                        _require(raw is not None, reason)
                    values[name] = dict(child.attrib)
    if opaque:
        values["unmapped"] = opaque
    return values


def _direct_shading_signature(ppr):
    if ppr is None:
        return ()
    nodes = ppr.findall(qn("w:shd"))
    if not nodes:
        return ()
    # Compare literal values exactly. Only a negotiated ordinary paragraph
    # reset may remove a fill, never substitute a different colour.
    node = nodes[0]
    fill = _val(node, "fill") or ""
    with _plan_location(property_group="paragraph_ooxml", property_name="shd",
                        property_action="validate_source_shading"):
        _require(len(nodes) == 1 and _flat_metadata(node) and _val(node) is not None
                 and (not fill or fill == "auto" or (len(fill) == 6
                      and all(c in "0123456789abcdefABCDEF" for c in fill))),
                 "PARAGRAPH_PROPERTY_UNSUPPORTED")
    return tuple(sorted(node.attrib.items()))


def _empty_paragraph_tabs(ppr):
    if ppr is None:
        return ()
    nodes = ppr.findall(qn("w:tabs"))
    if not nodes:
        return ()
    owner = ppr.getparent()
    node = nodes[0]
    with _plan_location(property_group="paragraph_ooxml", property_name="tabs",
                        property_action="validate_empty_source_tabs"):
        _require(owner is not None and owner.tag == qn("w:p") and len(owner) == 1
                 and len(nodes) == 1 and not node.attrib and node.text is None and len(node) > 0,
                 "PARAGRAPH_PROPERTY_UNSUPPORTED")
        for tab in node:
            _require(tab.tag == qn("w:tab") and not len(tab) and tab.text is None,
                     "PARAGRAPH_PROPERTY_UNSUPPORTED")
            _attrset(tab, ("val", "pos", "leader"))
            _require(_val(tab) in ("left", "center", "right", "decimal", "bar", "clear", "num", "start", "end")
                     and _val(tab, "leader") in (None, "none", "dot", "hyphen", "underscore", "heavy", "middleDot")
                     and 0 <= _num(_val(tab, "pos")) <= 32767, "PARAGRAPH_PROPERTY_UNSUPPORTED")
    return tuple(tuple(sorted(tab.attrib.items())) for tab in node)


def _explicit_ltr(ppr, action="require_explicit_off"):
    """Only explicit off is inert. An empty bidi element means right-to-left."""
    nodes = ppr.findall(qn("w:bidi")) if ppr is not None else []
    if not nodes:
        return False
    node = nodes[0]
    with _plan_location(property_group="paragraph_ooxml", property_name="bidi",
                        property_action=action):
        _require(len(nodes) == 1 and _simple_property(node) and set(node.attrib) == {qn("w:val")}
                 and _val(node) in ("0", "false", "off"), "PARAGRAPH_PROPERTY_UNSUPPORTED")
    return True


def _direction_checker(document, styles):
    if document.styles._element.find(".//" + qn("w:bidi")) is None:
        return None
    defaults = document.styles._element.findall("/".join(
        qn("w:" + name) for name in ("docDefaults", "pPrDefault", "pPr")))

    @lru_cache(maxsize=None)
    def check(style_id):
        # Walk only actual bindings. Never let an unrelated style decide the
        # direction of another paragraph, even if that style is malformed.
        found = False
        for ppr in defaults:
            found |= _explicit_ltr(ppr, "verify_direction_inheritance")
        for key in _style_chain(style_id, styles):
            for ppr in styles[key].findall(qn("w:pPr")):
                found |= _explicit_ltr(ppr, "verify_direction_inheritance")
        return found

    return check


def _paragraph_values(ppr, *, source_direct=False, source_reference=False, preserve_mark=False,
                      verified_extensions=False, metadata=None):
    result = {}
    if ppr is None:
        return result
    for child in ppr:
        if metadata and child.tag in metadata:
            continue
        tag = _name(child.tag)
        _require(child.tag == qn("w:" + tag), "PROPERTY_UNSUPPORTED")
        val = _val(child)
        if tag in ("pStyle", "sectPr"):
            continue  # represented separately by the binding/section owner
        if (tag == "numPr" and (source_direct or source_reference)
                and native_numbering.inactive_numbering(ppr, style=source_reference)):
            continue
        if tag == "rPr" and source_direct:
            _paragraph_mark_values(ppr, preserve_unmapped=preserve_mark, verified_extensions=verified_extensions)
            continue
        if tag == "bidi":
            _explicit_ltr(ppr)
            continue
        if tag in SOURCE_LAYOUT_DEFAULTS:
            # Source layout controls are independent from the formatting
            # profile. Do not enqueue a setter solely because WPS emits
            # the direct option, including a bare most-common default.
            try:
                source_layout_value(ppr, child, tag)
            except SourceLayoutError as exc:
                raise NativeFormatPlanError("WPS_NATIVE_PLAN_PARAGRAPH_PROPERTY_UNSUPPORTED", {
                    "property_group": "paragraph_ooxml", "property_name": tag,
                    "property_action": "validate_source_layout",
                }) from exc
        elif tag == "shd" and source_direct:
            _direct_shading_signature(ppr)
        elif tag == "tabs" and source_direct:
            _empty_paragraph_tabs(ppr)
        elif tag in _LINE_BREAK_FLAGS:
            result[_LINE_BREAK_FLAGS[tag]] = _line_break_flag(ppr, child, tag)
        elif tag in _PFLAGS:
            _attrset(child, ("val",))
            result[_PFLAGS[tag]] = not _flag(val) if tag == "snapToGrid" else _flag(val)
        elif tag == "jc":
            _attrset(child, ("val",))
            _require(val in _ALIGN, "PROPERTY_UNSUPPORTED")
            result["Alignment"] = _ALIGN[val]
        elif tag == "outlineLvl":
            _attrset(child, ("val",))
            level = _num(val)
            _require(0 <= level <= 9, "PROPERTY_VALUE")
            result["OutlineLevel"] = level + 1
        elif tag == "ind":
            _attrset(child, ("left", "right", "firstLine", "hanging", "leftChars", "rightChars",
                             "firstLineChars", "hangingChars"))
            for key, attr, sign in (("left", "LeftIndent", 1), ("right", "RightIndent", 1),
                                    ("firstLine", "FirstLineIndent", 1), ("hanging", "FirstLineIndent", -1)):
                # OOXML character units supersede the matching fallback twips.
                if (raw := _val(child, key + "Chars")) is not None:
                    result["CharacterUnit" + attr] = sign * _num(raw, 100)
                elif (raw := _val(child, key)) is not None:
                    result[attr] = sign * _num(raw, 20)
        elif tag == "spacing":
            _attrset(child, ("before", "after", "line", "lineRule", "beforeLines", "afterLines",
                             "beforeAutospacing", "afterAutospacing"))
            for key in ("before", "after"):
                if (raw := _val(child, key + "Lines")) is not None:
                    lines = _num(raw, 100)
                    result["LineUnit" + key.title()] = lines
                    # Real WPS retains the old point value when LineUnit is zero,
                    # even if COM reports zero line units. Preserve an explicit joint
                    # zero from the Engine with both native properties.
                    if lines == 0 and (points := _val(child, key)) is not None and _num(points) == 0:
                        result["Space" + key.title()] = 0
                elif (raw := _val(child, key)) is not None:
                    result["Space" + key.title()] = _num(raw, 20)
                if (raw := _val(child, key + "Autospacing")) is not None:
                    result["Space" + key.title() + "Auto"] = _flag(raw)
            if (raw := _val(child, "line")) is not None:
                rule = _val(child, "lineRule", "auto")
                if rule == "auto":
                    # Native multiples use LinesToPoints(1) from the Host; do not
                    # guess a font-dependent value for arbitrary multiples.
                    simple = {240: 0, 360: 1, 480: 2}
                    with _plan_location(property_group="paragraph_ooxml", property_name="spacing",
                                        property_action="compare_line_spacing",
                                        failure_reason="unsupported_auto_line_spacing"):
                        multiple = _num(raw)
                        if multiple in simple:
                            result["LineSpacingRule"] = simple[multiple]
                        else:
                            # Source-only metadata proves there is an old COM
                            # value to journal. Writer reads actual points before
                            # replacing it with the authoritative target rule.
                            _require((source_direct or source_reference) and 0 < multiple <= 32767,
                                     "PROPERTY_UNSUPPORTED")
                            result["LineSpacingRule"] = 5
                else:
                    _require(rule in ("atLeast", "exact"), "PROPERTY_UNSUPPORTED")
                    result.update(LineSpacingRule=3 if rule == "atLeast" else 4, LineSpacing=_num(raw, 20))
        else:
            # Tag names outside the known schema may be user-controlled.
            known_unmapped = {
                "bidi", "cnfStyle", "divId", "framePr", "mirrorIndents",
                "numPr", "outlineLvl", "pBdr", "rPr", "shd", "suppressAutoHyphens",
                "suppressLineNumbers", "suppressOverlap", "tabs", "textDirection",
            }
            raise NativeFormatPlanError("WPS_NATIVE_PLAN_PARAGRAPH_PROPERTY_UNSUPPORTED", {
                "property_group": "paragraph_ooxml", "property_name": tag if tag in known_unmapped else "unmapped",
            })
    return result


def _font_values(rpr):
    result = {}
    if rpr is None:
        return result
    for child in rpr:
        tag, val = _name(child.tag), _val(child)
        _require(child.tag == qn("w:" + tag), "PROPERTY_UNSUPPORTED")
        if tag == "rFonts":
            _attrset(child, ("eastAsia", "ascii", "hAnsi", "cs", "hint"))
            _require(_val(child, "hint") in (None, "eastAsia", "default"), "FONT_HINT_UNSUPPORTED")
            for key, prop in (("eastAsia", "NameFarEast"), ("ascii", "NameAscii"),
                              ("hAnsi", "NameOther"), ("cs", "NameBi")):
                if _val(child, key) is not None:
                    result[prop] = _val(child, key)
            continue
        _attrset(child, ("val",))
        if tag in ("b", "bCs", "i", "iCs"):
            result[{"b": "Bold", "bCs": "BoldBi", "i": "Italic", "iCs": "ItalicBi"}[tag]] = _flag(val)
        elif tag in ("sz", "szCs", "spacing"):
            prop, unit = {"sz": ("Size", 2), "szCs": ("SizeBi", 2), "spacing": ("Spacing", 20)}[tag]
            result[prop] = _num(val, unit)
        elif tag == "color":
            # WdColor is BGR, not an OOXML sRGB integer.
            _require(isinstance(val, str) and (val == "auto" or
                     (len(val) == 6 and all(char in "0123456789abcdefABCDEF" for char in val))),
                     "PROPERTY_VALUE")
            result["Color"] = -16777216 if val == "auto" else int(val[4:6] + val[2:4] + val[:2], 16)
        elif tag == "u":
            underline = {"none": 0, "single": 1, "words": 2, "double": 3, "dotted": 4}
            _require(val in underline, "FONT_UNDERLINE_UNSUPPORTED")
            result["Underline"] = underline[val]
        elif tag == "vertAlign":
            _require(val in ("baseline", "superscript", "subscript"), "PROPERTY_VALUE")
            result.update(Superscript=val == "superscript", Subscript=val == "subscript")
        else:
            _require(False, "FONT_PROPERTY_UNSUPPORTED")
    return result


def _style_map(document):
    rows = document.styles.element.findall(qn("w:style"))
    items = {_val(el, "styleId"): el for el in rows}
    _require(None not in items and len(rows) == len(items), "STYLE_UNRESOLVED")
    return items


def _style_chain(style_id, styles):
    chain = []
    while style_id is not None:
        _require(style_id in styles and style_id not in chain and len(chain) < 64, "STYLE_UNRESOLVED")
        chain.append(style_id)
        base = styles[style_id].find(qn("w:basedOn"))
        style_id = _val(base) if base is not None else None
    return reversed(chain)


def _format_font(style_id, styles):
    fmt, font = {}, {}
    for item in _style_chain(style_id, styles):
        el = styles[item]
        fmt = _overlay(fmt, _paragraph_values(el.find(qn("w:pPr"))))
        direct = _font_values(el.find(qn("w:rPr")))
        # In a style (not a direct run), b/i and their complex-script forms
        # are OOXML toggle properties; repeated "on" in a derived style is off.
        for key in {"Bold", "Italic", "BoldBi", "ItalicBi"} & direct.keys():
            direct[key] = bool(font.get(key, False)) != direct[key]
        font.update(direct)
    return fmt, font


_BUILTIN_PARAGRAPH_STYLES = ("Normal", "Heading1", "Heading2", "Heading3", "Heading4")


def _preserve_explicit_indent_zeros(fmt, ppr):
    # WPS may retain an old point indent even when the character count
    # reads as zero. Reset only pairs explicitly emitted on this element.
    indent = ppr.find(qn("w:ind")) if ppr is not None else None
    if indent is None:
        return
    for attr, key in (("left", "LeftIndent"), ("right", "RightIndent"), ("firstLine", "FirstLineIndent")):
        if _val(indent, attr) == _val(indent, attr + "Chars") == "0" and fmt.get("CharacterUnit" + key) == 0:
            fmt[key] = 0


def _normal_alignment_proof(source, style):
    # WPS can mark a clean document dirty just by reading Normal.Alignment.
    # Only the observed, direct, unambiguous justification has a proven value.
    if (style is None or _val(style, "customStyle") not in (None, "0", "false", "off")
            or style.find(qn("w:basedOn")) is not None or len(style.findall(qn("w:name"))) != 1):
        return {}
    defaults = [el for el in source.values() if _val(el, "type") == "paragraph"
                and _val(el, "default") in ("1", "true", "on")]
    if len(defaults) != 1 or defaults[0] is not style:
        return {}
    props = style.findall(qn("w:pPr"))
    if len(props) != 1 or props[0].find(qn("w:bidi")) is not None:
        return {}
    jc = props[0].findall(qn("w:jc"))
    if len(jc) != 1 or len(jc[0]) or jc[0].text is not None or dict(jc[0].attrib) != {qn("w:val"): "both"}:
        return {}
    return {"source_alignment": _ALIGN["both"]}


def _source_style_binding(sid, name, source):
    source_sid = sid
    source_el = source.get(sid)
    matching_ids = [key for key, el in source.items() if _val(el.find(qn("w:name"))) == name]
    if source_el is None and len(matching_ids) == 1:
        # WPS can rewrite even project-owned style IDs as numbers. Match only
        # a unique, catalog-owned name (or a built-in), not arbitrary names.
        # The live host independently checks NameLocal and BuiltIn.
        key = matching_ids[0]
        alias = source[key]
        flag = _val(alias, "customStyle")
        builtin = sid in _BUILTIN_PARAGRAPH_STYLES
        recognized = ((builtin and flag in (None, "0", "false", "off"))
                      or (is_catalog_custom_paragraph_style(sid, name) and flag in ("1", "true", "on")))
        # Some Word producers use "a" for the built-in Normal. A name
        # alone is not proof: require the unique default paragraph style.
        default_normal = (
            sid == name == "Normal" and len(alias.findall(qn("w:name"))) == 1
            and alias.find(qn("w:basedOn")) is None
            and [s for s in source.values() if _val(s, "type") == "paragraph"
                 and _val(s, "default") in ("1", "true", "on")] == [alias]
        )
        if ((key.isascii() and key.isdecimal() or default_normal) and recognized
                and _val(alias, "type") == "paragraph"):
            source_sid, source_el = key, alias
    _require(all(source[other_id] is source_el for other_id in matching_ids), "STYLE_NAME_COLLISION")
    return source_sid, source_el


def _style_record(sid, target, source, *, keep_defaults=None):
    style = target[sid]
    name = _val(style.find(qn("w:name")))
    gallery = {}
    for key, prop in (("qFormat", "QuickStyle"), ("semiHidden", "Visibility"), ("unhideWhenUsed", "UnhideWhenUsed")):
        child = style.find(qn("w:" + key))
        flag = child is not None and _flag(_val(child))
        gallery[prop] = not flag if prop == "Visibility" else flag
    priority = style.find(qn("w:uiPriority"))
    if priority is not None:
        gallery["Priority"] = _num(_val(priority))
    base = style.find(qn("w:basedOn"))
    source_sid, source_el = _source_style_binding(sid, name, source)
    source_name = _val(source_el.find(qn("w:name"))) if source_el is not None else None
    fmt, font = _format_font(sid, target)
    if sid in _BUILTIN_PARAGRAPH_STYLES or is_catalog_custom_paragraph_style(sid, name):
        _preserve_explicit_indent_zeros(fmt, style.find(qn("w:pPr")))
    if source_el is not None and keep_defaults:
        for tag, prop in _KEEP_FLAGS.items():
            # A WPS setter updates fields in an existing style; omission in
            # the Engine output otherwise leaves an old keep flag in effect.
            if prop not in fmt and any(source[key].find(qn("w:pPr") + "/" + qn("w:" + tag)) is not None
                                       for key in _style_chain(source_sid, source)):
                fmt[prop] = keep_defaults[prop]
    return {"style_id": sid, "name": name, "source_exists": source_el is not None,
            "source_name": source_name, "based_on": _val(base) if base is not None else None,
            "format": fmt, "font": font, "gallery": gallery,
            **(_normal_alignment_proof(source, source_el)
               if sid == name == source_name == "Normal" and base is None and fmt.get("Alignment") == _ALIGN["both"]
               else {}),
            **({"create_native": True} if source_el is None and name
               and is_catalog_custom_paragraph_style(sid, name) and base is not None and _val(base) == "Normal"
               else {})}


def _part_signature(root):
    """All reachable relationships count, including assets of embedded parts."""
    seen = {}

    def visit(part):
        if part in seen:
            return ("ref", seen[part])
        _require(len(seen) < 4096, "RELATIONSHIP_GRAPH_UNSUPPORTED")
        seen[part] = len(seen)
        return (part.content_type, sha256(part.blob).hexdigest(),
                tuple((rel.rId, rel.reltype, rel.target_ref if rel.is_external else visit(rel.target_part))
                      for rel in sorted(part.rels.values(), key=lambda r: r.rId)))
    return visit(root)


def _fingerprint(el, owner):
    """Compare protected content semantically, resolving part-local rIds."""
    def signature(node):
        attrs = []
        for key, value in node.attrib.items():
            if QName(key).namespace == QName(qn("w:p")).namespace and _name(key).startswith("rsid"):
                continue
            if QName(key).namespace == QName(qn("r:id")).namespace:
                _require(value in owner.rels, "RELATIONSHIP_UNRESOLVED")
                rel = owner.rels[value]
                value = ((rel.reltype, "external", rel.target_ref) if rel.is_external else
                         (rel.reltype, "part", _part_signature(rel.target_part)))
            attrs.append((key, value))
        return (node.tag, tuple(sorted(attrs)), node.text if not len(node) else None,
                tuple(signature(c) for c in node))
    return signature(el)


def _wps_inline_picture_projection(paragraph):
    """Match only an OOXML embedded picture to WPS's measured one-position slash."""
    raw, offsets, position = [], [], 0
    for node in paragraph._p:
        if node.tag == qn("w:pPr"):
            continue
        if node.tag != qn("w:r"):
            return None, []
        for child in node:
            if child.tag == qn("w:rPr"):
                continue
            if child.tag == qn("w:t"):
                text = child.text or ""
                raw.append(text)
                position += utf16_length(text)
                continue
            if child.tag != qn("w:drawing") or len(child) != 1 or child[0].tag != qn("wp:inline"):
                return None, []
            pictures = list(child.iter(qn("pic:pic")))
            blips = list(child.iter(qn("a:blip")))
            if len(pictures) != 1 or len(blips) != 1 or blips[0].get(qn("r:link")):
                return None, []
            relationship = paragraph.part.rels.get(blips[0].get(qn("r:embed")))
            if (not relationship or relationship.is_external or not relationship.reltype.endswith("/image")):
                return None, []
            offsets.append(position)
            raw.append("/")
            position += 1
    return "".join(raw), offsets


def _legacy_star_separator_field(doc, paragraph, row):
    # WPS reports its legacy VML group as a hidden SHAPE field instead of
    # paragraph text: two range markers occupying the 28-position field span.
    # Only the existing protected separator can take this read-only path.
    if (row.get("raw_text") != "\x01\x15" or row["range_end"] - row["range_start"] != 28
            or paragraph.style.name != "Docxtool Letterhead Separator"):
        return False
    content = [node for node in paragraph._p if node.tag != qn("w:pPr")]
    if len(content) != 1 or content[0].tag != qn("w:r") or len(content[0]) != 1:
        return False
    pict = content[0][0]
    vml = "{urn:schemas-microsoft-com:vml}"
    if pict.tag != qn("w:pict") or len(pict) != 1:
        return False
    group = pict[0]
    if (group.tag != vml + "group" or group.get("id") != "DocxToolLetterheadStarSeparator"
            or not any(shape.get("id") == "DocxToolLetterheadCenterStar" for shape in group.findall(vml + "shape"))
            or any(node.tag.startswith(qn("w:p").rsplit("}", 1)[0] + "}")
                   for node in group.iter())):
        return False
    # The same detected prefix must be preserved by the actual Engine output.
    prefix = detect_letterhead(doc).protected_body_indexes
    return any(doc._element.body[index] is paragraph._p for index in prefix)


def _manual_break_projection(paragraph):
    """Only an actual run break may explain a host control character."""
    if any(node.tag not in (qn("w:pPr"), qn("w:r")) and not _body_marker(node)
           for node in paragraph._p):
        return None
    for run in paragraph.runs:
        for node in run._r:
            if node.tag in (qn("w:rPr"), qn("w:t")):
                continue
            if len(node) or node.text:
                return None
            if node.tag in (qn("w:cr"), qn("w:tab"), qn("w:lastRenderedPageBreak")) and not node.attrib:
                continue
            if node.tag != qn("w:br"):
                return None
            allowed = ({}, {qn("w:type"): "textWrapping"}, {qn("w:type"): "page"})
            if dict(node.attrib) not in allowed:
                return None
    projected = raw_binding_text(paragraph._p)
    return projected if "\v" in projected or "\f" in projected else None


def _text_difference(text, raw):
    """Only fixed categories and physical offsets may enter diagnostic logs."""
    labels = {"\n": "line_feed", "\v": "line_break", "\r": "paragraph_mark", "\f": "page_break",
              "\t": "tab", "\xa0": "nbsp", " ": "space", "\u3000": "full_width_space",
              "\u2011": "nonbreaking_hyphen", "-": "hyphen", "\x01": "object", "": "end"}
    index = next((i for i, (a, b) in enumerate(zip(text, raw)) if a != b), min(len(text), len(raw)))
    evidence = {"failure_reason": "host_text_mismatch", "offset_utf16": utf16_length(text[:index]),
                "expected_part": labels.get(text[index:index + 1], "text"),
                "observed_part": labels.get(raw[index:index + 1], "text")}
    if len(text) == len(raw):
        evidence["mismatch_count"] = sum(a != b for a, b in zip(text, raw))
    return evidence


def _host_rows(host_snapshot, doc, *, retained=None, leading_empty=None):
    from docx.text.paragraph import Paragraph

    supplied = host_snapshot.get("paragraphs")
    _require(isinstance(supplied, list), "HOST_SNAPSHOT_INVALID")
    sequence = []
    for child in doc._element.body:
        if child.tag == qn("w:p"):
            sequence.append((False, Paragraph(child, doc._body)))
        elif child.tag == qn("w:tbl"):
            for p in child.iter(qn("w:p")):
                if not any(a.tag == qn("w:p") for a in p.iterancestors()):
                    sequence.append((True, Paragraph(p, doc._body)))
    if len(supplied) < len(sequence):
        with _plan_location(property_origin="host_snapshot", property_action="bind_row_count",
                            expected_count=len(sequence), observed_count=len(supplied)):
            _require(False, "SOURCE_MAPPING")
    physical_rows = []
    previous_idx, previous_end = -1, -1
    for row in supplied:
        _require(isinstance(row, dict) and row.get("story_type") == "main"
                 and type(row.get("is_in_table")) is bool, "HOST_SNAPSHOT_INVALID")
        idx, start, end = (row.get(k) for k in ("host_paragraph_index", "range_start", "range_end"))
        _require(all(type(v) is int and v >= 0 for v in (idx, start, end))
                 and idx == previous_idx + 1 and start >= previous_end and end >= start,
                 "HOST_RANGE_INVALID")
        previous_idx, previous_end = idx, end
        is_row_end = row.get("is_table_row_end", False)
        _require(type(is_row_end) is bool, "HOST_SNAPSHOT_INVALID")
        if is_row_end:
            # WPS exposes a one-position row marker as an extra range, not an OOXML paragraph.
            with _plan_location(property_origin="host_snapshot", property_action="validate_table_row_end",
                                host_paragraph_index=idx):
                _require(row["is_in_table"] and row.get("raw_text") == "" and end - start == 1
                         and physical_rows and physical_rows[-1]["is_in_table"]
                         and physical_rows[-1]["range_end"] == start
                         and physical_rows[-1]["host_paragraph_index"] + 1 == idx,
                         "HOST_SNAPSHOT_INVALID")
            continue
        physical_rows.append(row)
    with _plan_location(property_origin="host_snapshot", property_action="bind_row_count",
                        expected_count=len(sequence), observed_count=len(physical_rows)):
        _require(len(sequence) == len(physical_rows), "SOURCE_MAPPING")
    rows = []
    identities = None
    for physical, (row, (in_table, paragraph)) in enumerate(zip(physical_rows, sequence)):
        idx, start, end = (row[k] for k in ("host_paragraph_index", "range_start", "range_end"))
        text = paragraph.text
        offsets = row.get("inline_picture_offsets", [])
        with _plan_location(property_origin="host_snapshot", property_action="bind_inline_picture",
                            host_paragraph_index=idx):
            _require(isinstance(offsets, list) and all(type(offset) is int and offset >= 0 for offset in offsets),
                     "HOST_SNAPSHOT_INVALID")
            if offsets:
                projected, expected_offsets = _wps_inline_picture_projection(paragraph)
                _require(not in_table and projected is not None and offsets == expected_offsets, "SOURCE_MAPPING")
                text = projected
        raw = row.get("raw_text")
        expected_length = utf16_length(text)
        source_section_break = paragraph._p.pPr is not None and paragraph._p.pPr.sectPr is not None
        # WPS can expose the section-ending form feed *instead* of a paragraph
        # mark. Flat OPC stores it in pPr/sectPr, not in paragraph.text.
        manual_form_feed = False
        if (not in_table and not offsets and isinstance(raw, str)
                and ("\f" in raw or "\v" in raw and not source_section_break)):
            # Compare the entire sequence, including mixed line/page breaks.
            # The real Writer text is never replaced with python-docx's LF.
            projected = _manual_break_projection(paragraph)
            if projected is not None:
                if "\f" in projected and projected == raw:
                    manual_form_feed = True
                    expected_length = utf16_length(projected)
                elif (retained is not None and source_section_break and projected.endswith("\f")
                      and projected.count("\f") == 1 and raw == projected + "\f"
                      and end - start == utf16_length(raw)):
                    # Writer exposes the authored terminal page break and the
                    # independently serialized section terminator separately.
                    # Only a directly identified row with exact adjacent
                    # ranges may be retained; no writable offsets are derived.
                    if identities is None:
                        identities = isolated_identities(doc, sequence, physical_rows)
                    if physical in identities:
                        retained.add(len(rows))
                        manual_form_feed = True
                        expected_length = utf16_length(raw)
                elif "\f" not in projected and not source_section_break and "\v" in raw:
                    text = projected
        section_form_feed = (
            not in_table and not row["is_in_table"] and not offsets and source_section_break and not manual_form_feed
            and raw == text + "\f" and end - start == expected_length + 1
        )
        with _plan_location(property_origin="host_snapshot", property_action="bind_host_row",
                            host_paragraph_index=idx, reference_matches=row["is_in_table"] == in_table,
                            expected_in_table=in_table, observed_in_table=row["is_in_table"],
                            expected_length=expected_length, actual_length=end - start,
                            raw_utf16_length=utf16_length(raw) if isinstance(raw, str) else None,
                            source_section_break=source_section_break,
                            terminal_form_feed=isinstance(raw, str) and raw.endswith("\f")):
            star_field = not in_table and not row["is_in_table"] and not offsets and not text and (
                _legacy_star_separator_field(doc, paragraph, row)
            )
            if not star_field:
                _require(row["is_in_table"] == in_table and isinstance(raw, str), "SOURCE_MAPPING")
                if raw != text and not section_form_feed and not manual_form_feed:
                    eligible = (retained is not None and not in_table and not offsets and not source_section_break
                                and not _simple_paragraph(paragraph, allow_authored_tabs=True))
                    if eligible and identities is None:
                        identities = isolated_identities(doc, sequence, physical_rows)
                    if eligible and physical in identities and isolated_inline_mark(paragraph, row):
                        retained.add(len(rows))
                        expected_length = utf16_length(raw)
                    else:
                        evidence = _text_difference(text, raw)
                        evidence["binding_status"] = "isolated" if identities and physical in identities else "unproven"
                        evidence["source_line_break_count"] = len(paragraph._p.xpath(
                            "./w:r/w:br[not(@w:type) or @w:type='textWrapping'] | ./w:r/w:cr"
                        ))
                        raise NativeFormatPlanError("WPS_NATIVE_PLAN_SOURCE_MAPPING", evidence)
                if end - start - expected_length not in ((0, 1, 2) if in_table else (0, 1)):
                    if physical == 0 and leading_empty is not None and isolated_leading_empty(sequence, physical_rows):
                        leading_empty.add(0)
                        rows.append(row)
                        continue
                    # A proven native field may carry hidden code positions.
                    # Retain its exact paragraph and let other, independently
                    # bound paragraphs continue. The field is never evaluated.
                    eligible = (retained is not None and not in_table and not offsets
                                and not source_section_break and raw == text
                                and isolated_hyperlink_field(paragraph, row))
                    if eligible and identities is None:
                        identities = isolated_identities(doc, sequence, physical_rows)
                    _require(eligible and physical in identities, "HOST_RANGE_INVALID")
                    retained.add(len(rows))
        if not in_table:
            _require("_terminal_section_break" not in row, "HOST_SNAPSHOT_INVALID")
            rows.append({**row, "_terminal_section_break": True} if section_form_feed else row)
    # The Flat OPC and these *complete* paragraphs are from the same frozen
    # active document. Prove cardinality + physical order + exact raw UTF-16,
    # not a substring search or best-effort alignment of duplicates.
    return rows


# Only these zero-width, relationship-free range markers can disappear from
# the Engine reference. They NEVER disappear from live Writer verification.
_BODY_MARKERS = {qn("w:" + name): label for name, label in (
    ("bookmarkStart", "bookmark_start"), ("bookmarkEnd", "bookmark_end"),
    ("commentRangeStart", "comment_start"), ("commentRangeEnd", "comment_end"),
    ("proofErr", "proofing"), ("permStart", "permission_start"), ("permEnd", "permission_end"),
    ("moveFromRangeStart", "move_from_start"), ("moveFromRangeEnd", "move_from_end"),
    ("moveToRangeStart", "move_to_start"), ("moveToRangeEnd", "move_to_end"),
)}
_BODY_LABELS = {**_BODY_MARKERS, qn("w:p"): "paragraph", qn("w:tbl"): "table",
                qn("w:sdt"): "content_control", qn("w:customXml"): "custom_xml",
                qn("w:altChunk"): "external_content", qn("w:drawing"): "drawing",
                qn("w:pict"): "picture", qn("w:ins"): "insertion", qn("w:del"): "deletion",
                "{http://schemas.openxmlformats.org/markup-compatibility/2006}AlternateContent": "alternate_content"}


def _body_marker(node):
    return (node.tag in _BODY_MARKERS and not len(node) and not (node.text or "").strip()
            and not (node.tail or "").strip()
            and all(QName(key).namespace == QName(qn("w:p")).namespace for key in node.attrib))


def _body_topology(src, out, input_styles, target_styles, *, allow_grid_separator_reflow=False, live_wps=False,
                   generated_separators=(), tables=(), formatted_sections=(), preservation=None):
    section, paragraph, table = qn("w:sectPr"), qn("w:p"), qn("w:tbl")

    def blocks(doc):
        return [node for node in doc._element.body if node.tag != section]

    original, observed = blocks(src), blocks(out)

    def details(i, j):
        def label(nodes, k):
            return _BODY_LABELS.get(nodes[k].tag, "other") if 0 <= k < len(nodes) else "end"
        return {"property_origin": "body_topology", "block_index": i,
                "expected_count": len(original), "observed_count": len(observed),
                "expected_part": label(original, i), "observed_part": label(observed, j),
                "previous_part": label(original, i-1), "next_part": label(original, i+1),
                "property_action": "verify_live_blocks" if live_wps else "compare_engine_blocks"}

    # The scratch export walks paragraphs and tables; it may omit an XML
    # boundary marker. Do not shift a single WPS paragraph or table ordinal.
    # In the live package each marker must still have the same exact position.
    protected = []
    j = 0
    for index, left in enumerate(original):
        right = observed[j] if j < len(observed) else None
        matched = right is not None and left.tag == right.tag
        if not live_wps and preservation is not None and _body_marker(left):
            preservation.append({**details(index, j), "property_action": "preserve_marker"})
            if not matched:
                continue
        if not matched:
            raise NativeFormatPlanError("WPS_NATIVE_PLAN_STRUCTURE_CHANGED", details(index, j))
        if left.tag == table:
            protected.append((left, right))
        elif left.tag != paragraph:
            with _plan_location(**details(index, j)):
                _require((live_wps or (preservation is not None and _body_marker(left)))
                         and _fingerprint(left, src.part) == _fingerprint(right, out.part),
                         "PROTECTED_STRUCTURE_CHANGED")
        j += 1
    if j != len(observed):
        raise NativeFormatPlanError("WPS_NATIVE_PLAN_STRUCTURE_CHANGED", details(len(original), j))
    by_table = {item["table_index"]: item for item in tables}
    _require(len(by_table) == len(tables) and all(0 <= i < len(protected) for i in by_table),
             "PROTECTED_STRUCTURE_CHANGED")
    for table_index, (left, right) in enumerate(protected):
        _require(left.tag == table, "PROTECTED_STRUCTURE_CHANGED")
        if table_index in by_table:
            try:
                if live_wps:
                    left, right = project_live_table(left, right, by_table[table_index], src, out, formatted_sections)
                else:
                    left = project_table(left, right, by_table[table_index])
            except TableFormatError as exc:
                raise NativeFormatPlanError(exc.code, exc.evidence) from exc
        if _fingerprint(left, src.part) != _fingerprint(right, out.part):
            if live_wps and table_index not in by_table:
                # Writer may emit the redundant row margins and reindex the
                # same table style in a single serialization. Prove them on
                # the same comparison copies; neither changes a live element.
                left, right = deepcopy(left), deepcopy(right)
                strip_redundant_wps_row_margins(left)
                strip_redundant_wps_row_margins(right)
                if _fingerprint(left, src.part) == _fingerprint(right, out.part):
                    continue
            if live_wps and equivalent_wps_style_renumbering(
                    left, right, src, out, input_styles, target_styles, _fingerprint, part_signature=_part_signature):
                continue
            # Table cells also receive private child paragraph-style aliases
            # in a reconstructed DOCX. Check all paragraphs, then compare
            # the remaining complete table skeleton (including cell spans).
            from docx.text.paragraph import Paragraph
            a, b = deepcopy(left), deepcopy(right)
            ps, qs = list(a.iter(qn("w:p"))), list(b.iter(qn("w:p")))
            with _plan_location(property_origin="native_table", property_action="verify_preserved_table_paragraphs",
                                table_index=table_index, expected_count=len(ps), observed_count=len(qs)):
                _require(len(ps) == len(qs) and all(
                    _preserved_equivalent(Paragraph(p, src._body), Paragraph(q, out._body), input_styles, target_styles)
                    for p, q in zip(ps, qs)), "PROTECTED_STRUCTURE_CHANGED")
            # Keep one placeholder in each original paragraph position.
            for p in [*ps, *qs]:
                p.clear()
            with _plan_location(property_origin="native_table", property_action="verify_preserved_table_shape",
                                table_index=table_index):
                _require(_fingerprint(a, src.part) == _fingerprint(b, out.part), "PROTECTED_STRUCTURE_CHANGED")
    # Notes/comments live outside document.xml and can carry objects themselves.
    def protected_parts(doc):
        names = {"comments", "footnotes", "endnotes", "commentsExtended", "commentsIds"}
        return {rel.reltype: _native_part_signature(rel, allow_grid_separator_reflow)
                for rel in doc.part.rels.values() if not rel.is_external and rel not in generated_separators
                and rel.reltype.rsplit("/", 1)[-1] in names}
    _require(protected_parts(src) == protected_parts(out), "PROTECTED_PART_CHANGED")


def _existing_page_numbers_equivalent(source, rendered):
    if len(source.sections) != 1:
        return False
    boxes = read_engine_outside_page_boxes(rendered)
    if not boxes or not verify_native_page_box_parts(source, boxes, allow_legacy_vml=_legacy_wps_mode(source)):
        return False
    before = source.sections[0]._sectPr.findall(qn("w:pgNumType"))
    # In the first and only section Word/WPS's omitted numbering format is
    # decimal, starting at 1. Do not mask explicit start/format/chapter changes.
    return not before or (
        len(before) == 1 and not len(before[0]) and not (before[0].text or "").strip()
        and dict(before[0].attrib) == {qn("w:fmt"): "decimal"}
    )


def _native_page_boxes(source, rendered):
    fresh = read_new_outside_page_boxes(source, rendered)
    if fresh:
        return fresh
    previous = read_owned_page_boxes(source, allow_legacy_vml=_legacy_wps_mode(source))
    if not previous:
        if wps_page_field_blocker(source) is not None:
            return None
        target = read_engine_outside_page_boxes(rendered)
        if target:
            # A single WPS shape has two serialization branches, not two
            # replacement targets. Only the default story owns the migration.
            target[0]["wps_number_in_dash"] = True
        return target
    target = read_engine_outside_page_boxes(rendered)
    # Do not relink any header/footer, change section numbering or recreate
    # an already equivalent field. The body-only path owns all other cases.
    if (not target or previous == target
            or [b["kind"] for b in previous] != [b["kind"] for b in target]):
        return None
    return [{**box, "replaces": old} for box, old in zip(target, previous)]


def needs_existing_footer_preservation(source, rendered):
    """Keep existing footer stories when the generated change has no native writer."""
    if len(source.sections) != len(rendered.sections):
        return False
    page_number_nodes = {qn("w:" + key) for key in ("footerReference", "titlePg", "pgNumType")}
    page_layout_nodes = {qn("w:" + key) for key in ("pgSz", "pgMar", "docGrid")}

    def signature(section, document, tags, *, include):
        return [_fingerprint(el, document.part) for el in section._sectPr if (el.tag in tags) == include]

    changed = False
    for before, after in zip(source.sections, rendered.sections):
        protected = page_number_nodes | page_layout_nodes
        if signature(before, source, protected, include=False) != signature(after, rendered, protected, include=False):
            return False
        if signature(before, source, page_number_nodes, include=True) != signature(after, rendered, page_number_nodes, include=True):
            changed = True
    return (changed and any(s._sectPr.find(qn("w:footerReference")) is not None for s in source.sections)
            and _native_page_boxes(source, rendered) is None
            and not _existing_page_numbers_equivalent(source, rendered))


def _legacy_wps_mode(doc):
    compat = doc.settings._element.findall(qn("w:compat"))
    if len(compat) != 1:
        return False
    modes = [el for el in compat[0].findall(qn("w:compatSetting")) if _val(el, "name") == "compatibilityMode"]
    return (len(modes) == 1 and _val(modes[0]) == "11"
            and _val(modes[0], "uri") == "http://schemas.microsoft.com/office/word")


_WPS_A4_PT = (11906 / 20, 16838 / 20)


def _retain_wps_a4(source, fmt, grid, normal_size):
    # Engine uses 567 twips/cm. Writer retains its exact portrait A4 pair
    # in both DOCX and legacy documents; this is not a dimension tolerance.
    if (fmt.get("Orientation") != 0 or fmt.get("PageWidth") != 11907 / 20
            or fmt.get("PageHeight") != 16840 / 20):
        return
    sizes = source.sections[0]._sectPr.findall(qn("w:pgSz"))
    if (len(sizes) != 1 or dict(sizes[0].attrib) != {qn("w:w"): "11906", qn("w:h"): "16838"}
            or not {"LeftMargin", "RightMargin"} <= fmt.keys() or fmt.get("Gutter", 0)):
        return
    margins = round((fmt["LeftMargin"] + fmt["RightMargin"]) * 20)
    # Do not rewrite a deliberate custom pitch, even for a standard page.
    if "chars" in grid and grid["char_space"] != doc_grid_char_space(11907 - margins, grid["chars"], normal_size):
        return
    fmt["PageWidth"], fmt["PageHeight"] = _WPS_A4_PT
    if "chars" in grid:
        grid["char_space"] = doc_grid_char_space(11906 - margins, grid["chars"], normal_size)


# WdLayoutMode as exposed by WPS Writer. Genko snaps to the character grid
# while still carrying the line pitch. The drawing grid is not a text grid.
_GRID_MODES = {"default": 0, "linesAndChars": 1, "lines": 2, "snapToChars": 3}


def _native_text_grid(grid, previous, fmt, index, *, can_write):
    _attrset(grid, ("type", "charsPerLine", "linesPerPage", "charSpace", "linePitch"))
    kind = _val(grid, "type")
    _require(kind in _GRID_MODES and not len(grid) and not (grid.text or "").strip(), "SECTION_GRID_UNSUPPORTED")
    mode = _GRID_MODES[kind]
    # Existing line+character plans use the implicit default mode 1.
    target = {} if mode == 1 else {"layout_mode": mode}
    if mode:
        target.update(lines=_num(_val(grid, "linesPerPage")), line_pitch=_num(_val(grid, "linePitch")))
        _require(target["lines"] > 0 and target["line_pitch"] > 0, "SECTION_GRID_UNSUPPORTED")
    if mode in (1, 3):
        target.update(chars=_num(_val(grid, "charsPerLine")), char_space=_num(_val(grid, "charSpace")))
        _require(target["chars"] > 0, "SECTION_GRID_UNSUPPORTED")
    else:
        _attrset(grid, ("type", "linesPerPage", "linePitch") if mode else ("type",))
    if can_write:
        return target
    char_match = previous is not None and _val(previous, "charSpace") == _val(grid, "charSpace")
    line_match = previous is not None and _val(previous, "linePitch") == _val(grid, "linePitch")
    if not (char_match and line_match and _val(previous, "type") == kind):
        raise NativeFormatPlanError("WPS_NATIVE_PLAN_GRID_PITCH_UNSUPPORTED", {
            "section_index": index, "source_grid_present": previous is not None,
            "grid_char_space_matches": char_match, "grid_line_pitch_matches": line_match,
        })
    fmt["LayoutMode"] = mode
    if "chars" in target:
        fmt["CharsLine"] = target["chars"]
    if "lines" in target:
        fmt["LinesPage"] = target["lines"]
    return None


_STORY_DISTANCE_FIELDS = {"HeaderDistance": "header", "FooterDistance": "footer"}


def _project_story_fields(sect_pr, fmt):
    """Project only the two pre-bound integer-twip values onto a private comparison copy."""
    margins = sect_pr.findall(qn("w:pgMar"))
    _require(len(margins) == 1 and fmt and set(fmt) <= set(_STORY_DISTANCE_FIELDS), "SECTION_STRUCTURE_UNSUPPORTED")
    for name, value in fmt.items():
        raw = value * 20
        _require(raw >= 0 and raw == round(raw), "SECTION_LAYOUT_UNSUPPORTED")
        margins[0].set(qn("w:" + _STORY_DISTANCE_FIELDS[name]), str(round(raw)))


def project_verified_story_distances(doc, operations):
    # doc is already a verifier-only parsed copy of the immutable original snapshot.
    sections = list(doc.sections)
    seen = set()
    for entry in operations:
        index = entry["section_index"]
        _require(len(sections) > 1 and type(index) is int and 0 <= index < len(sections) and index not in seen,
                 "SECTION_STRUCTURE_UNSUPPORTED")
        seen.add(index)
        _project_story_fields(sections[index]._sectPr, entry["format"])


def _preserved_story_operations(src, out):
    """Resolve only the two shared-profile scalars and prove every other section node unchanged."""
    _require(len(src.sections) == len(out.sections) > 1, "SECTION_TOPOLOGY")
    operations = []
    for i, (left, right) in enumerate(zip(src.sections, out.sections)):
        projected = deepcopy(left._sectPr)
        before, after = projected.findall(qn("w:pgMar")), right._sectPr.findall(qn("w:pgMar"))
        _require(len(before) == len(after) == 1, "SECTION_STRUCTURE_UNSUPPORTED")
        fmt = {}
        for native_name, xml_name in _STORY_DISTANCE_FIELDS.items():
            key = qn("w:" + xml_name)
            a, b = before[0].get(key), after[0].get(key)
            _require(all(x is not None and x.isdigit() for x in (a, b)), "SECTION_LAYOUT_UNSUPPORTED")
            if a != b:
                fmt[native_name] = _num(b, 20)
                before[0].set(key, b)
        _require(_fingerprint(projected, src.part) == _fingerprint(right._sectPr, out.part),
                 "SECTION_STRUCTURE_UNSUPPORTED")
        if fmt:
            operations.append({"section_index": i, "format": fmt})
    return operations


def _section_operations(src, out, scoped, *, new_page_boxes=False, enable_native_grid=False,
                        keep_existing_page_numbers=False):
    _require(len(src.sections) == len(out.sections), "SECTION_TOPOLOGY")
    operations = []
    for index, (before, after) in enumerate(zip(src.sections, out.sections)):
        left, right = before._sectPr, after._sectPr
        # Page fields/shapes, first/even headers, column definitions, orientation
        # breaks etc. must not be approximated as plain text or silently skipped.
        owned = {qn("w:pgSz"), qn("w:pgMar"), qn("w:docGrid")}
        # The structural writer solely owns these three nodes when the paired
        # Engine output and source stories have already been verified.
        structure_owner = {qn("w:" + tag) for tag in ("footerReference", "titlePg", "pgNumType")} if new_page_boxes else set()
        if keep_existing_page_numbers:
            structure_owner.update(qn("w:" + tag) for tag in ("footerReference", "pgNumType"))
        def other(node, part):
            return [_fingerprint(child, part) for child in node if child.tag not in owned | structure_owner]
        if other(left, src.part) != other(right, out.part):
            keys = ("footerReference", "headerReference", "titlePg", "pgNumType", "cols", "type")
            changed_nodes = [
                key for key in keys
                if [_fingerprint(child, src.part) for child in left.findall(qn("w:" + key))]
                != [_fingerprint(child, out.part) for child in right.findall(qn("w:" + key))]
            ]
            raise NativeFormatPlanError("WPS_NATIVE_PLAN_SECTION_STRUCTURE_UNSUPPORTED", {
                "section_index": index,
                "failure_reason": ",".join(changed_nodes) or "other_or_order",
                "source_footer_count": len(left.findall(qn("w:footerReference"))),
                "target_footer_count": len(right.findall(qn("w:footerReference"))),
                "page_box_plan_ready": read_new_outside_page_boxes(src, out) is not None,
            })
        changed = any(
            [_fingerprint(el, src.part) for el in left.findall(tag)] !=
            [_fingerprint(el, out.part) for el in right.findall(tag)]
            for tag in owned
        )
        if not changed:
            continue
        _require(not scoped, "OUTSIDE_SCOPE")
        fmt = {}
        text_grid = None
        sizes, margins, grid = [right.find(qn("w:" + k)) for k in ("pgSz", "pgMar", "docGrid")]
        _require(sizes is not None and margins is not None, "SECTION_LAYOUT_UNSUPPORTED")
        _attrset(sizes, ("w", "h", "orient"))
        _attrset(margins, ("left", "top", "right", "bottom", "header", "footer", "gutter"))
        orientation = _val(sizes, "orient", "portrait")
        _require(orientation in ("portrait", "landscape"), "SECTION_LAYOUT_UNSUPPORTED")
        fmt["Orientation"] = int(orientation == "landscape")
        for el, key, prop in (
            (sizes, "w", "PageWidth"), (sizes, "h", "PageHeight"),
            *((margins, key, prop) for key, prop in (("left", "LeftMargin"), ("right", "RightMargin"),
               ("top", "TopMargin"), ("bottom", "BottomMargin"), ("header", "HeaderDistance"),
               ("footer", "FooterDistance"), ("gutter", "Gutter"))),
        ):
            if _val(el, key) is not None:
                fmt[prop] = _num(_val(el, key), 20)
        if grid is not None and _val(grid, "type") in _GRID_MODES:
            _require(len(right.findall(qn("w:docGrid"))) == 1, "SECTION_GRID_UNSUPPORTED")
            text_grid = _native_text_grid(
                grid, left.find(qn("w:docGrid")), fmt, index,
                can_write=enable_native_grid and len(src.sections) == 1,
            )
        elif grid is not None and left.find(qn("w:docGrid")) is not None and (
            _fingerprint(grid, out.part) == _fingerprint(left.find(qn("w:docGrid")), src.part)
        ):
            pass
        else:
            _require(False, "SECTION_GRID_UNSUPPORTED")
        if text_grid:
            size = out.styles["Normal"].font.size
            _retain_wps_a4(src, fmt, text_grid, size.pt if size else OFFICIAL_GRID_FONT_SIZE_PT)
            if "lines" in text_grid:
                # Fixed paragraph spacing can differ by style. This check is
                # only about the requested document grid, not body spacing.
                height = round((fmt["PageHeight"] - fmt["TopMargin"] - fmt["BottomMargin"]) * 20)
                required = text_grid["lines"] * text_grid["line_pitch"]
                if required > height:
                    raise NativeFormatPlanError("WPS_NATIVE_PLAN_GRID_HEIGHT_CONFLICT", {
                        "section_index": index, "property_name": "LinesPage", "lines_per_page": text_grid["lines"],
                        "line_spacing_pt": text_grid["line_pitch"] / 20, "property_action": "fit_grid_twips",
                        "expected_value": required, "observed_value": height,
                    })
        operations.append({"section_index": index, "format": fmt,
                           **({"text_grid": text_grid} if text_grid is not None else {})})
    return operations


def native_grid_height_conflict(source, rendered):
    """Only a proven native height conflict can defer the page-stage target."""
    if len(source.sections) != 1 or len(rendered.sections) != 1:
        return None
    try:
        boxes = _native_page_boxes(source, rendered)
        _section_operations(
            source, rendered, False, new_page_boxes=bool(boxes), enable_native_grid=True,
            keep_existing_page_numbers=not boxes and _existing_page_numbers_equivalent(source, rendered),
        )
    except NativeFormatPlanError as exc:
        if exc.code == "WPS_NATIVE_PLAN_GRID_HEIGHT_CONFLICT":
            return exc.evidence
        # All other structural/unsupported targets still go through normal
        # prepare and may be rejected there.
    return None


def native_planned_font_names(plan):
    """Only font families in this bound native write plan may add font metadata."""
    fonts = [style["font"] for style in plan["styles"]]
    fonts.extend(run["font"] for paragraph in plan["paragraphs"] for run in paragraph["runs"])
    names = {value for font in fonts for key, value in font.items()
             if key in {"Name", "NameAscii", "NameFarEast", "NameOther", "NameBi"}}
    names.update(box["font_name"] for box in plan.get("page_boxes", ()))
    return names


def _font_table_growth_only(before, after, allowed_names):
    if not allowed_names or before.rels or after.rels or before.content_type != after.content_type:
        return False
    parser = XMLParser(resolve_entities=False, no_network=True)
    old, new = (fromstring(part.blob, parser=parser) for part in (before, after))
    if old.tag != qn("w:fonts") or new.tag != old.tag or old.attrib != new.attrib or len(new) < len(old):
        return False
    if any(_fingerprint(left, before) != _fingerprint(right, after) for left, right in zip(old, new)):
        return False
    known = {item.get(qn("w:name")) for item in old}
    catalog_metadata = {qn("w:" + x) for x in ("panose1", "charset", "family", "pitch", "sig", "altName")}
    for item in list(new)[len(old):]:
        name = item.get(qn("w:name"))
        if (item.tag != qn("w:font") or name not in allowed_names or name in known
                or set(item.attrib) != {qn("w:name")}
                or any(child.tag not in catalog_metadata or len(child)
                       or any(QName(key).namespace != QName(old.tag).namespace for key in child.attrib)
                       for child in item)):
            return False
        known.add(name)
    return True


_DRAWING_DISPLAY_TAGS = {qn("w:" + tag) for tag in (
    "displayHorizontalDrawingGridEvery", "displayVerticalDrawingGridEvery",
)}


def _grid_display_defaults(settings):
    # ISO/IEC 29500-1: omitting either display-frequency element means
    # every grid unit is shown. Normalize only the measured WPS output,
    # never spacing, origin, snapping, duplicates or extensions.
    for tag in _DRAWING_DISPLAY_TAGS:
        matches = settings.findall(tag)
        if len(matches) == 1:
            node = matches[0]
            if not len(node) and not (node.text or "").strip() and dict(node.attrib) == {qn("w:val"): "1"}:
                yield tag


def _settings_for_native_verification(doc, *, allow_explicit_grid_defaults=False, generated_settings=(), page_boxes=True):
    settings = doc.settings._element
    ignored = set(generated_settings)
    if page_boxes:
        ignored.add(qn("w:evenAndOddHeaders"))
    if allow_explicit_grid_defaults:
        ignored.update(_grid_display_defaults(settings))
    return (dict(settings.attrib),
            [_fingerprint(n, doc.part._settings_part) for n in settings if n.tag not in ignored])


# Names from the OOXML schema, not arbitrary extension element names. Only
# fixed categories (not values, raw XML or relation targets) enter evidence.
_DOCUMENT_SETTING_LABELS = {qn("w:" + name): name for name in (
    "zoom", "embedSystemFonts", "mirrorMargins", "bordersDoNotSurroundHeader",
    "bordersDoNotSurroundFooter", "documentProtection", "writeProtection",
    "defaultTabStop", "drawingGridHorizontalSpacing", "drawingGridVerticalSpacing",
    "displayHorizontalDrawingGridEvery", "displayVerticalDrawingGridEvery",
    "drawingGridHorizontalOrigin", "drawingGridVerticalOrigin",
    "doNotUseMarginsForDrawingGridOrigin", "doNotSnapToGridInCell",
    "noPunctuationKerning", "characterSpacingControl", "compat", "rsids",
    "themeFontLang", "clrSchemeMapping", "attachedTemplate", "proofState",
    "revisionView", "trackRevisions", "updateFields", "evenAndOddHeaders",
    "footnotePr", "endnotePr", "hdrShapeDefaults",
)}


def _document_settings_delta(before_attrs, before, after_attrs, after):
    def label(row):
        return "end" if row is None else _DOCUMENT_SETTING_LABELS.get(row[0], "other")

    location = {
        "property_group": "document_settings", "expected_count": len(before), "observed_count": len(after),
    }
    if before_attrs != after_attrs:
        location.update(property_name="settings", failure_reason="root_attributes_changed")
    else:
        common = next((i for i, (left, right) in enumerate(zip(before, after)) if left != right),
                      min(len(before), len(after)))
        left = before[common] if common < len(before) else None
        right = after[common] if common < len(after) else None
        location.update(block_index=common, expected_part=label(left), observed_part=label(right))
        if left is not None and right is not None and left[0] == right[0]:
            location.update(property_name=label(left), failure_reason="setting_changed")
        else:
            location.update(property_name="settings", failure_reason="settings_structure_changed")
    return location


def _verify_native_document_settings(source, actual, *, planned_grid=False,
                                     generated_settings=(), page_boxes=True):
    before = _settings_for_native_verification(
        source, allow_explicit_grid_defaults=planned_grid, page_boxes=page_boxes)
    after = _settings_for_native_verification(
        actual, allow_explicit_grid_defaults=planned_grid,
        generated_settings=generated_settings, page_boxes=page_boxes)
    if before != after:
        with _plan_location(property_origin="original_document_settings", property_action="verify_preservation",
                            **_document_settings_delta(*before, *after)):
            _require(False, "DOCUMENT_SETTINGS_UNSUPPORTED")


def _empty_note_separators_signature(part, kind, *, newly_generated=False):
    # On text-grid initialization WPS reflows the unused separators as if
    # they were Normal paragraphs. Only empty separator-only parts qualify;
    # all real note text, references, relationships and properties remain exact.
    if kind not in {"footnotes", "endnotes"} or part.rels:
        return None
    root = fromstring(part.blob, parser=XMLParser(resolve_entities=False, no_network=True))
    ignorable = "{http://schemas.openxmlformats.org/markup-compatibility/2006}Ignorable"
    if root.tag != qn("w:" + kind) or set(root.attrib) - {ignorable} or len(root) != 2:
        return None
    prefixes = (root.get(ignorable) or "").split()
    namespaces = tuple((prefix, root.nsmap.get(prefix)) for prefix in prefixes)
    if any(uri is None for _, uri in namespaces):
        return None
    if newly_generated:
        # The measured WPS pair is either plain WML or carries only standard
        # compatibility declarations. Nothing else in the story is discarded.
        wps_namespaces = (
            ("w14", "http://schemas.microsoft.com/office/word/2010/wordml"),
            ("w15", "http://schemas.microsoft.com/office/word/2012/wordml"),
            ("wp14", "http://schemas.microsoft.com/office/word/2010/wordprocessingDrawing"),
        )
        if (root.getprevious() is not None or root.getnext() is not None
                or (root.attrib and namespaces != wps_namespaces)
                or any((n.text or "").strip() or (n.tail or "").strip() for n in root.iter())):
            return None
    names = ("separator", "continuationSeparator")
    ids = []
    for index, (note, variant) in enumerate(zip(root, names)):
        if (note.tag != qn("w:" + kind[:-1]) or
                dict(note.attrib) != {qn("w:type"): variant, qn("w:id"): str(index)} or
                len(note) != 1 or note[0].tag != qn("w:p") or note[0].attrib):
            return None
        para = note[0]
        if len(para) != 2 or (para[0].tag, para[1].tag) != (qn("w:pPr"), qn("w:r")):
            return None
        props, run = para
        if props.attrib or run.attrib or len(run) != 1 or run[0].tag != qn("w:" + variant) or run[0].attrib or len(run[0]):
            return None
        if any((node.text or "").strip() for node in note.iter()):
            return None
        if not 1 <= len(props) <= 2 or props[0].tag != qn("w:spacing"):
            return None
        spacing = props[0]
        spacing_values = dict(spacing.attrib)
        short = {qn("w:line"): "240", qn("w:lineRule"): "auto"}
        before_after = {qn("w:before"): "0", qn("w:after"): "0"}
        originals = ({**short, **before_after}, {**short, **before_after, qn("w:line"): "276"})
        if len(spacing) or spacing_values not in (short, *originals):
            return None
        if len(props) == 2:
            indent = props[1]
            raw = _val(indent, "firstLine")
            if (indent.tag != qn("w:ind") or len(indent) or set(indent.attrib) != {qn("w:firstLine")}
                    or raw is None or not raw.isascii() or not raw.isdecimal() or len(raw) > 4 or int(raw) > 1440):
                return None
        ids.append((variant, str(index)))
    return ("empty_note_separators", part.content_type, tuple(sorted(root.attrib.items())), namespaces, tuple(ids))


_EMPTY_NOTE_SETTINGS = frozenset(qn("w:" + key) for key in ("footnotePr", "endnotePr"))
_LEGACY_FOOTER_METADATA = _EMPTY_NOTE_SETTINGS | {qn("w:hdrShapeDefaults")}
_NOTE_PART_TYPES = {RT.FOOTNOTES: ("footnotes", CT.WML_FOOTNOTES), RT.ENDNOTES: ("endnotes", CT.WML_ENDNOTES)}


def _legacy_page_shape_defaults(settings):
    office, ext = "{urn:schemas-microsoft-com:office:office}", "{urn:schemas-microsoft-com:vml}ext"
    headers = settings.findall(qn("w:hdrShapeDefaults"))
    return (len(headers) == 1 and not headers[0].attrib and len(headers[0]) == len(headers[0][0]) == 1
            and headers[0][0].tag == office + "shapelayout" and dict(headers[0][0].attrib) == {ext: "edit"}
            and headers[0][0][0].tag == office + "idmap" and not len(headers[0][0][0])
            and dict(headers[0][0][0].attrib) == {ext: "edit", "data": "2"}
            and all(not (n.text or "").strip() and not (n.tail or "").strip() for n in headers[0].iter()))


def _note_parts_are_unreferenced(doc, generated=()):
    """Reject any reachable existing note part, referring story, or extra edge."""
    package = doc.part.package
    expected_parts = {rel.target_part for rel in generated}
    content_types = {content_type for _, content_type in _NOTE_PART_TYPES.values()}
    part_names = {f"/word/{kind}.xml" for kind, _ in _NOTE_PART_TYPES.values()}
    if any(rel not in generated and (rel.reltype in _NOTE_PART_TYPES
               or not rel.is_external and rel.target_part in expected_parts) for rel in package.iter_rels()):
        return False
    banned_tags = _EMPTY_NOTE_SETTINGS | {
        qn("w:" + key) for key in ("footnoteReference", "endnoteReference", "footnoteRef", "endnoteRef")
    }
    for part in package.iter_parts():
        if part in expected_parts or part is doc.part._settings_part:
            continue
        if part.content_type in content_types or part.partname in part_names:
            return False
        if (part is doc.part or part.content_type.startswith(
                "application/vnd.openxmlformats-officedocument.wordprocessingml.") and
                part.content_type.endswith("+xml")):
            root = getattr(part, "element", None)
            if root is None:
                root = fromstring(part.blob, parser=XMLParser(resolve_entities=False, no_network=True))
            if any(n.tag in banned_tags for n in root.iter()):
                return False
    return True


def _generated_note_separators(source, actual, *, legacy_page_box=False):
    """Only WPS's freshly materialized, unreferenced pair of empty separator parts."""
    before, after = source.settings._element, actual.settings._element
    metadata = _LEGACY_FOOTER_METADATA if legacy_page_box else _EMPTY_NOTE_SETTINGS
    if (any(n.tag in metadata for n in before)
            or any(rel.reltype in _NOTE_PART_TYPES for rel in source.part.rels.values())
            or any(doc._element.find(".//" + qn("w:" + key)) is not None
                   for doc in (source, actual) for key in ("footnoteReference", "endnoteReference"))):
        return ()
    relations = [rel for rel in actual.part.rels.values() if rel.reltype in _NOTE_PART_TYPES]
    if len(relations) != 2 or {rel.reltype for rel in relations} != _NOTE_PART_TYPES.keys():
        return ()
    for rel in relations:
        kind, content_type = _NOTE_PART_TYPES[rel.reltype]
        if (rel.is_external or rel.target_part.content_type != content_type
                or not legacy_page_box and (rel.target_ref != f"{kind}.xml"
                                            or rel.target_part.partname != f"/word/{kind}.xml")
                or not _empty_note_separators_signature(rel.target_part, kind, newly_generated=not legacy_page_box)):
            return ()
        item = qn("w:" + kind[:-1])
        nodes = after.findall(qn("w:" + kind[:-1] + "Pr"))
        if (len(nodes) != 1 or nodes[0].attrib or len(nodes[0]) != 2
                or any(n.tag != item or len(n) or dict(n.attrib) != {qn("w:id"): str(i)}
                       for i, n in enumerate(nodes[0]))):
            return ()
    if legacy_page_box and not _legacy_page_shape_defaults(after):
        return ()
    if any((n.text or "").strip() or (n.tail or "").strip()
           for root in after if root.tag in metadata for n in root.iter()):
        return ()
    if not legacy_page_box and not (
        _note_parts_are_unreferenced(source) and _note_parts_are_unreferenced(actual, relations)
    ):
        return ()
    return relations


def _generated_legacy_separators(source, actual):
    return _generated_note_separators(source, actual, legacy_page_box=True)


def _native_part_signature(rel, allow_grid_separator_reflow):
    part = rel.target_part
    if allow_grid_separator_reflow:
        default = _empty_note_separators_signature(part, rel.reltype.rsplit("/", 1)[-1])
        if default is not None:
            return default
    return _part_signature(part)


def _attachment_page_break_only(before, after):
    """Accept precisely a true direct page break; all other XML and parts stay intact."""
    tag = qn("w:pageBreakBefore")
    flags = after._p.pPr.findall(tag) if after._p.pPr is not None else []
    if len(flags) != 1 or len(flags[0]) or (flags[0].text or "").strip():
        return False
    if dict(flags[0].attrib) not in ({}, {qn("w:val"): "1"}, {qn("w:val"): "true"}, {qn("w:val"): "on"}):
        return False

    def stripped(paragraph):
        element = deepcopy(paragraph._p)
        if element.pPr is not None:
            for flag in element.pPr.findall(tag):
                element.pPr.remove(flag)
            if not len(element.pPr) and not element.pPr.attrib:
                element.remove(element.pPr)
        return _fingerprint(element, paragraph.part)

    return stripped(before) == stripped(after)


def _planned_normal_delta(before, after, normal):
    """Normal is written by the shared plan, not by the footer alias check."""
    left, right = deepcopy(before), deepcopy(after)
    for entry in (left, right):
        # Eligibility is limited to a root paragraph style, never a linked
        # style or a dependency introduced by the formatting operation.
        if any(entry.find(qn("w:" + tag)) is not None for tag in ("basedOn", "link", "next")):
            return False
        for tag, key in (("semiHidden", "Visibility"), ("unhideWhenUsed", "UnhideWhenUsed")):
            node = entry.find(qn("w:" + tag))
            if node is not None and key in normal["gallery"] and not (len(node) or node.attrib or node.text):
                entry.remove(node)
    for group, tags, parse, expected in (
        ("pPr", ("spacing", "ind", "jc"), _paragraph_values, normal["format"]),
        ("rPr", ("rFonts", "color", "sz", "szCs", "b", "bCs"), _font_values, normal["font"]),
    ):
        old, new = left.find(qn("w:" + group)), right.find(qn("w:" + group))
        if old is None or new is None:
            continue
        for tag in tags:
            a, b = old.find(qn("w:" + tag)), new.find(qn("w:" + tag))
            if b is None or len(b) or b.text or (a is not None and tostring(a) == tostring(b)):
                continue
            check = deepcopy(b)
            removed = set(a.attrib) - set(b.attrib) if a is not None else set()
            if tag == "ind":
                # Character units win for the setter. On this alias-only
                # path also prove any *changed* redundant twips fallback.
                for attr in ("firstLine", "hanging", "left", "right"):
                    chars, twips = _val(check, attr + "Chars"), _val(check, attr)
                    if chars is None or twips is None or (a is not None and _val(a, attr) == twips):
                        continue
                    size = normal["font"].get("Size")
                    if not size or _num(twips) * 5 != _num(chars) * size:
                        return False
            if tag == "rFonts":
                if _val(check, "hint") != (_val(a, "hint") if a is not None else None):
                    return False
                # Replacing a theme with its planned explicit family is the
                # only observed deletion. A missing explicit font is not a match.
                for attr, field in (("eastAsia", "NameFarEast"), ("ascii", "NameAscii"), ("hAnsi", "NameOther")):
                    if field in expected:
                        if _val(check, attr) != expected[field]:
                            return False
                        removed.discard(qn("w:" + attr + "Theme"))
            if removed:
                return False
            if tag == "rFonts" and a is not None:
                # WPS keeps an untouched complex-script theme. No other
                # theme may appear in place of a planned explicit font.
                cs_theme = qn("w:cstheme")
                if check.get(cs_theme) != a.get(cs_theme):
                    return False
                check.attrib.pop(cs_theme, None)
            fields = parse([check])
            if not fields or any(expected.get(key) != value for key, value in fields.items()):
                return False
            if a is not None:
                old.remove(a)
            new.remove(b)
    return tostring(left) == tostring(right)


def _wps_footer_renumbered(left, right, source, actual, before, after, planned_styles):
    """Prove a numeric WPS style-ID shift, not a general footer rewrite."""
    if (left.tag != qn("w:footerReference") or right.tag != left.tag
            or len(left) or len(right) or left.text or right.text
            or set(left.attrib) != {qn("r:id"), qn("w:type")} or set(right.attrib) != set(left.attrib)
            or _val(left, "type") != _val(right, "type")):
        return False
    parts = []
    for doc, node in ((source, left), (actual, right)):
        rel = doc.part.rels.get(node.get(qn("r:id")))
        if rel is None or rel.is_external or rel.reltype != RT.FOOTER:
            return False
        part = rel.target_part
        if (part.content_type != CT.WML_FOOTER or part.rels or not hasattr(part, "element")
                or part.element.tag != qn("w:ftr")):
            return False
        parts.append(part)
    if parts[0].partname != parts[1].partname:
        return False
    if equivalent_wps_style_renumbering(
            parts[0].element, parts[1].element, source, actual, before, after, _fingerprint,
            source_part=parts[0], actual_part=parts[1], part_signature=_part_signature):
        return True
    if not planned_styles:
        return False

    def named(mapping, name):
        found = [key for key, style in mapping.items()
                 if any(_val(n).casefold() == name.casefold() for n in style.findall(qn("w:name")) if _val(n))]
        if len(found) == 1:
            key = found[0]
            style = mapping[key]
            if (key.isascii() and key.isdecimal() and len(key) <= 10 and _val(style, "type") == "paragraph"
                    and _val(style, "customStyle") is None and len(style.findall(qn("w:name"))) == 1
                    and _val(style.find(qn("w:name"))) == name):
                return key
        return None

    def defaults(doc):
        return [tostring(deepcopy(node)) for node in doc.styles.element.findall(qn("w:docDefaults"))]

    def themes(doc):
        return [_part_signature(rel.target_part) if not rel.is_external else rel.target_ref
                for rel in doc.part.rels.values() if rel.reltype == RT.THEME]

    if defaults(source) != defaults(actual) or themes(source) != themes(actual):
        return False
    plan = {definition["style_id"]: definition for definition in planned_styles}
    normal = plan.get("Normal")
    if (not normal or not normal["source_exists"] or named(before, "Normal") != "1"
            or named(after, "Normal") != "1" or not _planned_normal_delta(before["1"], after["1"], normal)):
        return False
    added = 0
    for idx, key in enumerate(_BUILTIN_PARAGRAPH_STYLES[1:], 1):
        name = f"heading {idx}"
        if (key not in plan or named(after, name) != str(idx + 1)
                or plan[key]["source_exists"] != (named(before, name) is not None)):
            return False
        if not plan[key]["source_exists"]:
            added += 1
    old, new = named(before, "footer"), named(after, "footer")
    if not added or not old or not new or int(old) + added != int(new):
        return False
    previous, current = deepcopy(before[old]), deepcopy(after[new])
    current.set(qn("w:styleId"), old)
    if (tostring(previous) != tostring(current) or len(previous.findall(qn("w:basedOn"))) != 1
            or _val(previous.find(qn("w:basedOn"))) != "1"):
        return False
    for root in (previous, parts[0].element, parts[1].element):
        if any(next(root.iter(qn("w:" + tag)), None) is not None
               for tag in ("link", "next", "rStyle", "tblStyle", "numPr", "styleLink", "numStyleLink")):
            return False
    corrected = deepcopy(parts[1].element)
    refs = list(corrected.iter(qn("w:pStyle")))
    for ref in refs:
        if (ref.getparent().tag != qn("w:pPr") or ref.getparent().getparent().tag != qn("w:p")
                or dict(ref.attrib) != {qn("w:val"): new} or len(ref) or ref.text):
            return False
        ref.set(qn("w:val"), old)
    return bool(refs) and tostring(parts[0].element) == tostring(corrected)


def verify_protected_attachment_breaks(source, actual, breaks, *, tables=(), preserve_section_layout=False,
                                       control_rows=(),
                                       preserve_body_objects=False, planned_styles=(), verified_aliases=None,
                                       materialized_numbering_prefixes=None):
    preserve_objects = preserve_section_layout or preserve_body_objects
    generated = _generated_note_separators(source, actual) if preserve_objects else ()
    _verify_native_document_settings(source, actual, generated_settings=_EMPTY_NOTE_SETTINGS if generated else ())
    _require(source.settings.odd_and_even_pages_header_footer ==
             actual.settings.odd_and_even_pages_header_footer, "SECTION_STRUCTURE_UNSUPPORTED")
    source_styles, actual_styles = _style_map(source), _style_map(actual)
    # Changing Normal can also reflow the two unused WPS note separators
    # when the section grid itself is preserved. No user note can qualify.
    _body_topology(source, actual, source_styles, actual_styles, live_wps=True, tables=tables,
                   allow_grid_separator_reflow=preserve_objects, generated_separators=generated)
    _require(len(source.sections) == len(actual.sections), "SECTION_TOPOLOGY")
    keys = {qn("w:" + tag) for tag in ("headerReference", "footerReference", "pgNumType", "titlePg")}
    for section_index, (left, right) in enumerate(zip(source.sections, actual.sections)):
        expected = [n for n in left._sectPr if preserve_section_layout or n.tag in keys]
        observed = [n for n in right._sectPr if preserve_section_layout or n.tag in keys]
        with _plan_location(property_origin="native_section", property_action="verify_preserved_section_count",
                            section_index=section_index, expected_count=len(expected), observed_count=len(observed)):
            _require(len(expected) == len(observed), "PROTECTED_STRUCTURE_CHANGED")
        for a, b in zip(expected, observed):
            if _fingerprint(a, source.part) == _fingerprint(b, actual.part):
                continue
            with _plan_location(property_origin="native_section", property_action="verify_preserved_section_node",
                                section_index=section_index,
                                property_name="footerReference" if a.tag == qn("w:footerReference") else "section"):
                _require(preserve_section_layout and _wps_footer_renumbered(
                    a, b, source, actual, source_styles, actual_styles, planned_styles,
                ), "PROTECTED_STRUCTURE_CHANGED")
            if verified_aliases is not None:
                verified_aliases.append("footer")
    before, after = source.paragraphs, actual.paragraphs
    _require(len(before) == len(after), "SOURCE_MAPPING")
    for index, (left, right) in enumerate(zip(before, after)):
        with _plan_location(source_index=index, output_index=index, property_origin="live_paragraph"):
            _require(left.text == right.text, "TEXT_CHANGE_UNSUPPORTED")
            if preserve_section_layout:
                left_end = left._p.pPr is not None and left._p.pPr.sectPr is not None
                right_end = right._p.pPr is not None and right._p.pPr.sectPr is not None
                _require(left_end == right_end, "SECTION_TOPOLOGY")
            with _plan_location(property_name="bookmark", property_action="verify_preserved"):
                _require(_bookmark_positions(left) == _bookmark_positions(right), "PROTECTED_RANGE")
            if _contextual_spacing_is_off(left):
                with _plan_location(property_name="contextualSpacing", property_action="verify_preserved"):
                    _require(_contextual_spacing_is_off(right), "PARAGRAPH_PROPERTY_UNSUPPORTED")
            elif _simple_paragraph(left, allow_authored_tabs=True) and _contextual_spacing_effectively_off(
                    left, source, source_styles):
                with _plan_location(property_name="contextualSpacing", property_action="verify_inherited_default"):
                    _require(_contextual_spacing_effectively_off(right, actual, actual_styles), "PARAGRAPH_PROPERTY_UNSUPPORTED")
            authored_tabs = _compare_authored_tabs(left, right)
            if index in breaks:
                _require(_attachment_page_break_only(left, right), "PROTECTED_RANGE")
            elif index in control_rows:
                _verify_breaks(left, right)
            elif not all(_simple_paragraph(
                    p, materialized_prefix=(materialized_numbering_prefixes or {}).get(index, ""),
                    allow_authored_tabs=authored_tabs,
            ) for p in (left, right)):
                _require(_live_protected_equal(left, right, source_styles, actual_styles), "PROTECTED_RANGE")
    return len(generated)


def _verify_text_grid(source_section, actual_section, planned):
    mode = planned.get("layout_mode", 1)
    grids = actual_section.findall(qn("w:docGrid"))
    if not grids and mode == 0:
        return  # No element is the native no-grid representation.
    _require(len(grids) == 1, "SECTION_GRID_UNSUPPORTED")
    grid, original = grids[0], source_section.find(qn("w:docGrid"))
    _attrset(grid, ("type", "charsPerLine", "linesPerPage", "charSpace", "linePitch"))
    _require(not len(grid) and not (grid.text or "").strip() and
             _GRID_MODES.get(_val(grid, "type", "default")) == mode, "SECTION_GRID_UNSUPPORTED")
    for key, attr in (("chars", "charsPerLine"), ("lines", "linesPerPage"),
                      ("char_space", "charSpace"), ("line_pitch", "linePitch")):
        value = _val(grid, attr)
        if key in planned:
            # WPS can omit the counts; COM verifies both active counts, and
            # the active physical pitches must be present in the live XML.
            if value is None and key in ("chars", "lines"):
                continue
            with _plan_location(property_name=attr, expected_value=planned[key]):
                _require(value == str(planned[key]), "SECTION_GRID_UNSUPPORTED")
        elif value is not None:
            # Do not grant permission for an unrelated change to a dormant axis.
            _require(value == "0" or original is not None and value == _val(original, attr),
                     "SECTION_GRID_UNSUPPORTED")


def verify_page_box_preservation(
    source, actual, page_boxes, formatted_sections=(), planned_font_names=(), breaks=(), tables=(),
    materialized_numbering_prefixes=None, control_rows=(),
):
    """Verify the actual pre-save WPS package, not an Engine prediction."""
    planned_grid = next((sec.get("text_grid") for sec in formatted_sections if sec.get("text_grid")), None)
    legacy = bool(planned_grid) and _legacy_wps_mode(source) and _legacy_wps_mode(actual)
    _require(page_boxes or planned_grid, "SECTION_STRUCTURE_UNSUPPORTED")
    if page_boxes:
        with _plan_location(property_origin="generated_footer", property_action="verify_page_box_serialization"):
            _require(verify_native_page_box_parts(actual, page_boxes, allow_legacy_vml=legacy),
                     "SECTION_STRUCTURE_UNSUPPORTED")
    with _plan_location(property_origin="section", property_action="verify_section_count",
                        expected_length=len(source.sections), actual_length=len(actual.sections)):
        _require(len(source.sections) == len(actual.sections) == 1, "SECTION_TOPOLOGY")
    left, right = source.sections[0]._sectPr, actual.sections[0]._sectPr
    ignored = set()
    if page_boxes:
        if page_boxes[0].get("wps_number_in_dash"):
            with _plan_location(property_origin="generated_footer", property_action="verify_wps_page_migration"):
                _require(wps_page_field_blocker(source) is None and empty_page_headers(actual)
                         and read_owned_page_boxes(actual, allow_legacy_vml=legacy) ==
                         [{k: v for k, v in box.items() if k != "wps_number_in_dash"} for box in page_boxes],
                         "PROTECTED_STRUCTURE_CHANGED")
            ignored = {qn("w:" + tag) for tag in ("headerReference", "footerReference", "titlePg", "pgNumType")}
        elif any("replaces" in box for box in page_boxes):
            with _plan_location(property_origin="generated_footer", property_action="verify_page_box_owner"):
                _require(read_owned_page_boxes(source, allow_legacy_vml=_legacy_wps_mode(source)) ==
                         [box.get("replaces") for box in page_boxes], "PROTECTED_STRUCTURE_CHANGED")
                _require([box["kind"] for box in page_boxes] == [box["replaces"]["kind"] for box in page_boxes],
                         "PROTECTED_STRUCTURE_CHANGED")
                _require(read_owned_page_boxes(actual, allow_legacy_vml=_legacy_wps_mode(actual)) ==
                         [{k: v for k, v in box.items() if k != "replaces"} for box in page_boxes],
                         "PROTECTED_STRUCTURE_CHANGED")
            # Only the contents of the owned footer slots may change. Even
            # blank headers, first-page flags and the page start stay intact.
            ignored = {qn("w:footerReference")}
        else:
            _require(not any(left.findall(qn("w:" + tag)) for tag in ("headerReference", "footerReference")),
                     "PROTECTED_STRUCTURE_CHANGED")
            _require(empty_page_headers(actual), "PROTECTED_STRUCTURE_CHANGED")
            ignored = {qn("w:" + tag) for tag in ("headerReference", "footerReference", "titlePg", "pgNumType")}
    if formatted_sections:
        ignored.update(qn("w:" + tag) for tag in ("pgSz", "pgMar"))
    fmt = formatted_sections[0]["format"] if planned_grid else {}
    if legacy or (fmt.get("PageWidth"), fmt.get("PageHeight")) == _WPS_A4_PT:
        with _plan_location(property_origin="native_section", section_index=0, property_action="verify_page_dimensions"):
            paper = right.findall(qn("w:pgSz"))
            _require(len(paper) == 1 and _val(paper[0], "w") == str(round(fmt["PageWidth"] * 20))
                     and _val(paper[0], "h") == str(round(fmt["PageHeight"] * 20)), "SECTION_LAYOUT_UNSUPPORTED")
    if planned_grid:
        with _plan_location(property_origin="native_section", section_index=0, property_action="verify_grid_serialization"):
            _verify_text_grid(left, right, planned_grid)
        ignored.add(qn("w:docGrid"))
    _require([_fingerprint(n, source.part) for n in left if n.tag not in ignored] ==
             [_fingerprint(n, actual.part) for n in right if n.tag not in ignored], "SECTION_STRUCTURE_UNSUPPORTED")
    generated = _generated_legacy_separators(source, actual) if legacy and page_boxes else ()
    metadata = _LEGACY_FOOTER_METADATA
    if not generated:
        # Fresh modern page boxes and grid initialization can also cause WPS
        # to materialize the same pair without creating user notes. The exact
        # OPC, XML, absence-of-references and settings checks still apply.
        generated = _generated_note_separators(source, actual)
        metadata = _EMPTY_NOTE_SETTINGS
    _verify_native_document_settings(
        source, actual, planned_grid=bool(planned_grid),
        generated_settings=metadata if generated else (), page_boxes=page_boxes,
    )

    source_styles, actual_styles = _style_map(source), _style_map(actual)
    _body_topology(source, actual, source_styles, actual_styles, allow_grid_separator_reflow=bool(planned_grid),
                   live_wps=True, generated_separators=generated, tables=tables, formatted_sections=formatted_sections)
    _require(len(source.paragraphs) == len(actual.paragraphs), "SOURCE_MAPPING")
    for index, (before, after) in enumerate(zip(source.paragraphs, actual.paragraphs)):
        with _plan_location(source_index=index, output_index=index, property_origin="live_paragraph"):
            with _plan_location(property_action="verify_text", expected_length=utf16_length(before.text),
                                actual_length=utf16_length(after.text)):
                _require(before.text == after.text, "TEXT_CHANGE_UNSUPPORTED")
            if _contextual_spacing_is_off(before):
                with _plan_location(property_name="contextualSpacing", expected_value=False, property_action="verify_preserved"):
                    _require(_contextual_spacing_is_off(after), "PARAGRAPH_PROPERTY_UNSUPPORTED")
            if (planned_grid and _simple_paragraph(before, allow_authored_tabs=True)
                    and _contextual_spacing_effectively_off(before, source, source_styles)):
                with _plan_location(property_name="contextualSpacing", expected_value=False, property_action="verify_inherited_default"):
                    _require(_contextual_spacing_effectively_off(after, actual, actual_styles), "PARAGRAPH_PROPERTY_UNSUPPORTED")
            # Compare user bookmarks; WPS can independently move its collapsed navigation marker.
            with _plan_location(property_name="bookmark", property_action="verify_preserved"):
                _require(_bookmark_positions(before) == _bookmark_positions(after), "PROTECTED_RANGE")
            authored_tabs = _compare_authored_tabs(before, after)
            if index in breaks:
                _require(_attachment_page_break_only(before, after), "PROTECTED_RANGE")
            elif index in control_rows:
                _verify_breaks(before, after)
            elif not all(_simple_paragraph(
                    p, materialized_prefix=(materialized_numbering_prefixes or {}).get(index, ""),
                    allow_authored_tabs=authored_tabs,
            ) for p in (before, after)):
                _require(_live_protected_equal(before, after, source_styles, actual_styles), "PROTECTED_RANGE")

    def relationships(doc):
        out, wps_custom, font_tables = Counter(), Counter(), []
        for rel in doc.part.rels.values():
            kind = rel.reltype.rsplit("/", 1)[-1]
            if (rel in generated or kind in {"styles", "settings"} or (page_boxes and kind in {"header", "footer"})
                    or (isinstance(materialized_numbering_prefixes, _VerifiedNumberingPrefixes)
                        and materialized_numbering_prefixes.owns_relation(rel))):
                continue
            if rel.is_external:
                out[(rel.reltype, rel.target_ref)] += 1
                continue
            part = rel.target_part
            signature = (rel.reltype, _native_part_signature(rel, bool(planned_grid)))
            if kind == "fontTable":
                font_tables.append((signature, part))
                continue
            if kind == "customXml" and fromstring(part.blob, parser=XMLParser(
                resolve_entities=False, no_network=True
            )).tag == "{http://www.wps.cn/officeDocument/2013/wpsCustomData}customData":
                wps_custom[signature] += 1
            else:
                out[signature] += 1
        return out, wps_custom, font_tables

    before, before_wps, before_fonts = relationships(source)
    after, after_wps, after_fonts = relationships(actual)
    with _plan_location(property_origin="font_table", property_action="verify_preservation"):
        _require([sig for sig, _ in before_fonts] == [sig for sig, _ in after_fonts]
                 or (len(before_fonts) == len(after_fonts) == 1
                     and _font_table_growth_only(before_fonts[0][1], after_fonts[0][1], planned_font_names)),
                 "PROTECTED_PART_CHANGED")
    # Removing the sole old textbox can retire its WPS ID record or
    # replace that record with one referring to the newly generated box.
    migrated = bool(page_boxes and page_boxes[0].get("wps_number_in_dash"))
    new_shape_map = migrated and sum(after_wps.values()) == 1 and any(
        rel.reltype == RT.CUSTOM_XML and not rel.is_external
        and (rel.reltype, _part_signature(rel.target_part)) in after_wps and owned_shape_metadata(actual, rel.target_part)
        for rel in actual.part.rels.values()
    )
    if (before_wps and sum(before_wps.values()) == 1 and page_boxes and (
            (migrated and (not after_wps or new_shape_map)) or
            (not after_wps and all("replaces" in box and "style" not in box["replaces"] and "style" in box
                                   for box in page_boxes)))):
        for rel in source.part.rels.values():
            if (rel.reltype == RT.CUSTOM_XML and not rel.is_external
                    and (rel.reltype, _part_signature(rel.target_part)) in before_wps
                    and owned_shape_metadata(source, rel.target_part)):
                before_wps.clear()
                break
    _require(before == after and not (before_wps - after_wps) and sum((after_wps - before_wps).values()) <= 1,
             "PROTECTED_PART_CHANGED")
    return len(generated)


# The Engine output reconstructs a DOCX. These observed settings are not
# requested native writes in the isolated page-box trial. The before-save
# verifier above still requires the original values and elements to survive.
_PAGE_BOX_EXPORT_SETTINGS = frozenset(qn("w:" + name) for name in (
    "compat", "decimalSymbol", "documentProtection", "endnotePr", "evenAndOddHeaders",
    "footnotePr", "listSeparator", "proofState", "savePreviewPicture", "shapeDefaults", "updateFields", "zoom",
)) | frozenset({
    "{http://schemas.microsoft.com/office/word/2010/wordml}docId",
    "{http://schemas.openxmlformats.org/markup-compatibility/2006}AlternateContent",
})


def _page_settings_signature(doc, *, keep_existing=False, native_grid=False):
    settings = doc.settings._element
    ignorable = "{http://schemas.openxmlformats.org/markup-compatibility/2006}Ignorable"
    ignored = set(_PAGE_BOX_EXPORT_SETTINGS)
    if keep_existing:
        ignored.add(qn("w:rsids"))
    if keep_existing or native_grid:
        ignored.update(_grid_display_defaults(settings))
    return ({k: v for k, v in settings.attrib.items() if k != ignorable}, Counter(
        _fingerprint(element, doc.part._settings_part)
        for element in settings if element.tag not in ignored
    ))


@lru_cache(maxsize=2)
def _blank_page_settings(keep_existing=False):
    # prepare_render_context starts from this installed python-docx template.
    return _page_settings_signature(Document(), keep_existing=keep_existing)


# Measured differences between legacy WPS snapshots and that blank template.
# This is not an exclusion list for verify_page_box_preservation: the original
# live values must survive the native write, including tabs and grid spacing.
_LEGACY_TEMPLATE_DELTAS = _DRAWING_DISPLAY_TAGS | {
    qn("w:" + name) for name in (
        "bordersDoNotSurroundHeader", "bordersDoNotSurroundFooter", "defaultTabStop", "hyphenationZone",
        "drawingGridVerticalSpacing", "characterSpacingControl", "rsids", "themeFontLang",
        "doNotIncludeSubdocsInStats", "doNotAutoCompressPictures",
    )
} | {qn("m:mathPr"), "{http://schemas.microsoft.com/office/word/2010/wordml}defaultImageDpi"}


def _legacy_template_only(src, before, after, *, keep_existing=False, wps_page_field=False):
    if (not (_legacy_wps_mode(src) or wps_page_field)
            or before[0] != after[0] or after != _blank_page_settings(keep_existing)):
        return False
    old, new = before[1], after[1]
    allowed = _LEGACY_TEMPLATE_DELTAS
    if wps_page_field:
        # Engine's reference starts from a blank template. These source
        # switches are never written, and must match on live OPC readback.
        allowed = allowed | {qn("w:" + name) for name in ("embedSystemFonts", "mirrorMargins", "noPunctuationKerning")}
    if keep_existing and _legacy_page_shape_defaults(src.settings._element):
        # The exact prior VML owner was verified; the live readback still has
        # to preserve this id map, all original footer parts and all settings.
        allowed = allowed | {qn("w:hdrShapeDefaults")}
    return (len({entry[0] for entry in old}) == sum(old.values())
            and all(entry[0] in allowed for entry in (old - new) | (new - old)))


_ALTERNATES = (
    ("LeftIndent", "CharacterUnitLeftIndent"), ("RightIndent", "CharacterUnitRightIndent"),
    ("FirstLineIndent", "CharacterUnitFirstLineIndent"),
    ("SpaceBefore", "LineUnitBefore"), ("SpaceAfter", "LineUnitAfter"),
)


def _overlay(base, props):
    result = dict(base)
    for first, second in _ALTERNATES:
        if first in props:
            result.pop(second, None)
        if second in props:
            result.pop(first, None)
    result.update(props)
    return result


_FONT_DEFAULTS = {
    "Italic": False, "ItalicBi": False, "Bold": False, "BoldBi": False, "Underline": 0,
    "Spacing": 0, "Superscript": False, "Subscript": False,
}

_RUN_EFFECT_FLAGS = {"strike", "dstrike", "shadow", "outline", "emboss", "imprint", "caps", "smallCaps"}
_RUN_EFFECTS = _RUN_EFFECT_FLAGS | {"shd", "highlight", "em", "effect", "bdr"}
_RUN_METADATA = {"noProof", "snapToGrid", "kern", "position", "w", "fitText", "eastAsianLayout"}
_PROTECTED_RUN_CHANGES = {qn("w:" + name) for name in (
    "ins", "del", "moveFrom", "moveTo", "rPrChange", "vanish", "webHidden", "specVanish",
)}
_RUN_MAPPED = {"rFonts", "lang", "color", "b", "bCs", "i", "iCs", "sz", "szCs", "spacing", "u", "vertAlign"}
_PARAGRAPH_METADATA = {"suppressAutoHyphens", "suppressLineNumbers", "suppressOverlap", "cnfStyle", "divId"}
_PARAGRAPH_MAPPED = (set(_PFLAGS) | set(_LINE_BREAK_FLAGS) | set(SOURCE_LAYOUT_DEFAULTS)
                     | {"pStyle", "sectPr", "rPr", "bidi", "jc", "outlineLvl", "ind", "spacing", "shd", "tabs"})


def _run_extra(child):
    """Return the source-only property group. Target parsing never uses this policy."""
    tag = QName(child)
    if tag.namespace == _WORD_NS and tag.localname in _RUN_MAPPED:
        return None
    if tag.namespace == _WORD_NS and tag.localname in _RUN_EFFECTS:
        return "decoration"
    if (tag.namespace in _EXTENSION_NS or (tag.namespace == _WORD_NS and tag.localname in _RUN_METADATA)
            or _opaque_scalar(child, tag)):
        return "metadata"
    return None


def _run_extras(rpr):
    if rpr is None:
        return {}
    extra = {}
    for child in rpr:
        if child.tag in _PROTECTED_RUN_CHANGES:
            raise NativeFormatPlanError("WPS_NATIVE_PLAN_FONT_PROPERTY_UNSUPPORTED", {
                "property_group": "run_ooxml", "property_name": _name(child.tag),
                "property_action": "verify_source_metadata",
            })
        if child.tag == qn("w:rtl"):
            with _plan_location(property_group="run_ooxml", property_name="rtl",
                                property_action="require_explicit_off"):
                _require(child.tag not in extra and _simple_property(child) and set(child.attrib) == {qn("w:val")}
                         and _val(child) in ("off", "false", "0"), "FONT_PROPERTY_UNSUPPORTED")
                extra[child.tag] = ("metadata", False)
            continue
        kind = _run_extra(child)
        if not kind:
            continue
        with _plan_location(property_group="run_ooxml", property_name="unmapped",
                            property_action="verify_source_decoration"):
            _require(child.tag not in extra and _flat_metadata(child), "FONT_PROPERTY_UNSUPPORTED")
            if _name(child.tag) in _RUN_EFFECT_FLAGS:
                _attrset(child, ("val",))
                if not _flag(_val(child)):
                    kind = "disabled"
            elif (kind == "decoration" and _name(child.tag) in {"highlight", "effect", "em"}
                  and dict(child.attrib) == {qn("w:val"): "none"}):
                kind = "disabled"
            extra[child.tag] = (kind, tuple(sorted(child.attrib.items())))
    return extra


def _run_extra_spans(paragraph, *, resetting=False):
    # Preserve spans, not Run indices. Font setters can split or merge Runs.
    position, result = 0, {"metadata": {}, "decoration": {}}
    for run in paragraph.runs:
        end = position + utf16_length(run.text)
        if end != position:
            for tag, (kind, value) in _run_extras(run._r.rPr).items():
                if kind == "disabled":
                    if resetting:
                        continue  # A negotiated reset can emit an explicit off.
                    kind = "decoration"
                spans = result[kind].setdefault(tag, [])
                if spans and spans[-1][1] == position and spans[-1][2] == value:
                    spans[-1] = (spans[-1][0], end, value)
                else:
                    spans.append((position, end, value))
        position = end
    return result


def _paragraph_metadata(ppr):
    values = {}
    if ppr is not None:
        for child in ppr:
            tag = QName(child)
            if tag.namespace == _WORD_NS and tag.localname in _PARAGRAPH_MAPPED:
                continue
            if (tag.namespace in _EXTENSION_NS or (tag.namespace == _WORD_NS and tag.localname in _PARAGRAPH_METADATA)
                    or _opaque_scalar(child, tag)):
                with _plan_location(property_group="paragraph_ooxml", property_name="unmapped",
                                    property_action="verify_source_metadata"):
                    _require(_flat_metadata(child) and child.tag not in values, "PARAGRAPH_PROPERTY_UNSUPPORTED")
                    values[child.tag] = tuple(sorted(child.attrib.items()))
    return values


def _source_font_keys(rpr, *, direct_run=False, extra_kinds=None):
    """A source theme font/color is also cleared by an explicit native value."""
    if rpr is None:
        return set()
    clone = deepcopy(rpr)
    extra = _run_extras(rpr) if direct_run and extra_kinds is not None else {}
    for child in list(clone):
        if not direct_run and child.tag == qn("w:kern"):
            # Source style kerning is a threshold, not Font.Spacing.
            # Leave it in the original style, never invent a target setter.
            value = _val(child)
            _require(len(rpr.findall(child.tag)) == 1 and _simple_property(child)
                     and set(child.attrib) == {qn("w:val")} and value and value.isascii()
                     and value.isdecimal() and len(value) <= 5 and int(value) <= 65535,
                     "FONT_PROPERTY_UNSUPPORTED")
            clone.remove(child)
            continue
        if child.tag in extra:
            extra_kinds.add(extra[child.tag][0])
            clone.remove(child)
            continue
        if direct_run and child.tag == qn("w:u"):
            # A source underline (including coloured/wavy variants) will be
            # replaced by the template. Never interpret it as a target setter.
            _require(_flat_metadata(child) and len(rpr.findall(child.tag)) == 1, "FONT_PROPERTY_UNSUPPORTED")
            child.attrib.clear()
            child.set(qn("w:val"), "none")
            continue
        # Direct proofing languages (including mixed English and Chinese)
        # are not native Font setters. Their text intervals are verified below.
        if child.tag == qn("w:lang"):
            with _plan_location(property_group="run_ooxml", property_name="lang",
                                property_action="validate_proofing"):
                _require(len(rpr.findall(child.tag)) == 1 and _valid_language(child), "FONT_PROPERTY_UNSUPPORTED")
                # The receipt proves direct ranges, not arbitrary style definitions.
                _require(direct_run or dict(child.attrib) == {qn("w:eastAsia"): "zh-CN"}, "FONT_PROPERTY_UNSUPPORTED")
                clone.remove(child)
                continue
        if child.tag == qn("w:color") and any("theme" in _name(k).lower() for k in child.attrib):
            for key in list(child.attrib):
                if "theme" in _name(key).lower():
                    del child.attrib[key]
            if _val(child) is None:
                child.set(qn("w:val"), "auto")  # only field presence is queried
        elif child.tag == qn("w:rFonts"):
            for theme, attr in (("asciiTheme", "ascii"), ("hAnsiTheme", "hAnsi"),
                                ("eastAsiaTheme", "eastAsia"), ("cstheme", "cs"), ("csTheme", "cs")):
                if qn("w:" + theme) in child.attrib:
                    del child.attrib[qn("w:" + theme)]
                    child.set(qn("w:" + attr), "theme")
    return set(_font_values(clone))


def _bookmark_positions(paragraph):
    positions = []
    offset = 0
    children = list(paragraph._p)
    navigation = wps_navigation_bookmark(children)
    if navigation is not None:
        del children[navigation:navigation + 2]
    for child in children:
        if child.tag in (qn("w:bookmarkStart"), qn("w:bookmarkEnd")):
            positions.append((offset, _fingerprint(child, paragraph.part)))
        elif child.tag == qn("w:r"):
            offset += utf16_length(child.text)
    return positions


def _protected_kind(paragraph):
    """Only fixed diagnostic labels may leave the snapshot."""
    if _bookmark_positions(paragraph):
        return "bookmark"
    if paragraph._p.xpath(".//w:drawing | .//w:pict | .//w:object"):
        return "drawing"
    if paragraph._p.xpath("./w:r/w:br"):
        return "break"
    if paragraph._p.xpath(".//w:fldChar | .//w:fldSimple"):
        return "field"
    return "paragraph" if _simple_paragraph(paragraph) else "other"


def _authored_tab_positions(paragraph):
    """Offsets of actual unadorned run tab controls, independent of the run split."""
    position, tabs = 0, []
    for run in paragraph.runs:
        for node in run._r:
            if node.tag == qn("w:t"):
                value = node.text or ""
                if "\t" in value:
                    return None  # A tab literal is not an OOXML tab control.
                position += utf16_length(value)
            elif node.tag == qn("w:tab"):
                if node.attrib or len(node) or node.text is not None:
                    return None
                tabs.append(position)
                position += 1
    return tuple(tabs)


def _verify_breaks(before, after):
    signature = writable_breaks(before)
    _require(signature and signature == writable_breaks(after) and before.text == after.text
             and not native_numbering.requires_list_protection(after),
             "PROTECTED_RANGE")


def _bind_break_runs(plan, source, target, host, *, soft_break_format=False):
    """Map Engine offsets onto Writer, whose page feeds consume one unit.

    Page feeds, CR and unknown controls are text-only. A capable Writer may
    set only resolved Bold and Size on one proven plain break, never across it.
    """
    raw = host["raw_text"]
    projected = raw_binding_text(source._p)
    _require(raw in (projected, projected.replace("\v", "\n"))
             and raw.replace("\v", "\n").replace("\f", "") == target.text,
             "SOURCE_MAPPING")
    breaks = dict(writable_breaks(source)) if soft_break_format else {}
    runs = iter(plan["runs"])
    current = next(runs, None)
    position = start = engine = 0
    result = []

    def append(text, font):
        nonlocal position
        end = position + utf16_length(text)
        result.append({"start_utf16": position, "end_utf16": end, "text_sha256": _digest(text), "font": font})
        position = end

    for i, char in enumerate(raw):
        if char in "\v\n\f":
            if start < i:
                append(raw[start:i], current["font"])
            font = {}
            if char in "\v\n" and breaks.get(position) in {"br", "textWrapping"} and current is not None:
                props = current["font"]
                if type(props.get("Bold")) is bool:
                    font["Bold"] = props["Bold"]
                size = props.get("Size")
                if type(size) in (int, float) and isfinite(size) and size > 0:
                    font["Size"] = size
            append(char, font)
            start = i + 1
            if char == "\f":
                continue
        _require(current is not None, "SOURCE_MAPPING")
        engine += 2 if ord(char) > 0xffff else 1
        if engine == current["end_utf16"]:
            if start <= i:
                append(raw[start:i + 1], current["font"])
            start = i + 1
            current = next(runs, None)
    _require(current is None and position == utf16_length(raw), "SOURCE_MAPPING")
    plan.update(runs=result, text_sha256=_digest(raw), text_length_utf16=position, verify_source_layout=True)


def _simple_paragraph_tabs(p, *, allow_breaks=False):
    """Return authored tab positions, or None if the range is not simple."""
    children = list(p._p)
    # WPS may anchor its collapsed last-edit bookmark between text runs,
    # including at either edge. It owns no text; do not write the anchor.
    navigation = wps_navigation_bookmark(children)
    if navigation is not None:
        del children[navigation:navigation + 2]
    allowed_run = {qn("w:rPr"), qn("w:t"), qn("w:tab")}
    if allow_breaks and writable_breaks(p):
        allowed_run.update((qn("w:br"), qn("w:cr")))
    if not all(c.tag in (qn("w:pPr"), qn("w:r")) for c in children) or not all(
            all(c.tag in allowed_run or (c.tag == qn("w:lastRenderedPageBreak")
                and not c.attrib and not len(c) and c.text is None) for c in r._r) for r in p.runs):
        return None
    return _authored_tab_positions(p)


def _simple_paragraph(p, *, materialized_prefix="", allow_authored_tabs=False):
    tabs = _simple_paragraph_tabs(p)
    if materialized_prefix.endswith("\t"):
        return tabs == (utf16_length(materialized_prefix) - 1,) and p.text.startswith(materialized_prefix)
    return tabs is not None and (not tabs or allow_authored_tabs)


def _compare_authored_tabs(left, right):
    # A native numbering prefix remains a separate receipt concern. Only
    # callers already comparing bound paragraph pairs may authorize tabs
    # without a numbering receipt, and then only at the same source offsets.
    old = _authored_tab_positions(left)
    return bool(old) and old == _authored_tab_positions(right)


def _ends_body_after_table(paragraph):
    # WPS adds a final empty body paragraph when the file ends in a table.
    # Contextual spacing only affects adjacent paragraphs of the same style.
    # This empty paragraph directly abuts a table and the end of the story.
    element = paragraph._p
    before, after = element.getprevious(), element.getnext()
    return (not paragraph.text and not len(element)
            and before is not None and before.tag == qn("w:tbl")
            and (after is None or after.tag == qn("w:sectPr")))


def _contextual_spacing_is_off(paragraph):
    """Only an explicit, unambiguous false avoids any inheritance assumptions."""
    props = paragraph._p.pPr
    if props is None:
        return False
    flags = props.findall(qn("w:contextualSpacing"))
    return (len(flags) == 1 and set(flags[0].attrib) == {qn("w:val")} and not len(flags[0])
            and _val(flags[0]) in ("0", "false", "off"))


def _contextual_spacing_effectively_off(paragraph, document, styles, *, style_id=None, include_direct=True):
    tag = qn("w:contextualSpacing")
    owners = [styles[key].find(qn("w:pPr")) for key in reversed(list(_style_chain(
        style_id if style_id is not None else paragraph.style.style_id, styles)))]
    if include_direct:
        owners.insert(0, paragraph._p.pPr)
    for owner in owners:
        flags = owner.findall(tag) if owner is not None else []
        if flags:
            return (len(flags) == 1 and not len(flags[0])
                    and dict(flags[0].attrib) == {qn("w:val"): _val(flags[0])}
                    and _val(flags[0]) in ("0", "false", "off"))
    return not _default_pflag(document, "contextualSpacing")


def _whole_style_rebinding_disables_contextual_spacing(left, right, source, output, source_styles, target_styles):
    # The inherited setting changes through the actual native Style binding
    # (including a proven WPS numeric alias), not through an unsupported
    # paragraph or shared-style setter. A direct flag cannot be cleared here.
    if left._p.xpath("./w:pPr/w:contextualSpacing") or not _contextual_spacing_effectively_off(
            right, output, target_styles, include_direct=False):
        return False
    style_id = right.style.style_id
    name = _val(target_styles[style_id].find(qn("w:name")))
    source_id, source_style = _source_style_binding(style_id, name, source_styles)
    if source_style is not None:
        return (source_id != left.style.style_id and _val(source_style.find(qn("w:name"))) == name
                and _contextual_spacing_effectively_off(left, source, source_styles,
                                                        style_id=source_id, include_direct=False))
    # Writer creates a catalog style with real WPS Normal as BaseStyle.
    # Test its existing inheritance; do not assume absence means false or
    # permit clearing an actual direct source flag via a style change.
    definition = _style_record(style_id, target_styles, source_styles)
    if not definition.get("create_native") or "NoSpaceBetweenParagraphsOfSameStyle" in definition["format"]:
        return False
    normal_id, normal = _source_style_binding("Normal", "Normal", source_styles)
    default = source.styles.default(WD_STYLE_TYPE.PARAGRAPH)
    return (normal is not None and default is not None and default._element is normal and default.builtin
            and _contextual_spacing_effectively_off(left, source, source_styles,
                                                    style_id=normal_id, include_direct=False))


def verify_contextual_spacing_off(actual, indexes):
    paragraphs, styles = actual.paragraphs, _style_map(actual)
    for index in indexes:
        with _plan_location(source_index=index, output_index=index, property_origin="live_paragraph",
                            property_name="contextualSpacing", property_action="verify_inherited_default"):
            _require(index < len(paragraphs) and _contextual_spacing_effectively_off(paragraphs[index], actual, styles),
                     "PARAGRAPH_PROPERTY_UNSUPPORTED")


def _observed_source_layout(paragraph, **options):
    try:
        return paragraph_source_layout(paragraph, **options)
    except SourceLayoutError as exc:
        raise NativeFormatPlanError("WPS_NATIVE_PLAN_PARAGRAPH_PROPERTY_UNSUPPORTED", {
            "property_group": "paragraph_ooxml", "property_name": exc.property_name,
            "property_action": "validate_source_layout",
        }) from exc


def _require_layout_equivalence(before, after):
    for name, default in SOURCE_LAYOUT_DEFAULTS.items():
        if before.get(name, default) != after.get(name, default):
            raise NativeFormatPlanError("WPS_NATIVE_PLAN_SOURCE_LAYOUT_CHANGED", {
                "property_group": "paragraph_ooxml", "property_name": name,
                "property_action": "verify_source_layout",
            })


def _proofing_spans(paragraph):
    """Merge equal neighbours: WPS can split runs around a font change."""
    position, spans = 0, []
    for run in paragraph.runs:
        end = position + utf16_length(run.text)
        rpr = run._r.rPr
        nodes = rpr.findall(qn("w:lang")) if rpr is not None else []
        if nodes and position != end:
            with _plan_location(property_group="run_ooxml", property_name="lang",
                                property_action="verify_proofing", run_start_utf16=position):
                _require(len(nodes) == 1 and _valid_language(nodes[0]), "SOURCE_LAYOUT_CHANGED")
            language = _language_values(nodes[0])
            if spans and spans[-1][1] == position and spans[-1][2] == language:
                spans[-1] = (spans[-1][0], end, language)
            else:
                spans.append((position, end, language))
        position = end
    return spans


def _verify_decorations(source, live, allowed, group, index, observe):
    # An unavailable Reset preserves the original exactly. A successful
    # Reset may remove the authorised direct effects, never relocate/recolour
    # them or introduce a different effect.
    if not source and not live:
        return
    if group == "font":
        # Font.Reset may remove a shadow while a range-level highlight
        # survives. Verify each property over its entire original interval.
        _require(all(source.get(tag) == spans for tag, spans in live.items()), "SOURCE_LAYOUT_CHANGED")
        removed = len(source) - len(live)
        retained = len(live)
    else:
        _require(not live or source == live, "SOURCE_LAYOUT_CHANGED")
        removed, retained = int(not live), int(bool(live))
    _require(not removed or group in allowed, "SOURCE_LAYOUT_CHANGED")
    if observe and removed:
        observe("decoration_cleared", source_index=index, property_group=group, observed_count=removed)
    if observe and retained:
        observe("decoration_retained", source_index=index, property_group=group, observed_count=retained)


def verify_source_paragraph_layout(original, actual, indexes, *, decoration_rows=None, observe=None):
    if not indexes:
        return
    before, after = original.paragraphs, actual.paragraphs
    live_direction = _direction_checker(actual, _style_map(actual))
    for index in indexes:
        with _plan_location(source_index=index, property_origin="live_paragraph"):
            _require(index < len(before) and index < len(after), "SOURCE_MAPPING")
            _explicit_ltr(after[index]._p.pPr)
            if live_direction:
                live_direction(after[index].style.style_id)
            _require_layout_equivalence(_observed_source_layout(before[index]), _observed_source_layout(after[index]))
            allowed = (decoration_rows or {}).get(index, ())
            with _plan_location(property_group="paragraph_ooxml", property_name="shd",
                                property_action="verify_source_shading"):
                _verify_decorations(_direct_shading_signature(before[index]._p.pPr),
                                    _direct_shading_signature(after[index]._p.pPr), allowed, "paragraph", index, observe)
            with _plan_location(property_group="paragraph_ooxml", property_name="unmapped",
                                property_action="verify_source_metadata"):
                _require(_paragraph_metadata(before[index]._p.pPr) == _paragraph_metadata(after[index]._p.pPr),
                         "SOURCE_LAYOUT_CHANGED")
            with _plan_location(property_group="run_ooxml", property_name="unmapped",
                                property_action="verify_source_decoration"):
                # Numbering projection has already inserted the verified prefix
                # in the verifier's private source, including its UTF-16 length.
                old = _run_extra_spans(before[index], resetting="font" in allowed)
                new = _run_extra_spans(after[index], resetting="font" in allowed)
                _require(old["metadata"] == new["metadata"], "SOURCE_LAYOUT_CHANGED")
                _verify_decorations(old["decoration"], new["decoration"], allowed, "font", index, observe)
            tabs = _empty_paragraph_tabs(before[index]._p.pPr)
            if tabs:
                with _plan_location(property_group="paragraph_ooxml", property_name="tabs",
                                    property_action="verify_empty_source_tabs"):
                    _require(_empty_paragraph_tabs(after[index]._p.pPr) == tabs, "SOURCE_LAYOUT_CHANGED")
            if before[index]._p.xpath("./w:r/w:tab"):
                with _plan_location(property_group="run_ooxml", property_name="tab",
                                    property_action="verify_authored_tabs"):
                    positions = _authored_tab_positions(before[index])
                    _require(positions is not None and _authored_tab_positions(after[index]) == positions,
                             "SOURCE_LAYOUT_CHANGED")
            if before[index]._p.xpath("./w:pPr/w:rPr"):
                mark = _paragraph_mark_values(before[index]._p.pPr, preserve_unmapped=True, verified_extensions=True)
                observed = _paragraph_mark_values(after[index]._p.pPr, preserve_unmapped=True, verified_extensions=True)
                for key in sorted(mark.keys() | observed.keys()):
                    with _plan_location(property_group="paragraph_ooxml", property_name="rPr", observed_part=key,
                                        property_action="verify_paragraph_mark"):
                        _require(mark.get(key) == observed.get(key), "SOURCE_LAYOUT_CHANGED")
            if before[index]._p.xpath("./w:r/w:rPr/w:lang"):
                with _plan_location(property_group="run_ooxml", property_name="lang", property_action="verify_proofing"):
                    _require(_proofing_spans(before[index]) == _proofing_spans(after[index]), "SOURCE_LAYOUT_CHANGED")


def _live_protected_equal(left, right, source_styles, actual_styles):
    if _preserved_equivalent(left, right, source_styles, actual_styles):
        return True

    def without_navigation(paragraph):
        # A real selection can move WPS's collapsed navigation bookmark into
        # an otherwise protected row. Compare copies, never edit the original.
        el = paragraph._p
        offset = wps_navigation_bookmark(list(el))
        if offset is None:
            return el
        ident = _val(el[offset], "id")
        story = el.getroottree().getroot()
        for name in ("bookmarkStart", "bookmarkEnd"):
            if sum(1 for node in story.iter(qn("w:" + name)) if _val(node, "id") == ident) != 1:
                return el
        if sum(1 for node in story.iter(qn("w:bookmarkStart")) if _val(node, "name") == "_GoBack") != 1:
            return el
        copy = deepcopy(el)
        del copy[offset:offset + 2]
        return copy

    before, after = without_navigation(left), without_navigation(right)
    return ((before is not left._p or after is not right._p)
            and _fingerprint(before, left.part) == _fingerprint(after, right.part))


def _preserved_equivalent(left, right, source_styles, target_styles):
    if _fingerprint(left._p, left.part) == _fingerprint(right._p, right.part):
        return True
    # The authoritative range exporter clones an untouched source style under
    # DCT-Preserved-* when the main Engine changes that style for selected
    # paragraphs. Native mode leaves the outside paragraph and original style
    # intact. Verify the clone's actual formatting chain, not only its name.
    if not right.style.style_id.startswith("DCT-Preserved-"):
        return False

    def lineage(p, styles):
        return [tuple(_fingerprint(child, p.part) for child in styles[key]
                      if child.tag in (qn("w:pPr"), qn("w:rPr")))
                for key in _style_chain(p.style.style_id, styles)]

    def without_binding(p):
        el = deepcopy(p._p)
        if el.pPr is not None and el.pPr.pStyle is not None:
            el.pPr.remove(el.pPr.pStyle)
            if not len(el.pPr) and not el.pPr.attrib:
                el.remove(el.pPr)
        return _fingerprint(el, p.part)

    return (lineage(left, source_styles) == lineage(right, target_styles)
            and without_binding(left) == without_binding(right))


_KEEP_FLAGS = {"keepNext": "KeepWithNext", "keepLines": "KeepTogether"}


def _default_pflag(document, property_tag):
    path = "/".join(qn("w:" + tag) for tag in ("docDefaults", "pPrDefault", "pPr", property_tag))
    default = document.styles._element.find(path)
    if default is None:
        return False
    _attrset(default, ("val",))
    return _flag(_val(default))


def _default_page_break(document):
    return _default_pflag(document, "pageBreakBefore")


def _template_paragraph_default(target, tag):
    # Read only the requested default. Unrelated document defaults are not
    # template setters (and may include unsupported properties).
    path = "/".join(qn("w:" + part) for part in ("docDefaults", "pPrDefault", "pPr", tag))
    nodes = target.part.document.styles._element.findall(path)
    if not nodes:
        return {"widowControl": True, "snapToGrid": False, "outlineLvl": 10}[tag]
    node = nodes[0]
    _require(len(nodes) == 1 and _simple_property(node), "PARAGRAPH_PROPERTY_UNSUPPORTED")
    _attrset(node, ("val",))
    if tag == "outlineLvl":
        level = _num(_val(node))
        _require(0 <= level <= 9, "PROPERTY_VALUE")
        return level + 1
    return not _flag(_val(node)) if tag == "snapToGrid" else _flag(_val(node))


def _direct_cleanup(source, row, direct, direct_font, fmt, spans, *, legacy_layout, decisions,
                    reset_effects, font_extras):
    """Decide independently for the paragraph and its mark-free text range."""
    if not spans:
        paragraph = font = "empty"
    elif (row["range_end"] - row["range_start"] != spans[-1]["end_utf16"] + 1
          or row["is_in_table"] or row.get("numbering_witness") or row.get("_terminal_section_break")
          or row.get("inline_picture_offsets") or source._p.xpath(
              "./*[not(self::w:pPr or self::w:r)] | ./w:r/w:tab | ./w:pPr/w:sectPr | ./w:pPr/w:numPr"
              " | ./w:r[w:rPr and not(w:t)] | ./w:r/w:rPr/*[*]")):
        paragraph = font = "protected_range"
    elif legacy_layout:
        # Writer 44 rejects a row combining direct_cleanup with verify_source_layout.
        paragraph = font = "legacy_writer"
    else:
        # The already validated end mark belongs to neither reset range.
        # The mandatory layout receipt still proves its original properties.
        paragraph = "no_direct_format"
        if direct or "paragraph" in reset_effects:
            covered = direct.keys() <= fmt.keys() and all(
                child.tag == qn("w:rPr") or ("paragraph" in reset_effects and child.tag == qn("w:shd"))
                or (_name(child.tag) in {
                    "pStyle", "ind", "jc", "spacing", "keepNext", "keepLines", "pageBreakBefore",
                } and _simple_property(child)) for child in source._p.pPr)
            # WPS ParagraphFormat.Reset can strip w14:paraId even when the
            # range excludes the paragraph mark. Keep the ordinary setters
            # and identity checks, independently of mark-free Font.Reset.
            paragraph = ("eligible" if covered and source._p.get(qn("w14:paraId")) is None
                         else "preserve_layout")
        # Language and hint are not visual font values. A whole Font.Reset
        # could remove them, so only apply the planned individual setters.
        font = "no_direct_format"
        if direct_font or "font" in reset_effects:
            if "metadata" in font_extras or (font_extras and "font" not in reset_effects):
                font = "preserve_layout"
            elif source._p.xpath("./w:r/w:rPr/w:lang | ./w:r/w:rPr/w:rFonts[@w:hint]"):
                font = "preserve_language_or_hint"
            elif all(direct_font <= span["font"].keys() for span in spans):
                font = "eligible"
            else:
                font = "preserve_layout"
    choices = {"paragraph": paragraph, "font": font}
    if decisions is not None:
        decisions.update(choices.items())
    return {kind: True for kind, reason in choices.items() if reason == "eligible"}


def _paragraph_plan(source, target, row, trace, styles, input_styles, *, default_page_break, keep_defaults=None,
                    direction_check=None, enable_direct_cleanup=False, cleanup_with_layout=True, cleanup_decisions=None,
                    source_tabs=None, style_formats=None, template_cleanup=False):
    if source_tabs is None:
        source_tabs = _simple_paragraph_tabs(source)
    with _plan_location(property_group="run_ooxml", property_name="tab", property_action="verify_authored_tabs"):
        _require(source_tabs is not None and source_tabs == _simple_paragraph_tabs(
            target, allow_breaks=bool(writable_breaks(source))), "PROTECTED_RANGE")
    for p, known_styles in ((source, input_styles), (target, styles)):
        ref = p._p.pPr.pStyle if p._p.pPr is not None else None
        _require(ref is None or _val(ref) in known_styles, "STYLE_UNRESOLVED")
    source_style, target_style = source.style, target.style
    with _plan_location(property_origin="source_paragraph", property_range_start=row["range_start"],
                        property_range_end=row["range_end"]):
        checked_direction = bool(direction_check and direction_check(source_style.style_id, target_style.style_id))
        checked_direction |= any(p._p.pPr is not None and p._p.pPr.find(qn("w:bidi")) is not None
                                 for p in (source, target))
    inherited_breaks = {}
    for sid in _style_chain(source_style.style_id, input_styles):
        ppr = input_styles[sid].find(qn("w:pPr"))
        if ppr is None:
            continue
        _require(native_numbering.inactive_numbering(ppr, style=True), "NUMBERING_UNSUPPORTED")
        for tag, prop in _LINE_BREAK_FLAGS.items():
            if (child := ppr.find(qn("w:" + tag))) is not None:
                with _plan_location(property_origin="source_style"):
                    inherited_breaks[prop] = _line_break_flag(ppr, child, tag)
    sid = target_style.style_id
    with _plan_location(property_origin="engine_style"):
        if style_formats is None:
            style_formats = {}
        if sid not in style_formats:
            style_formats[sid] = _format_font(sid, styles)
        style_fmt, style_font = style_formats[sid]
    with _plan_location(property_origin="engine_paragraph"):
        engine_direct = _paragraph_values(target._p.pPr)
        fmt = _overlay(style_fmt, engine_direct)
        _preserve_explicit_indent_zeros(fmt, target._p.pPr)
        if "attachment_text_before" in trace:
            # Engine OOXML stores the return column. WPS adds the hanging
            # offset to Text Before when deriving that column. Only the
            # default literal-note layout supplies this source-bound value.
            start = trace["attachment_text_before"]
            hanging = -fmt.get("CharacterUnitFirstLineIndent", 0)
            _require(type(start) in (int, float) and hanging > 0
                     and fmt.get("CharacterUnitLeftIndent") == start + hanging, "SOURCE_MAPPING")
            fmt["CharacterUnitLeftIndent"] = start
    with _plan_location(property_origin="source_paragraph", property_range_start=row["range_start"],
                        property_range_end=row["range_end"]):
        metadata = _paragraph_metadata(source._p.pPr)
        direct = _paragraph_values(source._p.pPr, source_direct=True, preserve_mark=True, verified_extensions=True,
                                   metadata=metadata)
        shading = _direct_shading_signature(source._p.pPr)
    with _plan_location(property_origin="source_paragraph"):
        source_layout = _observed_source_layout(source, style=source_style)
    with _plan_location(property_origin="engine_paragraph"):
        target_layout = _observed_source_layout(target, style=target_style)
        _require_layout_equivalence(source_layout, target_layout)
    # Style changes must not substitute a different effective Western wrap.
    # The official WPS WordWrap flag describes the opposite (mid-word breaks)
    # of the OOXML value. No setter is needed for a direct source flag.
    source_wrap = source_layout.get("wordWrap", SOURCE_LAYOUT_DEFAULTS["wordWrap"])
    direct_wrap = source._p.pPr is not None and source._p.pPr.find(qn("w:wordWrap")) is not None
    native_target_layout = {}
    if sid != source_style.style_id and sid in input_styles:
        with _plan_location(property_origin="source_style"):
            native_target_layout = _observed_source_layout(
                source, include_direct=False,
                style=source.part.document.styles.get_by_id(sid, WD_STYLE_TYPE.PARAGRAPH))
            if not direct_wrap and native_target_layout.get("wordWrap", SOURCE_LAYOUT_DEFAULTS["wordWrap"]) != source_wrap:
                fmt["WordWrap"] = not source_wrap
    before = direct
    old_font_keys = set()
    if sid in input_styles:
        # A scoped operation cannot mutate the original shared style. Account
        # for properties from that still-live style, not just direct spans.
        for key in _style_chain(sid, input_styles):
            with _plan_location(property_origin="source_style"):
                before = {
                    **_paragraph_values(input_styles[key].find(qn("w:pPr")), source_reference=True), **before,
                }
                old_font_keys.update(_source_font_keys(input_styles[key].find(qn("w:rPr"))))
    # The optional Engine pass emits direct flags only in its selected scope.
    # Otherwise keep actual source values across style rebinding. Never invent
    # a default or change another paragraph when no flag existed.
    for key in _LINE_BREAK_FLAGS.values():
        if key not in engine_direct:
            if key in direct:
                fmt[key] = direct[key]
            elif key in inherited_breaks:
                fmt[key] = inherited_breaks[key]
            elif key in before:
                fmt.setdefault(key, before[key])
    # An explicit source page break can survive rebinding to the same style.
    # When the Engine output omits the property, use the resolved document
    # default; do not keep a break the rendered paragraph no longer contains.
    if "PageBreakBefore" in before and "PageBreakBefore" not in fmt:
        fmt["PageBreakBefore"] = default_page_break
    for key, value in (keep_defaults or {}).items():
        if key in before and key not in fmt:
            fmt[key] = value
    if template_cleanup:
        # Outline level 10 is native body text, not zero (which is not a
        # body-text level). An explicit Engine heading always wins.
        for tag, key in (("widowControl", "WidowControl"), ("snapToGrid", "DisableLineHeightGrid"),
                         ("outlineLvl", "OutlineLevel")):
            if key in before and key not in fmt:
                fmt[key] = _template_paragraph_default(target, tag)
    # If direct formatting would remain on the existing Paragraph object, an
    # absent target property is not evidence that it should be left untouched.
    for key in sorted(before.keys() - fmt.keys()):
        if not any(key in pair and not fmt.keys().isdisjoint(pair) for pair in _ALTERNATES):
            raise NativeFormatPlanError("WPS_NATIVE_PLAN_PARAGRAPH_RESET_UNSUPPORTED", {
                "property_name": key, "property_action": "reset_omitted",
                "property_group": "source_paragraph" if key in direct else "source_style",
            })
    # Model source run intervals separately: Engine may merge/split runs; don't
    # let an old italic/underline persist on part of the resulting host Range.
    verify_layout = bool(checked_direction or metadata or source_layout or target_layout or native_target_layout or source_tabs
                         or source._p.xpath("./w:pPr/w:rPr | ./w:pPr/w:shd | ./w:pPr/w:tabs | ./w:r/w:rPr/w:lang"))
    source_offset = 0
    direct_font, font_extras = set(), set()
    for run in source.runs:
        text = run.text
        if text:
            with _plan_location(property_origin="source_run", run_start_utf16=source_offset):
                direct_font.update(_source_font_keys(run._r.rPr, direct_run=True, extra_kinds=font_extras))
            source_offset += utf16_length(text)
    old_font_keys.update(direct_font)
    spans, offset = [], 0
    for run in target.runs:
        text = run.text
        length = utf16_length(text)
        if not length:
            continue
        with _plan_location(property_origin="engine_run", run_start_utf16=offset):
            font = dict(style_font, **_font_values(run._r.rPr))
        for key in old_font_keys - font.keys():
            _require(key in _FONT_DEFAULTS, "FONT_RESET_UNSUPPORTED")
            font[key] = _FONT_DEFAULTS[key]
        spans.append({"start_utf16": offset, "end_utf16": offset + length,
                      "text_sha256": _digest(text), "font": font})
        offset += length
    _require(offset == trace["source_length_utf16"], "SOURCE_MAPPING")
    verify_layout |= bool(font_extras)
    effects = set()
    if shading:
        effects.add("paragraph")
    if "decoration" in font_extras:
        effects.add("font")
    cleanup = (_direct_cleanup(source, row, direct, direct_font, fmt, spans,
                               legacy_layout=verify_layout and not cleanup_with_layout, decisions=cleanup_decisions,
                               reset_effects=effects if template_cleanup else set(), font_extras=font_extras)
               if enable_direct_cleanup else {})
    decoration_cleanup = {kind: True for kind in cleanup if kind in effects and template_cleanup}
    if template_cleanup and cleanup_decisions is not None:
        if checked_direction:
            cleanup_decisions["paragraph", "direction_verified"] += 1
        if source._p.xpath("./w:pPr/w:rPr"):
            cleanup_decisions["mark", "metadata_preserved"] += 1
        if metadata:
            cleanup_decisions["paragraph", "metadata_preserved"] += 1
        if "metadata" in font_extras:
            cleanup_decisions["font", "metadata_preserved"] += 1
        for kind in effects:
            cleanup_decisions[kind, "decoration_reset" if kind in decoration_cleanup else "decoration_preserved"] += 1
    return {"source_index": trace["source_index"], "output_index": trace["output_index"],
            "host_paragraph_index": row["host_paragraph_index"],
            "range_start": row["range_start"], "range_end": row["range_end"],
            "text_length_utf16": offset, "text_sha256": trace["source_sha256"],
            "style_id": sid, "style_name": _val(styles[sid].find(qn("w:name"))),
            "format": fmt, "runs": spans,
            **({"direct_cleanup": cleanup} if cleanup else {}),
            **({"decoration_cleanup": decoration_cleanup} if decoration_cleanup else {}),
            **({"verify_source_layout": True} if verify_layout else {}),
            **({"terminal_section_break": True} if row.get("_terminal_section_break") else {})}


def verify_retained_rows(source, actual, indexes, blanks=(), *, action="verify_inline_anchor"):
    """The omitted paragraph and its original style ancestry must both survive."""
    from .native_blank_cleanup import remap_title_blank_source_indexes

    old, new = source.paragraphs, actual.paragraphs
    _require(len(old) - len(blanks) == len(new), "SOURCE_MAPPING")
    before, after = _style_map(source), _style_map(actual)
    for i in indexes:
        j, = remap_title_blank_source_indexes((i,), blanks)
        with _plan_location(source_index=i, output_index=j, property_action=action):
            with _plan_location(property_group="paragraph", failure_reason="retained_paragraph_changed"):
                _require(_fingerprint(old[i]._p, source.part) == _fingerprint(new[j]._p, actual.part),
                         "PROTECTED_RANGE")
            for sid in _style_chain(old[i].style.style_id, before):
                with _plan_location(property_group="style", failure_reason="retained_style_ancestry_changed"):
                    _require(sid in after and _fingerprint(before[sid], source.part) ==
                             _fingerprint(after[sid], actual.part), "PROTECTED_RANGE")


class _VerifiedNumberingPrefixes(dict):
    def __init__(self, prefixes, compaction):
        super().__init__(prefixes)
        self.compaction_count = compaction.removed_count
        self._relations = (compaction.source_relation, compaction.actual_relation)

    def owns_relation(self, relation):
        return any(relation is item for item in self._relations)


def verify_numbering_receipt(source, actual, receipt, blanks=()):
    """Use the transaction's frozen list witness, never a receipt from the writer."""
    if not receipt:
        return {}
    def definitions(doc):
        rels = [rel for rel in doc.part.rels.values() if rel.reltype == RT.NUMBERING]
        with _plan_location(property_origin="original_numbering", property_group="numbering",
                            property_action="verify_numbering_relationship"):
            _require(all(not rel.is_external for rel in rels), "PROTECTED_PART_CHANGED")
        return [_part_signature(rel.target_part) for rel in rels]

    # Record which originally referenced concrete definitions can be pruned
    # before project_numbering_receipt mutates the verifier's source XML.
    compaction = None
    if definitions(source) != definitions(actual):
        with _plan_location(property_origin="original_numbering", property_group="numbering",
                            property_action="verify_definition_compaction", group_count=len(receipt["groups"])):
            _require(bool(receipt["groups"]), "PROTECTED_PART_CHANGED")
            try:
                compaction = native_numbering.verify_definition_compaction(source, actual, receipt, _fingerprint)
            except native_numbering.NumberingCompactionError as exc:
                with _plan_location(failure_reason=str(exc)):
                    _require(False, "PROTECTED_PART_CHANGED")
    try:
        prefixes = native_numbering.project_numbering_receipt(source, actual, receipt, blanks)
    except native_numbering.NumberingReceiptError as exc:
        raise NativeFormatPlanError("WPS_NATIVE_PRESERVATION_MISMATCH", exc.evidence) from exc
    except (ValueError, IndexError) as exc:
        raise NativeFormatPlanError("WPS_NATIVE_PRESERVATION_MISMATCH") from exc
    verify_retained_rows(source, actual, receipt["held"], blanks, action="verify_held_numbering")
    return _VerifiedNumberingPrefixes(prefixes, compaction) if compaction is not None else prefixes


def build_native_format_plan(
    source_path: str | Path, rendered_path: str | Path, export_stats: dict[str, Any], *,
    host_snapshot: dict, document_identity: str, host_generation: int, document_revision: str,
    selected_host_paragraph_indexes: list[int] | None = None,
    enable_verified_page_boxes: bool = False, enable_native_grid: bool = False,
    table_format: dict | None = None, chinese_line_break: dict | None = None,
    preservation_log: list | None = None, enable_direct_cleanup: bool = False,
    cleanup_with_layout: bool = True, cleanup_decisions: Counter | None = None, template_cleanup: bool = False,
    soft_break_format: bool = False, normal_language_provenance=None,
):
    """Return a complete v1 plan, or a text/path-free stable error before writes."""
    _require(isinstance(host_snapshot, dict) and isinstance(document_identity, str) and
             bool(document_identity) and host_snapshot.get("document_identity") == document_identity
             and isinstance(document_revision, str) and bool(document_revision)
             and type(host_generation) is int and host_generation >= 0, "IDENTITY_INVALID")
    _require(host_snapshot.get("offset_encoding") == "utf16_code_unit"
             and host_snapshot.get("text_contract_version") == "host-text-v1",
             "HOST_CONTRACT_UNSUPPORTED")
    provenance = export_stats.get(TRACE_KEY) if isinstance(export_stats, dict) else None
    _require(isinstance(provenance, list), "PROVENANCE_REQUIRED")
    _require(not export_stats.get("removed_external_relationships") and not export_stats.get("fallback_count"),
             "EXPORT_DEGRADED")
    def verified_document(path, key):
        # Hash and parse the same immutable bytes. The capture may not be
        # reused with another input/output package having merely equal text.
        data = Path(path).read_bytes()
        _require(sha256(data).hexdigest() == export_stats.get(key), "PACKAGE_MISMATCH")
        return Document(BytesIO(data))
    try:
        src = verified_document(source_path, SOURCE_PACKAGE_DIGEST)
        out = verified_document(rendered_path, RENDERED_PACKAGE_DIGEST)
    except NativeFormatPlanError:
        raise
    except Exception as exc:
        raise NativeFormatPlanError("WPS_NATIVE_PLAN_PACKAGE_INVALID") from exc
    scoped = selected_host_paragraph_indexes is not None
    if scoped:
        _require(isinstance(selected_host_paragraph_indexes, list) and selected_host_paragraph_indexes
                 and all(type(i) is int and i >= 0 for i in selected_host_paragraph_indexes)
                 and len(set(selected_host_paragraph_indexes)) == len(selected_host_paragraph_indexes), "SCOPE_INVALID")
    target_styles, input_styles = _style_map(out), _style_map(src)
    tables, protected_tables, preservation = [], [], []
    retained, leading_empty = set(), set()

    def bind_rows():
        return _host_rows(host_snapshot, src, retained=None if scoped else retained, leading_empty=leading_empty)

    rows = None
    table_line_break = ((chinese_line_break or {}).get("enabled") is True
                        and chinese_line_break.get("scope", {}).get("tables") is True)
    if not scoped and ((table_format or {}).get("enabled") is True or table_line_break):
        rows = bind_rows()
        try:
            tables = build_table_plan(src, out, host_snapshot, table_format, table_line_break=table_line_break,
                                      protected=protected_tables)
        except TableFormatError as exc:
            raise NativeFormatPlanError(exc.code, exc.evidence) from exc
    # Project even the planned table deltas we cannot safely bind. This
    # proves the entire remaining skeleton and text before omitting setters.
    _body_topology(src, out, input_styles, target_styles, tables=[*tables, *protected_tables],
                   preservation=preservation)
    for record in protected_tables:
        preservation.append({"property_origin": "native_table", "table_index": record["table_index"],
                             "expected_part": "table", "property_action": "preserve_complex_table"})
    source, rendered = src.paragraphs, out.paragraphs
    if rows is None:
        rows = bind_rows()
    selected = set(selected_host_paragraph_indexes or ())
    _require(selected <= {r["host_paragraph_index"] for r in rows}, "SCOPE_INVALID")
    with _plan_location(property_origin="engine_provenance", paragraph_count=len(source),
                        expected_count=len(rendered), observed_count=len(provenance)):
        _require(len(source) == len(rendered) == len(provenance) and source, "SOURCE_MAPPING")
    live_lists = native_numbering.prepare(src, rows, selected_host_indexes=selected if scoped else None)
    held = set(live_lists.held_source_indexes)
    groups, conversions = [], {}
    for group in live_lists.groups:
        split = {e.source_index: native_numbering.split_rendered_prefix(
            source[e.source_index], rendered[e.source_index], e
        ) for e in group}
        if any(not value or not isinstance(provenance[i], dict) or provenance[i].get("preserved")
               for i, value in split.items()):
            held.update(split)
            continue
        entries = [asdict(e) for e in group]
        groups.append(entries)
        for entry in entries:
            i = entry["source_index"]
            conversions[i] = (entry, *split[i])
    # A held paragraph also owns its inherited formatting. Avoid changing its
    # style and the page grid derived from Normal through a shared definition.
    frozen_styles = {sid for i in held | retained | leading_empty
                     for sid in _style_chain(source[i].style.style_id, input_styles)}
    if not scoped:
        protected_roots = [src.tables[item["table_index"]]._tbl for item in protected_tables]
        if export_stats.get("native_sections_preserved") or retained:
            story_refs = {qn("w:headerReference"): RT.HEADER, qn("w:footerReference"): RT.FOOTER}
            for section in src.sections:
                for node in section._sectPr:
                    if node.tag in story_refs:
                        rel = src.part.rels.get(node.get(qn("r:id")))
                        if rel and not rel.is_external and rel.reltype == story_refs[node.tag]:
                            element = getattr(rel.target_part, "element", None)
                            if element is not None:
                                protected_roots.append(element)
        for root in protected_roots:
            for style_id in protected_style_roots(root, src):
                if style_id in input_styles:
                    frozen_styles.update(_style_chain(style_id, input_styles))

    def shared_binding_is_frozen(style_id):
        if style_id in frozen_styles:
            return True
        if not frozen_styles:
            return False
        # The native writer resolves the logical ID to the existing shared
        # style; a WPS numeric serialization of that style is the same owner.
        name = _val(target_styles[style_id].find(qn("w:name")))
        source_id, _ = _source_style_binding(style_id, name, input_styles)
        return source_id in frozen_styles

    verified_story_scope = export_stats.get("native_preserved_story_distances") is True
    if verified_story_scope:
        _require(not scoped and export_stats.get("native_sections_preserved") is True, "OUTSIDE_SCOPE")
    if retained or verified_story_scope:
        # The scratch export may have generated a different footer. Never
        # validate representability of setters we won't send. Keep structural
        # boundaries exact and compare all source sections on live readback.
        def section_boundaries(paragraphs):
            return [i for i, p in enumerate(paragraphs) if p._p.pPr is not None and p._p.pPr.sectPr is not None]

        _require(len(src.sections) == len(out.sections)
                 and section_boundaries(source) == section_boundaries(rendered), "SECTION_TOPOLOGY")
        sections = _preserved_story_operations(src, out) if verified_story_scope else []
        page_boxes, keep_existing_page_numbers = None, False
    else:
        page_boxes = _native_page_boxes(src, out) if enable_verified_page_boxes and not scoped else None
        keep_existing_page_numbers = not scoped and not page_boxes and _existing_page_numbers_equivalent(src, out)
        sections = _section_operations(
            src, out, scoped, new_page_boxes=bool(page_boxes), enable_native_grid=enable_native_grid,
            keep_existing_page_numbers=keep_existing_page_numbers,
        )
    if not scoped and not retained:
        # Global settings (especially compatibility and page-field updates) are
        # not native section geometry. Do not pretend they were applied.
        has_native_grid = any(section.get("text_grid") for section in sections)
        if page_boxes or keep_existing_page_numbers or has_native_grid:
            keep_existing_page_numbers = keep_existing_page_numbers or bool(page_boxes and "replaces" in page_boxes[0])
            before = _page_settings_signature(src, keep_existing=keep_existing_page_numbers, native_grid=has_native_grid)
            after = _page_settings_signature(out, keep_existing=keep_existing_page_numbers, native_grid=has_native_grid)
            preserved = before == after or ((page_boxes or has_native_grid) and _legacy_template_only(
                src, before, after, keep_existing=keep_existing_page_numbers,
                wps_page_field=bool(page_boxes and page_boxes[0].get("wps_number_in_dash")
                                    or keep_existing_page_numbers and read_owned_page_boxes(src)),
            ))
        else:
            preserved = (_fingerprint(src.settings._element, src.part._settings_part)
                         == _fingerprint(out.settings._element, out.part._settings_part))
        if not preserved:
            before = _settings_for_native_verification(src, page_boxes=False)
            after = _settings_for_native_verification(out, page_boxes=False)
            with _plan_location(property_origin="engine_reference", property_action="compare_source_settings",
                                **_document_settings_delta(*before, *after)):
                _require(False, "DOCUMENT_SETTINGS_UNSUPPORTED")
    default_page_break = _default_page_break(out)
    keep_defaults = {prop: _default_pflag(out, tag) for tag, prop in _KEEP_FLAGS.items()}
    source_direction = _direction_checker(src, input_styles)
    target_direction = _direction_checker(out, target_styles)

    @lru_cache(maxsize=None)
    def check_direction(original_id, target_id):
        found = False
        if source_direction:
            found |= source_direction(original_id)
            # The live target may have a numeric WPS alias, or be newly
            # created on a base style that still exists in the source.
            for key in _style_chain(target_id, target_styles):
                name = _val(target_styles[key].find(qn("w:name")))
                bound_id, bound = _source_style_binding(key, name, input_styles)
                if bound is not None:
                    found |= source_direction(bound_id)
        if target_direction:
            found |= target_direction(target_id)
        return found

    # In a legacy selection WPS has no contextual-spacing getter. Only an
    # unchanged built-in Normal may reuse the live OFF readback contract.
    default_style = src.styles.default(WD_STYLE_TYPE.PARAGRAPH) if scoped and _legacy_wps_mode(src) else None
    normal_id = (default_style.style_id if default_style is not None and default_style.builtin
                 and default_style.name == "Normal" else None)
    paragraphs, used_styles, short_title_indexes = [], {}, set()
    # Only the immutable Engine style definitions are shared. _overlay and
    # each run's font dict copy them before adding direct properties.
    style_formats = {}
    story_targets = {src.sections[e["section_index"]]._sectPr: e["format"] for e in sections} if verified_story_scope else {}
    for i, (left, right, host, trace) in enumerate(zip(source, rendered, rows, provenance)):
        text = left.text
        with _plan_location(property_origin="engine_provenance", source_index=i, output_index=i,
                            host_paragraph_index=host["host_paragraph_index"],
                            property_action="bind_engine_source",
                            reference_matches=isinstance(trace, dict) and trace.get("source_index") == i):
            _require(isinstance(trace, dict) and type(trace.get("source_index")) is int and
                     type(trace.get("output_index")) is int and trace["source_index"] == trace["output_index"] == i
                     and trace.get("source_length_utf16") == utf16_length(text)
                     and trace.get("source_sha256") == _digest(text) and
                     (trace.get("start_utf16"), trace.get("end_utf16")) == (0, utf16_length(text)),
                     "SOURCE_MAPPING")
        if i in leading_empty:
            # Do not consume any Engine setters on the unaddressable blank.
            # Its XML and inherited styles are checked against the live result.
            _require(not text and not right.text and i not in held and i not in conversions
                     and not trace.get("protected_attachment_page_break"), "PROTECTED_RANGE")
            preservation.append({"property_origin": "host_snapshot", "source_index": i,
                                 "host_paragraph_index": host["host_paragraph_index"],
                                 "expected_part": "paragraph", "property_action": "preserve_leading_empty"})
            continue
        if i in retained:
            if story_targets and left._p.pPr is not None and left._p.pPr.sectPr in story_targets:
                # A bound section can end inside a protected anchor paragraph. Keep
                # every paragraph/object/style byte, substituting only section-owned offsets.
                from docx.text.paragraph import Paragraph
                el = deepcopy(left._p)
                _project_story_fields(el.pPr.sectPr, story_targets[left._p.pPr.sectPr])
                left = Paragraph(el, left._parent)
            with _plan_location(property_origin="engine_provenance", source_index=i, output_index=i,
                                host_paragraph_index=host["host_paragraph_index"], property_action="verify_inline_anchor"):
                _require(i not in held and i not in conversions and trace.get("preserved") is True
                         and not trace.get("protected_attachment_page_break") and text == right.text
                         and _preserved_equivalent(left, right, input_styles, target_styles), "PROTECTED_RANGE")
            preservation.append({"property_origin": "host_snapshot", "source_index": i,
                                 "host_paragraph_index": host["host_paragraph_index"],
                                 "expected_part": "inline_mark", "property_action": "preserve_inline_anchor"})
            continue
        if i in held:
            # No setters or text from this Engine row are consumed. Live
            # paragraph, inherited styles and numbering definitions must match.
            preservation.append({"property_origin": "engine_provenance", "source_index": i,
                                 "host_paragraph_index": host["host_paragraph_index"],
                                 "expected_part": "paragraph", "property_action": "preserve_native_list"})
            continue
        if i in conversions:
            entry, right, prefix_runs = conversions[i]
            left = native_numbering.without_numbering(left)
        with _plan_location(property_origin="engine_provenance", source_index=i, output_index=i,
                            host_paragraph_index=host["host_paragraph_index"], property_action="preserve_body_text"):
            _require(text == right.text, "TEXT_CHANGE_UNSUPPORTED")
        active = not scoped or host["host_paragraph_index"] in selected
        control_text = active and not trace.get("preserved") and bool(writable_breaks(left))
        source_tabs = (_simple_paragraph_tabs(left, allow_breaks=control_text)
                       if active and not trace.get("preserved") else None)
        if source_tabs is None:
            with _plan_location(property_origin="engine_provenance", source_index=i, output_index=i,
                                host_paragraph_index=host["host_paragraph_index"],
                                property_action="verify_protected_paragraph",
                                expected_part=_protected_kind(left), observed_part=_protected_kind(right)):
                if not _preserved_equivalent(left, right, input_styles, target_styles):
                    def direct_shape(paragraph):
                        props = paragraph._p.pPr
                        return [_fingerprint(node, paragraph.part) for node in props
                                if node.tag != qn("w:pStyle")] if props is not None else []

                    original, rendered_props = direct_shape(left), direct_shape(right)
                    if original != rendered_props:
                        index = next((i for i, (x, y) in enumerate(zip(original, rendered_props)) if x != y),
                                     min(len(original), len(rendered_props)))
                        known = {qn("w:" + name): name for name in ("spacing", "ind", "jc", "rPr", "numPr", "sectPr")}
                        node = rendered_props[index] if index < len(rendered_props) else original[index]
                        details = {"failure_reason": "protected_paragraph_properties_changed",
                                   "block_index": index, "property_name": known.get(node[0], "other"),
                                   "expected_count": len(original), "observed_count": len(rendered_props)}
                    else:
                        details = {"failure_reason": "protected_runs_or_style_changed"}
                    with _plan_location(**details):
                        _require(False, "PROTECTED_RANGE" if active else "OUTSIDE_SCOPE")
            if active and left._p.xpath(".//w:drawing | .//w:pict | .//w:object"):
                preservation.append({"property_origin": "engine_provenance", "source_index": i,
                                     "host_paragraph_index": host["host_paragraph_index"],
                                     "expected_part": "drawing", "property_action": "preserve_drawing"})
            elif active and left._p.xpath("./w:r/w:br[@w:type='page' or @w:type='column']"):
                preservation.append({"property_origin": "engine_provenance", "source_index": i,
                                     "host_paragraph_index": host["host_paragraph_index"],
                                     "expected_part": "page_break", "property_action": "preserve_manual_break"})
            elif active and left._p.xpath("./w:r/w:br | ./w:r/w:cr"):
                preservation.append({"property_origin": "engine_provenance", "source_index": i,
                                     "host_paragraph_index": host["host_paragraph_index"],
                                     "expected_part": "line_break", "property_action": "preserve_manual_break"})
            elif _bookmark_positions(left):
                preservation.append({"property_origin": "engine_provenance", "source_index": i,
                                     "host_paragraph_index": host["host_paragraph_index"],
                                     "expected_part": "bookmark", "property_action": "preserve_bookmark_paragraph"})
            elif active and trace.get("preserved") is True and left._p.xpath("./w:hyperlink"):
                preservation.append({"property_origin": "engine_provenance", "source_index": i,
                                     "host_paragraph_index": host["host_paragraph_index"],
                                     "expected_part": "hyperlink", "property_action": "preserve_hyperlink"})
            if not scoped and trace.get("protected_attachment_page_break") is True:
                drawings = left._p.xpath(".//wp:inline")
                _require(trace.get("preserved") is True and len(drawings) == 1, "PROTECTED_RANGE")
                # The existing true flag is a readback constraint, not a
                # second break. The writer skips every value already equal.
                raw_text = host["raw_text"]
                paragraphs.append({
                    "source_index": i, "output_index": i,
                    "host_paragraph_index": host["host_paragraph_index"],
                    "range_start": host["range_start"], "range_end": host["range_end"],
                    "text_length_utf16": utf16_length(raw_text), "text_sha256": _digest(raw_text),
                    "format": {"PageBreakBefore": True}, "runs": [],
                    "protected_attachment_page_break": True,
                })
            continue
        with _plan_location(property_origin="paragraph_plan", host_paragraph_index=host["host_paragraph_index"],
                            source_index=i, output_index=i):
            plan = _paragraph_plan(left, right, host, trace, target_styles, input_styles,
                                   default_page_break=default_page_break, keep_defaults=keep_defaults,
                                   direction_check=check_direction,
                                   enable_direct_cleanup=enable_direct_cleanup and i not in conversions and not control_text,
                                   template_cleanup=(template_cleanup and enable_direct_cleanup
                                                     and cleanup_with_layout and i not in conversions),
                                   cleanup_with_layout=cleanup_with_layout, cleanup_decisions=cleanup_decisions,
                                   source_tabs=source_tabs, style_formats=style_formats)
            if control_text:
                _bind_break_runs(plan, left, right, host, soft_break_format=soft_break_format)
                preservation.append({"source_index": i, "host_paragraph_index": host["host_paragraph_index"],
                                     "property_origin": "engine_provenance", "property_action": "verify_break_positions",
                                     "expected_part": "page_break" if "\f" in host["raw_text"] else "line_break"})
        if i in conversions:
            # Original spans remain valid through preflight. Rebind these
            # exact Engine prefix runs only after the native list disappears.
            _, style_font = style_formats[plan["style_id"]]
            entry["prefix_runs"] = [
                {"length": utf16_length(part), "text_sha256": _digest(part),
                 "font": dict(style_font, **_font_values(props))}
                for part, props in prefix_runs
            ]
            entry["projected_sha256"] = _digest(entry["label"] + entry["separator"] + text)
        # A proven effective target from the unchanged or newly bound style
        # needs no unsupported direct setter. Verify it in the live snapshot.
        spacing_key = "NoSpaceBetweenParagraphsOfSameStyle"
        can_verify_spacing = not scoped or (
            normal_id is not None and plan["style_id"] == "Normal" and left.style.style_id == normal_id)
        if can_verify_spacing and plan["format"].get(spacing_key) is False and _contextual_spacing_is_off(right):
            if (_contextual_spacing_effectively_off(left, src, input_styles) or
                    (not scoped and _whole_style_rebinding_disables_contextual_spacing(
                        left, right, src, out, input_styles, target_styles))):
                del plan["format"][spacing_key]
                plan["verify_contextual_spacing_off"] = True
            elif page_boxes and _ends_body_after_table(left):
                del plan["format"][spacing_key]
        if scoped and plan["style_id"] not in _BUILTIN_PARAGRAPH_STYLES:
            definition = _style_record(plan["style_id"], target_styles, input_styles)
            if not definition["source_exists"] or definition["source_name"] != definition["name"]:
                raise NativeFormatPlanError("WPS_NATIVE_PLAN_SCOPED_STYLE_UNAVAILABLE", {
                    "host_paragraph_index": host["host_paragraph_index"], "source_index": i, "output_index": i,
                    "property_group": "style", "property_name": "Style", "property_origin": "scoped_paragraph",
                    "property_action": "source_style_mismatch" if definition["source_exists"] else "missing_source_style",
                })
        paragraphs.append(plan)
        used_styles[plan["style_id"]] = None
        if trace.get("body_short_title") is True:
            short_title_indexes.add(i)
    if not scoped:
        # Native WPS quick styles are part of the actual wps_builtin export;
        # use the final five definitions rather than derive them from a profile.
        for sid in _BUILTIN_PARAGRAPH_STYLES:
            _require(sid in target_styles, "STYLE_UNRESOLVED")
            used_styles[sid] = None
    if retained or leading_empty:
        _require(any(not p.get("protected_attachment_page_break") for p in paragraphs), "NO_REPRESENTABLE_OPERATIONS")
    if export_stats.get("native_sections_preserved"):
        _require(not scoped and (not sections or verified_story_scope) and not page_boxes
                 and paragraphs, "SECTION_STRUCTURE_UNSUPPORTED")
    preserve_layout = bool(export_stats.get("native_sections_preserved") or retained)
    if not scoped and shared_binding_is_frozen("Normal") and any(s.get("text_grid") for s in sections):
        # Grid recalculation depends on Normal. Independently authorized modern
        # page boxes use margin-relative anchors; their page-only verifier requires
        # the original geometry and grid to remain identical. Legacy WPS VML
        # serialization without a grid write is not yet independently verified.
        sections = []
        if page_boxes and not preserve_layout and not _legacy_wps_mode(src):
            preservation.append({"property_origin": "native_section", "property_action": "preserve_page_geometry"})
        else:
            page_boxes, preserve_layout = None, True
    _require(paragraphs or sections or page_boxes or tables, "NO_REPRESENTABLE_OPERATIONS")
    title_blanks = plan_title_adjacent_blanks(
        src, rows, title2_indexes=short_title_indexes,
        selected_host_indexes=selected if scoped else None, protected_indexes=held | retained | leading_empty | set(conversions),
    )
    if preservation_log is not None:
        preservation_log.extend(preservation)
    normal_language = None
    if normal_language_provenance:
        from .native_default_language import decision
        state, normal_language = decision(normal_language_provenance["config"], src,
            normal_language_provenance["saved"], normal_language_provenance["filename"],
            normal_language_provenance["digest"], scoped)
        if preservation_log is not None:
            preservation_log.append({"property_origin":"east_asia_default","property_action":state})
    return {
        **({"normal_language": normal_language} if normal_language else {}),
        "kind": "wps_native_format_plan", "schema_version": 1,
        "scope_mode": "selected" if scoped else "whole",
        "document_identity": document_identity, "host_generation": host_generation,
        "document_revision": document_revision, "paragraphs": paragraphs, "sections": sections,
        # Local scopes must never change a shared style. The range plan above
        # includes resolved Engine paragraph and character values only locally.
        "styles": [] if scoped else [
            _style_record(sid, target_styles, input_styles, keep_defaults=keep_defaults) for sid in used_styles
            if not shared_binding_is_frozen(sid)
        ],
        **({"preserve_section_layout": True} if preserve_layout else {}),
        **({"numbering": {"groups": groups, "held": sorted(held)}} if groups or held else {}),
        **({"preserve_body_objects": True} if preservation else {}),
        **({"page_boxes": page_boxes} if page_boxes else {}),
        **({"tables": tables} if tables else {}),
        **({"title_blank_deletions": [asdict(marker) for marker in title_blanks]} if title_blanks else {}),
    }
