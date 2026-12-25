"""Small text helpers used by the DOCX renderer.

本模块只包含渲染阶段的纯文本辅助：附件说明回行列计算和标题旧编号
清理。它不判断段落类型，也不执行编号规范化。
"""

from __future__ import annotations

import re
from typing import NamedTuple


_LEADING_NUM_RE = re.compile(
    r"^\s*(?:"
    r"[一二三四五六七八九十百千零〇]+[、\.．]+"
    r"|[（(][一二三四五六七八九十百千零〇0-9]+[）)]"
    r"|\d+(?:[、]+|[\.．]+(?!\d))"
    r")\s*"
)


class AttachmentIndent(NamedTuple):
    """Physical columns in the original character grid; no text is rewritten."""

    number_start: float
    first_start: float
    wrap_start: float


_ATTACHMENT_NUMBER = re.compile(
    r"^(?P<pad>[ \u3000\u00a0]*)(?P<label>附件[ \u3000\u00a0]*[:：][ \u3000\u00a0]*)?"
    r"(?P<marker>[0-9０-９]+[.．、][ \u3000\u00a0]*)(?=\S)"
)


def attachment_number_indent(
    text: str, *, first_item: bool, left: float, number_start: float | None = None,
    automatic: bool = False,
) -> AttachmentIndent | None:
    """Measure a literal attachment prefix, not the digit count or title length.

    Tabs depend on document tab stops and are deliberately not treated as spaces.
    """
    match = _ATTACHMENT_NUMBER.match(text)
    if not match or bool(match["label"]) != first_item:
        return None

    def width(value: str) -> float:
        return sum(0.5 if char.isascii() or char == "\u00a0" else 1.0 for char in value)

    label = width(match["label"] or "")
    if first_item or number_start is None:
        number_start = left + label
    pad = width(match["pad"])
    first_start = number_start - label - pad
    if first_start < 0:
        return None  # Keep the input's spaces rather than invent a negative left indent.
    # The WPS sample has the same two ruler marks on the label and on
    # a separate line whose retained padding already spans that label.
    # Independent unpadded items must start at the digit instead; a long
    # item then wraps beneath its own name, including multi-digit markers.
    wrap_start = (first_start + 2.5 if automatic and (first_item or pad == 3)
                  else number_start + width(match["marker"]))
    return AttachmentIndent(number_start, first_start, wrap_start)


def attachment_note_wrap_start_chars(text: str) -> int:
    """计算附件说明首项回行列；传入文本，返回字符列数。"""
    match = re.match(r"^\s*附件\s*[:：]\s*(\d+)[.．、]\s*", text or "")
    if not match:
        return 5
    return 2 + 3 + len(match.group(1)) + 2


def attachment_item_wrap_start_chars(text: str) -> int:
    """计算附件续项回行列；传入文本，返回字符列数。"""
    match = re.match(r"^\s*(\d+)[.．、]\s*", text or "")
    if not match:
        return 8
    return 5 + len(match.group(1)) + 2


def strip_heading_numbering(text: str) -> str:
    """删除标题段首旧编号；传入文本，返回去除编号后的文本。"""
    return _LEADING_NUM_RE.sub("", text, count=1).lstrip()
