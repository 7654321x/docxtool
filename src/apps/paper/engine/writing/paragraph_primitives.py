"""Paper DOCX writing: paragraph primitives (canonical owner)."""

from __future__ import annotations

from ...core.models import DocumentData
from ..footnotes import footnote_ids_in_text
from .constants import PPR_ORDER, REFERENCE_NUMBER_TEXT_GAP, REFERENCE_TWO_DIGIT_NUMBER_TEXT_GAP
from docx import Document as DocxDocument
from docx.enum.text import WD_LINE_SPACING
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Pt
from docxtool.ooxml import insert_ordered as _insert_ordered
from docxtool.ooxml import set_unique_ordered as _set_unique_ordered
from docxtool.ooxml import sort_known_children as _sort_known_children
from .measurements import _line_spacing_spec as _line_spacing_spec
from .measurements import _number as _number
from .measurements import _twips as _twips
import re

def _rule_id(prefix: str, value: str | None = None) -> str:
    if not value:
        return prefix
    slug = re.sub(r"[^0-9a-zA-Z]+", "_", str(value)).strip("_").upper()
    return f"{prefix}_{slug}" if slug else prefix


def _set_paragraph_spacing_lines(para, before_lines=None, after_lines=None) -> None:
    """Set paragraph space-before / space-after in lines.

    OOXML stores line-based spacing in *w:beforeLines* / *w:afterLines*
    as 100ths of a line.  This is the native "段前×行" / "段后×行"
    behaviour — NOT a point approximation.
    """
    if before_lines is None and after_lines is None:
        return
    pPr = para._p.get_or_add_pPr()
    spacing = pPr.find(qn("w:spacing"))
    if spacing is None:
        spacing = OxmlElement("w:spacing")
        _insert_ordered(pPr, spacing, PPR_ORDER)
    if before_lines is not None:
        for attr in ("w:before", "w:beforeAutospacing"):
            key = qn(attr)
            if key in spacing.attrib:
                del spacing.attrib[key]
        spacing.set(qn("w:beforeLines"), str(max(0, int(round(before_lines * 100)))))
    if after_lines is not None:
        for attr in ("w:after", "w:afterAutospacing"):
            key = qn(attr)
            if key in spacing.attrib:
                del spacing.attrib[key]
        spacing.set(qn("w:afterLines"), str(max(0, int(round(after_lines * 100)))))


def _set_paragraph_spacing_points(para, before_points=None, after_points=None) -> None:
    """Set explicit point spacing without overwriting the other paragraph side."""
    if before_points is None and after_points is None:
        return
    p_pr = para._p.get_or_add_pPr()
    spacing = _ensure_spacing_element(p_pr)
    if before_points is not None:
        for attr in ("w:beforeLines", "w:beforeAutospacing"):
            key = qn(attr)
            if key in spacing.attrib:
                del spacing.attrib[key]
        spacing.set(qn("w:before"), str(max(0, int(round(before_points * 20)))))
    if after_points is not None:
        for attr in ("w:afterLines", "w:afterAutospacing"):
            key = qn(attr)
            if key in spacing.attrib:
                del spacing.attrib[key]
        spacing.set(qn("w:after"), str(max(0, int(round(after_points * 20)))))


def _ensure_spacing_element(parent) -> OxmlElement:
    spacing = parent.find(qn("w:spacing"))
    if spacing is None:
        spacing = OxmlElement("w:spacing")
        _insert_ordered(parent, spacing, PPR_ORDER)
    return spacing


def _normalize_document_paragraph_defaults(docx: DocxDocument) -> None:
    styles_el = docx.styles.element
    doc_defaults = styles_el.find(qn("w:docDefaults"))
    if doc_defaults is not None:
        p_pr_default = doc_defaults.find(qn("w:pPrDefault"))
        if p_pr_default is None:
            p_pr_default = OxmlElement("w:pPrDefault")
            doc_defaults.append(p_pr_default)
        p_pr = p_pr_default.find(qn("w:pPr"))
        if p_pr is None:
            p_pr = OxmlElement("w:pPr")
            p_pr_default.append(p_pr)
        spacing = _ensure_spacing_element(p_pr)
        spacing.set(qn("w:before"), "0")
        spacing.set(qn("w:after"), "0")

    normal_style = None
    for style in styles_el.findall(qn("w:style")):
        if style.get(qn("w:styleId")) == "Normal":
            normal_style = style
            break
    if normal_style is not None:
        p_pr = normal_style.find(qn("w:pPr"))
        if p_pr is None:
            p_pr = OxmlElement("w:pPr")
            normal_style.append(p_pr)
        spacing = _ensure_spacing_element(p_pr)
        spacing.set(qn("w:before"), "0")
        spacing.set(qn("w:after"), "0")


def _run_font_snapshot(run) -> dict[str, object]:
    r_pr = run._element.rPr
    r_fonts = r_pr.rFonts if r_pr is not None else None
    return {
        "eastAsia": r_fonts.get(qn("w:eastAsia")) if r_fonts is not None else None,
        "ascii": r_fonts.get(qn("w:ascii")) if r_fonts is not None else None,
        "hAnsi": r_fonts.get(qn("w:hAnsi")) if r_fonts is not None else None,
        "complexScript": r_fonts.get(qn("w:cs")) if r_fonts is not None else None,
        "fontSizePt": run.font.size.pt if run.font.size is not None else None,
        "bold": run.font.bold,
    }


def _paragraph_format_snapshot(para) -> dict[str, object]:
    p_pr = para._p.get_or_add_pPr()
    spacing = p_pr.find(qn("w:spacing"))
    outline = p_pr.find(qn("w:outlineLvl"))
    ind = p_pr.find(qn("w:ind"))
    return {
        "alignment": str(para.alignment),
        "lineSpacingRule": str(para.paragraph_format.line_spacing_rule),
        "lineSpacing": str(para.paragraph_format.line_spacing),
        "beforeLines": spacing.get(qn("w:beforeLines")) if spacing is not None else None,
        "afterLines": spacing.get(qn("w:afterLines")) if spacing is not None else None,
        "leftIndent": _twips(para.paragraph_format.left_indent),
        "firstLineIndent": _twips(para.paragraph_format.first_line_indent),
        "leftChars": ind.get(qn("w:leftChars")) if ind is not None else None,
        "firstLineChars": ind.get(qn("w:firstLineChars")) if ind is not None else None,
        "hangingChars": ind.get(qn("w:hangingChars")) if ind is not None else None,
        "outlineLevel": outline.get(qn("w:val")) if outline is not None else None,
    }


def _clear_indent_attrs(ind, *attrs: str) -> None:
    for attr in attrs:
        key = qn(attr)
        if key in ind.attrib:
            del ind.attrib[key]


def _set_indent_chars(
    para,
    *,
    left_chars: float | None = None,
    first_line_chars: float | None = None,
    hanging_chars: float | None = None,
    char_pt: float = 12,
) -> None:
    p_pr = para._p.get_or_add_pPr()
    ind = p_pr.get_or_add_ind()
    _sort_known_children(p_pr, PPR_ORDER)
    if left_chars is not None:
        ind.set(qn("w:leftChars"), str(int(round(left_chars * 100))))
        ind.set(qn("w:left"), str(max(0, int(round(left_chars * char_pt * 20)))))
    if first_line_chars is not None:
        ind.set(qn("w:firstLineChars"), str(int(round(first_line_chars * 100))))
        ind.set(qn("w:firstLine"), str(max(0, int(round(first_line_chars * char_pt * 20)))))
        _clear_indent_attrs(ind, "w:hanging", "w:hangingChars")
    if hanging_chars is not None:
        ind.set(qn("w:hangingChars"), str(int(round(hanging_chars * 100))))
        ind.set(qn("w:hanging"), str(max(0, int(round(hanging_chars * char_pt * 20)))))
        _clear_indent_attrs(ind, "w:firstLine", "w:firstLineChars")


def _clear_indent_char_attrs(para, *attrs: str) -> None:
    p_pr = para._p.get_or_add_pPr()
    ind = p_pr.find(qn("w:ind"))
    if ind is None:
        return
    _clear_indent_attrs(ind, *attrs)


def _apply_line_spacing(para, value) -> None:
    spec = _line_spacing_spec(value)
    if spec is None:
        return
    amount, multiple_value = spec
    if multiple_value:
        para.paragraph_format.line_spacing_rule = WD_LINE_SPACING.MULTIPLE
        para.paragraph_format.line_spacing = amount
    else:
        para.paragraph_format.line_spacing_rule = WD_LINE_SPACING.EXACTLY
        para.paragraph_format.line_spacing = Pt(amount)


def _apply_outline_level(para, value) -> None:
    level = _number(value)
    if level is None:
        return
    p_pr = para._p.get_or_add_pPr()
    outline = p_pr.find(qn("w:outlineLvl"))
    if outline is None:
        outline = OxmlElement("w:outlineLvl")
        _insert_ordered(p_pr, outline, PPR_ORDER)
    outline.set(qn("w:val"), str(max(int(level) - 1, 0)))


def _clear_outline_level(para) -> None:
    p_pr = para._p.get_or_add_pPr()
    for outline in list(p_pr.findall(qn("w:outlineLvl"))):
        p_pr.remove(outline)


def _set_unique(parent, tag, element):
    """Replace any existing child with *tag* with *element*."""
    _set_unique_ordered(parent, tag, element, PPR_ORDER)


def _disable_widow_control(para) -> None:
    """Set widowControl=0 on the paragraph to allow splitting across pages."""
    p_pr = para._p.get_or_add_pPr()
    wc = OxmlElement("w:widowControl")
    wc.set(qn("w:val"), "0")
    _set_unique_ordered(p_pr, qn("w:widowControl"), wc, PPR_ORDER)


def _clear_paragraph(paragraph) -> None:
    element = paragraph._p
    for child in list(element):
        element.remove(child)


def _paragraph_text(paragraph) -> str:
    properties = paragraph.style.properties if paragraph.style else {}
    text = paragraph.text
    if paragraph.style and not text and paragraph.style.text:
        text = paragraph.style.text
    prefix_label = properties.get("prefix_label")
    if prefix_label and not text.startswith(str(prefix_label)):
        text = str(prefix_label) + text

    number_prefix = "" if paragraph.type_id == "references_entry" else paragraph.meta.get("number_prefix", "")
    if number_prefix:
        text = number_prefix + text
    return text


def _preserve_run_text_spaces(run) -> None:
    for text_element in run._element.findall(qn("w:t")):
        text_element.set(qn("xml:space"), "preserve")


def _paragraph_footnotes(doc: DocumentData, paragraph, text: str) -> dict[int, str]:
    footnotes = dict(paragraph.meta.get("footnotes") or {})
    for fn_id in footnote_ids_in_text(text):
        if fn_id not in footnotes and fn_id in doc.footnotes:
            footnotes[fn_id] = doc.footnotes[fn_id]
    return footnotes


def _reference_number_text_gap(paragraph) -> str:
    counter = paragraph.meta.get("counter")
    try:
        number = int(counter)
    except (TypeError, ValueError):
        return REFERENCE_NUMBER_TEXT_GAP
    return REFERENCE_TWO_DIGIT_NUMBER_TEXT_GAP if number >= 10 else REFERENCE_NUMBER_TEXT_GAP
