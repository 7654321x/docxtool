"""Conservative detection of body text split across physical paragraphs."""

from __future__ import annotations

import re

from docxtool.document.models import ParagraphFeatures


_TERMINAL_PUNCTUATION_RE = re.compile(r"[。！？!?；;：:][”’」』】）》）]*$")
_STRUCTURAL_PREFIX_RE = re.compile(
    r"^(?:附件|附注|注[:：]|[一二三四五六七八九十百]+[、.．]|"
    r"[（(][一二三四五六七八九十百\d]+[）)]|\d+[.．、])"
)


def _has_heading_style(features: ParagraphFeatures) -> bool:
    style_name = (features.style_name or "").strip().lower()
    return "heading" in style_name or "标题" in style_name


def should_merge_body_continuation(
    previous: ParagraphFeatures,
    current: ParagraphFeatures,
    *,
    boundary_between: bool,
) -> bool:
    """Return whether two source paragraphs form one conservatively proven body sentence."""
    previous_text = (previous.source_physical_text or "").strip()
    current_text = (current.source_physical_text or "").strip()
    if boundary_between or len(previous_text) < 48 or not current_text:
        return False
    if _TERMINAL_PUNCTUATION_RE.search(previous_text):
        return False
    if _STRUCTURAL_PREFIX_RE.match(current_text):
        return False
    if previous.numbering_prefix or current.numbering_prefix:
        return False
    if previous.native_numbering is not None or current.native_numbering is not None:
        return False
    if previous.contains_image or current.contains_image:
        return False
    if previous.layout_preservation_hint or current.layout_preservation_hint:
        return False
    if _has_heading_style(previous) or _has_heading_style(current):
        return False
    previous_indent = previous.explicit_first_line_indent_twips
    current_indent = current.explicit_first_line_indent_twips
    if previous_indent is None or previous_indent <= 0:
        return False
    return current_indent is None or current_indent <= 0
