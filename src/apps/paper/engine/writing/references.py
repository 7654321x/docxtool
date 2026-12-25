"""Paper DOCX writing: references (canonical owner)."""

from __future__ import annotations

from ...core.models import FormatConfig
from .constants import NUMBERING_ORDER, PPR_ORDER, RPR_ORDER
from docx import Document as DocxDocument
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docxtool.ooxml import insert_ordered as _insert_ordered
from docxtool.ooxml import set_unique_ordered as _set_unique_ordered
from docxtool.ooxml import sort_known_children as _sort_known_children
from .measurements import _char_count as _char_count
from .measurements import _font_size_pt as _font_size_pt
from .measurements import _length as _length
from .paragraph_primitives import _clear_indent_attrs
import re

def _set_reference_indent_element(ind, paragraph, *, char_pt: float) -> None:
    properties = paragraph.style.properties if paragraph.style else {}
    extra = paragraph.style.extra if paragraph.style else {}
    before_value = properties.get("text_indent_before") or properties.get("left_indent")
    hanging_value = extra.get("hanging_indent")
    before_chars = _char_count(before_value, default_unit="字符")
    hanging_chars = _char_count(hanging_value, default_unit="字符")
    before_length = None if before_chars is not None else _length(before_value, char_pt=char_pt, default_unit="字符")
    hanging_length = None if hanging_chars is not None else _length(hanging_value, char_pt=char_pt, default_unit="字符")

    if before_chars is not None:
        ind.set(qn("w:leftChars"), str(int(round(before_chars * 100))))
        ind.set(qn("w:left"), str(max(0, int(round(before_chars * char_pt * 20)))))
    elif before_length is not None:
        ind.set(qn("w:left"), str(max(0, int(round(before_length.twips)))))
        _clear_indent_attrs(ind, "w:leftChars")
    else:
        ind.set(qn("w:leftChars"), "0")
        ind.set(qn("w:left"), "0")

    if hanging_chars is not None:
        ind.set(qn("w:hangingChars"), str(int(round(hanging_chars * 100))))
        ind.set(qn("w:hanging"), str(max(0, int(round(hanging_chars * char_pt * 20)))))
    elif hanging_length is not None:
        ind.set(qn("w:hanging"), str(max(0, int(round(hanging_length.twips)))))
        _clear_indent_attrs(ind, "w:hangingChars")
    else:
        ind.set(qn("w:hangingChars"), "250")
        ind.set(qn("w:hanging"), str(max(0, int(round(2.5 * char_pt * 20)))))
    _clear_indent_attrs(ind, "w:firstLine", "w:firstLineChars")


def _set_reference_paragraph_indent(para, paragraph, *, char_pt: float) -> None:
    p_pr = para._p.get_or_add_pPr()
    ind = p_pr.get_or_add_ind()
    _set_reference_indent_element(ind, paragraph, char_pt=char_pt)
    _sort_known_children(p_pr, PPR_ORDER)


def _next_numbering_id(numbering, tag: str, attr: str) -> int:
    values: list[int] = []
    for element in numbering.findall(qn(tag)):
        value = element.get(qn(attr))
        if value is not None and str(value).isdigit():
            values.append(int(value))
    return (max(values) + 1) if values else 1


def _reference_level_text(format_text: object) -> str:
    text = str(format_text or "[{n}]").strip() or "[{n}]"
    if "{n}" in text:
        return text.replace("{n}", "%1")
    if "%1" in text:
        return text
    match = re.search(r"\d+", text)
    if match:
        return text[:match.start()] + "%1" + text[match.end():]
    return "[%1]"


def _append_reference_number_run_properties(level, paragraph, config: FormatConfig) -> None:
    properties = paragraph.style.properties if paragraph.style else {}
    font_name = config.global_settings.digit_font or config.global_settings.western_font or "Times New Roman"
    font_size = _font_size_pt(properties.get("font_size")) or 9
    size_value = str(int(round(font_size * 2)))

    r_pr = OxmlElement("w:rPr")
    r_fonts = OxmlElement("w:rFonts")
    for attr in ("w:ascii", "w:hAnsi", "w:cs"):
        r_fonts.set(qn(attr), str(font_name))
    _insert_ordered(r_pr, r_fonts, RPR_ORDER)

    size = OxmlElement("w:sz")
    size.set(qn("w:val"), size_value)
    _insert_ordered(r_pr, size, RPR_ORDER)

    complex_size = OxmlElement("w:szCs")
    complex_size.set(qn("w:val"), size_value)
    _insert_ordered(r_pr, complex_size, RPR_ORDER)
    _sort_known_children(r_pr, RPR_ORDER)
    level.append(r_pr)


def _create_reference_numbering(docx: DocxDocument, paragraph, config: FormatConfig) -> str:
    numbering = docx.part.numbering_part.element
    properties = paragraph.style.properties if paragraph.style else {}
    char_pt = _font_size_pt(properties.get("font_size")) or 9
    abstract_num_id = _next_numbering_id(numbering, "w:abstractNum", "w:abstractNumId")
    num_id = _next_numbering_id(numbering, "w:num", "w:numId")
    abstract_num = OxmlElement("w:abstractNum")
    abstract_num.set(qn("w:abstractNumId"), str(abstract_num_id))

    multi_level_type = OxmlElement("w:multiLevelType")
    multi_level_type.set(qn("w:val"), "singleLevel")
    abstract_num.append(multi_level_type)

    level = OxmlElement("w:lvl")
    level.set(qn("w:ilvl"), "0")
    start = OxmlElement("w:start")
    start.set(qn("w:val"), "1")
    level.append(start)
    num_fmt = OxmlElement("w:numFmt")
    num_fmt.set(qn("w:val"), "decimal")
    level.append(num_fmt)
    suffix = OxmlElement("w:suff")
    suffix.set(qn("w:val"), "nothing")
    level.append(suffix)
    level_text = OxmlElement("w:lvlText")
    level_text.set(qn("w:val"), _reference_level_text(paragraph.meta.get("numbering_format")))
    level.append(level_text)
    level_justification = OxmlElement("w:lvlJc")
    level_justification.set(qn("w:val"), "left")
    level.append(level_justification)

    p_pr = OxmlElement("w:pPr")
    ind = OxmlElement("w:ind")
    _set_reference_indent_element(ind, paragraph, char_pt=char_pt)
    p_pr.append(ind)
    level.append(p_pr)
    _append_reference_number_run_properties(level, paragraph, config)
    abstract_num.append(level)
    _insert_ordered(numbering, abstract_num, NUMBERING_ORDER)

    num = OxmlElement("w:num")
    num.set(qn("w:numId"), str(num_id))
    abstract_ref = OxmlElement("w:abstractNumId")
    abstract_ref.set(qn("w:val"), str(abstract_num_id))
    num.append(abstract_ref)
    _insert_ordered(numbering, num, NUMBERING_ORDER)
    return str(num_id)


def _apply_reference_auto_numbering(para, num_id: str) -> None:
    p_pr = para._p.get_or_add_pPr()
    num_pr = OxmlElement("w:numPr")
    level = OxmlElement("w:ilvl")
    level.set(qn("w:val"), "0")
    num_pr.append(level)
    numbering_id = OxmlElement("w:numId")
    numbering_id.set(qn("w:val"), str(num_id))
    num_pr.append(numbering_id)
    _set_unique_ordered(p_pr, qn("w:numPr"), num_pr, PPR_ORDER)
    _sort_known_children(p_pr, PPR_ORDER)
