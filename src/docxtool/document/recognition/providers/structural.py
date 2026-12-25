"""Structural candidate provider."""

from __future__ import annotations

import re

from ...text.dates import is_standalone_date_line
from ..signature import has_signature_org_shape
from ..colon import is_standalone_addressing_text
from ..model import ParagraphType, SectionKind
from .base import Candidate, _body_like_candidate, _glossary_context_active


_ATTACHMENT_PAGE_MARK_RE = re.compile(r"^附件\s*[0-9一二三四五六七八九十百千]*$")


def _attachment_title_line(features):
    return bool(
        features.compact_text and features.text_length <= 40
        and "\n" not in features.raw_text and "\r" not in features.raw_text
        and not features.contains_colon and not features.ends_with_sentence_punctuation
        and features.heading_shape_level is None
        and not _ATTACHMENT_PAGE_MARK_RE.fullmatch(features.compact_text)
    )


def _attachment_context(block, context):
    if getattr(context, "previous_in_flow", None) == ParagraphType.SIGNATURE_DATE:
        return ParagraphType.SIGNATURE_DATE
    # Strict mode preserves empty physical paragraphs, unlike preview. Skip
    # only such separators in the Beam history, never replace text or indexes.
    blanks = block.preceding_blank_count
    if not blanks:
        return context.previous_type
    return context.previous_types[-blanks - 1] if blanks < len(context.previous_types) else None


class StructuralCandidateProvider:
    name = "structural"

    def propose(self, block, features, context):
        result = []
        if block.kind == "caption":
            return [Candidate(ParagraphType.CAPTION, 1.0, self.name, ("object-caption",), hard=True, section_hint=SectionKind.BODY)]
        if (features.style_name.strip().casefold() == "docxtool body"
                and not features.native_numbering_present
                and features.numbering_prefix):
            # After native numbering is converted to literal characters,
            # keep the explicit BODY semantic role across re-imports.
            # The number text alone must not promote this list to a heading.
            result.append(Candidate(
                ParagraphType.BODY, 0.98, self.name,
                ("docxtool-text-numbered-body",),
                hard=True, section_hint=SectionKind.BODY,
            ))
        if features.native_numbering_body_list:
            # The native-list context has already established a body list,
            # including its manually numbered descendants. The Beam vetoes
            # numbered headings here; emit a positive BODY candidate as well
            # so that a rendered Docxtool Body style (not Word "Normal") can
            # round-trip without exhausting all valid candidates.
            result.append(Candidate(
                ParagraphType.BODY, 0.98, self.name,
                ("native-numbered-body-list",),
                hard=True, section_hint=SectionKind.BODY,
            ))
        if features.compact_text.startswith(("图", "表")):
            marker = features.compact_text[1:]
            if marker and marker[0] in "0123456789一二三四五六七八九十百":
                return [Candidate(
                    ParagraphType.BODY,
                    1.0,
                    self.name,
                    ("unbound-caption-like-body",),
                    hard=True,
                    section_hint=SectionKind.BODY,
                )]
        if features.dispatch_number_match:
            if context.document_context is not None and context.document_context.after_proved_body_start(context.index):
                result.append(Candidate(
                    ParagraphType.BODY, 0.98, self.name,
                    ("dispatch-number-after-body",), section_hint=SectionKind.BODY,
                ))
            else:
                result.append(Candidate(ParagraphType.DISPATCH_NUMBER, 1.0, self.name, ("dispatch-number",), hard=True, section_hint=SectionKind.DISPATCH_META))
        previous_attachment = _attachment_context(block, context)
        following = tuple(item for item in context.following_features if item.compact_text)
        if (
            _ATTACHMENT_PAGE_MARK_RE.fullmatch(features.normalized_text)
            and "\n" not in features.raw_text and "\r" not in features.raw_text
            and not features.native_numbering_present
            and (
                previous_attachment in {
                    ParagraphType.ATTACHMENT_NOTE, ParagraphType.ATTACHMENT_NOTE_ITEM,
                    ParagraphType.SIGNATURE_DATE, ParagraphType.ATTACHMENT_TITLE,
                    ParagraphType.ATTACHMENT_BODY,
                }
                or block.page_break_before or block.follows_page_boundary
                or features.style_name.casefold() == "docxtool attachment mark"
                or (block.index == block.preceding_blank_count and following
                    and _attachment_title_line(following[0]))
            )
        ):
            evidence = ("attachment-page-boundary",)
            if block.follows_page_boundary:
                evidence += ("attachment-existing-page-boundary",)
            elif block.index == block.preceding_blank_count:
                evidence += ("attachment-document-start",)
            result.append(Candidate(
                ParagraphType.ATTACHMENT_PAGE_MARK,
                1.0,
                self.name,
                evidence,
                hard=True,
                section_hint=SectionKind.ATTACHMENT_BODY,
            ))
        if previous_attachment == ParagraphType.ATTACHMENT_PAGE_MARK and _attachment_title_line(features):
            result.append(Candidate(
                ParagraphType.ATTACHMENT_TITLE,
                0.98,
                self.name,
                ("after-attachment-page-mark",),
                hard=True,
                section_hint=SectionKind.ATTACHMENT_BODY,
            ))
        elif (
            previous_attachment == ParagraphType.ATTACHMENT_PAGE_MARK
            and features.compact_text
        ):
            result.append(Candidate(
                ParagraphType.ATTACHMENT_BODY,
                0.97,
                self.name,
                ("after-attachment-page-mark-body",),
                hard=True,
                section_hint=SectionKind.ATTACHMENT_BODY,
            ))
        if (
            previous_attachment in {
                ParagraphType.ATTACHMENT_TITLE,
                ParagraphType.ATTACHMENT_BODY,
            }
            and features.compact_text
            and not _ATTACHMENT_PAGE_MARK_RE.fullmatch(features.compact_text)
        ):
            result.append(Candidate(
                ParagraphType.ATTACHMENT_BODY,
                1.0,
                self.name,
                ("inside-attachment-body",),
                hard=True,
                section_hint=SectionKind.ATTACHMENT_BODY,
            ))
        if (
            context.document_context is not None
            and not context.document_context.before_body(context.index)
            and context.previous_type in {
                ParagraphType.BODY, ParagraphType.HEADING_1,
                ParagraphType.HEADING_2, ParagraphType.HEADING_3,
                ParagraphType.HEADING_4,
            }
            and has_signature_org_shape(features.compact_text, max_length=30)
            and not context.document_context.signature_org_reasons(context.index)
            and len(following) == 1
            and is_standalone_date_line(following[0].compact_text)
        ):
            # The short-body case may not produce whole-document tail
            # evidence. A complete date at the document end gives a bounded
            # positive agency candidate instead of guessing from a suffix.
            result.append(Candidate(
                ParagraphType.SIGNATURE_ORG, 0.98, self.name,
                ("terminal-agency-date-pair", "standalone-date-shape"),
                hard=True, section_hint=SectionKind.SIGNATURE,
            ))
        signature_date_evidence = (
            context.document_context.signature_date_reasons(context.index)
            if context.document_context is not None else ()
        )
        if signature_date_evidence:
            result.append(Candidate(
                ParagraphType.SIGNATURE_DATE,
                0.97,
                self.name,
                signature_date_evidence,
                hard=True,
                section_hint=SectionKind.SIGNATURE,
            ))
        elif (
            is_standalone_date_line(features.compact_text)
            and (context.previous_type == ParagraphType.SIGNATURE_ORG
                 or getattr(context, "previous_in_flow", None) == ParagraphType.SIGNATURE_ORG)
            and context.document_context is not None
            and not context.document_context.before_body(context.index)
        ):
            # A verified standalone date immediately following a selected
            # signature agency is a signature-date candidate even when the
            # preceding body is too short for whole-document tail evidence.
            # Do not promote isolated/front-matter dates or generic prose.
            result.append(Candidate(
                ParagraphType.SIGNATURE_DATE,
                0.98,
                self.name,
                ("after-recognized-signature-org", "standalone-date-shape"),
                hard=True,
                section_hint=SectionKind.SIGNATURE,
            ))
        elif features.date_match:
            result.append(Candidate(
                ParagraphType.BODY,
                0.76,
                self.name,
                ("date-without-signature-context",),
                section_hint=SectionKind.BODY,
            ))
        signature_evidence = (
            context.document_context.signature_org_reasons(context.index)
            if context.document_context is not None else ()
        )
        if signature_evidence:
            result.append(Candidate(
                ParagraphType.SIGNATURE_ORG,
                0.97,
                self.name,
                signature_evidence,
                hard=True,
                section_hint=SectionKind.SIGNATURE,
            ))
        if is_standalone_addressing_text(features.normalized_text):
            result.append(Candidate(
                ParagraphType.RECIPIENT,
                0.99,
                self.name,
                ("standalone-addressing",),
                hard=True,
                section_hint=SectionKind.RECIPIENT,
            ))
        if features.colon_inline_addressing_body:
            result.append(Candidate(
                ParagraphType.RECIPIENT,
                0.98,
                self.name,
                ("inline-addressing-boundary",),
                section_hint=SectionKind.RECIPIENT,
            ))
        elif (
            features.recipient_match
            and context.document_context is not None
            and (
                context.index == 0
                or context.document_context.before_body(context.index)
                or context.index in context.document_context.front_positions
            )
        ):
            result.append(Candidate(ParagraphType.RECIPIENT, 0.95, self.name, ("front-recipient",), hard=True, section_hint=SectionKind.RECIPIENT))
        if (
            (
                features.colon_explanatory_body
                and not features.numbered_heading2_colon_inline_body
                and not _glossary_context_active(context)
            )
            or (
                features.colon_body_label_candidate
                and context.document_context is not None
                and not context.document_context.before_body(context.index)
            )
        ):
            result.append(Candidate(
                ParagraphType.BODY,
                0.98,
                self.name,
                ("colon-explanatory-body" if features.colon_explanatory_body else "body-organization-label",),
                hard=True,
                section_hint=SectionKind.BODY,
            ))
        if features.attachment_note_match:
            attachment_evidence = (
                context.document_context.attachment_note_reasons(context.index)
                if context.document_context is not None else ()
            )
            if attachment_evidence:
                result.append(Candidate(
                    ParagraphType.ATTACHMENT_NOTE,
                    0.98,
                    self.name,
                    attachment_evidence,
                    hard=True,
                    section_hint=SectionKind.ATTACHMENT_NOTE,
                ))
            else:
                result.append(Candidate(
                    ParagraphType.ATTACHMENT_NOTE,
                    0.52,
                    self.name,
                    ("attachment-keyword-unverified-context",),
                    section_hint=SectionKind.ATTACHMENT_NOTE,
                ))
                result.append(Candidate(
                    ParagraphType.BODY,
                    0.94,
                    self.name,
                    ("attachment-keyword-without-tail-context",),
                    hard=True,
                    section_hint=SectionKind.BODY,
                ))
        attachment_item_evidence = (
            context.document_context.attachment_item_reasons(context.index)
            if context.document_context is not None else ()
        )
        if attachment_item_evidence:
            result.append(Candidate(
                ParagraphType.ATTACHMENT_NOTE_ITEM,
                0.97,
                self.name,
                attachment_item_evidence,
                hard=True,
                section_hint=SectionKind.ATTACHMENT_NOTE,
            ))
        title_reasons = (
            context.document_context.title_reasons(context.index)
            if context.document_context is not None else ()
        )
        complete_long_front_title = bool(
            context.document_context is not None
            and context.document_context.before_body(context.index)
            and features.compact_text.startswith("关于")
            and not features.ends_with_sentence_punctuation
            and "first-visible-line" in title_reasons
            and "document-type-title-suffix" in title_reasons
        )
        # Length alone is not prose evidence for a complete front-matter
        # “关于……，……的建议” heading. Keep the legacy BODY alternative in the
        # decoder; only suppress this additional length-based BODY boost.
        if _body_like_candidate(features) and not complete_long_front_title:
            result.append(Candidate(
                ParagraphType.BODY,
                0.82,
                self.name,
                ("body-prose-shape",),
                section_hint=SectionKind.BODY,
            ))
        return result
