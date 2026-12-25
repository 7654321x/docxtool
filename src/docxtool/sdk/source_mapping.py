"""Validated identity bridge: DOCX SourceMap → SDK Binder → WPS snapshot.

The bridge returns NO editor Range. Host Runtime alone constructs Range after
re-reading paragraph text and verifying fragment hashes and UTF-16 boundaries.
A match from SDK with stale/ambiguous host identity is unusable, never guessed.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence

from docxtool.document.importing.source_map import SourceMap

from .models import PhysicalParagraphBinding, HostSnapshot
from .validation import host_snapshot_from_dict, validate_host_snapshot


class SourceHostMapError(ValueError):
    """Stable diagnostic code; no paragraph text or filesystem information."""


@dataclass(frozen=True)
class SourceHostLink:
    source_id: str
    source_block_index: int
    physical_paragraph_index: int
    host_paragraph_id: str | None
    host_paragraph_index: int | None
    status: str
    # Always false: being matched never authorizes editing a live WPS Range.
    range_verified: bool = False


def bridge_physical_bindings(
    source_map: SourceMap,
    bindings: Sequence[PhysicalParagraphBinding],
    host_snapshot: HostSnapshot | dict,
) -> tuple[SourceHostLink, ...]:
    """Project SDK-matched physical paragraphs to checked SourceMap identities.

    Status is retained from the existing SDK matcher. In particular, ambiguous
    and review matches are NOT promoted to a verified host Range.
    """
    snapshot = (host_snapshot if isinstance(host_snapshot, HostSnapshot)
                else host_snapshot_from_dict(host_snapshot))
    report = validate_host_snapshot(snapshot)
    if not report.valid:
        raise SourceHostMapError("SOURCE_HOST_SNAPSHOT_INVALID")
    source_by_index = {}
    for anchor in source_map.anchors:
        if anchor.kind == "paragraph" and anchor.source_block_index is not None:
            if anchor.source_block_index in source_by_index:
                raise SourceHostMapError("SOURCE_HOST_SOURCE_DUPLICATE")
            source_by_index[anchor.source_block_index] = anchor
    host_by_index = {
        p.host_paragraph_index: p for p in snapshot.paragraphs
        if p.story_type == "main" and not p.is_in_table
    }
    seen = set()
    links = []
    for binding in bindings:
        index = binding.source_physical_paragraph_index
        if index in seen:
            raise SourceHostMapError("SOURCE_HOST_BINDING_DUPLICATE")
        seen.add(index)
        source = source_by_index.get(index)
        if source is None:
            raise SourceHostMapError("SOURCE_HOST_SOURCE_MISSING")
        match = binding.status in {"matched_unique", "matched_review"}
        host_id = binding.host_paragraph_id if match else None
        host_index = binding.host_paragraph_index if match else None
        if match:
            host = host_by_index.get(host_index)
            if (host is None or not host_id
                    or host.host_paragraph_id != host_id
                    or host_index not in binding.candidate_host_paragraph_indexes):
                raise SourceHostMapError("SOURCE_HOST_TARGET_MISMATCH")
        links.append(SourceHostLink(
            source_id=source.source_id,
            source_block_index=index,
            physical_paragraph_index=source.physical_paragraph_index,
            host_paragraph_id=host_id,
            host_paragraph_index=host_index,
            status=binding.status,
        ))
    return tuple(links)


__all__ = ["SourceHostLink", "SourceHostMapError", "bridge_physical_bindings"]
