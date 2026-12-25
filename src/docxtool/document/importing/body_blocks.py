"""Host-neutral iteration over DOCX physical body XML elements.

The default preserves every top-level body child in source order. Paper readers
may opt into flattening Word content controls (SDT) without teaching the shared
reader any document-specific semantic labels.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from docx.oxml.ns import qn


def iter_document_body_elements(
    document: Any, *, expand_sdt: bool = False, include_coordinates: bool = False
) -> Iterator[tuple[Any, dict[str, object]]]:
    """Yield body XML elements and source-container metadata without mutation.

    With `expand_sdt=False` the caller sees *all* top-level children, including
    section properties and unsupported nodes. Existing official-document body
    indexing depends on those children remaining visible.

    With `expand_sdt=True`, one SDT wrapper yields its immediate paragraph or
    table children, retaining their SDT origin and position. This is the
    existing Paper reader's physical source order; its semantic interpretation
    of content controls remains outside this function.
    """
    body = getattr(getattr(document, "element", None), "body", None)
    if body is None:
        body = document._body._element  # official compatibility / test doubles
    for body_index, child in enumerate(body.iterchildren()):
        if not expand_sdt or child.tag != qn("w:sdt"):
            yield child, ({"body_index": body_index} if include_coordinates else {})
            continue
        content = child.find(qn("w:sdtContent"))
        if content is None:
            continue
        sdt_properties = child.find(qn("w:sdtPr"))
        gallery_value = None
        if sdt_properties is not None:
            gallery = sdt_properties.find(
                f"./{qn('w:docPartObj')}/{qn('w:docPartGallery')}"
            )
            if gallery is not None:
                gallery_value = gallery.get(qn("w:val"))
        container_kind = (
            "toc" if str(gallery_value or "").casefold() == "table of contents"
            else "sdt"
        )
        for index, nested in enumerate(content.iterchildren()):
            if nested.tag in (qn("w:p"), qn("w:tbl")):
                metadata: dict[str, object] = {
                    "container_type": "sdt",
                    "container_kind": container_kind,
                    "container_block_index": index,
                }
                if include_coordinates:
                    metadata["body_index"] = body_index
                yield nested, metadata


__all__ = ["iter_document_body_elements"]
