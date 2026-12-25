"""Independent literal and gated preserved evidence for actual WPS output.

This module never accepts a compiler result as evidence, guesses defaults,
or eliminates unknown fields. The live route binds its input to the
fresh actual owned snapshot, host build/options, and complete native plan.
"""
from __future__ import annotations

from bisect import bisect_right
import re

from lxml import etree as E

from .native_font_packets import (
    MAX_PACKET_ROWS, MAX_PACKET_SPANS, SIMPLE, W, XML, PacketUnsupported, body,
    canonical_id, one, paragraph_ids, parse, part_xml, require, sha_text,
    q, supported, value_matches, w,
)

SLOT = {"NameFarEast": "eastAsia", "NameAscii": "ascii", "NameOther": "hAnsi"}
KEYS = {**dict.fromkeys(SLOT, "rFonts"), "Bold": "b", "Size": "sz", "Color": "color", "Spacing": "spacing"}
AMBIGUOUS = {w(key) for key in ("rStyle", "rtl", "cs", "oMath", "lang", "rPrChange")}
UNKNOWN = object()


def _style_context(root):
    styles = part_xml(root, "/word/styles.xml", "styles", required=False)
    return styles is not None and not any(
        node.tag in {w("rtl"), w("cs"), w("bidi")}
        or (node.tag == w("rFonts") and node.get(w("hint")) == "cs")
        for node in styles.iter()
    )


def _plain(props):
    return props is not None and not any(
        not isinstance(node.tag, str) or E.QName(node).namespace != W or node.tag in AMBIGUOUS
        or (node.tag == w("rFonts") and node.get(w("hint")) == "cs")
        for node in props
    )


def _value(props, key, options):
    if not _plain(props) or key not in KEYS:
        return UNKNOWN
    if key == "Size" and (one(props, "szCs") is not None or one(props, "vertAlign") is not None):
        return UNKNOWN
    if key == "Bold" and one(props, "bCs") is not None:
        return UNKNOWN
    node = one(props, KEYS[key])
    if node is None or len(node) or (node.text or "").strip():
        return UNKNOWN
    if key in SLOT:
        if not options or any(attr not in {w(x) for x in ("ascii", "hAnsi", "eastAsia", "cs", "hint")}
                              for attr in node.attrib):
            return UNKNOWN
        value = node.get(w(SLOT[key]))
        if (isinstance(value, str) and 0 < len(value) <= 128 and value.strip() == value
                and not re.search(r"[\x00-\x1f\x7f-\x9f\u200b-\u200f\u2028-\u202e\u2060-\u206f\ufeff]", value)):
            return value
        return UNKNOWN
    if any(attr != w("val") for attr in node.attrib):
        return UNKNOWN
    value = node.get(w("val"))
    if key == "Bold":
        if value in (None, "1", "on", "true"):
            return True
        if value in ("0", "off", "false"):
            return False
    elif key == "Size" and isinstance(value, str) and re.fullmatch("[1-9][0-9]{0,4}", value):
        return int(value) / 2
    elif key == "Color" and isinstance(value, str) and re.fullmatch("[0-9a-fA-F]{6}", value):
        return int(value[4:] + value[2:4] + value[:2], 16)
    elif key == "Spacing" and isinstance(value, str) and re.fullmatch("-?[0-9]{1,6}", value):
        return int(value) / 20
    return UNKNOWN


def _spans(para, text):
    supported(all(node.tag in (w("pPr"), w("r")) for node in para))
    pp = one(para, "pPr")
    supported(pp is None or not any(node.tag in (w("sectPr"), w("numPr"), w("bidi"), w("pPrChange"))
                                    for node in pp))
    spans, actual, position = [], [], 0
    for run in para.findall(w("r")):
        supported(all(node.tag in (w("rPr"), w("t")) for node in run))
        rpr, node = one(run, "rPr"), one(run, "t")
        supported(node is not None and not len(node) and all(
            key == q(XML, "space") and value == "preserve" for key, value in node.attrib.items()))
        chars = node.text or ""
        if chars:
            supported(SIMPLE.fullmatch(chars))
            spans.append((position, position + len(chars), rpr))
            position += len(chars)
            actual.append(chars)
    supported("".join(actual) == text)
    return spans


def _expected(row, key, start, end, run_ends):
    result = UNKNOWN
    first = bisect_right(run_ends,start)
    for i in range(first,len(row.runs)):
        a,b,target = row.runs[i]
        if a >= end:
            break
        if key not in target:
            return UNKNOWN
        value = target[key]
        if result is not UNKNOWN and not value_matches(key, result, value):
            return UNKNOWN
        result = value
    return result


def _preserved(row_changes, key, start, end):
    # Compound setters can change sibling fields. New effective evidence
    # requires that the entire coupled family was untouched on this range.
    names = ("NameAscii", "NameOther", "NameFarEast", "NameBi")
    families = {"Size": ("Size", "SizeBi", "Superscript", "Subscript"),
                "Bold": ("Bold", "BoldBi"), "Color": ("Color",),
                **dict.fromkeys(SLOT, names)}
    if row_changes is None or key not in families:
        return False
    for field in families[key]:
        intervals = row_changes.get(field, ())
        i = bisect_right(intervals, (start, float("inf"))) - 1
        if i >= 0 and intervals[i][1] > start:
            return False
        if i + 1 < len(intervals) and intervals[i + 1][0] < end:
            return False
    return True


def verify_packet_literals(actual_xml, rows, authority, *, literal_font_options=False,
                           effective_build=None, packet_changes=None):
    """Return only IDs independently proven equal to the authorized target.

    Each row request uses source_index, host_paragraph_index, para_id, text and
    checks=[{id, key, start, end, expected}]. No expected values supplied by the caller are
    trusted. Missing result IDs *require* the original native verifier.
    """
    require(type(literal_font_options) is bool and isinstance(rows, list) and len(rows) <= MAX_PACKET_ROWS)
    root = parse(actual_xml)
    main = body(root)
    paragraphs = main.findall(w("p"))
    ids = paragraph_ids(main)
    valid_context = _style_context(root)
    effective = None
    if valid_context and packet_changes is not None:
        from .native_packet_effective import EFFECTIVE_BUILD, EffectiveContext
        if effective_build == EFFECTIVE_BUILD:
            try:
                effective = EffectiveContext(root, font_options=literal_font_options)
            except PacketUnsupported:
                pass  # Never infer through unknown style context.
    output, checked_ids, row_indexes = {}, set(), set()
    count = 0
    for requested in rows:
        require(isinstance(requested, dict) and set(requested) == {
            "source_index", "host_paragraph_index", "para_id", "text", "checks",
        })
        index = requested["source_index"]
        require(type(index) is int and 0 <= index < len(paragraphs) and index not in row_indexes)
        row_indexes.add(index)
        row = authority.get(index)
        text = requested["text"]
        require(row is not None and type(requested["host_paragraph_index"]) is int
                and requested["host_paragraph_index"] == row.host_paragraph_index
                and canonical_id(requested["para_id"]) == row.para_id == ids[index]
                and isinstance(text, str) and len(text) == row.length and SIMPLE.fullmatch(text)
                and sha_text(text) == row.text_sha256 and isinstance(requested["checks"], list))
        count += len(requested["checks"])
        require(count <= MAX_PACKET_SPANS)
        spans = []
        if valid_context:
            try:
                spans = _spans(paragraphs[index], text)
            except PacketUnsupported:
                pass
        ends = [span[1] for span in spans]
        cache = {}
        effective_cache = {}
        effective_paragraph = None
        row_changes = packet_changes.get(index) if effective is not None else None
        if row_changes is not None and spans:
            try:
                effective_paragraph = effective.paragraph(paragraphs[index])
            except PacketUnsupported:
                pass
        run_ends=[run[1] for run in row.runs]
        for check in requested["checks"]:
            require(isinstance(check, dict) and set(check) == {"id", "key", "start", "end", "expected"})
            key, start, end, cid = check["key"], check["start"], check["end"], check["id"]
            require(type(cid) is int and cid >= 0 and cid not in checked_ids and isinstance(key, str)
                    and type(start) is int and type(end) is int and 0 <= start < end <= row.length)
            checked_ids.add(cid)
            expected = _expected(row, key, start, end, run_ends)
            require(expected is not UNKNOWN and value_matches(key, expected, check["expected"]))
            if key not in KEYS:
                continue
            effective_allowed = (
                effective_paragraph is not None
                and (key not in SLOT or literal_font_options)
                and _preserved(row_changes, key, start, end)
            )
            position, result = start, UNKNOWN
            for i in range(bisect_right(ends, start), len(spans)):
                a, b, props = spans[i]
                if a > position:
                    break
                if (i, key) not in cache:
                    try:
                        cache[i, key] = _value(props, key, literal_font_options)
                    except PacketUnsupported:
                        cache[i, key] = UNKNOWN
                value = cache[i, key]
                if value is UNKNOWN and effective_allowed:
                    if i not in effective_cache:
                        effective_cache[i] = effective.values(effective_paragraph, props)
                    value = effective_cache[i].get(key, UNKNOWN)
                if value is UNKNOWN or not value_matches(key, expected, value):
                    break
                result, position = value, b
                if position >= end:
                    output[str(cid)] = result
                    break
    return output