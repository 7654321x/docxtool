"""Semantic and document-front candidate providers."""

from __future__ import annotations

import re

from docxtool.document.text.front_matter import is_meeting_agenda_material_marker

from ..colon import is_standalone_addressing_text
from ..model import ParagraphType, SectionKind
from .base import Candidate


_OPENING_SPEECH_TITLE_RE = re.compile(r"^(?:[一二三四五六七八九十]+、)?在[\u4e00-\u9fffA-Za-z0-9（）()、，,.·\-]{3,70}(?:上)?的?讲话$")


class SemanticCandidateProvider:
    name = "semantic"

    def propose(self, block, features, context):
        result = []
        is_opening_speech = bool(_OPENING_SPEECH_TITLE_RE.fullmatch(features.compact_text))
        global_context = context.document_context
        score = global_context.title_score(context.index)
        reasons = global_context.title_reasons(context.index)
        follows_dispatch_continuation = (
            context.previous_type == ParagraphType.DISPATCH_NUMBER
            and str(features.legacy_type_id or "") == "title_cont"
        )
        title_context_is_supported = bool(
            is_opening_speech
            or "first-visible-line" in reasons
            or any(reason.startswith("following-") for reason in reasons)
            or "previous-front-metadata-context" in reasons
        )
        if (
            (score >= 0.44 and title_context_is_supported or is_opening_speech)
            and not follows_dispatch_continuation
        ):
            score = max(score, 0.98 if is_opening_speech else 0.0)
            result.append(Candidate(ParagraphType.MAIN_TITLE, score, self.name, reasons or ("opening-speech-title",), section_hint=SectionKind.HEADER))
        line_evidence = global_context.front_line_evidence(context.index)
        has_strong_front_metadata = (
            line_evidence is not None
            and (
                line_evidence.role_person_score >= 0.55
                or line_evidence.date_meta_score >= 0.50
                or "meeting-title-shape" in line_evidence.evidence
                or "role-person-pair" in line_evidence.evidence
                or line_evidence.metadata_score >= 0.55
            )
        )
        if (
            not context.boundary_before
            and context.previous_type in {ParagraphType.MAIN_TITLE, ParagraphType.TITLE_CONTINUATION}
            and context.index in global_context.front_positions
            and score >= 0.48
            and not has_strong_front_metadata
        ):
            result.append(Candidate(ParagraphType.TITLE_CONTINUATION, max(0.86, min(0.95, score + 0.20)), self.name, ("front-title-continuation",), section_hint=SectionKind.HEADER))
        return result


class FrontMatterMetadataCandidateProvider:
    """Emit competing soft candidates for metadata in the document head."""

    name = "front-metadata"

    def propose(self, block, features, context):
        global_context = context.document_context
        if global_context is None or not global_context.before_body(context.index):
            return []
        kind = global_context.front_metadata_kind(context.index)
        line_evidence = global_context.front_line_evidence(context.index)
        if line_evidence is None:
            return []
        semantic_evidence = tuple(line_evidence.evidence)
        front_context_evidence = ("front-metadata", "front-before-body", *semantic_evidence)
        # ``front_metadata_kind`` is retained as a compatibility/diagnostic
        # hint.  It can rescue an older structural shape, but it never selects
        # the only candidate; the independent scores below still compete in
        # the existing Beam.
        role_score = line_evidence.role_person_score
        date_score = line_evidence.date_meta_score
        organization_score = line_evidence.organization_score
        location_score = line_evidence.location_score
        author_compatibility_score = 0.0
        compatibility_evidence: tuple[str, ...] = ()
        if kind == "role_name":
            role_score = max(role_score, 0.56)
            compatibility_evidence = ("compatibility-role-name-kind",)
        elif kind == "date_line":
            date_score = max(date_score, 0.56)
            compatibility_evidence = ("compatibility-date-kind",)
        elif kind == "author_line":
            author_compatibility_score = 0.44
            compatibility_evidence = ("compatibility-author-kind",)

        result: list[Candidate] = []

        if role_score >= 0.48:
            result.append(Candidate(
                ParagraphType.ROLE_NAME,
                min(0.94, max(0.52, 0.52 + role_score * 0.50)),
                self.name,
                (
                    "front-role-soft-score",
                    "front-role-name-shape",
                    *compatibility_evidence,
                    *front_context_evidence,
                ),
                section_hint=SectionKind.HEADER,
            ))
        if date_score >= 0.48:
            result.append(Candidate(
                ParagraphType.DATE_LINE,
                min(0.92, max(0.52, 0.52 + date_score * 0.50)),
                self.name,
                (
                    "front-date-soft-score",
                    "front-date-shape",
                    *compatibility_evidence,
                    *front_context_evidence,
                ),
                section_hint=SectionKind.HEADER,
            ))
        # A date/time/location compound remains a date line.  Standalone
        # high-confidence locations reuse AUTHOR_LINE as the compatible
        # rendering contract while still retaining LOCATION diagnostics.
        independent_location_score = location_score if date_score < 0.48 else 0.0
        meeting_title_shape = "meeting-title-shape" in semantic_evidence
        author_score = 0.0 if meeting_title_shape else max(
            organization_score,
            independent_location_score,
            author_compatibility_score,
        )
        if author_score >= 0.42:
            author_evidence: list[str] = []
            if organization_score >= 0.42:
                author_evidence.extend((
                    "front-organization-soft-score",
                    "front-organization-shape",
                ))
            if independent_location_score >= 0.52:
                author_evidence.extend((
                    "front-location-soft-score",
                    "front-location-shape",
                ))
            result.append(Candidate(
                ParagraphType.AUTHOR_LINE,
                min(0.86, max(0.52, 0.52 + author_score * 0.50)),
                self.name,
                (
                    *author_evidence,
                    *compatibility_evidence,
                    *front_context_evidence,
                ),
                section_hint=SectionKind.HEADER,
            ))
        if kind == "location_line" and line_evidence.meeting_occasion_score >= 0.70:
            result.append(Candidate(
                ParagraphType.MEETING_OCCASION,
                0.98,
                self.name,
                ("front-meeting-occasion", "meeting-occasion-shape", *front_context_evidence),
                section_hint=SectionKind.HEADER,
            ))
        if kind == "meeting_title_meta":
            is_agenda_marker = is_meeting_agenda_material_marker(features.raw_text)
            result.append(Candidate(
                ParagraphType.MEETING_TITLE_META,
                1.0 if is_agenda_marker else 0.97,
                self.name,
                ("front-meeting-title-metadata", *front_context_evidence,
                 *((("agenda-material-marker",) if is_agenda_marker else ()))),
                hard=is_agenda_marker,
                section_hint=SectionKind.HEADER,
            ))
        return result


class SourceListNumberingCandidateProvider:
    """Preserve short Word list headings with visual or parent-child support."""

    name = "source-list-numbering"

    def propose(self, block, features, context):
        if features.native_numbering_level is not None:
            return []
        if features.heading_shape_level is not None:
            return []
        source_features = getattr(block.raw_reference, "features", None)
        marker = str(
            getattr(source_features, "segment_numbering_features", "")
            or getattr(source_features, "numbering_prefix", "")
            or ""
        )
        match = re.fullmatch(r"@lvl_(\d+)", marker)
        if match is None:
            return []
        source_level = int(match.group(1))
        following_evidence = (
            set(context.document_context.heading_reasons(context.index + 1))
            if source_level == 0 and context.document_context is not None
            else set()
        )
        parent_of_following_heading2 = {
            "numbered-heading-level-2",
            "missing-parent-heading",
        } <= following_evidence
        bold_heading = features.is_bold or features.bold_char_ratio >= 0.65
        if (
            features.text_length > 40
            or features.key_value_label
            or features.date_match
            or features.attachment_note_match
            or is_standalone_addressing_text(features.normalized_text)
            or not (bold_heading or parent_of_following_heading2)
        ):
            return []
        level = 1 if parent_of_following_heading2 else min(source_level + 2, 4)
        evidence = [f"source-word-list-level-{source_level}"]
        if bold_heading:
            evidence.append("short-bold-list-heading")
        if parent_of_following_heading2:
            evidence.append("parent-of-following-heading2")
        paragraph_type = {
            1: ParagraphType.HEADING_1,
            2: ParagraphType.HEADING_2,
            3: ParagraphType.HEADING_3,
            4: ParagraphType.HEADING_4,
        }[level]
        return [Candidate(
            paragraph_type,
            1.0,
            self.name,
            tuple(evidence),
            hard=True,
            section_hint=SectionKind.BODY,
            heading_level=level,
        )]
