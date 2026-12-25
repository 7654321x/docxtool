"""Shared structural shapes for document-front metadata."""

from __future__ import annotations

import re


_HEADER_DATE_VALUE = (
    r"(?:(?:19|20)\d{2}|[零〇○一二两三四五六七八九]{4})年"
    r"(?:[0-9一二两三四五六七八九十〇○×X]{1,3})月"
    r"(?:[0-9一二两三四五六七八九十〇○×X]{1,3})(?:日|号)"
)
_PARENTHESIZED_HEADER_DATE_RE = re.compile(
    rf"^[（(]{_HEADER_DATE_VALUE}[）)]$"
)
_MEETING_TITLE_DESCRIPTOR_RE = re.compile(
    r"^在[\u4e00-\u9fffA-Za-z0-9（）()、，,.·\-]{3,70}"
    r"(?:会议|大会|全会|座谈会|论坛|仪式|活动)(?:上|期间|时)$"
)
# Standalone "在…会上" describes a meeting occasion, not necessarily a
# geographic place. Only the *whole* short line is valid; never match the
# opening fragment of "在…会上作报告" or "在…会上提出要求".
_MEETING_OCCASION_LINE_RE = re.compile(
    r"^在[一-鿿A-Za-z0-9×Xx（）()·-]{2,70}"
    r"(?:会议|大会|人代会|党代会|全会|座谈会|常委会|联席会|论坛|仪式|活动|会)上$"
)
_HEADER_SENTENCE_TERMINATORS = frozenset("。！？；;：:")
_ORGANIZATION_LABEL_SUFFIX_RE = re.compile(
    r"(?:学院|学校|大学|公司|集团|委员会|政府|办公室|中心|协会|学会|医院|"
    r"研究院|研究所|园区|社区|街道|机关|党委|党组|党支部|团委|工会|商会|"
    r"局|厅|处|科|院|所|乡|镇)$"
)
_RECIPIENT_AUDIENCE_RE = re.compile(
    r"^(?:各|有关|相关|全体)[\u4e00-\u9fff、，,（）()\s]{0,24}"
    r"(?:单位|部门|企业|村|社区|服务站)[）)]?$"
)
_RECIPIENT_LABEL_RE = re.compile(r"^[\u4e00-\u9fffA-Za-z0-9、，,（）()\s]{2,40}$")
_MEETING_AGENDA_MATERIAL_RE = re.compile(
    r"^(?:(?:[〔\[（(](?:19|20)\d{2}年?[〕\]）)])|(?:19|20)\d{2}年)?"
    r"第[0-9一二三四五六七八九十百]+次"
    r"[\u4e00-\u9fff]{2,32}(?:议题材料|会议材料)$"
)
_MEETING_RECIPIENT_RE = re.compile(
    r"^(?:[\u4e00-\u9fff]{1,16}务会|"
    r"[\u4e00-\u9fff]{0,16}(?:党组会|党委会|常委会|办公会|理事会|董事会|委员会|联席会))$"
)


def _compact(text: str) -> str:
    return re.sub(r"\s+", "", text or "")


def is_organization_label(text: str) -> bool:
    """Return whether text has a conservative organization suffix."""
    value = _compact(text)
    return bool(value and _ORGANIZATION_LABEL_SUFFIX_RE.search(value))


def is_meeting_agenda_material_marker(text: str) -> bool:
    """Recognize a complete meeting agenda-material label, not its subject title."""
    return bool(_MEETING_AGENDA_MATERIAL_RE.fullmatch(_compact(text)))


def is_recipient_colon_line(text: str) -> bool:
    """Return whether a colon-terminated line has a real recipient shape."""
    raw = str(text or "").strip()
    if not raw.endswith(("：", ":")):
        return False
    label_raw = raw[:-1].strip()
    label = _compact(label_raw)
    return bool(
        2 <= len(label) <= 40
        and _RECIPIENT_LABEL_RE.fullmatch(label_raw)
        and (
            is_organization_label(label)
            or _RECIPIENT_AUDIENCE_RE.fullmatch(label)
            or _MEETING_RECIPIENT_RE.fullmatch(label)
        )
    )


def is_parenthesized_header_date_line(text: str) -> bool:
    """Return whether *text* is a complete parenthesized front-matter date."""
    return bool(_PARENTHESIZED_HEADER_DATE_RE.fullmatch(_compact(text)))


def is_meeting_title_descriptor(text: str) -> bool:
    """Return whether *text* is a short document-head meeting context line."""
    return bool(_MEETING_TITLE_DESCRIPTOR_RE.fullmatch(_compact(text)))


def is_meeting_occasion_line(text: str) -> bool:
    """Return whether a complete line names the occasion "在…会上"."""
    return bool(_MEETING_OCCASION_LINE_RE.fullmatch(_compact(text)))


def is_short_non_prose_title_line(text: str) -> bool:
    """Return whether *text* can safely precede a document-head date line."""
    value = _compact(text)
    return bool(
        value
        and len(value) <= 60
        and not is_parenthesized_header_date_line(value)
        and not any(mark in value for mark in _HEADER_SENTENCE_TERMINATORS)
        and not re.match(r"^[一二三四五六七八九十]+、", value)
    )


def is_front_title_date_meeting_profile(parts: list[str]) -> bool:
    """Return whether soft-broken lines prove a title/date/meeting-meta profile.

    This only establishes logical structural boundaries. Recognition and
    rendering decide the final type and format later in the pipeline.
    """
    lines = [str(part or "").strip() for part in parts if str(part or "").strip()]
    if len(lines) < 3:
        return False
    date_positions = [
        index for index, line in enumerate(lines) if is_parenthesized_header_date_line(line)
    ]
    if len(date_positions) != 1:
        return False
    date_index = date_positions[0]
    if date_index == 0 or date_index == len(lines) - 1:
        return False
    return bool(
        all(is_short_non_prose_title_line(line) for line in lines[:date_index])
        and all(is_meeting_title_descriptor(line) for line in lines[date_index + 1 :])
    )
