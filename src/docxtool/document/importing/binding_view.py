"""Host-neutral physical paragraph binding facts from one DOCX snapshot.

Visible text uses the same source-coordinate rules as the Paper/WPS binding
adapter; it intentionally omits footnote placeholders and retains tabs,
page breaks, whitespace, and Unicode source characters without normalization.
"""

from __future__ import annotations

from dataclasses import dataclass

from docx.oxml.ns import qn

from .physical_document import PhysicalDocument
from .source_map import SourceMap


_BLANK_CHARS = " \t\n\r\x0b\x0c\xa0\u200b\u200c\u200d\u200e\u200f\u2060\u2061\u2062\u2063\u2064\u3000\ufeff"


def is_blank_binding_text(text: str) -> bool:
    return not text or not text.strip(_BLANK_CHARS)


def raw_binding_text(element) -> str:
    """Extract WPS comparison text only from actual run children.

    A footnote/endnote reference is represented separately by its XML range,
    and must never be replaced by a fabricated printable marker here.
    """
    parts: list[str] = []
    for node in element.iter():
        parent = node.getparent()
        if parent is None or parent.tag != qn("w:r"):
            continue
        if node.tag == qn("w:t"):
            parts.append(node.text or "")
        elif node.tag == qn("w:tab"):
            parts.append("\t")
        elif node.tag == qn("w:br"):
            parts.append("\f" if node.get(qn("w:type")) == "page" else "\v")
        elif node.tag == qn("w:cr"):
            parts.append("\v")
    return "".join(parts)


@dataclass(frozen=True)
class BindingEntry:
    source_id: str
    source_block_index: int
    raw_text: str
    is_blank_candidate: bool


@dataclass(frozen=True)
class BindingView:
    """A view of candidate host paragraphs, not host Range assignments."""

    entries: tuple[BindingEntry, ...]
    has_blank_candidates: bool
    source_map: SourceMap

    def legacy_source_paragraphs(self) -> tuple[tuple[int, str], ...]:
        """Exact WPS tuple shape; reject accidental mixing of source indexes."""
        for entry in self.entries:
            anchor = self.source_map.anchor(entry.source_id)
            if anchor.kind != "paragraph" or anchor.source_block_index != entry.source_block_index:
                raise ValueError("BINDING_SOURCE_MAP_MISMATCH")
        return tuple((e.source_block_index, e.raw_text) for e in self.entries)


def build_binding_view(physical: PhysicalDocument) -> BindingView:
    """Reuse one parsed body view. Table positions remain reserved but unbound."""
    entries = []
    for block in physical.blocks:
        if block.kind != "paragraph":
            continue
        if block.source_block_index is None:
            raise ValueError("BINDING_SOURCE_INDEX_MISSING")
        text = raw_binding_text(block.element)
        entries.append(BindingEntry(
            source_id=block.source_id,
            source_block_index=block.source_block_index,
            raw_text=text,
            is_blank_candidate=is_blank_binding_text(text),
        ))
    data = tuple(entries)
    return BindingView(data, any(e.is_blank_candidate for e in data), physical.source_map)


__all__ = [
    "BindingEntry", "BindingView", "build_binding_view",
    "is_blank_binding_text", "raw_binding_text",
]
