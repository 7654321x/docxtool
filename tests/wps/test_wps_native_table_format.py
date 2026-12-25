"""WPS table plan: actual Engine output, immutable anchors and scoped readback."""
from copy import deepcopy
from io import BytesIO
import json

import pytest
from docx import Document
from docx.oxml.ns import qn

from apps.wps.control.format_current_document import format_current_document
from apps.wps.control.native_format_plan import (
    NativeFormatPlanError, _body_topology, _host_rows, _style_map,
    build_native_format_plan, verify_protected_attachment_breaks,
)
from apps.wps.control.native_table_format import TableFormatError, build_table_plan
from docxtool.document.engine.table import format_tables
from docxtool.document.source_tape import utf16_length
from tests.wps.support.wps_app_support import _snapshot, load_active_format_profile


def _source():
    doc = Document()
    doc.add_paragraph("关于核对工作情况的通知")
    table = doc.add_table(rows=2, cols=2)
    for cell, value in zip(table._cells, ("序号", "项目😀", "123.5", "核查情况" * 7)):
        cell.text = value
    return doc


def _host(doc):
    snapshot = _snapshot(doc.paragraphs[0].text)
    rows = snapshot["paragraphs"]
    rows[0].update(range_start=0, range_end=utf16_length(doc.paragraphs[0].text) + 1)
    for index, paragraph in enumerate(doc.paragraphs[1:], 1):
        start = rows[-1]["range_end"]
        image = bool(paragraph._p.xpath(".//wp:inline"))
        raw = paragraph.text + ("/" if image else "")
        rows.append(dict(rows[0], raw_text=raw, range_start=start, host_paragraph_index=index,
                         story_paragraph_index=index, host_paragraph_id=f"main:{index:06d}",
                         range_end=start + utf16_length(raw) + 1))
        if image:
            rows[-1]["inline_picture_offsets"] = [utf16_length(paragraph.text)]
    for table in doc.tables:
        for tr in table._tbl.tr_lst:
            for p in [*tr.iter(qn("w:p")), None]:
                start = rows[-1]["range_end"]
                text = "" if p is None else p.text
                index = len(rows)
                rows.append(dict(rows[0], is_in_table=True, raw_text=text, range_start=start,
                                 host_paragraph_id=f"main:{index:06d}", story_paragraph_index=index,
                                 host_paragraph_index=index, is_table_row_end=p is None,
                                 range_end=start + utf16_length(text) + (1 if p is None else 2)))
    return snapshot


@pytest.mark.parametrize("settings", [
    {"header_repeat": True}, {"header_bold": True, "header_repeat": False},
    {"smart_alignment": True}, {"width_pct": 87.5}, {"cell_margin_cm": 0.1},
    {"cell_margin_cm": 0}, {"header_repeat": True, "header_bold": True, "width_pct": 85,
                            "smart_alignment": True, "cell_margin_cm": 0},
])
def test_wps_table_settings_through_authoritative_engine(tmp_path, settings):
    doc = _source()
    src, out = tmp_path / "input.docx", tmp_path / "reference.docx"
    doc.save(src)
    before = src.read_bytes()
    snapshot = _host(doc)
    config = deepcopy(load_active_format_profile()["format_config"])
    config["page_number"]["enabled"] = False
    config["table_format"] = {"enabled": True, **settings}
    rendered = format_current_document(
        str(src), str(out), operation_id="table-test", request_id="table-test", log_dir=tmp_path,
        format_config=config, recognition_relay=lambda doc, _kind: doc,
        host_snapshot=snapshot, capture_native_provenance=True, strict_source_trial=True,
    )
    context = dict(host_snapshot=snapshot, document_identity=snapshot["document_identity"],
                   document_revision="flat-opc-revision", host_generation=1,
                   enable_verified_page_boxes=True, enable_native_grid=True)
    plan = build_native_format_plan(src, out, rendered.export_stats, table_format=config["table_format"], **context)
    cleanup = build_native_format_plan(src, out, rendered.export_stats, table_format=config["table_format"],
                                       enable_direct_cleanup=True, **context)
    assert cleanup["tables"] == plan["tables"]
    assert all(not snapshot["paragraphs"][row["host_paragraph_index"]]["is_in_table"] for row in cleanup["paragraphs"])
    table, = plan["tables"]
    assert table["table_index"] == 0 and "项目" not in json.dumps(table, ensure_ascii=False)
    assert table.get("width_pct") == settings.get("width_pct")
    assert table.get("header_repeat", False) == settings.get("header_repeat", False)
    assert bool(Document(out).tables[0]._tbl.xpath(".//w:tblHeader")) == settings.get("header_repeat", False)
    if "cell_margin_cm" in settings:
        value = 2.85 if settings["cell_margin_cm"] else 0
        assert table["padding_pt"] == dict.fromkeys(("top", "bottom", "left", "right"), value)
    cells = table.get("paragraphs", [])
    if settings.get("header_bold"):
        assert [op["host_paragraph_index"] for op in cells if op.get("bold")] == [1, 2]
        assert cells[1]["text_length_utf16"] == 4
    if settings.get("smart_alignment"):
        assert [op["alignment"] for op in cells] == [1, 1, 2, 0]
        assert [op["host_paragraph_index"] for op in cells] == [1, 2, 4, 5]
    assert src.read_bytes() == before
    for extra in ({}, {"selected_host_paragraph_indexes": [0], "table_format": config["table_format"]}):
        with pytest.raises(NativeFormatPlanError, match="PROTECTED_STRUCTURE_CHANGED"):
            build_native_format_plan(src, out, rendered.export_stats, **extra, **context)


def _clone(doc):
    data = BytesIO()
    doc.save(data)
    return Document(data)


def _plan():
    doc = _source()
    host = _host(doc)
    _host_rows(host, doc)
    actual = _clone(doc)
    format_tables(actual, {"width_pct": 91, "cell_margin_cm": 0, "header": {"repeat": True, "bold": True},
                           "smart_alignment": True})
    settings = dict(enabled=True, width_pct=91, cell_margin_cm=0, smart_alignment=True,
                    header_repeat=True, header_bold=True)
    result = build_table_plan(doc, actual, host, settings)
    return doc, actual, result


@pytest.mark.parametrize("fault", ["cell_text", "body_bold", "width", "header", "padding", "missing", "merged", "alias"])
def test_table_readback_requires_exact_approved_projection(fault):
    src, actual, tables = _plan()
    verify_protected_attachment_breaks(src, actual, (), tables=tables)
    table = actual.tables[0]
    if fault == "cell_text":
        table.cell(0, 0).text = "额外修改"
    elif fault == "body_bold":
        table.cell(1, 0).paragraphs[0].runs[0].bold = True
    elif fault == "width":
        format_tables(actual, {"width_pct": 80})
    elif fault == "header":
        table._tbl.xpath(".//w:tblHeader")[0].set(qn("w:val"), "false")
    elif fault == "padding":
        format_tables(actual, {"cell_margin_cm": 0.15})
    elif fault == "missing":
        actual = _clone(src)
    elif fault == "merged":
        table.cell(1, 0).merge(table.cell(1, 1))
    else:
        table.cell(1, 1).paragraphs[0].style = "Heading 1"
    with pytest.raises(NativeFormatPlanError, match="TABLE_PROPERTY_UNSUPPORTED|PROTECTED_STRUCTURE_CHANGED"):
        verify_protected_attachment_breaks(src, actual, (), tables=tables)


def test_nested_and_merged_not_silently_accepted_or_unconditionally_blocked():
    for nested in (True, False):
        doc = _source()
        if nested:
            doc.tables[0].cell(1, 0).add_table(rows=1, cols=1).cell(0, 0).text = "内容"
        else:
            doc.tables[0].cell(1, 0).merge(doc.tables[0].cell(1, 1))
        host = _host(doc)
        actual = _clone(doc)
        assert build_table_plan(doc, actual, host, {"enabled": True}) == []
        _body_topology(doc, actual, _style_map(doc), _style_map(actual))
        format_tables(actual, {"smart_alignment": True})
        with pytest.raises(TableFormatError) as exc:
            build_table_plan(doc, actual, host, {"enabled": True, "smart_alignment": True})
        assert exc.value.evidence["table_index"] == 0
        assert exc.value.evidence["property_name"] == ("nested_table" if nested else "merged_cell")


@pytest.mark.parametrize("enabled,table_scope", [(False, True), (True, False), (True, True)])
def test_table_line_break_has_an_independent_scope(tmp_path, enabled, table_scope):
    doc = _source()
    source, out = tmp_path / "body.docx", tmp_path / "reference.docx"
    doc.save(source)
    host = _host(doc)
    config = deepcopy(load_active_format_profile()["format_config"])
    config["page_number"]["enabled"] = False
    config["table_format"] = {"enabled": False, "header_bold": True}
    options = {"enabled": enabled, "scope": {"body": False, "tables": table_scope}}
    config["chinese_line_break"] = options
    result = format_current_document(
        str(source), str(out), operation_id="break-test", request_id="break-test", log_dir=tmp_path,
        format_config=config, recognition_relay=lambda doc, _kind: doc,
        host_snapshot=host, capture_native_provenance=True, strict_source_trial=True,
    )
    plan = build_native_format_plan(
        source, out, result.export_stats, host_snapshot=host, host_generation=1,
        document_identity=host["document_identity"], document_revision="flat-opc-revision",
        enable_verified_page_boxes=True, enable_native_grid=True, table_format=config["table_format"],
        chinese_line_break=options,
    )
    if enabled and table_scope:
        cells = plan["tables"][0]["paragraphs"]
        assert len(cells) == 4
        assert all(cell["far_east_line_break"] is True and cell["hanging_punctuation"] is False
                   and "alignment" not in cell and "bold" not in cell for cell in cells)
    else:
        assert "tables" not in plan


def test_table_grid_footer_one_profile_and_one_structural_proof(tmp_path):
    from apps.wps.control.native_format_plan import verify_page_box_preservation
    from docxtool.document.engine.page_number import apply_page_numbers
    from scripts.wps_native_background_verify import read_verification_profile
    from tests.wps.test_wps_native_page_box import _simulate_native_page_fields

    config = deepcopy(load_active_format_profile()["format_config"])
    config["page"].update(grid_alignment="文字对齐字符网络", lines_per_page=24, chars_per_line=30, line_spacing_pt=26)
    config["page_number"].update(enabled=True, position="center", font_size_pt=12.5, style="plain")
    config["table_format"].update(enabled=True, cell_margin_cm=0, width_pct=87.5,
                                  smart_alignment=True, header_repeat=True, header_bold=True)
    profile_path = tmp_path / "table-profile.json"
    profile_path.write_text(json.dumps(config), encoding="utf-8")
    doc = _source()
    host = _host(doc)
    source, out = tmp_path / "table-origin.docx", tmp_path / "table-target.docx"
    doc.save(source)
    plans = []
    for profile in (config, read_verification_profile(profile_path)):
        result = format_current_document(
            str(source), str(out), operation_id="table-mix", request_id="table-mix", log_dir=tmp_path,
            format_config=profile, recognition_relay=lambda data, _kind: data,
            host_snapshot=host, capture_native_provenance=True, strict_source_trial=True,
        )
        plans.append(build_native_format_plan(
            source, out, result.export_stats, host_snapshot=host, host_generation=1,
            document_identity=host["document_identity"], document_revision="flat-opc-revision",
            enable_verified_page_boxes=True, enable_native_grid=True, table_format=profile["table_format"],
            chinese_line_break=profile.get("chinese_line_break"),
        ))
    plan, background = plans
    assert plan == background
    assert plan["tables"][0]["width_pct"] == 87.5
    assert plan["sections"][0]["text_grid"]["lines"] == 24
    assert plan["sections"][0]["text_grid"]["chars"] == 30
    assert len(plan["page_boxes"]) == 2
    assert all(box["style"] == "plain" and box["position"] == "center" and box["font_size_pt"] == 12.5
               for box in plan["page_boxes"])

    # Simulate only the planned XML fields, keeping the source's original
    # relationships/settings. Never accept the Engine output as a live snapshot.
    actual = Document(source)
    format_tables(actual, {"width_pct": 87.5, "cell_margin_cm": 0, "header": {"repeat": True, "bold": True},
                           "smart_alignment": True})
    apply_page_numbers(actual, config["page_number"])
    # The Engine sets updateFields for on-disk exports; the native PAGE setter
    # does not own that document setting. Keep the source policy in this mock.
    settings = actual.settings._element
    assert doc.settings._element.find(qn("w:updateFields")) is None
    settings.remove(settings.find(qn("w:updateFields")))
    _simulate_native_page_fields(actual)
    section = actual.sections[0]._sectPr
    grid = Document(out).sections[0]._sectPr.find(qn("w:docGrid"))
    section.replace(section.find(qn("w:docGrid")), deepcopy(grid))

    def verify():
        verify_page_box_preservation(doc, actual, plan["page_boxes"], formatted_sections=plan["sections"],
                                     tables=plan["tables"])

    verify()
    actual.tables[0].cell(0, 1).text = "正文意外改动"
    with pytest.raises(NativeFormatPlanError, match="TABLE_PROPERTY_UNSUPPORTED|PROTECTED_STRUCTURE_CHANGED"):
        verify()


def test_repeated_table_format_allows_only_equivalent_boolean_spellings():
    doc = _source()
    table_settings = {"header": {"repeat": True, "bold": True}}
    format_tables(doc, table_settings)
    # Existing WPS/Word documents may use implicit true for tblHeader and
    # explicit true for bold, while the Engine serializes these the other way.
    doc.tables[0]._tbl.xpath(".//w:tblHeader")[0].attrib.clear()
    for flag in doc.tables[0]._tbl.xpath(".//w:b"):
        flag.set(qn("w:val"), "1")
    target = _clone(doc)
    format_tables(target, table_settings)
    tables = build_table_plan(doc, target, _host(doc), {"enabled": True, "header_repeat": True, "header_bold": True})
    _body_topology(doc, target, _style_map(doc), _style_map(target), tables=tables)
    verify_protected_attachment_breaks(doc, _clone(doc), (), tables=tables)
    target.tables[0]._tbl.xpath(".//w:b")[0].set(qn("w:val"), "false")
    with pytest.raises(NativeFormatPlanError, match="TABLE_PROPERTY_UNSUPPORTED"):
        verify_protected_attachment_breaks(doc, target, (), tables=tables)


def _simple_grid_case(width_pct, margin_cm, columns):
    from docx.oxml import OxmlElement

    source = _source()
    sec = source.sections[0]._sectPr
    sec.find(qn("w:pgSz")).set(qn("w:w"), "11906")
    sec.find(qn("w:cols")).set(qn("w:num"), "1")
    margins = sec.find(qn("w:pgMar"))
    for key, value in (("left", "1800"), ("right", "1800"), ("gutter", "0")):
        margins.set(qn("w:" + key), value)
    table = source.tables[0]
    table.autofit = True
    format_tables(source, {"indent_cm": 0, "cell_margins_cm": {
        "top": 0, "left": 108 / 567, "right": 108 / 567, "bottom": 0,
    }})
    for node in table._tbl.xpath("./w:tblGrid/w:gridCol | .//w:tcW"):
        node.set(qn("w:w"), "4153")
    # Mirror WPS's measured w:w, w:type order, not the Engine's creation order.
    for edge in table._tbl.xpath("./w:tblPr/w:tblCellMar/*"):
        edge.set(qn("w:type"), edge.attrib.pop(qn("w:type")))
    for row in table._tbl.tr_lst:
        exc = OxmlElement("w:tblPrEx")
        exc.append(deepcopy(table._tbl.tblPr.find(qn("w:tblCellMar"))))
        row.insert(0, exc)

    profile = {"enabled": True, "width_pct": width_pct, "cell_margin_cm": margin_cm}
    rendered = _clone(source)
    format_tables(rendered, profile)
    plan = build_table_plan(source, rendered, _host(source), profile)
    sections = [{"section_index": 0, "format": {
        "PageWidth": 595.3, "LeftMargin": 79.4, "RightMargin": 73.7, "Gutter": 0,
    }}]
    actual = _clone(rendered)
    mar = actual.sections[0]._sectPr.find(qn("w:pgMar"))
    mar.set(qn("w:left"), "1588")
    mar.set(qn("w:right"), "1474")
    tbl = actual.tables[0]._tbl
    for c, w in zip(tbl.xpath("./w:tblGrid/w:gridCol"), columns):
        c.set(qn("w:w"), str(w))
    for field in tbl.xpath("./w:tr/w:tblPrEx/w:tblCellMar"):
        field.getparent().replace(field, deepcopy(tbl.tblPr.find(qn("w:tblCellMar"))))
    return source, actual, plan, sections


@pytest.mark.parametrize("pct,margin,columns", [(87.5, 0, (3869, 3870)), (90, 0.1, (4031, 4031))])
def test_wps_grid_reflow_is_derived_from_section_percentage_and_projected_cell_margins(pct, margin, columns):
    source, actual, plan, sections = _simple_grid_case(pct, margin, columns)
    originals = [doc.tables[0]._tbl.xml for doc in (source, actual)]
    _body_topology(source, actual, _style_map(source), _style_map(actual), live_wps=True,
                   tables=plan, formatted_sections=sections)
    assert originals == [doc.tables[0]._tbl.xml for doc in (source, actual)]
    # No special equivalence during source -> Engine planning.
    with pytest.raises(NativeFormatPlanError, match="PROTECTED_STRUCTURE_CHANGED"):
        _body_topology(source, actual, _style_map(source), _style_map(actual),
                       tables=plan, formatted_sections=sections)


@pytest.mark.parametrize("fault", [
    "ratio", "width", "column_attr", "tcw", "margin", "old_override", "missing_margin",
    "merged", "font", "text", "changed_page", "no_plan", "no_section", "no_padding", "no_percentage",
])
def test_grid_projection_never_normalizes_unplanned_mutations(fault):
    source, actual, plan, sections = _simple_grid_case(87.5, 0, (3869, 3870))
    tbl = actual.tables[0]
    cols = tbl._tbl.xpath("./w:tblGrid/w:gridCol")
    if fault == "ratio":
        cols[0].set(qn("w:w"), "3870")
        cols[1].set(qn("w:w"), "3869")
    elif fault == "width":
        cols[1].set(qn("w:w"), "3871")
    elif fault == "column_attr":
        cols[1].set(qn("w:type"), "dxa")
    elif fault == "tcw":
        tbl._tbl.xpath(".//w:tcW")[0].set(qn("w:w"), "4154")
    elif fault == "margin":
        tbl._tbl.xpath("./w:tr/w:tblPrEx/w:tblCellMar/w:left")[0].set(qn("w:w"), "108")
    elif fault == "old_override":
        source.tables[0]._tbl.xpath("./w:tr/w:tblPrEx/w:tblCellMar/w:left")[0].set(qn("w:w"), "107")
    elif fault == "missing_margin":
        cell_mar = tbl._tbl.xpath("./w:tr/w:tblPrEx/w:tblCellMar")[0]
        cell_mar.remove(cell_mar[0])
    elif fault == "merged":
        tbl.cell(0, 0).merge(tbl.cell(0, 1))
    elif fault == "font":
        tbl.cell(1, 0).paragraphs[0].runs[0].italic = True
    elif fault == "text":
        tbl.cell(1, 0).text += "变更"
    elif fault == "changed_page":
        actual.sections[0]._sectPr.find(qn("w:pgMar")).set(qn("w:left"), "1587")
    elif fault == "no_plan":
        plan.clear()
    elif fault == "no_section":
        sections.clear()
    elif fault == "no_padding":
        del plan[0]["padding_pt"]
    else:
        del plan[0]["width_pct"]
    with pytest.raises(NativeFormatPlanError, match="PROTECTED_STRUCTURE_CHANGED|TABLE_PROPERTY_UNSUPPORTED"):
        _body_topology(source, actual, _style_map(source), _style_map(actual),
                       live_wps=True, tables=plan, formatted_sections=sections)

def _render_protected(doc, tmp_path, *, format_table=False):
    src, out = tmp_path / "input.docx", tmp_path / "reference.docx"
    doc.save(src)
    snapshot = _host(doc)
    config = deepcopy(load_active_format_profile()["format_config"])
    config["page_number"]["enabled"] = False
    config["table_format"] = {"enabled": format_table, "smart_alignment": format_table}
    rendered = format_current_document(
        str(src), str(out), operation_id="protected", request_id="protected", log_dir=tmp_path,
        format_config=config, recognition_relay=lambda doc, _kind: doc, host_snapshot=snapshot,
        capture_native_provenance=True, strict_source_trial=True,
    )
    evidence = []
    plan = build_native_format_plan(
        src, out, rendered.export_stats, host_snapshot=snapshot, document_identity=snapshot["document_identity"],
        document_revision="flat-opc-revision", host_generation=1, enable_verified_page_boxes=True,
        enable_native_grid=True, table_format=config["table_format"], preservation_log=evidence,
    )
    return plan, evidence


@pytest.mark.parametrize("tag,label", [
    ("bookmarkEnd", "bookmark_end"), ("commentRangeEnd", "comment_end"),
    ("proofErr", "proofing"), (None, None),
])
def test_terminal_table_after_31_paragraphs_leaves_original_marker_at_its_position(tmp_path, tag, label):
    from docx.oxml import OxmlElement
    from apps.wps.control.logging_adapter import sanitize_wps_log_fields

    doc = _source()
    for index in range(30):
        doc.tables[0]._tbl.addprevious(doc.add_paragraph(f"第{index+1}项业务情况。")._p)
    if tag:
        marker = OxmlElement("w:" + tag)
        marker.set(qn("w:type" if tag == "proofErr" else "w:id"), "spellEnd" if tag == "proofErr" else "42")
        doc.tables[0]._tbl.addnext(marker)
    plan, evidence = _render_protected(doc, tmp_path, format_table=True)
    assert len(plan["paragraphs"]) == 31
    assert plan["tables"][0]["table_index"] == 0
    if not tag:
        assert not plan.get("preserve_body_objects") and not evidence
        return
    assert plan["preserve_body_objects"]
    assert evidence == [{
        "property_origin": "body_topology", "property_action": "preserve_marker",
        "block_index": 32, "expected_count": 33, "observed_count": 32,
        "expected_part": label, "observed_part": "end", "previous_part": "table", "next_part": "end",
    }]
    assert sanitize_wps_log_fields(evidence[0]) == evidence[0]
    verify_protected_attachment_breaks(doc, _clone(doc), ())
    for action in ("move", "remove", "change"):
        edited = _clone(doc)
        last = edited.tables[0]._tbl.getnext()
        if action == "move":
            edited.tables[0]._tbl.addprevious(last)
        elif action == "remove":
            last.getparent().remove(last)
        else:
            last.set(qn("w:id"), "43")
        with pytest.raises(NativeFormatPlanError, match="STRUCTURE_CHANGED"):
            verify_protected_attachment_breaks(doc, edited, ())


@pytest.mark.parametrize("tag", ["customXml", "sdt", "bookmarkEnd"])
def test_wrapped_content_is_not_a_projectable_boundary_marker(tag):
    from docx.oxml import OxmlElement
    doc = _source()
    out = _clone(doc)
    wrapper = OxmlElement("w:" + tag)
    wrapper.append(deepcopy(doc.tables[0]._tbl))
    doc.tables[0]._tbl.addnext(wrapper)
    with pytest.raises(NativeFormatPlanError, match="STRUCTURE_CHANGED"):
        _body_topology(doc, out, _style_map(doc), _style_map(out), preservation=[])


def test_unbindable_merged_table_preserved_and_next_table_still_formatted(tmp_path):
    doc = _source()
    doc.tables[0].cell(1, 0).merge(doc.tables[0].cell(1, 1))
    doc.tables[0]._tbl.addnext(deepcopy(_source().tables[0]._tbl))
    plan, evidence = _render_protected(doc, tmp_path, format_table=True)
    assert plan["paragraphs"] and plan["preserve_body_objects"]
    assert [item["table_index"] for item in plan["tables"]] == [1]
    assert evidence[0]["table_index"] == 0
    edited = _clone(doc)
    edited.tables[0].cell(0, 0).text = "modified"
    with pytest.raises(NativeFormatPlanError, match="PROTECTED_STRUCTURE_CHANGED"):
        verify_protected_attachment_breaks(doc, edited, ())


def test_inline_picture_remains_in_place_while_adjacent_paragraphs_and_table_are_planned(tmp_path):
    from base64 import b64decode

    doc = _source()
    p = doc.add_paragraph("A/B")
    png = b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAA"
                    "DUlEQVR42mP8z8DwHwAFgAI/ScLbtAAAAABJRU5ErkJggg==")
    p.add_run().add_picture(BytesIO(png))
    doc.tables[0]._tbl.addprevious(p._p)
    doc.tables[0]._tbl.addprevious(doc.add_paragraph("Body text.")._p)
    plan, evidence = _render_protected(doc, tmp_path, format_table=True)
    assert [item["source_index"] for item in plan["paragraphs"]] == [0, 2]
    assert plan["preserve_body_objects"] and plan["tables"][0]["table_index"] == 0
    assert evidence[0]["property_action"] == "preserve_drawing"
    verify_protected_attachment_breaks(doc, _clone(doc), ())
    edited = _clone(doc)
    edited.paragraphs[1]._p.remove(edited.paragraphs[1].runs[-1]._r)
    with pytest.raises(NativeFormatPlanError, match="PROTECTED_RANGE"):
        verify_protected_attachment_breaks(doc, edited, ())


def test_paired_bookmarks_surrounding_table_do_not_advance_host_indexes(tmp_path):
    from docx.oxml import OxmlElement

    doc = _source()
    table = doc.tables[0]._tbl
    start, end = OxmlElement("w:bookmarkStart"), OxmlElement("w:bookmarkEnd")
    start.set(qn("w:id"), "42")
    start.set(qn("w:name"), "PrivateLabel")
    end.set(qn("w:id"), "42")
    table.addprevious(start)
    table.addnext(end)
    plan, evidence = _render_protected(doc, tmp_path, format_table=True)
    assert [entry["expected_part"] for entry in evidence] == ["bookmark_start", "bookmark_end"]
    assert [p["host_paragraph_index"] for p in plan["paragraphs"]] == [0]
    assert plan["tables"][0]["table_index"] == 0
    assert "PrivateLabel" not in json.dumps([plan, evidence])
    verify_protected_attachment_breaks(doc, _clone(doc), (), preserve_body_objects=True)
