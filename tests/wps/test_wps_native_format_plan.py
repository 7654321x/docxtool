"""Contract tests with the authoritative Engine (no WPS property/COM probes)."""

from base64 import b64decode
from collections import Counter
from hashlib import sha256
from io import BytesIO
from types import SimpleNamespace

import pytest
from docx import Document
from docx.enum.section import WD_SECTION
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Pt, RGBColor

from apps.wps.control.format_current_document import format_current_document
from apps.wps.control.native_format_plan import (
    NativeFormatPlanError, _contextual_spacing_effectively_off, _contextual_spacing_is_off, _default_page_break, _empty_note_separators_signature, _ends_body_after_table,
    _font_table_growth_only, _font_values, _host_rows,
    _paragraph_plan, _paragraph_values, _section_operations, _settings_for_native_verification, _style_map,
    _style_record,
    build_native_format_plan, native_planned_font_names, verify_protected_attachment_breaks,
    verify_source_paragraph_layout,
)
from docxtool.document.engine.render_provenance import RENDERED_PACKAGE_DIGEST, TRACE_KEY, package_digest
from docxtool.document.source_tape import utf16_length
from tests.wps.support.wps_app_support import _snapshot


def _host(texts):
    snapshot = _snapshot(texts[0])
    row = snapshot["paragraphs"][0]
    snapshot["paragraphs"] = []
    pos = 0
    for index, text in enumerate(texts):
        end = pos + utf16_length(text) + 1
        snapshot["paragraphs"].append(dict(row, raw_text=text,
            host_paragraph_id=f"main:{index:06d}", host_paragraph_index=index,
            story_paragraph_index=index, range_start=pos, range_end=end))
        pos = end
    return snapshot


@pytest.mark.parametrize("variant", ["measured", "different-marker", "different-span", "foreign-group"])
def test_host_binding_accepts_only_the_measured_legacy_star_separator(tmp_path, variant):
    from apps.wps.control.add_letterhead import add_letterhead_to_document

    base, marked = tmp_path / "base.docx", tmp_path / "marked.docx"
    doc = Document()
    doc.add_paragraph("Original body")
    doc.save(base)
    add_letterhead_to_document(str(base), str(marked), {
        "mark_text": "\u9a8c\u6536\u673a\u5173\u6587\u4ef6",
        "document_number": "\u9a8c\u30142026\u30151\u53f7",
        "separator_style": "star",
    }, operation_id="native-unit", log_dir=tmp_path)
    doc = Document(marked)
    texts = [p.text for p in doc.paragraphs]
    index = next(i for i, p in enumerate(doc.paragraphs) if p.style.style_id == "DCT-LetterheadSeparator")
    texts[index] = "\x01\x15" if variant != "different-marker" else "\x01\x14"
    snapshot = _host(texts)
    rows = snapshot["paragraphs"]
    extra = (29 if variant == "different-span" else 28) - 3
    rows[index]["range_end"] += extra
    for row in rows[index + 1:]:
        row["range_start"] += extra
        row["range_end"] += extra
    if variant == "foreign-group":
        next(doc.paragraphs[index]._p.iter("{urn:schemas-microsoft-com:vml}group")).set("id", "unmanaged")
    if variant == "measured":
        assert _host_rows(snapshot, doc)[index]["range_end"] - rows[index]["range_start"] == 28
    else:
        with pytest.raises(NativeFormatPlanError, match="SOURCE_MAPPING"):
            _host_rows(snapshot, doc)


def _render(tmp_path, texts=("普通正文内容。", "这是本次测试的第二段正文。"), *,
            selected=(1,), capture=True, edit=None, strict=False, host_texts=None, preserve_sections=False):
    src, output = tmp_path / "input.docx", tmp_path / "rendered.docx"
    doc = Document()
    for text in texts:
        doc.add_paragraph(text)
    if edit is not None:
        edit(doc)
    doc.save(src)
    snapshot = _host(texts if host_texts is None else host_texts)
    if preserve_sections:
        for row in snapshot["paragraphs"]:
            if row["raw_text"].endswith("\f"):
                row["range_end"] -= 1
                for next_row in snapshot["paragraphs"][row["host_paragraph_index"] + 1:]:
                    next_row["range_start"] -= 1
                    next_row["range_end"] -= 1
                break
    indexes = list(selected) if selected is not None else None
    result = format_current_document(str(src), str(output), operation_id="native-unit",
        log_dir=tmp_path, request_id="test-prepare", host_snapshot=snapshot,
        selected_host_paragraph_indexes=indexes, capture_native_provenance=capture,
        strict_source_trial=strict, preserve_native_section_layout=preserve_sections,
        recognition_relay=lambda doc, _kind: doc)
    return src, output, result.export_stats, {
        "host_snapshot": snapshot, "document_identity": snapshot["document_identity"],
        "document_revision": "flat-opc-revision", "host_generation": 1,
        "selected_host_paragraph_indexes": indexes,
    }


@pytest.mark.parametrize("multiple", ["276", "300", "600"])
def test_source_fractional_spacing_records_rule_but_does_not_invent_com_points(multiple):
    ppr = OxmlElement("w:pPr")
    spacing = OxmlElement("w:spacing")
    spacing.set(qn("w:lineRule"), "auto")
    spacing.set(qn("w:line"), multiple)
    spacing.set(qn("w:before"), "100")
    spacing.set(qn("w:after"), "180")
    ppr.append(spacing)
    old = {"SpaceBefore": 5, "SpaceAfter": 9, "LineSpacingRule": 5}
    assert _paragraph_values(ppr, source_direct=True) == old
    assert _paragraph_values(ppr, source_reference=True) == old
    # Fractional layout in an Engine target still needs a representable
    # native operation; old source values grant no target-write permission.
    with pytest.raises(NativeFormatPlanError, match="PROPERTY_UNSUPPORTED") as err:
        _paragraph_values(ppr)
    assert err.value.evidence["property_name"] == "spacing"
    assert err.value.evidence["failure_reason"] == "unsupported_auto_line_spacing"


def test_hyperlink_protection_is_recorded_only_for_an_equivalent_source(tmp_path):
    from scripts.wps_native_background_verify import WriteCoverage

    def add_link(doc):
        paragraph = doc.paragraphs[1]
        link = OxmlElement("w:hyperlink")
        link.set(qn("w:anchor"), "private_anchor")
        link.append(paragraph.runs[0]._r)
        paragraph._p.append(link)

    src, out, stats, ctx = _render(tmp_path, ("标题", "查看附件", "请各单位落实相关要求。"),
                                   selected=None, edit=add_link, strict=True)
    ctx.update(enable_verified_page_boxes=True, enable_native_grid=True)
    evidence = []
    plan = build_native_format_plan(src, out, stats, **ctx, preservation_log=evidence)
    counts = WriteCoverage(ctx["host_snapshot"], plan, evidence)
    assert counts.protected == {1: "preserve_hyperlink"}
    assert counts.planned == counts.eligible == {0, 2}
    assert "private_anchor" not in str(evidence)
    edited = Document(out)
    edited.paragraphs[1]._p.xpath("./w:hyperlink")[0].set(qn("w:anchor"), "other_anchor")
    edited.save(out)
    stats[RENDERED_PACKAGE_DIGEST] = package_digest(out)
    with pytest.raises(NativeFormatPlanError, match="PROTECTED_RANGE"):
        build_native_format_plan(src, out, stats, **ctx)


def test_native_reference_preserves_caption_spacing_and_soft_break_without_blocking_neighbors(tmp_path):
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from scripts.wps_paired_corpus_verify import simulate_host_snapshot

    src, ref = tmp_path / "source.docx", tmp_path / "engine.docx"
    document = Document()
    document.styles["Normal"].paragraph_format.space_before = Pt(11)
    document.add_paragraph("前面的普通正文。")
    document.add_table(rows=1, cols=1).cell(0, 0).text = "原来的表格"
    caption = document.add_paragraph("表1 检查结果")
    caption.alignment = WD_ALIGN_PARAGRAPH.CENTER
    caption.add_run().add_break()
    document.add_paragraph("其余普通正文继续排版。")
    document.save(src)
    snap = simulate_host_snapshot(document, "native-caption")
    cap_row, = [row for row in snap["paragraphs"] if row["raw_text"] == caption.text]
    cap_row["raw_text"] = caption.text.replace("\n", "\v")
    rendered = format_current_document(
        str(src), str(ref), operation_id="native-caption", log_dir=tmp_path, host_snapshot=snap,
        capture_native_provenance=True, strict_source_trial=True, preserve_native_section_layout=True,
        recognition_relay=lambda doc, _kind: doc,
    )
    out = Document(ref)
    preserved = out.paragraphs[1]
    assert preserved.text == caption.text
    assert preserved._p.pPr.find(qn("w:spacing")) is None
    assert len(preserved._p.xpath("./w:r/w:br")) == 1

    def build():
        return build_native_format_plan(src, ref, rendered.export_stats, host_snapshot=snap,
                                        document_identity=snap["document_identity"],
                                        document_revision=snap["document_revision"], host_generation=1)
    plan = build()
    assert {row["source_index"] for row in plan["paragraphs"]} == {0, 2}
    preserved.paragraph_format.space_before = Pt(1)
    out.save(ref)
    rendered.export_stats[RENDERED_PACKAGE_DIGEST] = package_digest(ref)
    with pytest.raises(NativeFormatPlanError, match="PROTECTED_RANGE") as exc:
        build()
    assert exc.value.evidence["property_name"] == "spacing"
    assert exc.value.evidence["failure_reason"] == "protected_paragraph_properties_changed"


@pytest.mark.parametrize("marker_flag", [True, False])
def test_host_binding_skips_only_confirmed_wps_table_row_end(marker_flag):
    doc = Document()
    doc.add_paragraph("before")
    table = doc.add_table(rows=1, cols=2)
    table.cell(0, 0).text = "cell"
    # The second cell is truly empty; it still has an OOXML paragraph.
    doc.add_paragraph("after")
    snapshot = _host(["before", "cell", "", "", "after"])
    rows = snapshot["paragraphs"]
    for row in rows[1:4]:
        row["is_in_table"] = True
    rows[3]["is_table_row_end"] = marker_flag
    if marker_flag:
        assert [row["host_paragraph_index"] for row in _host_rows(snapshot, doc)] == [0, 4]
        rows[2]["is_table_row_end"] = True
        with pytest.raises(NativeFormatPlanError, match="HOST_SNAPSHOT_INVALID"):
            _host_rows(snapshot, doc)
    else:
        with pytest.raises(NativeFormatPlanError, match="SOURCE_MAPPING") as exc:
            _host_rows(snapshot, doc)
        assert exc.value.evidence["observed_count"] == 5


@pytest.mark.parametrize("offsets,raw,valid", [([3], "A/B/C", True), ([1], "A/B/C", False),
                                                ([], "A/B/C", False), ([3], "A/BC", False)])
def test_inline_picture_marker_keeps_literal_slash_and_binds_exactly(offsets, raw, valid):
    doc = Document()
    p = doc.add_paragraph("A/B")
    png = b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAA"
                    "DUlEQVR42mP8z8DwHwAFgAI/ScLbtAAAAABJRU5ErkJggg==")
    p.add_run().add_picture(BytesIO(png))
    p.add_run("C")
    snapshot = _host([raw])
    if offsets:
        snapshot["paragraphs"][0]["inline_picture_offsets"] = offsets
    if valid:
        assert p.text == "A/BC"
        assert _host_rows(snapshot, doc) == snapshot["paragraphs"]
    else:
        with pytest.raises(NativeFormatPlanError, match="SOURCE_MAPPING"):
            _host_rows(snapshot, doc)


def test_native_structure_allows_only_new_planned_fonts_without_touching_original_entries():
    ns = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    def table(body, rels=None):
        return SimpleNamespace(blob=f'<w:fonts xmlns:w="{ns}">{body}</w:fonts>'.encode(),
                               rels=rels or {}, content_type="font-table")
    original = '<w:font w:name="Old"><w:charset w:val="86"/></w:font>'
    addition = '<w:font w:name="Expected"><w:charset w:val="86"/></w:font>'
    allowed = native_planned_font_names({
        "styles": [{"font": {"NameFarEast": "Expected", "Size": 22}}],
        "paragraphs": [{"runs": [{"font": {"NameAscii": "Western"}}]}],
        "page_boxes": [{"font_name": "Footer"}],
    })
    assert allowed == {"Expected", "Western", "Footer"}
    assert _font_table_growth_only(table(original), table(original + addition), allowed)
    assert not _font_table_growth_only(table(original), table(original + addition), ())
    assert not _font_table_growth_only(table(original), table(addition), allowed)
    assert not _font_table_growth_only(table(original), table(original.replace("86", "00") + addition), allowed)
    assert not _font_table_growth_only(table(original), table(original + addition.replace("charset", "embedRegular")), allowed)
    assert not _font_table_growth_only(table(original), table(original + addition, {"rId1": object()}), allowed)


def test_plan_resolves_shared_styles_once_per_call_without_sharing_direct_formats(tmp_path, monkeypatch):
    from apps.wps.control import native_format_plan as native

    texts = ("测试文件", "这是第一段普通正文。", "这是第二段普通正文。", "这是第三段普通正文。")
    src, out, stats, ctx = _render(tmp_path, texts, selected=(1, 2, 3))
    calls = Counter()
    original = native._format_font

    def count(sid, styles):
        calls[sid] += 1
        return original(sid, styles)

    monkeypatch.setattr(native, "_format_font", count)
    first = build_native_format_plan(src, out, stats, **ctx)
    assert calls == {"Normal": 1}
    p, q, _ = first["paragraphs"]
    p["format"]["Alignment"] = -999
    p["runs"][0]["font"]["Size"] = -999
    assert q["format"]["Alignment"] != -999 and q["runs"][0]["font"]["Size"] != -999
    second = build_native_format_plan(src, out, stats, **ctx)
    assert calls == {"Normal": 2}
    assert second["paragraphs"][0]["format"]["Alignment"] != -999


@pytest.mark.parametrize("selected", [None, (2,)])
def test_strict_template_cleanup_keeps_only_the_original_bold_lead(tmp_path, selected, caplog):
    lead = "统筹推进𠮷村重点工作，提升服务成效。"
    tail = "各单位结合实际抓好落实，继续加强协同配合，确保按时完成各项任务。"
    texts = ("关于重点工作的报告", "一、工作建议", lead + tail, "聚焦工作质量。" + tail)

    def edit(doc):
        p = doc.paragraphs[2]
        first = p.runs[0]
        first.text = lead[:6]
        first.font.size = Pt(23)
        first.bold = True
        p.add_run(lead[6:]).bold = True
        p.add_run(tail).bold = False

    src, out, stats, ctx = _render(tmp_path, texts, selected=selected, strict=True, edit=edit)
    plan = build_native_format_plan(src, out, stats, **ctx, enable_direct_cleanup=True, template_cleanup=True,
                                   enable_native_grid=selected is None, enable_verified_page_boxes=selected is None)
    rows = {p["source_index"]: p for p in plan["paragraphs"]}
    assert set(rows) == (set(range(4)) if selected is None else {2})
    assert [p.text for p in Document(out).paragraphs] == list(texts)
    row = rows[2]
    assert row["style_id"] == "Normal"
    assert row["direct_cleanup"]["font"] is True
    assert {r["font"]["Size"] for r in row["runs"]} == {16}
    assert len({r["font"]["NameFarEast"] for r in row["runs"]}) == 1
    weights = [r["font"]["Bold"] for r in row["runs"] for _ in range(r["start_utf16"], r["end_utf16"])]
    assert weights == [True] * utf16_length(lead) + [False] * utf16_length(tail)
    messages = [record.getMessage() for record in caplog.records if "原稿首句加粗=已识别" in record.getMessage()]
    assert len(messages) == 1 and lead not in messages[0] and tail not in messages[0]
    if selected is None:
        assert all(r["font"]["Bold"] is False for r in rows[3]["runs"])


def test_real_scoped_engine_plan_matches_export_without_global_style_writes(tmp_path):
    src, out, stats, ctx = _render(tmp_path)
    original = src.read_bytes()
    plan = build_native_format_plan(src, out, stats, **ctx)
    p, = plan["paragraphs"]
    actual = Document(out).paragraphs[1]
    assert p["style_id"] == actual.style.style_id == "Normal"
    assert p["format"]["LineSpacing"] == actual.paragraph_format.line_spacing.pt
    assert p["format"]["LineSpacingRule"] == int(actual.paragraph_format.line_spacing_rule)
    assert p["format"]["CharacterUnitFirstLineIndent"] == 2
    assert p["runs"][0]["font"]["NameFarEast"] == _font_values(actual.style._element.rPr)["NameFarEast"]
    assert p["runs"][0]["font"]["Size"] == actual.style.font.size.pt
    assert p["text_sha256"] == sha256(actual.text.encode()).hexdigest()
    assert (p["source_index"], p["output_index"], p["host_paragraph_index"]) == (1, 1, 1)
    assert p["range_start"] == ctx["host_snapshot"]["paragraphs"][1]["range_start"]
    assert p["runs"][-1]["end_utf16"] == utf16_length(actual.text)
    assert not plan["styles"] and not plan["sections"] and plan["scope_mode"] == "selected"
    assert src.read_bytes() == original


@pytest.mark.parametrize(("fault", "error"), [
    ("missing", "PROVENANCE_REQUIRED"), ("reorder", "SOURCE_MAPPING"),
    ("half", "SOURCE_MAPPING"), ("host", "SOURCE_MAPPING"), ("overlap", "HOST_RANGE_INVALID"),
    ("wrong_digest", "SOURCE_MAPPING"), ("wrong_identity", "IDENTITY_INVALID"),
    ("output_change", "TEXT_CHANGE_UNSUPPORTED"), ("outside", "OUTSIDE_SCOPE"),
    ("unhandled", "PARAGRAPH_PROPERTY_UNSUPPORTED"),
])
def test_native_plan_fails_closed(tmp_path, fault, error):
    src, out, stats, ctx = _render(tmp_path)
    trace = stats[TRACE_KEY]
    if fault == "missing":
        del stats[TRACE_KEY]
    elif fault == "reorder":
        trace[1]["source_index"] = 0
    elif fault == "half":
        trace[1]["start_utf16"] = 1
    elif fault == "host":
        ctx["host_snapshot"]["paragraphs"][1]["raw_text"] += "变"
    elif fault == "overlap":
        ctx["host_snapshot"]["paragraphs"][1]["range_start"] -= 1
    elif fault == "wrong_digest":
        trace[1]["source_sha256"] = "0" * 64
    elif fault == "wrong_identity":
        ctx["document_identity"] = "other"
    elif fault == "output_change":
        doc = Document(out)
        doc.paragraphs[1].add_run("变")
        doc.save(out)
    elif fault == "outside":
        doc = Document(out)
        doc.paragraphs[0].runs[0].italic = True
        doc.save(out)
    elif fault == "unhandled":
        doc = Document(out)
        doc.paragraphs[1]._p.get_or_add_pPr().append(OxmlElement("w:tabs"))
        doc.save(out)
    if fault in {"output_change", "outside", "unhandled"}:
        # Isolate each semantic guard below the independent pair-of-packages
        # digest check (tested separately).
        stats[RENDERED_PACKAGE_DIGEST] = package_digest(out)
    with pytest.raises(NativeFormatPlanError, match="WPS_NATIVE_PLAN_" + error) as captured:
        build_native_format_plan(src, out, stats, **ctx)
    if fault == "host":
        assert captured.value.evidence == {
            "property_origin": "host_snapshot", "property_action": "bind_host_row",
            "host_paragraph_index": 1, "reference_matches": True,
            "expected_in_table": False, "observed_in_table": False, "source_line_break_count": 0,
            "expected_length": utf16_length(Document(src).paragraphs[1].text),
            "raw_utf16_length": utf16_length(ctx["host_snapshot"]["paragraphs"][1]["raw_text"]),
            "failure_reason": "host_text_mismatch", "expected_part": "end", "observed_part": "text",
            "binding_status": "unproven",
            "offset_utf16": utf16_length(Document(src).paragraphs[1].text),
            "source_section_break": False, "terminal_form_feed": False,
            "actual_length": ctx["host_snapshot"]["paragraphs"][1]["range_end"]
            - ctx["host_snapshot"]["paragraphs"][1]["range_start"],
        }
    if fault == "unhandled":
        assert captured.value.evidence == {
            "host_paragraph_index": 1, "source_index": 1, "output_index": 1,
            "property_origin": "engine_paragraph", "property_group": "paragraph_ooxml", "property_name": "tabs",
        }


@pytest.mark.parametrize(("fault", "index", "source_kind", "output_kind", "count"), [
    ("add", 2, "end", "paragraph", 3),
    ("remove", 1, "paragraph", "end", 1),
    ("replace", 1, "paragraph", "table", 2),
    ("unknown", 0, "paragraph", "other", 2),
])
def test_body_topology_reports_only_first_safe_difference(tmp_path, fault, index, source_kind, output_kind, count):
    from apps.wps.control.logging_adapter import sanitize_wps_log_fields

    src, out, stats, ctx = _render(tmp_path)
    edited = Document(out)
    if fault == "add":
        edited.add_paragraph("private-body")
    elif fault == "unknown":
        first, second = edited.paragraphs
        first._p.tag = "{urn:private-namespace}private-label"
        second._p.tag = qn("w:tbl")
    else:
        last = edited.paragraphs[1]._p
        if fault == "replace":
            last.tag = qn("w:tbl")
        else:
            last.getparent().remove(last)
    edited.save(out)
    stats[RENDERED_PACKAGE_DIGEST] = package_digest(out)
    with pytest.raises(NativeFormatPlanError, match="WPS_NATIVE_PLAN_STRUCTURE_CHANGED") as exc:
        build_native_format_plan(src, out, stats, **ctx)
    evidence = exc.value.evidence
    assert evidence == {
        "property_origin": "body_topology", "block_index": index,
        "expected_count": 2, "observed_count": count,
        "expected_part": source_kind, "observed_part": output_kind,
        "property_action": "compare_engine_blocks",
        "previous_part": "paragraph" if index else "end",
        "next_part": "paragraph" if not index else "end",
    }
    assert sanitize_wps_log_fields(evidence) == evidence


def test_omitted_source_outline_reports_native_name_not_content(tmp_path):
    from apps.wps.control.logging_adapter import sanitize_wps_log_fields

    def edit(doc):
        level = OxmlElement("w:outlineLvl")
        level.set(qn("w:val"), "2")
        doc.paragraphs[0]._p.get_or_add_pPr().append(level)

    src, out, stats, ctx = _render(tmp_path, selected=(0,), edit=edit)
    with pytest.raises(NativeFormatPlanError, match="WPS_NATIVE_PLAN_PARAGRAPH_RESET_UNSUPPORTED") as exc:
        build_native_format_plan(src, out, stats, **ctx)
    evidence = exc.value.evidence
    assert evidence == {
        "property_origin": "paragraph_plan", "host_paragraph_index": 0, "source_index": 0, "output_index": 0,
        "property_name": "OutlineLevel", "property_action": "reset_omitted", "property_group": "source_paragraph",
    }
    assert sanitize_wps_log_fields(evidence) == evidence
    updated = build_native_format_plan(src, out, stats, **ctx, enable_direct_cleanup=True, template_cleanup=True)
    assert updated["paragraphs"][0]["format"]["OutlineLevel"] == 10


@pytest.mark.parametrize("document_default", [None, True])
def test_engine_removes_explicit_page_break_using_rendered_document_default(tmp_path, document_default):
    def edit(doc):
        doc.paragraphs[1].paragraph_format.page_break_before = True

    src, out, stats, ctx = _render(tmp_path, selected=None, edit=edit)
    source, target = Document(src), Document(out)
    assert source.paragraphs[1].paragraph_format.page_break_before is True
    assert target.paragraphs[1].paragraph_format.page_break_before is None
    if document_default:
        ppr = target.styles._element.find("/".join(qn("w:" + tag) for tag in ("docDefaults", "pPrDefault", "pPr")))
        ppr.append(OxmlElement("w:pageBreakBefore"))
    # Isolate the paragraph adapter using the actual whole export. The whole
    # plan still rejects the unsupported footer/grid independently.
    host_row = _host_rows(ctx["host_snapshot"], source)[1]
    row = _paragraph_plan(
        source.paragraphs[1], target.paragraphs[1], host_row, stats[TRACE_KEY][1],
        _style_map(target), _style_map(source), default_page_break=_default_page_break(target),
    )
    assert row["format"]["PageBreakBefore"] is bool(document_default)


def test_non_bmp_run_offsets_and_duplicate_physical_occurrences(tmp_path):
    text = "这是😀公文正文。"
    src, out, stats, ctx = _render(tmp_path, texts=(text, text))
    plan = build_native_format_plan(src, out, stats, **ctx)
    row, = plan["paragraphs"]
    assert row["source_index"] == 1 and row["text_length_utf16"] == len(text) + 1
    assert row["range_start"] == len(text) + 2
    ctx["host_snapshot"]["paragraphs"].pop(0)
    with pytest.raises(NativeFormatPlanError, match="SOURCE_MAPPING"):
        build_native_format_plan(src, out, stats, **ctx)


def test_changed_package_rejected_even_with_identical_text(tmp_path):
    src, out, stats, ctx = _render(tmp_path)
    altered = Document(out)
    altered.paragraphs[1].runs[0].italic = True
    altered.save(out)
    with pytest.raises(NativeFormatPlanError, match="PACKAGE_MISMATCH"):
        build_native_format_plan(src, out, stats, **ctx)


def test_existing_table_and_unchanged_cell_style_aliases_are_preserved(tmp_path):
    def edit(document):
        document.add_table(rows=1, cols=2).cell(0, 0).text = "表格"
    src, out, stats, ctx = _render(tmp_path, edit=edit)
    snapshot = ctx["host_snapshot"]
    for text in ("表格", ""):
        index = len(snapshot["paragraphs"])
        start = snapshot["paragraphs"][-1]["range_end"]
        snapshot["paragraphs"].append(dict(snapshot["paragraphs"][0],
            host_paragraph_index=index, raw_text=text, is_in_table=True,
            range_start=start, range_end=start + utf16_length(text) + 2))
    result = build_native_format_plan(src, out, stats, **ctx)
    assert [r["source_index"] for r in result["paragraphs"]] == [1]
    changed = Document(out)
    changed.tables[0].cell(0, 0).text += "变化"
    changed.save(out)
    stats[RENDERED_PACKAGE_DIGEST] = package_digest(out)
    with pytest.raises(NativeFormatPlanError, match="PROTECTED_STRUCTURE_CHANGED"):
        build_native_format_plan(src, out, stats, **ctx)


def test_missing_custom_style_in_original_document_cannot_escape_scope(tmp_path):
    src, out, stats, ctx = _render(tmp_path)
    target = Document(out)
    target.paragraphs[1].style = target.styles.add_style("Native Plan Test", 1)
    target.save(out)
    stats[RENDERED_PACKAGE_DIGEST] = package_digest(out)
    with pytest.raises(NativeFormatPlanError, match="SCOPED_STYLE_UNAVAILABLE") as error:
        build_native_format_plan(src, out, stats, **ctx)
    evidence = error.value.evidence
    assert evidence["host_paragraph_index"] == 1 and evidence["property_action"] == "missing_source_style"
    assert "Native Plan Test" not in repr(evidence)


@pytest.mark.parametrize("name, collapsed, leading", [
    ("_GoBack", True, False), ("_GoBack", True, True), ("_GoBack", True, "interior"),
    ("userBookmark", True, True), ("userBookmark", True, "interior"), ("_GoBack", False, False),
])
def test_only_collapsed_wps_navigation_bookmark_is_format_safe(tmp_path, name, collapsed, leading):
    def edit(document):
        p = document.paragraphs[1]
        start = OxmlElement("w:bookmarkStart")
        start.set(qn("w:id"), "0")
        start.set(qn("w:name"), name)
        end = OxmlElement("w:bookmarkEnd")
        end.set(qn("w:id"), "0")
        if collapsed and leading == "interior":
            r = p.runs[0]
            tail = r.text[1:]
            r.text = r.text[:1]
            r._r.addnext(start)
            start.addnext(end)
            p.add_run(tail)
            return
        if collapsed and leading:
            p.runs[0]._r.addprevious(start)
            start.addnext(end)
            return
        if collapsed:
            p._p.append(start)
        else:
            p.runs[0]._r.addprevious(start)
        p._p.append(end)

    src, out, stats, ctx = _render(tmp_path, edit=edit)
    if name == "_GoBack" and collapsed:
        assert [row["source_index"] for row in build_native_format_plan(src, out, stats, **ctx)["paragraphs"]] == [1]
        assert Document(src).paragraphs[1]._p.find(qn("w:bookmarkStart")) is not None
    else:
        with pytest.raises(NativeFormatPlanError, match="PROTECTED_RANGE"):
            build_native_format_plan(src, out, stats, **ctx)


@pytest.mark.parametrize("name, is_navigation", [("_GoBack", True), ("userBookmark", False)])
def test_only_collapsed_navigation_bookmark_can_move_when_runs_are_split(name, is_navigation):
    from apps.wps.control.native_format_plan import _bookmark_positions

    document = Document()
    p = document.add_paragraph()
    p.add_run("🙂")
    start, end = OxmlElement("w:bookmarkStart"), OxmlElement("w:bookmarkEnd")
    start.set(qn("w:name"), name)
    start.set(qn("w:id"), "0")
    end.set(qn("w:id"), "0")
    p._p.extend((start, end))
    p.add_run("tail")
    expected = _bookmark_positions(p)
    assert [position for position, _ in expected] == ([] if is_navigation else [2, 2])
    p._p.append(start)
    p._p.append(end)
    assert (_bookmark_positions(p) == expected) is is_navigation


@pytest.mark.parametrize("variant", [
    "normal", "numeric", "missing", "duplicate", "custom", "based_on", "bidi", "ambiguous", "different",
])
def test_normal_preflight_only_uses_proven_direct_justification(variant):
    source, target = _style_map(Document()), _style_map(Document())
    normal = source["Normal"]
    for style in (normal, target["Normal"]):
        if variant == "missing" and style is normal:
            continue
        jc = OxmlElement("w:jc")
        jc.set(qn("w:val"), "left" if variant == "different" and style is normal else "both")
        style.get_or_add_pPr().append(jc)
    if variant == "numeric":
        normal.set(qn("w:styleId"), "1")
        source["1"] = source.pop("Normal")
    elif variant == "duplicate":
        normal.get_or_add_pPr().append(OxmlElement("w:jc"))
    elif variant == "custom":
        normal.set(qn("w:customStyle"), "1")
    elif variant == "based_on":
        normal.append(OxmlElement("w:basedOn"))
    elif variant == "bidi":
        normal.get_or_add_pPr().append(OxmlElement("w:bidi"))
    elif variant == "ambiguous":
        source["Heading1"].set(qn("w:default"), "1")
    result = _style_record("Normal", target, source)
    assert result["format"]["Alignment"] == 3
    assert result.get("source_alignment") == (3 if variant in ("normal", "numeric") else None)


@pytest.mark.parametrize("fault", ["none", "custom", "ambiguous", "nondefault"])
def test_legacy_normal_alias_requires_unique_default(fault):
    source, target = _style_map(Document()), _style_map(Document())
    normal = source["a"] = source.pop("Normal")
    normal.set(qn("w:styleId"), "a")
    if fault == "custom":
        normal.set(qn("w:customStyle"), "1")
    elif fault == "ambiguous":
        source["Heading1"].set(qn("w:default"), "1")
    elif fault == "nondefault":
        normal.set(qn("w:default"), "0")
    if fault == "none":
        assert _style_record("Normal", target, source)["source_exists"]
    else:
        with pytest.raises(NativeFormatPlanError, match="STYLE_NAME_COLLISION"):
            _style_record("Normal", target, source)


def test_legacy_cache_and_source_kerning_are_not_target_format(tmp_path):
    from apps.wps.control.native_format_plan import _simple_paragraph_tabs, _source_font_keys

    def edit(doc):
        doc.paragraphs[1].runs[0]._r.append(OxmlElement("w:lastRenderedPageBreak"))
        kern = OxmlElement("w:kern")
        kern.set(qn("w:val"), "2")
        doc.styles["Normal"].element.get_or_add_rPr().append(kern)

    before, after, stats, args = _render(tmp_path, edit=edit, strict=True)
    row, = build_native_format_plan(before, after, stats, **args)["paragraphs"]
    assert row["source_index"] == 1 and row["runs"]
    doc = Document(before)
    p = doc.paragraphs[1]
    p._p.xpath(".//w:lastRenderedPageBreak")[0].set(qn("w:id"), "1")
    assert _simple_paragraph_tabs(p) is None
    rpr = doc.styles["Normal"].element.rPr
    with pytest.raises(NativeFormatPlanError, match="FONT_PROPERTY_UNSUPPORTED"):
        _font_values(rpr)
    rpr.find(qn("w:kern")).set(qn("w:val"), "bad")
    with pytest.raises(NativeFormatPlanError, match="FONT_PROPERTY_UNSUPPORTED"):
        _source_font_keys(rpr)


def test_wps_numeric_builtin_id_can_match_but_custom_names_cannot_take_ownership():
    source, target = _style_map(Document()), _style_map(Document())
    original = source.pop("Normal")
    original.set(qn("w:styleId"), "1")
    source["1"] = original
    assert _style_record("Normal", target, source)["source_exists"] is True
    original.set(qn("w:customStyle"), "1")
    with pytest.raises(NativeFormatPlanError, match="STYLE_NAME_COLLISION"):
        _style_record("Normal", target, source)


@pytest.mark.parametrize("known,flag,accepted", [(True, "1", True), (True, "0", False), (False, "1", False)])
def test_wps_numeric_custom_alias_requires_catalog_name_and_custom_flag(known, flag, accepted):
    name = "Docxtool Title" if known else "Private Document Title"
    target_doc, source_doc = Document(), Document()
    target_style = target_doc.styles.add_style(name, 1)._element
    source_style = source_doc.styles.add_style(name, 1)._element
    target_style.set(qn("w:styleId"), "DCT-Title")
    source_style.set(qn("w:styleId"), "164")
    source_style.set(qn("w:customStyle"), flag)
    target, source = _style_map(target_doc), _style_map(source_doc)
    if accepted:
        assert _style_record("DCT-Title", target, source)["source_name"] == name
    else:
        with pytest.raises(NativeFormatPlanError, match="STYLE_NAME_COLLISION"):
            _style_record("DCT-Title", target, source)


def test_explicit_zero_in_both_spacing_units_keeps_the_engine_point_value():
    ppr = OxmlElement("w:pPr")
    spacing = OxmlElement("w:spacing")
    ppr.append(spacing)
    for name, value in {"before": "0", "beforeLines": "0", "after": "560", "afterLines": "100"}.items():
        spacing.set(qn("w:" + name), value)
    assert _paragraph_values(ppr) == {"LineUnitBefore": 0, "SpaceBefore": 0, "LineUnitAfter": 1}


def test_contextual_spacing_is_irrelevant_only_for_an_empty_last_paragraph_after_a_table():
    doc = Document()
    before = doc.add_paragraph()
    doc.add_table(rows=1, cols=1)
    trailing = doc.add_paragraph()
    assert not _ends_body_after_table(before)
    assert _ends_body_after_table(trailing)
    doc.add_paragraph()
    assert not _ends_body_after_table(trailing)
    table_last = Document()
    table_last.add_table(rows=1, cols=1)
    assert not _ends_body_after_table(table_last.add_paragraph("actual content"))


def test_contextual_spacing_noop_requires_an_explicit_unambiguous_off_value():
    p = Document().add_paragraph("scratch")
    assert not _contextual_spacing_is_off(p)
    flag = OxmlElement("w:contextualSpacing")
    p._p.get_or_add_pPr().append(flag)
    assert not _contextual_spacing_is_off(p)
    flag.set(qn("w:val"), "0")
    assert _contextual_spacing_is_off(p)
    p._p.pPr.append(OxmlElement("w:contextualSpacing"))
    assert not _contextual_spacing_is_off(p)


def _add_bidi(owner, value):
    node = OxmlElement("w:bidi")
    if value is not None:
        node.set(qn("w:val"), value)
    owner.append(node)
    return node


@pytest.mark.parametrize("flag", ["0", "1", None, "unrelated"])
@pytest.mark.parametrize("scope", [None, (0,)])
def test_template_ignores_unbound_direction_but_checks_live_binding(tmp_path, flag, scope):
    def edit(doc):
        _add_bidi(doc.paragraphs[0]._p.get_or_add_pPr(), "0")
        unused = doc.styles.add_style("Unused Probe", 1)
        _add_bidi(unused._element.get_or_add_pPr(), flag)
        _add_bidi(doc.styles["Normal"]._element.get_or_add_pPr(), "false")

    src, out, stats, ctx = _render(tmp_path, selected=scope, edit=edit, strict=True)
    decisions = Counter()
    plan = build_native_format_plan(src, out, stats, **ctx, enable_native_grid=True, enable_verified_page_boxes=True,
                                    enable_direct_cleanup=True, template_cleanup=True, cleanup_decisions=decisions)
    row = plan["paragraphs"][0]
    assert row["source_index"] == 0 and row["verify_source_layout"] and row["runs"]
    assert "ReadingOrder" not in row["format"] and "bidi" not in row["format"]
    assert decisions["paragraph", "direction_verified"] >= 1
    original, live = Document(src), Document(src)
    verify_source_paragraph_layout(original, live, (0,))
    live.styles["Normal"]._element.pPr.find(qn("w:bidi")).set(qn("w:val"), "1")
    with pytest.raises(NativeFormatPlanError, match="PARAGRAPH_PROPERTY_UNSUPPORTED") as err:
        verify_source_paragraph_layout(original, live, (0,))
    assert err.value.evidence["property_action"] == "verify_direction_inheritance"


def test_template_checks_actual_style_ancestors_even_without_direct_direction(tmp_path):
    def edit(doc):
        style = doc.styles.add_style("ActiveProbe", 1)
        base = doc.styles.add_style("BaseProbe", 1)
        style.base_style = base
        doc.paragraphs[1].style = style
        _add_bidi(base._element.get_or_add_pPr(), "1")

    src, out, stats, ctx = _render(tmp_path, edit=edit)
    with pytest.raises(NativeFormatPlanError, match="PARAGRAPH_PROPERTY_UNSUPPORTED") as err:
        build_native_format_plan(src, out, stats, **ctx, enable_direct_cleanup=True, template_cleanup=True)
    assert err.value.evidence["property_action"] == "verify_direction_inheritance"
    assert err.value.evidence["source_index"] == 1


@pytest.mark.parametrize("tag", ["w:shd", "w:highlight", "w:customMarkDecoration", "w14:ligatures"])
def test_template_preserves_unmapped_mark_without_exposing_or_reapplying_it(tmp_path, tag):
    def edit(doc):
        mark = _wps_chinese_mark(doc.paragraphs[1]._p.get_or_add_pPr())
        extra = OxmlElement(tag)
        extra.set(qn("w:val"), "private-marker")
        mark.append(extra)

    src, out, stats, ctx = _render(tmp_path, edit=edit)
    decisions = Counter()
    plan = build_native_format_plan(src, out, stats, **ctx, enable_direct_cleanup=True, template_cleanup=True,
                                    cleanup_decisions=decisions)
    assert plan["paragraphs"][0]["verify_source_layout"] and decisions["mark", "metadata_preserved"] == 1
    assert "private-marker" not in repr(plan) and "customMarkDecoration" not in repr(plan)
    old, new = Document(src), Document(src)
    verify_source_paragraph_layout(old, new, (1,))
    new.paragraphs[1]._p.pPr.find(qn("w:rPr")).find(qn(tag)).set(qn("w:val"), "private-new")
    with pytest.raises(NativeFormatPlanError, match="SOURCE_LAYOUT_CHANGED") as err:
        verify_source_paragraph_layout(old, new, (1,))
    assert err.value.evidence["observed_part"] == "unmapped"
    assert "private" not in repr(err.value.evidence) and "customMark" not in repr(err.value.evidence)


@pytest.mark.parametrize("kind", ["relationship", "nested", "revision", "hidden", "field", "foreign"])
def test_template_preservation_never_permits_an_opaque_structure(tmp_path, kind):
    def edit(doc):
        mark = _wps_chinese_mark(doc.paragraphs[1]._p.get_or_add_pPr())
        extra = OxmlElement({"revision": "w:rPrChange", "hidden": "w:vanish", "field": "w:fldChar"}.get(
            kind, "w:customMarkDecoration"))
        if kind == "relationship":
            extra.set(qn("r:id"), "rId1")
        if kind == "nested":
            extra.append(OxmlElement("w:t"))
        if kind == "foreign":
            extra.tag = "{urn:untrusted}custom"
        mark.append(extra)

    src, out, stats, ctx = _render(tmp_path, edit=edit)
    # Field-bearing paragraphs are protected earlier, before mark parsing.
    reason = "NO_REPRESENTABLE_OPERATIONS" if kind == "field" else "PARAGRAPH_PROPERTY_UNSUPPORTED"
    with pytest.raises(NativeFormatPlanError, match=reason):
        build_native_format_plan(src, out, stats, **ctx, enable_direct_cleanup=True, template_cleanup=True)


@pytest.mark.parametrize(("value", "whole"), [("0", True), ("off", False), ("false", False)])
def test_disabled_paragraph_bidi_needs_no_direction_write(tmp_path, value, whole):
    def edit(doc):
        _add_bidi(doc.paragraphs[1]._p.get_or_add_pPr(), value)

    src, out, stats, ctx = _render(tmp_path, selected=None if whole else (1,), edit=edit, strict=whole)
    original = src.read_bytes()
    assert Document(out).paragraphs[1]._p.pPr.find(qn("w:bidi")) is None
    if value == "off":
        # An explicit off and inherited LTR must agree in both representations.
        rendered = Document(out)
        _add_bidi(rendered.paragraphs[1]._p.get_or_add_pPr(), "0")
        rendered.save(out)
        stats[RENDERED_PACKAGE_DIGEST] = package_digest(out)
    plan = build_native_format_plan(src, out, stats, **ctx, enable_verified_page_boxes=whole, enable_native_grid=whole)
    row = next(p for p in plan["paragraphs"] if p["source_index"] == 1)
    assert row["style_id"] == "Normal" and row["runs"]
    assert all("ReadingOrder" not in r["format"] and "bidi" not in r["format"]
               for r in plan["paragraphs"] + plan["styles"])
    assert src.read_bytes() == original


@pytest.mark.parametrize("kind", [
    "true", "implicit", "duplicate", "unknown", "extra_attribute", "source_default", "target_default",
    "source_style", "target_style", "target_direct",
])
def test_paragraph_bidi_never_overrides_or_guesses_direction(tmp_path, kind):
    def edit(doc):
        ppr = doc.paragraphs[1]._p.get_or_add_pPr()
        value = {"true": "1", "implicit": None, "unknown": "private-value"}.get(kind, "0")
        flag = _add_bidi(ppr, value)
        if kind == "duplicate":
            _add_bidi(ppr, "0")
        if kind == "extra_attribute":
            flag.set(qn("w:private"), "private-value")
        if kind == "source_style":
            _add_bidi(doc.styles["Normal"]._element.get_or_add_pPr(), "1")
        if kind == "source_default":
            _add_bidi(doc.styles._element.find(".//" + qn("w:pPrDefault") + "/" + qn("w:pPr")), "1")

    src, out, stats, ctx = _render(tmp_path, selected=(1,), edit=edit)
    if kind.startswith("target_"):
        rendered = Document(out)
        if kind == "target_default":
            owner = rendered.styles._element.find(".//" + qn("w:pPrDefault") + "/" + qn("w:pPr"))
        elif kind == "target_style":
            owner = rendered.styles["Normal"]._element.get_or_add_pPr()
        else:
            owner = rendered.paragraphs[1]._p.get_or_add_pPr()
        _add_bidi(owner, "1")
        rendered.save(out)
        stats[RENDERED_PACKAGE_DIGEST] = package_digest(out)
    with pytest.raises(NativeFormatPlanError, match="WPS_NATIVE_PLAN_PARAGRAPH_PROPERTY_UNSUPPORTED") as exc:
        build_native_format_plan(src, out, stats, **ctx)
    assert exc.value.evidence["property_name"] == "bidi"
    assert exc.value.evidence["source_index"] == 1
    assert "private" not in repr(exc.value.evidence)


def test_unmapped_paragraph_log_uses_schema_names_not_untrusted_content():
    for name, diagnostic in (("numPr", "numPr"), ("privateTitle", "unmapped")):
        ppr = OxmlElement("w:pPr")
        node = OxmlElement("w:" + name)
        node.set(qn("w:val"), "private-file-or-text")
        ppr.append(node)
        with pytest.raises(NativeFormatPlanError, match="PARAGRAPH_PROPERTY_UNSUPPORTED") as error:
            _paragraph_values(ppr)
        assert error.value.evidence == {"property_group": "paragraph_ooxml", "property_name": diagnostic}


def test_plain_export_does_not_expose_trace(tmp_path):
    _, _, stats, _ = _render(tmp_path, capture=False)
    assert TRACE_KEY not in stats


def test_original_shared_style_changes_are_not_required_for_scoped_range(tmp_path):
    def edit(doc):
        doc.styles["Normal"].font.italic = True
    src, out, stats, ctx = _render(tmp_path, selected=(0, 1), edit=edit)
    result = build_native_format_plan(src, out, stats, **ctx)
    assert result["styles"] == []
    assert all(run["font"].get("Italic") is False for p in result["paragraphs"] for run in p["runs"])


def _legacy_wps_settings(doc):
    settings = doc.settings._element
    compat = settings.find(qn("w:compat"))
    mode, = [el for el in compat.findall(qn("w:compatSetting")) if el.get(qn("w:name")) == "compatibilityMode"]
    mode.set(qn("w:val"), "11")
    settings.find(qn("w:defaultTabStop")).set(qn("w:val"), "420")
    settings.find(qn("w:characterSpacingControl")).set(qn("w:val"), "compressPunctuation")
    grid = OxmlElement("w:drawingGridVerticalSpacing")
    grid.set(qn("w:val"), "156")
    settings.append(grid)


def _wps_chinese_mark(ppr):
    mark = OxmlElement("w:rPr")
    fonts, lang = OxmlElement("w:rFonts"), OxmlElement("w:lang")
    fonts.set(qn("w:hint"), "eastAsia")
    lang.set(qn("w:eastAsia"), "zh-CN")
    mark.extend((fonts, lang))
    ppr.append(mark)
    return mark


@pytest.mark.parametrize("case", ["legacy", "modern", "other_width", "other_height", "custom_pitch", "target_width"])
def test_wps_grid_uses_actual_a4_paper_not_a_dimension_tolerance(case):
    source, target = Document(), Document()
    if case != "modern":
        _legacy_wps_settings(source)
    source_width = "11905" if case == "other_width" else "11906"
    source_height = "16839" if case == "other_height" else "16838"
    target_width = "11908" if case == "target_width" else "11907"
    for doc, width, height in ((source, source_width, source_height), (target, target_width, "16840")):
        paper = doc.sections[0]._sectPr.find(qn("w:pgSz"))
        paper.attrib.clear()
        paper.attrib.update({qn("w:w"): width, qn("w:h"): height})
    section = target.sections[0]._sectPr
    section.find(qn("w:pgMar")).attrib.update({qn("w:left"): "1588", qn("w:right"): "1474"})
    grid = section.find(qn("w:docGrid"))
    grid.attrib.update({qn("w:type"): "linesAndChars", qn("w:charsPerLine"): "28", qn("w:linesPerPage"): "22",
                        qn("w:linePitch"): "560", qn("w:charSpace"): "-843" if case == "custom_pitch" else "-842"})
    planned, = _section_operations(source, target, False, new_page_boxes=True, enable_native_grid=True)
    fmt = planned["format"]
    if case in ("legacy", "modern"):
        assert (fmt["PageWidth"], fmt["PageHeight"], planned["text_grid"]["char_space"]) == (595.3, 841.9, -849)
    else:
        assert (fmt["PageWidth"], fmt["PageHeight"]) == (int(target_width) / 20, 842)
        assert planned["text_grid"]["char_space"] == (-843 if case == "custom_pitch" else -842)


@pytest.mark.parametrize("mode", ["linesAndChars", "lines"])
def test_wps_modern_a4_grid_preserves_exact_host_geometry_and_validates_live_xml(mode):
    from apps.wps.control.native_format_plan import verify_page_box_preservation

    source, target, actual = Document(), Document(), Document()
    for doc, width, height in ((source, "11906", "16838"), (target, "11907", "16840"), (actual, "11906", "16838")):
        section = doc.sections[0]._sectPr
        paper = section.find(qn("w:pgSz"))
        paper.attrib.clear()
        paper.attrib.update({qn("w:w"): width, qn("w:h"): height})
        if doc is source:
            continue
        section.find(qn("w:pgMar")).attrib.update({
            qn("w:left"): "1588", qn("w:right"): "1474", qn("w:top"): "2098", qn("w:bottom"): "1984",
        })
        grid = section.find(qn("w:docGrid"))
        grid.attrib.clear()
        grid.attrib.update({qn("w:type"): mode, qn("w:linePitch"): "520" if mode == "linesAndChars" else "560"})
        if doc is target:
            grid.set(qn("w:linesPerPage"), "24" if mode == "linesAndChars" else "22")
            if mode == "linesAndChars":
                grid.attrib.update({qn("w:charsPerLine"): "30", qn("w:charSpace"): "-5155"})
        else:
            grid.set(qn("w:charSpace"), "-5161" if mode == "linesAndChars" else "0")
    planned = _section_operations(source, target, False, enable_native_grid=True)
    fmt, pitch = planned[0]["format"], planned[0]["text_grid"]
    assert (fmt["PageWidth"], fmt["PageHeight"]) == (595.3, 841.9)
    if mode == "linesAndChars":
        assert pitch == {"lines": 24, "chars": 30, "line_pitch": 520, "char_space": -5161}
    else:
        assert pitch == {"layout_mode": 2, "lines": 22, "line_pitch": 560}
    verify_page_box_preservation(source, actual, None, planned)
    paper = actual.sections[0]._sectPr.find(qn("w:pgSz"))
    for attr, incorrect in (("w", "11907"), ("h", "16839")):
        original = paper.get(qn("w:" + attr))
        paper.set(qn("w:" + attr), incorrect)
        with pytest.raises(NativeFormatPlanError, match="SECTION_LAYOUT_UNSUPPORTED"):
            verify_page_box_preservation(source, actual, None, planned)
        paper.set(qn("w:" + attr), original)


@pytest.mark.parametrize("case", ["empty", "real_note", "external", "ref", "existing", "header_change"])
def test_generated_legacy_metadata_requires_unused_separators_and_shape_id_map(case):
    from docx.opc.constants import CONTENT_TYPE as CT, RELATIONSHIP_TYPE as RT
    from docx.opc.packuri import PackURI
    from docx.opc.part import Part
    from docx.oxml import parse_xml
    from apps.wps.control.native_format_plan import _generated_legacy_separators

    src, live = Document(), Document()
    for doc in (src, live):
        for key in ("hdrShapeDefaults", "footnotePr", "endnotePr"):
            for item in doc.settings._element.findall(qn("w:" + key)):
                doc.settings._element.remove(item)
    ns = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
    hdr = parse_xml(f'<w:hdrShapeDefaults {ns} xmlns:v="urn:schemas-microsoft-com:vml" '
                    'xmlns:o="urn:schemas-microsoft-com:office:office"><o:shapelayout v:ext="edit">'
                    '<o:idmap v:ext="edit" data="2"/></o:shapelayout></w:hdrShapeDefaults>')
    if case == "header_change":
        hdr[0][0].set("data", "3")
    live.settings._element.append(hdr)
    from apps.wps.control import native_format_plan as planner

    repeated = Document()
    _legacy_wps_settings(repeated)
    from copy import deepcopy
    repeated.settings._element.append(deepcopy(hdr))
    signature = planner._page_settings_signature(repeated, keep_existing=True)
    reference = planner._blank_page_settings(keep_existing=True)
    assert planner._legacy_template_only(repeated, signature, reference, keep_existing=True) == (case != "header_change")
    assert not planner._legacy_template_only(repeated, signature, reference)
    for tag, rel, content in (("footnote", RT.FOOTNOTES, CT.WML_FOOTNOTES),
                              ("endnote", RT.ENDNOTES, CT.WML_ENDNOTES)):
        body = "".join(
            f'<w:{tag} w:type="{kind}" w:id="{idx}"><w:p><w:pPr><w:spacing w:line="240" w:lineRule="auto"/>'
            f'</w:pPr><w:r><w:{kind}/></w:r></w:p></w:{tag}>'
            for idx, kind in enumerate(("separator", "continuationSeparator")))
        if case == "real_note" and tag == "footnote":
            body += '<w:footnote w:id="2"><w:p><w:r><w:t>Important</w:t></w:r></w:p></w:footnote>'
        props = parse_xml(f'<w:{tag}Pr {ns}><w:{tag} w:id="0"/><w:{tag} w:id="1"/></w:{tag}Pr>')
        live.settings._element.append(props)
        data = f'<w:{tag}s {ns}>{body}</w:{tag}s>'.encode()
        part = Part(PackURI(f"/word/{tag}s.xml"), content, data)
        if case == "external" and tag == "endnote":
            live.part.relate_to("https://example.invalid/note", rel, is_external=True)
        else:
            live.part.relate_to(part, rel)
        if case == "existing":
            src.part.relate_to(part, rel)
    if case == "ref":
        src.add_paragraph().add_run()._r.append(OxmlElement("w:footnoteReference"))
    assert len(_generated_legacy_separators(src, live)) == (2 if case == "empty" else 0)


@pytest.mark.parametrize("case", ["off", "style_on", "direct_on", "other_style", "modern"])
def test_scoped_legacy_body_only_uses_verified_off_for_existing_normal(tmp_path, case):
    def edit(doc):
        if case != "modern":
            _legacy_wps_settings(doc)
        if case == "style_on":
            doc.styles["Normal"]._element.get_or_add_pPr().append(OxmlElement("w:contextualSpacing"))
        if case == "direct_on":
            doc.paragraphs[1]._p.get_or_add_pPr().append(OxmlElement("w:contextualSpacing"))
        if case == "other_style":
            doc.paragraphs[1].style = doc.styles.add_style("Other", 1)

    src, out, stats, ctx = _render(tmp_path, selected=(1,), edit=edit, strict=True)
    plan = build_native_format_plan(src, out, stats, **ctx)
    row, = plan["paragraphs"]
    assert row["source_index"] == 1 and not plan["sections"] and not plan["styles"] and "page_boxes" not in plan
    prop = "NoSpaceBetweenParagraphsOfSameStyle"
    if case == "off":
        assert row["verify_contextual_spacing_off"] is True and prop not in row["format"]
        doc = Document(src)
        from apps.wps.control.native_format_plan import verify_contextual_spacing_off
        verify_contextual_spacing_off(doc, (1,))
        doc.paragraphs[1]._p.get_or_add_pPr().append(OxmlElement("w:contextualSpacing"))
        with pytest.raises(NativeFormatPlanError, match="PARAGRAPH_PROPERTY_UNSUPPORTED"):
            verify_contextual_spacing_off(doc, (1,))
    else:
        assert not row.get("verify_contextual_spacing_off") and row["format"][prop] is False


@pytest.mark.parametrize("case", ["inherited", "direct_on", "target_style_on"])
def test_whole_contextual_spacing_can_follow_proven_existing_style_rebinding(tmp_path, case):
    prop = "NoSpaceBetweenParagraphsOfSameStyle"

    def edit(doc):
        source_style = doc.styles.add_style("Legacy body with contextual spacing", 1)
        source_style._element.get_or_add_pPr().append(OxmlElement("w:contextualSpacing"))
        doc.paragraphs[1].style = source_style
        if case == "direct_on":
            doc.paragraphs[1]._p.get_or_add_pPr().append(OxmlElement("w:contextualSpacing"))
        if case == "target_style_on":
            doc.styles["Normal"]._element.get_or_add_pPr().append(OxmlElement("w:contextualSpacing"))

    src, out, stats, ctx = _render(tmp_path, selected=None, edit=edit, strict=True, preserve_sections=True)
    plan = build_native_format_plan(src, out, stats, **ctx)
    row = next(row for row in plan["paragraphs"] if row["source_index"] == 1)
    if case != "inherited":
        assert not row.get("verify_contextual_spacing_off") and row["format"][prop] is False
        return
    assert row["style_id"] == "Normal"
    assert row["verify_contextual_spacing_off"] is True and prop not in row["format"]
    from apps.wps.control.native_format_plan import verify_contextual_spacing_off

    doc = Document(src)
    with pytest.raises(NativeFormatPlanError, match="PARAGRAPH_PROPERTY_UNSUPPORTED"):
        verify_contextual_spacing_off(doc, (1,))
    doc.paragraphs[1].style = doc.styles["Normal"]
    verify_contextual_spacing_off(doc, (1,))
    # Writing a different property may not silently change inherited spacing.
    doc.styles["Normal"]._element.get_or_add_pPr().append(OxmlElement("w:contextualSpacing"))
    with pytest.raises(NativeFormatPlanError, match="PARAGRAPH_PROPERTY_UNSUPPORTED"):
        verify_contextual_spacing_off(doc, (1,))


@pytest.mark.parametrize("case", ["inherited", "direct_on", "normal_on", "unknown_style", "explicit_style_off"])
def test_contextual_spacing_follows_only_proven_new_catalog_style_inheritance(case):
    from apps.wps.control.native_format_plan import (
        _style_map,
        _whole_style_rebinding_disables_contextual_spacing,
        verify_contextual_spacing_off,
    )

    def flag(owner, off=False):
        node = OxmlElement("w:contextualSpacing")
        if off:
            node.set(qn("w:val"), "0")
        owner.append(node)

    source, target = Document(), Document()
    title = source.styles.add_style("Old title", 1)
    title.base_style = source.styles["Normal"]
    flag(title._element.get_or_add_pPr())
    left = source.add_paragraph("Original title", style=title)
    normal = source.styles["Normal"]
    # The real WPS Normal style may have a numeric physical ID.
    normal.style_id = "1"
    title.base_style = normal
    if case == "normal_on":
        flag(normal._element.get_or_add_pPr())
    if case == "direct_on":
        flag(left._p.get_or_add_pPr())

    catalog = target.styles.add_style("Docxtool Title" if case != "unknown_style" else "Other title", 1)
    catalog.style_id = "DCT-Title" if case != "unknown_style" else "OtherTitle"
    catalog.base_style = target.styles["Normal"]
    if case == "explicit_style_off":
        flag(catalog._element.get_or_add_pPr(), off=True)
    right = target.add_paragraph("Original title", style=catalog)
    flag(right._p.get_or_add_pPr(), off=True)

    assert _whole_style_rebinding_disables_contextual_spacing(
        left, right, source, target, _style_map(source), _style_map(target),
    ) is (case == "inherited")
    if case == "inherited":
        with pytest.raises(NativeFormatPlanError, match="PARAGRAPH_PROPERTY_UNSUPPORTED"):
            verify_contextual_spacing_off(source, (0,))
        installed = source.styles.add_style("Docxtool Title", 1)
        installed.base_style = normal
        left.style = installed
        verify_contextual_spacing_off(source, (0,))
        flag(normal._element.get_or_add_pPr())
        with pytest.raises(NativeFormatPlanError, match="PARAGRAPH_PROPERTY_UNSUPPORTED"):
            verify_contextual_spacing_off(source, (0,))


def test_legacy_wps_page_boxes_keep_source_settings_and_proofing_marks(tmp_path):
    def edit(doc):
        _legacy_wps_settings(doc)
        for p in doc.paragraphs:
            _wps_chinese_mark(p._p.get_or_add_pPr())

    src, out, stats, ctx = _render(tmp_path, selected=None, edit=edit, strict=True)
    original = src.read_bytes()
    plan = build_native_format_plan(src, out, stats, enable_verified_page_boxes=True, enable_native_grid=True, **ctx)
    assert plan["page_boxes"] and len(plan["paragraphs"]) == 2
    assert src.read_bytes() == original
    # The reference no longer imports its defaultTabStop from a blank template.
    assert Document(out).settings._element.find(qn("w:defaultTabStop")).get(qn("w:val")) == "420"
    # A real live mutation is still rejected, regardless of the planning reference.
    live = Document(src)
    live.settings._element.find(qn("w:defaultTabStop")).set(qn("w:val"), "720")
    assert (_settings_for_native_verification(Document(src), allow_explicit_grid_defaults=True)
            != _settings_for_native_verification(live, allow_explicit_grid_defaults=True))


@pytest.mark.parametrize("case", ["output", "modern", "unknown", "duplicate", "protection"])
def test_legacy_wps_never_discards_an_unattributed_settings_change(tmp_path, case):
    def edit(doc):
        settings = doc.settings._element
        if case == "modern":
            settings.find(qn("w:defaultTabStop")).set(qn("w:val"), "420")
            return
        _legacy_wps_settings(doc)
        if case in ("unknown", "duplicate", "protection"):
            tag = {"unknown": "privateSetting", "duplicate": "defaultTabStop", "protection": "trackRevisions"}[case]
            settings.append(OxmlElement("w:" + tag))

    src, out, stats, ctx = _render(tmp_path, selected=None, edit=edit, strict=True)
    rendered = Document(out)
    settings = rendered.settings._element
    if case in ("output", "modern"):
        settings.find(qn("w:defaultTabStop")).set(qn("w:val"), "630")
    else:
        tag = {"unknown": "privateSetting", "duplicate": "defaultTabStop", "protection": "trackRevisions"}[case]
        settings.remove(settings.findall(qn("w:" + tag))[-1])
    rendered.save(out)
    stats[RENDERED_PACKAGE_DIGEST] = package_digest(out)
    with pytest.raises(NativeFormatPlanError, match="DOCUMENT_SETTINGS_UNSUPPORTED") as err:
        build_native_format_plan(src, out, stats, enable_verified_page_boxes=True, enable_native_grid=True, **ctx)
    assert err.value.evidence["property_group"] == "document_settings"
    assert err.value.evidence["property_action"] == "compare_source_settings"
    assert "private" not in repr(err.value.evidence)
    assert "630" not in repr(err.value.evidence)


def test_native_engine_reference_uses_source_settings_plus_owned_page_switch(tmp_path):
    from apps.wps.control.native_format_plan import _verify_native_document_settings

    def edit(doc):
        settings = doc.settings._element
        settings.find(qn("w:defaultTabStop")).set(qn("w:val"), "610")
        compat, = settings.xpath("./w:compat/w:compatSetting[@w:name='compatibilityMode']")
        compat.set(qn("w:val"), "14")
        for name in ("embedSystemFonts", "noPunctuationKerning", "drawingGridVerticalSpacing", "documentProtection"):
            node = OxmlElement("w:" + name)
            if name == "documentProtection":
                node.set(qn("w:enforcement"), "0")
            elif name == "drawingGridVerticalSpacing":
                node.set(qn("w:val"), "560")
            settings.append(node)

    src, out, stats, ctx = _render(tmp_path, selected=None, edit=edit, strict=True)
    before, reference = Document(src), Document(out)
    assert reference.settings.odd_and_even_pages_header_footer is True
    assert not before.settings.odd_and_even_pages_header_footer
    assert not reference.settings._element.xpath("./w:updateFields")
    _verify_native_document_settings(before, reference, page_boxes=True)
    plan = build_native_format_plan(src, out, stats, enable_verified_page_boxes=True, enable_native_grid=True, **ctx)
    assert len(plan["paragraphs"]) == 2
    assert plan["sections"] and plan["page_boxes"]

    # The exact source setting, not the reference's generated page switch,
    # remains the authority for non-page properties at live verification.
    reference.settings._element.find(qn("w:defaultTabStop")).set(qn("w:val"), "520")
    with pytest.raises(NativeFormatPlanError, match="DOCUMENT_SETTINGS_UNSUPPORTED") as exc:
        _verify_native_document_settings(before, reference, page_boxes=True)
    assert exc.value.evidence["property_action"] == "verify_preservation"
    assert exc.value.evidence["property_name"] == "defaultTabStop"


@pytest.mark.parametrize("case", ["proofing", "font", "size", "bold", "bidi", "duplicate", "target", "mixed"])
def test_source_paragraph_mark_is_preserved_not_used_as_body_format(tmp_path, case):
    def edit(doc):
        ppr = doc.paragraphs[1]._p.get_or_add_pPr()
        mark = _wps_chinese_mark(ppr)
        if case == "font":
            mark[0].set(qn("w:eastAsia"), "private-font")
        elif case in ("size", "bold", "bidi"):
            mark.append(OxmlElement("w:" + {"size": "sz", "bold": "b", "bidi": "rtl"}[case]))
        elif case == "duplicate":
            _wps_chinese_mark(ppr)
        elif case == "mixed":
            # As in paired corpus T2-01, both the mark and the Run have
            # separate Western and Far East proofing slots.
            mark[1].set(qn("w:val"), "en-US")
            run_lang = OxmlElement("w:lang")
            run_lang.attrib.update(mark[1].attrib)
            doc.paragraphs[1].runs[0]._r.get_or_add_rPr().append(run_lang)

    src, out, stats, ctx = _render(tmp_path, edit=edit)
    if case == "target":
        rendered = Document(out)
        _wps_chinese_mark(rendered.paragraphs[1]._p.get_or_add_pPr())
        rendered.save(out)
        stats[RENDERED_PACKAGE_DIGEST] = package_digest(out)
    if case in {"proofing", "font", "bold", "mixed"}:
        plan = build_native_format_plan(src, out, stats, **ctx)
        row, = plan["paragraphs"]
        assert row["runs"] and row["verify_source_layout"]
        assert "private-font" not in repr(plan)
        assert not row["runs"][0]["font"]["Bold"]
        original, live = Document(src), Document(src)
        marker = live.paragraphs[1]._p.pPr.find(qn("w:rPr"))
        if case == "bold":
            marker.find(qn("w:b")).set(qn("w:val"), "on")
        verify_source_paragraph_layout(original, live, [1])
        marker.getparent().remove(marker)
        with pytest.raises(NativeFormatPlanError, match="SOURCE_LAYOUT_CHANGED") as lost:
            verify_source_paragraph_layout(original, live, [1])
        assert lost.value.evidence["property_name"] == "rPr"
        return
    with pytest.raises(NativeFormatPlanError, match="PARAGRAPH_PROPERTY_UNSUPPORTED") as err:
        build_native_format_plan(src, out, stats, **ctx)
    assert err.value.evidence["property_name"] == "rPr"
    assert "private" not in repr(err.value.evidence)
    if case in ("size", "bidi"):
        evidence = err.value.evidence
        assert evidence["property_action"] == "validate_paragraph_mark"
        assert evidence["observed_part"] == ("sz" if case == "size" else "rtl")
        assert evidence["property_range_start"] == ctx["host_snapshot"]["paragraphs"][1]["range_start"]
        assert evidence["property_range_end"] == ctx["host_snapshot"]["paragraphs"][1]["range_end"]


@pytest.mark.parametrize("case", ["ins", "del", "rPrChange", "vanish", "webHidden", "foreign",
                                  "duplicate", "unknown", "nested", "attr", "malformed"])
def test_unsupported_end_mark_is_not_dropped_or_logged_verbatim(case):
    ppr = Document().add_paragraph("sample")._p.get_or_add_pPr()
    mark = _wps_chinese_mark(ppr)
    if case == "foreign":
        mark[1].tag = "{urn:private}lang"
    elif case == "duplicate":
        mark.append(OxmlElement("w:lang"))
    elif case == "unknown":
        mark.append(OxmlElement("w:privateElement"))
    elif case == "nested":
        mark[1].append(OxmlElement("w:privateElement"))
    elif case == "attr":
        mark[0].set(qn("w:privateAttr"), "private-data")
    elif case == "malformed":
        mark[1].tail = "private-text"
    else:
        mark.append(OxmlElement("w:" + case))
    with pytest.raises(NativeFormatPlanError, match="PARAGRAPH_PROPERTY_UNSUPPORTED") as invalid:
        _paragraph_values(ppr, source_direct=True)
    with pytest.raises(NativeFormatPlanError, match="PARAGRAPH_PROPERTY_UNSUPPORTED"):
        _paragraph_values(ppr, source_direct=True, preserve_mark=True)
    assert invalid.value.evidence["property_name"] == "rPr"
    assert "private" not in repr(invalid.value.evidence)
    if case in ("unknown", "foreign"):
        assert invalid.value.evidence["observed_part"] == "unmapped"


@pytest.mark.parametrize("case", ["plain", "gap", "table", "numbering", "break", "content", "bad_next",
                                  "different_id", "no_anchor", "later", "wide"])
def test_two_position_first_empty_is_never_a_writable_range(case):
    doc = Document()
    texts = ["", "", "独立锚点😀" if case != "no_anchor" else ""]
    for text in texts:
        doc.add_paragraph(text)
    rows = _host(texts)
    first, second, last = rows["paragraphs"]
    first["range_end"] += 1
    for row in (second, last):
        row["range_start"] += 1
        row["range_end"] += 1
    if case == "gap":
        last["range_end"] += 1
        last["range_start"] += 1
    elif case == "table":
        first["is_in_table"] = True
    elif case == "numbering":
        first["numbering_witness"] = {"list_type": 1}
    elif case == "break":
        doc.paragraphs[0]._p.get_or_add_pPr().append(OxmlElement("w:sectPr"))
    elif case == "content":
        doc.paragraphs[0].add_run("changed")
    elif case == "bad_next":
        last["raw_text"] = "other"
    elif case == "different_id":
        doc.paragraphs[0]._p.set(qn("w14:paraId"), "00000001")
        first["native_para_id"] = 2
    elif case == "later":
        first["range_end"] -= 1
        second["range_start"] -= 1
    elif case == "wide":
        first["range_end"] += 1
        second["range_start"] += 1
        second["range_end"] += 1
        last["range_start"] += 1
        last["range_end"] += 1
    retained = set()
    if case == "plain":
        assert _host_rows(rows, doc, leading_empty=retained)[2]["range_start"] == 3
        assert retained == {0}
    else:
        with pytest.raises(NativeFormatPlanError):
            _host_rows(rows, doc, leading_empty=retained)


@pytest.mark.parametrize("case", ["both", "paragraph", "font", "plain", "mark", "language", "hint", "navigation",
                                  "no_mark", "metadata", "mark_and_language", "preserve_layout"])
def test_cleanup_only_authorizes_reconstructable_direct_format_in_scope(tmp_path, case):
    def edit(doc):
        for paragraph in doc.paragraphs:
            if case not in {"font", "plain", "metadata"}:
                paragraph.alignment = 2
            if case not in {"paragraph", "plain", "metadata"}:
                paragraph.runs[0].font.size = Pt(35)
        p = doc.paragraphs[1]._p
        if case in ("mark", "metadata", "mark_and_language"):
            _wps_chinese_mark(p.get_or_add_pPr())
        if case in ("language", "metadata", "mark_and_language"):
            lang = OxmlElement("w:lang")
            lang.set(qn("w:val"), "en-US")
            p.r_lst[0].get_or_add_rPr().append(lang)
        if case in ("hint", "metadata"):
            p.r_lst[0].get_or_add_rPr().get_or_add_rFonts().set(qn("w:hint"), "eastAsia")
        elif case == "preserve_layout":
            p.get_or_add_pPr().append(OxmlElement("w:wordWrap"))
        elif case == "navigation":
            for tag in ("bookmarkStart", "bookmarkEnd"):
                mark = OxmlElement("w:" + tag)
                mark.set(qn("w:id"), "42")
                if tag == "bookmarkStart":
                    mark.set(qn("w:name"), "_GoBack")
                p.append(mark)

    src, out, stats, ctx = _render(tmp_path, edit=edit, strict=True)
    if case == "no_mark":
        ctx["host_snapshot"]["paragraphs"][-1]["range_end"] -= 1
    old = build_native_format_plan(src, out, stats, **ctx)
    decisions = Counter()
    new = build_native_format_plan(src, out, stats, **ctx, enable_direct_cleanup=True, cleanup_decisions=decisions)
    row, = new["paragraphs"]
    assert row["host_paragraph_index"] == 1
    expected = {"both": {"paragraph": True, "font": True}, "paragraph": {"paragraph": True}, "font": {"font": True},
                "mark": {"paragraph": True, "font": True}, "hint": {"paragraph": True},
                "language": {"paragraph": True}, "mark_and_language": {"paragraph": True},
                "preserve_layout": {"font": True}}
    assert sum(decisions.values()) == 2
    if case == "metadata":
        assert decisions == {("font", "no_direct_format"): 1, ("paragraph", "no_direct_format"): 1}
    if case in ("language", "mark_and_language", "hint"):
        assert decisions[("font", "preserve_language_or_hint")] == 1
    if case in ("mark", "mark_and_language", "language", "metadata", "preserve_layout"):
        assert row["verify_source_layout"]
        legacy = build_native_format_plan(src, out, stats, **ctx, enable_direct_cleanup=True, cleanup_with_layout=False)
        assert legacy == old
    assert row.pop("direct_cleanup", None) == expected.get(case)
    assert old == new


def test_wps_paragraph_reset_cannot_discard_paragraph_identity(tmp_path):
    def edit(doc):
        p = doc.paragraphs[1]
        p._p.set(qn("w14:paraId"), "5AE614A2")
        p.alignment = 2
        p.runs[0].font.size = Pt(35)

    src, out, stats, ctx = _render(tmp_path, edit=edit, strict=True)
    row, = build_native_format_plan(src, out, stats, **ctx, enable_direct_cleanup=True,
                                    template_cleanup=True)["paragraphs"]
    assert row["direct_cleanup"] == {"font": True}
    assert row["format"]["Alignment"] != 2
    assert row["runs"][0]["font"]["Size"] != 35


def test_strict_inline_heading1_keeps_period_and_body_font(tmp_path):
    lead = "一、总体要求。"
    body = "扎实推进各项工作，确保年度任务顺利完成。"
    src, out, stats, ctx = _render(tmp_path, texts=(lead + body,), strict=True, selected=None)
    assert [p.text for p in Document(out).paragraphs] == [lead + body]
    row, = build_native_format_plan(src, out, stats, **ctx, enable_verified_page_boxes=True,
                                    enable_native_grid=True)["paragraphs"]
    assert row["style_id"] == "Heading1"
    assert {r["font"]["NameFarEast"] for r in row["runs"] if r["end_utf16"] <= len(lead)} == {"黑体"}
    assert {r["font"]["NameFarEast"] for r in row["runs"] if r["start_utf16"] >= len(lead)} == {"仿宋_GB2312"}


def test_leading_empty_and_unmapped_end_mark_have_live_receipts(tmp_path):
    from apps.wps.control.native_structure_receipt import freeze_native_structure, verify_native_structure

    def edit(doc):
        mark = OxmlElement("w:rPr")
        doc.paragraphs[1]._p.get_or_add_pPr().append(mark)
        for tag in ("b", "i", "bCs", "iCs", "caps", "smallCaps", "strike", "noProof", "outline"):
            mark.append(OxmlElement("w:" + tag))

    src, out, stats, ctx = _render(tmp_path, texts=("", "一、这是测试标题", "这是原有正文。"),
                                   edit=edit, strict=True, selected=None, preserve_sections=True)
    rows = ctx["host_snapshot"]["paragraphs"]
    for index, row in enumerate(rows):
        row["range_end"] += 1
        row["range_start"] += int(index > 0)
    preserved = []
    plan = build_native_format_plan(src, out, stats, **ctx, preservation_log=preserved,
                                    enable_native_grid=True, enable_verified_page_boxes=True)
    assert all(row["source_index"] for row in plan["paragraphs"])
    assert next(row for row in plan["paragraphs"] if row["source_index"] == 1)["verify_source_layout"]
    assert "outline" not in repr(plan)
    assert not any(row["style_id"] == "Normal" for row in plan["styles"])
    assert any(r["property_action"] == "preserve_leading_empty" for r in preserved)
    expected = freeze_native_structure(plan, preservation_records=preserved)
    assert expected.retained_rows == (0,)
    assert 1 in expected.source_layout_rows
    verify_native_structure(src.read_bytes(), Document(src), expected)
    for idx in [0, 1]:
        live = Document(src)
        if idx == 0:
            live.paragraphs[0].add_run("unexpected")
        else:
            live.paragraphs[1]._p.xpath("./w:pPr/w:rPr/w:outline")[0].set(qn("w:val"), "0")
        with pytest.raises(NativeFormatPlanError) as exc:
            verify_native_structure(src.read_bytes(), live, expected)
        assert exc.value.evidence["source_index"] == idx
        assert "outline" not in repr(exc.value.evidence)


def test_legacy_marker_font_sizes_and_language_runs_survive_run_splits(tmp_path):
    def language(run):
        lang = OxmlElement("w:lang")
        lang.set(qn("w:val"), "en-US")
        lang.set(qn("w:eastAsia"), "zh-CN")
        run._r.get_or_add_rPr().append(lang)
        return lang

    def edit(doc):
        marker = OxmlElement("w:rPr")
        for name in ("sz", "szCs"):
            node = OxmlElement("w:" + name)
            node.set(qn("w:val"), "56")
            marker.append(node)
        doc.paragraphs[0]._p.get_or_add_pPr().append(marker)
        language(doc.paragraphs[1].runs[0])

    src, out, stats, ctx = _render(tmp_path, texts=("关于测试的通知", "正文😀ABC。"), selected=None,
                                   edit=edit, preserve_sections=True, strict=True)
    plan = build_native_format_plan(src, out, stats, **ctx)
    assert [row["verify_source_layout"] for row in plan["paragraphs"]] == [True, True]
    original, live = Document(src), Document(src)
    p = live.paragraphs[1]
    p.runs[0].text = "正文😀"
    last = language(p.add_run("ABC。"))
    verify_source_paragraph_layout(original, live, (0, 1))
    last.set(qn("w:val"), "fr-FR")
    with pytest.raises(NativeFormatPlanError, match="SOURCE_LAYOUT_CHANGED") as change:
        verify_source_paragraph_layout(original, live, (0, 1))
    assert change.value.evidence["property_name"] == "lang"
    assert change.value.evidence["source_index"] == 1


@pytest.mark.parametrize("empty", [False, True])
def test_mark_readback_distinguishes_equivalent_case_from_added_hidden_text(empty):
    def sample(color, language):
        doc = Document()
        mark = OxmlElement("w:rPr")
        doc.add_paragraph("sample")._p.get_or_add_pPr().append(mark)
        if not empty:
            for tag, value in (("color", color), ("lang", language)):
                item = OxmlElement("w:" + tag)
                item.set(qn("w:val"), value)
                mark.append(item)
        return doc, mark

    original, _ = sample("aa1122", "en-US")
    live, mark = sample("AA1122", "EN-us")
    verify_source_paragraph_layout(original, live, [0])
    mark.append(OxmlElement("w:vanish"))
    with pytest.raises(NativeFormatPlanError) as hidden:
        verify_source_paragraph_layout(original, live, [0])
    assert hidden.value.evidence["observed_part"] == "vanish"


def test_full_default_floating_page_fields_are_not_approximated(tmp_path):
    src, out, stats, ctx = _render(tmp_path, selected=None)
    rendered = Document(out)
    assert rendered.sections[0]._sectPr.find(qn("w:footerReference")) is not None
    with pytest.raises(NativeFormatPlanError, match="SECTION_STRUCTURE_UNSUPPORTED") as err:
        build_native_format_plan(src, out, stats, **ctx)
    assert err.value.evidence["section_index"] == 0
    assert "footerReference" in err.value.evidence["failure_reason"].split(",")
    assert err.value.evidence["source_footer_count"] == 0
    assert err.value.evidence["target_footer_count"] >= 1
    assert err.value.evidence["page_box_plan_ready"] is True
    with pytest.raises(NativeFormatPlanError, match="GRID_PITCH_UNSUPPORTED"):
        build_native_format_plan(src, out, stats, enable_verified_page_boxes=True, **ctx)



@pytest.mark.parametrize(("pad", "width"), [("      ", 3), ("　　", 2), ("", 0)])
def test_native_attachment_note_numbers_align_without_editing_text(tmp_path, pad, width):
    texts = (
        "关于开展社区公共服务专项核查的通知", "各社区服务站：",
        "请各社区按要求组织开展核查，并及时报送有关材料。",
        "附件：1. 公共服务核查清单", pad + "2. 问题整改记录表" + "长期跟踪" * 12,
        "10. 工作计划", "社区公共服务中心", "2026年12月10日",
    )
    def previous_outline(doc):
        for paragraph in doc.paragraphs[3:5]:
            paragraph.paragraph_format.left_indent = Pt(48)
            paragraph.paragraph_format.right_indent = Pt(24)
            paragraph.paragraph_format.first_line_indent = Pt(12)
            node = OxmlElement("w:outlineLvl")
            node.set(qn("w:val"), "2")
            paragraph._p.get_or_add_pPr().append(node)

    src, out, stats, ctx = _render(tmp_path, texts, selected=None, strict=True,
                                  edit=previous_outline if width == 3 else None)
    plan = build_native_format_plan(src, out, stats, enable_verified_page_boxes=True,
                                    enable_native_grid=True, **ctx)
    rendered = Document(out)
    assert [p.text for p in rendered.paragraphs] == list(texts)
    assert [r["style_id"] for r in plan["paragraphs"][:2]] == ["DCT-Title", "DCT-Recipient"]
    notes = [r for r in plan["paragraphs"] if r["style_id"].startswith("DCT-AttachmentNote")]
    assert [r["source_index"] for r in notes] == [3, 4, 5]
    # For a literal six-space item the user's two rows have identical ruler
    # positions. A separate unpadded row starts with its digit instead.
    for row, prefix, wrap in zip(notes, (3, width, 0), (4.5, 4.5 if width == 3 else 6.5, 7)):
        fmt = row["format"]
        left = fmt["CharacterUnitLeftIndent"]
        hanging = -fmt["CharacterUnitFirstLineIndent"]
        assert left + prefix == 5
        assert left + hanging == wrap
        if prefix == 3:
            assert (left, hanging) == (2, 2.5)
        assert fmt["CharacterUnitRightIndent"] == 0 and fmt["Alignment"] == 0
        assert fmt["OutlineLevel"] == 10
        assert fmt["LineUnitBefore"] == (1 if row["source_index"] == 3 else 0)
        assert fmt["LineUnitAfter"] == 0
        assert (fmt["LineSpacingRule"], fmt["LineSpacing"]) == (4, 28)
        assert fmt["DisableLineHeightGrid"] is False
        ind = rendered.paragraphs[row["source_index"]]._p.find(qn("w:pPr") + "/" + qn("w:ind"))
        assert int(ind.get(qn("w:leftChars"))) == wrap * 100
        assert int(ind.get(qn("w:hangingChars"))) == hanging * 100
        assert qn("w:firstLineChars") not in ind.attrib and qn("w:firstLine") not in ind.attrib
    if width == 3:
        stats[TRACE_KEY][3]["attachment_text_before"] = 4.5
        with pytest.raises(NativeFormatPlanError, match="SOURCE_MAPPING"):
            build_native_format_plan(src, out, stats, enable_verified_page_boxes=True,
                                     enable_native_grid=True, **ctx)


def test_custom_attachment_layout_keeps_original_spacing_and_has_no_default_ruler(tmp_path):
    src, out = tmp_path / "source.docx", tmp_path / "expected.docx"
    texts = ("关于开展社区公共服务专项核查的通知", "各社区服务站：", "请各社区按要求开展工作。",
             "附件：1. 公共服务核查清单", "      2. 问题整改记录表", "社区公共服务中心", "2026年12月10日")
    doc = Document()
    for text in texts:
        doc.add_paragraph(text)
    doc.save(src)
    styles = [{} for _ in range(24)]
    styles[17] = {"indent": 0, "left_indent": 3.5, "right_indent": 1.5, "spacing_before": 2.5, "spacing_after": 1}
    styles[18] = {"indent": 0, "left_indent": 7}
    snapshot = _host(texts)
    result = format_current_document(
        str(src), str(out), operation_id="custom-note", request_id="custom-layout", log_dir=tmp_path,
        host_snapshot=snapshot, format_config={"styles": styles}, recognition_relay=lambda doc, _kind: doc,
        capture_native_provenance=True, strict_source_trial=True,
    )
    assert not any("attachment_text_before" in row for row in result.export_stats[TRACE_KEY])
    plan = build_native_format_plan(
        src, out, result.export_stats, host_snapshot=snapshot, host_generation=1,
        document_identity=snapshot["document_identity"], document_revision="flat-opc-revision",
        enable_verified_page_boxes=True, enable_native_grid=True,
    )
    rendered = Document(out)
    assert [p.text for p in rendered.paragraphs] == list(texts)
    notes = [r for r in plan["paragraphs"] if r["style_id"].startswith("DCT-AttachmentNote")]
    assert len(notes) == 2
    first = notes[0]["format"]
    assert (first["LineUnitBefore"], first["LineUnitAfter"], first["CharacterUnitRightIndent"]) == (2.5, 1, 1.5)
    for row in notes:
        ind = rendered.paragraphs[row["source_index"]]._p.pPr.find(qn("w:ind"))
        assert row["format"]["CharacterUnitLeftIndent"] == int(ind.get(qn("w:leftChars"))) / 100


def test_whole_native_plan_resets_default_word_heading_keep_flags(tmp_path):
    texts = (
        "\u5173\u4e8e\u5f00\u5c55\u793e\u533a\u68c0\u67e5\u7684\u901a\u77e5",
        "\u5404\u793e\u533a\uff1a", "\u4e00\u3001\u5de5\u4f5c\u76ee\u6807",
        "\u505a\u597d\u516c\u5171\u670d\u52a1\u6392\u67e5\u5de5\u4f5c\u3002",
    )
    raw, out, stats, ctx = _render(tmp_path, texts, selected=None, strict=True)
    grid_plan = build_native_format_plan(raw, out, stats, enable_verified_page_boxes=True,
                                        enable_native_grid=True, **ctx)
    section, = grid_plan["sections"]
    assert section["text_grid"] == {"chars": 28, "lines": 22, "char_space": -842, "line_pitch": 560}
    assert not {"LayoutMode", "CharsLine", "LinesPage"} & section["format"].keys()
    assert all("NoSpaceBetweenParagraphsOfSameStyle" not in p["format"] for p in grid_plan["paragraphs"])
    # Isolate heading/style behavior from the independent native grid migration.
    target_grid = dict(Document(out).sections[0]._sectPr.find(qn("w:docGrid")).attrib)

    def seed_grid(doc):
        doc.sections[0]._sectPr.find(qn("w:docGrid")).attrib.update(target_grid)

    src, out, stats, ctx = _render(tmp_path, texts, selected=None, strict=True, edit=seed_grid)
    plan = build_native_format_plan(src, out, stats, enable_verified_page_boxes=True, **ctx)
    heading = next(row for row in plan["paragraphs"] if row["style_id"] == "Heading1")
    style = next(row for row in plan["styles"] if row["style_id"] == "Heading1")
    for formal_format in (heading["format"], style["format"]):
        assert formal_format["KeepWithNext"] is False
        assert formal_format["KeepTogether"] is False
    assert any(row["style_id"] == "DCT-Title" and not row["source_exists"] for row in plan["styles"])



def test_contextual_spacing_is_off_only_when_the_resolved_value_is_false():
    doc = Document()
    para = doc.add_paragraph("ordinary")
    def off():
        return _contextual_spacing_effectively_off(para, doc, _style_map(doc))
    assert off()
    style_flag = OxmlElement("w:contextualSpacing")
    doc.styles["Normal"]._element.get_or_add_pPr().append(style_flag)
    assert not off()
    direct_flag = OxmlElement("w:contextualSpacing")
    direct_flag.set(qn("w:val"), "0")
    para._p.get_or_add_pPr().append(direct_flag)
    assert off()


@pytest.mark.parametrize("alignment,expected", [
    ("无网格", {"layout_mode": 0}),
    ("只指定行网格", {"layout_mode": 2, "lines": 24, "line_pitch": 520}),
    ("文字对齐字符网络", {"lines": 24, "line_pitch": 520, "chars": 30, "char_space": 3037}),
    ("只指定字符网格", {"layout_mode": 3, "lines": 24, "line_pitch": 520, "chars": 30, "char_space": 3037}),
])
def test_wps_grid_plan_without_new_page_boxes_checks_active_axes(tmp_path, alignment, expected):
    from copy import deepcopy
    from apps.wps.control.native_format_plan import verify_page_box_preservation
    from tests.wps.support.wps_app_support import load_active_format_profile

    config = deepcopy(load_active_format_profile()["format_config"])
    config["page"].update(grid_alignment=alignment, lines_per_page=24, chars_per_line=30, line_spacing_pt=26)
    config["page_number"]["enabled"] = False
    config["styles"][5].update(size="四号", line_spacing_pt=23)
    text = "普通正文内容。"
    source, output = tmp_path / "grid-input.docx", tmp_path / "grid-reference.docx"
    doc = Document()
    doc.add_paragraph(text)
    doc.save(source)
    host = _host([text])
    rendered = format_current_document(
        str(source), str(output), operation_id="grid-test", request_id="grid-test", log_dir=tmp_path,
        format_config=config, recognition_relay=lambda doc, _kind: doc,
        host_snapshot=host, capture_native_provenance=True, strict_source_trial=True,
    )
    plan = build_native_format_plan(
        source, output, rendered.export_stats, host_snapshot=host,
        document_identity=host["document_identity"], document_revision="flat-opc-revision",
        host_generation=1, enable_verified_page_boxes=True, enable_native_grid=True,
    )
    assert "page_boxes" not in plan
    assert plan["sections"][0]["text_grid"] == expected
    normal = next(style for style in plan["styles"] if style["style_id"] == "Normal")
    assert normal["font"]["Size"] == 14
    assert normal["format"]["LineSpacing"] == 23
    live = Document(source)
    section = live.sections[0]._sectPr
    grid = section.find(qn("w:docGrid"))
    grid.attrib.clear()
    grid.attrib.update(Document(output).sections[0]._sectPr.find(qn("w:docGrid")).attrib)
    # WPS only persists active pitches in its section XML, not the COM counts.
    for key in ("linesPerPage", "charsPerLine"):
        grid.attrib.pop(qn("w:" + key), None)
    def verify():
        verify_page_box_preservation(Document(source), live, None, plan["sections"])
    verify()
    if not expected.get("lines"):
        section.remove(grid)
        verify()
        section.append(grid)
    value = "charSpace" if "chars" in expected else "linePitch"
    grid.set(qn("w:" + value), str(expected.get("char_space", expected.get("line_pitch", 0)) + 1))
    with pytest.raises(NativeFormatPlanError, match="SECTION_GRID_UNSUPPORTED"):
        verify()


@pytest.mark.parametrize("mutation", ["footer", "header", "even", "grid_type", "grid_duplicate"])
def test_native_grid_without_page_numbers_does_not_ignore_unowned_changes(mutation):
    from apps.wps.control.native_format_plan import verify_page_box_preservation

    original, actual = Document(), Document()
    planned = [{"section_index": 0, "format": {}, "text_grid": {"layout_mode": 0}}]
    section = actual.sections[0]
    grid = section._sectPr.find(qn("w:docGrid"))
    grid.attrib.clear()
    grid.set(qn("w:type"), "default")
    if mutation in {"footer", "header"}:
        getattr(section, mutation).paragraphs[0].text = "unowned change"
    elif mutation == "even":
        actual.settings.odd_and_even_pages_header_footer = True
    elif mutation == "grid_type":
        grid.set(qn("w:type"), "lines")
    elif mutation == "grid_duplicate":
        section._sectPr.append(OxmlElement("w:docGrid"))
    with pytest.raises(NativeFormatPlanError, match="SECTION_STRUCTURE|DOCUMENT_SETTINGS|SECTION_GRID"):
        verify_page_box_preservation(original, actual, None, planned)


def test_full_native_keeps_landscape_geometry_when_profile_grid_will_not_fit(tmp_path):
    from docx.enum.section import WD_ORIENT
    from docx.shared import Inches

    def landscape(document):
        page = document.sections[0]
        page.orientation = WD_ORIENT.LANDSCAPE
        page.page_width, page.page_height = Inches(11), Inches(8.5)

    source, rendered, stats, ctx = _render(tmp_path, strict=True, selected=None, edit=landscape)
    plan = build_native_format_plan(source, rendered, stats, enable_verified_page_boxes=True,
                                    enable_native_grid=True, **ctx)
    assert stats["native_sections_preserved"] and plan["preserve_section_layout"]
    assert plan["paragraphs"] and not plan["sections"] and "page_boxes" not in plan
    before, after = Document(source), Document(rendered)
    assert [p.text for p in before.paragraphs] == [p.text for p in after.paragraphs]
    verify_protected_attachment_breaks(before, after, (), preserve_section_layout=True)
    after.sections[0].bottom_margin = Inches(0.75)
    with pytest.raises(NativeFormatPlanError, match="PROTECTED_STRUCTURE_CHANGED"):
        verify_protected_attachment_breaks(before, after, (), preserve_section_layout=True)


def test_native_grid_height_conflict_distinguishes_physical_limit_from_host_rounding():
    source, target = Document(), Document()
    sec = target.sections[0]._sectPr
    sec.find(qn("w:pgSz")).set(qn("w:h"), "16840")
    sec.find(qn("w:pgMar")).attrib.update({qn("w:top"): "2098", qn("w:bottom"): "1984"})
    grid = sec.find(qn("w:docGrid"))
    grid.attrib.clear()
    grid.attrib.update({qn("w:type"): "lines", qn("w:linesPerPage"): "26", qn("w:linePitch"): "560"})
    with pytest.raises(NativeFormatPlanError, match="GRID_HEIGHT_CONFLICT") as exc:
        _section_operations(source, target, False, enable_native_grid=True)
    assert exc.value.evidence == {
        "section_index": 0, "property_name": "LinesPage", "lines_per_page": 26, "line_spacing_pt": 28,
        "property_action": "fit_grid_twips", "expected_value": 14560, "observed_value": 12758,
    }
    for count in (21, 22):
        grid.set(qn("w:linesPerPage"), str(count))
        op, = _section_operations(source, target, False, enable_native_grid=True)
        assert op["text_grid"] == {"layout_mode": 2, "lines": count, "line_pitch": 560}
    with pytest.raises(NativeFormatPlanError, match="OUTSIDE_SCOPE"):
        _section_operations(source, target, True, enable_native_grid=True)


def test_final_page_grid_and_units_extracted_without_profile_lookup():
    src, rendered = Document(), Document()
    section = rendered.sections[0]
    section.top_margin = Pt(90)
    grid = section._sectPr.find(qn("w:docGrid"))
    for k, v in {"type": "linesAndChars", "charsPerLine": "28", "linesPerPage": "22",
                 "linePitch": "560", "charSpace": "-842"}.items():
        grid.set(qn("w:" + k), v)
        src.sections[0]._sectPr.find(qn("w:docGrid")).set(qn("w:" + k), v)
    plan, = _section_operations(src, rendered, False)
    assert (plan["format"]["CharsLine"], plan["format"]["LinesPage"]) == (28, 22)
    assert plan["format"]["TopMargin"] == 90
    grid.set(qn("w:linePitch"), "600")
    with pytest.raises(NativeFormatPlanError, match="GRID_PITCH_UNSUPPORTED") as err:
        _section_operations(src, rendered, False)
    assert err.value.evidence == {
        "section_index": 0, "source_grid_present": True,
        "grid_char_space_matches": True, "grid_line_pitch_matches": False,
    }



@pytest.mark.parametrize("tag,value,duplicate,semantically_equal", [
    ("displayHorizontalDrawingGridEvery", "1", False, True),
    ("displayVerticalDrawingGridEvery", "1", False, True),
    ("displayHorizontalDrawingGridEvery", "2", False, False),
    ("displayVerticalDrawingGridEvery", "1", True, False),
    ("drawingGridHorizontalSpacing", "180", False, False),
    ("drawingGridHorizontalOrigin", "0", False, False),
])
def test_only_exact_default_drawing_display_values_are_equivalent(tag, value, duplicate, semantically_equal):
    source, live = Document(), Document()
    el = OxmlElement("w:" + tag)
    el.set(qn("w:val"), value)
    live.settings._element.append(el)
    if duplicate:
        dupe = OxmlElement("w:" + tag)
        dupe.set(qn("w:val"), value)
        live.settings._element.append(dupe)
    from apps.wps.control.native_format_plan import _page_settings_signature

    assert (_page_settings_signature(source, native_grid=True)
            == _page_settings_signature(live, native_grid=True)) is semantically_equal
    assert _settings_for_native_verification(source) != _settings_for_native_verification(live)
    assert (
        _settings_for_native_verification(source, allow_explicit_grid_defaults=True)
        == _settings_for_native_verification(live, allow_explicit_grid_defaults=True)
    ) is semantically_equal



@pytest.mark.parametrize("kind", ["footnotes", "endnotes"])
def test_grid_reflow_accepts_only_unused_note_separators(kind):
    prefix = kind[:-1]
    xml = '<w:{k} xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">{body}</w:{k}>'
    def part(indent="", main=""):
        body = "".join(
            f'<w:{prefix} w:type="{tag}" w:id="{i}"><w:p><w:pPr><w:spacing w:line="240" '
            f'w:lineRule="auto"/>{indent}</w:pPr><w:r><w:{tag}/>{main}</w:r></w:p></w:{prefix}>'
            for i, tag in enumerate(("separator", "continuationSeparator"))
        )
        return SimpleNamespace(content_type=kind, rels={}, blob=xml.format(k=kind, body=body).encode())
    unchanged = _empty_note_separators_signature(part(), kind)
    assert unchanged
    assert _empty_note_separators_signature(part('<w:ind w:firstLine="632"/>'), kind) == unchanged
    assert _empty_note_separators_signature(part(main="<w:t>protected</w:t>"), kind) is None
    assert _empty_note_separators_signature(part('<w:ind w:hanging="632"/>'), kind) is None
    with_rels = part()
    with_rels.rels = {"rId1": object()}
    assert _empty_note_separators_signature(with_rels, kind) is None


def test_run_color_spacing_and_vertical_alignment_are_host_units():
    para = Document().add_paragraph()
    run = para.add_run("测试")
    run.font.color.rgb = RGBColor.from_string("123456")
    run.font.superscript = True
    spacing = OxmlElement("w:spacing")
    spacing.set(qn("w:val"), "-5")
    run._r.get_or_add_rPr().append(spacing)
    assert _font_values(run._r.rPr) == {
        "Color": 0x563412, "Superscript": True, "Subscript": False, "Spacing": -0.25,
    }


def test_protected_attachment_break_verifies_only_pagination():
    source = Document()
    p = source.add_paragraph("Attachment heading")
    p.add_run()._r.append(OxmlElement("w:drawing"))
    buffer = BytesIO()
    source.save(buffer)
    target = Document(BytesIO(buffer.getvalue()))
    target.paragraphs[0].paragraph_format.page_break_before = True
    verify_protected_attachment_breaks(source, target, (0,))

    target.paragraphs[0].paragraph_format.keep_with_next = True
    with pytest.raises(NativeFormatPlanError, match="PROTECTED_RANGE"):
        verify_protected_attachment_breaks(source, target, (0,))

def test_attachment_verifier_checks_preexisting_contextual_spacing_when_page_numbers_are_reused():
    source = Document()
    p = source.add_paragraph("Body")
    flag = OxmlElement("w:contextualSpacing")
    flag.set(qn("w:val"), "0")
    p._p.get_or_add_pPr().append(flag)
    source.add_paragraph("Attachment")
    buffer = BytesIO()
    source.save(buffer)
    target = Document(BytesIO(buffer.getvalue()))
    target.paragraphs[1].paragraph_format.page_break_before = True
    verify_protected_attachment_breaks(source, target, (1,))
    target.paragraphs[0]._p.pPr.find(qn("w:contextualSpacing")).set(qn("w:val"), "1")
    with pytest.raises(NativeFormatPlanError, match="PARAGRAPH_PROPERTY_UNSUPPORTED"):
        verify_protected_attachment_breaks(source, target, (1,))


def test_reused_native_page_numbers_do_not_ignore_custom_start(monkeypatch):
    from apps.wps.control import native_format_plan as planner

    source, rendered = Document(), Document()
    monkeypatch.setattr(planner, "read_engine_outside_page_boxes", lambda _: [{"kind": "default"}])
    monkeypatch.setattr(planner, "verify_native_page_box_parts", lambda *_, allow_legacy_vml: not allow_legacy_vml)
    assert planner._existing_page_numbers_equivalent(source, rendered)

    p = OxmlElement("w:pgNumType")
    p.set(qn("w:fmt"), "decimal")
    p.set(qn("w:start"), "7")
    source.sections[0]._sectPr.append(p)
    assert not planner._existing_page_numbers_equivalent(source, rendered)


@pytest.mark.parametrize("change,accepted", [
    ("matching", True), ("width", False), ("incomplete", False), ("extra_attr", False),
    ("grid_span", False), ("cell_text", False), ("duplicate", False), ("other_row_property", False),
    ("reordered", False), ("attribute_order", False), ("bordered", True),
    ("bordered-change", False), ("bordered-override", False), ("bordered-duplicate", False),
])
def test_live_table_skeleton_only_allows_exact_wps_margin_repetition(change, accepted):
    from copy import deepcopy
    from lxml.etree import tostring

    source = Document()
    table = source.add_table(rows=1, cols=2)
    table.cell(0, 0).text = "keep"
    margin = OxmlElement("w:tblCellMar")
    for name, width in (("top", "0"), ("left", "108"), ("bottom", "0"), ("right", "108")):
        edge = OxmlElement("w:" + name)
        edge.set(qn("w:w"), width)
        edge.set(qn("w:type"), "dxa")
        margin.append(edge)
    table._tbl.tblPr.append(margin)
    if change.startswith("bordered"):
        owner = OxmlElement("w:tblPrEx")
        border = OxmlElement("w:tblBorders")
        edge = OxmlElement("w:top")
        edge.set(qn("w:val"), "single")
        border.append(edge)
        owner.append(border)
        table._tbl.tr_lst[0].insert(0, owner)
    data = BytesIO()
    source.save(data)
    target = Document(BytesIO(data.getvalue()))
    tr = target.tables[0]._tbl.tr_lst[0]
    exc = tr.find(qn("w:tblPrEx"))
    if exc is None:
        exc = OxmlElement("w:tblPrEx")
        tr.insert(0, exc)
    mar = deepcopy(margin)
    exc.append(mar)
    if change == "bordered-change":
        exc[0][0].set(qn("w:val"), "double")
    elif change == "bordered-override":
        mar[1].set(qn("w:w"), "107")
    elif change == "bordered-duplicate":
        exc.append(OxmlElement("w:tblCellMar"))
    elif change == "width":
        mar[0].set(qn("w:w"), "1")
    elif change == "incomplete":
        mar.remove(mar[-1])
    elif change == "extra_attr":
        exc.set(qn("w:rsidR"), "00000001")
    elif change == "grid_span":
        span = OxmlElement("w:gridSpan")
        span.set(qn("w:val"), "2")
        tr.tc_lst[0].tcPr.append(span)
    elif change == "cell_text":
        target.tables[0].cell(0, 0).text = "not the same"
    elif change == "duplicate":
        tr.insert(0, deepcopy(exc))
    elif change == "other_row_property":
        exc.append(OxmlElement("w:tblW"))
    elif change == "reordered":
        mar.insert(0, mar[1])
    elif change == "attribute_order":
        value = mar[0].attrib.pop(qn("w:w"))
        mar[0].set(qn("w:w"), value)
    before, actual = tostring(source.tables[0]._tbl), tostring(target.tables[0]._tbl)
    if accepted:
        verify_protected_attachment_breaks(source, target, ())
    else:
        with pytest.raises(NativeFormatPlanError, match="PROTECTED_STRUCTURE_CHANGED"):
            verify_protected_attachment_breaks(source, target, ())
    assert tostring(source.tables[0]._tbl) == before
    assert tostring(target.tables[0]._tbl) == actual


def test_attachment_only_verifier_rejects_unrelated_footer_setting_change():
    source = Document()
    source.add_paragraph("Heading")
    data = BytesIO()
    source.save(data)
    target = Document(BytesIO(data.getvalue()))
    target.paragraphs[0].paragraph_format.page_break_before = True
    section = target.sections[0]
    page_number_format = OxmlElement("w:pgNumType")
    page_number_format.set(qn("w:fmt"), "lowerRoman")
    section._sectPr.append(page_number_format)
    with pytest.raises(NativeFormatPlanError, match="PROTECTED_STRUCTURE_CHANGED"):
        verify_protected_attachment_breaks(source, target, (0,))


def test_source_font_keys_preserve_the_wps_typed_chinese_proofing_language():
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from apps.wps.control.native_format_plan import _source_font_keys

    properties = OxmlElement("w:rPr")
    language = OxmlElement("w:lang")
    language.set(qn("w:eastAsia"), "zh-CN")
    properties.append(language)
    assert _source_font_keys(properties) == set()
    assert properties[0] is language and language.get(qn("w:eastAsia")) == "zh-CN"
    language.set(qn("w:val"), "en-US")
    assert _source_font_keys(properties, direct_run=True) == set()
    with pytest.raises(NativeFormatPlanError, match="FONT_PROPERTY_UNSUPPORTED"):
        _source_font_keys(properties)
    properties.append(OxmlElement("w:lang"))
    with pytest.raises(NativeFormatPlanError, match="FONT_PROPERTY_UNSUPPORTED") as duplicate:
        _source_font_keys(properties, direct_run=True)
    assert duplicate.value.evidence["property_name"] == "lang"

def test_live_contextual_spacing_proof_accepts_off_and_rejects_real_changes():
    from apps.wps.control.native_format_plan import verify_contextual_spacing_off

    doc = Document()
    p = doc.add_paragraph("paragraph")
    verify_contextual_spacing_off(doc, [0])
    spacing = OxmlElement("w:contextualSpacing")
    p._p.get_or_add_pPr().append(spacing)
    with pytest.raises(NativeFormatPlanError, match="PARAGRAPH_PROPERTY_UNSUPPORTED"):
        verify_contextual_spacing_off(doc, [0])


@pytest.mark.parametrize("variant", ["exact", "word_changed", "no_section", "extra_position"])
def test_section_terminal_form_feed_only_binds_to_matching_section_end(variant):
    text = "2026年1月1日"
    document = Document()
    paragraph = document.add_paragraph(text)
    if variant != "no_section":
        paragraph._p.get_or_add_pPr().append(OxmlElement("w:sectPr"))
    host = _host([("X" + text[1:] if variant == "word_changed" else text) + "\f"])
    if variant != "extra_position":
        host["paragraphs"][0]["range_end"] -= 1
    if variant == "exact":
        assert _host_rows(host, document)[0]["_terminal_section_break"]
    else:
        with pytest.raises(NativeFormatPlanError, match="SOURCE_MAPPING"):
            _host_rows(host, document)


@pytest.mark.parametrize("case", ["exact", "no_page_break", "no_section", "extra_marker", "extra_extent",
                                  "changed_text", "wrong_id", "unbound_neighbor", "scoped"])
def test_compound_page_and_section_anchor_requires_both_native_markers_and_exact_binding(case):
    from docx.enum.text import WD_BREAK

    doc = Document()
    for i, value in enumerate(("previous", "body", "next"), 1):
        p = doc.add_paragraph(value)
        p._p.set(qn("w14:paraId"), f"{i:08X}")
    boundary = doc.paragraphs[1]
    if case != "no_page_break":
        boundary.add_run().add_break(WD_BREAK.PAGE)
    if case != "no_section":
        boundary._p.get_or_add_pPr().append(OxmlElement("w:sectPr"))

    middle = ("edit" if case == "changed_text" else "body") + "\f" * (3 if case == "extra_marker" else 2)
    snapshot = _host(("previous", middle, "next"))
    rows = snapshot["paragraphs"]
    for i, row in enumerate(rows, 1):
        row["native_para_id"] = i
    if case == "wrong_id":
        rows[1]["native_para_id"] = 9
    if case == "unbound_neighbor":
        rows[2]["range_start"] += 1
        rows[2]["range_end"] += 1
    if case != "extra_extent":
        rows[1]["range_end"] -= 1
        rows[2]["range_start"] -= 1
        rows[2]["range_end"] -= 1
    retained = None if case == "scoped" else set()
    if case == "exact":
        bound = _host_rows(snapshot, doc, retained=retained)
        assert retained == {1}
        assert bound[1]["raw_text"] == middle
        assert "_terminal_section_break" not in bound[1]
    else:
        with pytest.raises(NativeFormatPlanError, match="SOURCE_MAPPING"):
            _host_rows(snapshot, doc, retained=retained)
        assert not retained


@pytest.mark.parametrize("case", ["exact", "no_window_switch", "file_target", "http_target", "credentials",
                                  "extra_switch", "changed_result", "bad_extent", "missing_end", "duplicate_id",
                                  "other_field", "nested_field", "scoped"])
def test_hyperlink_field_span_is_only_a_proven_readonly_anchor(case):
    doc = Document()
    for i, value in enumerate(("previous", "Before ", "next"), 1):
        para = doc.add_paragraph(value)
        para._p.set(qn("w14:paraId"), f"{i:08X}")
    p = doc.paragraphs[1]

    def marker(kind):
        node = OxmlElement("w:fldChar")
        node.set(qn("w:fldCharType"), kind)
        p.add_run()._r.append(node)

    origin = {"file_target": "file:///invalid.test/private", "http_target": "http://example.invalid/view",
              "credentials": "https://name@example.invalid/view"}.get(case, "https://example.invalid/view")
    keyword = "INCLUDETEXT" if case == "other_field" else "HYPERLINK"
    switch = {"no_window_switch": "", "extra_switch": r' \l "anchor"'}.get(case, r' \t "_blank"')
    instruction_text = f' {keyword} "{origin}"{switch} '
    marker("begin")
    instruction = OxmlElement("w:instrText")
    instruction.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
    instruction.text = instruction_text
    p.add_run()._r.append(instruction)
    marker("separate")
    if case == "nested_field":
        marker("begin")
    p.add_run("result")
    if case != "missing_end":
        marker("end")
    p.add_run(" after")

    visible = p.text if case != "changed_result" else p.text.replace("result", "edited")
    snapshot = _host(("previous", visible, "next"))
    rows = snapshot["paragraphs"]
    for i, row in enumerate(rows, 1):
        row["native_para_id"] = i
    if case == "duplicate_id":
        rows[2]["native_para_id"] = rows[1]["native_para_id"]
    hidden_length = utf16_length(instruction_text) + 3 + (case == "bad_extent")
    rows[1]["range_end"] += hidden_length
    rows[2]["range_start"] += hidden_length
    rows[2]["range_end"] += hidden_length

    retained = None if case == "scoped" else set()
    if case in ("exact", "no_window_switch"):
        result = _host_rows(snapshot, doc, retained=retained)
        assert retained == {1}
        assert result[1]["raw_text"] == visible and result[2]["range_start"] == rows[2]["range_start"]
    else:
        with pytest.raises(NativeFormatPlanError, match="HOST_RANGE_INVALID|SOURCE_MAPPING"):
            _host_rows(snapshot, doc, retained=retained)
        assert not retained


@pytest.mark.parametrize("owner", ["paragraph", "run", "mark"])
def test_template_only_preserves_flat_unknown_values_with_a_bound_receipt(tmp_path, owner):
    def props(doc):
        paragraph = doc.paragraphs[1]
        if owner == "run":
            return paragraph.runs[0]._r.get_or_add_rPr()
        ppr = paragraph._p.get_or_add_pPr()
        if owner == "paragraph":
            return ppr
        if ppr.find(qn("w:rPr")) is None:
            ppr.append(OxmlElement("w:rPr"))
        return ppr.find(qn("w:rPr"))

    def edit(doc):
        doc.paragraphs[1].alignment = 2
        doc.paragraphs[1].runs[0].font.size = Pt(19)
        item = OxmlElement("w:privateFormatting")
        item.set(qn("w:val"), "private-value")
        props(doc).append(item)

    src, out, stats, ctx = _render(tmp_path, edit=edit)
    plan = build_native_format_plan(src, out, stats, **ctx, enable_direct_cleanup=True, template_cleanup=True)
    row, = plan["paragraphs"]
    assert row["verify_source_layout"] and "private" not in repr(plan)
    if owner != "mark":
        assert ("paragraph" if owner == "paragraph" else "font") not in row.get("direct_cleanup", {})
    old, live = Document(src), Document(src)
    verify_source_paragraph_layout(old, live, [1])
    props(live).remove(props(live).find(qn("w:privateFormatting")))
    with pytest.raises(NativeFormatPlanError, match="SOURCE_LAYOUT_CHANGED") as exc:
        verify_source_paragraph_layout(old, live, [1])
    assert "private" not in repr(exc.value.evidence)


@pytest.mark.parametrize("kind", ["rtl", "vanish", "rPrChange", "rStyle", "relationship", "nested"])
def test_template_scalar_fallback_never_consumes_special_run_properties(kind):
    from apps.wps.control.native_format_plan import _source_font_keys

    rpr = OxmlElement("w:rPr")
    prop = OxmlElement("w:" + (kind if kind not in ("nested", "relationship") else "extra"))
    prop.set(qn("w:val"), "1")
    if kind == "nested":
        prop.append(OxmlElement("w:br"))
    if kind == "relationship":
        prop.set(qn("r:id"), "rId1")
    rpr.append(prop)
    with pytest.raises(NativeFormatPlanError):
        _source_font_keys(rpr, direct_run=True, extra_kinds=set())
    if kind == "rtl":
        prop.set(qn("w:val"), "0")
        extra = set()
        assert _source_font_keys(rpr, direct_run=True, extra_kinds=extra) == set()
        assert extra == {"metadata"}


def test_template_checks_each_effect_separately_and_never_resets_an_already_disabled_flag(tmp_path):
    def edit(doc):
        doc.paragraphs[0].runs[0].font.strike = False
        doc.paragraphs[1].runs[0].font.strike = True
        doc.paragraphs[1].runs[0].font.shadow = True

    src, out, stats, ctx = _render(tmp_path, selected=None, edit=edit, strict=True)
    plan = build_native_format_plan(src, out, stats, **ctx, enable_direct_cleanup=True, template_cleanup=True,
                                    enable_native_grid=True, enable_verified_page_boxes=True)
    first, second = plan["paragraphs"]
    assert "decoration_cleanup" not in first and "direct_cleanup" not in first
    assert second["decoration_cleanup"] == {"font": True}
    old, new = Document(src), Document(src)
    new.paragraphs[1].runs[0].font.shadow = False
    events = []
    verify_source_paragraph_layout(old, new, [1], decoration_rows={1: {"font"}},
                                   observe=lambda name, **detail: events.append((name, detail["observed_count"])))
    assert events == [("decoration_cleared", 1), ("decoration_retained", 1)]
    with pytest.raises(NativeFormatPlanError, match="SOURCE_LAYOUT_CHANGED"):
        verify_source_paragraph_layout(old, new, [1])
    new.paragraphs[1].runs[0].font.outline = True
    with pytest.raises(NativeFormatPlanError, match="SOURCE_LAYOUT_CHANGED"):
        verify_source_paragraph_layout(old, new, [1], decoration_rows={1: {"font"}})


@pytest.mark.parametrize("case", ["new", "legacy", "language", "metadata", "missing_mark"])
def test_template_only_resets_reconstructable_decorations_and_verifies_actual_ranges(tmp_path, case):
    from apps.wps.control.native_structure_receipt import freeze_native_structure, verify_native_structure

    def edit(doc):
        p = doc.paragraphs[1]
        fill = OxmlElement("w:shd")
        fill.set(qn("w:val"), "clear")
        fill.set(qn("w:fill"), "AABBCC")
        p._p.get_or_add_pPr().append(fill)
        rpr = p.runs[0]._r.get_or_add_rPr()
        for tag in ("strike", "shadow"):
            rpr.append(OxmlElement("w:" + tag))
        u = OxmlElement("w:u")
        u.set(qn("w:val"), "wave")
        u.set(qn("w:color"), "FF3300")
        rpr.append(u)
        if case in ("language", "metadata"):
            value = OxmlElement("w:lang" if case == "language" else "w14:ligatures")
            value.set(qn("w:val"), "en-US" if case == "language" else "private-value")
            rpr.append(value)

    source, reference, stats, ctx = _render(tmp_path, edit=edit)
    if case == "missing_mark":
        ctx["host_snapshot"]["paragraphs"][1]["range_end"] -= 1
    decisions = Counter()
    plan = build_native_format_plan(source, reference, stats, **ctx, enable_direct_cleanup=True,
                                    template_cleanup=case != "legacy", cleanup_decisions=decisions)
    row, = plan["paragraphs"]
    assert row["verify_source_layout"] and all(run["font"]["Underline"] == 0 for run in row["runs"])
    assert "private-value" not in repr(plan)
    authorized = case not in ("legacy", "missing_mark")
    wanted = {"paragraph": True, **({"font": True} if case == "new" else {})} if authorized else {}
    assert row.get("decoration_cleanup", {}) == row.get("direct_cleanup", {}) == wanted
    expected = freeze_native_structure(plan, preservation_records=[])
    # Mutating the returned Writer payload cannot widen the private receipt.
    row["decoration_cleanup"] = {"paragraph": True, "font": True}
    events = []

    def verify(live):
        verify_native_structure(source.read_bytes(), live, expected, observe=lambda name, detail: events.append((name, detail)))

    live = Document(source)
    verify(live)
    assert sum(name == "decoration_retained" for name, _ in events) == 2
    p = live.paragraphs[1]
    fill = p._p.pPr.find(qn("w:shd"))
    fill.set(qn("w:fill"), "000000")
    with pytest.raises(NativeFormatPlanError, match="SOURCE_LAYOUT_CHANGED"):
        verify(live)
    p._p.pPr.remove(fill)
    if not authorized:
        with pytest.raises(NativeFormatPlanError, match="SOURCE_LAYOUT_CHANGED"):
            verify(live)
        return
    verify(live)
    rpr = p.runs[0]._r.rPr
    for tag in ("strike", "shadow"):
        rpr.remove(rpr.find(qn("w:" + tag)))
    if case != "new":
        with pytest.raises(NativeFormatPlanError, match="SOURCE_LAYOUT_CHANGED"):
            verify(live)
        return
    events.clear()
    verify(live)
    assert {info["property_group"] for name, info in events if name == "decoration_cleared"} == {"font", "paragraph"}
    p.runs[0]._r.get_or_add_rPr().append(OxmlElement("w:dstrike"))
    with pytest.raises(NativeFormatPlanError, match="SOURCE_LAYOUT_CHANGED"):
        verify(live)


def test_template_preserves_proofing_extensions_across_split_runs_and_keeps_target_strict(tmp_path):
    def edit(doc):
        p = doc.paragraphs[1]
        p._p.get_or_add_pPr().append(OxmlElement("w:suppressAutoHyphens"))
        p.runs[0]._r.get_or_add_rPr().append(OxmlElement("w:noProof"))
        p.runs[0].font.size = Pt(23)

    source, reference, stats, ctx = _render(tmp_path, texts=("第一段", "甲😀乙"), edit=edit)
    plan = build_native_format_plan(source, reference, stats, **ctx, enable_direct_cleanup=True, template_cleanup=True)
    row, = plan["paragraphs"]
    assert row["verify_source_layout"] and "direct_cleanup" not in row and "decoration_cleanup" not in row
    assert row["runs"][0]["font"]["Size"] != 23
    old, live = Document(source), Document(source)
    body = live.paragraphs[1]
    body.runs[0].text = "甲😀"
    last = body.add_run("乙")
    with pytest.raises(NativeFormatPlanError, match="SOURCE_LAYOUT_CHANGED"):
        verify_source_paragraph_layout(old, live, (1,))
    last._r.get_or_add_rPr().append(OxmlElement("w:noProof"))
    verify_source_paragraph_layout(old, live, (1,))
    body._p.pPr.remove(body._p.pPr.find(qn("w:suppressAutoHyphens")))
    with pytest.raises(NativeFormatPlanError, match="SOURCE_LAYOUT_CHANGED"):
        verify_source_paragraph_layout(old, live, (1,))
    target = Document(reference)
    target.paragraphs[1].runs[0]._r.get_or_add_rPr().append(OxmlElement("w:shadow"))
    target.save(reference)
    stats[RENDERED_PACKAGE_DIGEST] = package_digest(reference)
    with pytest.raises(NativeFormatPlanError, match="FONT_PROPERTY_UNSUPPORTED"):
        build_native_format_plan(source, reference, stats, **ctx, enable_direct_cleanup=True, template_cleanup=True)


@pytest.mark.parametrize("fill", ["FFFFFF", "A4BDCE"])
def test_native_preserves_unmanaged_paragraph_shading_without_blocking_other_properties(tmp_path, fill):
    from apps.wps.control.native_format_plan import verify_source_paragraph_layout

    def edit(doc):
        shading = OxmlElement("w:shd")
        shading.attrib.update({qn("w:val"): "clear", qn("w:color"): "auto", qn("w:fill"): fill})
        doc.paragraphs[1]._p.get_or_add_pPr().append(shading)

    source, reference, stats, context = _render(tmp_path, strict=True, selected=None, edit=edit)
    plan = build_native_format_plan(source, reference, stats, enable_verified_page_boxes=True,
                                    enable_native_grid=True, **context)
    row = next(row for row in plan["paragraphs"] if row["source_index"] == 1)
    assert row["verify_source_layout"] is True and row["format"]
    assert "Shading" not in row["format"]
    original, actual = Document(source), Document(source)
    actual.paragraphs[1].paragraph_format.space_after = Pt(12)
    verify_source_paragraph_layout(original, actual, [1])
    node, = actual.paragraphs[1]._p.xpath("./w:pPr/w:shd")
    node.set(qn("w:fill"), "auto")
    with pytest.raises(NativeFormatPlanError, match="SOURCE_LAYOUT_CHANGED") as exc:
        verify_source_paragraph_layout(original, actual, [1])
    assert exc.value.evidence["property_name"] == "shd"
    assert exc.value.evidence["property_action"] == "verify_source_shading"


def test_unmanaged_empty_paragraph_tabs_are_verified_not_written(tmp_path):
    from apps.wps.control.native_format_plan import verify_source_paragraph_layout

    def edit(doc):
        tabs = OxmlElement("w:tabs")
        stop = OxmlElement("w:tab")
        stop.attrib.update({qn("w:val"): "left", qn("w:pos"): "1831"})
        tabs.append(stop)
        doc.paragraphs[1]._p.get_or_add_pPr().append(tabs)

    source, reference, stats, context = _render(
        tmp_path, ("First body paragraph", "", "Last body paragraph"), strict=True, selected=None, edit=edit,
    )
    plan = build_native_format_plan(source, reference, stats, enable_verified_page_boxes=True,
                                    enable_native_grid=True, **context)
    row = next(row for row in plan["paragraphs"] if row["source_index"] == 1)
    assert row["verify_source_layout"] is True and not row["runs"] and "TabStops" not in row["format"]
    before, actual = Document(source), Document(source)
    actual.paragraphs[1].paragraph_format.space_after = Pt(16)
    verify_source_paragraph_layout(before, actual, [1])
    tab, = actual.paragraphs[1]._p.xpath("./w:pPr/w:tabs/w:tab")
    tab.set(qn("w:pos"), "1832")
    with pytest.raises(NativeFormatPlanError, match="SOURCE_LAYOUT_CHANGED") as result:
        verify_source_paragraph_layout(before, actual, [1])
    assert result.value.evidence["property_name"] == "tabs"
    before.paragraphs[1].add_run("Now has content")
    with pytest.raises(NativeFormatPlanError, match="PARAGRAPH_PROPERTY_UNSUPPORTED"):
        _paragraph_values(before.paragraphs[1]._p.pPr, source_direct=True)


def test_native_ordinary_run_tabs_are_writable_and_rechecked_at_exact_utf16_offsets(tmp_path):
    from apps.wps.control.native_format_plan import _authored_tab_positions, verify_source_paragraph_layout

    text = "Left\U0001f680\tmiddle\tending paragraph"
    source, reference, stats, context = _render(
        tmp_path, ("First ordinary body paragraph", text, "Last ordinary body paragraph"),
        strict=True, selected=None,
    )
    plan = build_native_format_plan(source, reference, stats, enable_verified_page_boxes=True,
                                    enable_native_grid=True, **context)
    row = next(row for row in plan["paragraphs"] if row["source_index"] == 1)
    assert row["verify_source_layout"] is True and row["runs"]
    original, actual = Document(source), Document(source)
    assert _authored_tab_positions(original.paragraphs[1]) == (6, 13)
    paragraph = actual.paragraphs[1]
    paragraph.clear()
    for part in ("Le", "ft\U0001f680", "\t", "middle\t", "ending paragraph"):
        paragraph.add_run(part)
    verify_source_paragraph_layout(original, actual, [1])
    tab = paragraph._p.xpath("./w:r/w:tab")[0]
    literal = OxmlElement("w:t")
    literal.text = "\t"
    tab.getparent().replace(tab, literal)
    assert paragraph.text == text  # Equal projected text cannot prove the tab node survived.
    with pytest.raises(NativeFormatPlanError, match="SOURCE_LAYOUT_CHANGED") as result:
        verify_source_paragraph_layout(original, actual, [1])
    assert result.value.evidence["property_action"] == "verify_authored_tabs"


@pytest.mark.parametrize("shape", ["attributed_tab", "positioning_tab", "manual_break", "literal"])
def test_nonstandard_tab_controls_do_not_enter_simple_paragraph_write_lane(shape):
    from apps.wps.control.native_format_plan import _simple_paragraph

    paragraph = Document().add_paragraph()
    run = paragraph.add_run("before")
    node = OxmlElement("w:" + {
        "attributed_tab": "tab", "positioning_tab": "ptab", "manual_break": "br", "literal": "t",
    }[shape])
    if shape == "literal":
        node.text = "\t"
    elif shape == "attributed_tab":
        node.set(qn("w:val"), "left")
    run._r.append(node)
    paragraph.add_run("after")
    assert not _simple_paragraph(paragraph, allow_authored_tabs=True)


def test_native_two_section_whole_format_keeps_footer_grid_and_date(tmp_path):
    date = "2026年1月1日"
    texts = ("关于开展工作的通知", "请各单位按时报送材料。", date, "")

    def edit_document(document):
        tail = document.paragraphs[-1]
        date_paragraph = document.paragraphs[-2]
        tail._p.getparent().remove(tail._p)
        document.add_section(WD_SECTION.NEW_PAGE)
        break_p = document.paragraphs[-1]
        date_paragraph._p.get_or_add_pPr().append(break_p._p.pPr.sectPr)
        document.sections[0].footer.paragraphs[0].text = "original footer"
        document.sections[0]._sectPr.find(qn("w:docGrid")).set(qn("w:linePitch"), "360")

    src, out, stats, ctx = _render(tmp_path, texts, selected=None, strict=True, edit=edit_document,
                                   host_texts=(*texts[:2], date + "\f", ""), preserve_sections=True)
    plan = build_native_format_plan(src, out, stats, enable_verified_page_boxes=True, enable_native_grid=True, **ctx)
    assert plan["preserve_section_layout"] is True
    assert plan["sections"] == [] and "page_boxes" not in plan
    date_row = next(row for row in plan["paragraphs"] if row["host_paragraph_index"] == 2)
    assert date_row["terminal_section_break"] is True and date_row["text_length_utf16"] == 9
    from scripts.wps_native_background_verify import WriteCoverage

    coverage = WriteCoverage(ctx["host_snapshot"], plan, [])
    assert coverage.planned == coverage.eligible == {0, 1, 2}
    date_row.pop("terminal_section_break")
    assert 2 not in WriteCoverage(ctx["host_snapshot"], plan, []).planned
    before, after = Document(src), Document(out)
    assert [p.text for p in after.paragraphs] == list(texts)
    assert len(after.sections) == 2
    verify_protected_attachment_breaks(before, after, (), preserve_section_layout=True)
    after.sections[0]._sectPr.find(qn("w:docGrid")).set(qn("w:linePitch"), "540")
    with pytest.raises(NativeFormatPlanError, match="PROTECTED_STRUCTURE_CHANGED"):
        verify_protected_attachment_breaks(before, after, (), preserve_section_layout=True)

    moved = Document(out)
    marker = moved.paragraphs[2]._p.pPr.sectPr
    moved.paragraphs[1]._p.get_or_add_pPr().append(marker)
    with pytest.raises(NativeFormatPlanError, match="SECTION_TOPOLOGY"):
        verify_protected_attachment_breaks(before, moved, (), preserve_section_layout=True)


def _assert_story_offsets_only(plan, before, after):
    from apps.wps.control.native_format_plan import project_verified_story_distances
    from docxtool.document.configuration.models import PageSettings

    settings = PageSettings.from_config_dict({})
    expected = {"HeaderDistance": round(settings.header_top_cm * 567) / 20,
                "FooterDistance": round(settings.footer_bottom_cm * 567) / 20}
    assert plan["sections"] == [{"section_index": i, "format": expected} for i in range(2)]
    assert len(before.sections) == len(after.sections) == 2
    for section in after.sections:
        assert section.header_distance.pt == expected["HeaderDistance"]
        assert section.footer_distance.pt == expected["FooterDistance"]
    # Only the authorized fields may differ. Unprojected original must not pass.
    with pytest.raises(NativeFormatPlanError, match="PROTECTED_STRUCTURE_CHANGED"):
        verify_protected_attachment_breaks(before, after, (), preserve_section_layout=True)
    project_verified_story_distances(before, plan["sections"])
    verify_protected_attachment_breaks(before, after, (), preserve_section_layout=True)


def test_native_multi_section_without_footer_and_without_terminal_ff_keeps_both_pages(tmp_path):
    from docx.enum.section import WD_ORIENT
    from docx.shared import Inches

    texts = ("First paragraph", "", "Last paragraph")
    def edit(document):
        landmark = document.paragraphs[1]
        after = document.add_section(WD_SECTION.NEW_PAGE)
        marker = document.paragraphs[-1]
        landmark._p.get_or_add_pPr().append(marker._p.pPr.sectPr)
        marker._p.getparent().remove(marker._p)
        after.orientation = WD_ORIENT.LANDSCAPE
        after.page_width, after.page_height = Inches(11), Inches(8.5)

    source, rendered, stats, ctx = _render(tmp_path, texts, strict=True, selected=None, edit=edit)
    plan = build_native_format_plan(source, rendered, stats, enable_verified_page_boxes=True,
                                    enable_native_grid=True, **ctx)
    assert stats["native_sections_preserved"] and plan["preserve_section_layout"]
    assert plan["paragraphs"] and "page_boxes" not in plan
    before, after = Document(source), Document(rendered)
    assert len(before.sections) == len(after.sections) == 2
    assert all(not s._sectPr.findall(qn("w:footerReference")) for s in after.sections)
    assert [p.text for p in after.paragraphs] == list(texts)
    _assert_story_offsets_only(plan, before, after)
    # A different offset after projection remains a preservation error.
    actual_header = after.sections[0].header_distance
    after.sections[0].header_distance = Pt(actual_header.pt + 1)
    with pytest.raises(NativeFormatPlanError, match="PROTECTED_STRUCTURE_CHANGED"):
        verify_protected_attachment_breaks(before, after, (), preserve_section_layout=True)
    after.sections[0].header_distance = actual_header
    after.sections[1].orientation = WD_ORIENT.PORTRAIT
    with pytest.raises(NativeFormatPlanError, match="PROTECTED_STRUCTURE_CHANGED"):
        verify_protected_attachment_breaks(before, after, (), preserve_section_layout=True)


@pytest.mark.parametrize("multiple", [False, True])
def test_native_existing_footer_keeps_page_structure_without_blocking_body(tmp_path, multiple):
    from apps.wps.control.native_format_plan import needs_existing_footer_preservation

    src, old, out = (tmp_path / name for name in ("source.docx", "old.docx", "new.docx"))
    doc = Document()
    doc.add_paragraph("关于开展核查工作的通知")
    doc.add_paragraph("请各单位按时提供核查材料。")
    if multiple:
        doc.add_section(WD_SECTION.NEW_PAGE)
        doc.add_paragraph("请将第二节资料单列。")
    section = doc.sections[0]
    footer = section.footer.paragraphs[0]
    footer.add_run("原有页脚，页码：")
    field = OxmlElement("w:fldSimple")
    field.set(qn("w:instr"), "PAGE")
    footer._p.append(field)
    page_format = OxmlElement("w:pgNumType")
    page_format.set(qn("w:start"), "8")
    section._sectPr.append(page_format)
    section.page_width = Pt(585)
    doc.save(src)

    snapshot = _host([p.text for p in doc.paragraphs])
    options = dict(operation_id="footer-unit", log_dir=tmp_path, request_id="footer-prepare",
                   host_snapshot=snapshot, strict_source_trial=True)
    seen = []
    def relay(document, kind):
        seen.append(kind)
        return document

    format_current_document(str(src), str(old), recognition_relay=relay, **options)
    assert needs_existing_footer_preservation(Document(src), Document(old))
    assert len(Document(old).sections[0]._sectPr.findall(qn("w:footerReference"))) == 3

    seen.clear()
    result = format_current_document(str(src), str(out), recognition_relay=relay,
                                     capture_native_provenance=True, **options)
    assert seen == ["official"]
    plan = build_native_format_plan(src, out, result.export_stats, host_snapshot=snapshot,
        document_identity=snapshot["document_identity"], document_revision="footer-revision",
        host_generation=1, enable_verified_page_boxes=True, enable_native_grid=True)
    assert plan["preserve_section_layout"] and "page_boxes" not in plan
    if not multiple:
        assert not plan["sections"]
    assert plan["paragraphs"] and not any(p.get("terminal_section_break") for p in plan["paragraphs"])
    baseline, actual = Document(src), Document(out)
    assert [p.text for p in baseline.paragraphs] == [p.text for p in actual.paragraphs]
    assert actual.paragraphs[0].style.style_id != baseline.paragraphs[0].style.style_id
    assert actual.sections[0]._sectPr.find(qn("w:pgNumType")).get(qn("w:start")) == "8"
    if multiple:
        _assert_story_offsets_only(plan, baseline, actual)
    else:
        verify_protected_attachment_breaks(baseline, actual, (), preserve_section_layout=True)
    actual.sections[0].footer.paragraphs[0].runs[0].text = "moved or overwritten"
    with pytest.raises(NativeFormatPlanError, match="PROTECTED_STRUCTURE_CHANGED"):
        verify_protected_attachment_breaks(baseline, actual, (), preserve_section_layout=True)

@pytest.mark.parametrize("where, value, expected", [
    ("direct", None, True), ("direct", "0", False), ("direct", "on", True),
    ("style", "off", False), ("default", "0", False), ("missing", None, None),
])
def test_retains_effective_source_word_wrap_without_overwriting_direct_value(tmp_path, where, value, expected):
    from docxtool.document.engine.line_breaks import paragraph_source_layout

    def edit(doc):
        paragraph = doc.paragraphs[0]
        if where == "missing":
            return
        ppr = paragraph._p.get_or_add_pPr()
        if where == "style":
            from docx.enum.style import WD_STYLE_TYPE
            base = doc.styles.add_style("Inherited wrap fixture", WD_STYLE_TYPE.PARAGRAPH)
            base.base_style = doc.styles["Normal"]
            paragraph.style = base
            ppr = base._element.get_or_add_pPr()
        elif where == "default":
            ppr = doc.styles._element.find("/".join(qn("w:" + k) for k in ("docDefaults", "pPrDefault", "pPr")))
        node = OxmlElement("w:wordWrap")
        if value is not None:
            node.set(qn("w:val"), value)
        ppr.append(node)

    before, after, stats, args = _render(tmp_path, selected=None, edit=edit, preserve_sections=True)
    old, new = Document(before), Document(after)
    assert paragraph_source_layout(old.paragraphs[0]).get("wordWrap") is expected
    assert paragraph_source_layout(new.paragraphs[0]).get("wordWrap") is expected
    plan = build_native_format_plan(before, after, stats, **args)
    row = plan["paragraphs"][0]
    assert bool(row.get("verify_source_layout")) == (where != "missing")
    if where == "style":
        assert row["format"]["WordWrap"] is True  # OOXML false allows mid-word break.
    else:
        assert "WordWrap" not in row["format"]
    if expected is not None:
        verify_source_paragraph_layout(old, new, (0,))
        new.paragraphs[0]._p.pPr.find(qn("w:wordWrap")).set(qn("w:val"), "0" if expected else "1")
        with pytest.raises(NativeFormatPlanError, match="SOURCE_LAYOUT_CHANGED") as exc:
            verify_source_paragraph_layout(old, new, (0,))
        assert exc.value.evidence["source_index"] == 0
        assert exc.value.evidence["property_name"] == "wordWrap"


@pytest.mark.parametrize("bad_shape", ["duplicate", "attributes", "value"])
def test_unproven_layout_flag_does_not_pass_silently(bad_shape):
    p = Document().add_paragraph("test")
    ppr = p._p.get_or_add_pPr()
    node = OxmlElement("w:wordWrap")
    ppr.append(node)
    if bad_shape == "duplicate":
        ppr.append(OxmlElement("w:wordWrap"))
    elif bad_shape == "attributes":
        node.set(qn("w:foo"), "1")
    else:
        node.set(qn("w:val"), "nonsense")
    with pytest.raises(NativeFormatPlanError, match="PARAGRAPH_PROPERTY_UNSUPPORTED") as exc:
        _paragraph_values(ppr)
    assert exc.value.evidence["property_name"] == "wordWrap"


@pytest.mark.parametrize("kind", ["br", "textWrapping", "cr"])
@pytest.mark.parametrize("marker", ["\v", "\n"])
def test_native_line_break_is_bound_and_verified_without_rewriting_the_control(tmp_path, kind, marker):
    def edit(doc):
        node, = doc.paragraphs[0]._p.xpath("./w:r/w:br")
        if kind == "textWrapping":
            node.set(qn("w:type"), kind)
        elif kind == "cr":
            node.tag = qn("w:cr")

    texts = ("段首🙂\n续行内容。", "下一段正常排版。")
    host = (texts[0].replace("\n", marker), texts[1])
    before, after, stats, args = _render(tmp_path, texts, selected=None, edit=edit, strict=True,
                                       host_texts=host, preserve_sections=True)
    original = Document(before)
    assert _host_rows(args["host_snapshot"], original)[0]["raw_text"] == host[0]
    preserved = []
    plan = build_native_format_plan(before, after, stats, **args, preservation_log=preserved)
    assert [row["source_index"] for row in plan["paragraphs"]] == [0, 1]
    assert plan["preserve_body_objects"] is True
    assert any(item["expected_part"] == "line_break" for item in preserved)
    row = plan["paragraphs"][0]
    assert "direct_cleanup" not in row
    assert row["text_sha256"] == sha256(host[0].encode()).hexdigest()
    assert [(r["start_utf16"], r["end_utf16"]) for r in row["runs"] if not r["font"]] == [(4, 5)]
    assert row["runs"][0]["font"]["Size"] and row["runs"][-1]["font"]["Size"]
    from apps.wps.control.native_structure_receipt import freeze_native_structure, verify_native_structure
    expected = freeze_native_structure(plan, preservation_records=preserved)
    assert expected.control_rows == (0,)
    actual = Document(before)
    verify_protected_attachment_breaks(original, actual, (), preserve_body_objects=True)
    actual.paragraphs[0].runs[0].bold = True
    verify_native_structure(before.read_bytes(), actual, expected)
    # Same visible LF is insufficient: live verification must still check the XML anchor.
    node, = actual.paragraphs[0]._p.xpath("./w:r/w:br | ./w:r/w:cr")
    node.tag = qn("w:t")
    node.text = "\n"
    assert original.paragraphs[0].text == actual.paragraphs[0].text
    with pytest.raises(NativeFormatPlanError, match="PROTECTED_RANGE"):
        verify_native_structure(before.read_bytes(), actual, expected)
    with pytest.raises(NativeFormatPlanError, match="PROTECTED_RANGE"):
        verify_protected_attachment_breaks(original, actual, (), preserve_body_objects=True)


@pytest.mark.parametrize("fault", ["literal", "column", "field", "page", "table", "shift", "text", "range"])
def test_native_line_break_cannot_hide_unproven_text_or_object_changes(fault):
    doc = Document()
    p = doc.add_table(rows=1, cols=1).cell(0, 0).paragraphs[0] if fault == "table" else doc.add_paragraph()
    run = p.add_run("甲🙂\n乙")
    node, = p._p.xpath("./w:r/w:br")
    host = _host(["甲🙂\v乙"])
    row = host["paragraphs"][0]
    if fault == "literal":
        node.tag = qn("w:t")
        node.text = "\n"
    elif fault in ("column", "page"):
        node.set(qn("w:type"), fault)
    elif fault == "field":
        run._r.append(OxmlElement("w:fldChar"))
    elif fault == "table":
        row["is_in_table"] = True
    elif fault == "shift":
        row["raw_text"] = "甲🙂乙\v"
    elif fault == "text":
        row["raw_text"] = "甲🙂\v丙"
    elif fault == "range":
        row["range_end"] += 1
    with pytest.raises(NativeFormatPlanError, match="HOST_RANGE_INVALID" if fault == "range" else "SOURCE_MAPPING") as err:
        _host_rows(host, doc)
    evidence = err.value.evidence
    assert evidence["expected_in_table"] == evidence["observed_in_table"] == (fault == "table")
    if fault in ("table", "literal"):
        assert (evidence["expected_part"], evidence["observed_part"]) == ("line_feed", "line_break")
        assert evidence["offset_utf16"] == 3 and evidence["source_line_break_count"] == int(fault == "table")
    if fault == "shift":
        assert evidence["mismatch_count"] == 2


@pytest.mark.parametrize(("kind", "mark"), [
    ("sym", "◈"), ("softHyphen", "\u00ad"), ("noBreakHyphen", "\u2011"), ("ptab", "　"),
])
def test_opaque_inline_mark_requires_stable_identity_and_unchanged_literal_spans(tmp_path, kind, mark):
    def edit(doc):
        for i, p in enumerate(doc.paragraphs):
            p._p.set(qn("w14:paraId"), "%08X" % (200 + i))
        p = doc.paragraphs[1]
        marker = OxmlElement("w:" + kind)
        if kind == "sym":
            marker.set(qn("w:font"), "Symbol")
            marker.set(qn("w:char"), "F0B7")
        p.runs[0]._r.append(marker)
        p.add_run("后半段。")

    texts = ("前段正常排版。", "前半段🙂", "后段正常排版。")
    raw = (texts[0], texts[1] + mark + "后半段。", texts[2])
    before, after, stats, args = _render(tmp_path, texts, selected=None, strict=True, edit=edit,
                                       host_texts=raw, preserve_sections=True)
    rows = args["host_snapshot"]["paragraphs"]
    for i, row in enumerate(rows):
        row["native_para_id"] = 200 + i
    preserved = []
    plan = build_native_format_plan(before, after, stats, **args, preservation_log=preserved)
    assert [r["source_index"] for r in plan["paragraphs"]] == [0, 2]
    assert [item["property_action"] for item in preserved] == ["preserve_inline_anchor"]
    assert rows[1]["raw_text"] == raw[1]
    for invalid in (None, 0, "201", 200, 202, 355, True):
        rows[1]["native_para_id"] = invalid
        with pytest.raises(NativeFormatPlanError, match="SOURCE_MAPPING"):
            _host_rows(args["host_snapshot"], Document(before), retained=set())
    rows[1]["native_para_id"] = 201
    for changed in (raw[1].replace("前", "另"), raw[1].replace(mark, "甲"),
                    raw[1].replace(mark, "\f"), raw[1].replace(mark, mark + "多"),
                    raw[1].replace(mark, "\u2028"), raw[1].replace(mark, "\u2029"),
                    raw[1].replace(mark, "\x13"), raw[1].replace(mark, "\r"),
                    raw[1].replace(mark, "\x0e"), raw[1].replace(mark, "\x02"),
                    raw[1].replace(mark, "\x08"), raw[1].replace(mark, "\x9f"),
                    raw[1].replace(mark + "后", "后" + mark)):
        rows[1]["raw_text"] = changed
        with pytest.raises(NativeFormatPlanError, match="SOURCE_MAPPING"):
            _host_rows(args["host_snapshot"], Document(before), retained=set())
    rows[1]["raw_text"] = raw[1]
    for fault in ("duplicate", "absent", "numbered", "field", "neighbour", "ambiguous"):
        doc = Document(before)
        snapshot = dict(args["host_snapshot"], paragraphs=[row.copy() for row in rows])
        if fault == "duplicate":
            doc.paragraphs[2]._p.set(qn("w14:paraId"), "000000C9")
        elif fault == "absent":
            doc.paragraphs[1]._p.attrib.pop(qn("w14:paraId"))
        elif fault == "numbered":
            doc.paragraphs[1]._p.get_or_add_pPr().append(OxmlElement("w:numPr"))
        elif fault == "field":
            doc.paragraphs[1].runs[0]._r[-1].tag = qn("w:fldChar")
        elif fault == "neighbour":
            snapshot["paragraphs"][2]["native_para_id"] = 111
        elif fault == "ambiguous":
            snapshot["paragraphs"][2]["range_start"] += 1
        with pytest.raises(NativeFormatPlanError, match="SOURCE_MAPPING"):
            _host_rows(snapshot, doc, retained=set())
    stats[TRACE_KEY][1]["preserved"] = False
    with pytest.raises(NativeFormatPlanError, match="PROTECTED_RANGE"):
        build_native_format_plan(before, after, stats, **args)


def test_retaining_inline_mark_does_not_claim_success_for_all_protected_content(tmp_path):
    def edit(doc):
        for i, p in enumerate(doc.paragraphs):
            p._p.set(qn("w14:paraId"), "%08X" % (i + 1))
            if i != 1:
                # A user bookmark still protects the row across a soft break.
                p.runs[0]._r.addprevious(_test_bookmark_node("bookmarkStart", i, "user%d" % i))
                p.runs[0]._r.addnext(_test_bookmark_node("bookmarkEnd", i))
        p = doc.paragraphs[1]
        p.runs[0]._r.append(OxmlElement("w:noBreakHyphen"))
        p.add_run("后。")

    texts = ("段一\n续行。", "段二", "段三\n续行。")
    src, out, stats, args = _render(tmp_path, texts, strict=True, edit=edit, selected=None, preserve_sections=True,
                                   host_texts=(texts[0], texts[1] + "\u2011后。", texts[2]))
    for i, row in enumerate(args["host_snapshot"]["paragraphs"]):
        row["native_para_id"] = i + 1
    with pytest.raises(NativeFormatPlanError, match="NO_REPRESENTABLE_OPERATIONS"):
        build_native_format_plan(src, out, stats, **args)


def test_mixed_control_projection_checks_each_physical_position():
    from docx.enum.text import WD_BREAK

    doc = Document()
    p = doc.add_paragraph("甲\n乙\t丙")
    p.add_run().add_break(WD_BREAK.PAGE)
    p.add_run("后")
    assert _host_rows(_host(["甲\v乙\t丙\f后"]), doc)[0]["raw_text"] == "甲\v乙\t丙\f后"
    for raw in ("甲\f乙\t丙\v后", "甲\v乙\t丙\v后", "甲\v乙 丙\f后"):
        with pytest.raises(NativeFormatPlanError, match="SOURCE_MAPPING"):
            _host_rows(_host([raw]), doc, retained=set())


@pytest.mark.parametrize("control", ["\f", "\v"])
def test_bold_lead_across_control_keeps_real_boundary_and_utf16_ranges(tmp_path, control):
    from docx.enum.text import WD_BREAK

    lead = "统筹推进𠮷村重点工作。"
    tail = "各单位按计划推进，认真落实各项工作任务。"
    visible = lead + ("\n" if control == "\v" else "") + tail
    texts = ("一、工作建议", visible)

    def edit(doc):
        p = doc.paragraphs[1]
        p.runs[0].text = lead
        p.runs[0].bold = True
        p.add_run().add_break(WD_BREAK.PAGE if control == "\f" else WD_BREAK.LINE)
        p.add_run(tail).bold = False

    src, out, stats, ctx = _render(tmp_path, texts, selected=None, strict=True, edit=edit,
                                   host_texts=(texts[0], lead + control + tail))
    para = Document(out).paragraphs[1]
    assert para.text == visible
    br, = para._p.xpath("./w:r/w:br")
    assert br.get(qn("w:type")) == ("page" if control == "\f" else None)
    plan = build_native_format_plan(src, out, stats, **ctx, enable_native_grid=True, enable_verified_page_boxes=True,
                                    enable_direct_cleanup=True, template_cleanup=True)
    row, = [item for item in plan["paragraphs"] if item["source_index"] == 1]
    weights = [r["font"].get("Bold") for r in row["runs"] for _ in range(r["start_utf16"], r["end_utf16"])]
    assert weights == [True] * utf16_length(lead) + [None] + [False] * utf16_length(tail)
    assert [r["font"] for r in row["runs"] if r["start_utf16"] == utf16_length(lead)] == [{}]


@pytest.mark.parametrize("kind,char,capable,expected", [
    ("br", "\v", True, False), ("textWrapping", "\n", True, False),
    ("br", "\v", False, None), ("page", "\f", True, None), ("cr", "\v", True, None),
])
def test_negotiated_soft_break_uses_only_resolved_engine_bold_and_preserves_utf16(kind, char, capable, expected):
    from apps.wps.control.native_format_plan import _bind_break_runs

    document = Document()
    p = document.add_paragraph("𠮷")
    r = p.add_run()
    node = OxmlElement("w:cr" if kind == "cr" else "w:br")
    if kind not in ("br", "cr"):
        node.set(qn("w:type"), kind)
    r._r.append(node)
    p.add_run("b")
    seen = 0 if kind == "page" else 1
    fmt = {"Bold": False, "Italic": True, "Size": 16}
    spans = [{"start_utf16": 0, "end_utf16": 2, "font": {"Bold": True}}]
    if seen:
        spans.append({"start_utf16": 2, "end_utf16": 3, "font": fmt})
    spans.append({"start_utf16": 2+seen, "end_utf16": 3+seen, "font": {"Bold": True}})
    plan = {"runs": spans}
    _bind_break_runs(plan, p, p, {"raw_text": "𠮷"+char+"b"}, soft_break_format=capable)
    a, control, b = plan["runs"]
    assert (a["start_utf16"], a["end_utf16"], a["font"]) == (0, 2, {"Bold": True})
    assert (control["start_utf16"], control["end_utf16"]) == (2, 3)
    assert control["font"] == ({} if expected is None else {"Bold": expected, "Size": 16})
    assert (b["start_utf16"], b["end_utf16"], b["font"]) == (3, 4, {"Bold": True})


@pytest.mark.parametrize("size", [None, False, 0, -1, float("nan"), float("inf"), "16"])
def test_negotiated_soft_break_never_writes_unproven_size_or_unrelated_attributes(size):
    from apps.wps.control.native_format_plan import _bind_break_runs

    p = Document().add_paragraph("a")
    p.add_run()._r.append(OxmlElement("w:br"))
    p.add_run("z")
    fmt = {"Size": size, "Italic": True, "Name": "untouched"}
    plan = {"runs": [{"start_utf16": 0, "end_utf16": 3, "font": fmt}]}
    _bind_break_runs(plan, p, p, {"raw_text": "a\vz"}, soft_break_format=True)
    assert [r["font"] for r in plan["runs"]] == [fmt, {}, fmt]


def test_manual_page_break_remains_protected_and_maps_exact_host_feed(tmp_path):
    from docx.enum.text import WD_BREAK
    texts = ("合成的第一页末尾", "下一页的普通正文。")

    def edit(doc):
        doc.paragraphs[0].add_run().add_break(WD_BREAK.PAGE)

    before, after, stats, args = _render(tmp_path, texts, selected=None, edit=edit, strict=True,
                                       host_texts=(texts[0] + "\f", texts[1]), preserve_sections=True)
    saved = Document(before)
    reference = Document(after)
    assert reference.paragraphs[0]._p.xpath("./w:r/w:br[@w:type='page']")
    assert len(_host_rows(args["host_snapshot"], saved)) == 2
    assert len(reference.paragraphs) == 2
    plan = build_native_format_plan(before, after, stats, **args)
    assert [r["source_index"] for r in plan["paragraphs"]] == [0, 1]
    first = plan["paragraphs"][0]
    assert first["text_length_utf16"] == len(texts[0]) + 1
    assert first["runs"][-1]["font"] == {} and first["runs"][0]["font"]["Size"]
    assert first["runs"][-1]["text_sha256"] == sha256(b"\f").hexdigest()
    assert plan["preserve_body_objects"] is True
    args["host_snapshot"]["paragraphs"][0]["raw_text"] = texts[0] + "\v"
    with pytest.raises(NativeFormatPlanError, match="SOURCE_MAPPING"):
        build_native_format_plan(before, after, stats, **args)


def _test_bookmark_node(kind, marker_id, name=None):
    node = OxmlElement("w:" + kind)
    node.set(qn("w:id"), str(marker_id))
    if name is not None:
        node.set(qn("w:name"), name)
    return node


def _anchored_paragraphs(doc):
    # Match a synthetic 49-paragraph DOCX with both kinds of anchors. Do not
    # infer that the saved navigation endpoint is where Writer will later move it.
    nav = doc.paragraphs[5]
    nav.runs[0]._r.addprevious(_test_bookmark_node("bookmarkStart", 1, "_GoBack"))
    nav._p.addnext(_test_bookmark_node("bookmarkEnd", 1))
    p = doc.paragraphs[30]
    p._p.get_or_add_pPr().append(OxmlElement("w:rPr"))
    p.clear()
    widths = [23, 23, 13, 14, 14] + [8] * 26 + [7] * 15
    for n, width in enumerate(widths):
        if n == 2:
            p._p.append(_test_bookmark_node("bookmarkStart", 2, "fixtureUserMark"))
        if n == 5:
            p._p.append(_test_bookmark_node("bookmarkEnd", 2))
        run = p.add_run("核" * width)
        if n < 24:
            lang = OxmlElement("w:lang")
            lang.set(qn("w:val"), "en-US")
            run._r.get_or_add_rPr().append(lang)
    assert len(p.runs) == 46 and len(p.text) == 400


@pytest.mark.parametrize("selected", [None, (29, 30, 31)])
def test_native_reference_preserves_bookmark_anchors_and_requires_readback(tmp_path, selected):
    from apps.wps.control.native_format_plan import _bookmark_positions

    texts = ["关于测试的通知"] + [f"第 {i} 项关于本次核查的正文内容。" for i in range(48)]
    texts[30] = "核" * 400
    src, out, stats, ctx = _render(tmp_path, texts, selected=selected, strict=True,
                                    preserve_sections=selected is None, edit=_anchored_paragraphs)
    evidence = []
    plan = build_native_format_plan(src, out, stats, **ctx, preservation_log=evidence)
    assert plan["preserve_body_objects"]
    assert [op["source_index"] for op in plan["paragraphs"]] == (
        [i for i in range(49) if i not in {5, 30}] if selected is None else [29, 31])
    assert any(row["property_action"] == "preserve_bookmark_paragraph" and row["source_index"] == 30
               for row in evidence)
    assert "fixtureUserMark" not in repr(evidence)
    reference = Document(out)
    old = Document(src)
    assert _bookmark_positions(old.paragraphs[30]) == _bookmark_positions(reference.paragraphs[30])
    assert [position for position, _ in _bookmark_positions(reference.paragraphs[30])] == [46, 87]
    # A forged reference with identical visible text and an updated digest still fails.
    mark = reference.paragraphs[30]._p.xpath("./w:bookmarkStart")[0]
    reference.paragraphs[30]._p.append(mark)
    reference.save(out)
    stats[RENDERED_PACKAGE_DIGEST] = package_digest(out)
    with pytest.raises(NativeFormatPlanError, match="PROTECTED_RANGE") as err:
        build_native_format_plan(src, out, stats, **ctx)
    assert err.value.evidence["source_index"] == 30
    assert err.value.evidence["expected_part"] == "bookmark"
    assert "fixtureUserMark" not in repr(err.value.evidence)


@pytest.mark.parametrize("change", ["neighbour", "move", "name", "body_end", "drop", "mark_style"])
def test_live_bookmark_protection_rejects_changed_boundaries(tmp_path, change):
    before = Document()
    for _ in range(49):
        before.add_paragraph("普通段落。")
    _anchored_paragraphs(before)
    path = tmp_path / "bookmarks.docx"
    before.save(path)
    after = Document(path)
    p = after.paragraphs[30]
    mark = p._p.xpath("./w:bookmarkStart")[0]
    if change == "neighbour":
        after.paragraphs[31].paragraph_format.keep_with_next = True
        verify_protected_attachment_breaks(before, after, (), preserve_body_objects=True)
        return
    if change == "move":
        p._p.append(mark)
    elif change == "drop":
        p._p.remove(mark)
    elif change == "name":
        mark.set(qn("w:name"), "otherName")
    elif change == "body_end":
        after.paragraphs[6]._p.addnext(after.paragraphs[5]._p.getnext())
    else:
        p._p.pPr.find(qn("w:rPr")).append(OxmlElement("w:b"))
    with pytest.raises(NativeFormatPlanError, match="PROTECTED_RANGE|PROTECTED_STRUCTURE_CHANGED|STRUCTURE_CHANGED"):
        verify_protected_attachment_breaks(before, after, (), preserve_body_objects=True)


@pytest.mark.parametrize("case", ["add", "move", "remove", "tail", "duplicate", "range", "alias"])
def test_live_navigation_only_inside_preserved_user_bookmark(case):
    def sample(position=None):
        doc = Document()
        p = doc.add_paragraph("首段")
        p._p.append(_test_bookmark_node("bookmarkStart", 1, "fixtureUserMark"))
        p.add_run("后半段")
        p._p.append(_test_bookmark_node("bookmarkEnd", 1))
        if position is not None:
            start = _test_bookmark_node("bookmarkStart", 2, "_GoBack")
            end = _test_bookmark_node("bookmarkEnd", 2)
            p.runs[position]._r.addprevious(start)
            start.addnext(end)
            if case == "tail":
                end.tail = "not whitespace"
            elif case == "duplicate":
                doc._element.body.append(_test_bookmark_node("bookmarkEnd", 2))
            elif case == "range":
                p._p.append(end)
            elif case == "alias":
                start.set(qn("w:id"), "1")
                end.set(qn("w:id"), "1")
        return doc
    before = sample(0 if case in ("move", "remove") else None)
    after = sample(None if case == "remove" else 1)
    if case in ("add", "move", "remove"):
        verify_protected_attachment_breaks(before, after, (), preserve_body_objects=True)
    else:
        with pytest.raises(NativeFormatPlanError):
            verify_protected_attachment_breaks(before, after, (), preserve_body_objects=True)


@pytest.mark.parametrize("case", ["root_attrs", "known", "nested", "extension", "removed"])
def test_document_settings_readback_identifies_first_difference_without_values(case):
    from apps.wps.control.native_format_plan import _verify_native_document_settings
    from lxml.etree import SubElement

    before, after = Document(), Document()
    _verify_native_document_settings(before, after)
    root = after.settings._element
    secret = "secretMarker"
    if case == "root_attrs":
        root.set("{urn:private}" + secret, secret)
        expected = ("settings", "root_attributes_changed", None)
    elif case == "known":
        root.find(qn("w:defaultTabStop")).set(qn("w:val"), secret)
        expected = ("defaultTabStop", "setting_changed", "defaultTabStop")
    elif case == "nested":
        root.find(qn("w:compat")).append(OxmlElement("w:doNotExpandShiftReturn"))
        expected = ("compat", "setting_changed", "compat")
    elif case == "extension":
        SubElement(root, "{urn:private}" + secret).text = secret
        expected = ("settings", "settings_structure_changed", "other")
    else:
        root.remove(root.find(qn("w:defaultTabStop")))
        expected = ("settings", "settings_structure_changed", None)
    with pytest.raises(NativeFormatPlanError, match="DOCUMENT_SETTINGS_UNSUPPORTED") as exc:
        _verify_native_document_settings(before, after)
    evidence = exc.value.evidence
    assert evidence["property_group"] == "document_settings"
    assert (evidence["property_name"], evidence["failure_reason"]) == expected[:2]
    if expected[2]:
        assert evidence["observed_part"] == expected[2]
    if case != "root_attrs":
        assert type(evidence["block_index"]) is int
    assert secret not in repr(evidence)


def _wps_lazy_heading_layout(expanded):
    from docx.oxml import parse_xml
    from docx.oxml.ns import nsdecls

    doc = Document()
    doc.add_paragraph("原文")
    footer = doc.sections[0].footer
    for paragraph in (footer.paragraphs[0], footer.add_paragraph(), footer.add_paragraph()):
        paragraph.text = "页脚"
        paragraph._p.get_or_add_pPr().get_or_add_pStyle().val = "8" if expanded else "4"
    styles = doc.styles.element
    for old in styles.findall(qn("w:style")):
        styles.remove(old)

    def style(key, name, body):
        styles.append(parse_xml(
            f'<w:style {nsdecls("w")} w:type="paragraph" w:styleId="{key}">'
            f'<w:name w:val="{name}"/>{body}</w:style>'
        ))

    size = 32 if expanded else 21
    fonts = 'w:ascii="Arial" w:hAnsi="Arial"' if expanded else 'w:asciiTheme="minorHAnsi" w:hAnsiTheme="minorHAnsi"'
    indent = '<w:ind w:firstLine="640" w:firstLineChars="200"/>' if expanded else ""
    style(1, "Normal", f'<w:pPr>{indent}</w:pPr><w:rPr><w:rFonts {fonts}/><w:sz w:val="{size}"/></w:rPr>')
    _style_map(doc)["1"].set(qn("w:default"), "1")
    if expanded:
        for i in range(1, 5):
            style(i + 1, f"heading {i}", '<w:basedOn w:val="1"/>')
    style(8 if expanded else 4, "footer", '<w:basedOn w:val="1"/><w:rPr><w:sz w:val="18"/></w:rPr>')
    return doc


@pytest.mark.parametrize("case", [
    "confirmed", "no_plan", "wrong_scope", "no_heading", "not_planned", "partial_binding",
    "wrong_style", "footer_font", "footer_text", "extra_relation", "style_collision", "custom",
    "new_parent", "indirect_parent", "nested_style", "unplanned_normal", "wrong_header_type",
    "defaults_spacing", "defaults_indent", "lost_ascii", "lost_other", "unplanned_theme",
    "font_hint", "theme_target", "fallback_points",
])
def test_wps_preserved_footer_accepts_only_proven_lazy_heading_id_shift(case):
    from docx.opc.constants import RELATIONSHIP_TYPE as RT
    before, after = _wps_lazy_heading_layout(False), _wps_lazy_heading_layout(True)
    styles = _style_map(after)
    plan = [dict(_style_record("1", styles, _style_map(before)), style_id="Normal")]
    plan.extend({"style_id": f"Heading{i}", "source_exists": False} for i in range(1, 5))
    footer = after.sections[0].footer
    if case == "confirmed":
        aliases = []
        assert verify_protected_attachment_breaks(
            before, after, (), preserve_section_layout=True, planned_styles=plan, verified_aliases=aliases,
        ) == 0
        assert aliases == ["footer"]
        assert all(p._p.pPr.pStyle.val == "8" for p in footer.paragraphs)
        return
    if case == "no_plan":
        plan = []
    elif case == "no_heading":
        after.styles.element.remove(styles["3"])
    elif case == "not_planned":
        plan[3]["source_exists"] = True
    elif case == "partial_binding":
        footer.paragraphs[2]._p.pPr.pStyle.val = "4"
    elif case == "wrong_style":
        styles["8"].find(qn("w:name")).set(qn("w:val"), "header")
    elif case == "footer_font":
        styles["8"].find(qn("w:rPr")).find(qn("w:sz")).set(qn("w:val"), "22")
    elif case == "footer_text":
        footer.paragraphs[2].add_run("changed")
    elif case == "extra_relation":
        footer.part.relate_to("https://example.invalid/", RT.HYPERLINK, is_external=True)
    elif case == "style_collision":
        styles["2"].find(qn("w:name")).set(qn("w:val"), "Footer")
    elif case == "custom":
        styles["8"].set(qn("w:customStyle"), "1")
    elif case == "new_parent":
        styles["8"].find(qn("w:basedOn")).set(qn("w:val"), "2")
    elif case == "font_hint":
        styles["1"].find(qn("w:rPr")).find(qn("w:rFonts")).set(qn("w:hint"), "eastAsia")
    elif case == "theme_target":
        theme = next(r.target_part for r in after.part.rels.values() if r.reltype == RT.THEME)
        theme._blob = theme.blob.replace(b"Calibri", b"Georgia")
        assert b"Georgia" in theme.blob
    elif case == "fallback_points":
        styles["1"].find(qn("w:pPr")).find(qn("w:ind")).set(qn("w:firstLine"), "2880")
    elif case in ("defaults_spacing", "defaults_indent"):
        defaults = after.styles.element.find(qn("w:docDefaults"))
        prop, name, attr = ("rPr", "spacing", "val") if case == "defaults_spacing" else ("pPr", "ind", "left")
        added = OxmlElement("w:" + name)
        added.set(qn("w:" + attr), "100")
        defaults.find(qn("w:" + prop + "Default")).find(qn("w:" + prop)).append(added)
    elif case in ("lost_ascii", "lost_other", "unplanned_theme"):
        fonts = styles["1"].find(qn("w:rPr")).find(qn("w:rFonts"))
        if case == "unplanned_theme":
            fonts.set(qn("w:cstheme"), "majorBidi")
        else:
            del fonts.attrib[qn("w:ascii" if case == "lost_ascii" else "w:hAnsi")]
    elif case == "indirect_parent":
        styles["1"].append(OxmlElement("w:basedOn"))
    elif case == "nested_style":
        for doc in (before, after):
            doc.sections[0].footer.paragraphs[0].runs[0]._r.get_or_add_rPr().append(OxmlElement("w:rStyle"))
    elif case == "unplanned_normal":
        styles["1"].find(qn("w:rPr")).find(qn("w:sz")).set(qn("w:val"), "23")
    elif case == "wrong_header_type":
        after.sections[0]._sectPr.find(qn("w:footerReference")).set(qn("w:type"), "even")
    with pytest.raises(NativeFormatPlanError, match="PROTECTED_STRUCTURE_CHANGED"):
        verify_protected_attachment_breaks(
            before, after, (), preserve_section_layout=case != "wrong_scope", planned_styles=plan,
        )


@pytest.mark.parametrize("preserve_layout,preserve_objects", [(True, False), (False, True), (True, True)])
def test_wps_readback_accepts_only_new_standard_note_separator_pair(preserve_layout, preserve_objects):
    before, after, _parts = _new_wps_note_separator_documents()
    assert verify_protected_attachment_breaks(
        before, after, (), preserve_section_layout=preserve_layout, preserve_body_objects=preserve_objects,
    ) == 2


@pytest.mark.parametrize("case", [
    "source_notes", "source_settings", "source_section_note_settings", "existing_header_reference",
    "note_text", "note_tail", "note_relationship", "wrong_ct", "wrong_partname", "duplicate_note_relationship",
    "wrong_inbound_relationship", "external_note", "single_note", "setting_default", "wrong_id",
    "root_namespace", "main_reference", "unrelated_settings", "ordinary_readback",
])
def test_wps_readback_keeps_real_note_document_and_other_settings_checks(case):
    from docx.opc.constants import RELATIONSHIP_TYPE as RT
    from docx.opc.packuri import PackURI

    source, actual, parts = _new_wps_note_separator_documents()
    part = parts["footnote"]
    footnote_props = actual.settings._element.find(qn("w:footnotePr"))
    if case == "source_notes":
        source.part.relate_to(part, RT.FOOTNOTES)
    elif case == "source_settings":
        source.settings._element.append(OxmlElement("w:footnotePr"))
    elif case == "source_section_note_settings":
        source.sections[0]._sectPr.append(OxmlElement("w:footnotePr"))
    elif case == "existing_header_reference":
        for doc in (source, actual):
            doc.sections[0].header.paragraphs[0].add_run()._r.append(OxmlElement("w:footnoteReference"))
    elif case == "note_text":
        part._blob = part.blob.replace(b"<w:separator/>", b"<w:separator/><w:t>text</w:t>")
    elif case == "note_tail":
        part._blob = part.blob.replace(b"<w:separator/>", b"<w:separator/>text")
    elif case == "note_relationship":
        part.relate_to("https://example.invalid/asset", RT.HYPERLINK, is_external=True)
    elif case == "wrong_ct":
        part._content_type = "application/xml"
    elif case == "wrong_partname":
        part.partname = PackURI("/word/another.xml")
    elif case == "duplicate_note_relationship":
        actual.part.rels.add_relationship(RT.FOOTNOTES, part, "rId987")
    elif case == "wrong_inbound_relationship":
        actual.part._settings_part.relate_to(part, RT.FOOTNOTES)
    elif case in {"external_note", "single_note"}:
        del actual.part.rels[next(r.rId for r in actual.part.rels.values() if r.reltype == RT.FOOTNOTES)]
        if case == "external_note":
            actual.part.relate_to("https://example.invalid/note", RT.FOOTNOTES, is_external=True)
    elif case == "setting_default":
        footnote_props.append(OxmlElement("w:numFmt"))
    elif case == "wrong_id":
        footnote_props[1].set(qn("w:id"), "2")
    elif case == "root_namespace":
        part._blob = part.blob.replace(b"http://schemas.microsoft.com/office/word/2012/wordml", b"urn:unverified")
    elif case == "main_reference":
        actual.paragraphs[0].add_run()._r.append(OxmlElement("w:footnoteReference"))
    elif case == "unrelated_settings":
        actual.settings._element.find(qn("w:defaultTabStop")).set(qn("w:val"), "500")
    with pytest.raises(NativeFormatPlanError, match="DOCUMENT_SETTINGS_UNSUPPORTED") as exc:
        verify_protected_attachment_breaks(source, actual, (), preserve_section_layout=case != "ordinary_readback")
    if case == "unrelated_settings":
        assert exc.value.evidence["property_name"] == "defaultTabStop"


def _new_wps_note_separator_documents():
    from docx.opc.constants import CONTENT_TYPE as CT, RELATIONSHIP_TYPE as RT
    from docx.opc.packuri import PackURI
    from docx.opc.part import Part
    from docx.oxml import parse_xml

    source, actual = Document(), Document()
    for doc in (source, actual):
        doc.add_paragraph("合成公文")
        settings = doc.settings._element
        for key in ("footnotePr", "endnotePr", "hdrShapeDefaults"):
            for n in settings.findall(qn("w:" + key)):
                settings.remove(n)
    ns = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
    boilerplate = (
        'xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006" '
        'xmlns:w14="http://schemas.microsoft.com/office/word/2010/wordml" '
        'xmlns:w15="http://schemas.microsoft.com/office/word/2012/wordml" '
        'xmlns:wp14="http://schemas.microsoft.com/office/word/2010/wordprocessingDrawing" mc:Ignorable="w14 w15 wp14"'
    )
    parts = {}
    for name, rel, ct in (("footnote", RT.FOOTNOTES, CT.WML_FOOTNOTES),
                          ("endnote", RT.ENDNOTES, CT.WML_ENDNOTES)):
        props = parse_xml(f'<w:{name}Pr {ns}><w:{name} w:id="0"/><w:{name} w:id="1"/></w:{name}Pr>')
        actual.settings._element.find(qn("w:compat")).addprevious(props)
        body = "".join(
            f'<w:{name} w:type="{kind}" w:id="{idx}"><w:p><w:pPr><w:spacing w:line="240" w:lineRule="auto"/>'
            f'<w:ind w:firstLine="640"/></w:pPr><w:r><w:{kind}/></w:r></w:p></w:{name}>'
            for idx, kind in enumerate(("separator", "continuationSeparator"))
        )
        part = parts[name] = Part(PackURI(f"/word/{name}s.xml"), ct, f'<w:{name}s {ns} {boilerplate}>{body}</w:{name}s>'.encode())
        actual.part.relate_to(part, rel)
    return source, actual, parts



def test_native_short_heading_with_layout_blanks_uses_preview_role_and_config(tmp_path):
    from apps.wps.control.recognize_document import bind_preview, recognize_document

    source, output = tmp_path / "short-heading.docx", tmp_path / "reference.docx"
    doc = Document()
    texts = (
        "公共服务工作情况报告",
        "一、重点工作情况",
        "阶段工作已经按计划推进，责任事项明晰，各组完成了本阶段的全部检查，现将情况说明如下。",
        "",
        "重点任务推进情况",
        "",
        "下一阶段将完善服务机制，集中处理相关问题，加强组织联动，进一步提高办事效率。",
    )
    for text in texts:
        doc.add_paragraph(text)
    doc.save(source)
    original = source.read_bytes()
    snapshot = _host(texts)
    styles = [{} for _ in range(15)]
    styles[14] = {"font": "宋体", "size": "14", "bold": True, "spacing_after": 1}
    profile = {"styles": styles}
    session = recognize_document(str(source), log_dir=tmp_path, format_config=profile)
    preview = bind_preview(session.plan, snapshot)
    item = next(row for row in preview["items"] if row["host_paragraph_index"] == 4)
    assert item["type_id"] == "title2"

    rendered = format_current_document(
        str(source), str(output), operation_id="native-short-heading", request_id="native-unit",
        log_dir=tmp_path, host_snapshot=snapshot, format_config=profile,
        recognition_relay=lambda document, _kind: document, capture_native_provenance=True,
        strict_source_trial=True,
    )
    plan = build_native_format_plan(
        source, output, rendered.export_stats, host_snapshot=snapshot,
        document_identity=snapshot["document_identity"], document_revision="short-heading-revision",
        host_generation=1, enable_verified_page_boxes=True, enable_native_grid=True,
    )
    rows = {row["source_index"]: row for row in plan["paragraphs"]}
    short = rows[4]
    assert short["style_id"] == "Heading2"
    assert short["format"]["Alignment"] == 1
    assert short["format"]["CharacterUnitFirstLineIndent"] == 0
    assert short["format"]["LineUnitAfter"] == 1
    assert short["runs"]
    assert all(
        (run["font"]["NameFarEast"], run["font"]["Size"], run["font"]["Bold"]) == ("宋体", 14, True)
        for run in short["runs"]
    )
    # A Heading2 style alone must not own the operation. The captured
    # original Engine role authorizes only its immediate empty neighbors.
    assert [t["source_index"] for t in rendered.export_stats[TRACE_KEY] if t.get("body_short_title") is True] == [4]
    assert [(t["source_index"], t["title_index"], t["side"], t["end"] - t["start"])
            for t in plan["title_blank_deletions"]] == [(5, 4, "after", 1), (3, 4, "before", 1)]
    no_role = dict(rendered.export_stats)
    no_role[TRACE_KEY] = [{k: v for k, v in t.items() if k != "body_short_title"} for t in no_role[TRACE_KEY]]
    same_layout = build_native_format_plan(
        source, output, no_role, host_snapshot=snapshot, document_identity=snapshot["document_identity"],
        document_revision="short-heading-revision", host_generation=1,
        enable_verified_page_boxes=True, enable_native_grid=True,
    )
    assert "title_blank_deletions" not in same_layout

    assert rows[2]["style_id"] == rows[6]["style_id"] == "Normal"
    assert [paragraph.text for paragraph in Document(output).paragraphs] == list(texts)
    assert source.read_bytes() == original
