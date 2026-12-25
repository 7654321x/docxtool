"""Digit font is a final inline override, not a replacement for the paragraph style."""

from io import BytesIO

import pytest
from docx import Document
from docx.oxml.ns import qn

from docxtool.document.engine import export_doc
from docxtool.document.importer import DocumentData, ParagraphData, ParagraphFeatures
from docxtool.document.style_config import PageSettings, StyleRule


@pytest.mark.parametrize("profile", ["docxtool", "wps_builtin"])
def test_digit_font_wins_across_roles_but_not_in_page_numbers(profile, caplog):
    lines = [
        ("2026年工作报告", "title"), ("第AB12项工作。", "body"),
        ("附件：1. 单位名单", "attachment_note"), ("测试单位", "sign_org"),
        ("2026年12月13日", "sign_date"), ("附件 12", "attachment_page_mark"),
        ("公文核查名单", "attachment_title"), ("附表正文 123。", "attachment_body"),
    ]
    data = DocumentData(
        paragraphs=[ParagraphData(text, role, text, ParagraphFeatures(text=text)) for text, role in lines],
        filepath="input.docx", strict_preservation=True,
    )
    rules = StyleRule.from_config()
    rules[6].font, rules[7].font, rules[8].font = "Arial", "Calibri", "宋体"
    rules[22].right_indent_explicit = False
    stream = BytesIO()
    stats = export_doc(
        data, rules, PageSettings(), stream, style_profile=profile, signature_block_options={"mode": "with_seal"},
    )
    assert stats["signature_blocks_adjusted"] == 1
    font_events = [record.getMessage() for record in caplog.records if "[全局西文字体]" in record.getMessage()]
    assert font_events == ["[全局西文字体] 结构与样式收尾后处理 段落数=8 数字=Arial 字母=Calibri"]
    doc = Document(stream)
    assert [p.text for p in doc.paragraphs] == [text for text, _ in lines]
    digits = [run for p in doc.paragraphs for run in p.runs if run.text.isdigit()]
    assert [r.text for r in digits] == ["2026", "12", "1", "2026", "12", "13", "12", "123"]
    assert all(r.font.name == "Arial" and r._r.rPr.rFonts.get(qn("w:hAnsi")) == "Arial" for r in digits)
    assert next(r.font.name for r in doc.paragraphs[1].runs if r.text == "AB") == "Calibri"
    assert [(r.text, r.font.name, r.font.size.pt) for r in doc.paragraphs[5].runs] == [
        ("附件 ", "黑体", 16), ("12", "Arial", 16),
    ]
    for footer in (doc.sections[0].footer, doc.sections[0].even_page_footer):
        assert {f.get(qn("w:ascii")) for f in footer._element.iter(qn("w:rFonts"))} == {"宋体"}
