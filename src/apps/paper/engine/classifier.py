"""Compatibility facade: Paper authoritative classification lives in recognition.legacy."""

from ..recognition.legacy import (
    REFERENCE_STOP_TYPES,
    REFERENCE_ENTRY_TYPES,
    FRONT_START_TYPES,
    COVER_CONTENT_TYPES,
    POST_COVER_FRONT_TYPES,
    COVER_BOUNDARY_TYPES,
    FRONT_START_RE,
    _neighbor_preview,
    _propagate_references_safely,
    _is_cover_boundary,
    _mark_cover_content_passthrough,
    classify_document,
)

__all__ = [
    "REFERENCE_STOP_TYPES", "REFERENCE_ENTRY_TYPES", "FRONT_START_TYPES",
    "COVER_CONTENT_TYPES", "POST_COVER_FRONT_TYPES", "COVER_BOUNDARY_TYPES",
    "FRONT_START_RE", "_neighbor_preview", "_propagate_references_safely",
    "_is_cover_boundary", "_mark_cover_content_passthrough", "classify_document",
]
