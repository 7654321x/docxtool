"""Generic body-region structure providers."""

from __future__ import annotations

from ..features import ends_with_unicode_punctuation
from ..model import DocumentMode, ParagraphType, SectionKind
from .base import Candidate, _glossary_context_active


_ANNUAL_REVIEW_PREFIXES = ("一年来，", "一年来,", "五年来，", "五年来,")


def _looks_like_glossary_heading(features) -> bool:
    """Return whether a short heading contains a glossary marker."""
    text = str(features.compact_text or "")
    return bool(
        text
        and len(text) <= 20
        and not features.numbering_prefix
        and not features.contains_colon
        and not features.ends_with_sentence_punctuation
        and ("名词解释" in text or "注释" in text)
    )


def _is_conventional_glossary_heading(features) -> bool:
    """Return whether text is a complete glossary section marker."""
    text = str(features.compact_text or "")
    for base in ("名词解释", "注释"):
        suffix = text[len(base):] if text.startswith(base) else ""
        if text == base or suffix in {"与说明", "及说明"}:
            return True
    return False


class Title2CandidateProvider:
    """Recognize short, unnumbered body headings in every document mode."""

    name = "body-title"

    def propose(self, block, features, context):
        previous = context.previous_in_flow
        following = context.following_in_flow
        middle_body_title = bool(
            previous == ParagraphType.BODY
            and following is not None
            and not following.heading_shape_level
            and (
                following.text_length >= 34
                or (
                    following.ends_with_sentence_punctuation
                    and following.text_length >= 12
                )
            )
        )
        before_body = (
            context.document_context is not None
            and context.document_context.before_body(context.index)
        )
        front_title_candidate = (
            before_body
            and previous in {
                ParagraphType.MAIN_TITLE,
                ParagraphType.TITLE_CONTINUATION,
            }
        )
        if previous not in {
            ParagraphType.BODY,
            ParagraphType.RECIPIENT,
            ParagraphType.HEADING_1,
            ParagraphType.HEADING_2,
            ParagraphType.HEADING_3,
            ParagraphType.HEADING_4,
            ParagraphType.TITLE2,
            ParagraphType.GLOSSARY_ITEM,
        }:
            if not front_title_candidate:
                return []
        if before_body and not front_title_candidate:
            return []
        if (
            not features.compact_text
            or features.text_length >= 28
            or features.numbering_prefix
            or features.contains_colon
            or features.ends_with_sentence_punctuation
            # An internal sentence stop followed by more text is a lead sentence
            # plus body content, not a standalone short heading. Commas and
            # enumeration punctuation remain valid in unnumbered headings.
            or any(mark in features.compact_text[:-1] for mark in "。！？!?；;")
            or ends_with_unicode_punctuation(features.compact_text)
            or features.date_match
            or features.recipient_match
            or (
                not front_title_candidate
                and not middle_body_title
                and not (features.is_bold or features.is_docxtool_style)
            )
        ):
            return []
        if front_title_candidate and context.document_context is not None:
            title_score = context.document_context.title_score(context.index)
            if (
                title_score >= 0.48
                and context.index in context.document_context.front_positions
            ):
                return []
        score = 0.64
        evidence = ["short-body-heading"]
        if front_title_candidate:
            evidence.append("front-body-position")
        if context.mode is DocumentMode.REPORT:
            score += 0.08
            evidence.append("report-mode-prior")
        if middle_body_title:
            score += 0.10
            evidence.append("middle-body-position")
        if features.is_bold or features.is_docxtool_style:
            score += 0.08
        annual_review_heading = features.compact_text.startswith(_ANNUAL_REVIEW_PREFIXES)
        if annual_review_heading:
            score = max(score, 0.94)
            evidence.append("annual-review-unnumbered-heading")
        return [Candidate(
            ParagraphType.HEADING_1 if annual_review_heading else ParagraphType.TITLE2,
            score,
            self.name,
            tuple(evidence),
            section_hint=SectionKind.BODY,
            heading_level=1 if annual_review_heading else None,
        )]


class GlossaryCandidateProvider:
    """Recognize glossary headings and colon-separated glossary items."""

    name = "glossary"

    def propose(self, block, features, context):
        before_body = (
            context.document_context is not None
            and context.document_context.before_body(context.index)
        )
        front_title_candidate = (
            before_body
            and context.previous_type in {
                ParagraphType.MAIN_TITLE,
                ParagraphType.TITLE_CONTINUATION,
            }
        )
        if _looks_like_glossary_heading(features) and context.previous_type in {
            ParagraphType.HEADING_1,
            ParagraphType.HEADING_2,
            ParagraphType.HEADING_3,
            ParagraphType.HEADING_4,
            ParagraphType.BODY,
            ParagraphType.TITLE2,
        } | ({ParagraphType.MAIN_TITLE, ParagraphType.TITLE_CONTINUATION} if front_title_candidate else set()):
            exact_marker = _is_conventional_glossary_heading(features)
            return [Candidate(
                ParagraphType.GLOSSARY_TITLE,
                0.96,
                self.name,
                ("glossary-heading-exact" if exact_marker else "glossary-heading-fuzzy",),
                hard=exact_marker,
                section_hint=SectionKind.BODY,
            )]
        if not _glossary_context_active(context):
            return []
        numbered_item = features.heading_shape_level == 3
        if features.text_length < 4 or not (features.contains_colon or numbered_item):
            return []
        return [Candidate(
            ParagraphType.GLOSSARY_ITEM,
            0.96,
            self.name,
            ("glossary-colon-item" if features.contains_colon else "glossary-numbered-item",),
            hard=True,
            section_hint=SectionKind.BODY,
        )]
