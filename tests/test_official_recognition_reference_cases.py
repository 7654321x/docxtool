"""Regression evidence distilled from common public-document heuristics.

These are negative guardrails for the existing authoritative Recognition chain,
not an alternative classifier or a copied external implementation.
"""
from __future__ import annotations

from docx import Document
from docxtool.sdk import recognize_docx


def _recognize(tmp_path, texts):
    path = tmp_path / "heuristic-counterexample.docx"
    doc = Document()
    for value in texts:
        doc.add_paragraph(value)
    doc.save(path)
    return recognize_docx(path, processing_mode="structural", recognition_mode="authoritative")


def test_colon_body_phrase_is_not_standalone_addressee(tmp_path):
    plan = _recognize(tmp_path, [
        "关于加强机关管理的通知",
        "各单位：",
        "现将工作安排通知如下：",
        "一、有关要求",
        "根据制度规定完成工作。",
    ])
    assert [block.type_id for block in plan.blocks] == [
        "title", "addressing", "body", "heading1", "body",
    ]


def test_dotted_date_and_version_are_not_numeric_headings(tmp_path):
    plan = _recognize(tmp_path, [
        "关于加强机关管理的通知",
        "各单位：",
        "2026.04.20",
        "1.2.3版本号",
        "继续做好相关安排。",
    ])
    assert plan.blocks[2].type_id != "heading3"
    assert plan.blocks[3].type_id != "heading3"


def test_attachment_numbering_keeps_context_without_becoming_heading(tmp_path):
    plan = _recognize(tmp_path, [
        "关于加强机关管理的通知",
        "各单位：",
        "请认真做好各项工作。",
        "附件：1.材料清单",
        "2.情况明细表",
        "北京市人民政府办公室",
        "2026年10月17日",
    ])
    assert plan.blocks[4].type_id == "attachment_note_item"
    assert [x.type_id for x in plan.blocks[-2:]] == ["sign_org", "sign_date"]
