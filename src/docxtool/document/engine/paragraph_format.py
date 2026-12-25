"""Paragraph-level formatting helpers for the DOCX renderer.

本模块只负责渲染阶段的段落直接格式：字体、对齐、缩进、段前段后、
网格对齐和孤行控制。它只消费已经确定的 ``StyleRule``，不读取识别
上下文，也不改变段落文本、顺序或最终类型。
"""

from __future__ import annotations

import copy
from dataclasses import dataclass

from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docxtool.ooxml import replace_first_append
from docxtool.document.engine.render_text import AttachmentIndent
from docxtool.document.engine.typography import apply_run_character_spacing, apply_run_style
from docxtool.document.configuration.models import StyleRule, line_spacing_to_twips
from docxtool.document.diagnostics.logging import logger


def apply_right_indent(paragraph, characters: float = 2) -> None:
    """设置右缩进；只覆盖右缩进，不改变对齐、左缩进或首行缩进。"""
    properties = paragraph._element.get_or_add_pPr()
    indent = _get_or_add_indent(properties)
    indent.set(qn("w:right"), str(int(round(characters * 320))))
    indent.set(qn("w:rightChars"), str(int(round(characters * 100))))


def set_widow_control(paragraph, enabled: bool) -> None:
    """设置孤行控制开关；传入段落和布尔值，返回 None。"""
    properties = paragraph._element.get_or_add_pPr()
    widow_control = OxmlElement("w:widowControl")
    widow_control.set(qn("w:val"), "1" if enabled else "0")
    _set_unique(properties, qn("w:widowControl"), widow_control)


def apply_first_line_indent_chars(paragraph, chars: int) -> None:
    """设置首行缩进；只覆盖首行/悬挂属性，保留左右缩进。"""
    properties = paragraph._element.get_or_add_pPr()
    indent = _get_or_add_indent(properties)
    for attr in ("w:firstLine", "w:firstLineChars", "w:hanging", "w:hangingChars"):
        indent.attrib.pop(qn(attr), None)
    indent.set(qn("w:firstLineChars"), str(int(round(chars * 100))))
    indent.set(qn("w:firstLine"), str(int(round(chars * 320))))


def apply_left_indent_chars(paragraph, chars: float) -> None:
    """设置整段左缩进；只覆盖左缩进，保留首行、悬挂和右缩进。"""
    properties = paragraph._element.get_or_add_pPr()
    indent = _get_or_add_indent(properties)
    indent.set(qn("w:leftChars"), str(int(round(chars * 100))))
    indent.set(qn("w:left"), str(int(round(chars * 320))))


def apply_hanging_indent_chars(paragraph, first_chars: float, follow_chars: float) -> None:
    """设置兼容悬挂缩进；传入首行和后续行字符列，返回 None。"""
    base = max(float(first_chars or 0), 0.0)
    follow = max(float(follow_chars or base), base)
    properties = paragraph._element.get_or_add_pPr()
    indent = _get_or_add_indent(properties)
    _clear_indent_attrs(indent)
    indent.set(qn("w:firstLineChars"), str(int(base * 100)))
    indent.set(qn("w:firstLine"), str(int(base * 320)))
    if follow > base:
        hanging = int(max(0, round((follow - base) * 100)))
        if hanging:
            indent.set(qn("w:hangingChars"), str(hanging))


def set_para_spacing(
    paragraph,
    before_lines: float = 0,
    after_lines: float = 0,
    line_twips: int = 560,
) -> None:
    """设置最终段落间距；0 值始终显式写入，避免旧样式或编号属性回流。"""
    properties = paragraph._element.get_or_add_pPr()
    spacing = OxmlElement("w:spacing")
    spacing.set(qn("w:before"), str(int(round(before_lines * line_twips))))
    spacing.set(qn("w:beforeLines"), str(int(round(before_lines * 100))))
    spacing.set(qn("w:after"), str(int(round(after_lines * line_twips))))
    spacing.set(qn("w:afterLines"), str(int(round(after_lines * 100))))
    spacing.set(qn("w:beforeAutospacing"), "0")
    spacing.set(qn("w:afterAutospacing"), "0")
    if line_twips > 0:
        spacing.set(qn("w:line"), str(line_twips))
        spacing.set(qn("w:lineRule"), "exact")
    _set_unique(properties, qn("w:spacing"), spacing)


def resolve_rule_spacing_lines(
    rule: StyleRule,
    *,
    default_before: float = 0.0,
    default_after: float = 0.0,
) -> tuple[float, float]:
    """Resolve the single owner for paragraph before/after spacing."""

    before = (
        getattr(rule, "spacing_before", 0.0)
        if getattr(rule, "spacing_before_explicit", True)
        else default_before
    )
    after = (
        getattr(rule, "spacing_after", 0.0)
        if getattr(rule, "spacing_after_explicit", True)
        else default_after
    )
    return float(before or 0.0), float(after or 0.0)


@dataclass(frozen=True)
class ResolvedParagraphSpacing:
    """Final OOXML spacing plan, with its winning rule for diagnostics."""

    before_lines: float
    after_lines: float
    source: str


@dataclass(frozen=True)
class EffectiveStyle:
    """Resolved per-paragraph formatting plan; does not own JSON parsing."""

    rule: StyleRule
    spacing: ResolvedParagraphSpacing
    line_twips: int
    pin_zero_indent: bool
    note_indent: AttachmentIndent | None = None


def resolve_effective_paragraph_spacing(
    rule: StyleRule,
    *,
    paragraph_type: str,
    previous_type: str,
    next_type: str,
    body_flow_started: bool,
    default_before: float,
    default_after: float,
    style_profile: str = "docxtool",
) -> ResolvedParagraphSpacing:
    """Explicit profile fields win over contextual spacing on both output paths.

    This function only decides spacing. It never writes DOCX, mutates a rule,
    or changes the already-recognized paragraph type.
    """
    if paragraph_type in {"role_name", "author_line", "meeting_title_meta", "location_line"}:
        fallback = ResolvedParagraphSpacing(
            float(paragraph_type == "role_name" and previous_type in {"title", "title_cont"}),
            float(paragraph_type == "role_name" and next_type != "date_line"),
            "head_metadata",
        )
    elif paragraph_type == "date_line":
        fallback = ResolvedParagraphSpacing(0.0, 0.0, "date_line")
    elif paragraph_type == "addressing" and body_flow_started:
        fallback = ResolvedParagraphSpacing(0.0, 0.0, "repeated_addressing")
    elif paragraph_type in {"heading2", "heading3", "heading4"}:
        fallback = ResolvedParagraphSpacing(0.0, 0.0, "subheading")
    elif paragraph_type == "sign_org" and previous_type in {
        "attachment_note", "attachment_note_item",
    }:
        fallback = ResolvedParagraphSpacing(3.0, 0.0, "attachment_signature")
    else:
        fallback = None
    if fallback is not None:
        if not (rule.spacing_before_explicit or rule.spacing_after_explicit):
            return fallback
        # The two fields are independent: zero is not a missing value.
        default_before, default_after = fallback.before_lines, fallback.after_lines
    if paragraph_type in {"attachment_page_mark", "attachment_title"}:
        # An older preset may omit a field on either row. Keep this row's
        # resolved defaults, not the document-wide paragraph spacing.
        default_before, default_after = rule.spacing_before, rule.spacing_after
    if paragraph_type == "attachment_note":
        # Legacy templates may omit this field. Match the editor's first-note
        # default, not the document-wide body spacing; explicit zero still wins.
        default_before = rule.spacing_before
    before, after = resolve_rule_spacing_lines(
        rule, default_before=default_before, default_after=default_after,
    )
    source = "style_rule"
    if fallback is not None and not (rule.spacing_before_explicit and rule.spacing_after_explicit):
        source = "style_rule+" + fallback.source
    return ResolvedParagraphSpacing(before, after, source)


def resolve_effective_style(
    rule: StyleRule,
    *,
    paragraph_type: str,
    previous_type: str,
    next_type: str,
    body_flow_started: bool,
    default_before: float,
    default_after: float,
    line_twips: int,
    note_indent: AttachmentIndent | None = None,
    style_profile: str = "docxtool",
) -> EffectiveStyle:
    """Capture the final StyleRule and spacing once before any OOXML write."""
    resolved_rule = copy.copy(rule)
    spacing = resolve_effective_paragraph_spacing(
        resolved_rule,
        paragraph_type=paragraph_type,
        previous_type=previous_type,
        next_type=next_type,
        body_flow_started=body_flow_started,
        default_before=default_before,
        default_after=default_after,
        style_profile=style_profile,
    )
    return EffectiveStyle(
        rule=resolved_rule,
        spacing=spacing,
        line_twips=line_twips,
        # Explicit zeros clear old direct or inherited indents; configured
        # non-zero values are still taken from the resolved rule.
        pin_zero_indent=paragraph_type in {"title2", "dispatch_number", "addressing"}
        or paragraph_type in {"attachment_page_mark", "attachment_title"}
        or (
            paragraph_type in {
                "title", "title_cont", "embedded_document_title", "heading1", "heading2", "heading3", "heading4",
                "body", "attachment_body", "meeting_meta", "note", "quote", "list", "list_item",
                "annotation", "key_value_line", "responsibility_line",
                "date_line", "author_line", "role_name", "meeting_title_meta", "location_line",
                "closing", "glossary_title", "glossary_item",
                "attachment_note", "attachment_note_item", "sign_org", "sign_date",
            }
            and (rule.first_line_indent_explicit or rule.left_indent_explicit or rule.right_indent_explicit)
        ),
        note_indent=note_indent,
    )


def apply_paragraph_indentation(
    paragraph, rule: StyleRule, *, pin_zero_indent: bool = False,
    note_indent: AttachmentIndent | None = None,
) -> None:
    """Single owner of the rule's first/left/right direct indent XML."""
    properties = paragraph._element.get_or_add_pPr()
    first_line = max(float(getattr(rule, "first_line_indent", 0.0) or 0.0), 0.0)
    left_indent = max(float(getattr(rule, "left_indent", 0.0) or 0.0), 0.0)
    right_indent = max(float(getattr(rule, "right_indent", 0.0) or 0.0), 0.0)
    indent = properties.find(qn("w:ind"))
    if note_indent is not None:
        left_indent = note_indent.wrap_start
        first_line = note_indent.first_start - left_indent
    if pin_zero_indent or indent is not None or any(value > 0 for value in (first_line, left_indent, right_indent)):
        indent = _get_or_add_indent(properties)
        _clear_indent_attrs(indent)
        for attr in ("w:right", "w:rightChars"):
            indent.attrib.pop(qn(attr), None)
        char_twips = max(1, int(round(float(getattr(rule, "font_size_pt", 16.0) or 16.0) * 20)))
        first_attr = "w:hanging" if first_line < 0 else "w:firstLine"
        indent.set(qn(first_attr + "Chars"), str(int(round(abs(first_line) * 100))))
        indent.set(qn(first_attr), str(int(round(abs(first_line) * char_twips))))
        indent.set(qn("w:leftChars"), str(int(round(left_indent * 100))))
        indent.set(qn("w:left"), str(int(round(left_indent * char_twips))))
        indent.set(qn("w:rightChars"), str(int(round(right_indent * 100))))
        indent.set(qn("w:right"), str(int(round(right_indent * char_twips))))


def apply_paragraph_page_break(paragraph, enabled: bool) -> None:
    """Write only the explicit page-break-before rule."""
    if enabled:
        properties = paragraph._element.get_or_add_pPr()
        page_break = OxmlElement("w:pageBreakBefore")
        _set_unique(properties, qn("w:pageBreakBefore"), page_break)


def apply_paragraph_alignment(paragraph, alignment: str) -> None:
    """Write only paragraph alignment, leaving the other pPr attributes."""
    alignment_id = align_to_enum(alignment)
    if alignment_id is not None:
        paragraph.alignment = alignment_id


def apply_paragraph_grid_policy(paragraph, row_index: int) -> None:
    """Own the ordinary paragraph snap-to-grid flag."""
    properties = paragraph._element.get_or_add_pPr()
    snap = OxmlElement("w:snapToGrid")
    snap.set(qn("w:val"), "1" if row_index >= 5 else "0")
    _set_unique(properties, qn("w:snapToGrid"), snap)


def apply_paragraph_controls(paragraph) -> None:
    """Disable inherited contextual spacing and widow/orphan control."""
    properties = paragraph._element.get_or_add_pPr()
    contextual = OxmlElement("w:contextualSpacing")
    contextual.set(qn("w:val"), "0")
    _set_unique(properties, qn("w:contextualSpacing"), contextual)
    set_widow_control(paragraph, False)


def apply_heading_run_spacing(paragraph) -> None:
    """Preserve the legacy heading-level zero character spacing."""
    for run in paragraph.runs:
        apply_run_character_spacing(run, 0, mode="append")


def apply_rule_paragraph_format(
    paragraph,
    rule: StyleRule,
    line_twips: int,
    *,
    default_spacing_before: float = 0.0,
    default_spacing_after: float = 0.0,
    spacing: ResolvedParagraphSpacing | None = None,
    pin_zero_indent: bool = False,
    note_indent: AttachmentIndent | None = None,
) -> None:
    """应用最终段落格式；只写一次间距，保留未传计划的兼容调用。"""
    if spacing is None:
        before_lines, after_lines = resolve_rule_spacing_lines(
            rule,
            default_before=default_spacing_before,
            default_after=default_spacing_after,
        )
    else:
        before_lines, after_lines = spacing.before_lines, spacing.after_lines
    set_para_spacing(
        paragraph,
        before_lines=before_lines,
        after_lines=after_lines,
        line_twips=line_twips,
    )
    if rule.line_spacing_pt is not None:
        paragraph._element.get_or_add_pPr().find(qn("w:spacing")).set(
            qn("w:line"), str(line_spacing_to_twips(f"styles[{rule.row_index}].line_spacing_pt", rule.line_spacing_pt))
        )
    apply_paragraph_indentation(paragraph, rule, pin_zero_indent=pin_zero_indent, note_indent=note_indent)
    apply_paragraph_page_break(paragraph, getattr(rule, "page_break_before", False))


def apply_style(paragraph, rule: StyleRule) -> None:
    """应用 run 和基础段落样式；传入段落和 StyleRule，返回 None。"""
    if not paragraph.runs:
        paragraph.add_run("")

    for run in paragraph.runs:
        apply_run_style(
            run, cn_font=rule.font, size_pt=rule.font_size_pt, bold=rule.bold,
        )

    apply_paragraph_alignment(paragraph, rule.alignment)
    apply_paragraph_grid_policy(paragraph, rule.row_index)
    if rule.row_index < 5:
        set_widow_control(paragraph, False)
        apply_heading_run_spacing(paragraph)



def align_to_enum(align_str: str):
    """转换对齐值；传入中英文对齐字符串，返回 python-docx 枚举或 None。"""
    mapping = {
        "left": WD_ALIGN_PARAGRAPH.LEFT,
        "center": WD_ALIGN_PARAGRAPH.CENTER,
        "right": WD_ALIGN_PARAGRAPH.RIGHT,
        "justify": WD_ALIGN_PARAGRAPH.JUSTIFY,
        "distribute": WD_ALIGN_PARAGRAPH.DISTRIBUTE,
    }
    zh_to_en = {
        "左对齐": "left",
        "居中": "center",
        "右对齐": "right",
        "两端对齐": "justify",
        "分散对齐": "distribute",
    }
    key = zh_to_en.get(align_str, align_str)
    return mapping.get(key)


def apply_native_style_safe(paragraph, rule: StyleRule) -> bool:
    """WPS Normal/Heading styles own typography; keep explicit inline effects.

    Avoid writing redundant run-level fonts/bold or font sizes that would mask
    edits to the genuine WPS built-in paragraph style later.
    """
    try:
        apply_paragraph_alignment(paragraph, rule.alignment)
        apply_paragraph_grid_policy(paragraph, rule.row_index)
        if rule.row_index < 5:
            set_widow_control(paragraph, False)
            apply_heading_run_spacing(paragraph)
        return True
    except Exception as exc:
        logger.warning("[引擎] 原生段落样式设置失败: %s", exc)
        return False


def apply_style_safe(paragraph, rule: StyleRule) -> bool:
    """安全应用样式；传入段落和规则，成功返回 True，降级失败返回 False。"""
    try:
        apply_style(paragraph, rule)
        return True
    except Exception as exc:
        logger.warning("[引擎] 字体 '%s' 应用失败: %s，回退宋体", rule.font, exc)
        try:
            fallback = copy.copy(rule)
            fallback.font = "宋体"
            fallback.font_size_pt = 12
            fallback.bold = False
            apply_style(paragraph, fallback)
        except Exception as fallback_exc:
            logger.error("[引擎] 完全降级失败: %s", fallback_exc)
        return False


def apply_effective_style(
    paragraph,
    effective: EffectiveStyle,
    *,
    style_writer=None,
    paragraph_writer=None,
    fallback_indent=None,
) -> bool:
    """Single composition entry for ordinary Official paragraph formatting.

    Keep legacy facade-injected writers as explicit callbacks. Specialized
    numbering, inline effects, copied run properties and section geometry stay
    in their respective rendering stages.
    """
    apply_paragraph_controls(paragraph)
    character_and_grid = style_writer if style_writer is not None else apply_style_safe
    write_paragraph = paragraph_writer if paragraph_writer is not None else apply_rule_paragraph_format
    is_ok = character_and_grid(paragraph, effective.rule)
    if not is_ok:
        fallback = fallback_indent if fallback_indent is not None else apply_hanging_indent_chars
        start = getattr(effective.rule, "first_line_indent", 2.0) or 2.0
        fallback(paragraph, start, start)
    write_paragraph(
        paragraph,
        effective.rule,
        effective.line_twips,
        spacing=effective.spacing,
        pin_zero_indent=effective.pin_zero_indent,
        note_indent=effective.note_indent,
    )
    return bool(is_ok)


def _get_or_add_indent(properties):
    """获取缩进节点；传入 pPr，返回已有或新建的 w:ind。"""
    indent = properties.find(qn("w:ind"))
    if indent is None:
        indent = OxmlElement("w:ind")
        properties.append(indent)
    return indent


def _clear_indent_attrs(indent) -> None:
    """清除缩进冲突属性；传入 w:ind 节点，返回 None。"""
    for attr in (
        qn("w:firstLine"),
        qn("w:firstLineChars"),
        qn("w:left"),
        qn("w:leftChars"),
        qn("w:hanging"),
        qn("w:hangingChars"),
    ):
        indent.attrib.pop(attr, None)


def _set_unique(properties, tag, element) -> None:
    """替换同名子节点；传入父节点、标签和新节点，返回 None。"""
    replace_first_append(properties, tag, element)
