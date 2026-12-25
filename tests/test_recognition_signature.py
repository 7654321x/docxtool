from __future__ import annotations

import pytest

from docxtool.document.recognition.signature import (
    blocks_independent_sign_date,
    has_signature_org_shape,
    is_body_tail_context,
    is_signature_org_candidate,
    starts_with_signature_negative,
)
from tests.support.recognition_helpers import _assert_lines_and_locators, _recognize_lines


@pytest.mark.parametrize("via_docx", (False, True), ids=("decoder", "docx"))
@pytest.mark.parametrize("near_organization", (False, True), ids=("tail", "body-org"))
def test_date_prefixed_prose_is_not_a_signature(tmp_path, via_docx, near_organization) -> None:
    lines = ["工作情况报告", "各项重点任务稳步推进，服务质量持续提升。"]
    if near_organization:
        lines.append("市教育局")
    date_index = len(lines)
    lines.append("2026年8月27日，我们完成了全部建设任务。")
    if near_organization:
        lines.append("下一步将继续加强监督管理，切实提高服务质量。")

    data = _recognize_lines(lines, tmp_path, via_docx=via_docx)

    assert data.paragraphs[date_index].type_id == "body"
    diagnostic = data.recognition_diagnostics["paragraphs"][date_index]
    assert "signature-tail-context" not in diagnostic["evidence_summary"]
    assert diagnostic["review_level"] == "confirmed"
    assert diagnostic["review_reasons"] == []
    if near_organization:
        assert data.paragraphs[date_index - 1].type_id != "sign_org"
    _assert_lines_and_locators(data, lines)


@pytest.mark.parametrize("via_docx", (False, True), ids=("decoder", "docx"))
@pytest.mark.parametrize("date", ("2026年8月27日", "二〇二六年八月二十七日"))
def test_standalone_tail_date_keeps_signature_evidence(tmp_path, via_docx, date) -> None:
    lines = ["工作情况报告", "各项重点任务稳步推进，服务质量持续提升。", "市教育局", date]

    data = _recognize_lines(lines, tmp_path, via_docx=via_docx)

    assert [item.type_id for item in data.paragraphs[-2:]] == ["sign_org", "sign_date"]
    diagnostic = data.recognition_diagnostics["paragraphs"][-1]
    assert "signature-tail-context" in diagnostic["evidence_summary"]
    assert diagnostic["needs_review"] is False
    assert diagnostic["review_reasons"] == (
        [] if via_docx else ["STRUCTURE_CONFIRMED_RECLASSIFICATION"]
    )
    # Import keeps the original locator while retaining its existing Chinese
    # signature-date display normalization.
    expected_texts = lines[:-1] + ["2026年8月27日"] if via_docx else lines
    _assert_lines_and_locators(data, lines, expected_texts=expected_texts)


def test_signature_org_shape_uses_generic_suffix_not_specific_name() -> None:
    """落款单位形态判断应依赖通用组织后缀，不维护具体单位名单。"""
    assert has_signature_org_shape("星河治理委员会")
    assert has_signature_org_shape("某区工作办公室")
    assert has_signature_org_shape("园区人才保障工作组")


def test_signature_org_shape_rejects_body_or_key_value_text() -> None:
    """正文句、键值行和否定开头短句不能作为落款单位形态事实。"""
    assert starts_with_signature_negative("以上情况请审阅")
    assert not has_signature_org_shape("以上情况请审阅")
    assert not has_signature_org_shape("责任单位：办公室")
    assert not has_signature_org_shape("这里是正文内容。")


def test_signature_org_shape_respects_length_boundary() -> None:
    """调用方可传入长度上限，返回对应落款候选形态判断结果。"""
    text = "测试市人民政府办公室"
    assert has_signature_org_shape(text, max_length=20)
    assert not has_signature_org_shape(text, max_length=4)


def test_signature_body_tail_context_uses_final_structural_type() -> None:
    """尾部落款上下文只依赖最终结构类型，返回是否可继续识别尾部结构。"""
    assert is_body_tail_context("body")
    assert is_body_tail_context("attachment_note_item")
    assert not is_body_tail_context("title")
    assert not is_body_tail_context(None)


def test_blocks_independent_sign_date_keeps_key_value_exception() -> None:
    """独立日期阻断判断接收上一结构文本，返回是否阻止日期单独成尾部日期。"""
    assert not blocks_independent_sign_date("")
    assert not blocks_independent_sign_date("责任单位：办公室")
    assert blocks_independent_sign_date("以上情况请审阅")
    assert blocks_independent_sign_date("联系人：张三")


def test_signature_org_candidate_requires_body_context_and_next_date() -> None:
    """落款候选判断接收当前行和上下文事实，返回是否具备落款单位候选资格。"""
    assert is_signature_org_candidate(
        "测试市人民政府办公室",
        "2025年10月15日",
        last_structural_type="body",
        is_attachment_note=False,
        current_is_sign_date=False,
        next_is_sign_date=True,
    )
    assert not is_signature_org_candidate(
        "测试市人民政府办公室",
        "下一段正文",
        last_structural_type="body",
        is_attachment_note=False,
        current_is_sign_date=False,
        next_is_sign_date=False,
    )
    assert not is_signature_org_candidate(
        "测试市人民政府办公室",
        "2025年10月15日",
        last_structural_type="title",
        is_attachment_note=False,
        current_is_sign_date=False,
        next_is_sign_date=True,
    )
