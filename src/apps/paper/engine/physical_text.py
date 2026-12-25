"""Paper physical text normalization (no semantic recognition dependencies)."""

from __future__ import annotations

import re

_NESTED_FOOTNOTE_MARKER_RE = re.compile(r"[\[［【]\s*\[(\d+)]\s*[\]］】]")
_EMPTY_FOOTNOTE_MARKER_RE = re.compile(r"[\[［【]\s*[\]］】]")
_SPACE_BEFORE_FOOTNOTE_MARKER_RE = re.compile(r"\s+(\[\d+])")
_LEADING_EMPTY_FOOTNOTE_LABEL_RE = re.compile(r"^(?:\s*[\[［【]\s*[\]］】]\s*)+")


def normalize_footnote_markers(text: str) -> str:
    text = text.replace("\u200b", "")
    previous = None
    while previous != text:
        previous = text
        text = _NESTED_FOOTNOTE_MARKER_RE.sub(r"[\1]", text)
    text = _EMPTY_FOOTNOTE_MARKER_RE.sub("", text)
    return _SPACE_BEFORE_FOOTNOTE_MARKER_RE.sub(r"\1", text)


def clean_footnote_text(text: str) -> str:
    return _LEADING_EMPTY_FOOTNOTE_LABEL_RE.sub("", text).strip()


__all__ = ["normalize_footnote_markers", "clean_footnote_text"]
