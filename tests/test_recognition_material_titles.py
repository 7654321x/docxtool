"""Material-title soft evidence and front metadata ordering regressions."""

from __future__ import annotations

from itertools import permutations

import pytest
from docx import Document
from docx.shared import Pt

from docxtool.document.recognition import apply_recognition
from docxtool.document.importer import DocxImporter
from docxtool.document.recognition.state import legacy_flow_allows
from docxtool.document.text.title_shapes import title_shape_match
from docxtool.document.style_config import StyleRule
from tests.support.recognition_helpers import _paragraph, _document


LONG_ADVICE_TITLE = "关于抢抓能源变局机遇、依托内江国家物流港，进一步加大力度支持氢能产业发展的建议"


@pytest.mark.parametrize(("text", "tier"), [
    ("关于基层治理的文件", "medium"),
    ("XX文件", "weak"),
    ("关于优化工作机制的建议", "medium"),
    ("XX建议", "weak"),
    ("关于完善基层治理的意见", "strong"),
    ("XX意见", "strong"),
    ("整改工作方案", "strong"),
    ("XX方案", "weak"),
    ("基层治理行动方案", "strong"),
    ("工作建议", "strong"),
    ("工作预案", "strong"),
    ("工作指引", "strong"),
    ("普通文件", "weak"),
    ("普通建议", "weak"),
])
def test_document_and_material_title_tiers(text, tier):
    _, found, _ = title_shape_match(text)
    assert found == tier


@pytest.mark.parametrize("text", [
    "我们提出几点意见", "现将有关建议", "以下提出若干建议",
    "工作方案已经印发。", "文件办理情况：具体说明",
    "提出以下意见：", "根据有关意见", "已经形成工作方案",
])
def test_narrative_and_sentence_endings_do_not_emit_title_suffix_signal(text):
    assert title_shape_match(text)[0] == 0.0


@pytest.mark.parametrize("text", [
    LONG_ADVICE_TITLE,
    LONG_ADVICE_TITLE.replace("，", ","),
    LONG_ADVICE_TITLE.replace("，", "\n"),
])
def test_long_about_advice_title_keeps_shape_with_internal_comma_or_soft_wrap(text):
    assert title_shape_match(text)[1:] == ("medium", "建议")


@pytest.mark.parametrize("text", [
    LONG_ADVICE_TITLE,
    LONG_ADVICE_TITLE.replace("，", "\n"),
])
@pytest.mark.parametrize("alignment", ["CENTER", None])
def test_long_about_advice_title_at_front_is_classified_as_main_title(text, alignment):
    data = _document(
        _paragraph(text, "body", 0, alignment=alignment),
        _paragraph("一、基本情况", "body", 1),
        _paragraph("为推动相关产业发展，现将有关情况说明如下。", "body", 2),
    )
    apply_recognition(data)
    assert data.paragraphs[0].type_id == "title"
    assert data.paragraphs[0].meta["document_region"] == "front"
    assert data.paragraphs[1].type_id == "heading1"


@pytest.mark.parametrize("text", [
    LONG_ADVICE_TITLE + "。",
    "关于抢抓机遇、进一步促进产业发展的建议：具体措施如下。",
    "现就有关情况，提出以下建议。",
])
def test_commas_do_not_convert_sentence_like_prose_into_title_evidence(text):
    assert title_shape_match(text)[0] == 0.0


def test_advice_title_shape_does_not_reopen_front_in_body():
    data = _document(
        _paragraph("关于完善工作机制的建议", "title", 0, alignment="CENTER"),
        _paragraph("当前工作正在稳步推进，具体情况如下。", "body", 1),
        _paragraph(LONG_ADVICE_TITLE, "body", 2),
        _paragraph("下一步继续推进有关工作。", "body", 3),
    )
    apply_recognition(data)
    assert data.paragraphs[2].meta["document_region"] == "body"
    assert data.paragraphs[2].type_id not in {"title", "title_cont"}


@pytest.mark.parametrize("title", [
    "关于基层治理的文件", "XX文件",
    "关于完善机制的建议", "XX建议",
    "关于加强管理的意见", "XXX意见",
    "关于深化改革的方案", "XX方案",
    "基层治理行动方案", "推进基层治理工作预案",
])
def test_new_title_categories_are_title_when_opening_and_supported(title):
    data = _document(
        _paragraph(title, "body", 0, alignment="CENTER"),
        _paragraph("各位代表：", "body", 1),
        _paragraph("现将有关工作报告如下，请研究办理。", "body", 2),
    )
    apply_recognition(data)
    assert data.paragraphs[0].type_id == "title"
    assert data.paragraphs[0].meta["document_region"] == "front"


@pytest.mark.parametrize("line", [
    "我们提出几点建议",
    "现将有关建议",
    "文件办理情况已取得阶段性成效。",
    "建议如下：下一步开展具体工作。",
    "XX文件", "XX建议", "XX方案", "XXX意见",
])
def test_document_type_suffix_does_not_reopen_front_after_body(line):
    data = _document(
        _paragraph("工作情况报告", "title", 0, alignment="CENTER"),
        _paragraph("各有关事项已经明确，现将具体情况报告如下。", "body", 1),
        _paragraph(line, "body", 2),
        _paragraph("有关工作仍在稳步开展。", "body", 3),
    )
    apply_recognition(data)
    assert data.paragraphs[2].meta["document_region"] == "body"
    assert data.paragraphs[2].type_id not in {"title", "title_cont", "location_line"}


@pytest.mark.parametrize("sequence", list(permutations([
    ("在第三次人代会上", "location_line"),
    ("北京市人民政府党组成员 张三", "role_name"),
    ("2026年10月13日", "date_line"),
])))
def test_front_location_role_date_any_order(sequence):
    lines = [
        "关于加强基层治理的建议",
        *(text for text, _type in sequence),
        "各位代表：",
        "现将具体工作报告如下，请予审议。",
    ]
    data = _document(*[
        _paragraph(text, "body", i, alignment="CENTER" if i < len(sequence) + 1 else None)
        for i, text in enumerate(lines)
    ])
    apply_recognition(data)
    assert data.paragraphs[0].type_id == "title"
    assert [p.type_id for p in data.paragraphs[1:4]] == [
        typ for _text, typ in sequence
    ]
    assert data.paragraphs[4].type_id == "addressing"
    assert data.paragraphs[5].type_id == "body"
    assert all(p.meta["document_region"] == "front" for p in data.paragraphs[:5])


@pytest.mark.parametrize("previous,current", [
    ("title", "location_line"),
    ("date_line", "location_line"),
    ("location_line", "role_name"),
    ("role_name", "location_line"),
    ("author_line", "location_line"),
    ("location_line", "date_line"),
])
def test_legacy_front_flow_accepts_metadata_permutations(previous, current):
    assert legacy_flow_allows(current, previous)


def test_docx_long_advice_title_with_body_style_and_indent_is_recognized(tmp_path):
    source = tmp_path / "long-advice-title.docx"
    doc = Document()
    title = doc.add_paragraph(LONG_ADVICE_TITLE)
    title.paragraph_format.first_line_indent = Pt(21)
    doc.add_paragraph("一、基本情况")
    doc.add_paragraph("为进一步推进产业发展，现将相关情况说明如下。")
    doc.save(source)
    result = DocxImporter().load(
        str(source),
        [StyleRule.default_for_row(i) for i in range(24)],
        strict_preservation=False,
    )
    assert result.paragraphs[0].type_id == "title"
    assert result.paragraphs[0].text == LONG_ADVICE_TITLE
    assert result.paragraphs[1].type_id == "heading1"


def test_docx_material_title_and_interposed_occasion_role(tmp_path):
    source = tmp_path / "material-front-source.docx"
    doc = Document()
    for i, line in enumerate([
        "关于改进公共服务的建议",
        "在第三次人代会上",
        "北京市人民政府党组成员 张三",
        "各位代表：",
        "现将有关情况报告如下，请研究处理。",
    ]):
        paragraph = doc.add_paragraph(line)
        if i < 3:
            paragraph.alignment = 1
    doc.save(source)
    result = DocxImporter().load(
        str(source),
        [StyleRule.default_for_row(i) for i in range(24)],
        strict_preservation=False,
    )
    assert [p.type_id for p in result.paragraphs[:5]] == [
        "title", "location_line", "role_name", "addressing", "body"
    ]
    assert [p.text for p in result.paragraphs] == [
        p.text for p in doc.paragraphs
    ]
