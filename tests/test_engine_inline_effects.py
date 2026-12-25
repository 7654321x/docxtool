import pytest
from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn

from docxtool.document.engine.inline_effects import (
    apply_colon_bold,
    apply_inline_lead_bold,
    apply_key_value_line_format,
    apply_numbered_heading2_colon_format,
    apply_numbered_heading2_period_format,
    apply_responsibility_line,
    apply_special_bold,
    enforce_inline_heading2_format,
    handle_heading_period,
    normalize_responsibility_lines,
)
from docxtool.document.style_config import StyleRule
from docxtool.document.recognition.colon import colon_bold_range


@pytest.mark.parametrize("lead", [True, False])
def test_emphasis_preserves_manual_pages_and_soft_breaks_at_original_offsets(lead):
    from docx.enum.text import WD_BREAK

    paragraph = Document().add_paragraph()
    paragraph.add_run("统筹安")
    paragraph.add_run().add_break(WD_BREAK.PAGE)
    paragraph.add_run("排。普通正文。")
    paragraph.add_run().add_break()
    paragraph.add_run("一是认真落实。结尾文字。")
    paragraph.add_run().add_break(WD_BREAK.PAGE)
    original = paragraph.text
    if lead:
        apply_inline_lead_bold(paragraph, original, StyleRule.default_for_row(5), numbered=True)
    else:
        apply_special_bold(paragraph, original)
    assert paragraph.text == original
    cursor, breaks, weights = 0, [], []
    for run in paragraph.runs:
        for br in run._r.xpath("./w:br"):
            breaks.append((cursor, br.get(qn("w:type"))))
        cursor += len(run.text)
        weights.extend([run.bold] * len(run.text))
    assert breaks == [(3, "page"), (original.index("\n"), None), (len(original), "page")]
    assert weights[:5] == [lead] * 5
    pos = original.index("一是")
    assert weights[5:pos-1] == [False] * (pos-6)
    assert weights[pos:] == [True] * len("一是认真落实。") + [False] * len("结尾文字。")


def test_special_bold_keeps_body_after_lead_sentence_not_bold() -> None:
    doc = Document()
    paragraph = doc.add_paragraph("一是提高认识。后续正文")

    apply_special_bold(paragraph, paragraph.text)

    runs = [(run.text, run.font.bold) for run in paragraph.runs if run.text]
    assert runs == [("一是提高认识。", True), ("后续正文", False)]


@pytest.mark.parametrize(
    "text",
    (
        "紧盯执法办案第一要务，不断加强新时代审判工作。",
        "发展是第一要务，切实维护公平正义。",
        "坚持贯彻第一要求。",
        "执行统一要求。",
        "正文 一要加强管理。",
    ),
)
def test_special_bold_does_not_bold_words_containing_numbered_prefix(text: str) -> None:
    paragraph = Document().add_paragraph(text)
    apply_special_bold(paragraph, text)
    assert paragraph.text == text
    assert all(run.font.bold is False for run in paragraph.runs if run.text)


@pytest.mark.parametrize(
    ("text", "expected"),
    (
        (
            "正文结束。 一要强化工作。后续保持普通。",
            [("正文结束。 ", False), ("一要强化工作。", True), ("后续保持普通。", False)],
        ),
        (
            "文字说明；二是完善机制。后续正文。",
            [("文字说明；", False), ("二是完善机制。", True), ("后续正文。", False)],
        ),
        (
            "一是抓好落实。第一要务继续推进。二要强化协同。最后一段。",
            [
                ("一是抓好落实。", True),
                ("第一要务继续推进。", False),
                ("二要强化协同。", True),
                ("最后一段。", False),
            ],
        ),
    ),
)
def test_special_bold_requires_punctuation_boundary_and_preserves_text(
    text: str,
    expected,
) -> None:
    paragraph = Document().add_paragraph(text)
    apply_special_bold(paragraph, text)
    assert paragraph.text == text
    assert [(r.text, r.font.bold) for r in paragraph.runs if r.text] == expected


def test_colon_bold_only_bolds_short_label() -> None:
    doc = Document()
    paragraph = doc.add_paragraph("联系人：张三")

    apply_colon_bold(paragraph, paragraph.text, colon_bold_range(paragraph.text))

    runs = [(run.text, run.font.bold) for run in paragraph.runs if run.text]
    assert runs == [("联系人：", True), ("张三", False)]


def test_colon_bold_ignores_numeric_colon_and_uses_later_semantic_colon() -> None:
    numeric_doc = Document()
    numeric = numeric_doc.add_paragraph("11:00")
    apply_colon_bold(numeric, numeric.text, colon_bold_range(numeric.text))
    assert [(run.text, run.font.bold) for run in numeric.runs if run.text] == [("11:00", None)]

    labeled_doc = Document()
    labeled = labeled_doc.add_paragraph("时间：11:00")
    apply_colon_bold(labeled, labeled.text, colon_bold_range(labeled.text))
    assert [(run.text, run.font.bold) for run in labeled.runs if run.text] == [
        ("时间：", True),
        ("11:00", False),
    ]


def test_colon_bold_uses_raw_offset_with_whitespace_around_colons() -> None:
    numeric_doc = Document()
    numeric = numeric_doc.add_paragraph("11　：　00")
    apply_colon_bold(numeric, numeric.text, colon_bold_range(numeric.text))
    assert [(run.text, run.font.bold) for run in numeric.runs if run.text] == [
        ("11　：　00", None),
    ]

    labeled_doc = Document()
    labeled = labeled_doc.add_paragraph("时间 ： 11:00")
    apply_colon_bold(labeled, labeled.text, colon_bold_range(labeled.text))
    assert [(run.text, run.font.bold) for run in labeled.runs if run.text] == [
        ("时间 ：", True),
        (" 11:00", False),
    ]

    prefixed_doc = Document()
    prefixed = prefixed_doc.add_paragraph("1 : 2 标签：内容")
    apply_colon_bold(prefixed, prefixed.text, colon_bold_range(prefixed.text))
    assert [(run.text, run.font.bold) for run in prefixed.runs if run.text] == [
        ("1 : 2 ", False),
        ("标签：", True),
        ("内容", False),
    ]


@pytest.mark.parametrize(
    ("value", "prefix"),
    [
        ("时间11:00 标签：内容", "时间11:00 "),
        ("版本1:2 标签：内容", "版本1:2 "),
        ("会议时间 11 : 00 标签：内容", "会议时间 11 : 00 "),
        ("序号1：2 标签：内容", "序号1：2 "),
    ],
)
def test_colon_bold_keeps_prefixed_numeric_expression_normal(
    value: str,
    prefix: str,
) -> None:
    doc = Document()
    paragraph = doc.add_paragraph(value)

    apply_colon_bold(paragraph, paragraph.text, colon_bold_range(paragraph.text))

    assert [(run.text, run.font.bold) for run in paragraph.runs if run.text] == [
        (prefix, False),
        ("标签：", True),
        ("内容", False),
    ]


def test_responsibility_line_splits_repeated_labels_and_clears_indent() -> None:
    doc = Document()
    paragraph = doc.add_paragraph("责任单位：区政府责任单位：商务局")

    apply_responsibility_line(
        paragraph, paragraph.text, normalize_responsibility_lines(paragraph.text)
    )

    assert paragraph.text == "责任单位：区政府\n责任单位：商务局"
    assert [run.font.bold for run in paragraph.runs if run.text.startswith("责任单位：")] == [True, True]
    indent = paragraph._element.get_or_add_pPr().find(qn("w:ind"))
    assert indent is not None and indent.get(qn("w:firstLineChars")) == "0"


def test_key_value_line_format_uses_left_indent_when_manual_break_exists() -> None:
    doc = Document()
    paragraph = doc.add_paragraph()
    run = paragraph.add_run("责任单位：区政府")
    run.add_break()
    paragraph.add_run("联系人：张三")

    apply_key_value_line_format(paragraph)

    indent = paragraph._element.get_or_add_pPr().find(qn("w:ind"))
    assert indent is not None
    assert indent.get(qn("w:leftChars")) == "200"
    assert indent.get(qn("w:firstLineChars")) == "0"


def test_key_value_special_layout_keeps_both_indent_modes_and_run_content() -> None:
    from docx.shared import Pt

    for with_break in (False, True):
        doc = Document()
        paragraph = doc.add_paragraph("联系人：张三")
        if with_break:
            paragraph.runs[0].add_break()
            paragraph.add_run("电话：123")
        expected_text = paragraph.text
        for run in paragraph.runs:
            run.font.size = Pt(12)
        apply_key_value_line_format(paragraph)
        assert paragraph.text == expected_text
        ppr = paragraph._element.get_or_add_pPr()
        indent = ppr.find(qn("w:ind"))
        assert indent.get(qn("w:leftChars")) == ("200" if with_break else "0")
        assert indent.get(qn("w:firstLineChars")) == ("0" if with_break else "200")
        spacing = ppr.findall(qn("w:spacing"))
        assert len(spacing) == 1
        for name in ("before", "after", "beforeLines", "afterLines"):
            assert spacing[0].get(qn("w:" + name)) == "0"
        assert spacing[0].get(qn("w:line")) == "560"
        assert all(run.font.size == Pt(16) for run in paragraph.runs)


def test_inline_lead_bold_and_heading2_format_split_run_styles() -> None:
    doc = Document()
    paragraph = doc.add_paragraph("推动落实。后续正文")
    body_rule = StyleRule.default_for_row(5)
    lead_rule = StyleRule.default_for_row(2)

    apply_inline_lead_bold(paragraph, paragraph.text, body_rule, lead_rule)
    assert [(run.text, run.font.bold) for run in paragraph.runs if run.text] == [
        ("推动落实。", True),
        ("后续正文", False),
    ]
    lead_fonts = paragraph.runs[0]._r.rPr.rFonts
    body_fonts = paragraph.runs[1]._r.rPr.rFonts
    assert lead_fonts.get(qn("w:eastAsia")) == lead_rule.font
    assert paragraph.runs[0].font.size.pt == lead_rule.font_size_pt
    assert body_fonts.get(qn("w:eastAsia")) == body_rule.font
    assert paragraph.runs[1].font.size.pt == body_rule.font_size_pt

    heading = doc.add_paragraph("（一）标题内容。这里是正文")
    enforce_inline_heading2_format(heading, True, False)
    assert [(run.text, run.font.bold) for run in heading.runs if run.text] == [
        ("（一）标题内容。", True),
        ("这里是正文", False),
    ]


def test_numbered_heading2_colon_format_splits_fonts_without_splitting_paragraph() -> None:
    doc = Document()
    paragraph = doc.add_paragraph("（一）出席人员： 正文内容")
    heading_rule = StyleRule.default_for_row(2)
    body_rule = StyleRule.default_for_row(5)

    apply_numbered_heading2_colon_format(
        paragraph, paragraph.text.index("：") + 1, heading_rule, body_rule
    )

    assert len(doc.paragraphs) == 1
    assert paragraph.text == "（一）出席人员： 正文内容"
    assert [run.text for run in paragraph.runs] == ["（一）出席人员：", " 正文内容"]
    heading_fonts = paragraph.runs[0]._r.rPr.rFonts
    body_fonts = paragraph.runs[1]._r.rPr.rFonts
    assert heading_fonts.get(qn("w:eastAsia")) == heading_rule.font
    assert paragraph.runs[0].font.size.pt == heading_rule.font_size_pt
    assert paragraph.runs[0].font.bold == heading_rule.bold
    assert heading_fonts.get(qn("w:ascii")) == heading_rule.font
    assert body_fonts.get(qn("w:eastAsia")) == body_rule.font
    assert paragraph.runs[1].font.size.pt == body_rule.font_size_pt
    assert paragraph.runs[1].font.bold == body_rule.bold


def test_numbered_heading2_colon_format_respects_unbold_heading_config() -> None:
    doc = Document()
    paragraph = doc.add_paragraph("（二）工作安排:具体内容")
    heading_rule = StyleRule.default_for_row(2)
    heading_rule.bold = False
    body_rule = StyleRule.default_for_row(5)

    apply_numbered_heading2_colon_format(
        paragraph, paragraph.text.index(":") + 1, heading_rule, body_rule
    )

    assert [(run.text, run.font.bold) for run in paragraph.runs] == [
        ("（二）工作安排:", False),
        ("具体内容", body_rule.bold),
    ]


def test_numbered_heading2_colon_format_preserves_nontext_run_children() -> None:
    doc = Document()
    paragraph = doc.add_paragraph()
    run = paragraph.add_run("（一）标题： 正文")
    drawing = OxmlElement("w:drawing")
    run._element.append(drawing)
    heading_rule = StyleRule.default_for_row(2)
    body_rule = StyleRule.default_for_row(5)

    apply_numbered_heading2_colon_format(
        paragraph, paragraph.text.index("：") + 1, heading_rule, body_rule
    )

    assert paragraph.text == "（一）标题： 正文"
    assert len(paragraph._p.findall(".//" + qn("w:drawing"))) == 1
    assert drawing.getparent().tag == qn("w:r")


def test_numbered_heading2_period_format_applies_full_rules_in_one_paragraph() -> None:
    doc = Document()
    paragraph = doc.add_paragraph("（一）会议安排。 后续正文内容")
    drawing = OxmlElement("w:drawing")
    paragraph.runs[0]._element.append(drawing)
    heading_rule = StyleRule.default_for_row(2)
    body_rule = StyleRule.default_for_row(5)

    apply_numbered_heading2_period_format(
        paragraph, paragraph.text.index("。") + 1, heading_rule, body_rule
    )

    assert len(doc.paragraphs) == 1
    assert paragraph.text == "（一）会议安排。 后续正文内容"
    assert [run.text for run in paragraph.runs if run.text] == [
        "（一）会议安排。",
        " 后续正文内容",
    ]
    assert paragraph.runs[0]._r.rPr.rFonts.get(qn("w:eastAsia")) == heading_rule.font
    assert paragraph.runs[0].font.size.pt == heading_rule.font_size_pt
    assert paragraph.runs[0].font.bold == heading_rule.bold
    assert paragraph.runs[1]._r.rPr.rFonts.get(qn("w:eastAsia")) == body_rule.font
    assert paragraph.runs[1].font.size.pt == body_rule.font_size_pt
    assert paragraph.runs[1].font.bold == body_rule.bold
    assert len(paragraph._p.findall(".//" + qn("w:drawing"))) == 1


def test_heading_period_handler_removes_only_standalone_heading_period() -> None:
    assert handle_heading_period("（一）提高认识。") == "（一）提高认识"
    assert handle_heading_period("（一）提高认识。这里是正文") == "（一）提高认识。这里是正文"
    assert normalize_responsibility_lines("“责 任 单 位：区政府”") == ["责任单位：区政府"]

@pytest.mark.parametrize("delimiter", ["。", "："])
@pytest.mark.parametrize("enabled", [False, True])
def test_mixed_heading_emphasis_preserves_runs_and_objects(delimiter, enabled):
    heading = f"（一）一是完善工作机制{delimiter}"
    body = "一是加强协同。后续说明保持普通。二是明确职责。发展是第一要务。正文 一要继续推进。比如：后续说明。"
    paragraph = Document().add_paragraph(heading + body)
    drawing = OxmlElement("w:drawing")
    paragraph.runs[0]._r.append(drawing)
    heading_rule = StyleRule.default_for_row(2)
    body_rule = StyleRule.default_for_row(5)
    formatter = (apply_numbered_heading2_period_format if delimiter == "。"
                 else apply_numbered_heading2_colon_format)
    formatter(paragraph, len(heading), heading_rule, body_rule,
              numbered_bold_enabled=enabled)
    assert paragraph.text == heading + body
    assert len(paragraph._p.findall(".//" + qn("w:drawing"))) == 1
    assert drawing.getparent().tag == qn("w:r")
    chars = [(char, run.bold, run._r.rPr.rFonts.get(qn("w:eastAsia")))
             for run in paragraph.runs for char in run.text]
    expected_bold = [heading_rule.bold] * len(heading) + [body_rule.bold] * len(body)
    for lead in ("一是加强协同。", "二是明确职责。", "比如："):
        start = paragraph.text.index(lead)
        expected_bold[start:start + len(lead)] = [enabled] * len(lead)
    assert [bold for _, bold, _ in chars] == expected_bold
    assert all(font == heading_rule.font for _, _, font in chars[:len(heading)])
    assert all(font == body_rule.font for _, _, font in chars[len(heading):])
