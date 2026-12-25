"""Immutable source-located physical blocks shared by Official and Paper.

PhysicalDocument contains references to the already opened DOCX package, not
serializable copies of XML or semantic conclusions. Retain the owner document
while accessing blocks; JSON snapshots expose only safe source indexes and
object kinds. No recognition, normalization, or rendering belongs here.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterator

from docx.oxml.ns import qn

from .body_blocks import iter_document_body_elements
from .source_map import SourceAnchor, SourceMap
from .relationship_facts import relationship_ids


@dataclass(frozen=True)
class PhysicalBlock:
    """A single OOXML body block with stable in-package source coordinates."""

    element: Any
    kind: str
    block_index: int
    physical_paragraph_index: int | None
    container_kind: str | None
    container_block_index: int | None
    body_index: int = -1
    source_block_index: int | None = None
    part_uri: str = "/word/document.xml"

    @property
    def source_id(self) -> str:
        nested = (
            "root" if self.container_block_index is None
            else str(self.container_block_index)
        )
        return "{}#{}:{}".format(self.part_uri, self.body_index, nested)

    def to_anchor(self) -> SourceAnchor:
        return SourceAnchor(
            source_id=self.source_id,
            part_uri=self.part_uri,
            body_index=self.body_index,
            kind=self.kind,
            block_index=self.block_index,
            source_block_index=self.source_block_index,
            physical_paragraph_index=self.physical_paragraph_index,
            container_block_index=self.container_block_index,
        )

    def relationship_ids(self, *, include_section_references: bool = True) -> tuple[str, ...]:
        """Opaque relationship IDs; caller still owns target resolution/policy."""
        return relationship_ids(
            self.element, include_section_references=include_section_references
        )

    def source_locator(self) -> dict[str, object]:
        """Return JSON-safe facts; no document text or OOXML content."""

        return {
            "block_index": self.block_index,
            "kind": self.kind,
            "physical_paragraph_index": self.physical_paragraph_index,
            "container_kind": self.container_kind,
            "container_block_index": self.container_block_index,
        }

    def container_metadata(self) -> dict[str, object]:
        if self.container_kind is None:
            return {}
        return {
            "container_type": "sdt",
            "container_kind": self.container_kind,
            "container_block_index": self.container_block_index,
        }


def iter_physical_blocks(
    document: Any, *, expand_sdt: bool = False
) -> Iterator[PhysicalBlock]:
    """Enumerate unmodified body nodes once with stable physical positions.

    - `block_index` counts all yielded body elements, including `sectPr`.
    - `physical_paragraph_index` counts only yielded paragraph nodes.
    - An SDT wrapper is opaque by default, and can be flattened by Paper.
    - No text splitting, type inference, or OOXML deep copying occurs.
    """
    paragraph_index = 0
    source_block_index = 0
    part = getattr(getattr(document, "part", None), "partname", None)
    part_uri = str(part) if part is not None else "/word/document.xml"
    for index, (element, metadata) in enumerate(
        iter_document_body_elements(
            document, expand_sdt=expand_sdt, include_coordinates=True
        )
    ):
        if element.tag == qn("w:p"):
            kind = "paragraph"
            source_index: int | None = paragraph_index
            paragraph_index += 1
        elif element.tag == qn("w:tbl"):
            kind = "table"
            source_index = None
        elif element.tag == qn("w:sectPr"):
            kind = "section"
            source_index = None
        else:
            kind = "other"
            source_index = None
        binding_index = source_block_index if kind in {"paragraph", "table"} else None
        if binding_index is not None:
            source_block_index += 1
        yield PhysicalBlock(
            element=element,
            kind=kind,
            block_index=index,
            physical_paragraph_index=source_index,
            container_kind=str(metadata["container_kind"])
            if metadata.get("container_kind") is not None else None,
            container_block_index=int(metadata["container_block_index"])
            if metadata.get("container_block_index") is not None else None,
            body_index=int(metadata["body_index"]),
            source_block_index=binding_index,
            part_uri=part_uri,
        )


@dataclass(frozen=True)
class PhysicalDocument:
    """Own the DOCX part and immutable physical view for one task snapshot."""

    owner: Any
    blocks: tuple[PhysicalBlock, ...]
    source_map: SourceMap
    expand_sdt: bool

    def snapshot(self) -> tuple[dict[str, object], ...]:
        return self.source_map.snapshot()


def load_physical_document(document: Any, *, expand_sdt: bool = False) -> PhysicalDocument:
    """Create one physical view; callers reuse it through recognition/binding."""
    blocks = tuple(iter_physical_blocks(document, expand_sdt=expand_sdt))
    anchors = tuple(block.to_anchor() for block in blocks)
    return PhysicalDocument(
        owner=document,
        blocks=blocks,
        source_map=SourceMap(anchors),
        expand_sdt=expand_sdt,
    )


__all__ = [
    "PhysicalBlock", "PhysicalDocument", "iter_physical_blocks",
    "load_physical_document",
]
