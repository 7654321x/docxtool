"""Compile authorized mark-free WPS character packets from immutable XML.

No document, COM object, disk path or formatting defaults are consulted here.
The host still owns native before-value evidence, writes, and full readback.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from hashlib import sha256
from types import MappingProxyType
import math
import re

from lxml import etree as E

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
P = "http://schemas.microsoft.com/office/2006/xmlPackage"
W14 = "http://schemas.microsoft.com/office/word/2010/wordml"
XML = "http://www.w3.org/XML/1998/namespace"
REL = "http://schemas.openxmlformats.org/package/2006/relationships"

SIMPLE = re.compile(r"[\u0020-\u007e\u00b7\u2014\u201c\u201d\u3000-\u303f\u3400-\u9fff\uff00-\uffef]+\Z")
PARA_ID = re.compile(r"[0-9A-Fa-f]{8}\Z")
MAX_PACKET_ROWS = 2048
MAX_PACKET_SPANS = 100_000
MAX_PACKET_BYTES = 64 * 1024 * 1024
FONT = {"NameAscii": "ascii", "NameOther": "hAnsi", "NameFarEast": "eastAsia", "NameBi": "cs"}
PROP = {
    "Size": "sz", "SizeBi": "szCs", "Bold": "b", "BoldBi": "bCs",
    "Italic": "i", "ItalicBi": "iCs", "Color": "color", "Underline": "u", "Spacing": "spacing",
}
BOOL = {"Bold", "BoldBi", "Italic", "ItalicBi", "Superscript", "Subscript"}
FIELDS = frozenset(FONT) | frozenset(PROP) | BOOL
ORDER = ("rStyle rFonts b bCs i iCs caps smallCaps strike dstrike outline shadow emboss imprint "
         "noProof snapToGrid vanish webHidden color spacing w kern position sz szCs highlight "
         "u effect bdr shd fitText vertAlign rtl cs em lang eastAsianLayout specVanish oMath rPrChange").split()
BODY_STYLES = frozenset(("Normal", "DCT-Body", "DCT-AttachmentBody"))
HEADING_STYLES = frozenset(("DCT-Title", "DCT-AttachmentTitle",
                            *(f"{prefix}Heading{n}" for prefix in ("", "DCT-") for n in range(1, 5))))
# A cross-paragraph object may cover an otherwise plain row. Start narrow,
# with the same object-free main story as the real native fragment witnesses.
PROTECTED = frozenset((
    "tbl", "numPr", "drawing", "pict", "object", "bookmarkStart", "bookmarkEnd", "fldChar",
    "instrText", "fldSimple", "commentRangeStart", "commentRangeEnd", "commentReference",
    "ins", "del", "moveFrom", "moveTo", "moveFromRangeStart", "moveFromRangeEnd",
    "moveToRangeStart", "moveToRangeEnd", "sdt", "footnoteReference", "endnoteReference",
    "customXml", "permStart", "permEnd", "hyperlink",
))


class PacketInputError(ValueError):
    """Invalid or unauthorized packet request."""


class PacketUnsupported(ValueError):
    """A valid request whose markup cannot safely use this optimization."""


def q(ns, key):
    return f"{{{ns}}}{key}"


def w(key):
    return q(W, key)


def p(key):
    return q(P, key)


def require(condition):
    if not condition:
        raise PacketInputError("WPS_NATIVE_PACKET_INVALID")


def supported(condition):
    if not condition:
        raise PacketUnsupported("WPS_NATIVE_PACKET_UNSUPPORTED")


def sha_text(text):
    return sha256(text.encode("utf-8")).hexdigest()


def parse(xml):
    require(isinstance(xml, (str, bytes)))
    if isinstance(xml, str):
        try:
            xml = xml.encode("utf-8")
        except UnicodeEncodeError as exc:
            raise PacketInputError("WPS_NATIVE_PACKET_INVALID") from exc
    require(0 < len(xml) <= MAX_PACKET_BYTES and not re.search(rb"<!DOCTYPE|<!ENTITY", xml, re.I))
    try:
        root = E.fromstring(xml, E.XMLParser(resolve_entities=False, no_network=True))
    except E.XMLSyntaxError as exc:
        raise PacketInputError("WPS_NATIVE_PACKET_INVALID") from exc
    require(root.tag == p("package"))
    return root


def part(root, name, *, required=True):
    matches = [node for node in root if node.tag == p("part") and node.get(p("name")) == name]
    require(len(matches) <= 1 and (not required or len(matches) == 1))
    return matches[0] if matches else None


def part_xml(root, name, tag, *, required=True):
    node = part(root, name, required=required)
    if node is None:
        return None
    data = node.findall(p("xmlData"))
    require(len(data) == 1 and len(data[0]) == 1 and data[0][0].tag == w(tag))
    return data[0][0]


def body(root):
    document = part_xml(root, "/word/document.xml", "document")
    bodies = document.findall(w("body"))
    require(len(bodies) == 1)
    return bodies[0]


def one(node, key):
    children = node.findall(w(key)) if node is not None else []
    supported(len(children) <= 1)
    return children[0] if children else None


def get(node, key):
    child = one(node, key)
    return child if child is not None else E.SubElement(node, w(key))


def canonical_id(value):
    return value.upper() if isinstance(value, str) and PARA_ID.fullmatch(value) and int(value, 16) else None


def paragraph_ids(document_body):
    ids = Counter(canonical_id(node.get(q(W14, "paraId"))) for node in document_body.iter(w("p")))
    return tuple(
        identity if identity and ids[identity] == 1 else None
        for node in document_body.findall(w("p"))
        for identity in (canonical_id(node.get(q(W14, "paraId"))),)
    )


def _internal_go_back(main):
    """Only the measured zero-width WPS navigation bookmark is ignorable.

    Its containing paragraph remains ineligible for a packet. This exception
    permits other paragraphs, never removes or rewrites the bookmark itself.
    """
    starts = list(main.iter(w("bookmarkStart")))
    ends = list(main.iter(w("bookmarkEnd")))
    if len(starts) != 1 or len(ends) != 1:
        return frozenset()
    start, end = starts[0], ends[0]
    identity = start.get(w("id"))
    if (start.get(w("name")) != "_GoBack" or not identity or not identity.isascii() or not identity.isdecimal()
            or end.get(w("id")) != identity or start.getparent() is not end.getparent()
            or start.getnext() is not end or len(start) or len(end)
            or (start.text or "").strip() or (end.text or "").strip() or (start.tail or "").strip()
            or set(start.attrib) != {w("id"), w("name")} or set(end.attrib) != {w("id")}):
        return frozenset()
    return frozenset((start, end))


def blocked_story(root, main):
    settings = part_xml(root, "/word/settings.xml", "settings", required=False)
    track = settings.find(w("trackRevisions")) if settings is not None else None
    ignored = _internal_go_back(main)
    return (track is not None and track.get(w("val")) not in ("0", "off", "false")) or any(
        isinstance(node.tag, str) and E.QName(node).namespace == W and E.QName(node).localname in PROTECTED
        and node not in ignored for node in main.iter())

def source_packet_ids(source_xml):
    root = parse(source_xml)
    main = body(root)
    return () if blocked_story(root, main) else paragraph_ids(main)

@dataclass(frozen=True)
class PacketRow:
    source_index: int
    host_paragraph_index: int
    para_id: str
    stage: str
    style_id: str
    style_name: str
    length: int
    text_sha256: str
    runs: tuple


def packet_stage(style_id):
    if style_id in BODY_STYLES:
        return "body_base"
    if style_id in HEADING_STYLES:
        return "headings"
    return None


def freeze_authority(plan, source_ids):
    """Retain only the immutable row/field authorization for this operation."""
    rows = {}
    if (plan.get("scope_mode") != "whole" or plan.get("numbering")
            or plan.get("title_blank_deletions")):
        return MappingProxyType(rows)
    for row in plan["paragraphs"]:
        index = row["source_index"]
        stage = packet_stage(row["style_id"])
        if (not stage or row.get("protected_attachment_page_break") or row.get("terminal_section_break")
                or row["range_end"] - row["range_start"] != row["text_length_utf16"] + 1
                or row["text_length_utf16"] <= 0 or not 0 <= index < len(source_ids) or not source_ids[index]):
            continue
        runs = tuple((run["start_utf16"], run["end_utf16"], MappingProxyType(dict(run["font"])))
                     for run in row["runs"])
        if not runs or runs[0][0] != 0 or runs[-1][1] != row["text_length_utf16"]:
            continue
        if any(start >= end or (i > 0 and start != runs[i - 1][1]) for i, (start, end, _) in enumerate(runs)):
            continue
        rows[index] = PacketRow(index, row["host_paragraph_index"], source_ids[index], stage,
                                row["style_id"], row["style_name"], row["text_length_utf16"],
                                row["text_sha256"], runs)
    return MappingProxyType(rows)


def allowed_value(key, value):
    if key in FONT:
        return (isinstance(value, str) and 0 < len(value) <= 128 and value == value.strip()
                and not re.search(r"[\x00-\x1f\x7f-\x9f\u200b-\u200f\u2028-\u202e\u2060-\u206f\ufeff]", value))
    if key in BOOL:
        return type(value) is bool
    if key == "Color":
        return type(value) is int and 0 <= value <= 0xFFFFFF
    if key == "Underline":
        return type(value) is int and 0 <= value <= 4
    if type(value) not in (int, float) or abs(value) > 9999998 or not math.isfinite(value):
        return False
    if key in ("Size", "SizeBi"):
        return 0 < value <= 1638 and float(value * 2).is_integer()
    if key == "Spacing":
        return abs(value) <= 32767 / 20 and abs(value * 20 - round(value * 20)) < 1e-8
    return False


def value_matches(key, expected, actual):
    if key in FONT:
        return isinstance(expected, str) and expected == actual
    if key in BOOL:
        return type(expected) is bool and expected is actual
    return type(expected) in (int, float) and type(actual) in (int, float) and expected == actual


def validate_rows(rows, authority, stage):
    """Reject unauthorized text, identity, ranges, duplicates, and field values."""
    require(stage in ("body_base", "headings") and isinstance(rows, list) and 0 < len(rows) <= MAX_PACKET_ROWS)
    used, total_spans = set(), 0
    for spec in rows:
        require(isinstance(spec, dict) and set(spec) == {"source_index", "host_paragraph_index", "para_id", "text", "spans"})
        index = spec["source_index"]
        require(type(index) is int and index >= 0 and index not in used)
        used.add(index)
        row = authority.get(index)
        require(row is not None and row.stage == stage and type(spec["host_paragraph_index"]) is int
                and spec["host_paragraph_index"] == row.host_paragraph_index
                and canonical_id(spec["para_id"]) == row.para_id)
        text = spec["text"]
        # The measured BMP-only alphabet makes Python offsets equal UTF-16 offsets.
        require(isinstance(text, str) and len(text) == row.length
                and SIMPLE.fullmatch(text) and sha_text(text) == row.text_sha256)
        spans = spec["spans"]
        require(isinstance(spans, list) and bool(spans))
        total_spans += len(spans)
        require(total_spans <= MAX_PACKET_SPANS)
        previous = run_index = 0
        changed = False
        for span in spans:
            require(isinstance(span, dict) and set(span) == {"start", "end", "change"})
            start, end, change = span["start"], span["end"], span["change"]
            require(type(start) is int and type(end) is int and start == previous and start < end <= row.length
                    and isinstance(change, dict) and set(change) <= FIELDS)
            if {"Superscript", "Subscript"} & change.keys():
                require({"Superscript", "Subscript"} <= change.keys()
                        and not (change["Superscript"] and change["Subscript"]))
            for key, value in change.items():
                require(allowed_value(key, value))
            while row.runs[run_index][1] <= start:
                run_index += 1
            i = run_index
            while i < len(row.runs) and row.runs[i][0] < end:
                target = row.runs[i][2]
                require(all(key in target and value_matches(key, target[key], value)
                            for key, value in change.items()))
                i += 1
            changed = changed or bool(change)
            previous = end
        require(previous == row.length and changed)


def _paragraph_styles(root):
    """Index this packet snapshot only; retain duplicates to reject ambiguity."""
    styles = part_xml(root, "/word/styles.xml", "styles", required=False)
    by_id, defaults = {}, []
    if styles is not None:
        for style in styles.findall(w("style")):
            if style.get(w("type")) != "paragraph":
                continue
            by_id.setdefault(style.get(w("styleId")), []).append(style)
            if style.get(w("default")) in ("1", "true", "on"):
                defaults.append(style)
    return by_id, defaults


def style_matches(root, para, row, *, styles=None):
    by_id, defaults = styles if styles is not None else _paragraph_styles(root)
    pp = one(para, "pPr")
    ref = one(pp, "pStyle")
    style_id = ref.get(w("val")) if ref is not None else None
    candidates = by_id.get(style_id, ()) if style_id is not None else defaults
    if len(candidates) != 1:
        return False
    name = one(candidates[0], "name")
    return (candidates[0].get(w("styleId")) == row.style_id
            or (name is not None and name.get(w("val")) == row.style_name))


def valid_props(rp):
    if rp is None:
        return True
    seen = set()
    for node in rp:
        if not isinstance(node.tag, str):
            return False
        name = E.QName(node)
        if (name.namespace != W or name.localname not in ORDER or name.localname in seen
                or len(node) or name.localname in ("rStyle", "rtl", "cs", "rPrChange", "oMath")):
            return False
        seen.add(name.localname)
        if name.localname == "rFonts" and any(
            E.QName(key).namespace != W or E.QName(key).localname not in ("ascii", "hAnsi", "eastAsia", "cs", "hint")
            or (E.QName(key).localname == "hint" and value == "cs") for key, value in node.attrib.items()
        ):
            return False
        if name.localname == "color" and any(key != w("val") for key in node.attrib):
            return False
    return True


def apply_changes(rp, changes):
    for key, value in changes.items():
        if key in FONT:
            get(rp, "rFonts").set(w(FONT[key]), value)
            continue
        if key in ("Superscript", "Subscript"):
            continue
        if key in BOOL:
            value = "1" if value else "0"
        elif key in ("Size", "SizeBi"):
            value = str(round(value * 2))
        elif key == "Spacing":
            value = str(round(value * 20))
        elif key == "Color":
            value = f"{value & 255:02X}{(value >> 8) & 255:02X}{(value >> 16) & 255:02X}"
        else:
            value = ("none", "single", "words", "double", "dotted")[value]
        get(rp, PROP[key]).set(w("val"), value)
    if "Superscript" in changes or "Subscript" in changes:
        get(rp, "vertAlign").set(w("val"), "superscript" if changes["Superscript"]
                                 else "subscript" if changes["Subscript"] else "baseline")
    rp[:] = sorted(rp, key=lambda node: ORDER.index(E.QName(node).localname))


def paragraph_text(para):
    supported(all(child.tag in (w("pPr"), w("r")) for child in para))
    parts = []
    for run in para.findall(w("r")):
        supported(all(child.tag in (w("rPr"), w("t")) for child in run))
        text = one(run, "t")
        supported(text is None or (not len(text) and all(
            key == q(XML, "space") and value == "preserve" for key, value in text.attrib.items())))
        parts.append((text.text or "") if text is not None else "")
    return "".join(parts)


def _shape(node):
    return (node.tag, tuple(sorted(node.attrib.items())), (node.text or "").strip(),
            tuple(_shape(child) for child in node if isinstance(child.tag, str)))


def template_packet(template_xml, source_body, rows):
    # The template is an actual mark-free Range.WordOpenXML export, not an
    # arbitrary caller-supplied replacement document.
    from copy import deepcopy

    template = parse(template_xml)
    tb = body(template)
    supported(len(tb.getparent()) == 1)
    supported(len(tb) == 2 and len(tb.findall(w("p"))) == len(tb.findall(w("sectPr"))) == 1)
    selected = one(tb, "p")
    selected_text = paragraph_text(selected)
    supported(any(row["text"] == selected_text for row in rows))
    marker = one(one(selected, "pPr"), "doNotImportParagraphEnd")
    supported(marker is not None and not len(marker) and not marker.attrib and not (marker.text or "").strip())
    # A fragment must not carry extra section relationships or an unrelated
    # page definition. Its section properties must be a subset of an actual
    # section in the stage snapshot.
    section = one(tb, "sectPr")
    section_nodes = tuple(_shape(child) for child in section)
    allowed_sections = [
        tuple(_shape(child) for child in sec) for sec in source_body.iter(w("sectPr"))
    ]
    supported(not section.attrib and all(
        child.tag not in (w("headerReference"), w("footerReference")) for child in section))
    supported(not section_nodes or any(all(node in current for node in section_nodes) for current in allowed_sections))
    marker = deepcopy(marker)
    tb.remove(selected)
    doc_part = part(template, "/word/document.xml")
    rel_part = part(template, "/_rels/.rels")
    supported(len(doc_part) == len(rel_part) == 1)
    supported(doc_part.get(p("contentType")) == "application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"
              and rel_part.get(p("contentType")) == "application/vnd.openxmlformats-package.relationships+xml")
    relations = rel_part.findall(p("xmlData"))
    supported(len(relations) == 1 and len(relations[0]) == 1 and relations[0][0].tag == q(REL, "Relationships"))
    root = relations[0][0]
    relations = [node for node in root if node.get("Type", "").endswith("/officeDocument")]
    supported(len(relations) == 1 and relations[0].tag == q(REL, "Relationship")
              and relations[0].get("Target") in ("word/document.xml", "/word/document.xml")
              and relations[0].get("TargetMode") in (None, "Internal"))
    for node in list(root):
        if node is not relations[0]:
            root.remove(node)
    for node in list(template):
        if node is not doc_part and node is not rel_part:
            template.remove(node)
    return template, marker


def compile_row(template, marker, source, spec):
    from copy import deepcopy

    text = spec["text"]
    supported(paragraph_text(source) == text)
    pp = one(source, "pPr")
    supported(pp is None or all(
        child.tag not in (w("sectPr"), w("numPr"), w("pPrChange"), w("doNotImportParagraphEnd"))
        for child in pp))
    clone = deepcopy(template)
    result_body = body(clone)
    para = deepcopy(source)
    pr = one(para, "pPr")
    if pr is None:
        pr = E.Element(w("pPr"))
        para.insert(0, pr)
    for node in pr.findall(w("pStyle")):
        pr.remove(node)
    pr.append(deepcopy(marker))
    for run in para.findall(w("r")):
        para.remove(run)
    position = span_index = 0
    spans = spec["spans"]
    for run in source.findall(w("r")):
        rp = one(run, "rPr")
        supported(valid_props(rp))
        t = one(run, "t")
        txt = (t.text or "") if t is not None else ""
        if not txt:
            para.append(deepcopy(run))
            continue
        supported(SIMPLE.fullmatch(txt))
        end = position + len(txt)
        while span_index < len(spans) and spans[span_index]["end"] <= position:
            span_index += 1
        for i in range(span_index,len(spans)):
            span=spans[i]
            if span["start"] >= end:
                break
            a, z = max(position, span["start"]), min(end, span["end"])
            if a >= z:
                continue
            piece = txt[a - position:z - position]
            rr = deepcopy(run)
            for child in list(rr):
                rr.remove(child)
            if rp is not None or span["change"]:
                props = deepcopy(rp) if rp is not None else E.Element(w("rPr"))
                rr.append(props)
                if span["change"]:
                    apply_changes(props, span["change"])
            t = E.SubElement(rr, w("t"))
            t.text = piece
            if piece[0].isspace() or piece[-1].isspace():
                t.set(q(XML, "space"), "preserve")
            para.append(rr)
        position = end
    supported(position == len(text) and paragraph_text(para) == text)
    result_body.insert(0, para)
    return E.tostring(clone, encoding="unicode")


def compile_packets(snapshot_xml, template_xml, rows, authority, stage):
    """Return packets or a row-local explicit unsupported result, never write."""
    validate_rows(rows, authority, stage)
    source_root = parse(snapshot_xml)
    source_body = body(source_root)
    paragraphs = source_body.findall(w("p"))
    current_ids = paragraph_ids(source_body)
    for spec in rows:
        index = spec["source_index"]
        require(index < len(paragraphs) and current_ids[index] == authority[index].para_id)
        try:
            require(paragraph_text(paragraphs[index]) == spec["text"])
        except PacketUnsupported:
            pass  # row-local complex markup cannot be compiled, below
    output = []
    # A whole-document gate avoids hidden cross-paragraph object spans.
    blocked = blocked_story(source_root, source_body)
    try:
        supported(not blocked)
        template, marker = template_packet(template_xml, source_body, rows)
    except PacketUnsupported:
        template = marker = None
    styles = _paragraph_styles(source_root) if template is not None and rows else None
    byte_count = 0
    for spec in rows:
        index = spec["source_index"]
        row = authority[index]
        result = {"index": index, "host_paragraph_index": row.host_paragraph_index, "para_id": row.para_id}
        try:
            supported(template is not None and style_matches(source_root, paragraphs[index], row, styles=styles))
            fragment = compile_row(template, marker, paragraphs[index], spec)
            byte_count += len(fragment.encode("utf-8"))
            require(byte_count <= MAX_PACKET_BYTES)
            result["xml"] = fragment
        except PacketUnsupported:
            result["unsupported"] = True
        output.append(result)
    return output