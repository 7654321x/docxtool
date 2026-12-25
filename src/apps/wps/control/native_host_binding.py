"""Evidence for retaining non-text inline marks, never a writable text map."""

from collections import Counter
import re
from unicodedata import category
from urllib.parse import urlsplit

from docx.oxml.ns import qn
from lxml.etree import QName

from docxtool.document.source_tape import utf16_length
from docxtool.security.external_relationships import HYPERLINK_RELATIONSHIP_TYPE, external_relationship_policy

from .native_numbering import has_source_numbering


def _xml_id(element):
    value = element.get(qn("w14:paraId"), "")
    if len(value) == 8 and all(c in "0123456789ABCDEFabcdef" for c in value):
        return int(value, 16)
    return None


def _host_id(row):
    value = row.get("native_para_id")
    return value if type(value) is int and 0 < value <= 0x7fffffff else None


def isolated_leading_empty(sequence, rows):
    """Bind the first empty span read-only, never infer a writable offset from it."""
    if len(rows) < 2 or len(sequence) != len(rows):
        return False
    table, first = sequence[0]
    row = rows[0]
    if (table or row["is_in_table"] or row["host_paragraph_index"] != 0
            or (row["range_start"], row["range_end"], row.get("raw_text")) != (0, 2, "")
            or first.text or row.get("inline_picture_offsets") or row.get("numbering_witness")
            or has_source_numbering(first) or first._p.xpath("./w:pPr/w:sectPr")
            or any(n.tag not in {qn("w:pPr"), qn("w:r"), qn("w:bookmarkStart"), qn("w:bookmarkEnd"),
                                 qn("w:proofErr")} for n in first._p)
            or any(n.tag not in {qn("w:t"), qn("w:rPr")} for run in first.runs for n in run._r)):
        return False
    # A document boundary on the left and an exact, nonempty main-story
    # paragraph on the right provide independent anchors. A run of ordinary
    # blanks between them must also account for every physical position.
    for index, ((in_table, paragraph), current) in enumerate(zip(sequence, rows)):
        if in_table or current["is_in_table"] or current["host_paragraph_index"] != index:
            return False
        native_id = _host_id(current)
        xml_id = _xml_id(paragraph._p)
        if native_id and xml_id and native_id != xml_id:
            return False
        if index == 0:
            continue
        text = paragraph.text
        if (rows[index-1]["range_end"] != current["range_start"] or current.get("raw_text") != text
                or current["range_end"] - current["range_start"] != utf16_length(text) + 1
                or current.get("inline_picture_offsets") or paragraph._p.xpath("./w:pPr/w:sectPr")):
            return False
        if text:
            return True
    return False


def isolated_identities(doc, sequence, rows):
    """Check uniqueness on both sides once, and independently bind each neighbour."""
    source_counts = Counter(_xml_id(p) for p in doc._element.body.iter(qn("w:p")))
    host_counts = Counter(map(_host_id, rows))
    bound = []
    for (table, paragraph), row in zip(sequence, rows):
        key = _host_id(row)
        bound.append(bool(key and not table and not row["is_in_table"] and key == _xml_id(paragraph._p)
                          and source_counts[key] == host_counts[key] == 1))
    return {
        i for i in range(1, len(rows) - 1)
        if all(bound[i - 1:i + 2])
        and rows[i - 1]["range_end"] == rows[i]["range_start"]
        and rows[i]["range_end"] == rows[i + 1]["range_start"]
        and all(rows[j].get("raw_text") == sequence[j][1].text and not rows[j].get("inline_picture_offsets")
                for j in (i - 1, i + 1))
    }


_HTTPS_HYPERLINK = re.compile(r' *HYPERLINK "(https://[^"\\\x00-\x20\x7f]+)"(?: \\t "_blank")? *')
_XML_SPACE = "{http://www.w3.org/XML/1998/namespace}space"


def isolated_hyperlink_field(paragraph, row):
    """Match one measured HTTPS field extent, solely to leave it untouched."""
    if (row.get("numbering_witness") or has_source_numbering(paragraph)
            or any(node.tag not in (qn("w:pPr"), qn("w:r")) for node in paragraph._p)
            or paragraph._p.xpath(".//w:sectPr | .//w:pPrChange | .//w:rPrChange | .//w:ins | .//w:del"
                                  " | .//w:vanish | .//w:webHidden | .//w:specVanish")):
        return False
    markers = ("begin", "separate", "end")
    phase, instruction, result, visible = 0, None, False, []
    for run in paragraph.runs:
        for node in run._r:
            if node.tag == qn("w:rPr"):
                continue
            if len(node):
                return False
            if node.tag == qn("w:fldChar"):
                if (phase >= len(markers) or node.text
                        or dict(node.attrib) != {qn("w:fldCharType"): markers[phase]}):
                    return False
                phase += 1
                continue
            if (node.tag not in (qn("w:t"), qn("w:instrText"))
                    or any(k != _XML_SPACE or v not in ("default", "preserve") for k, v in node.attrib.items())):
                return False
            text = node.text or ""
            if node.tag == qn("w:instrText"):
                if phase != 1 or instruction is not None:
                    return False
                instruction = text
                continue
            if phase == 1 or any(category(c) in {"Cc", "Cs", "Zl", "Zp"} for c in text):
                return False
            result = result or (phase == 2 and bool(text))
            visible.append(text)
    raw = row["raw_text"]
    if phase != len(markers) or not result or instruction is None or "".join(visible) != raw:
        return False
    match = _HTTPS_HYPERLINK.fullmatch(instruction)
    if not match:
        return False
    try:
        target = match.group(1)
        parsed = urlsplit(target)
        if (not parsed.hostname or parsed.username is not None or parsed.password is not None
                or parsed.port not in (None, 443)
                or not external_relationship_policy(HYPERLINK_RELATIONSHIP_TYPE, target)[0]):
            return False
    except ValueError:
        return False
    # Field code + opening/separator/closing markers + paragraph end.
    # Do not follow, update, or use this field as a writable position.
    return row["range_end"] - row["range_start"] == utf16_length(raw) + utf16_length(instruction) + 4


def isolated_inline_mark(paragraph, row):
    """Every authored character must match at its exact offset.

    An empty, non-text run leaf can own one opaque display mark. No search,
    string normalization, matching by length, or guessing how a font renders.
    The caller also requires an unchanged, preserved Engine row and live XML
    readback. Never use this projection as a text or formatting target.
    """
    raw = row["raw_text"]
    if (row.get("numbering_witness") or has_source_numbering(paragraph)
            or any(node.tag not in (qn("w:pPr"), qn("w:r")) for node in paragraph._p)
            or paragraph._p.xpath(".//w:sectPr | .//w:pPrChange | .//w:rPrChange | .//w:ins | .//w:del"
                                   " | .//w:vanish | .//w:webHidden | .//w:specVanish | .//w:rStyle")):
        return False
    pos = marks = 0
    has_literal = False
    for run in paragraph.runs:
        for node in run._r:
            if node.tag == qn("w:rPr"):
                continue
            if node.tag == qn("w:t"):
                literal = node.text or ""
                if not raw.startswith(literal, pos):
                    return False
                has_literal = has_literal or bool(literal.strip())
                pos += len(literal)
                continue
            if (not isinstance(node.tag, str) or QName(node).namespace != QName(qn("w:r")).namespace
                    or len(node) or node.text or pos >= len(raw)
                    or any(QName(k).namespace != QName(qn("w:r")).namespace for k in node.attrib)):
                return False
            if node.tag == qn("w:tab"):
                if raw[pos] != "\t":
                    return False
            else:
                # Paragraph, page, field, object and note boundaries are not inline marks.
                if (QName(node).localname in {
                    "br", "cr", "lastRenderedPageBreak", "drawing", "object", "pict", "fldChar",
                    "instrText", "delText", "delInstrText", "footnoteReference", "endnoteReference",
                    "footnoteRef", "endnoteRef", "commentReference", "annotationRef", "pgNum",
                    "separator", "continuationSeparator",
                } or raw[pos].isalnum() or category(raw[pos]) in {"Cc", "Cs", "Zl", "Zp"}
                        or ord(raw[pos]) > 0xffff):
                    return False
                marks += 1
            pos += 1
    return bool(marks and has_literal and pos == len(raw))
