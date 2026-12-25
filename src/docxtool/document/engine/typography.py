"""渲染阶段字体、数字和上标后处理。

本模块只处理输出段落的 run 字体、数字/拉丁字母字体拆分和上标格式。
它不识别段落类型，也不改变段落顺序。
"""

from __future__ import annotations

import copy
from bisect import bisect_left, bisect_right
from itertools import accumulate
import math
import re

from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Pt

from .western_graphemes import align_western_run_edges, western_spans


DIGIT_LATIN_RE = re.compile(r"([0-9]+|[a-zA-Z]+)")


def fit_mixed_runs_to_grid(paragraph, pitch_pt: float, baseline_pt: float) -> None:
    """Fit baseline-size East Asian runs to a narrower section grid cell.

    Called after Latin/digit splitting. WPS can round separate full-width runs
    up to extra grid units when their natural advance exceeds the grid pitch.
    Round the required negative delta down to twips, never expand text or
    force a deliberately different font size into the baseline-size cell.
    """
    spacing_twips = math.floor((pitch_pt - baseline_pt) * 20)
    if spacing_twips >= 0:
        return
    for run in paragraph.runs:
        properties = run._r.rPr
        size = run.font.size
        if (
            not run.text.strip()
            or DIGIT_LATIN_RE.search(run.text)
            or properties is None
            or size is None
            or size.pt != baseline_pt
            or run.font.superscript
            or run.font.subscript
        ):
            continue
        fonts = properties.rFonts
        snap = properties.find(qn("w:snapToGrid"))
        if (
            fonts is None
            or fonts.get(qn("w:hint")) != "eastAsia"
            or (snap is not None and snap.get(qn("w:val")) in {"0", "false", "off"})
            or properties.find(qn("w:w")) is not None
        ):
            continue
        # Preserve any explicitly tighter original character spacing.
        apply_run_character_spacing(run, spacing_twips, mode="tighten")


def _set_font_hint(run, value: str) -> None:
    rPr = run._element.get_or_add_rPr()
    rFonts = rPr.find(qn("w:rFonts"))
    if rFonts is None:
        rFonts = OxmlElement("w:rFonts")
        rPr.append(rFonts)
    rFonts.set(qn("w:hint"), value)


def set_run_fonts(run, cn_font="宋体", en_font="Times New Roman") -> None:
    """设置 run 的基础字体。

    传入 python-docx run、中文字体名和兼容保留的英文字体参数；返回 None。
    默认先让所有字符跟随当前中文/东亚样式，数字和英文字母由
    ``apply_digit_latin_font`` 在字符拆分后单独覆盖为西文字体。
    """
    run.font.name = en_font
    rPr = run._element.get_or_add_rPr()
    rFonts = rPr.find(qn("w:rFonts"))
    if rFonts is None:
        rFonts = OxmlElement("w:rFonts")
        rPr.append(rFonts)
    rFonts.set(qn("w:eastAsia"), cn_font)
    rFonts.set(qn("w:ascii"), cn_font)
    rFonts.set(qn("w:hAnsi"), cn_font)
    rFonts.set(qn("w:hint"), "eastAsia")


def apply_run_character_spacing(run, twips: int, *, mode: str = "replace") -> None:
    """Single writer for direct run w:spacing, preserving caller precedence.

    replace: replace an existing setting (date compression);
    tighten: choose the smaller value, never loosen source/grid spacing;
    append: preserve legacy heading spacing insertion behavior.
    """
    if mode not in {"replace", "tighten", "append"}:
        raise ValueError("Unknown run character-spacing mode")
    properties = run._element.get_or_add_rPr()
    existing = properties.findall(qn("w:spacing"))
    value = int(twips)
    if mode == "tighten":
        value = min([value] + [int(item.get(qn("w:val"))) for item in existing])
    if mode != "append":
        for item in existing:
            properties.remove(item)
    spacing = OxmlElement("w:spacing")
    spacing.set(qn("w:val"), str(value))
    properties.append(spacing)


def apply_font_size(run, size_pt: float) -> None:
    """Sole direct run font-size writer (points)."""
    run.font.size = Pt(size_pt)


def apply_font_weight(run, bold: bool | None, *, clear: bool = False) -> None:
    """Sole direct bold writer; None preserves unless explicitly cleared."""
    if bold is not None or clear:
        run.font.bold = bold


def apply_font_slant(run, italic: bool | None, *, clear: bool = False) -> None:
    """Sole direct italic writer; None preserves unless explicitly cleared."""
    if italic is not None or clear:
        run.font.italic = italic


def apply_run_style(
    run,
    *,
    cn_font: str | None = None,
    en_font: str = "Times New Roman",
    size_pt: float | None = None,
    bold: bool | None = None,
    italic: bool | None = None,
    clear_bold: bool = False,
    clear_italic: bool = False,
    font_writer=None,
) -> None:
    """Write only selected run properties; preserve unspecified source style."""
    if cn_font is not None:
        writer = font_writer if font_writer is not None else set_run_fonts
        writer(run, cn_font=cn_font, en_font=en_font)
    if size_pt is not None:
        apply_font_size(run, size_pt)
    apply_font_weight(run, bold, clear=clear_bold)
    apply_font_slant(run, italic, clear=clear_italic)


def _set_non_digit_latin_font(element, text, inherit_from=None) -> None:
    """让非数字/字母片段使用已有的东亚字体。"""
    rPr = element.find(qn("w:rPr"))
    fonts = rPr.find(qn("w:rFonts")) if rPr is not None else None
    east_asia = fonts.get(qn("w:eastAsia")) if fonts is not None else None
    if not east_asia and inherit_from is not None and re.search(r"[!-\/:-@\[-`{-~]", text):
        inherited = inherit_from.style.element.xpath("./w:rPr/w:rFonts/@w:eastAsia")
        if len(inherited) == 1 and inherited[0]:
            east_asia = inherited[0]
            fonts = element.get_or_add_rPr().get_or_add_rFonts()
    if not east_asia:
        return
    fonts.set(qn("w:ascii"), east_asia)
    fonts.set(qn("w:hAnsi"), east_asia)
    fonts.set(qn("w:hint"), "eastAsia")


def _rule_font(rule, default: str) -> str:
    value = getattr(rule, "font", None) if rule is not None else None
    return str(value or default)


def _rule_size(rule, default: float | None = None) -> float | None:
    if rule is None:
        return default
    if not bool(getattr(rule, "font_size_explicit", True)):
        return None
    try:
        return float(getattr(rule, "font_size_pt"))
    except (TypeError, ValueError, AttributeError):
        return default


def _set_western_font_xml(rPr, font_name: str, size_pt: float | None = None) -> None:
    fonts = rPr.find(qn("w:rFonts"))
    if fonts is None:
        fonts = OxmlElement("w:rFonts")
        rPr.append(fonts)
    fonts.set(qn("w:ascii"), font_name)
    fonts.set(qn("w:hAnsi"), font_name)
    fonts.set(qn("w:hint"), "default")
    if size_pt is not None:
        half_points = str(int(round(size_pt * 2)))
        for tag in ("w:sz", "w:szCs"):
            node = rPr.find(qn(tag))
            if node is None:
                node = OxmlElement(tag)
                rPr.append(node)
            node.set(qn("w:val"), half_points)


def _apply_superscript_rule(run, rule=None) -> None:
    run.font.superscript = True
    run.font.name = _rule_font(rule, "Times New Roman")
    size_pt = _rule_size(rule, 16.0)
    if size_pt is not None:
        apply_font_size(run, size_pt)
    _set_font_hint(run, "default")


def _align_reference_markers(runs, pattern):
    """Move only split reference markers to the run containing their opening bracket."""
    if len(runs) < 2:
        return
    parts = [run.text for run in runs]
    text = "".join(parts)
    ends = list(accumulate(map(len, parts)))
    for match in pattern.finditer(text):
        first, last = bisect_right(ends, match.start()), bisect_left(ends, match.end())
        ends[first:last] = [match.end()] * (last - first)
    start = 0
    for run, original, end in zip(runs, parts, ends):
        if original != text[start:end]:
            run.text = text[start:end]
        start = end


def apply_superscript_split(paragraph, rule=None, *, preserve_text=False) -> None:
    """拆分段落中形如 [n] 或 〔n〕 的上标标记。

    传入 python-docx 段落；返回 None。匹配到 1-2 位数字引用时，
    拆出独立 run 并设置上标；原位排版保留原括号，其他导出沿用 [n]。
    """
    superscript_pattern = re.compile(r"(\[\d{1,2}\]|〔\d{1,2}〕)")
    if not superscript_pattern.search(paragraph.text):
        return
    _isolate_break_text(paragraph)
    plain, group = [], []
    allowed = {qn("w:t"), qn("w:rPr")}
    for run in paragraph.runs:
        if group and group[-1]._r.getnext() is not run._r:
            _align_reference_markers(group, superscript_pattern)
            group = []
        if any(node.tag not in allowed for node in run._r):
            _align_reference_markers(group, superscript_pattern)
            group = []
            continue
        group.append(run)
        plain.append(run)
    _align_reference_markers(group, superscript_pattern)
    to_remove = []
    for run in plain:
        text = run.text
        parts = superscript_pattern.split(text)
        if len(parts) == 1:
            continue

        parent = run._element.getparent()
        insert_before = run._element

        for part in parts:
            if not part:
                continue
            new_run = paragraph.add_run(part)
            source_rpr = run._element.find(qn("w:rPr"))
            if source_rpr is not None:
                destination_rpr = new_run._element.find(qn("w:rPr"))
                if destination_rpr is not None:
                    new_run._element.remove(destination_rpr)
                new_run._element.insert(0, copy.deepcopy(source_rpr))
            if superscript_pattern.match(part):
                if not preserve_text:
                    number = re.search(r"\d+", part).group()
                    new_run.text = f"[{number}]"
                _apply_superscript_rule(new_run, rule)
            else:
                new_run.font.name = run.font.name
                new_run.font.size = run.font.size
                new_run.font.bold = run.font.bold
            parent.insert(parent.index(insert_before), new_run._element)
        to_remove.append(run._element)

    for elem in to_remove:
        elem.getparent().remove(elem)


def _isolate_break_text(paragraph):
    """Detach text for font selection, keeping the actual break elements in order."""
    text, props, br, cr = (qn("w:" + tag) for tag in ("t", "rPr", "br", "cr"))
    for run in paragraph.runs:
        element = run._r
        if not (element.find(br) is not None or element.find(cr) is not None):
            continue
        if (element.find(text) is None or run.font.superscript or run.font.subscript
                or any(node.tag not in (text, props, br, cr) for node in element)):
            continue
        children = [child for child in element if child.tag != props]
        for child in children:
            part = OxmlElement("w:r")
            part.attrib.update(element.attrib)
            if element.rPr is not None:
                part.append(copy.deepcopy(element.rPr))
            part.append(child)
            element.addprevious(part)
        element.getparent().remove(element)


def apply_digit_latin_font(paragraph, digit_rule=None, letter_rule=None, *, inherit_symbols=False,
                           isolate_break_text=False) -> None:
    """按数字/字母 StyleRule 拆分西文字符；未指定字号时保留原 run 字号。

    导出收尾可先分离普通文字和换行节点，控制符及复杂结构不参与字体拆分。
    """
    if isolate_break_text and (paragraph._p.find(".//" + qn("w:br")) is not None
                               or paragraph._p.find(".//" + qn("w:cr")) is not None):
        _isolate_break_text(paragraph)
    all_runs = list(paragraph.runs)
    text_tags = {qn("w:rPr"), qn("w:t")}
    group = []
    for run in all_runs:
        if all(node.tag in text_tags for node in run._element):
            group.append(run)
        else:
            align_western_run_edges(group)
            group = []
    align_western_run_edges(group)
    for run in all_runs:
        text = run.text
        if not text:
            continue
        if run._element.find(qn("w:br")) is not None:
            continue
        if run.font.superscript or run.font.subscript:
            continue

        if not DIGIT_LATIN_RE.search(text):
            _set_non_digit_latin_font(
                run._element, text,
                paragraph if inherit_symbols and all(node.tag in text_tags for node in run._element) else None,
            )
            continue

        rPr_xml = run._element.find(qn("w:rPr"))
        rPr_clone = copy.deepcopy(rPr_xml) if rPr_xml is not None else None

        # Never reconstruct non-text children from Run.text.
        if any(node.tag not in text_tags for node in run._element):
            continue
        insert_after = run._element
        for part, row in western_spans(text):
            new_r = OxmlElement("w:r")
            if rPr_clone is not None:
                new_r.append(copy.deepcopy(rPr_clone))
            text_node = OxmlElement("w:t")
            text_node.set(qn("xml:space"), "preserve")
            text_node.text = part
            new_r.append(text_node)
            if row is not None:
                nrPr = new_r.find(qn("w:rPr"))
                if nrPr is None:
                    nrPr = OxmlElement("w:rPr")
                    new_r.insert(0, nrPr)
                active_rule = digit_rule if row == 6 else letter_rule
                _set_western_font_xml(
                    nrPr,
                    _rule_font(active_rule, "Times New Roman"),
                    _rule_size(active_rule),
                )
            else:
                _set_non_digit_latin_font(new_r, part, paragraph if inherit_symbols else None)
            insert_after.addnext(new_r)
            insert_after = new_r

        run._element.getparent().remove(run._element)


def predict_universal_superscript_text(paragraph) -> str:
    """Return paragraph text after the deterministic universal-superscript rewrite."""
    parts: list[str] = []
    for run in paragraph.runs:
        text = run.text
        if run.font.superscript:
            stripped = text.strip()
            if re.match(r"^\d+$", stripped):
                text = f"[{stripped}]"
        parts.append(text)
    return "".join(parts)


def apply_universal_superscript(paragraph, rule=None) -> None:
    """统一已有上标 run；字体与字号优先使用正文上标 StyleRule。"""
    for run in paragraph.runs:
        if run.font.superscript:
            _apply_superscript_rule(run, rule)
            text = run.text.strip()
            if re.match(r"^\d+$", text):
                run.text = f"[{text}]"
