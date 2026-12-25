"""Read canonical page-number textboxes and paragraph fields from the Engine.

A footer containing anything else is not owned by this adapter.
"""

from __future__ import annotations

from copy import deepcopy

from docx.oxml import OxmlElement
from docx.text.paragraph import Paragraph
from docx.oxml.ns import qn
from docx.opc.constants import CONTENT_TYPE, RELATIONSHIP_TYPE
from lxml import etree

from docxtool.document.engine import page_number as engine


def _exact_tree(node):
    return (node.tag, dict(node.attrib), node.text, node.tail, tuple(_exact_tree(c) for c in node))


def _font_options(paragraph):
    props = paragraph.find("./" + qn("w:r") + "/" + qn("w:rPr"))
    if props is None:
        return None
    fonts, sz, bold = (props.find(qn("w:" + name)) for name in ("rFonts", "sz", "b"))
    if fonts is None or sz is None or bold is None:
        return None
    name, half = fonts.get(qn("w:ascii")), sz.get(qn("w:val"), "")
    if not name or len(name) > 128 or not half.isascii() or not half.isdecimal() or len(half) > 3 or not 2 <= int(half) <= 400:
        return None
    return {"font_name": name, "font_size_pt": int(half) / 2, "bold": bold.get(qn("w:val"), "1") == "1"}


def read_new_outside_page_box(footer, kind: str) -> dict | None:
    """Bind an empty-story target to an exact Engine template, never arbitrary footer text."""
    if kind not in ("default", "first", "even") or footer.is_linked_to_previous:
        return None
    root = footer._element
    if len(root) != 1 or root[0].tag != qn("w:p") or footer.part.rels:
        return None
    p = root[0]
    if len(p) < 2 or p[0].tag != qn("w:pPr") or p[1].tag != qn("w:r") or not len(p[1]):
        return None
    jc = p[0].find(qn("w:jc"))
    if jc is None:
        return None
    position = "outside" if p[0].find(qn("w:ind")) is not None else jc.get(qn("w:val"))
    if position not in ("outside", "left", "center", "right"):
        return None
    alignment = engine._alignment_for(position, kind)
    # Build the expected outer anchor independently: non-outside variants
    # carry no direct indent, unlike the paragraph inside a dash textbox.
    expected = Paragraph(OxmlElement("w:p"), footer)
    if p[0].find(qn("w:pStyle")) is not None:
        expected._p.get_or_add_pPr().get_or_add_pStyle().val = "Footer"
    expected.alignment = alignment
    engine._set_page_number_indent(expected, position, kind, {})
    target = {
        "kind": kind, "alignment": int(alignment),
        "indent_side": engine._alignment_value(alignment), "indent_chars": int(position == "outside"),
        **({"position": position} if position != "outside" else {}),
    }
    box = p[1][0]
    if box.tag == engine._tag("mc", "AlternateContent"):
        inner = box.find(".//" + engine._tag("wps", "txbx") + "/" + engine._tag("w", "txbxContent") + "/" + qn("w:p"))
        docpr = box.find(".//" + engine._tag("wp", "docPr"))
        if inner is None or docpr is None:
            return None
        options = _font_options(inner)
        ident = docpr.get("id", "")
        if not options or not ident.isascii() or not ident.isdecimal() or len(ident) > 10 or not 1 <= int(ident) <= 2147483647:
            return None
        expected.add_run()._r.append(engine._build_official_page_number_alternate_content(
            alignment, options, position=position, footer_kind=kind, shape_id=int(ident),
        ))
        target.update(options, shape_name=docpr.get("name"), prefix="— ", suffix=" —")
    else:
        options = _font_options(p)
        if not options:
            return None
        # The candidate only selects an Engine generator. Matching the complete
        # generated paragraph below proves every literal, instruction and run.
        style = ("cn_total" if len(p.findall(".//" + qn("w:instrText"))) == 2
                 else "cn" if p.find(".//" + qn("w:t")) is not None else "plain")
        engine._write_page_number(expected, style, options)
        target.update(options, style=style)
    # python-docx overrides CT_P.text with aggregated text. Compare raw XML.
    def tree(paragraph):
        return _exact_tree(etree.fromstring(etree.tostring(paragraph)))
    return target if tree(p) == tree(expected._p) else None


def read_new_outside_page_boxes(source, rendered) -> list[dict] | None:
    """Recognize new page-number stories without taking over any existing story."""
    if len(source.sections) != 1 or len(rendered.sections) != 1:
        return None
    before, after = source.sections[0], rendered.sections[0]
    if any(before._sectPr.findall(qn("w:" + tag)) for tag in ("headerReference", "footerReference", "pgNumType")):
        return None
    if after._sectPr.findall(qn("w:headerReference")):
        return None
    return read_engine_outside_page_boxes(rendered)


def read_engine_outside_page_boxes(rendered) -> list[dict] | None:
    """Read strict Engine footer targets independently of source header ownership."""
    if len(rendered.sections) != 1:
        return None
    after = rendered.sections[0]
    root = after._sectPr
    even = rendered.settings.odd_and_even_pages_header_footer
    if not after.different_first_page_header_footer:
        return None
    number_format = root.findall(qn("w:pgNumType"))
    if len(number_format) != 1 or _exact_tree(number_format[0]) != (
        qn("w:pgNumType"), {qn("w:fmt"): "decimal"}, None, None, (),
    ):
        return None
    stories = root.findall(qn("w:footerReference"))
    types, relationship_ids = set(), set()
    for story in stories:
        if set(story.attrib) != {qn("w:type"), qn("r:id")} or len(story):
            return None
        kind, rid = story.get(qn("w:type")), story.get(qn("r:id"))
        relationship = rendered.part.rels.get(rid)
        if (not relationship or relationship.is_external or relationship.reltype != RELATIONSHIP_TYPE.FOOTER
                or relationship.target_part.content_type != CONTENT_TYPE.WML_FOOTER):
            return None
        types.add(kind)
        relationship_ids.add(rid)
    expected = {"default", "first"} | ({"even"} if even else set())
    if (types != expected or len(stories) != len(expected) or len(relationship_ids) != len(expected) or
            len({id(rendered.part.rels[rid].target_part) for rid in relationship_ids}) != len(expected)):
        return None
    boxes = [read_new_outside_page_box(footer, kind) for footer, kind in (
        (after.footer, "default"), (after.first_page_footer, "first"), (after.even_page_footer, "even"),
    ) if kind in expected]
    if not all(boxes) or (not even and "position" not in boxes[0]):
        return None
    # Reject mixed stories, even when each in isolation is a known template.
    if len({(box.get("position"), box.get("style"), box["font_name"], box["font_size_pt"], box["bold"])
            for box in boxes}) != 1:
        return None
    return boxes


def _native_box_text(content, box):
    """Validate both serialization branches, including the field, not its cached number."""
    if len(content) != 1 or content[0].tag != qn("w:p"):
        return False
    paragraph = content[0]
    layout = paragraph.find(qn("w:pPr"))
    if layout is None or not _native_box_layout(layout, box):
        return False
    runs = [r for r in paragraph if r.tag != qn("w:pPr")]
    tokens = []
    expected_size = str(int(box["font_size_pt"] * 2))
    for run in runs:
        props = run.find(qn("w:rPr"))
        if run.tag != qn("w:r") or props is None:
            return False
        fonts = props.find(qn("w:rFonts"))
        if fonts is None or any(fonts.get(qn("w:" + key)) != box["font_name"]
                                for key in ("ascii", "eastAsia", "hAnsi", "cs")):
            return False
        for key in ("sz", "szCs", "b", "bCs"):
            v = props.find(qn("w:" + key))
            expected = expected_size if key.startswith("sz") else str(int(box["bold"]))
            if v is None or v.get(qn("w:val")) != expected:
                return False
        for atom in run:
            if atom.tag == qn("w:rPr"):
                continue
            if len(atom):
                return False
            if atom.tag == qn("w:t"):
                tokens.append(("text", atom.text))
            elif atom.tag == qn("w:instrText"):
                tokens.append(("instruction", (atom.text or "").strip()))
            elif atom.tag == qn("w:fldChar"):
                tokens.append(("field", atom.get(qn("w:fldCharType"))))
            else:
                return False
    # PAGE and NUMPAGES must remain live fields, with one decimal cache
    # each. Literal digits, changed instructions and extra runs are rejected.
    def field(name):
        return [("field", "begin"), ("instruction", name), ("field", "separate"),
                ("number", None), ("field", "end")]
    style = box.get("style", "dash")
    expected = field("PAGE")
    if style == "dash":
        expected = [("text", box["prefix"]), *expected, ("text", box["suffix"])]
    elif style in ("cn", "cn_total"):
        extra = [("text", " 页 共 "), *field("NUMPAGES")] if style == "cn_total" else []
        expected = [("text", "第 "), *expected, *extra, ("text", " 页")]
    elif style != "plain":
        return False
    return len(tokens) == len(expected) and all(
        (atom[0] == "text" and (atom[1] or "").isascii() and atom[1].isdecimal())
        if wanted[0] == "number" else atom == wanted
        for atom, wanted in zip(tokens, expected)
    )


def _native_box_layout(layout, box):
    alignment, indent = layout.find(qn("w:jc")), layout.find(qn("w:ind"))
    if alignment is None or alignment.get(qn("w:val")) != box["indent_side"]:
        return False
    if not box["indent_chars"]:
        return indent is None or all(value == "0" for value in indent.attrib.values())
    return (indent is not None
            and indent.get(qn("w:" + box["indent_side"] + "Chars")) == str(box["indent_chars"] * 100)
            and indent.get(qn("w:firstLineChars")) == "0"
            and (box["kind"] != "even" or indent.get(qn("w:firstLine")) == "0"))


_VML_GEOMETRY = {
    "position": "absolute", "left": "0pt", "margin-top": "0pt", "height": "144pt", "width": "144pt",
    "mso-position-horizontal": "outside", "mso-position-horizontal-relative": "margin", "mso-wrap-style": "none",
}


def _native_box_geometry(alternate, position):
    choice, fallback = alternate
    anchors = choice.findall(".//" + engine._tag("wp", "anchor"))
    vml = fallback.findall(".//" + engine._tag("v", "shape"))
    if len(anchors) != 1 or len(vml) != 1:
        return False
    anchor, shape = anchors[0], vml[0]
    horizontal = anchor.find(engine._tag("wp", "positionH"))
    vertical = anchor.find(engine._tag("wp", "positionV"))
    extent = anchor.find(engine._tag("wp", "extent"))
    if (horizontal is None or horizontal.get("relativeFrom") != "margin"
            or horizontal.findtext(engine._tag("wp", "align")) != position
            or vertical is None or vertical.get("relativeFrom") != "paragraph"
            or vertical.findtext(engine._tag("wp", "posOffset")) != "0"
            or extent is None or dict(extent.attrib) != {"cx": "1828800", "cy": "1828800"}
            or anchor.find(engine._tag("wp", "wrapNone")) is None
            or [anchor.get(k) for k in ("distT", "distB", "distL", "distR")] != ["0", "0", "114300", "114300"]):
        return False
    style = dict(pair.split(":", 1) for pair in shape.get("style", "").split(";") if ":" in pair)
    return (shape.get("filled") == shape.get("stroked") == "f" and
            all(style.get(k) == v for k, v in {**_VML_GEOMETRY, "mso-position-horizontal": position}.items()))


def _legacy_shape_id(pict, box):
    """WPS compatibility mode 11 emits one VML textbox instead of a Choice/Fallback pair."""
    tag = engine._tag
    if pict.attrib or len(pict) != 1 or pict[0].tag != tag("v", "shape"):
        return None
    shape = pict[0]
    spid = shape.get(tag("o", "spid"), "")
    if not spid.startswith("_x0000_s") or not spid.isascii() or not spid[8:].isdecimal():
        return None
    # WPS gives the named first shape numeric aliases in the two other stories.
    if dict(shape.attrib) != {
        "id": box["shape_name"] if box["kind"] == "default" else spid,
        tag("o", "spid"): spid, tag("o", "spt"): "202", "type": "#_x0000_t202",
        "style": shape.get("style"), "filled": "f", "stroked": "f", "coordsize": "21600,21600",
    }:
        return None
    style = shape.get("style", "")
    fields = [entry.split(":", 1) for entry in style.split(";") if entry]
    if any(len(pair) != 2 for pair in fields) or len(dict(fields)) != len(fields):
        return None
    values = dict(fields)
    if (not values.pop("z-index", "").isdecimal() or values != {
        **_VML_GEOMETRY, "mso-position-horizontal": box.get("position", "outside"),
        "mso-width-relative": "page", "mso-height-relative": "page",
    }):
        return None
    if (len(shape) != 6 or any(len(c) for c in shape[:-1]) or
            [(c.tag, dict(c.attrib)) for c in shape] != [
                (tag("v", "path"), {}), (tag("v", "fill"), {"on": "f", "focussize": "0,0"}),
                (tag("v", "stroke"), {"on": "f"}), (tag("v", "imagedata"), {tag("o", "title"): ""}),
                (tag("o", "lock"), {tag("v", "ext"): "edit", "aspectratio": "f"}),
                (tag("v", "textbox"), {"inset": "0mm,0mm,0mm,0mm", "style": "mso-fit-shape-to-text:t;"}),
            ]):
        return None
    textbox = shape[-1]
    if len(textbox) != 1 or textbox[0].tag != qn("w:txbxContent") or not _native_box_text(textbox[0], box):
        return None
    return spid


def page_marker(box):
    return "DctWpsPN1_{}_{}_{}".format(box["kind"], box.get("style", "dash"), box.get("position", "outside"))


def _without_page_marker(root, box, *, required):
    """Only a collapsed, uniquely paired writer bookmark at the start of this story."""
    starts = list(root.iter(qn("w:bookmarkStart")))
    ends = list(root.iter(qn("w:bookmarkEnd")))
    if not starts and not ends and not required:
        return root
    if len(starts) != 1 or len(ends) != 1 or len(root) != 1:
        return None
    start, end = starts[0], ends[0]
    ident = start.get(qn("w:id"), "")
    if (set(start.attrib) != {qn("w:id"), qn("w:name")} or set(end.attrib) != {qn("w:id")}
            or start.get(qn("w:name")) != page_marker(box) or not ident.isdecimal() or end.get(qn("w:id")) != ident
            or len(start) or len(end) or start.getnext() != end or start.getparent() != root[0]
            or any(child.tag != qn("w:pPr") for child in start.itersiblings(preceding=True))):
        return None
    copy = deepcopy(root)
    paragraph = copy[0]
    paragraph.remove(paragraph.find(qn("w:bookmarkStart")))
    paragraph.remove(paragraph.find(qn("w:bookmarkEnd")))
    return copy


def _owned_page_box(footer, kind):
    """The marker selects a decoder, never a range to erase. Validate every story below."""
    if footer.is_linked_to_previous or footer.part.rels:
        return None
    root = footer._element
    if any(n.get(qn("w:fldLock"), "0") not in {"0", "false", "off"} for n in root.iter(qn("w:fldChar"))):
        return None
    marker = root.find(".//" + qn("w:bookmarkStart"))
    if marker is None:
        return None
    parts = marker.get(qn("w:name"), "").split("_")
    if len(parts) < 4 or parts[:2] != ["DctWpsPN1", kind]:
        return None
    style, position = "_".join(parts[2:-1]), parts[-1]
    if style not in {"dash", "plain", "cn", "cn_total"} or position not in {"left", "center", "right", "outside"}:
        return None
    alignment = engine._alignment_for(position, kind)
    box = {"kind": kind, "alignment": int(alignment), "indent_side": engine._alignment_value(alignment),
           "indent_chars": int(position == "outside")}
    if position != "outside":
        box["position"] = position
    if style == "dash":
        box.update(shape_name="DocxTool Page Number", prefix="— ", suffix=" —")
        paragraph = root.find(".//" + qn("w:txbxContent") + "/" + qn("w:p"))
    else:
        box["style"] = style
        paragraph = root.find(qn("w:p"))
    options = _font_options(paragraph) if paragraph is not None else None
    if not options:
        return None
    # Never take ownership of an added rule, drawing, tracked change or field.
    # A textbox has two serialization branches; neither may carry extra text.
    # WPS repeats the field font in the paragraph mark's pPr/rPr on save.
    for ppr in root.iter(qn("w:pPr")):
        if any(node.tag != qn("w:rPr") and (node.tag not in _PAGE_PROPERTIES or len(node)) for node in ppr):
            return None
    for rpr in root.iter(qn("w:rPr")):
        if any(node.tag not in _PAGE_FONT_PROPERTIES or len(node) for node in rpr):
            return None
    if style == "dash":
        if any(not any(p.tag == qn("w:txbxContent") for p in node.iterancestors())
               for tag in ("t", "fldChar", "instrText") for node in root.iter(qn("w:" + tag))):
            return None
        if any(node.tag.startswith(_W_NAMESPACE) and node.tag not in _PAGE_SHAPE_NODES for node in root.iter()):
            return None
        if len(list(root.iter(qn("w:drawing")))) > 1 or len(list(root.iter(qn("w:pict")))) > 1:
            return None
    return {**box, **options}


_PAGE_PROPERTIES = {qn("w:" + name) for name in ("pStyle", "jc", "ind", "spacing", "snapToGrid", "widowControl")}


_PAGE_FONT_PROPERTIES = {qn("w:" + name) for name in ("rFonts", "b", "bCs", "sz", "szCs", "lang")}
_W_NAMESPACE = qn("w:p")[:-1]
_PAGE_SHAPE_NODES = _PAGE_PROPERTIES | _PAGE_FONT_PROPERTIES | {qn("w:" + name) for name in (
    "ftr", "p", "pPr", "r", "rPr", "bookmarkStart", "bookmarkEnd", "drawing", "pict", "txbxContent",
    "fldChar", "instrText", "t",
)}


def wps_page_field_blocker(doc):
    """Identify one native WPS outside page textbox, not an arbitrary PAGE field.

    WPS writes the same field twice (DrawingML and VML fallback). There is
    no plugin bookmark. The *whole* section, relationship and both copies
    must instead describe the one isolated numberInDash story.
    """
    if len(doc.sections) != 1:
        return "multiple_sections"
    section = doc.sections[0]
    root = section._sectPr
    if (doc.settings.odd_and_even_pages_header_footer or root.find(qn("w:titlePg")) is not None
            or root.find(qn("w:headerReference")) is not None):
        return "header_or_page_policy"
    refs = root.findall(qn("w:footerReference"))
    numbers = root.findall(qn("w:pgNumType"))
    if (len(refs) != 1 or len(refs[0]) or refs[0].get(qn("w:type")) != "default"
            or set(refs[0].attrib) != {qn("r:id"), qn("w:type")}):
        return "footer_slots"
    if (len(numbers) != 1 or len(numbers[0]) or dict(numbers[0].attrib) != {qn("w:fmt"): "numberInDash"}):
        return "numbering_policy"
    rels = [r for r in doc.part.rels.values() if r.reltype in (RELATIONSHIP_TYPE.HEADER, RELATIONSHIP_TYPE.FOOTER)]
    if (len(rels) != 1 or rels[0].rId != refs[0].get(qn("r:id")) or rels[0].is_external
            or rels[0].reltype != RELATIONSHIP_TYPE.FOOTER
            or rels[0].target_part.content_type != CONTENT_TYPE.WML_FOOTER or rels[0].target_part.rels):
        return "footer_relationships"
    if any(n.get(qn("w:name"), "").lower().startswith("dctwpspn1_")
           for n in doc._element.iter(qn("w:bookmarkStart"))):
        return "reserved_page_marker"
    footer = rels[0].target_part.element
    if (any(not isinstance(n.tag, str) for n in footer.iter())
            or len(footer) != 1 or footer[0].tag != qn("w:p")
            or [child.tag for child in footer[0]] != [qn("w:pPr"), qn("w:r")]
            or any(n.tag.startswith(_W_NAMESPACE) and n.tag not in _PAGE_SHAPE_NODES for n in footer.iter())
            or any(n.tag in {qn("w:bookmarkStart"), qn("w:bookmarkEnd")} for n in footer.iter())):
        return "mixed_footer"
    for props in footer.iter(qn("w:pPr")):
        if any(n.tag != qn("w:rPr") and (n.tag != qn("w:pStyle") or len(n)) for n in props):
            return "paragraph_decoration"
    for props in footer.iter(qn("w:rPr")):
        if any(n.tag not in _PAGE_FONT_PROPERTIES or len(n) for n in props):
            return "run_decoration"
    run = footer[0][1]
    tag = engine._tag
    alt = tag("mc", "AlternateContent")
    if [child.tag for child in run] not in ([alt], [qn("w:rPr"), alt]):
        return "mixed_footer"
    pair = run[-1]
    if ([n.tag for n in pair] != [tag("mc", "Choice"), tag("mc", "Fallback")]
            or not _native_box_geometry(pair, "outside")):
        return "page_box_geometry"
    # No second drawing, ink, images, lines, hyperlinks, nested shapes or
    # extra fields in either the default branch or the compatibility copy.
    if not _pure_wps_shape(pair) or any(
        not any(p.tag == qn("w:txbxContent") for p in node.iterancestors())
        for key in ("t", "fldChar", "instrText") for node in pair.iter(qn("w:" + key))
    ):
        return "page_box_decoration"
    contents = [branch.findall(".//" + qn("w:txbxContent")) for branch in pair]
    if any(len(c) != 1 for c in contents):
        return "page_box_contents"
    left, right = (c[0] for c in contents)
    if (len(left) != 1 or left[0].tag != qn("w:p") or _exact_tree(left) != _exact_tree(right)
            or [n.tag for n in left[0]] != [qn("w:pPr")] + [qn("w:r")] * 5):
        return "page_field_branches"
    for run, kind in zip(left[0][1:], ("begin", "instruction", "separate", "number", "end")):
        if (not len(run) or len(run[-1]) or [n.tag for n in run[:-1]] not in ([], [qn("w:rPr")])):
            return "page_field_runs"
        atom = run[-1]
        if kind == "instruction":
            if atom.tag != qn("w:instrText") or (atom.text or "").split() != ["PAGE", "\\*", "MERGEFORMAT"]:
                return "page_field_code"
        elif kind == "number":
            if atom.tag != qn("w:t") or not (atom.text or "").isascii() or not (atom.text or "").isdecimal():
                return "page_field_text"
        elif atom.tag != qn("w:fldChar") or dict(atom.attrib) != {qn("w:fldCharType"): kind}:
            return "page_field_locked_or_invalid"
    return None


def _pure_wps_shape(pair):
    tag = engine._tag
    choice, fallback = pair
    if ([n.tag for n in choice] != [qn("w:drawing")] or [n.tag for n in fallback] != [qn("w:pict")]
            or len(choice[0]) != 1 or len(fallback[0]) != 1):
        return False
    anchor, shape = choice[0][0], fallback[0][0]
    descr = anchor.find(tag("wp", "docPr"))
    if (anchor.tag != tag("wp", "anchor") or shape.tag != tag("v", "shape") or descr is None
            or set(descr.attrib) != {"id", "name"} or len(descr)
            or anchor.get("locked") != "0" or shape.get(tag("o", "spt")) != "202"
            or shape.get("type") != "#_x0000_t202"):
        return False
    if (set(shape.attrib) - {"id", "style", "type", "coordsize", "filled", "stroked", tag("o", "spid"),
                            tag("o", "spt"), tag("o", "gfxdata")}):
        return False
    style = [pair.split(":", 1) for pair in shape.get("style", "").split(";") if pair]
    if (any(len(pair) != 2 for pair in style) or len(dict(style)) != len(style)
            or set(dict(style)) - _VML_GEOMETRY.keys() - {"z-index", "mso-width-relative", "mso-height-relative"}):
        return False
    # WPS may include an opaque compatibility cache, never a linked image.
    nodes = [tag("v", n) for n in ("fill", "stroke", "imagedata")] + [tag("o", "lock"), tag("v", "textbox")]
    if ([n.tag for n in shape] != nodes or any(len(n) for n in shape[:-1])
            or set(shape[0].attrib) - {"on", "focussize"} or set(shape[1].attrib) - {"on", "weight"}
            or shape[0].get("on") != "f" or shape[1].get("on") != "f"
            or dict(shape[2].attrib) != {tag("o", "title"): ""}
            or [n.tag for n in shape[-1]] != [qn("w:txbxContent")]):
        return False
    wsp = tag("wps", "wsp")
    boxes = anchor.findall(".//" + wsp)
    if len(boxes) != 1:
        return False
    box = boxes[0]
    props = box.find(tag("wps", "spPr"))
    if (props is None or props.find(tag("a", "noFill")) is None
            or props.find(tag("a", "prstGeom") + "[@prst='rect']") is None
            or props.find(tag("a", "ln") + "/" + tag("a", "noFill")) is None):
        return False
    if (sum(1 for _ in anchor.iter(tag("wp", "docPr"))) != 1
            or any(node.tag.startswith(_W_NAMESPACE) and node.tag != qn("w:txbxContent")
                   and not any(parent.tag == qn("w:txbxContent") for parent in node.iterancestors())
                   for node in anchor.iter())):
        return False
    allowed = {
        "wp": "anchor simplePos positionH align positionV posOffset extent effectExtent wrapNone docPr cNvGraphicFramePr",
        "a": "graphic graphicData xfrm off ext prstGeom avLst noFill ln lnRef schemeClr fillRef effectRef fontRef",
        "wps": "wsp cNvSpPr spPr style txbx bodyPr",
    }
    tags = {tag(ns, name) for ns, names in allowed.items() for name in names.split()} | {tag("a", "spAutoFit")}
    return all(n.tag in tags for n in anchor.iter() if not n.tag.startswith(_W_NAMESPACE))


def empty_page_headers(doc):
    for story in (doc.sections[0].header, doc.sections[0].first_page_header, doc.sections[0].even_page_header):
        if story.is_linked_to_previous:
            continue
        root = story._element
        if (story.part.rels or len(root) != 1 or root[0].tag != qn("w:p") or not all(
                item.tag == qn("w:pPr") and all(child.tag == qn("w:pStyle") for child in item) for item in root[0])):
            return False
    return True


def read_owned_page_boxes(source, *, allow_legacy_vml=False):
    """Source provenance required for every slot. Never promote pre-marker files."""
    if len(source.sections) != 1 or not empty_page_headers(source):
        return None
    section = source.sections[0]
    if not section.different_first_page_header_footer:
        return None
    slots = [("default", section.footer), ("first", section.first_page_footer)]
    if source.settings.odd_and_even_pages_header_footer:
        slots.append(("even", section.even_page_footer))
    boxes = [_owned_page_box(footer, kind) for kind, footer in slots]
    if not all(boxes) or len({(b.get("position"), b.get("style"), b["font_name"], b["font_size_pt"], b["bold"])
                              for b in boxes}) != 1:
        return None
    if any(node.get(qn("w:name"), "").lower().startswith("dctwpspn1_")
           for node in source._element.iter(qn("w:bookmarkStart"))):
        return None
    if not verify_native_page_box_parts(source, boxes, allow_legacy_vml=allow_legacy_vml, require_owner=True):
        return None
    return boxes


def owned_shape_metadata(doc, part):
    """WPS drops this one ID map when its last owned textbox becomes inline."""
    ns = "http://www.wps.cn/officeDocument/2013/wpsCustomData"
    custom = "{http://schemas.openxmlformats.org/officeDocument/2006/customXml}"
    parser = etree.XMLParser(resolve_entities=False, no_network=True)
    root = etree.fromstring(part.blob, parser=parser)
    if len(root) != 2 or len(root[1]) != 1 or len(part.rels) != 1:
        return False
    key = root[1][0].get("spid", "")
    tag = "{" + ns + "}"
    if (not key.startswith("_x0000_s") or not key[8:].isdecimal() or _exact_tree(root) != (
            tag + "customData", {}, None, None, (
                (tag + "customSectProps", {}, None, None, ()),
                (tag + "customShpExts", {}, None, None, (
                    (tag + "customShpInfo", {"spid": key, "textRotate": "1"}, None, None, ()),
                )),
            ))):
        return False
    props = next(iter(part.rels.values()))
    if props.is_external or props.reltype != RELATIONSHIP_TYPE.CUSTOM_XML_PROPS or props.target_part.rels:
        return False
    metadata = etree.fromstring(props.target_part.blob, parser=parser)
    item_id = metadata.get(custom + "itemID")
    if not item_id or _exact_tree(metadata) != (custom + "datastoreItem", {custom + "itemID": item_id}, None, None, (
        (custom + "schemaRefs", {}, None, None, ((custom + "schemaRef", {custom + "uri": ns}, None, None, ()),)),
    )):
        return False
    # WPS can reuse an spid across the three page-number stories. A shape
    # with that id elsewhere, or a bound business data store, is not ours.
    spid = "{urn:schemas-microsoft-com:office:office}spid"
    owned = any(node.get(spid) == key for rel in doc.part.rels.values() if
                rel.reltype == RELATIONSHIP_TYPE.FOOTER and not rel.is_external
                for node in rel.target_part.element.iter())
    return owned and all(token not in doc.part.blob for token in (key.encode(), item_id.encode()))


def verify_native_page_box_parts(doc, boxes, *, allow_legacy_vml=False, require_owner=False) -> bool:
    """Validate WPS-emitted footer parts. Other parts are checked separately."""
    if len(doc.sections) != 1 or not doc.sections[0].different_first_page_header_footer:
        return False
    section = doc.sections[0]
    kinds = {box["kind"] for box in boxes}
    if (kinds not in ({"default", "first"}, {"default", "first", "even"})
            or len(boxes) != len(kinds) or doc.settings.odd_and_even_pages_header_footer != ("even" in kinds)):
        return False
    refs = section._sectPr.findall(qn("w:footerReference"))
    if len(refs) != len(kinds) or {node.get(qn("w:type")) for node in refs} != kinds:
        return False
    numbering = section._sectPr.findall(qn("w:pgNumType"))
    if numbering and (len(numbering) != 1 or _exact_tree(numbering[0]) != (
        qn("w:pgNumType"), {qn("w:fmt"): "decimal"}, None, None, (),
    )):
        return False
    footers = {"default": section.footer, "first": section.first_page_footer, "even": section.even_page_footer}
    if len({id(footers[kind].part) for kind in kinds if not footers[kind].is_linked_to_previous}) != len(kinds):
        return False
    legacy_shapes = set()
    for box in boxes:
        footer = footers[box["kind"]]
        if footer.is_linked_to_previous or footer.part.rels:
            return False
        root = _without_page_marker(footer._element, box, required=require_owner or "replaces" in box)
        if root is None:
            return False
        if "style" in box:
            if not _native_box_text(root, box):
                return False
            continue
        if len(root) != 1 or root[0].tag != qn("w:p") or [c.tag for c in root[0]] != [qn("w:pPr"), qn("w:r")]:
            return False
        layout, drawing = root[0]
        alt_tag = engine._tag("mc", "AlternateContent")
        if not _native_box_layout(layout, box):
            return False
        if allow_legacy_vml and [c.tag for c in drawing] == [qn("w:rPr"), qn("w:pict")]:
            spid = _legacy_shape_id(drawing[-1], box)
            if spid is None or spid in legacy_shapes:
                return False
            legacy_shapes.add(spid)
            continue
        if [c.tag for c in drawing] not in (
            [alt_tag], [qn("w:rPr"), alt_tag],
        ):
            return False
        alt = drawing[-1]
        if [c.tag for c in alt] != [
            engine._tag("mc", "Choice"), engine._tag("mc", "Fallback")
        ] or not _native_box_geometry(alt, box.get("position", "outside")):
            return False
        names = alt[0].findall(".//" + engine._tag("wp", "docPr"))
        if len(names) != 1 or names[0].get("name") != box["shape_name"]:
            return False
        for branch in alt:
            contents = branch.findall(".//" + qn("w:txbxContent"))
            if len(contents) != 1 or not _native_box_text(contents[0], box):
                return False
    return len(legacy_shapes) in (0, len(boxes))
