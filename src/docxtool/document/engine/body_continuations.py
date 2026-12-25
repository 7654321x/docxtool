"""Render-time coalescing for source-backed body continuation groups."""

from __future__ import annotations

import copy
from typing import Optional


def _source_index(item) -> Optional[int]:
    features = getattr(item, "features", None)
    value = getattr(features, "source_physical_paragraph_index", None)
    return value if isinstance(value, int) else None


def coalesce_body_continuations_for_render(items: list) -> list:
    """Join marked body continuations without mutating source-backed recognition items."""
    result: list = []
    for item in items:
        can_merge = bool(
            item.type_id == "body"
            and item.meta.get("body_continuation_from_previous")
            and result
            and result[-1].type_id == "body"
        )
        if not can_merge:
            result.append(item)
            continue

        previous = result[-1]
        merged = copy.copy(previous)
        merged.text = previous.text + item.text
        merged.original_text = previous.original_text + item.original_text
        merged.inline_tokens = []
        merged.meta = dict(previous.meta)
        indexes = list(merged.meta.get("render_source_physical_paragraph_indexes") or ())
        if not indexes:
            previous_index = _source_index(previous)
            if previous_index is not None:
                indexes.append(previous_index)
        current_index = _source_index(item)
        if current_index is not None:
            indexes.append(current_index)
        merged.meta["render_source_physical_paragraph_indexes"] = tuple(indexes)
        merged.meta["render_source_language_features"] = (*previous.meta.get("render_source_language_features", (previous.features,)), item.features)
        result[-1] = merged
    return result
