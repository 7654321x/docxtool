"""Official output cleanup and numbering-anchor safety regression tests."""
from types import SimpleNamespace

import pytest
from docx import Document
from docx.enum.text import WD_COLOR_INDEX
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import RGBColor

from docxtool.document.engine.format_cleanup import clear_legacy_visual_format
from docxtool.document.engine.numbering_anchor import NumberingAnchor
from docxtool.document.style_config import StyleRule


def _add_element(parent, tag, value=None):
    element = OxmlElement(tag)
    if value is not None:
        element.set(qn("w:val"), str(value))
    parent.append(element)
    return element


def test_visual_cleanup_removes_noise_without_touching_text_numbering_or_emphasis():
    doc = Document()
    paragraph = doc.add_paragraph("保留文字")
    run = paragraph.runs[0]
    run.font.color.rgb = RGBColor(0, 255, 0)
    run.font.highlight_color = WD_COLOR_INDEX.YELLOW
    run.font.bold = True
    run.font.italic = True
    run.font.superscript = True
    _add_element(run._element.get_or_add_rPr(), "w:spacing", 180)
    _add_element(run._element.get_or_add_rPr(), "w:vanish")
    ppr = paragraph._element.get_or_add_pPr()
    num = _add_element(ppr, "w:numPr")
    _add_element(num, "w:ilvl", 1)
    _add_element(num, "w:numId", 25)
    _add_element(ppr, "w:shd")
    _add_element(ppr, "w:pBdr")

    removed = clear_legacy_visual_format(paragraph)

    assert removed == 6
    assert paragraph.text == "保留文字"
    assert paragraph._element.pPr.find(qn("w:numPr")) is num
    assert num.find(qn("w:numId")).get(qn("w:val")) == "25"
    assert num.find(qn("w:ilvl")).get(qn("w:val")) == "1"
    assert paragraph._element.pPr.find(qn("w:shd")) is None
    assert paragraph._element.pPr.find(qn("w:pBdr")) is None
    assert run.font.color.rgb is None
    assert run.font.highlight_color is None
    assert run.font.bold is True and run.font.italic is True
    assert run.font.superscript is True
    assert run._element.rPr.find(qn("w:spacing")) is None


def test_visual_cleanup_respects_preserve_layout_and_nontext_runs():
    doc = Document()
    paragraph = doc.add_paragraph("正文")
    run = paragraph.runs[0]
    run.font.color.rgb = RGBColor(255, 0, 0)
    before = paragraph._element.xml
    assert clear_legacy_visual_format(paragraph, preserve_layout=True) == 0
    assert paragraph._element.xml == before

    run._element.append(OxmlElement("w:fldChar"))
    assert clear_legacy_visual_format(paragraph) == 0
    assert run.font.color.rgb == RGBColor(255, 0, 0)


def _data(text, *, type_id="heading1", numbering="一、", native=None):
    return SimpleNamespace(
        text=text,
        type_id=type_id,
        meta={"numbering": numbering},
        features=SimpleNamespace(native_numbering=native),
    )


def test_source_literal_anchor_blocks_template_counter_and_is_idempotent():
    item = _data("三、实际标题内容", numbering="一、")
    anchor = NumberingAnchor.from_paragraph(item, None, allow_template=True)
    assert anchor.heading_level == 1
    assert anchor.numbering_source == "source_literal"
    assert anchor.prefix == "三、"
    paragraph = Document().add_paragraph(item.text)
    original = paragraph._element.xml
    assert anchor.write_once(paragraph, StyleRule.default_for_row(1)) is False
    assert anchor.numbering_written is True
    assert paragraph._element.xml == original
    with pytest.raises(ValueError, match="ALREADY_WRITTEN"):
        anchor.write_once(paragraph, StyleRule.default_for_row(1))


def test_native_anchor_uses_source_value_instead_of_heading_counter():
    native = object()
    source_numbers = SimpleNamespace(prefix=lambda marker: "（五）")
    item = _data("第五项工作", type_id="heading2", native=native)
    anchor = NumberingAnchor.from_paragraph(item, source_numbers, allow_template=True)
    assert anchor.heading_level == 2
    assert anchor.numbering_source == "source_native"
    paragraph = Document().add_paragraph(item.text)
    assert anchor.write_once(paragraph, StyleRule.default_for_row(2)) is True
    assert paragraph.text == "（五）第五项工作"
    assert paragraph._element.pPr is None or paragraph._element.pPr.find(qn("w:numPr")) is None
    assert anchor.numbering_written is True


def test_native_anchor_fails_closed_on_conflicting_manual_prefix():
    source_numbers = SimpleNamespace(prefix=lambda marker: "（五）")
    item = _data("（四）第五项工作", type_id="heading2", native=object())
    anchor = NumberingAnchor.from_paragraph(item, source_numbers, allow_template=True)
    paragraph = Document().add_paragraph(item.text)
    with pytest.raises(ValueError, match="CONFLICTING_PREFIX"):
        anchor.write_once(paragraph, StyleRule.default_for_row(2))
    assert paragraph.text == item.text
    assert not anchor.numbering_written


def test_native_anchor_rejects_malformed_typed_prefix_instead_of_doubling():
    item = _data("二.存在的问题", type_id="heading1", native=object())
    anchor = NumberingAnchor.from_paragraph(
        item, SimpleNamespace(prefix=lambda marker: "一、"), allow_template=True,
    )
    paragraph = Document().add_paragraph(item.text)
    with pytest.raises(ValueError, match="CONFLICTING_PREFIX"):
        anchor.write_once(paragraph, StyleRule.default_for_row(1))
    assert paragraph.text == "二.存在的问题"
    assert not anchor.numbering_written


def test_body_native_list_does_not_become_heading_and_cannot_write_xml_twice():
    source_numbers = SimpleNamespace(prefix=lambda marker: "4.")
    item = _data("这是一条普通列表正文。", type_id="body", native=object())
    anchor = NumberingAnchor.from_paragraph(item, source_numbers, allow_template=True)
    assert anchor.heading_level is None
    assert anchor.numbering_source == "source_native"
    paragraph = Document().add_paragraph(item.text)
    ppr = paragraph._element.get_or_add_pPr()
    _add_element(ppr, "w:numPr")
    with pytest.raises(ValueError, match="NATIVE_XML_PRESENT"):
        anchor.write_once(paragraph, StyleRule.default_for_row(5))
    assert not anchor.numbering_written


def test_template_anchor_is_applied_only_when_text_has_no_original_number():
    anchor = NumberingAnchor.from_paragraph(_data("标题正文"), None, allow_template=True)
    assert anchor.numbering_source == "template_generated"
    paragraph = Document().add_paragraph("标题正文")
    assert anchor.write_once(paragraph, StyleRule.default_for_row(1)) is True
    assert paragraph.text == "一、标题正文"
    assert paragraph.text.count("一、") == 1


def test_heading_literal_can_be_corrected_once_without_duplicate_prefix():
    item = _data("（六）第二层", type_id="heading2", numbering="（一）")
    anchor = NumberingAnchor.from_paragraph(item, None, allow_template=True)
    assert anchor.numbering_source == "source_literal"
    assert anchor.heading_level == 2
    normalized = anchor.prepare_literal_text(
        item.text, heading_prefix=item.meta["numbering"], normalize=True,
    )
    paragraph = Document().add_paragraph(normalized)
    assert anchor.write_once(paragraph, StyleRule.default_for_row(2)) is False
    assert paragraph.text == "（一）第二层"
    assert paragraph.text.count("（一）") == 1
    assert item.text == "（六）第二层"


@pytest.mark.parametrize("source", ["二、", "  二、 ", " （二） ", "1. ", "①"])
def test_standalone_literal_heading_is_not_renumbered_or_duplicated(source):
    item = _data(source, type_id="heading1", numbering="一、")
    anchor = NumberingAnchor.from_paragraph(item, None, allow_template=True)
    text = anchor.prepare_literal_text(item.text, heading_prefix="一、", normalize=True)
    paragraph = Document().add_paragraph(text)
    assert paragraph.text == source
    assert anchor.write_once(paragraph, StyleRule.default_for_row(1)) is False
    assert paragraph.text == source


def test_literal_heading_only_keeps_its_original_bound_token():
    anchor = NumberingAnchor.from_paragraph(_data("二、", type_id="heading1"), None, allow_template=True)
    with pytest.raises(ValueError, match="NUMBERING_ANCHOR_LITERAL_MISSING"):
        anchor.prepare_literal_text("三、", heading_prefix="一、", normalize=True)


def test_literal_normalization_respects_disabled_policy_and_body_rules():
    item = _data("1、重点任务", type_id="body", numbering="")
    anchor = NumberingAnchor.from_paragraph(item, None, allow_template=True)
    assert anchor.numbering_source == "source_literal"
    assert anchor.prepare_literal_text(item.text, normalize=False) == "1、重点任务"
    normalized = anchor.prepare_literal_text(item.text, normalize=True)
    assert normalized == "1.重点任务"
    paragraph = Document().add_paragraph(normalized)
    assert anchor.write_once(paragraph, StyleRule.default_for_row(5)) is False
    assert paragraph.text == "1.重点任务"
    assert item.text == "1、重点任务"


def test_literal_normalization_does_not_touch_original_native_numbers():
    item = _data("具体任务", type_id="heading1", numbering="一、", native=object())
    anchor = NumberingAnchor.from_paragraph(
        item, SimpleNamespace(prefix=lambda marker: "三、"), allow_template=True,
    )
    assert anchor.numbering_source == "source_native"
    assert anchor.prepare_literal_text(
        item.text, heading_prefix="一、", normalize=True,
    ) == item.text
    paragraph = Document().add_paragraph(item.text)
    assert anchor.write_once(paragraph, StyleRule.default_for_row(1)) is True
    assert paragraph.text == "三、具体任务"
