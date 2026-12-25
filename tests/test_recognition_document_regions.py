"""Regression: first-pass document regions guide, but do not replace, paragraph Beam."""

from __future__ import annotations

import pytest

from docxtool.document.recognition import apply_recognition
from docxtool.document.recognition.colon import analyze_colon_structure
from docxtool.document.role_shape import parse_role_name_shape
from tests.support.recognition_helpers import _document, _paragraph


def _recognize(lines: list[str]):
    data = _document(*[
        _paragraph(line, "body", index, alignment="CENTER" if index == 0 else None)
        for index, line in enumerate(lines)
    ])
    apply_recognition(data)
    return data


def test_whole_document_regions_then_fine_grained_paragraph_types():
    lines = [
        "测试文稿标题",
        "会议地点：测试会议室",
        "北京市人民政府党组成员••姓名",
        "市政府：",
        "为演示文稿排版效果，现将测试内容列示如下。",
        "一、一级标题",
        "测试正文：展示一级标题与正文的字体、行距和首行缩进效果。",
        "附件：1.测试附件说明",
        "住建局办公室",
    ]
    data = _recognize(lines)
    assert [p.text for p in data.paragraphs] == lines
    assert [p.type_id for p in data.paragraphs[:5]] == [
        "title", "key_value_line", "role_name", "addressing", "body"
    ]
    context = data.recognition_diagnostics["document_context"]
    assert context["body_start"] == 4
    assert [item["region"] for item in context["regions"]] == [
        "front", "front", "front", "front", "body", "body", "body", "tail", "tail"
    ]
    assert data.paragraphs[1].meta["recognition_type"] == "key_value"
    assert data.paragraphs[1].meta["document_region"] == "front"
    assert data.paragraphs[2].meta["recognition_type"] == "role_name"
    assert data.paragraphs[7].meta["document_region"] == "tail"
    assert data.paragraphs[8].meta["document_region"] == "tail"


@pytest.mark.parametrize(
    "line",
    ["责任单位：办公室", "会议地点：测试会议室", "自定义字段：测试值", "联系人：张三"],
)
def test_general_short_fields_are_not_special_responsibility_type(line: str):
    data = _recognize([
        "工作情况报告", "现将工作进展情况汇报如下，具体措施已经落实。",
        line,
    ])
    assert data.paragraphs[-1].type_id == "key_value_line"
    assert data.paragraphs[-1].meta["colon_bold"] is True


@pytest.mark.parametrize(
    "line",
    ["北京市人民政府党组成员 张三", "北京市人民政府党组成员张三",
     "北京市人民政府党组成员••姓名", "市政府党组成员  ××"],
)
def test_structural_role_name_shape_without_person_dictionary(line: str):
    parsed = parse_role_name_shape(line)
    assert parsed is not None
    assert "党组成员" in parsed[0]
    data = _recognize([
        "测试文稿标题", "会议地点：测试会议室", line,
        "市政府：", "现将有关工作情况报告如下，请研究处理。"
    ])
    assert data.paragraphs[2].type_id == "role_name"
    assert data.paragraphs[2].meta["document_region"] == "front"


@pytest.mark.parametrize(
    "line",
    ["10:30", "主要原因如下：工作任务已经完成。", "测试正文：展示一级标题与正文的字体、行距和首行缩进效果。",
     "市政府："],
)
def test_non_key_value_colons_not_generic_field(line: str):
    assert analyze_colon_structure(line).key_value_candidate is False


def test_field_does_not_reopen_front_after_body():
    data = _recognize([
        "关于重点工作的报告", "现将重点工作的推进情况报告如下，具体事项正在办理。",
        "会议地点：第三会议室", "基层工作人员正在开展现场服务工作。"
    ])
    assert data.paragraphs[2].type_id == "key_value_line"
    assert data.paragraphs[2].meta["document_region"] == "body"
    assert data.recognition_diagnostics["document_context"]["body_start"] < 2


def test_bare_end_organization_without_tail_anchor_is_not_forced_signature():
    data = _recognize([
        "工作情况报告", "现将具体情况说明如下，相关责任部门正在推进。",
        "住建局办公室"
    ])
    assert data.paragraphs[-1].meta["document_region"] == "body"


def test_generic_field_export_keeps_label_and_value_without_special_rewrite(tmp_path):
    from docx import Document
    from docxtool.document.engine import export_doc
    from docxtool.document.importer import DocumentData, ParagraphData, ParagraphFeatures
    from docxtool.document.normalization.render_effects import prepare_render_effects
    from docxtool.document.style_config import PageSettings, StyleRule
    from docxtool.security.docx_integrity import validate_docx_integrity

    text = "会议地点：测试会议室"
    data = DocumentData(
        paragraphs=[
            ParagraphData(text, "key_value_line", text, ParagraphFeatures(),
                          meta={"colon_bold": True}),
        ],
        filepath="synthetic.docx",
    )
    prepare_render_effects(data, strict_preservation=False)
    output = tmp_path / "generic-key-value.docx"
    export_doc(data, [StyleRule.default_for_row(i) for i in range(24)],
               PageSettings(), str(output))
    assert validate_docx_integrity(output).ok
    rendered = Document(str(output)).paragraphs[0]
    assert rendered.text == text
    assert rendered.style.style_id == "DCT-Body"
    assert rendered.runs[0].font.bold is True
    assert any(run.text.endswith("测试会议室") for run in rendered.runs)


def test_repeated_responsibility_labels_keep_legacy_manual_line_contract():
    data = _recognize([
        "关于具体事项的报告",
        "现将当前阶段工作情况报告如下，请研究办理。",
        "责任单位：区政府责任单位：商务局",
    ])
    assert data.paragraphs[-1].type_id == "responsibility_line"
