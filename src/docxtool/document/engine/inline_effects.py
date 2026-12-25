"""Inline text effects used by the DOCX renderer.

本模块只负责渲染阶段的段内 run 效果：特殊加粗、冒号标签加粗、
责任单位行、名词解释和行内标题正文粗细分离。它只
处理已创建的输出段落，不决定段落类型，也不拆分逻辑段落。
"""

from __future__ import annotations

import re

from docx.oxml.ns import qn

from docxtool.document.engine.inline import copy_run_style, segment_writer
from docxtool.document.engine.paragraph_format import (
    apply_first_line_indent_chars,
    apply_left_indent_chars,
    apply_paragraph_alignment,
    set_para_spacing,
)
from docxtool.document.engine.typography import (
    apply_font_size,
    apply_font_weight,
    apply_run_style,
    set_run_fonts,
)
from docxtool.document.configuration.models import NB_FIXED, NB_SUFFIXES
from docxtool.document.text.special_bold import iter_special_bold_leads


INLINE_HEADING_BODY_MIN_CHARS = 5
_RESPONSIBILITY_LABEL_RE = re.compile(r"责\s*任\s*单\s*位\s*[:：]")


def apply_special_bold(paragraph, text: str) -> None:
    """只对合法段首/标点后的引导句加粗；词语内部命中不改正文。"""
    if not paragraph.runs:
        return
    leads = list(iter_special_bold_leads(text))
    if not leads:
        # A stale metadata flag must not leave the entire paragraph bold.
        for run in paragraph.runs:
            apply_font_weight(run, False)
        return

    ranges = _special_bold_ranges(text, leads)
    for run, start, end in _runs_at_boundaries(paragraph, {point for span in ranges for point in span}):
        apply_font_weight(run, any(a <= start and end <= b for a, b in ranges))


def _special_bold_ranges(text: str, leads: list[re.Match[str]]) -> list[tuple[int, int]]:
    """Share lead-sentence limits between ordinary and mixed body rendering."""
    ranges = []
    for index, lead in enumerate(leads):
        next_start = leads[index + 1].start() if index + 1 < len(leads) else len(text)
        part = text[lead.start():next_start]
        if NB_FIXED and any(part.startswith(fixed_text) for fixed_text in NB_FIXED):
            boundary = _first_colon(part)
        else:
            boundary = part.find("。")
        end = lead.start() + boundary + 1 if boundary >= 0 else next_start
        ranges.append((lead.start(), end))
    return ranges


def apply_fixed_bold(paragraph, part: str) -> None:
    """固定词组加粗；传入段落和片段，冒号前加粗，返回 None。"""
    colon = _first_colon(part)
    if colon >= 0:
        bold_run = paragraph.add_run(part[:colon + 1])
        apply_font_weight(bold_run, True)
        if part[colon + 1:]:
            normal_run = paragraph.add_run(part[colon + 1:])
            apply_font_weight(normal_run, False)
    else:
        run = paragraph.add_run(part)
        apply_font_weight(run, True)


def apply_numbered_bold(paragraph, part: str) -> None:
    """序数引导句加粗；传入段落和片段，句号前加粗，返回 None。"""
    suffixes = "|".join(NB_SUFFIXES)
    lead_pattern = rf"[一二三四五六七八九十]+(?:{suffixes})"
    match = re.match(f"({lead_pattern}.*?。)(.*)", part)
    if match:
        bold_run = paragraph.add_run(match.group(1))
        apply_font_weight(bold_run, True)
        if match.group(2):
            normal_run = paragraph.add_run(match.group(2))
            apply_font_weight(normal_run, False)
    else:
        run = paragraph.add_run(part)
        apply_font_weight(run, True)


def apply_colon_bold(
    paragraph,
    text: str,
    matched: tuple[int, int] | list[int] | None,
) -> None:
    """冒号标签加粗；传入段落和文本，短标签冒号前加粗，返回 None。"""
    if not paragraph.runs:
        return
    if matched is not None:
        start, position = matched
        write = _segment_writer(paragraph)
        if start:
            write(text[:start], bold=False)
        write(text[start:position + 1], bold=True)
        write(text[position + 1:], bold=False)


def normalize_responsibility_lines(text: str) -> list[str]:
    """归一责任单位行；传入文本，返回拆分后的行列表。"""
    normalized = _RESPONSIBILITY_LABEL_RE.sub("责任单位：", text or "")
    normalized = normalized.replace("\r\n", "\n").replace("\r", "\n")
    lines: list[str] = []
    for raw_line in normalized.split("\n"):
        line = raw_line.strip().strip("“”\"'")
        if not line:
            continue
        parts = [part.strip() for part in re.split(r"(?=责任单位：)", line) if part.strip()]
        lines.extend(parts or [line])
    return lines


def set_zero_first_line_indent(paragraph) -> None:
    """清零首行缩进；复用段落属性 writer，保留其他缩进维度。"""
    apply_first_line_indent_chars(paragraph, 0)


def force_responsibility_paragraph_format(paragraph) -> None:
    """设置责任单位段基础格式；传入段落，左对齐且清零首行缩进，返回 None。"""
    apply_paragraph_alignment(paragraph, "left")
    set_zero_first_line_indent(paragraph)


def apply_key_value_line_format(paragraph) -> None:
    """Apply the historical A:B layout through the canonical property writers."""
    apply_paragraph_alignment(paragraph, "left")
    has_manual_break = paragraph._element.find(".//" + qn("w:br")) is not None
    apply_left_indent_chars(paragraph, 2 if has_manual_break else 0)
    apply_first_line_indent_chars(paragraph, 0 if has_manual_break else 2)
    set_para_spacing(paragraph, before_lines=0, after_lines=0, line_twips=560)
    for run in paragraph.runs:
        apply_font_size(run, 16)


def apply_responsibility_line(paragraph, text: str, lines: list[str]) -> None:
    """渲染责任单位行；传入段落和文本，按行加粗标签，返回 None。"""
    if not paragraph.runs:
        paragraph.add_run("")

    if not lines:
        return

    base_run = paragraph.runs[0]
    for run in paragraph.runs:
        run.text = ""
    used_base = False

    def write(text_part: str, *, bold: bool | None = None):
        """写入责任单位片段；传入文本和粗体设置，返回 run 或 None。"""
        nonlocal used_base
        if not text_part:
            return None
        run = base_run if not used_base else paragraph.add_run("")
        if used_base:
            copy_run_style(base_run, run)
        used_base = True
        run.text = text_part
        apply_font_weight(run, bold)
        return run

    def add_break() -> None:
        """写入手动换行；不传入参数，返回 None。"""
        nonlocal used_base
        run = base_run if not used_base else paragraph.add_run("")
        if used_base:
            copy_run_style(base_run, run)
        used_base = True
        run.add_break()

    for index, line in enumerate(lines):
        if index:
            add_break()
        if line.startswith("责任单位："):
            write("责任单位：", bold=True)
            write(line[len("责任单位："):], bold=False)
        else:
            write(line, bold=False)

    force_responsibility_paragraph_format(paragraph)


def apply_glossary_item(paragraph, text: str, rule, *, style_profile="docxtool") -> None:
    """渲染名词解释条目；传入段落、文本和规则，返回 None。"""
    if not paragraph.runs:
        return
    colon_position = _first_colon(text)
    if colon_position <= 0:
        return
    keyword = text[:colon_position + 1]
    body = text[colon_position + 1:]
    # ``Document.add_paragraph(text)`` creates one run for the whole line.
    # Reuse that run for the glossary label and clear any additional direct
    # runs before appending the body, so existing text is not duplicated.
    keyword_run = paragraph.runs[0]
    for run in paragraph.runs:
        run.text = ""
    keyword_run.text = keyword

    # The term has its own optional typeface; both runs share the row's
    # size and weight. Neither renderer gets a private font override.
    apply_run_style(keyword_run, cn_font=rule.glossary_label_font, size_pt=rule.font_size_pt, bold=rule.bold)
    if body:
        apply_run_style(paragraph.add_run(body), cn_font=rule.font, size_pt=rule.font_size_pt, bold=rule.bold)


def apply_inline_lead_bold(paragraph, text: str, rule, lead_rule=None, *, numbered=False) -> None:
    """恢复正文首句强调；首句可复用另一规则的字符样式。"""
    if not paragraph.runs:
        return
    period = text.find("。")
    if period <= 0 or period >= len(text) - 1:
        return
    ranges = [(0, period + 1)]
    if numbered:
        ranges.extend(_special_bold_ranges(text, list(iter_special_bold_leads(text))))
    _apply_mixed_run_format(paragraph, period + 1, lead_rule or rule, rule, ranges)


def enforce_inline_heading2_format(paragraph, heading_bold: bool, body_bold: bool) -> None:
    """修正行内二级标题粗细；传入段落和标题/正文粗体值，返回 None。"""
    full_text = paragraph.text
    period_pos = full_text.find("。")
    if period_pos < 0 or len(full_text[period_pos + 1:].strip()) < INLINE_HEADING_BODY_MIN_CHARS:
        return
    inline_body_start = period_pos + 1

    cursor = 0
    for run in list(paragraph.runs):
        text = run.text or ""
        if not text:
            continue
        start = cursor
        end = cursor + len(text)
        cursor = end

        if end <= inline_body_start:
            apply_font_weight(run, heading_bold, clear=heading_bold is None)
            continue
        if start >= inline_body_start:
            apply_font_weight(run, body_bold, clear=body_bold is None)
            continue

        heading_text = text[:inline_body_start - start]
        body_text = text[inline_body_start - start:]
        run.text = heading_text
        apply_font_weight(run, heading_bold, clear=heading_bold is None)
        body_run = paragraph.add_run(body_text)
        copy_run_style(run, body_run)
        apply_font_weight(body_run, body_bold, clear=body_bold is None)
        run._element.addnext(body_run._element)


def apply_numbered_heading2_colon_format(
    paragraph,
    split_at: int | None,
    heading_rule,
    body_rule,
    *,
    numbered_bold_enabled: bool = False,
) -> None:
    """Format a numbered heading-2 label and its same-paragraph body."""
    if split_at is None or split_at <= 0:
        return
    _apply_heading2_inline_body_format(
        paragraph,
        split_at,
        heading_rule,
        body_rule,
        numbered_bold_enabled=numbered_bold_enabled,
    )


def apply_numbered_heading2_period_format(
    paragraph,
    split_at: int | None,
    heading_rule,
    body_rule,
    *,
    numbered_bold_enabled: bool = False,
) -> None:
    """Format one physical heading-2 paragraph across its sentence boundary."""
    if split_at is None or split_at <= 0:
        return
    _apply_heading2_inline_body_format(
        paragraph,
        split_at,
        heading_rule,
        body_rule,
        numbered_bold_enabled=numbered_bold_enabled,
    )


def _apply_heading2_inline_body_format(
    paragraph,
    split_at: int,
    heading_rule,
    body_rule,
    *,
    numbered_bold_enabled: bool = False,
) -> None:
    """Apply heading/body rules in place without changing the paragraph boundary."""
    text = paragraph.text
    leads = [lead for lead in iter_special_bold_leads(text) if lead.start() >= split_at]
    bold_ranges = _special_bold_ranges(text, leads) if numbered_bold_enabled else []
    _apply_mixed_run_format(paragraph, split_at, heading_rule, body_rule, bold_ranges)


def _runs_at_boundaries(paragraph, points):
    """Keep existing breaks, including page breaks that occupy no visible text."""
    boundaries = sorted(points, reverse=True)
    cursor = 0
    for run in list(paragraph.runs):
        run_text = run.text or ""
        if not run_text:
            continue
        start = cursor
        end = start + len(run_text)
        cursor = end
        for boundary in boundaries:
            if start < boundary < end:
                _split_text_run(run, boundary - start)

    cursor = 0
    for run in paragraph.runs:
        run_text = run.text or ""
        if not run_text:
            continue
        end = cursor + len(run_text)
        if run._r.find(qn("w:t")) is not None:
            yield run, cursor, end
        cursor = end


def _apply_mixed_run_format(paragraph, split_at, heading_rule, body_rule, bold_ranges):
    points = {split_at, *(point for span in bold_ranges for point in span)}
    for run, cursor, end in _runs_at_boundaries(paragraph, points):
        rule = heading_rule if end <= split_at else body_rule
        apply_run_style(
            run, cn_font=rule.font, size_pt=rule.font_size_pt,
            bold=rule.bold, clear_bold=rule.bold is None,
        )
        if any(start <= cursor and end <= stop for start, stop in bold_ranges):
            apply_font_weight(run, True)


def restore_source_scripts(paragraph, source, features) -> int:
    """Project real Word super/subscripts, never infer them from repeated text."""
    from docxtool.document.errors import ExportError

    raw = source.text
    start = features.source_start_utf16
    stop = features.source_end_utf16
    if start is None or stop is None:
        raise ExportError("原文上下标缺少可靠位置，已停止导出")
    encoded = raw.encode("utf-16-le")
    first = len(encoded[:2 * start].decode("utf-16-le"))
    fragment = encoded[2 * start:2 * stop].decode("utf-16-le")
    if fragment != paragraph.text:
        raise ExportError("上下标所在段落的文字已变化，无法保证上下标位置")
    cursor = -first
    spans = []
    for run in source.runs:
        end = cursor + len(run.text)
        if end > 0 and cursor < len(fragment) and (run.font.superscript or run.font.subscript):
            spans.append((max(cursor, 0), min(end, len(fragment)), bool(run.font.superscript)))
        cursor = end
    if not spans:
        return 0

    boundaries = sorted({value for a, b, _ in spans for value in (a, b)}, reverse=True)
    cursor = 0
    for run in paragraph.runs:
        end = cursor + len(run.text)
        inner = []
        while boundaries and boundaries[-1] < end:
            boundary = boundaries.pop()
            if boundary > cursor:
                inner.append(boundary - cursor)
        for offset in reversed(inner):
            _split_text_run(run, offset)
        cursor = end
    cursor = index = 0
    for run in paragraph.runs:
        end = cursor + len(run.text)
        while index < len(spans) and spans[index][1] <= cursor:
            index += 1
        if index < len(spans) and spans[index][0] <= cursor < end <= spans[index][1]:
            if spans[index][2]:
                run.font.superscript = True
            else:
                run.font.subscript = True
        cursor = end
    return len(spans)


def _split_text_run(run, offset: int) -> None:
    """Split one text run while moving, rather than copying, trailing XML."""
    if offset <= 0 or offset >= len(run.text or ""):
        return
    text_tags = {
        qn("w:t"),
        qn("w:tab"),
        qn("w:br"),
        qn("w:cr"),
        qn("w:noBreakHyphen"),
        qn("w:ptab"),
    }
    consumed = 0
    children = list(run._element)
    for child_index, child in enumerate(children):
        if child.tag == qn("w:rPr"):
            continue
        value = str(child) if child.tag in text_tags else ""
        child_end = consumed + len(value)
        if offset == consumed:
            move_from = child_index
        elif offset == child_end:
            consumed = child_end
            continue
        elif consumed < offset < child_end and child.tag == qn("w:t"):
            local_offset = offset - consumed
            trailing_text = value[local_offset:]
            child.text = value[:local_offset]
            move_from = child_index + 1
        elif consumed < offset < child_end:
            raise ValueError("WPS_INLINE_HEADING2_COLON_RUN_SPLIT_FAILED")
        else:
            consumed = child_end
            continue

        new_run = run._parent.add_run("")
        copy_run_style(run, new_run)
        if consumed < offset < child_end:
            new_run.add_text(trailing_text)
        for trailing in children[move_from:]:
            new_run._element.append(trailing)
        run._element.addnext(new_run._element)
        return
    raise ValueError("WPS_INLINE_HEADING2_COLON_RUN_SPLIT_FAILED")


def handle_heading_period(text: str) -> str:
    """处理标题末尾句号；传入标题文本，返回保留或去句号后的文本。"""
    period_pos = text.find("。")
    if period_pos < 0:
        return text
    after_period = text[period_pos + 1:].strip()
    if len(after_period) >= INLINE_HEADING_BODY_MIN_CHARS:
        return text
    return text[:period_pos] + text[period_pos + 1:]


def _segment_writer(paragraph):
    """创建片段写入器；传入段落，返回 write 函数。"""
    return segment_writer(paragraph, set_run_fonts=set_run_fonts)


def _first_colon(text: str) -> int:
    """查找中英文冒号；传入文本，返回位置或 -1。"""
    positions = [position for position in (text.find("："), text.find(":")) if position >= 0]
    return min(positions) if positions else -1
