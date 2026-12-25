"""Conservative Paper-only fast path for post-front blank WPS bindings.

This does not assign semantic paragraph types. It only removes blank source
paragraphs when the existing Legacy authority necessarily removes them.
Uncertain covers, fields, footnotes, shapes and pre-front blanks still use
the full authority.
"""
from __future__ import annotations

import re

from docx.oxml.ns import qn

from docxtool.document.importing.binding_view import BindingView
from docxtool.document.importing.physical_document import PhysicalDocument


_FRONT_ANCHOR = re.compile(r"^(?:摘\s*要|Abstract|目\s*录)$", re.IGNORECASE)
_UNSAFE_CHILDREN = frozenset(qn("w:" + name) for name in (
    "footnoteReference", "endnoteReference", "drawing", "pict", "object",
    "fldChar", "instrText", "fldSimple", "hyperlink", "sectPr", "altChunk",
    "commentReference", "commentRangeStart", "commentRangeEnd",
    "bookmarkStart", "bookmarkEnd", "lastRenderedPageBreak",
    "ins", "del", "moveFrom", "moveTo", "sdt", "contentPart",
    "pageBreakBefore",
))


def post_front_blank_binding(
    physical: PhysicalDocument, binding: BindingView
) -> tuple[tuple[int, str], ...] | None:
    """Return proven-equivalent anchors or None for the Legacy fallback.

    The Legacy recognizer retains pre-front cover blanks and removes ordinary
    blanks once a front marker is reached. The marker must be explicit and
    precede *all* blank candidates; no inference of where a cover ends.
    """
    seen_front = False
    for entry in binding.entries:
        if entry.is_blank_candidate and not seen_front:
            return None
        if _FRONT_ANCHOR.fullmatch(entry.raw_text.strip()):
            seen_front = True
    if not seen_front:
        return None

    nodes = {
        block.source_id: block.element
        for block in physical.blocks if block.kind == "paragraph"
    }
    for entry in binding.entries:
        if not entry.is_blank_candidate:
            continue
        element = nodes.get(entry.source_id)
        if element is None:
            return None
        # Legacy may retain an otherwise empty paragraph with image assets,
        # a footnote, an OOXML field or otherwise non-obvious text.
        for node in element.iter():
            if node.tag in _UNSAFE_CHILDREN or node.tag == qn("m:oMath"):
                return None
            if node.tag == qn("w:br") and node.get(qn("w:type")) == "page":
                return None
            if node.tag == qn("w:t") and (node.text or "").strip():
                return None
    anchors = binding.legacy_source_paragraphs()
    return tuple(
        anchor for anchor, entry in zip(anchors, binding.entries)
        if not entry.is_blank_candidate
    )


__all__ = ["post_front_blank_binding"]
