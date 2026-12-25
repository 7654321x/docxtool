"""Standalone attachment markers: real DOCX preview and native plan, not live Writer."""

import pytest
from docx import Document
from docx.enum.section import WD_SECTION
from docx.enum.text import WD_BREAK
from docx.shared import Pt

from apps.wps.control.format_current_document import format_current_document
from apps.wps.control.native_format_plan import build_native_format_plan
from apps.wps.control.recognize_document import bind_preview, recognize_document
from docxtool.document.recognition.compatibility import resolve_render_mapping
from docxtool.document.recognition.model import ParagraphType
from docxtool.wps_server.format_config import load_active_format_profile
from tests.wps.test_wps_native_format_plan import _host


_HEAD = ("关于开展社区公共服务专项核查的通知", "各社区服务站：", "一、工作目标",
         "请各社区按要求组织开展核查，并及时报送有关材料，具体要求参见附件2。")
_TAIL = ("附件：1. 公共服务核查清单", "2. 问题整改记录表", "社区公共服务中心", "2026年12月10日")
_FIRST = ("附件 1", "公共服务核查清单", "本清单用于验证正文与附件结构，各服务站按实际情况填写。")
_SECOND = ("附件 2", "问题整改记录表", "本记录仅作测试用途。")


def _sample(lines):
    doc = Document()
    for text in lines:
        doc.add_paragraph(text)
    return doc


def _format(tmp_path, doc, profile=None, *, plan=True):
    if profile is None:
        profile = load_active_format_profile()["format_config"]
    src, out = tmp_path / "original.docx", tmp_path / "rendered.docx"
    doc.save(src)
    texts = [p.text for p in doc.paragraphs]
    snap = _host(texts)
    preview = recognize_document(str(src), log_dir=tmp_path, format_config=profile).plan
    bound = bind_preview(preview, snap)
    roles = {i["host_paragraph_index"]: i["format_role"] for i in bound["items"] if i["preview_eligible"]}
    result = format_current_document(
        str(src), str(out), operation_id="marker", request_id="test-marker", log_dir=tmp_path,
        host_snapshot=snap, format_config=profile, recognition_relay=lambda data, _kind: data,
        capture_native_provenance=True, strict_source_trial=True,
    )
    rendered = Document(out)
    assert [p.text for p in rendered.paragraphs] == texts
    if not plan:
        return roles, rendered, {}
    native = build_native_format_plan(
        src, out, result.export_stats, host_snapshot=snap, host_generation=1,
        document_identity=snap["document_identity"], document_revision="flat-opc-revision",
        enable_verified_page_boxes=True, enable_native_grid=True,
    )
    return roles, rendered, {r["source_index"]: r for r in native["paragraphs"]}


@pytest.mark.parametrize("separator", [(), ("",), ("", "")])
def test_marker_stays_bound_across_empty_paragraphs_and_resets_inherited_indents(tmp_path, separator):
    assert resolve_render_mapping(ParagraphType.ATTACHMENT_PAGE_MARK) == (
        "attachment_page_mark", 19, "DCT-AttachmentMark",
    )
    doc = _sample(_HEAD + _TAIL + separator + _FIRST + _SECOND)
    index = len(_HEAD) + len(_TAIL) + len(separator)
    doc.styles["Normal"].paragraph_format.first_line_indent = Pt(42.5)
    doc.paragraphs[index].paragraph_format.left_indent = Pt(32)
    doc.paragraphs[index].paragraph_format.right_indent = Pt(16)
    roles, rendered, rows = _format(tmp_path, doc)
    assert [roles[i] for i in (4, 5)] == ["attachment_note", "attachment_note_item"]
    assert [rows[i]["style_id"] for i in (4, 5)] == ["DCT-AttachmentNote", "DCT-AttachmentNoteItem"]
    assert any(r["font"]["NameAscii"] == "Times New Roman" for r in rows[4]["runs"])
    assert rows[2]["style_id"] == "Heading1" and rows[3]["style_id"] == "Normal"
    assert [rows[i]["style_id"] for i in range(8, index)] == ["Normal"] * len(separator)
    for i in (index, index + len(_FIRST)):
        assert roles[i] == "attachment_page_mark"
        assert rows[i]["style_id"] == "DCT-AttachmentMark"
        assert rows[i + 1]["style_id"] == "DCT-AttachmentTitle"
        assert rows[i + 2]["style_id"] == "DCT-AttachmentBody"
        assert len(rendered.paragraphs[i]._p.xpath("./w:pPr/w:pageBreakBefore")) == 1
        fmt = rows[i]["format"]
        for key in ("FirstLineIndent", "LeftIndent", "RightIndent"):
            assert fmt[key] == fmt["CharacterUnit" + key] == 0
        assert fmt["Alignment"] == 0 and fmt["PageBreakBefore"] is True
        assert (fmt["LineUnitBefore"], fmt["LineUnitAfter"]) == (0, 0)
        assert rows[i + 1]["format"]["LineUnitBefore"] == 1
        runs = rows[i]["runs"]
        assert [(r["start_utf16"], r["end_utf16"]) for r in runs] == [(0, 3), (3, 4)]
        for run, western in zip(runs, ("黑体", "Times New Roman")):
            font = run["font"]
            assert font["NameFarEast"] == "黑体"
            assert font["NameAscii"] == font["NameOther"] == western
            assert font["Size"] == 16 and font["Bold"] is False


@pytest.mark.parametrize("case", ("first", "leading-gap", "paged", "plain", "inline", "colon"))
def test_marker_needs_standalone_text_and_structure(tmp_path, case):
    prefix = {"first": (), "leading-gap": ("",)}.get(case, _HEAD)
    text = {"inline": "附件 2 所示为示例。", "colon": "附件：1. 公共服务核查清单"}.get(case, "附件 1")
    doc = _sample(prefix + (text,) + _FIRST[1:])
    i = len(prefix)
    if case in {"paged", "inline", "colon"}:
        doc.paragraphs[i].paragraph_format.page_break_before = True
    roles, rendered, rows = _format(tmp_path, doc)
    if case in {"first", "leading-gap", "paged"}:
        assert roles[i] == "attachment_page_mark" and rows[i]["style_id"] == "DCT-AttachmentMark"
        assert rows[i + 1]["style_id"] == "DCT-AttachmentTitle"
        if case == "paged":
            assert rows[i]["format"]["PageBreakBefore"] is True
            assert len(rendered.paragraphs[i]._p.xpath("./w:pPr/w:pageBreakBefore")) == 1
        else:
            assert not rows[i]["format"].get("PageBreakBefore")
    else:
        assert roles.get(i) != "attachment_page_mark" and rows[i]["style_id"] != "DCT-AttachmentMark"


@pytest.mark.parametrize("case", ("manual", "page-only", "section", "continuous"))
@pytest.mark.parametrize("gap", [0, 1, 2])
def test_existing_break_not_duplicated_in_rendered_docx(tmp_path, case, gap):
    doc = _sample(_HEAD)
    if case == "manual":
        doc.paragraphs[-1].add_run().add_break(WD_BREAK.PAGE)
    elif case == "page-only":
        doc.add_page_break()
    else:
        doc.add_section(WD_SECTION.NEW_PAGE if case == "section" else WD_SECTION.CONTINUOUS)
    for _ in range(gap):
        doc.add_paragraph("")
    i = len(doc.paragraphs)
    for text in _FIRST:
        doc.add_paragraph(text)
    # These complex source structures are not a claim of native write support.
    roles, rendered, _ = _format(tmp_path, doc, plan=False)
    assert len(rendered.sections) == len(doc.sections)
    assert len(rendered._element.xpath(".//w:br")) == len(doc._element.xpath(".//w:br"))
    if case == "continuous":
        assert roles.get(i) != "attachment_page_mark"
    else:
        assert roles[i] == "attachment_page_mark"
        assert rendered.paragraphs[i].style.style_id == "DCT-AttachmentMark"
        assert rendered.paragraphs[i].paragraph_format.page_break_before is not True


def test_custom_marker_profile_keeps_layout_and_size_but_ordinal_uses_global_digit_font(tmp_path):
    profile = load_active_format_profile()["format_config"]
    profile["styles"][6]["font"] = "Arial"
    profile["styles"][19].update(font="宋体", size="四号", indent=1, left_indent=2, right_indent=1,
                                 spacing_before=1.5, spacing_after=0, page_break_before=False)
    _, _, rows = _format(tmp_path, _sample(_HEAD + _TAIL + _FIRST), profile)
    marker = rows[8]
    fmt = marker["format"]
    assert (fmt["CharacterUnitFirstLineIndent"], fmt["CharacterUnitLeftIndent"],
            fmt["CharacterUnitRightIndent"]) == (1, 2, 1)
    assert (fmt["LineUnitBefore"], fmt["LineUnitAfter"]) == (1.5, 0)
    assert not fmt.get("PageBreakBefore")
    assert [(r["start_utf16"], r["end_utf16"]) for r in marker["runs"]] == [(0, 3), (3, 4)]
    for run, western in zip(marker["runs"], ("宋体", "Arial")):
        font = run["font"]
        assert font["NameFarEast"] == "宋体" and font["Size"] == 14
        assert font["NameAscii"] == font["NameOther"] == western


def test_native_plan_keeps_final_global_fonts_in_mixed_body(tmp_path):
    text = "第29项核查记录，系统代号ABC，中文保持原样。"
    lines = _HEAD[:3] + (text,) + _TAIL + _FIRST + _SECOND
    profile = load_active_format_profile()["format_config"]
    profile["styles"][6].update(font="Arial", size="四号")
    profile["styles"][7].update(font="Calibri", size="五号")
    _, _, rows = _format(tmp_path, _sample(lines), profile)
    overrides = {}
    for run in rows[3]["runs"]:
        part = text[run["start_utf16"]:run["end_utf16"]]
        if part in {"29", "ABC"}:
            overrides[part] = (run["font"]["NameAscii"], run["font"]["Size"])
    assert overrides == {"29": ("Arial", 14), "ABC": ("Calibri", 10.5)}
