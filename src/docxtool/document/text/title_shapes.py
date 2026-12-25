"""Canonical title and document-type shapes used by recognition."""

from __future__ import annotations

import re


# These are complete document/material names.  A match is only title evidence;
# callers still combine it with position, visual and body-boundary evidence.
FORMAL_DOCUMENT_TYPES = (
    "决议",
    "决定",
    "命令",
    "公报",
    "公告",
    "通告",
    "意见",
    "通知",
    "通报",
    "报告",
    "请示",
    "批复",
    "议案",
    "函",
    "纪要",
    "令",
    "条例",
    "规定",
    "办法",
    "细则",
    "工作报告",
    "工作回顾",
)

MATERIAL_TITLE_TYPES = (
    "心得体会",
    "学习心得",
    "学习体会",
    "培训心得",
    "学习感悟",
    "发言提纲",
    "专题发言提纲",
    "交流发言",
    "研讨发言",
    "发言稿",
    "发言材料",
    "讲话稿",
    "主持词",
    "致辞",
    "汇报材料",
    "工作汇报",
    "调研报告",
    "述职报告",
    "对照检查材料",
    "工作总结",
    "工作计划",
    "实施方案",
    "工作方案",
    "经验材料",
    "研讨材料",
    "工作建议",
    "建议书",
    "实施意见",
    "指导意见",
    "工作意见",
    "征求意见稿",
    "工作预案",
    "应急预案",
    "行动方案",
    "会议方案",
    "工作安排",
    "工作指引",
    "管理制度",
    "工作清单",
    "情况说明",
    "可行性研究报告",
)

GENERIC_TITLE_SUFFIXES = frozenset({
    "材料",
    "报告",
    "提纲",
    "体会",
    "汇报",
    "方案",
    "总结",
    "计划",
    "规划",
    "要点",
    "讲话",
    "发言",
    "心得",
    "感悟",
    "文件",
    "建议",
    "建议书",
    "意见稿",
    "意见",
    "预案",
    "安排",
    "指引",
    "措施",
    "制度",
    "清单",
})

SPEECH_TITLE_MARKERS = ("发言", "讲话", "致辞", "主持词")

# A generic suffix becomes medium evidence only when its prefix itself looks
# like a known title compound.  This keeps ordinary phrases such as
# ``普通材料`` weak while retaining ``年度专题材料`` and ``工作报告``.
_COMPOUND_TITLE_PREFIXES = (
    "学习",
    "培训",
    "专题",
    "发言",
    "交流",
    "研讨",
    "汇报",
    "工作",
    "调研",
    "述职",
    "对照检查",
    "实施",
    "整改",
    "经验",
    "事项",
    "管理",
    "规范",
    "基层",
    "改革",
    "治理",
    "优化",
    "建设",
)

_PARENTHESIZED_SUFFIX_RE = re.compile(r"[（(][^（）()]{1,20}[）)]$")
# Generic material suffixes are *evidence* and never unconditionally
# promote a paragraph. A complete explanatory sentence is not a title.
_TITLE_SENTENCE_MARK_RE = re.compile(r"[，,。！？!?；;：:]")
_TITLE_HARD_SENTENCE_MARK_RE = re.compile(r"[。！？!?；;：:]")
_TITLE_NARRATIVE_RE = re.compile(
    r"^(?:我们|现将|现就|大家|按照|根据|已经|目前|同时|因此|以下|下面)"
    r"|(?:提出|形成|提供|收集|汇总|谈谈|说明)(?:以下|若干|几点|相关|具体|的)*"
    r"(?:意见|建议|方案|文件)$"
)
_ABOUT_DOCUMENT_RE = re.compile(r"^关于.{2,60}(?:的|之)(?:文件|建议|意见|方案|预案|措施|安排|指引)$")


def _compact(text: str) -> str:
    return re.sub(r"\s+", "", text or "")


def _without_trailing_annotation(text: str) -> str:
    value = _compact(text)
    return _PARENTHESIZED_SUFFIX_RE.sub("", value)


def title_shape_match(text: str) -> tuple[float, str | None, str | None]:
    """Return ``(score, tier, matched_type)`` for title-shape evidence.

    ``strong`` means a complete known document/material type, ``medium`` a
    known compound ending in a generic suffix, and ``weak`` a generic suffix
    without enough semantic support.  This function never makes a paragraph
    type decision.
    """
    value = _without_trailing_annotation(text)
    if not value or _TITLE_NARRATIVE_RE.search(value):
        return 0.0, None, None
    if _TITLE_SENTENCE_MARK_RE.search(value):
        # A complete document heading may contain internal Chinese/ASCII commas,
        # e.g. “关于……，进一步……的建议”. Keep full stops, colons and
        # semicolons as sentence evidence; never relax arbitrary prose.
        if not (_ABOUT_DOCUMENT_RE.fullmatch(value)
                and not _TITLE_HARD_SENTENCE_MARK_RE.search(value)):
            return 0.0, None, None

    for document_type in sorted(
        (*FORMAL_DOCUMENT_TYPES, *MATERIAL_TITLE_TYPES),
        key=len,
        reverse=True,
    ):
        if value.endswith(document_type):
            return 0.86, "strong", document_type

    for suffix in sorted(GENERIC_TITLE_SUFFIXES, key=len, reverse=True):
        if not value.endswith(suffix):
            continue
        prefix = value[: -len(suffix)]
        # An explicit "关于...的X" document structure supports medium
        # strength even when its concrete subject has no dictionary keyword.
        # Arbitrary "XX文件/XX建议" stays weak without more evidence.
        if (_ABOUT_DOCUMENT_RE.fullmatch(value)
                or any(marker in prefix for marker in _COMPOUND_TITLE_PREFIXES)):
            return 0.58, "medium", suffix
        return 0.30, "weak", suffix
    return 0.0, None, None


def title_shape_score(text: str) -> float:
    """Return only the bounded soft title-shape score."""
    return title_shape_match(text)[0]


def has_title_shape(text: str, *, minimum: float = 0.5) -> bool:
    """Return whether text carries at least medium title-shape evidence."""
    return title_shape_score(text) >= minimum


def contains_document_type_keyword(text: str) -> bool:
    """Return whether text contains a canonical document/material type."""
    value = _compact(text)
    if not value:
        return False
    return any(
        (document_type in value if len(document_type) > 1 else value.endswith(document_type))
        for document_type in (*FORMAL_DOCUMENT_TYPES, *MATERIAL_TITLE_TYPES)
    )


def contains_speech_title_marker(text: str) -> bool:
    """Return whether a title carries a canonical speech/material marker."""
    value = _compact(text)
    return bool(value and any(marker in value for marker in SPEECH_TITLE_MARKERS))


REPORT_DOCUMENT_TITLE_MARKERS = ("工作报告", "工作回顾")
