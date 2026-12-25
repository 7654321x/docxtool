"""Conservative old-format isolation on newly generated Official paragraphs.

The caller must only pass ordinary output paragraphs, never source paragraphs,
objects, tables or pass-through content. Recognition and number evidence is
already captured before this module runs.
"""
from __future__ import annotations

from docx.oxml.ns import qn


# Direct visual effects not owned by a StyleRule or by explicit inline emphasis.
# Fonts, size, bold, italic and superscript are deliberately not removed here.
_RUN_VISUAL_NOISE = frozenset(
    qn(tag) for tag in (
        "w:color", "w:highlight", "w:shd", "w:w", "w:position",
        "w:effect", "w:shadow", "w:outline", "w:emboss", "w:imprint",
        "w:vanish", "w:spacing",
    )
)
_PARAGRAPH_VISUAL_NOISE = frozenset(
    qn(tag) for tag in ("w:shd", "w:pBdr")
)
_NON_TEXT_RUN_ELEMENTS = frozenset(
    qn(tag) for tag in (
        "w:drawing", "w:object", "w:pict", "w:fldChar", "w:instrText",
        "w:footnoteReference", "w:endnoteReference",
    )
)


def clear_legacy_visual_format(paragraph, *, preserve_layout=False) -> int:
    """Remove conflicting visual debris; never touch numbering or text.

    Ordinary output paragraphs are rebuilt in a new DOCX; only visual noise
    that could still arrive through reused inline rPr needs removing.
    Returns the number of removed visual XML children.
    """
    if preserve_layout:
        return 0
    removed = 0
    properties = paragraph._element.pPr
    if properties is not None:
        for child in list(properties):
            if child.tag in _PARAGRAPH_VISUAL_NOISE:
                properties.remove(child)
                removed += 1
    for run in paragraph.runs:
        element = run._element
        if any(child.tag in _NON_TEXT_RUN_ELEMENTS for child in element):
            continue
        rpr = element.rPr
        if rpr is None:
            continue
        for child in list(rpr):
            if child.tag in _RUN_VISUAL_NOISE:
                rpr.remove(child)
                removed += 1
    return removed
