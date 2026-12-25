"""Text-free, immutable source-coordinate contracts for DOCX physical views.

Source IDs are stable *within one DOCX snapshot*, not persistent document IDs.
Physical body indexes, Paper source-block indexes, and host WPS Range coordinates
are separate namespaces. A SourceMap never guesses a WPS host offset.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Mapping


@dataclass(frozen=True)
class SourceAnchor:
    source_id: str
    part_uri: str
    body_index: int
    kind: str
    block_index: int
    source_block_index: int | None
    physical_paragraph_index: int | None
    container_block_index: int | None = None
    raw_utf16_length: int | None = None

    def __post_init__(self) -> None:
        if not self.source_id or not self.part_uri or self.body_index < 0 or self.block_index < 0:
            raise ValueError("SOURCE_ANCHOR_INVALID")
        for n in (self.source_block_index, self.physical_paragraph_index,
                  self.container_block_index, self.raw_utf16_length):
            if n is not None and (type(n) is not int or n < 0):
                raise ValueError("SOURCE_ANCHOR_INVALID")


@dataclass(frozen=True)
class LogicalSourceSpan:
    """Half-open UTF-16 offsets in ONE source paragraph, never a host Range."""

    logical_id: str
    source_id: str
    raw_start_utf16: int
    raw_end_utf16: int

    def __post_init__(self) -> None:
        if not self.logical_id or not self.source_id:
            raise ValueError("SOURCE_SPAN_INVALID")
        if type(self.raw_start_utf16) is not int or type(self.raw_end_utf16) is not int:
            raise ValueError("SOURCE_SPAN_INVALID")
        if not 0 <= self.raw_start_utf16 <= self.raw_end_utf16:
            raise ValueError("SOURCE_SPAN_INVALID")


@dataclass(frozen=True)
class SourceMap:
    """Bidirectional source ↔ logical mapping, scoped to an immutable view."""

    anchors: tuple[SourceAnchor, ...]
    spans: tuple[LogicalSourceSpan, ...] = ()
    _anchors_by_id: Mapping[str, SourceAnchor] = field(init=False, repr=False, compare=False)
    _by_logical: Mapping[str, tuple[LogicalSourceSpan, ...]] = field(init=False, repr=False, compare=False)
    _by_source: Mapping[str, tuple[LogicalSourceSpan, ...]] = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        anchor_by_id = {}
        positions = set()
        for anchor in self.anchors:
            if anchor.source_id in anchor_by_id or anchor.block_index in positions:
                raise ValueError("SOURCE_ANCHOR_DUPLICATE")
            positions.add(anchor.block_index)
            anchor_by_id[anchor.source_id] = anchor

        by_logical = {}
        by_source = {}
        for span in self.spans:
            anchor = anchor_by_id.get(span.source_id)
            if anchor is None or anchor.kind != "paragraph":
                raise ValueError("SOURCE_SPAN_REFERENCE_INVALID")
            if anchor.raw_utf16_length is not None and span.raw_end_utf16 > anchor.raw_utf16_length:
                raise ValueError("SOURCE_SPAN_RANGE_INVALID")
            by_logical.setdefault(span.logical_id, []).append(span)
            by_source.setdefault(span.source_id, []).append(span)
        for spans in by_source.values():
            ordered = sorted(spans, key=lambda s: (s.raw_start_utf16, s.raw_end_utf16))
            for left, right in zip(ordered, ordered[1:]):
                if left.raw_end_utf16 > right.raw_start_utf16:
                    raise ValueError("SOURCE_SPAN_OVERLAP")
        object.__setattr__(self, "_anchors_by_id", MappingProxyType(anchor_by_id))
        object.__setattr__(self, "_by_logical", MappingProxyType({
            key: tuple(values) for key, values in by_logical.items()
        }))
        object.__setattr__(self, "_by_source", MappingProxyType({
            key: tuple(values) for key, values in by_source.items()
        }))

    def anchor(self, source_id: str) -> SourceAnchor:
        return self._anchors_by_id[source_id]

    def logical_to_physical(self, logical_id: str) -> tuple[LogicalSourceSpan, ...]:
        return self._by_logical.get(logical_id, ())

    def physical_to_logical(self, source_id: str) -> tuple[LogicalSourceSpan, ...]:
        return self._by_source.get(source_id, ())

    def with_spans(self, spans: tuple[LogicalSourceSpan, ...]) -> "SourceMap":
        return SourceMap(self.anchors, tuple(spans))

    def snapshot(self) -> tuple[dict[str, object], ...]:
        """Safe diagnostic coordinates only; no text, XML, host paths or hashes."""
        return tuple({
            "source_id": anchor.source_id,
            "body_index": anchor.body_index,
            "block_index": anchor.block_index,
            "kind": anchor.kind,
            "source_block_index": anchor.source_block_index,
            "physical_paragraph_index": anchor.physical_paragraph_index,
            "container_block_index": anchor.container_block_index,
        } for anchor in self.anchors)


__all__ = ["SourceAnchor", "LogicalSourceSpan", "SourceMap"]
