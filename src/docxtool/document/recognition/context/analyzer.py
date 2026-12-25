"""Read-only document-wide evidence for title and heading recognition.

The decoder intentionally works with small per-paragraph candidate sets.  This
module supplies the missing document-level facts before decoding: a bounded
front-matter region, the first body boundary, and numbered heading families.
It never changes paragraph text, ordering, or legacy classifications.
"""

from __future__ import annotations

from statistics import median

from ..features import ParagraphFeatures
from ...text.front_matter import (
    is_meeting_agenda_material_marker,
    is_meeting_occasion_line,
    is_meeting_title_descriptor,
)
from ...text.title_shapes import title_shape_score
from .front import (
    _FRONT_SCAN_SOFT_THRESHOLD,
    _SPEECH_TITLE_RE,
    _TITLE_STYLE_NAMES,
    _body_like,
    _front_scan_positions,
    _front_semantic_item,
    _front_recipient_line,
    _front_title_anchor,
    _head_date_line,
    _head_meeting_title_date,
    _head_role_name,
    _next_semantic_position,
    _previous_semantic_position,
    _style_name,
    _title_metadata,
)
from .model import (
    DocumentContext,
    HeadingFamily,
    HeadingRecoveryHint,
    PhysicalFormatBaseline,
    PhysicalParagraphEvidence,
)
from .front_semantics import score_front_line
from .regions import infer_document_regions
from .evidence import (
    _FRONT_TITLE_VISIBLE_LIMIT as _FRONT_TITLE_VISIBLE_LIMIT,
    _BODY_FIRST_HEADING_LOOKAHEAD as _BODY_FIRST_HEADING_LOOKAHEAD,
    _context_heading_level,
    _sibling_font_conflict,
    _sibling_alignment_conflict,
    _sibling_indent_conflict,
    _document_type_title_suffix,
    _front_titles_before_body_and_first_heading,
)
from .numbering import _numbering_ordinal, manual_prose_list_end, parse_damaged_heading_ordinal
from .tail import (
    _SIGNATURE_NEGATIVE_STARTS,
    _all_tail_bridge,
    _attachment_item_like,
    _attachment_note_body,
    _attachment_page_like,
    _has_previous_body,
    _has_tail_after,
    _signature_date_like,
    _signature_org_shape,
    _tail_bridge_item,
)


_DOCUMENT_TYPE_FRONT_VISIBLE_LIMIT = 5
_PRE_RECIPIENT_TITLE_VISIBLE_LIMIT = 3














def analyze_document_context(features: list[ParagraphFeatures]) -> DocumentContext:
    """Build bounded front-matter and sibling-heading evidence for one file."""
    count = len(features)
    if not features:
        return DocumentContext(
            (),
            (),
            (),
            None,
            "no-visible-paragraph",
            "no-visible-paragraph",
            False,
            _FRONT_SCAN_SOFT_THRESHOLD,
            (),
            (),
            (),
            (),
            (),
            (),
            (),
            PhysicalFormatBaseline(status="weak"),
            (),
            (),
        )

    body_sizes = [
        item.weighted_font_size or item.font_size_pt
        for item in features[3:]
        if item.weighted_font_size or item.font_size_pt
    ]
    body_size = median(body_sizes) if body_sizes else None
    front_line_evidences = []
    for position, item in enumerate(features):
        previous_position = _previous_semantic_position(features, position - 1)
        following_position = _next_semantic_position(features, position + 1)
        previous = features[previous_position] if previous_position is not None else None
        following = features[following_position] if following_position is not None else None
        front_line_evidences.append(
            score_front_line(
                item,
                previous=previous,
                following=following,
                body_size=body_size,
            )
        )
    front_line_evidences = tuple(front_line_evidences)
    front_scan_positions, front_scan_reason, front_soft_threshold_exceeded = _front_scan_positions(
        features,
        front_line_evidences,
    )
    front_scan_rank = {position: rank for rank, position in enumerate(front_scan_positions)}
    document_type_title_positions = {
        position
        for position in front_scan_positions[:_DOCUMENT_TYPE_FRONT_VISIBLE_LIMIT]
        if _document_type_title_suffix(features[position])
    }
    body_first_heading_title_positions = _front_titles_before_body_and_first_heading(features)
    front_title_anchor_positions = {
        position
        for position in front_scan_positions
        if (
            features[position].legacy_type_id in {"title", "title_cont"}
            or _style_name(features[position].style_name) in _TITLE_STYLE_NAMES
            or features[position].title_shape_score >= 0.5
            or _SPEECH_TITLE_RE.fullmatch(features[position].compact_text)
        )
    } | document_type_title_positions | body_first_heading_title_positions
    first_front_addressing_position = next(
        (
            position
            for position in front_scan_positions
            if _front_recipient_line(features[position])
        ),
        None,
    )
    title_opening_window_has_closure = bool(
        first_front_addressing_position is not None
        or front_scan_reason == "body-boundary"
    )
    title_scores: list[float] = [0.0] * count
    title_reasons: list[tuple[str, ...]] = [()] * count
    front_metadata_kinds: list[str | None] = [None] * count
    front_positions: list[int] = []

    for position in front_scan_positions:
        item = features[position]
        following_position = _next_semantic_position(features, position + 1)
        following = features[following_position] if following_position is not None else None
        previous_position = _previous_semantic_position(features, position - 1)
        previous = features[previous_position] if previous_position is not None else None
        line_evidence = front_line_evidences[position]
        if line_evidence.evidence:
            title_scores[position] = line_evidence.title_score
            title_reasons[position] = line_evidence.evidence
        semantic_metadata_kind = line_evidence.metadata_kind
        if (
            semantic_metadata_kind is not None
            and front_metadata_kinds[position] is None
            and (
                semantic_metadata_kind != "author_line"
                or line_evidence.title_score < 0.42
            )
        ):
            front_metadata_kinds[position] = semantic_metadata_kind
        within_title_opening_window = bool(
            any(anchor < position for anchor in front_title_anchor_positions)
            and title_opening_window_has_closure
            and (
                first_front_addressing_position is None
                or position < first_front_addressing_position
            )
        )
        if not item.compact_text or item.dispatch_number_match or item.recipient_match:
            continue
        if is_meeting_agenda_material_marker(item.raw_text):
            # The meeting agenda label identifies this document; the subject
            # title is a separate paragraph and must remain a MAIN_TITLE.
            front_metadata_kinds[position] = "meeting_title_meta"
            title_reasons[position] = (*title_reasons[position], "agenda-material-marker")
            continue
        if (
            is_meeting_occasion_line(item.raw_text)
            and any(anchor < position for anchor in front_title_anchor_positions)
            and (
                (
                    previous_position is not None
                    and previous_position in front_title_anchor_positions
                    and front_metadata_kinds[previous_position] is None
                )
                or (
                    previous_position is not None
                    and front_metadata_kinds[previous_position]
                    in {"date_line", "meeting_title_meta", "location_line",
                        "role_name", "author_line"}
                )
            )
        ):
            # Position/occasion line follows an established title or its date.
            # Do not promote an isolated first line or later body occurrence.
            front_metadata_kinds[position] = "location_line"
            continue
        if _head_meeting_title_date(item, previous, following):
            front_metadata_kinds[position] = "meeting_title_meta"
            continue
        # A meeting-context line may directly follow the completed title
        # without a date line (a common official-document title layout).
        if (
            previous is not None
            and _front_title_anchor(previous)
            and is_meeting_title_descriptor(item.raw_text)
        ):
            front_metadata_kinds[position] = "meeting_title_meta"
            continue
        if (
            previous_position is not None
            and front_metadata_kinds[previous_position] == "meeting_title_meta"
            and is_meeting_title_descriptor(item.raw_text)
        ):
            front_metadata_kinds[position] = "meeting_title_meta"
            continue
        if _head_date_line(item):
            front_metadata_kinds[position] = "date_line"
            continue
        if _head_role_name(
            item,
            previous,
            following,
            within_title_opening_window=within_title_opening_window,
            previous_front_metadata_kind=(
                front_metadata_kinds[previous_position]
                if previous_position is not None else None
            ),
        ):
            front_metadata_kinds[position] = "role_name"
            continue
        # Existing role/name and date metadata is stronger than title-like
        # visual formatting.  These lines commonly inherit bold, centering and
        # a large font from a copied title block; scoring them as titles lets a
        # later decoder overwrite a reliable document-front structure.
        if _title_metadata(
            item,
            previous,
            following,
            within_title_opening_window=within_title_opening_window,
        ):
            continue
        if item.attachment_note_match or item.key_value_label or _body_like(item):
            continue
        score = 0.12
        evidence: list[str] = ["front-position", *line_evidence.evidence]
        if front_scan_rank.get(position) == 0:
            score += 0.13
            evidence.append("first-visible-line")
        elif front_scan_rank.get(position, 99) < 5:
            score += 0.08
        if position in document_type_title_positions:
            score += 0.24
            evidence.append("document-type-title-suffix")
        if (
            previous is not None
            and is_meeting_agenda_material_marker(previous.raw_text)
            and not item.contains_colon
            and not item.ends_with_sentence_punctuation
            and 4 <= item.text_length <= 60
            and (
                position in document_type_title_positions
                or item.title_shape_score >= 0.5
                or _SPEECH_TITLE_RE.fullmatch(item.compact_text)
                or (
                    following is not None
                    and following.recipient_match
                    and title_shape_score(item.compact_text) >= 0.30
                )
            )
        ):
            score += 0.35
            evidence.append("following-agenda-material-marker")
        current_rank = front_scan_rank.get(position, 99)
        if any(
            0 < front_scan_rank[candidate] - current_rank <= 2
            for candidate in document_type_title_positions
        ):
            score += 0.18
            evidence.append("following-document-type-title")
        if position in body_first_heading_title_positions:
            score += 0.28
            evidence.append("following-body-first-heading")
        if item.is_centered:
            score += 0.18
            evidence.append("centered")
        if item.title_shape_score >= 0.5:
            score += 0.16
            evidence.append("title-shape")
        if item.bold_char_ratio >= 0.5 or item.is_bold:
            score += 0.07
            evidence.append("bold-majority")
        size = item.weighted_font_size or item.font_size_pt
        if body_size and size and size >= body_size + 1:
            score += 0.12
            evidence.append("larger-than-body")
        style = _style_name(item.style_name)
        if style in _TITLE_STYLE_NAMES:
            score += 0.08
            evidence.append("title-style-weak")
        if _SPEECH_TITLE_RE.fullmatch(item.compact_text):
            score = max(score, 0.98)
            evidence.append("opening-speech-title")
        if item.heading_shape_level:
            score -= 0.10
            evidence.append("numbered-heading-competition")
        following_positions = [
            candidate for candidate in front_scan_positions if candidate > position
        ][:4]
        for candidate in following_positions:
            following = features[candidate]
            following_next_position = _next_semantic_position(features, candidate + 1)
            following_next = (
                features[following_next_position]
                if following_next_position is not None
                else None
            )
            if following.dispatch_number_match:
                score += 0.14
                evidence.append("following-dispatch-number")
                continue
            if _title_metadata(following, item, following_next):
                score += 0.20
                evidence.append("following-title-metadata")
                break
            if following.recipient_match:
                score += 0.14
                evidence.append("following-recipient")
                if current_rank < _PRE_RECIPIENT_TITLE_VISIBLE_LIMIT:
                    score += 0.14
                    evidence.append("pre-recipient-title-context")
                break
            if _body_like(following) or following.heading_shape_level:
                score += 0.10
                evidence.append("following-body-boundary")
                break
        if front_scan_rank.get(position, 0) >= _FRONT_SCAN_SOFT_THRESHOLD:
            evidence.append("front-soft-threshold-exceeded")
            if not any(
                reason in evidence
                for reason in (
                    "following-dispatch-number",
                    "following-title-metadata",
                    "following-recipient",
                    "opening-speech-title",
                )
            ):
                score -= 0.20
        score = max(score, line_evidence.title_score)
        title_scores[position] = min(0.99, max(0.0, score))
        title_reasons[position] = tuple(dict.fromkeys(evidence))

    # A front block may start with metadata or contain metadata before the
    # title.  Keep these soft candidates in the existing front region without
    # imposing an ordering between title, organization, role and date lines.
    semantic_front_positions = []
    for position in front_scan_positions:
        line_evidence = front_line_evidences[position]
        body_dominates = (
            line_evidence.body_score >= 0.58
            and line_evidence.body_score
            > max(line_evidence.metadata_score, line_evidence.title_score) + 0.10
        )
        if body_dominates:
            continue
        if line_evidence.metadata_score >= 0.45 or line_evidence.title_score >= 0.35:
            semantic_front_positions.append(position)
    front_positions = sorted(set(front_positions).union(semantic_front_positions))

    # Short official titles often carry only position, legacy-title and a
    # following recipient/dispatch signal.  The threshold remains above a
    # style-only line while allowing that common compact form.
    title_positions = [
        index
        for index, score in enumerate(title_scores)
        if score >= 0.44
        and (
            "first-visible-line" in title_reasons[index]
            or any(reason.startswith("following-") for reason in title_reasons[index])
            or "opening-speech-title" in title_reasons[index]
        )
    ]
    if title_positions:
        first_title = min(title_positions)
        front_positions.append(first_title)
        following_front_positions = [
            position for position in front_scan_positions if position > first_title
        ]
        cursor_index = 0
        while cursor_index < len(following_front_positions):
            cursor = following_front_positions[cursor_index]
            item = features[cursor]
            following_position = _next_semantic_position(features, cursor + 1)
            following = features[following_position] if following_position is not None else None
            previous_position = _previous_semantic_position(features, cursor - 1)
            previous = features[previous_position] if previous_position is not None else None
            if item.key_value_label and not item.heading_shape_level:
                front_positions.append(cursor)
                cursor_index += 1
                continue
            if _title_metadata(item, previous, following) or title_scores[cursor] >= 0.48:
                front_positions.append(cursor)
                cursor_index += 1
                continue
            if item.recipient_match:
                front_positions.append(cursor)
                break
            break
    front_positions = sorted(set(front_positions))

    body_start = None
    body_reason = "no-body-boundary"
    recipient_positions = [
        position for position in front_positions if features[position].recipient_match
    ]
    if recipient_positions:
        next_position = _next_semantic_position(features, recipient_positions[-1] + 1)
        if next_position is not None:
            body_start = next_position
        elif recipient_positions[-1] + 1 < count:
            body_start = recipient_positions[-1] + 1
        else:
            body_start = recipient_positions[-1]
        body_reason = "recipient-following-body"
    scan_start = front_positions[-1] + 1 if front_positions else 0
    for position in range(scan_start, count):
        if body_start is not None:
            break
        item = features[position]
        if not item.compact_text:
            continue
        if item.recipient_match:
            body_start = position + 1 if position + 1 < count else position
            body_reason = "recipient-following-body" if body_start != position else "recipient"
            break
        line_evidence = front_line_evidences[position]
        semantic_body_boundary = (
            line_evidence.body_score >= 0.58
            and line_evidence.body_score
            > max(line_evidence.metadata_score, line_evidence.title_score) + 0.10
        )
        if item.key_value_label and position in front_scan_positions:
            # Standalone metadata labels near a title do not close the front.
            continue
        if _body_like(item) or semantic_body_boundary:
            body_start, body_reason = position, "body-paragraph"
            break
        if item.heading_shape_level and (front_positions or position > 0):
            body_start, body_reason = position, "numbered-heading-after-front"
            break
    if body_start is None and not front_positions:
        body_start, body_reason = 0, "no-front-matter"

    by_family: dict[tuple[int, tuple[int, ...], str], list[int]] = {}
    supported: dict[tuple[int, tuple[int, ...], str], list[int]] = {}
    heading_reasons: list[tuple[str, ...]] = [()] * count
    active_heading_stack: dict[int, int] = {}
    manual_list_end = 0
    for position, item in enumerate(features):
        if position < manual_list_end:
            heading_reasons[position] = ("manual-numbered-body-list",)
            continue
        level = _context_heading_level(item)
        if level is None:
            continue
        if level == 3 and 2 not in active_heading_stack:
            manual_list_end = manual_prose_list_end(features, position)
            if manual_list_end > position:
                heading_reasons[position] = ("manual-numbered-body-list",)
                continue
        parent_scope = tuple(
            active_heading_stack.get(parent_level, -1) for parent_level in range(1, level)
        )
        source_family = item.native_numbering_family
        family_key = (level, parent_scope, source_family)
        by_family.setdefault(family_key, []).append(position)
        next_item = features[position + 1] if position + 1 < count else None
        if next_item and (
            _body_like(next_item) or _context_heading_level(next_item) is not None
        ):
            supported.setdefault(family_key, []).append(position)
        for reset_level in range(level, 5):
            active_heading_stack.pop(reset_level, None)
        active_heading_stack[level] = position
    families = tuple(
        HeadingFamily(
            level,
            tuple(positions),
            tuple(supported.get(key, ())),
            parent_scope,
            source_family,
        )
        for key, positions in sorted(
            by_family.items(),
            key=lambda item: (item[0][0], item[0][1], item[0][2], item[1][0]),
        )
        for level, parent_scope, source_family in (key,)
    )
    for family in families:
        previous_ordinal = None
        seen_ordinals: dict[int, int] = {}
        for position in family.positions:
            evidence = [f"numbered-heading-level-{family.level}"]
            ordinal = _numbering_ordinal(features[position])
            if ordinal is not None:
                if ordinal in seen_ordinals:
                    evidence.append("numbering-duplicate")
                elif (
                    previous_ordinal is None
                    and ordinal
                    != (features[position].native_numbering_start or 1)
                ):
                    evidence.append("numbering-starts-after-one")
                elif previous_ordinal is not None and ordinal < previous_ordinal:
                    evidence.append("numbering-reverse")
                elif previous_ordinal is not None and ordinal > previous_ordinal + 1:
                    evidence.append("numbering-gap")
                seen_ordinals[ordinal] = position
                previous_ordinal = ordinal
            if family.level > 1:
                if len(family.parent_scope) < family.level - 1 or family.parent_scope[-1] < 0:
                    evidence.append("missing-parent-heading")
            if family.count >= 2:
                evidence.append("parallel-heading-family")
            if family.parent_scope:
                evidence.append("parent-scope")
            if position in family.supported_positions:
                evidence.append("following-body-or-heading")
            next_item = features[position + 1] if position + 1 < count else None
            next_level = _context_heading_level(next_item) if next_item else None
            if (
                next_level is not None
                and next_level > family.level
            ):
                evidence.append("nested-heading-support")
            if body_start is not None and position >= body_start:
                evidence.append("inside-body-region")
            elif family.count >= 2:
                evidence.append("family-establishes-body")
            heading_reasons[position] = tuple(evidence)

    signature_org_reasons: list[tuple[str, ...]] = [()] * count
    for position, item in enumerate(features):
        if not (_signature_org_shape(item) and _has_previous_body(features, body_start, position)):
            continue
        date_position = None
        date_direction = "following-date"
        for candidate in range(position + 1, min(count, position + 9)):
            if not _front_semantic_item(features[candidate]):
                continue
            if _signature_date_like(features[candidate]) and _all_tail_bridge(
                features, position + 1, candidate - 1
            ):
                date_position = candidate
                break
            if not _tail_bridge_item(features[candidate]):
                break
        if date_position is None:
            for candidate in range(position - 1, max(-1, position - 9), -1):
                if not _front_semantic_item(features[candidate]):
                    continue
                if _signature_date_like(features[candidate]) and _all_tail_bridge(
                    features, candidate + 1, position - 1
                ):
                    date_position = candidate
                    date_direction = "previous-date"
                    break
                if not _tail_bridge_item(features[candidate]):
                    break
        if date_position is not None:
            signature_org_reasons[position] = (
                "signature-tail-context",
                date_direction,
                "short-organization-shape",
            )

    signature_date_reasons: list[tuple[str, ...]] = [()] * count
    for position, item in enumerate(features):
        if not (_signature_date_like(item) and _has_previous_body(features, body_start, position)):
            continue
        org_position = None
        org_direction = "previous-signature-org"
        tail_boundary = ""
        for candidate in range(position - 1, max(-1, position - 9), -1):
            if not _front_semantic_item(features[candidate]):
                continue
            if _signature_org_shape(features[candidate]) and _all_tail_bridge(
                features, candidate + 1, position - 1
            ):
                org_position = candidate
                break
            if not _tail_bridge_item(features[candidate]):
                break
        if org_position is None:
            for candidate in range(position + 1, min(count, position + 9)):
                if not _front_semantic_item(features[candidate]):
                    continue
                if _signature_org_shape(features[candidate]) and _all_tail_bridge(
                    features, position + 1, candidate - 1
                ):
                    org_position = candidate
                    org_direction = "following-signature-org"
                    break
                if not _tail_bridge_item(features[candidate]):
                    break
        if org_position is not None:
            signature_date_reasons[position] = (
                "signature-tail-context",
                "date-shape",
                org_direction,
            )
            continue
        next_position = _next_semantic_position(features, position + 1)
        if next_position is None:
            previous_position = _previous_semantic_position(features, position - 1)
            previous_item = features[previous_position] if previous_position is not None else None
            previous_supports_tail_date = bool(
                previous_item is not None
                and not previous_item.key_value_label
                and not previous_item.compact_text.startswith(_SIGNATURE_NEGATIVE_STARTS)
                and (
                    _body_like(previous_item)
                    or previous_item.heading_shape_level
                    or previous_item.attachment_note_match
                    or _attachment_item_like(previous_item)
                )
            )
            if previous_supports_tail_date:
                tail_boundary = "document-tail-date"
        else:
            for candidate in range(position + 1, min(count, position + 9)):
                if not _front_semantic_item(features[candidate]):
                    continue
                candidate_item = features[candidate]
                if _attachment_page_like(candidate_item) and _all_tail_bridge(
                    features, position + 1, candidate - 1
                ):
                    tail_boundary = "following-attachment-page"
                    break
                if (
                    candidate_item.attachment_note_match
                    and _all_tail_bridge(features, position + 1, candidate - 1)
                    and (
                        _attachment_note_body(candidate_item)
                        or _has_tail_after(features, candidate)
                    )
                ):
                    tail_boundary = "following-attachment-note"
                    break
                if not _tail_bridge_item(candidate_item):
                    break
        if tail_boundary:
            signature_date_reasons[position] = (
                "signature-tail-context",
                "date-shape",
                tail_boundary,
            )

    attachment_note_reasons: list[tuple[str, ...]] = [()] * count
    attachment_item_reasons: list[tuple[str, ...]] = [()] * count
    active_note = False
    for position, item in enumerate(features):
        if item.attachment_note_match:
            next_position = _next_semantic_position(features, position + 1)
            next_item = features[next_position] if next_position is not None else None
            previous_position = _previous_semantic_position(features, position - 1)
            previous_item = features[previous_position] if previous_position is not None else None
            body = _attachment_note_body(item)
            next_is_item = bool(next_item and _attachment_item_like(next_item))
            previous_signature_tail = bool(
                previous_item is not None
                and (_signature_date_like(previous_item) or _signature_org_shape(previous_item))
            )
            has_body = bool(body)
            has_tail = (
                next_is_item or _has_tail_after(features, position) or previous_signature_tail
            )
            if (
                _has_previous_body(features, body_start, position)
                and has_tail
                and (has_body or next_is_item)
            ):
                evidence = [
                    "attachment-tail-context",
                    "inside-body-region",
                ]
                if previous_signature_tail:
                    evidence.append("near-signature-tail")
                if next_is_item or _has_tail_after(features, position):
                    evidence.append("following-attachment-or-tail")
                attachment_note_reasons[position] = tuple(evidence)
                active_note = True
            else:
                active_note = False
            continue
        if active_note and _attachment_item_like(item):
            attachment_item_reasons[position] = (
                "attachment-note-item-context",
                "previous-attachment-note",
            )
            continue
        if _attachment_item_like(item):
            note_position = None
            for candidate in range(position - 1, max(-1, position - 12), -1):
                if not _front_semantic_item(features[candidate]):
                    continue
                if features[candidate].attachment_note_match and _all_tail_bridge(
                    features, candidate + 1, position - 1
                ):
                    note_position = candidate
                    break
                if not _tail_bridge_item(features[candidate]):
                    break
            if note_position is not None:
                attachment_item_reasons[position] = (
                    "attachment-note-item-context",
                    "previous-attachment-note",
                    "tail-structure-bridge",
                )
                continue
        if item.compact_text and not _attachment_item_like(item):
            active_note = False

    strong_body_positions: list[int] = []
    for position, item in enumerate(features):
        if not item.compact_text:
            continue
        if position in front_positions:
            continue
        if front_metadata_kinds[position] is not None:
            continue
        if title_scores[position] >= 0.35:
            continue
        if item.dispatch_number_match or item.date_match:
            continue
        if item.heading_shape_level is not None or item.native_numbering_present or bool(item.numbering_prefix):
            continue
        if item.recipient_match or _front_recipient_line(item) or item.colon_standalone_addressing:
            continue
        if item.key_value_label or item.colon_key_value_candidate:
            continue
        if item.attachment_note_match or attachment_item_reasons[position] or attachment_note_reasons[position]:
            continue
        if signature_org_reasons[position] or signature_date_reasons[position]:
            continue
        if item.is_centered:
            continue
        if not _body_like(item) or item.text_length < 12:
            continue
        strong_body_positions.append(position)

    total_count = count
    font_counts: dict[str, int] = {}
    alignment_counts: dict[str, int] = {}
    for item in features:
        if item.dominant_font_name:
            font_counts[item.dominant_font_name] = font_counts.get(item.dominant_font_name, 0) + 1
        if item.alignment:
            alignment_counts[item.alignment] = alignment_counts.get(item.alignment, 0) + 1

    if len(strong_body_positions) < 3:
        format_baseline = PhysicalFormatBaseline(
            status="weak",
            sample_count=len(strong_body_positions),
            font_counts=font_counts,
            alignment_counts=alignment_counts,
        )
        format_evidences = tuple(
            PhysicalParagraphEvidence(evidence=("format-baseline-weak",))
            for _ in range(total_count)
        )
    else:
        body_fonts = [
            features[p].dominant_font_name
            for p in strong_body_positions
            if features[p].dominant_font_name
        ]
        body_font = max(set(body_fonts), key=body_fonts.count) if body_fonts else ""
        body_sizes = [
            features[p].weighted_font_size or features[p].font_size_pt
            for p in strong_body_positions
            if (features[p].weighted_font_size or features[p].font_size_pt)
        ]
        body_size_pt = median(body_sizes) if body_sizes else None
        body_indents = [
            features[p].first_line_indent
            for p in strong_body_positions
            if features[p].first_line_indent_known
        ]
        body_indent_known = len(body_indents) > 0
        body_indent = median(body_indents) if body_indents else 0.0
        body_bolds = [features[p].bold_char_ratio for p in strong_body_positions]
        body_bold_ratio = median(body_bolds) if body_bolds else 0.0
        body_aligns = [features[p].alignment for p in strong_body_positions if features[p].alignment]
        body_alignment = max(set(body_aligns), key=body_aligns.count) if body_aligns else ""

        format_baseline = PhysicalFormatBaseline(
            status="normal",
            body_font=body_font,
            body_size_pt=body_size_pt,
            body_indent=body_indent,
            body_indent_known=body_indent_known,
            body_bold_ratio=body_bold_ratio,
            body_alignment=body_alignment,
            sample_count=len(strong_body_positions),
            body_indent_sample_count=len(body_indents),
            font_counts=font_counts,
            alignment_counts=alignment_counts,
        )

        ev_list: list[PhysicalParagraphEvidence] = []
        for position, item in enumerate(features):
            ev_tokens: list[str] = []
            font_diff = False
            if body_font and item.dominant_font_name and item.dominant_font_name != body_font:
                font_diff = True
                ev_tokens.append("font-differs-from-body")
                if any(hf in item.dominant_font_name for hf in ("黑体", "楷体", "小标宋", "标宋")):
                    ev_tokens.append("heading-font-name-weak")
            font_rarity = 0.0
            if total_count >= 5 and item.dominant_font_name:
                cnt = font_counts.get(item.dominant_font_name, 0)
                font_rarity = 1.0 - (cnt / total_count)
                if cnt / total_count <= 0.15:
                    ev_tokens.append("font-rarity-high")
            size_contrast = 0.0
            curr_size = item.weighted_font_size or item.font_size_pt
            if body_size_pt and curr_size:
                size_contrast = curr_size - body_size_pt
                if size_contrast >= 0.8:
                    ev_tokens.append("size-larger-than-body")
                elif size_contrast <= -0.8:
                    ev_tokens.append("size-smaller-than-body")
            bold_contrast = 0.0
            if body_bold_ratio <= 0.2 and item.bold_char_ratio >= 0.7:
                bold_contrast = item.bold_char_ratio - body_bold_ratio
                ev_tokens.append("bold-contrast-high")
            indent_contrast = 0.0
            if body_indent_known and item.first_line_indent_known:
                if body_indent >= 0.65 and item.first_line_indent < 0.25:
                    indent_contrast = body_indent - item.first_line_indent
                    ev_tokens.append("zero-indent-contrast")
                elif abs(item.first_line_indent - body_indent) >= 0.5:
                    indent_contrast = abs(item.first_line_indent - body_indent)
                    ev_tokens.append("indent-differs-from-body")
            align_rare = False
            if item.alignment and body_alignment and item.alignment != body_alignment:
                align_rare = True
                if item.alignment in {"center", "right"}:
                    ev_tokens.append(f"alignment-{item.alignment}")
            ev_list.append(
                PhysicalParagraphEvidence(
                    font_differs_from_body=font_diff,
                    font_rarity=font_rarity,
                    size_contrast_pt=size_contrast,
                    bold_contrast=bold_contrast,
                    indent_contrast=indent_contrast,
                    alignment_rare=align_rare,
                    evidence=tuple(ev_tokens),
                )
            )
        format_evidences = tuple(ev_list)

    heading_recovery_hints: list[HeadingRecoveryHint] = []
    for position, item in enumerate(features):
        if _context_heading_level(item) is not None:
            continue
        if (
            item.text_length > 40
            or not item.compact_text
            or item.ends_with_sentence_punctuation
            or item.date_match
            or item.recipient_match
            or item.attachment_note_match
            or _signature_org_shape(item)
            or item.key_value_label
            or item.colon_key_value_candidate
            or item.dispatch_number_match
            or position in front_positions
            or front_metadata_kinds[position] is not None
            or signature_org_reasons[position]
            or signature_date_reasons[position]
            or attachment_note_reasons[position]
            or attachment_item_reasons[position]
        ):
            continue

        ord_val, poss_level, damage_ev = parse_damaged_heading_ordinal(item)
        if ord_val is None or poss_level is None or damage_ev is None:
            continue

        matched_family = None
        for fam in families:
            if fam.level != poss_level or fam.count < 2:
                continue
            prev_members = [p for p in fam.positions if p < position]
            next_members = [p for p in fam.positions if p > position]
            if not prev_members or not next_members:
                continue
            p_prev = prev_members[-1]
            p_next = next_members[0]
            ord_prev = _numbering_ordinal(features[p_prev])
            ord_next = _numbering_ordinal(features[p_next])
            if ord_prev is None or ord_next is None:
                continue
            if ord_prev + 1 == ord_val == ord_next - 1:
                has_higher_level_between = any(
                    _context_heading_level(features[p]) is not None
                    and (_context_heading_level(features[p]) or 99) < fam.level
                    for p in range(p_prev + 1, p_next)
                    if p != position
                )
                if has_higher_level_between:
                    continue
                sib = features[p_prev]
                sib_next = features[p_next]
                sib_size = sib.weighted_font_size or sib.font_size_pt or 0.0
                cur_size = item.weighted_font_size or item.font_size_pt or 0.0
                if sib_size and cur_size and abs(cur_size - sib_size) > 1.0:
                    continue
                if (sib.is_bold or sib.bold_char_ratio >= 0.5) and not (item.is_bold or item.bold_char_ratio >= 0.5):
                    continue
                if _sibling_font_conflict(sib.dominant_font_name, item.dominant_font_name):
                    continue
                if _sibling_font_conflict(sib_next.dominant_font_name, item.dominant_font_name):
                    continue
                if _sibling_alignment_conflict(sib.alignment, item.alignment):
                    continue
                if _sibling_alignment_conflict(sib_next.alignment, item.alignment):
                    continue
                if _sibling_indent_conflict(
                    sib.first_line_indent,
                    sib.first_line_indent_known,
                    item.first_line_indent,
                    item.first_line_indent_known,
                ):
                    continue
                if _sibling_indent_conflict(
                    sib_next.first_line_indent,
                    sib_next.first_line_indent_known,
                    item.first_line_indent,
                    item.first_line_indent_known,
                ):
                    continue
                matched_family = fam
                break

        if matched_family is None:
            continue

        next_pos = _next_semantic_position(features, position + 1)
        if next_pos is None:
            continue
        next_item = features[next_pos]
        next_lvl = _context_heading_level(next_item)
        has_support = _body_like(next_item) or (next_lvl is not None and next_lvl > poss_level)
        if not has_support:
            continue

        evs = [
            f"numbered-heading-level-{poss_level}",
            damage_ev,
            "heading-recovery-sequence-filled",
            "sibling-format-matched",
            "following-body-or-heading",
        ]
        heading_recovery_hints.append(
            HeadingRecoveryHint(
                position=position,
                level=poss_level,
                ordinal=ord_val,
                damage_evidence=damage_ev,
                evidences=tuple(evs),
            )
        )

    region_evidences = infer_document_regions(
        features,
        body_start=body_start,
        front_positions=tuple(front_positions),
        attachment_notes=tuple(attachment_note_reasons),
        signature_orgs=tuple(signature_org_reasons),
        signature_dates=tuple(signature_date_reasons),
    )
    return DocumentContext(
        tuple(front_positions),
        tuple(title_scores),
        tuple(title_reasons),
        body_start,
        body_reason,
        front_scan_reason,
        front_soft_threshold_exceeded,
        _FRONT_SCAN_SOFT_THRESHOLD,
        families,
        tuple(heading_reasons),
        tuple(front_metadata_kinds),
        tuple(attachment_note_reasons),
        tuple(attachment_item_reasons),
        tuple(signature_date_reasons),
        tuple(signature_org_reasons),
        format_baseline,
        tuple(format_evidences),
        tuple(heading_recovery_hints),
        front_line_evidences=front_line_evidences,
        region_evidences=region_evidences,
    )
