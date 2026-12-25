"""Paper TOC OOXML style definitions and in-document field-style rendering."""

from __future__ import annotations

from copy import deepcopy
from docx import Document as DocxDocument
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn

from docxtool.ooxml import (
    insert_ordered as _insert_ordered,
    set_unique_ordered as _set_unique_ordered,
    sort_known_children as _sort_known_children,
)
from ...core.models import FormatConfig
from .constants import (
    ALIGN_MAP, PPR_ORDER, RPR_ORDER, STYLE_ORDER,
    TOC_STYLE_BY_ID, TOC_STYLE_DEFINITIONS, TOC_TITLE_STYLE,
)
from .measurements import (
    _char_count, _font_size_pt, _length, _line_spacing_spec,
    _spacing_lines, _spacing_points,
)
from .paragraphs import apply_digit_spans
from .toc_contract import _resolved_toc_rule

def _style_child(tag: str, value: object | None = None):
    element = OxmlElement(tag)
    if value is not None:
        element.set(qn("w:val"), str(value))
    return element

def _style_element(styles_el, style_id: str, name: str):
    style = None
    for candidate in styles_el.findall(qn("w:style")):
        if candidate.get(qn("w:styleId")) == style_id:
            style = candidate
            break
    if style is None:
        style = OxmlElement("w:style")
        styles_el.append(style)
    style.set(qn("w:type"), "paragraph")
    style.set(qn("w:styleId"), style_id)
    style.set(qn("w:customStyle"), "0")
    _set_unique_ordered(style, qn("w:name"), _style_child("w:name", name), STYLE_ORDER)
    _set_unique_ordered(style, qn("w:basedOn"), _style_child("w:basedOn", "Normal"), STYLE_ORDER)
    _set_unique_ordered(style, qn("w:next"), _style_child("w:next", "Normal"), STYLE_ORDER)
    _set_unique_ordered(style, qn("w:uiPriority"), _style_child("w:uiPriority", "39"), STYLE_ORDER)
    return style


def _style_spacing_from_rule(properties: dict) -> OxmlElement | None:
    spacing = OxmlElement("w:spacing")
    changed = False
    line_spacing_spec = _line_spacing_spec(properties.get("line_spacing"))
    if line_spacing_spec is not None:
        line_spacing, multiple_value = line_spacing_spec
        changed = True
        if multiple_value:
            spacing.set(qn("w:line"), str(max(0, int(round(line_spacing * 240)))))
            spacing.set(qn("w:lineRule"), "auto")
        else:
            spacing.set(qn("w:line"), str(max(0, int(round(line_spacing * 20)))))
            spacing.set(qn("w:lineRule"), "exact")
    before_value = properties.get("space_before")
    after_value = properties.get("space_after")
    before_points = _spacing_points(before_value)
    after_points = _spacing_points(after_value)
    before_lines = _spacing_lines(before_value)
    after_lines = _spacing_lines(after_value)
    if before_points is not None:
        changed = True
        spacing.set(qn("w:before"), str(max(0, int(round(before_points * 20)))))
    elif before_lines is not None:
        changed = True
        spacing.set(qn("w:beforeLines"), str(max(0, int(round(before_lines * 100)))))
    if after_points is not None:
        changed = True
        spacing.set(qn("w:after"), str(max(0, int(round(after_points * 20)))))
    elif after_lines is not None:
        changed = True
        spacing.set(qn("w:afterLines"), str(max(0, int(round(after_lines * 100)))))
    return spacing if changed else None


def _toc_tab_stop(properties: dict) -> OxmlElement:
    tab = OxmlElement("w:tab")
    tab.set(qn("w:val"), "right")
    tab.set(qn("w:leader"), "dot" if properties.get("leader", "点线") == "点线" else "none")
    tab.set(qn("w:pos"), str(450 * 20))
    return tab


def _style_paragraph_properties(
    rule, *, char_pt: float, include_toc_tab: bool = True
) -> OxmlElement:
    properties = rule.properties if rule else {}
    p_pr = OxmlElement("w:pPr")

    alignment = properties.get("alignment")
    if alignment in ALIGN_MAP:
        jc = OxmlElement("w:jc")
        jc.set(qn("w:val"), {
            WD_ALIGN_PARAGRAPH.LEFT: "left",
            WD_ALIGN_PARAGRAPH.RIGHT: "right",
            WD_ALIGN_PARAGRAPH.CENTER: "center",
            WD_ALIGN_PARAGRAPH.JUSTIFY: "both",
        }.get(ALIGN_MAP[alignment], "left"))
        _insert_ordered(p_pr, jc, PPR_ORDER)

    if include_toc_tab:
        tabs = OxmlElement("w:tabs")
        tabs.append(_toc_tab_stop(properties))
        _insert_ordered(p_pr, tabs, PPR_ORDER)

    spacing = _style_spacing_from_rule(properties)
    if spacing is not None:
        _insert_ordered(p_pr, spacing, PPR_ORDER)

    left_indent_chars = _char_count(properties.get("left_indent"), default_unit="字符")
    left_indent = None if left_indent_chars is not None else _length(properties.get("left_indent"), char_pt=char_pt, default_unit="字符")
    first_line_indent_chars = _char_count(
        properties.get("first_line_indent"), default_unit="字符"
    )
    first_line_indent = (
        None
        if first_line_indent_chars is not None
        else _length(
            properties.get("first_line_indent"),
            char_pt=char_pt,
            default_unit="字符",
        )
    )
    if (
        left_indent_chars is not None
        or left_indent is not None
        or first_line_indent_chars is not None
        or first_line_indent is not None
    ):
        ind = OxmlElement("w:ind")
        if left_indent_chars is not None:
            ind.set(qn("w:leftChars"), str(int(round(left_indent_chars * 100))))
            ind.set(qn("w:left"), str(max(0, int(round(left_indent_chars * char_pt * 20)))))
        elif left_indent is not None:
            ind.set(qn("w:left"), str(int(round(left_indent))))
        if first_line_indent_chars is not None:
            ind.set(
                qn("w:firstLineChars"),
                str(int(round(first_line_indent_chars * 100))),
            )
            ind.set(
                qn("w:firstLine"),
                str(max(0, int(round(first_line_indent_chars * char_pt * 20)))),
            )
        elif first_line_indent is not None:
            ind.set(qn("w:firstLine"), str(int(round(first_line_indent))))
        _insert_ordered(p_pr, ind, PPR_ORDER)

    _sort_known_children(p_pr, PPR_ORDER)
    return p_pr


def _style_run_properties(rule, config: FormatConfig) -> OxmlElement:
    properties = rule.properties if rule else {}
    r_pr = OxmlElement("w:rPr")
    font = properties.get("font")
    western_font = config.global_settings.western_font or config.global_settings.digit_font
    r_fonts = OxmlElement("w:rFonts")
    if font:
        r_fonts.set(qn("w:eastAsia"), str(font))
        r_fonts.set(qn("w:hint"), "eastAsia")
    if western_font:
        r_fonts.set(qn("w:ascii"), str(western_font))
        r_fonts.set(qn("w:hAnsi"), str(western_font))
        r_fonts.set(qn("w:cs"), str(western_font))
    if r_fonts.attrib:
        _insert_ordered(r_pr, r_fonts, RPR_ORDER)

    font_size = _font_size_pt(properties.get("font_size"))
    if font_size is not None:
        size_value = str(int(round(font_size * 2)))
        size = OxmlElement("w:sz")
        size.set(qn("w:val"), size_value)
        _insert_ordered(r_pr, size, RPR_ORDER)
        complex_size = OxmlElement("w:szCs")
        complex_size.set(qn("w:val"), size_value)
        _insert_ordered(r_pr, complex_size, RPR_ORDER)

    if bool(properties.get("bold")):
        _insert_ordered(r_pr, OxmlElement("w:b"), RPR_ORDER)

    _sort_known_children(r_pr, RPR_ORDER)
    return r_pr


def _ensure_word_toc_styles(docx: DocxDocument, config: FormatConfig) -> None:
    styles_el = docx.styles.element
    for style_id, style_name, node in TOC_STYLE_DEFINITIONS:
        rule = _resolved_toc_rule(config, node)
        char_pt = _font_size_pt(rule.properties.get("font_size")) if rule else None
        style = _style_element(styles_el, style_id, style_name)
        _set_unique_ordered(
            style,
            qn("w:pPr"),
            _style_paragraph_properties(
                rule,
                char_pt=char_pt or 12,
                include_toc_tab=style_id != TOC_TITLE_STYLE[0],
            ),
            STYLE_ORDER,
        )
        _set_unique_ordered(style, qn("w:rPr"), _style_run_properties(rule, config), STYLE_ORDER)
        _sort_known_children(style, STYLE_ORDER)


def _toc_style_id(paragraph) -> str | None:
    p_pr = paragraph._p.pPr
    p_style = p_pr.find(qn("w:pStyle")) if p_pr is not None else None
    if p_style is not None:
        value = p_style.get(qn("w:val"))
        if value in TOC_STYLE_BY_ID:
            return value

    style = getattr(paragraph, "style", None)
    style_id = getattr(style, "style_id", None)
    if style_id in TOC_STYLE_BY_ID:
        return style_id

    style_name = (getattr(style, "name", "") or "").strip().lower().replace(" ", "")
    for candidate_id, (_type_id, _node) in TOC_STYLE_BY_ID.items():
        if style_name == candidate_id.lower():
            return candidate_id
    return None


def _apply_toc_paragraph_properties(paragraph, style_id: str, rule) -> None:
    p_pr = paragraph._p.get_or_add_pPr()
    p_style = OxmlElement("w:pStyle")
    p_style.set(qn("w:val"), style_id)
    _set_unique_ordered(p_pr, qn("w:pStyle"), p_style, PPR_ORDER)

    char_pt = _font_size_pt(rule.properties.get("font_size")) if rule else None
    template_p_pr = _style_paragraph_properties(
        rule,
        char_pt=char_pt or 12,
        include_toc_tab=style_id != TOC_TITLE_STYLE[0],
    )
    for child in list(template_p_pr):
        _set_unique_ordered(p_pr, child.tag, deepcopy(child), PPR_ORDER)
    _sort_known_children(p_pr, PPR_ORDER)


def _apply_toc_run_properties(paragraph, rule, config: FormatConfig) -> None:
    template_r_pr = _style_run_properties(rule, config)
    properties = rule.properties if rule else {}
    for run in paragraph.runs:
        r_pr = run._element.get_or_add_rPr()
        for child in list(template_r_pr):
            _set_unique_ordered(r_pr, child.tag, deepcopy(child), RPR_ORDER)
        if "bold" in properties and not bool(properties["bold"]):
            for bold in r_pr.findall(qn("w:b")):
                r_pr.remove(bold)
        _sort_known_children(r_pr, RPR_ORDER)
        apply_digit_spans(run, config)


def apply_template_toc_styles_to_document(docx: DocxDocument, config: FormatConfig) -> DocxDocument:
    """Apply xlsx-driven TOC styles to style definitions and generated TOC paragraphs."""
    _ensure_word_toc_styles(docx, config)
    for paragraph in docx.paragraphs:
        style_id = _toc_style_id(paragraph)
        if not style_id:
            continue
        _type_id, node = TOC_STYLE_BY_ID[style_id]
        rule = _resolved_toc_rule(config, node)
        _apply_toc_paragraph_properties(paragraph, style_id, rule)
        _apply_toc_run_properties(paragraph, rule, config)
    return docx
