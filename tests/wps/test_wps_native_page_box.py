"""Narrow rule recognition for the native WPS page-number host adapter."""

import pytest
from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn

from apps.wps.control.native_page_box import _native_box_text, read_new_outside_page_box, read_new_outside_page_boxes
from docxtool.document.engine.page_number import apply_page_numbers


@pytest.mark.parametrize("kind", ["default", "first", "even"])
def test_read_canonical_page_box_from_engine(kind):
    doc = Document()
    apply_page_numbers(doc, {"first_page_policy": "show", "font_name": "SimSun", "font_size_pt": 13.5})
    section = doc.sections[0]
    footer = {"default": section.footer, "first": section.first_page_footer, "even": section.even_page_footer}[kind]
    plan = read_new_outside_page_box(footer, kind)
    assert plan["font_name"] == "SimSun" and plan["font_size_pt"] == 13.5
    assert plan["kind"] == kind
    assert plan["indent_side"] == ("left" if kind == "even" else "right")
    assert plan["prefix"].strip() == plan["suffix"].strip() == "\u2014"


@pytest.mark.parametrize("mutation", ["VML", "PAGE field", "extra paragraph", "hyperlink", "alignment"])
def test_noncanonical_page_box_is_never_owned(mutation):
    doc = Document()
    assert read_new_outside_page_box(doc.sections[0].footer, "default") is None
    apply_page_numbers(doc)
    footer = doc.sections[0].footer
    if mutation == "VML":
        footer._element.xpath(".//*[local-name()='shape']")[0].set("filled", "t")
    elif mutation == "PAGE field":
        footer._element.xpath(".//*[local-name()='instrText']")[0].text = " NUMPAGES "
    elif mutation == "extra paragraph":
        footer.add_paragraph("other")
    elif mutation == "hyperlink":
        footer.paragraphs[0]._p.append(OxmlElement("w:hyperlink"))
    else:
        footer.paragraphs[0]._p.pPr.find(qn("w:jc")).set(qn("w:val"), "left")
    assert read_new_outside_page_box(footer, "default") is None


def test_prepare_new_triplet_without_touching_the_input_document():
    source, rendered = Document(), Document()
    apply_page_numbers(rendered, {"first_page_policy": "show"})
    before = source.sections[0]._sectPr.xml
    plan = read_new_outside_page_boxes(source, rendered)
    assert [box["kind"] for box in plan] == ["default", "first", "even"]
    assert source.sections[0]._sectPr.xml == before


@pytest.mark.parametrize("conflict", ["header", "footer", "alias", "number_restart", "missing_first"])
def test_prepare_triplet_rejects_unsupported_footer_topology(conflict):
    source, rendered = Document(), Document()
    apply_page_numbers(rendered, {"first_page_policy": "show"})
    if conflict in ("header", "footer"):
        getattr(source.sections[0], conflict).paragraphs[0].text = "existing content"
    elif conflict == "alias":
        refs = rendered.sections[0]._sectPr.findall(qn("w:footerReference"))
        refs[-1].set(qn("r:id"), refs[0].get(qn("r:id")))
    elif conflict == "number_restart":
        rendered.sections[0]._sectPr.find(qn("w:pgNumType")).set(qn("w:start"), "2")
    else:
        rendered.sections[0].different_first_page_header_footer = False
    assert read_new_outside_page_boxes(source, rendered) is None


def _native_page_text():
    root = OxmlElement("w:txbxContent")
    paragraph = OxmlElement("w:p")
    root.append(paragraph)
    props = OxmlElement("w:pPr")
    paragraph.append(props)
    align, indent = OxmlElement("w:jc"), OxmlElement("w:ind")
    align.set(qn("w:val"), "right")
    indent.set(qn("w:rightChars"), "100")
    indent.set(qn("w:firstLineChars"), "0")
    props.extend([align, indent])

    def leaf(tag, value, attr="val"):
        element = OxmlElement("w:" + tag)
        element.set(qn("w:" + attr), value)
        return element

    atoms = [OxmlElement("w:t"), leaf("fldChar", "begin", "fldCharType"), OxmlElement("w:instrText"),
             leaf("fldChar", "separate", "fldCharType"), OxmlElement("w:t"),
             leaf("fldChar", "end", "fldCharType"), OxmlElement("w:t")]
    atoms[0].text, atoms[2].text, atoms[4].text, atoms[6].text = "— ", " PAGE ", "3", " —"
    for atom in atoms:
        run, run_props, font = OxmlElement("w:r"), OxmlElement("w:rPr"), OxmlElement("w:rFonts")
        for key in ("ascii", "eastAsia", "hAnsi", "cs"):
            font.set(qn("w:" + key), "SimSun")
        run_props.extend([font, leaf("sz", "28"), leaf("szCs", "28"), leaf("b", "0"), leaf("bCs", "0")])
        run.extend([run_props, atom])
        paragraph.append(run)
    expected = {"kind": "default", "indent_side": "right", "indent_chars": 1,
                "font_name": "SimSun", "font_size_pt": 14, "bold": False, "prefix": "— ", "suffix": " —"}
    return root, expected, atoms


def test_native_page_field_is_verified_without_requiring_the_cached_page_number():
    root, expected, atoms = _native_page_text()
    assert _native_box_text(root, expected)
    atoms[4].text = "103"
    assert _native_box_text(root, expected)
    atoms[2].text = " NUMPAGES "
    assert not _native_box_text(root, expected)


@pytest.mark.parametrize("change", ["valid", "wrong_field", "wrong_size", "extra_shape", "unrelated_name"])
def test_legacy_vml_requires_exact_geometry_and_page_field(change):
    from lxml import etree
    from apps.wps.control.native_page_box import _legacy_shape_id

    root, expected, atoms = _native_page_text()
    expected["shape_name"] = "Page field"
    pict = etree.fromstring(b"""
      <w:pict xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"
        xmlns:v="urn:schemas-microsoft-com:vml" xmlns:o="urn:schemas-microsoft-com:office:office">
        <v:shape id="Page field" o:spid="_x0000_s2049" o:spt="202" type="#_x0000_t202" coordsize="21600,21600"
          style="position:absolute;left:0pt;margin-top:0pt;height:144pt;width:144pt;mso-position-horizontal:outside;mso-position-horizontal-relative:margin;mso-wrap-style:none;z-index:251659264;mso-width-relative:page;mso-height-relative:page;"
          filled="f" stroked="f">
          <v:path/><v:fill on="f" focussize="0,0"/><v:stroke on="f"/><v:imagedata o:title=""/>
          <o:lock v:ext="edit" aspectratio="f"/><v:textbox inset="0mm,0mm,0mm,0mm" style="mso-fit-shape-to-text:t;"/>
        </v:shape>
      </w:pict>""")
    pict[0][-1].append(root)
    if change == "wrong_field":
        atoms[2].text = " NUMPAGES "
    if change == "wrong_size":
        pict[0].set("style", pict[0].get("style").replace("width:144pt", "width:145pt"))
    if change == "extra_shape":
        pict.append(etree.Element(pict[0].tag))
    if change == "unrelated_name":
        pict[0].set("id", "something else")
    assert _legacy_shape_id(pict, expected) == ("_x0000_s2049" if change == "valid" else None)


@pytest.mark.parametrize("style", ["dash", "plain", "cn", "cn_total"])
@pytest.mark.parametrize("position", ["outside", "center", "left", "right"])
def test_new_native_page_number_templates_come_only_from_canonical_engine(style, position):
    source, target = Document(), Document()
    apply_page_numbers(target, {
        "style": style, "position": position, "first_page": True,
        "font_name": "SimSun", "font_size_pt": 13.5, "bold": True,
    })
    boxes = read_new_outside_page_boxes(source, target)
    assert [b["kind"] for b in boxes] == (["default", "first", "even"] if position == "outside" else ["default", "first"])
    for box in boxes:
        assert box.get("style", "dash") == style
        assert box.get("position", "outside") == position
        assert box["alignment"] == ({"left": 0, "center": 1, "right": 2}.get(position, 0 if box["kind"] == "even" else 2))
        assert box["indent_chars"] == int(position == "outside")
        assert (box["font_name"], box["font_size_pt"], box["bold"]) == ("SimSun", 13.5, True)
    target.sections[0].first_page_footer._element.find(".//" + qn("w:instrText")).text = " DATE "
    assert read_new_outside_page_boxes(source, target) is None


@pytest.mark.parametrize("mutation", ["font", "mixed_style", "extra", "literal", "wrong_kind"])
def test_plain_page_number_never_takes_over_modified_or_foreign_contents(mutation):
    source, target = Document(), Document()
    apply_page_numbers(target, {"style": "cn_total", "position": "left", "first_page": True})
    footer = target.sections[0].footer
    if mutation == "font":
        footer._element.findall(".//" + qn("w:sz"))[-1].set(qn("w:val"), "42")
    elif mutation == "mixed_style":
        other = Document()
        apply_page_numbers(other, {"style": "plain", "position": "left", "first_page": True})
        footer._element.replace(footer.paragraphs[0]._p, other.sections[0].footer.paragraphs[0]._p)
    elif mutation == "extra":
        footer.add_paragraph("User data")
    elif mutation == "literal":
        footer._element.find(".//" + qn("w:t")).text = "unexpected"
    else:
        source.sections[0].footer.paragraphs[0].text = "User data"
    assert read_new_outside_page_boxes(source, target) is None


def _simulate_native_page_fields(document):
    # Engine exports deliberately uncached fields. A live WPS serialization
    # is expected to include decimal caches and explicit complex-script bold.
    from copy import deepcopy
    section = document.sections[0]
    for footer in (section.footer, section.first_page_footer, section.even_page_footer):
        if footer.is_linked_to_previous:
            continue
        for props in list(footer._element.iter(qn("w:rPr"))):
            if props.find(qn("w:bCs")) is None:
                flag = OxmlElement("w:bCs")
                flag.set(qn("w:val"), "0")
                props.append(flag)
        for marker in list(footer._element.iter(qn("w:fldChar"))):
            if marker.get(qn("w:fldCharType")) != "separate":
                continue
            run = marker.getparent()
            if run.getnext().find(qn("w:t")) is not None:
                continue
            cache = deepcopy(run)
            text = OxmlElement("w:t")
            text.text = "12"
            cache.replace(cache.find(qn("w:fldChar")), text)
            run.addnext(cache)


@pytest.mark.parametrize("style", ["dash", "plain", "cn", "cn_total"])
@pytest.mark.parametrize("position", ["outside", "center", "left", "right"])
def test_only_verified_live_page_fields_and_geometry_pass_readback(style, position):
    from apps.wps.control.native_page_box import verify_native_page_box_parts

    doc = Document()
    apply_page_numbers(doc, {"style": style, "position": position, "first_page": True})
    boxes = read_new_outside_page_boxes(Document(), doc)
    _simulate_native_page_fields(doc)
    assert verify_native_page_box_parts(doc, boxes)
    root = doc.sections[0].first_page_footer._element
    if style == "dash":
        root.xpath(".//*[local-name()='positionH']")[0][0].text = "inside"
    else:
        root.findall(".//" + qn("w:instrText"))[-1].text = " DATE "
    assert not verify_native_page_box_parts(doc, boxes)


def _mark_native_pages(doc, boxes):
    from apps.wps.control.native_page_box import page_marker

    _simulate_native_page_fields(doc)
    section = doc.sections[0]
    for i, box in enumerate(boxes):
        footer = {"default": section.footer, "first": section.first_page_footer, "even": section.even_page_footer}[box["kind"]]
        p = footer.paragraphs[0]._p
        start, end = OxmlElement("w:bookmarkStart"), OxmlElement("w:bookmarkEnd")
        start.set(qn("w:name"), page_marker(box))
        for node in (start, end):
            node.set(qn("w:id"), str(i))
        p.insert(1, start)
        p.insert(2, end)


def _owned_document(style, position="outside", size=14):
    doc = Document()
    doc.add_paragraph("关于开展公共服务核查的通知")
    doc.add_paragraph("请各单位按时提供材料。")
    apply_page_numbers(doc, {"first_page": True, "style": style, "position": position, "font_size_pt": size})
    boxes = read_new_outside_page_boxes(Document(), doc)
    _mark_native_pages(doc, boxes)
    return doc, boxes


@pytest.mark.parametrize("mutation", ["none", "note_text", "note_reference", "unrelated_setting"])
def test_new_modern_page_boxes_only_allow_verified_empty_separator_pair(mutation):
    from copy import deepcopy

    from apps.wps.control.native_format_plan import NativeFormatPlanError, verify_page_box_preservation
    from tests.wps.test_wps_native_format_plan import _new_wps_note_separator_documents

    _, note_fixture, parts = _new_wps_note_separator_documents()
    source = Document()
    actual, boxes = _owned_document("dash")
    for paragraph in actual.paragraphs:
        source.add_paragraph(paragraph.text)
    settings = actual.settings._element
    settings.remove(settings.find(qn("w:updateFields")))
    for kind, part in parts.items():
        prop = qn("w:" + kind + "Pr")
        settings.find(qn("w:compat")).addprevious(deepcopy(note_fixture.settings._element.find(prop)))
        relation, = (rel for rel in note_fixture.part.rels.values() if not rel.is_external and rel.target_part is part)
        actual.part.relate_to(part, relation.reltype)
    if mutation == "note_text":
        parts["footnote"]._blob = parts["footnote"].blob.replace(b"<w:separator/>", b"<w:t>note</w:t><w:separator/>")
    elif mutation == "note_reference":
        reference = OxmlElement("w:footnoteReference")
        reference.set(qn("w:id"), "1")
        actual.paragraphs[0].add_run()._r.append(reference)
    elif mutation == "unrelated_setting":
        settings.find(qn("w:defaultTabStop")).set(qn("w:val"), "900")
    if mutation == "none":
        verify_page_box_preservation(source, actual, boxes)
    else:
        with pytest.raises(NativeFormatPlanError, match="DOCUMENT_SETTINGS_UNSUPPORTED"):
            verify_page_box_preservation(source, actual, boxes)


@pytest.mark.parametrize("style", ["plain", "cn", "cn_total", "dash"])
@pytest.mark.parametrize("position", ["outside", "left", "center", "right"])
def test_refresh_identifies_only_marked_native_page_numbers_after_reopen(tmp_path, style, position):
    from apps.wps.control.native_page_box import read_owned_page_boxes
    from apps.wps.control.native_format_plan import _native_page_boxes, verify_page_box_preservation

    previous, old = _owned_document(style, position, 13)
    previous.save(tmp_path / "before.docx")
    source = Document(tmp_path / "before.docx")
    assert read_owned_page_boxes(source) == old
    target = Document()
    new_style = "dash" if style != "dash" else "cn_total"
    apply_page_numbers(target, {"first_page": True, "style": new_style, "position": position, "font_size_pt": 17})
    boxes = _native_page_boxes(source, target)
    assert [box["replaces"] for box in boxes] == old
    actual, _ = _owned_document(new_style, position, 17)
    actual.save(tmp_path / "after.docx")
    verify_page_box_preservation(source, Document(tmp_path / "after.docx"), boxes)
    assert _native_page_boxes(actual, target) is None


@pytest.mark.parametrize("mutation", [
    "absent", "foreign", "extra", "business", "footer_rule", "extra_field", "restart", "alias", "wrong_story",
    "header", "section", "duplicate", "drawing_text", "literal", "locked", "column_bookmark",
])
def test_manual_or_edited_footer_never_becomes_owned(mutation):
    from apps.wps.control.native_page_box import read_owned_page_boxes
    from apps.wps.control.native_format_plan import _native_page_boxes, needs_existing_footer_preservation

    doc, _ = _owned_document("dash" if mutation == "drawing_text" else "cn")
    section = doc.sections[0]
    p = section.footer.paragraphs[0]
    marker = p._p.find(qn("w:bookmarkStart"))
    if mutation == "locked":
        p._p.find(".//" + qn("w:fldChar")).set(qn("w:fldLock"), "true")
    elif mutation == "column_bookmark":
        marker.set(qn("w:colFirst"), "0")
    elif mutation == "absent":
        p._p.remove(marker)
        p._p.remove(p._p.find(qn("w:bookmarkEnd")))
    elif mutation == "foreign":
        marker.set(qn("w:name"), "manual")
    elif mutation == "extra":
        section.footer.add_paragraph("12345")
    elif mutation == "business":
        p.add_run("业务处室")
    elif mutation == "footer_rule":
        p._p.pPr.append(OxmlElement("w:pBdr"))
    elif mutation == "extra_field":
        p._p.append(OxmlElement("w:fldSimple"))
    elif mutation == "restart":
        section._sectPr.find(qn("w:pgNumType")).set(qn("w:start"), "8")
    elif mutation == "alias":
        refs = section._sectPr.findall(qn("w:footerReference"))
        refs[0].set(qn("r:id"), refs[1].get(qn("r:id")))
    elif mutation == "wrong_story":
        marker.set(qn("w:name"), "DctWpsPN1_even_cn_outside")
    elif mutation == "header":
        section.header.paragraphs[0].text = "手工页眉"
    elif mutation == "section":
        doc.add_section()
    elif mutation == "duplicate":
        from copy import deepcopy
        doc.paragraphs[0]._p.append(deepcopy(marker))
    elif mutation == "literal":
        p.text = "12345"
    elif mutation == "drawing_text":
        p._p.xpath(".//*[local-name()='Choice']")[0].append(OxmlElement("w:t"))
    assert read_owned_page_boxes(doc) is None
    target = Document()
    apply_page_numbers(target, {"first_page": True, "style": "plain"})
    assert _native_page_boxes(doc, target) is None
    if mutation not in {"section", "header"}:
        assert needs_existing_footer_preservation(doc, target)


@pytest.mark.parametrize("style", ["dash", "plain", "cn", "cn_total"])
def test_actual_official_pipeline_plans_only_known_changed_numbers(tmp_path, style):
    from apps.wps.control.format_current_document import format_current_document
    from apps.wps.control.native_format_plan import build_native_format_plan
    from tests.wps.test_wps_native_format_plan import _host

    doc, old = _owned_document(style, size=13)
    src, out = tmp_path / "original.docx", tmp_path / "plan.docx"
    doc.save(src)
    snapshot = _host([p.text for p in doc.paragraphs])
    result = format_current_document(str(src), str(out), recognition_relay=lambda d, _: d,
                                     capture_native_provenance=True, operation_id="owned", log_dir=tmp_path,
                                     request_id="refresh", host_snapshot=snapshot, strict_source_trial=True)
    plan = build_native_format_plan(src, out, result.export_stats, host_snapshot=snapshot,
        document_identity=snapshot["document_identity"], document_revision="footer-revision",
        host_generation=1, enable_verified_page_boxes=True, enable_native_grid=True)
    assert [box["replaces"] for box in plan["page_boxes"]] == old
    assert all(box["font_size_pt"] == 14 for box in plan["page_boxes"])
    assert plan["paragraphs"] and not plan.get("preserve_section_layout")


def test_wps_paragraph_mark_font_is_normal_but_manual_decoration_is_not():
    from copy import deepcopy
    from apps.wps.control.native_page_box import read_owned_page_boxes

    doc, boxes = _owned_document("dash")
    p = doc.sections[0].footer._element.find(".//" + qn("w:txbxContent") + "/" + qn("w:p"))
    mark = deepcopy(p.find(qn("w:r")).find(qn("w:rPr")))
    p.find(qn("w:pPr")).append(mark)
    assert read_owned_page_boxes(doc) == boxes
    mark.append(OxmlElement("w:highlight"))
    assert read_owned_page_boxes(doc) is None


@pytest.mark.parametrize("mutation", ["none", "foreign", "extra", "body", "business", "linked"])
def test_only_exact_page_shape_metadata_can_expire_on_inline_conversion(mutation):
    from types import SimpleNamespace
    from docx.opc.constants import RELATIONSHIP_TYPE as RT
    from apps.wps.control.native_page_box import owned_shape_metadata

    doc, _ = _owned_document("dash")
    shape = doc.sections[0].footer._element.xpath(".//*[local-name()='shape']")[0]
    shape.set("{urn:schemas-microsoft-com:office:office}spid", "_x0000_s1026")
    if mutation == "body":
        doc.add_paragraph("_x0000_s1026")
    ns = "http://www.wps.cn/officeDocument/2013/wpsCustomData"
    custom = "http://schemas.openxmlformats.org/officeDocument/2006/customXml"
    key = "_x0000_s1027" if mutation == "foreign" else "_x0000_s1026"
    extra = "<extra/>" if mutation == "extra" else ""
    schema = "customer-data" if mutation == "business" else ns
    xml = (f'<customData xmlns="{ns}"><customSectProps/><customShpExts>'
           f'<customShpInfo spid="{key}" textRotate="1"/>{extra}</customShpExts></customData>')
    props = (f'<ds:datastoreItem xmlns:ds="{custom}" ds:itemID="{{F9D995FF-8BEE-42A5-B152-134F864DD111}}">'
             f'<ds:schemaRefs><ds:schemaRef ds:uri="{schema}"/></ds:schemaRefs></ds:datastoreItem>')
    prop_part = SimpleNamespace(blob=props.encode(), rels={})
    rel = SimpleNamespace(reltype=RT.CUSTOM_XML_PROPS, target_part=prop_part, is_external=False)
    part = SimpleNamespace(blob=xml.encode(), rels={"rId1": rel})
    if mutation == "linked":
        prop_part.rels["rId2"] = object()
    assert owned_shape_metadata(doc, part) == (mutation == "none")


def _wps_number_in_dash():
    """A pure WPS outside number, one physically anchored PAGE, two XML encodings."""
    from lxml.etree import Element
    from docxtool.document.engine.page_number import _tag

    doc = Document()
    doc.add_paragraph("关于开展公共服务核查的通知")
    doc.add_paragraph("第一项。")
    doc.add_paragraph("近分页的正文。").paragraph_format.page_break_before = True
    section = doc.sections[0]
    source = Document()
    apply_page_numbers(source, {"style": "dash", "position": "outside", "first_page": True})
    _simulate_native_page_fields(source)
    target = section.footer.paragraphs[0]
    run = source.sections[0].footer.paragraphs[0]._p.find(qn("w:r"))
    target._p.append(run)
    numbering = OxmlElement("w:pgNumType")
    numbering.set(qn("w:fmt"), "numberInDash")
    section._sectPr.insert_element_before(numbering, "w:cols")
    doc.settings._element.append(OxmlElement("w:mirrorMargins"))
    shape = run.find(".//" + _tag("v", "shape"))
    shape.set(_tag("o", "spt"), "202")
    shape.set("type", "#_x0000_t202")
    for i, (ns, name) in enumerate([("v", "fill"), ("v", "stroke"), ("v", "imagedata"), ("o", "lock")]):
        e = Element(_tag(ns, name))
        if i < 2:
            e.set("on", "f")
        if i == 2:
            e.set(_tag("o", "title"), "")
        shape.insert(i, e)
    for paragraph in run.iter(qn("w:txbxContent")):
        p = paragraph[0]
        p[0].clear()
        p.remove(p[1])
        p.remove(p[-1])
        p.find(".//" + qn("w:fldChar")).attrib.pop(qn("w:dirty"), None)
        p.find(".//" + qn("w:instrText")).text = r" PAGE  \* MERGEFORMAT "
    return doc


@pytest.mark.parametrize("mutation", [
    "second_section", "first", "restart", "header", "literal", "business", "edge", "different_copy",
    "reserved", "outside_text", "locked", "date", "image", "duplicate", "line", "link", "hidden_text",
    "href", "next_shape", "comment", "geometry", "background_image",
])
def test_wps_legacy_field_never_deletes_mixed_or_ambiguous_content(mutation):
    from copy import deepcopy
    from apps.wps.control.native_page_box import wps_page_field_blocker
    from apps.wps.control.native_format_plan import _native_page_boxes
    from docxtool.document.engine.page_number import _tag
    from docx.opc.constants import RELATIONSHIP_TYPE

    doc = _wps_number_in_dash()
    assert wps_page_field_blocker(doc) is None
    sec = doc.sections[0]
    p = sec.footer.paragraphs[0]
    if mutation == "second_section":
        doc.add_section()
    elif mutation == "first":
        sec.different_first_page_header_footer = True
    elif mutation == "restart":
        sec._sectPr.find(qn("w:pgNumType")).set(qn("w:start"), "8")
    elif mutation == "header":
        sec.header.paragraphs[0].text = "Header"
    elif mutation == "literal":
        p.text = "42"
    elif mutation == "business":
        sec.footer.add_paragraph("business")
    elif mutation == "edge":
        p._p.pPr.append(OxmlElement("w:pBdr"))
    elif mutation == "different_copy":
        list(p._p.iter(qn("w:instrText")))[1].text = " NUMPAGES "
    elif mutation == "reserved":
        b = OxmlElement("w:bookmarkStart")
        b.set(qn("w:name"), "DctWpsPN1_default_dash_outside")
        doc.paragraphs[0]._p.append(b)
    elif mutation == "outside_text":
        p.add_run("1")
    elif mutation == "locked":
        for n in p._p.iter(qn("w:fldChar")):
            n.set(qn("w:fldLock"), "1")
    elif mutation == "date":
        for n in p._p.iter(qn("w:instrText")):
            n.text = " DATE "
    elif mutation == "image":
        next(p._p.iter(_tag("v", "imagedata"))).set(qn("r:id"), "rId1")
    elif mutation == "duplicate":
        p._p.append(deepcopy(p._p[-1]))
    elif mutation == "line":
        next(p._p.iter(_tag("a", "ln"))).clear()
    elif mutation == "link":
        sec.footer.part.relate_to("https://example.invalid", RELATIONSHIP_TYPE.HYPERLINK, is_external=True)
    elif mutation == "hidden_text":
        next(p._p.iter(_tag("mc", "Choice"))).append(OxmlElement("w:t"))
    elif mutation == "background_image":
        next(p._p.iter(_tag("v", "fill"))).set("src", "image")
    elif mutation == "href":
        next(p._p.iter(_tag("v", "shape"))).set("href", "sample")
    elif mutation == "next_shape":
        vml = next(p._p.iter(_tag("v", "shape")))
        vml.set("style", vml.get("style") + "mso-next-textbox:extra;")
    elif mutation == "comment":
        from lxml.etree import Comment
        p._p.append(Comment("foreign"))
    elif mutation == "geometry":
        next(p._p.iter(_tag("a", "prstGeom"))).set("prst", "ellipse")
    assert wps_page_field_blocker(doc)
    out = Document()
    apply_page_numbers(out, {"style": "dash", "first_page": True})
    assert _native_page_boxes(doc, out) is None


@pytest.mark.parametrize("position,style", [("outside", "dash"), ("center", "cn_total"), ("left", "plain"), ("right", "cn")])
def test_wps_native_field_migration_uses_engine_slots_and_requires_decimal_readback(position, style):
    from apps.wps.control.native_format_plan import _native_page_boxes, verify_page_box_preservation, NativeFormatPlanError
    from apps.wps.control.native_page_box import read_owned_page_boxes

    source = _wps_number_in_dash()
    out = Document()
    apply_page_numbers(out, {"first_page": True, "style": style, "position": position, "font_size_pt": 17})
    boxes = _native_page_boxes(source, out)
    assert boxes[0]["wps_number_in_dash"] is True
    assert all(box["font_size_pt"] == 17 for box in boxes)
    assert [box["kind"] for box in boxes] == ["default", "first"] + (["even"] if position == "outside" else [])
    actual = _wps_number_in_dash()
    sec = actual.sections[0]
    sec.footer._element.remove(sec.footer._element[0])
    sec.footer.add_paragraph(style="Footer")
    apply_page_numbers(actual, {"first_page": True, "style": style, "position": position, "font_size_pt": 17})
    # Engine exports updateFields; in-place WPS retains the source settings.
    actual.settings._element.remove(actual.settings._element.find(qn("w:updateFields")))
    _mark_native_pages(actual, boxes)
    assert read_owned_page_boxes(actual)
    assert not _native_page_boxes(actual, out)
    verify_page_box_preservation(source, actual, boxes)
    sec._sectPr.find(qn("w:pgNumType")).set(qn("w:fmt"), "numberInDash")
    with pytest.raises(NativeFormatPlanError):
        verify_page_box_preservation(source, actual, boxes)


def test_wps_native_field_official_route_and_safe_page_selection(tmp_path):
    from apps.wps.control.format_current_document import format_current_document
    from apps.wps.control.native_format_plan import build_native_format_plan
    from tests.wps.test_wps_native_format_plan import _host

    doc = _wps_number_in_dash()
    src, out = tmp_path / "source.docx", tmp_path / "target.docx"
    doc.save(src)
    before = src.read_bytes()
    snapshot = _host([p.text for p in doc.paragraphs])
    for scope in (None, [1]):
        result = format_current_document(str(src), str(out), recognition_relay=lambda d, _: d,
                                         capture_native_provenance=True, operation_id="field", log_dir=tmp_path,
                                         request_id="refresh", host_snapshot=snapshot, strict_source_trial=True,
                                         selected_host_paragraph_indexes=scope)
        plan = build_native_format_plan(src, out, result.export_stats, host_snapshot=snapshot,
            document_identity=snapshot["document_identity"], document_revision="field-revision",
            host_generation=1, enable_verified_page_boxes=True, enable_native_grid=True,
            selected_host_paragraph_indexes=scope)
        if scope is None:
            assert len(plan["page_boxes"]) == 3
            assert plan["page_boxes"][0]["wps_number_in_dash"] is True
            assert all(box["font_size_pt"] == 14 for box in plan["page_boxes"])
        else:
            assert not plan.get("page_boxes") and not plan["sections"]
        assert src.read_bytes() == before
