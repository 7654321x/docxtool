"""Pure read-only recognition context evidence, independent of decoding state."""

from __future__ import annotations

from ..features import ParagraphFeatures
from ...text.title_shapes import title_shape_score
from .front import _body_like, _front_recipient_line, _front_semantic_item

_FRONT_TITLE_VISIBLE_LIMIT = 3

_BODY_FIRST_HEADING_LOOKAHEAD = 4


def _context_heading_level(item: ParagraphFeatures) -> int | None:
    """Return the canonical heading level used by hierarchy analysis."""
    if item.heading_shape_level is not None:
        return item.heading_shape_level
    return item.native_numbering_level


def _sibling_font_conflict(font_a: str, font_b: str) -> bool:
    if not font_a or not font_b:
        return False
    a = font_a.strip().lower()
    b = font_b.strip().lower()
    if a == b or a in b or b in a:
        return False
    alias_groups = [
        {"黑体", "simhei"},
        {"楷体", "kaiti", "楷体_gb2312"},
        {"仿宋", "fangsong", "仿宋_gb2312"},
        {"宋体", "simsun"},
    ]
    for group in alias_groups:
        if any(alias in a for alias in group) and any(alias in b for alias in group):
            return False
    return True


def _sibling_alignment_conflict(align_a: str, align_b: str) -> bool:
    if not align_a or not align_b:
        return False
    a = align_a.strip().lower()
    b = align_b.strip().lower()
    if a == b:
        return False
    if ("center" in a) != ("center" in b):
        return True
    if ("right" in a) != ("right" in b):
        return True
    return False


def _sibling_indent_conflict(
    indent_a: float,
    known_a: bool,
    indent_b: float,
    known_b: bool,
) -> bool:
    """Return whether two physical indentations in centimeters (cm) conflict.

    If information is missing on either side (unknown), returns False (no veto).
    Only explicit conflicts between known values return True.
    """
    if not known_a or not known_b:
        return False
    # If one is flush left (< 0.25 cm) and other is body-like indent (>= 0.65 cm)
    if (indent_a < 0.25 and indent_b >= 0.65) or (indent_a >= 0.65 and indent_b < 0.25):
        return True
    # Or absolute difference >= 0.5 cm
    if abs(indent_a - indent_b) >= 0.5:
        return True
    return False


def _document_type_title_suffix(item: ParagraphFeatures) -> bool:
    """Return whether a short front line ends with a bounded document type."""
    return bool(
        4 <= item.text_length <= 60
        and not item.dispatch_number_match
        and not item.date_match
        and not item.recipient_match
        and not item.key_value_label
        and not item.attachment_note_match
        and not item.heading_shape_level
        and not item.ends_with_sentence_punctuation
        and not any(mark in item.compact_text for mark in "：:；;")
        and title_shape_score(item.compact_text) >= 0.5
    )


def _front_titles_before_body_and_first_heading(
    features: list[ParagraphFeatures],
) -> set[int]:
    """Find bounded front title lines supported by prose and a first heading."""
    semantic_positions = [
        position for position, item in enumerate(features) if _front_semantic_item(item)
    ]
    body_rank = next(
        (
            rank
            for rank, position in enumerate(semantic_positions)
            if _body_like(features[position])
            and not features[position].recipient_match
            and not features[position].key_value_label
        ),
        None,
    )
    if body_rank is None or not 0 < body_rank <= _FRONT_TITLE_VISIBLE_LIMIT:
        return set()

    first_heading_level = next(
        (
            features[position].heading_shape_level
            for position in semantic_positions[
                body_rank + 1 : body_rank + 1 + _BODY_FIRST_HEADING_LOOKAHEAD
            ]
            if features[position].heading_shape_level is not None
        ),
        None,
    )
    if first_heading_level != 1:
        return set()

    return {
        position
        for position in semantic_positions[:body_rank]
        if 4 <= features[position].text_length <= 60
        and not features[position].dispatch_number_match
        and not features[position].date_match
        and not _front_recipient_line(features[position])
        and not features[position].key_value_label
        and not features[position].attachment_note_match
        and not features[position].heading_shape_level
        and not features[position].ends_with_sentence_punctuation
        and not any(mark in features[position].compact_text for mark in "：:；;")
    }
