"""Meeting occasion/location is a front metadata role, not a title continuation."""

from __future__ import annotations

import pytest
from docx import Document

from docxtool.document.recognition import apply_recognition
from docxtool.document.recognition.compatibility import resolve_render_mapping
from docxtool.document.recognition.model import ParagraphType
from docxtool.document.text.front_matter import is_meeting_occasion_line
from docxtool.document.importer import DocumentData, ParagraphData, ParagraphFeatures
from docxtool.document.engine import export_doc
from docxtool.document.style_config import StyleRule, PageSettings
from tests.support.recognition_helpers import _paragraph, _document


def recognize(lines):
    data = _document(*[
        _paragraph(line, "body", i, alignment="CENTER" if i < 2 else None)
        for i, line in enumerate(lines)
    ])
    apply_recognition(data)
    return data


@pytest.mark.parametrize("occasion", [
    "在xxx次人代会上",
    "在xxx会上",
    "在××次人代会上",
    "在第三次人代会上",
    "在全区干部大会上",
    "在第十六届人民代表大会第三次会议上",
    "在××会议上",
    "在全市专题座谈会上",
])
def test_standalone_front_meeting_occasion_is_location_line(occasion):
    lines = ["关于xxx的报告", occasion, "现将本年度有关事项报告如下，请予审议。"]
    data = recognize(lines)
    assert data.paragraphs[0].type_id == "title"
    assert data.paragraphs[1].type_id == "location_line"
    assert data.paragraphs[1].meta["recognition_type"] == "meeting_occasion"
    assert data.paragraphs[1].meta["document_region"] == "front"
    assert "front-meeting-occasion" in data.paragraphs[1].meta["recognition_evidence"]
    assert [p.text for p in data.paragraphs] == lines


@pytest.mark.parametrize("line", [
    "在xxx次人代会上作的报告",
    "在全市工作会议上的讲话",
    "关于在会议上交流的通知",
    "在大会上强调要做好工作。",
    "在会上",
])
def test_prose_and_complete_titles_do_not_match_meeting_occasion(line):
    assert is_meeting_occasion_line(line) is False


def test_meeting_occasion_is_not_promoted_outside_document_front():
    # This is a real body paragraph (not an intentionally centered title).
    data = _document(*[
        _paragraph(line, "body", i, alignment="CENTER" if i == 0 else None)
        for i, line in enumerate([
            "工作情况报告",
            "现将今年工作情况报告如下，请结合实际开展工作。",
            "在第三次人代会上",
            "基层服务工作已经取得阶段性进展。",
        ])
    ])
    apply_recognition(data)
    assert data.paragraphs[2].type_id != "location_line"
    assert data.paragraphs[2].meta["document_region"] == "body"


def test_first_line_standalone_occasion_still_can_be_title():
    data = recognize(["在全区干部大会上", "各位代表：", "现在开始报告有关情况。"])
    assert data.paragraphs[0].type_id == "title"


def test_location_style_contract_and_openable_docx(tmp_path):
    assert resolve_render_mapping(ParagraphType.MEETING_OCCASION) == (
        "location_line", 12, "DCT-Author"
    )
    text = "在xxx次人代会上"
    data = DocumentData(
        paragraphs=[ParagraphData(text, "location_line", text, ParagraphFeatures())],
        filepath="source.docx",
    )
    output = tmp_path / "occasion.docx"
    export_doc(
        data, [StyleRule.default_for_row(i) for i in range(24)],
        PageSettings(), str(output),
    )
    document = Document(str(output))
    assert document.paragraphs[0].text == text
    assert document.paragraphs[0].style.style_id == "DCT-Author"


def test_real_docx_import_recognizes_meeting_location_and_preserves_text(tmp_path):
    from docxtool.document.importer import DocxImporter

    source = tmp_path / "meeting-occasion-source.docx"
    document = Document()
    document.add_paragraph("关于xxx的报告").alignment = 1
    document.add_paragraph("在xxx次人代会上").alignment = 1
    document.add_paragraph("现将本年度有关工作报告如下，请予审议。")
    document.save(source)

    data = DocxImporter().load(
        str(source), [StyleRule.default_for_row(i) for i in range(24)],
        strict_preservation=False,
    )
    assert [p.type_id for p in data.paragraphs[:2]] == [
        "title", "location_line"
    ]
    assert data.paragraphs[1].text == "在xxx次人代会上"
