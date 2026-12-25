"""Heading-family ordinal extraction for document context analysis."""

from __future__ import annotations

import re

from ..features import ParagraphFeatures


_CIRCLED_ORDINALS = {char: index for index, char in enumerate("①②③④⑤⑥⑦⑧⑨⑩", 1)}
_CN_DIGITS = {
    "零": 0, "〇": 0, "○": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4,
    "五": 5, "六": 6, "七": 7, "八": 8, "九": 9,
}


def _cn_ordinal(value: str) -> int | None:
    text = value.strip()
    if not text:
        return None
    if text == "十":
        return 10
    if "十" in text:
        left, _, right = text.partition("十")
        tens = _CN_DIGITS.get(left, 1) if left else 1
        ones = _CN_DIGITS.get(right, 0) if right else 0
        return tens * 10 + ones
    total = 0
    for char in text:
        digit = _CN_DIGITS.get(char)
        if digit is None:
            return None
        total = total * 10 + digit
    return total or None


def _numbering_ordinal(feature: ParagraphFeatures) -> int | None:
    if feature.native_numbering_ordinal is not None:
        return feature.native_numbering_ordinal
    prefix = str(feature.numbering_prefix or "").strip()
    if not prefix or prefix.startswith("@"):
        return None
    if prefix in _CIRCLED_ORDINALS:
        return _CIRCLED_ORDINALS[prefix]
    value = re.sub(r"^[（(]\s*|\s*[）)]$", "", prefix)
    value = re.sub(r"[、.．]+$", "", value).strip()
    if value.isdigit():
        return int(value)
    return _cn_ordinal(value)


def manual_prose_list_end(features: list[ParagraphFeatures], start: int) -> int:
    """Return the exclusive end of a strongly evidenced manual prose list."""
    if start == 0:
        return start
    lead = features[start - 1]
    if lead.heading_shape_level is not None or not lead.compact_text.endswith(("：", ":")):
        return start
    end = start
    while end < len(features) and features[end].heading_shape_level == 3:
        item = features[end]
        if (
            item.native_numbering_present
            or item.is_bold
            or item.is_centered
            or item.style_name.strip().casefold() not in {"", "normal", "正文", "docxtool body"}
            or not item.compact_text.endswith(("。", "！", "？", ".", "!", "?"))
            or _numbering_ordinal(item) != end - start + 1
        ):
            return start
        end += 1
    return end if end - start >= 2 else start


def parse_damaged_heading_ordinal(
    feature: ParagraphFeatures,
) -> tuple[int | None, int | None, str | None]:
    """Parse a damaged heading ordinal without mutating global numbering regexes.

    Returns (ordinal, possible_level, damage_evidence).
    """
    if feature.heading_shape_level is not None or bool(feature.numbering_prefix):
        return None, None, None
    raw = feature.raw_text.strip()
    if not raw:
        return None, None, None

    # Level 1 damaged: Chinese numeral with space or non-standard delimiter
    m1_space = re.match(r"^([一二三四五六七八九十]{1,3})[\s\u3000]+(?=\S)", raw)
    if m1_space:
        ord_val = _cn_ordinal(m1_space.group(1))
        if ord_val is not None:
            return ord_val, 1, "damaged-numbering-space-delimiter"

    m1_punct = re.match(r"^([一二三四五六七八九十]{1,3})[，,：:\-—]\s*(?=\S)", raw)
    if m1_punct:
        ord_val = _cn_ordinal(m1_punct.group(1))
        if ord_val is not None:
            return ord_val, 1, "damaged-numbering-nonstandard-delimiter"

    # Level 2 damaged: (一 or 一)
    m2_open = re.match(r"^[（(]([一二三四五六七八九十]{1,3})[\s\u3000]+(?=\S)", raw)
    if m2_open:
        ord_val = _cn_ordinal(m2_open.group(1))
        if ord_val is not None:
            return ord_val, 2, "damaged-numbering-missing-close-paren"

    m2_close = re.match(r"^([一二三四五六七八九十]{1,3})[）)][\s\u3000]*(?=\S)", raw)
    if m2_close:
        ord_val = _cn_ordinal(m2_close.group(1))
        if ord_val is not None:
            return ord_val, 2, "damaged-numbering-missing-open-paren"

    # Level 3 damaged: Arabic digit with space or non-standard delimiter
    m3_space = re.match(r"^(\d{1,2})[\s\u3000]+(?=\S)", raw)
    if m3_space:
        return int(m3_space.group(1)), 3, "damaged-numbering-space-delimiter"

    m3_punct = re.match(r"^(\d{1,2})[，,：:\-—]\s*(?=\S)", raw)
    if m3_punct:
        return int(m3_punct.group(1)), 3, "damaged-numbering-nonstandard-delimiter"

    # Level 4 damaged: (1 or 1)
    m4_open = re.match(r"^[（(](\d{1,2})[\s\u3000]+(?=\S)", raw)
    if m4_open:
        return int(m4_open.group(1)), 4, "damaged-numbering-missing-close-paren"

    m4_close = re.match(r"^(\d{1,2})[）)][\s\u3000]*(?=\S)", raw)
    if m4_close:
        return int(m4_close.group(1)), 4, "damaged-numbering-missing-open-paren"

    return None, None, None
