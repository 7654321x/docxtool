"""Paper DOCX writing: paragraphs (canonical owner)."""

from __future__ import annotations

from copy import deepcopy
import re

from ...core.models import FormatConfig
from ...infra.logging_utils import log_event
from .constants import ALIGN_MAP, PPR_ORDER, TOC_TITLE_STYLE
from docx.enum.text import WD_TAB_ALIGNMENT
from docx.enum.text import WD_TAB_LEADER
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Pt
from docxtool.ooxml import insert_ordered as _insert_ordered
from docxtool.ooxml import set_unique_ordered as _set_unique_ordered
from docxtool.ooxml import sort_known_children as _sort_known_children
from .measurements import _char_count as _char_count
from .measurements import _font_size_pt as _font_size_pt
from .measurements import _length as _length
from .measurements import _number as _number
from .measurements import _spacing_length as _spacing_length
from .measurements import _spacing_lines as _spacing_lines
from .measurements import _spacing_points as _spacing_points
from .paragraph_primitives import _apply_line_spacing, _apply_outline_level, _clear_indent_char_attrs, _clear_outline_level, _paragraph_format_snapshot, _rule_id, _run_font_snapshot, _set_indent_chars, _set_paragraph_spacing_lines, _set_paragraph_spacing_points
from .references import _set_reference_paragraph_indent


def apply_digit_spans(run, config: FormatConfig) -> int:
    """Give ASCII digits their own font, without flattening tabs, fields or breaks."""
    settings = config.global_settings
    if not settings.digit_font or not settings.western_font or settings.digit_font == settings.western_font:
        return 0
    element = run._r
    if not any(re.search("[0-9]", node.text or "") for node in element.findall(qn("w:t"))):
        return 0

    # Only split literal text. Keep all non-text nodes in order and exactly once.
    # Retain the original run as the last fragment for any pending note anchor.
    groups = []
    for node in list(element):
        if node.tag == qn("w:rPr"):
            continue
        element.remove(node)
        parts = re.findall("[0-9]+|[^0-9]+", node.text or "") if node.tag == qn("w:t") else []
        for part in parts or [""]:
            digit = part.isascii() and part.isdigit()
            if not groups or groups[-1][0] != digit:
                groups.append((digit, []))
            child = node
            if len(parts) > 1:
                child = deepcopy(node)
                child.text = part
                if part != part.strip():
                    child.set(qn("xml:space"), "preserve")
            groups[-1][1].append(child)

    digit_spans = 0
    for index, (digit, children) in enumerate(groups):
        fragment = element
        if index < len(groups) - 1:
            fragment = deepcopy(element)
            element.addprevious(fragment)
        fragment.extend(children)
        if digit:
            fonts = fragment.get_or_add_rPr().get_or_add_rFonts()
            fonts.set(qn("w:ascii"), settings.digit_font)
            fonts.set(qn("w:hAnsi"), settings.digit_font)
            digit_spans += 1
    return digit_spans


def apply_run_fonts(run, paragraph, config: FormatConfig) -> None:
    before = _run_font_snapshot(run)
    r_pr = run._element.get_or_add_rPr()
    r_fonts = r_pr.get_or_add_rFonts()

    properties = paragraph.style.properties if paragraph.style else {}
    font = properties.get("font")
    if font:
        r_fonts.set(qn("w:eastAsia"), str(font))
        r_fonts.set(qn("w:hint"), "eastAsia")

    font_size = _font_size_pt(properties.get("font_size"))
    if font_size is not None:
        run.font.size = Pt(font_size)

    if "bold" in properties and not (
        paragraph.type_id == "toc" and not bool(properties["bold"])
    ):
        run.font.bold = bool(properties["bold"])

    if paragraph.style and paragraph.style.node in config.global_settings.western_font_exceptions:
        # This is an explicit node-level exception, not a request to leave
        # ASCII/HAnsi unset.  The template says the English abstract title
        # uses its style-page font for every character, so apply that font to
        # all script slots and skip only the global western-font override.
        if font:
            for attr in ("w:ascii", "w:hAnsi", "w:cs"):
                r_fonts.set(qn(attr), str(font))
        log_event(
            "apply_run_fonts",
            paragraph_id=paragraph.id,
            paragraph_type=paragraph.type_id,
            text_preview=run.text,
            rule_id=_rule_id("WRITE_RUN_FONTS", paragraph.style.node),
            reason="node uses its style-page font for all script slots instead of the global western font",
            before=before,
            after=_run_font_snapshot(run),
            node=paragraph.style.node,
            east_asia_font=font,
            font_size=font_size,
            bold=properties.get("bold"),
            western_font_skipped=True,
            result="SKIP",
        )
        return

    western_font = config.global_settings.western_font or config.global_settings.digit_font
    if western_font:
        for slot in ("w:ascii", "w:hAnsi", "w:cs"):
            r_fonts.set(qn(slot), western_font)
    digit_spans = apply_digit_spans(run, config)
    log_event(
        "apply_run_fonts",
        paragraph_id=paragraph.id,
        paragraph_type=paragraph.type_id,
        node=paragraph.style.node if paragraph.style else None,
        text_preview=run.text,
        rule_id=_rule_id("WRITE_RUN_FONTS", paragraph.style.node if paragraph.style else paragraph.type_id),
        reason="apply resolved East Asian and western font settings to run",
        before=before,
        after=_run_font_snapshot(run),
        east_asia_font=font,
        ascii_font=western_font,
        h_ansi_font=western_font,
        complex_script_font=western_font,
        digit_spans=digit_spans,
        font_size=font_size,
        bold=properties.get("bold"),
        result="OK",
    )


def apply_paragraph_format(para, paragraph) -> None:
    properties = paragraph.style.properties if paragraph.style else {}
    extra = paragraph.style.extra if paragraph.style else {}
    before_snapshot = _paragraph_format_snapshot(para)
    alignment = properties.get("alignment")
    if alignment in ALIGN_MAP:
        para.alignment = ALIGN_MAP[alignment]

    _apply_line_spacing(para, properties.get("line_spacing"))

    # 段前 / 段后默认按「行」处理；模板明确写“磅”时保留点值语义。
    before_value = properties.get("space_before")
    after_value = properties.get("space_after")
    before_points = _spacing_points(before_value)
    after_points = _spacing_points(after_value)
    before_length = _spacing_length(before_value)
    after_length = _spacing_length(after_value)
    if before_length is not None:
        before_points = None
    if after_length is not None:
        after_points = None
    before_lines = None if before_points is not None else _spacing_lines(before_value)
    after_lines = None if after_points is not None else _spacing_lines(after_value)
    if before_length is not None:
        before_lines = None
    if after_length is not None:
        after_lines = None
    if before_lines is None and before_points is None:
        before_lines = 0
    if after_lines is None and after_points is None:
        after_lines = 0
    if before_length is None and after_length is None:
        _set_paragraph_spacing_lines(para, before_lines, after_lines)
        _set_paragraph_spacing_points(para, before_points, after_points)
    else:
        if before_length is not None:
            para.paragraph_format.space_before = before_length
        else:
            _set_paragraph_spacing_lines(para, before_lines, None)
            _set_paragraph_spacing_points(para, before_points, None)
        if after_length is not None:
            para.paragraph_format.space_after = after_length
        else:
            _set_paragraph_spacing_lines(para, None, after_lines)
            _set_paragraph_spacing_points(para, None, after_points)

    # 上方留空 / 下方留空 —— 同样是「行」
    blank_before_value = properties.get("blank_before")
    blank_after_value = properties.get("blank_after")
    blank_before_length = _spacing_length(blank_before_value)
    blank_after_length = _spacing_length(blank_after_value)
    blank_before = _number(blank_before_value)
    blank_after = _number(blank_after_value)
    if blank_before_length is not None:
        para.paragraph_format.space_before = blank_before_length
    if blank_after_length is not None:
        para.paragraph_format.space_after = blank_after_length
    if (blank_before is not None and blank_before_length is None) or (blank_after is not None and blank_after_length is None):
        _set_paragraph_spacing_lines(
            para,
            blank_before if blank_before is not None and blank_before_length is None else before_lines,
            blank_after if blank_after is not None and blank_after_length is None else after_lines,
        )

    char_pt = _font_size_pt(properties.get("font_size")) or 12

    # 左缩进 / 首行缩进 —— 默认以「字符」为单位
    left_indent_chars = _char_count(properties.get("left_indent"), default_unit="字符")
    first_line_indent_chars = _char_count(properties.get("first_line_indent"), default_unit="字符")
    left_indent = None if left_indent_chars is not None else _length(properties.get("left_indent"), char_pt=char_pt, default_unit="字符")
    first_line_indent = None if first_line_indent_chars is not None else _length(properties.get("first_line_indent"), char_pt=char_pt, default_unit="字符")
    if left_indent_chars is not None:
        _set_indent_chars(para, left_chars=left_indent_chars, char_pt=char_pt)
    elif left_indent is not None:
        para.paragraph_format.left_indent = left_indent
        _clear_indent_char_attrs(para, "w:leftChars")
    if first_line_indent_chars is not None:
        _set_indent_chars(para, first_line_chars=first_line_indent_chars, char_pt=char_pt)
    elif first_line_indent is not None:
        para.paragraph_format.first_line_indent = first_line_indent
        _clear_indent_char_attrs(para, "w:firstLineChars", "w:hangingChars")

    hanging_indent_chars = _char_count(extra.get("hanging_indent"), default_unit="字符")
    hanging_indent = None if hanging_indent_chars is not None else _length(extra.get("hanging_indent"), char_pt=char_pt, default_unit="字符")
    if hanging_indent_chars is not None:
        _set_indent_chars(para, left_chars=hanging_indent_chars, hanging_chars=hanging_indent_chars, char_pt=char_pt)
    elif hanging_indent is not None:
        para.paragraph_format.left_indent = hanging_indent
        para.paragraph_format.first_line_indent = -hanging_indent
        _clear_indent_char_attrs(para, "w:leftChars", "w:hangingChars", "w:firstLineChars")

    if paragraph.type_id == "references_entry":
        p_pr = para._p.get_or_add_pPr()
        _set_reference_paragraph_indent(para, paragraph, char_pt=char_pt)
        for tag in ("w:wordWrap", "w:autoSpaceDE", "w:autoSpaceDN"):
            for old in p_pr.findall(qn(tag)):
                p_pr.remove(old)
        word_wrap = OxmlElement("w:wordWrap")
        word_wrap.set(qn("w:val"), "0")
        _insert_ordered(p_pr, word_wrap, PPR_ORDER)
        for tag in ("w:autoSpaceDE", "w:autoSpaceDN"):
            element = OxmlElement(tag)
            element.set(qn("w:val"), "0")
            _insert_ordered(p_pr, element, PPR_ORDER)
        _sort_known_children(p_pr, PPR_ORDER)

    outline_level = properties.get("outline_level")
    if paragraph.type_id.startswith("heading") and "toc_outline_level" in paragraph.meta:
        outline_level = paragraph.meta.get("toc_outline_level")
    if paragraph.meta.get("toc_suppress_outline"):
        outline_level = None
        _clear_outline_level(para)
    else:
        _apply_outline_level(para, outline_level)

    if paragraph.type_id.startswith("toc") and paragraph.type_id != "toc":
        leader = WD_TAB_LEADER.DOTS if properties.get("leader", "点线") == "点线" else WD_TAB_LEADER.SPACES
        para.paragraph_format.tab_stops.add_tab_stop(Pt(450), WD_TAB_ALIGNMENT.RIGHT, leader)

    if paragraph.type_id == "toc":
        p_style = OxmlElement("w:pStyle")
        p_style.set(qn("w:val"), TOC_TITLE_STYLE[0])
        _set_unique_ordered(para._p.get_or_add_pPr(), qn("w:pStyle"), p_style, PPR_ORDER)

    log_event(
        "apply_paragraph_format",
        paragraph_id=paragraph.id,
        paragraph_type=paragraph.type_id,
        text_preview=paragraph.text,
        rule_id=_rule_id("WRITE_PARAGRAPH_FORMAT", paragraph.style.node if paragraph.style else paragraph.type_id),
        reason="apply paragraph alignment, spacing, indent, and outline settings from style rule",
        before=before_snapshot,
        after=_paragraph_format_snapshot(para),
        node=paragraph.style.node if paragraph.style else None,
        alignment=alignment,
        line_spacing=properties.get("line_spacing"),
        space_before=properties.get("space_before"),
        space_after=properties.get("space_after"),
        blank_before=properties.get("blank_before"),
        blank_after=properties.get("blank_after"),
        left_indent=properties.get("left_indent"),
        first_line_indent=properties.get("first_line_indent"),
        hanging_indent=extra.get("hanging_indent"),
        outline_level=outline_level,
        applied_alignment=str(para.alignment),
        applied_space_before_lines=before_lines,
        applied_space_after_lines=after_lines,
        applied_left_indent=para.paragraph_format.left_indent,
        applied_first_line_indent=para.paragraph_format.first_line_indent,
        result="OK",
    )
