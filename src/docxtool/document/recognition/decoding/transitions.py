"""Beam transition scoring and structural vetoes."""

from __future__ import annotations

import re

from ..candidates import Candidate
from ..features import DocumentBlock, ends_with_unicode_punctuation
from ..model import DocumentMode, ParagraphType, SectionKind
from .candidate_selection import _MEETING_LABELS
from .model import MAIN_TITLE_BLOCK_TYPES, _Context


def _transition(
    previous: ParagraphType | None,
    current: Candidate,
    previous_section: SectionKind | None,
    mode: DocumentMode,
    boundary_before: bool,
    front_line_evidence=None,
) -> float:
    if boundary_before and current.paragraph_type == ParagraphType.TITLE_CONTINUATION:
        return -0.35
    if current.paragraph_type == ParagraphType.TITLE_CONTINUATION and front_line_evidence is not None:
        entity_kinds = {entity.kind for entity in front_line_evidence.entities}
        strong_role_shape = (
            front_line_evidence.role_person_score >= 0.62
            or (
                "role-person-pair" in front_line_evidence.evidence
                and {"POSITION", "PERSON"} <= entity_kinds
            )
            or "organization-person-pair" in front_line_evidence.evidence
            or any(
                "bare-person-shape" in entity.evidence
                for entity in front_line_evidence.entities
                if entity.kind == "PERSON"
            )
        )
        strong_date_shape = front_line_evidence.date_meta_score >= 0.52
        strong_location_shape = (
            front_line_evidence.location_score >= 0.52
            and front_line_evidence.date_meta_score < 0.48
        )
        meeting_shape = any(
            marker in front_line_evidence.evidence
            for marker in ("meeting-title-shape", "meeting-occasion-shape")
        )
        if strong_role_shape or strong_date_shape or strong_location_shape or meeting_shape:
            # Keep the title-continuation candidate in the Beam, but make a
            # strong independent metadata shape compete fairly with the
            # inherited title transition bonus.
            return -0.30
    if (
        current.paragraph_type == ParagraphType.MAIN_TITLE
        and front_line_evidence is not None
        and front_line_evidence.organization_score >= 0.55
        and front_line_evidence.title_score < 0.42
    ):
        # A strong organization shape may be the first line of a metadata
        # block.  Keep MAIN_TITLE available as a soft alternative, but do not
        # let its opening-path bonus outrank the organization candidate.
        return -0.45
    if previous == ParagraphType.MAIN_TITLE and current.paragraph_type == ParagraphType.TITLE_CONTINUATION:
        return 0.18
    if previous == ParagraphType.DISPATCH_NUMBER and current.paragraph_type == ParagraphType.TITLE_CONTINUATION:
        # Some official documents place the dispatch number before the
        # remaining title lines.  Keep this as a soft continuity preference;
        # it must not turn front metadata order into a hard grammar.
        return 0.24
    if previous == ParagraphType.TITLE_CONTINUATION and current.paragraph_type == ParagraphType.DISPATCH_NUMBER:
        return 0.3
    if previous in {ParagraphType.SIGNATURE_DATE, ParagraphType.SIGNATURE_ORG} and current.paragraph_type == ParagraphType.EMBEDDED_DOCUMENT_TITLE:
        return 0.2
    if current.paragraph_type == ParagraphType.EMBEDDED_DOCUMENT_TITLE and "following-chapter" in current.evidence:
        return 0.24
    if current.paragraph_type == ParagraphType.MEETING_META and previous in {ParagraphType.HEADING_1, ParagraphType.HEADING_2}:
        return 0.05
    if previous_section == SectionKind.SIGNATURE and current.section_hint == SectionKind.BODY:
        return -0.08
    if previous_section in {SectionKind.BODY, SectionKind.SIGNATURE, SectionKind.ATTACHMENT_NOTE, SectionKind.ATTACHMENT_BODY} and current.section_hint in {SectionKind.HEADER, SectionKind.DISPATCH_META}:
        # Front metadata may appear in any order.  The only strong ordering
        # tendency is that a body should not reopen a header metadata block.
        if "front-metadata" in current.evidence:
            if "front-before-body" in current.evidence:
                return 0.0
            return -0.60
        if "front-position" in current.evidence:
            return 0.0
        return -0.40
    if (
        current.section_hint == SectionKind.HEADER
        and "front-position" in current.evidence
    ):
        return 0.0
    if mode == DocumentMode.MEETING_MINUTES and current.paragraph_type == ParagraphType.MEETING_META:
        return 0.04
    return 0.0


def _hard_veto(candidate: Candidate, features, mode: DocumentMode, context: _Context, block: DocumentBlock) -> bool:
    # A standalone agenda-material header cannot be a preceding main title.
    if (
        candidate.paragraph_type == ParagraphType.TITLE_CONTINUATION
        and context.previous_type == ParagraphType.MEETING_TITLE_META
        and not context.main_title_started
    ):
        return True
    # A proved prose/heading boundary closes front-recipient evidence from
    # the structural rule and core classifier. Legacy/standalone/inline
    # salutation rules remain valid in the body but share the same RECIPIENT
    # semantic type.
    if (
        candidate.paragraph_type == ParagraphType.RECIPIENT
        and any(marker in candidate.evidence for marker in ("front-recipient", "core-classifier"))
        and context.document_context is not None
        and context.document_context.body_start_reason in {
            "body-paragraph", "numbered-heading-after-front"
        }
        and not context.document_context.before_body(context.index)
    ):
        return True
    # Structural facts veto visually plausible headings before scoring.
    if (
        candidate.paragraph_type in MAIN_TITLE_BLOCK_TYPES
        and context.main_title_closed
    ):
        return True
    if (
        candidate.paragraph_type == ParagraphType.MAIN_TITLE
        and context.main_title_started
    ):
        return True
    if (
        candidate.paragraph_type == ParagraphType.TITLE2
        and ends_with_unicode_punctuation(features.compact_text)
    ):
        return True
    if features.dispatch_number_match:
        after_body = (
            context.document_context is not None
            and context.document_context.after_proved_body_start(context.index)
        )
        if after_body:
            if candidate.paragraph_type == ParagraphType.DISPATCH_NUMBER:
                return True
        elif candidate.paragraph_type != ParagraphType.DISPATCH_NUMBER:
            return True
    if features.date_match and candidate.paragraph_type == ParagraphType.TITLE_CONTINUATION:
        return True
    if features.recipient_match and candidate.paragraph_type == ParagraphType.TITLE_CONTINUATION:
        return True
    if (
        candidate.paragraph_type in MAIN_TITLE_BLOCK_TYPES
        and context.document_context is not None
        and not context.document_context.before_body(context.index)
        and not (
            candidate.paragraph_type == ParagraphType.MAIN_TITLE
            and not context.main_title_started
            and not context.previous_types
        )
    ):
        return True
    if (
        features.key_value_label in _MEETING_LABELS
        and not features.numbered_heading2_colon_inline_body
        and candidate.paragraph_type in {
            ParagraphType.HEADING_1, ParagraphType.HEADING_2,
            ParagraphType.HEADING_3, ParagraphType.HEADING_4,
        }
    ):
        return True
    heading_levels = {
        ParagraphType.HEADING_1: 1,
        ParagraphType.HEADING_2: 2,
        ParagraphType.HEADING_3: 3,
        ParagraphType.HEADING_4: 4,
    }
    previous_level = heading_levels.get(context.previous_type)
    current_level = heading_levels.get(candidate.paragraph_type)
    if current_level is not None and (
        features.date_match
        or features.attachment_note_match
        or features.recipient_match
        or (features.key_value_label and not features.numbered_heading2_colon_inline_body)
        or (
            features.colon_explanatory_body
            and not features.numbered_heading2_colon_inline_body
        )
        or features.native_numbering_body_list
        or re.fullmatch(
            r"附件[0-9一二三四五六七八九十百千]*",
            features.compact_text,
        )
    ):
        return True
    # Explicit numbering survives a missing parent; document context and review
    # report that conflict without changing the source heading level.
    if (
        previous_level is not None
        and current_level is not None
        and current_level > previous_level + 1
        # A visual ``（1）`` shape is not sufficient evidence to skip two
        # heading levels.  Native Word numbering is the canonical exception:
        # it carries an explicit level/source that can establish the outline.
        and not (
            features.native_numbering_present
            and features.native_numbering_level == current_level
            and bool(features.native_numbering_level_source)
        )
        and current_level >= 4
    ):
        return True
    if (
        context.previous_type in {ParagraphType.ATTACHMENT_NOTE, ParagraphType.ATTACHMENT_NOTE_ITEM}
        and features.numbering_prefix
        and candidate.paragraph_type in heading_levels
    ):
        return True
    return False
