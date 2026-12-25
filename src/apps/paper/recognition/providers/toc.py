"""Table-of-contents candidate provider."""

from __future__ import annotations

import re

from ..features import title_key
from ..model import PaperCandidate, PaperParagraphFeatures


_TOC_LAYOUT_RE = re.compile(
    r"(?:\t|\.{2,}|．{2,}|…{2,})\s*[0-9ivxlcdm]+\s*$", re.IGNORECASE
)
_TOC_STYLE_RE = re.compile(r"(?:toc|目录)\s*([1-4])?", re.IGNORECASE)


def _style_level(style_name: str) -> int | None:
    match = _TOC_STYLE_RE.search(style_name or "")
    return int(match.group(1)) if match and match.group(1) else None


def _toc_level(feature: PaperParagraphFeatures) -> int | None:
    style_level = _style_level(feature.style_name)
    if style_level is not None:
        return style_level
    if feature.numeric_heading_level is not None:
        # A TOC container is already strong physical evidence.  Real DOCX
        # readers do not always expose a rendered leader/page number, so the
        # heading numbering fact must also determine the TOC level there.
        return max(1, min(4, feature.numeric_heading_level))
    return None


def toc_candidates(feature: PaperParagraphFeatures) -> tuple[PaperCandidate, ...]:
    """Return TOC candidates from physical and layout evidence."""

    if feature.is_table:
        return ()
    is_title = title_key(feature.raw_text) == "目录"
    has_field = bool(re.search(r"\bTOC\b", feature.field_instructions, re.IGNORECASE))
    has_toc_style = bool(_TOC_STYLE_RE.search(feature.style_name or ""))
    has_layout = bool(_TOC_LAYOUT_RE.search(feature.raw_text))
    if not (feature.is_in_toc_container or has_field or has_toc_style or has_layout or is_title):
        return ()
    level = _toc_level(feature)
    # A Word TOC field is a structural node in its own right.  Keep that
    # identity even when the paragraph also carries a TOC container or a
    # heading-like number; ``toc1``--``toc4`` are rendered TOC entries.
    type_id = "toc_field" if has_field else ("toc" if is_title and level is None else f"toc{level or 1}")
    if has_field:
        source = "toc-field"
        score = 0.99
        evidence = ("toc-field",)
    elif feature.is_in_toc_container:
        source = "toc-container"
        score = 0.99
        evidence = ("toc-container",)
    elif has_toc_style:
        source = "toc-style"
        score = 0.95
        evidence = ("toc-style",)
    elif has_layout:
        source = "toc-layout"
        score = 0.88
        evidence = ("toc-leader-or-tab-page",)
    else:
        source = "toc-title"
        score = 0.96
        evidence = ("exact-toc-title",)
    return (
        PaperCandidate(
            type_id=type_id,
            score=score,
            source=source,
            evidence=evidence,
            hard=feature.is_in_toc_container or has_field,
        ),
    )


__all__ = ["toc_candidates"]
