"""Canonical Chinese font-size labels shared by Official and Paper renderers."""

from __future__ import annotations

from typing import Final


CHINESE_FONT_SIZE_PT: Final[dict[str, float]] = {
    "初号": 42,
    "小初": 36,
    "一号": 26,
    "小一": 24,
    "二号": 22,
    "小二": 18,
    "三号": 16,
    "小三": 15,
    "四号": 14,
    "小四": 12,
    "五号": 10.5,
    "小五": 9,
    "六号": 7.5,
    "小六": 6.5,
    "七号": 5.5,
    "八号": 5,
}


def chinese_font_size_to_pt(label: str, *, default: float | None = None) -> float:
    """Resolve one canonical Chinese size label to points."""

    key = str(label or "").strip()
    if key in CHINESE_FONT_SIZE_PT:
        return CHINESE_FONT_SIZE_PT[key]
    if default is None:
        raise KeyError(key)
    return float(default)


__all__ = ["CHINESE_FONT_SIZE_PT", "chinese_font_size_to_pt"]
