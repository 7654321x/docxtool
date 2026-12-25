"""Thin consistency review for Shadow results."""

from __future__ import annotations

import re
from typing import Sequence

from .features import title_key
from .model import (
    PaperDocumentContext,
    PaperParagraphFeatures,
    PaperReviewDiagnostic,
    PaperReviewResult,
    PaperShadowNode,
)


def _heading_level(type_id: str) -> int | None:
    if type_id.startswith("heading") and type_id[-1:].isdigit():
        return int(type_id[-1])
    return None


def _heading_type(level: int | None) -> str:
    if level is None or level < 1:
        return "body"
    return f"heading{min(4, level)}"


def _toc_type(feature: PaperParagraphFeatures) -> str:
    level = feature.numeric_heading_level or 1
    return f"toc{max(1, min(4, level))}"


def _content_key(feature: PaperParagraphFeatures) -> str:
    """Normalize a TOC line and its body counterpart to the same title key."""

    value = feature.raw_text
    if feature.heading_number_prefix:
        value = value[len(feature.heading_number_prefix) :]
    value = re.sub(r"(?:\.{2,}|．{2,}|…{2,})\s*[0-9ivxlcdm]+\s*$", "", value, flags=re.IGNORECASE)
    return title_key(value)


def review_shadow(
    features: Sequence[PaperParagraphFeatures],
    nodes: Sequence[PaperShadowNode],
    context: PaperDocumentContext,
) -> PaperReviewResult:
    """Check hierarchy and section consistency without changing decoded nodes."""

    if len(features) != len(nodes):
        raise ValueError("Paper feature/shadow sequence length mismatch")
    reviewed = tuple(nodes)
    diagnostics: list[PaperReviewDiagnostic] = []

    previous_heading_level: int | None = None
    for index, node in enumerate(reviewed):
        level = _heading_level(node.type_id)
        if level is not None:
            if previous_heading_level is not None and level > previous_heading_level + 1:
                diagnostics.append(
                    PaperReviewDiagnostic(
                        code="HEADING_LEVEL_JUMP",
                        severity="warning",
                        paragraph_id=node.paragraph_id,
                        before=f"heading{previous_heading_level}",
                        after=node.type_id,
                        reason="heading hierarchy skips a level",
                    )
                )
            previous_heading_level = level

        if index in context.toc_positions and index != context.toc_start and not node.type_id.startswith("toc"):
            diagnostics.append(
                PaperReviewDiagnostic(
                    code="TOC_POSITION_VETO",
                    severity="warning",
                    paragraph_id=node.paragraph_id,
                    before=node.type_id,
                    after=_toc_type(features[index]),
                    reason="document context marks the paragraph as a TOC item; decoder should enforce it",
                )
            )

        if context.is_reference_position(index) and features[index].reference_number_prefix:
            if node.type_id != "references_entry":
                diagnostics.append(
                    PaperReviewDiagnostic(
                        code="REFERENCE_RANGE_CONSISTENCY",
                        severity="warning",
                        paragraph_id=node.paragraph_id,
                        before=node.type_id,
                        after="references_entry",
                        reason="leading reference number inside the reference range; decoder should enforce it",
                    )
                )

    # Verify duplicate titles across TOC and body.  A duplicate is expected;
    # the finding is only actionable when both sides received the same type.
    toc_titles = {
        _content_key(features[index])
        for index in context.toc_positions
        if _content_key(features[index]) not in {"", "目录"}
    }
    for index, feature in enumerate(features):
        key = _content_key(feature)
        if not key or index in context.toc_positions or key not in toc_titles:
            continue
        if reviewed[index].type_id.startswith("toc"):
            diagnostics.append(
                PaperReviewDiagnostic(
                    code="TOC_BODY_DUPLICATE",
                    severity="warning",
                    paragraph_id=reviewed[index].paragraph_id,
                    before=reviewed[index].type_id,
                    after=_heading_type(feature.numeric_heading_level),
                    reason="matching body title must not remain a TOC item; decoder should enforce it",
                )
            )

    # A section anchor should normally be unique.  Keep this as a diagnostic;
    # repeated sections may be valid and are not safe to rewrite automatically.
    for section in ("chinese_abstract", "english_abstract", "toc", "references"):
        positions = [
            index
            for index, node in enumerate(reviewed)
            if node.type_id == section and index not in context.toc_positions
        ]
        if len(positions) > 1:
            diagnostics.append(
                PaperReviewDiagnostic(
                    code="SECTION_ANCHOR_DUPLICATE",
                    severity="warning",
                    paragraph_id=reviewed[positions[1]].paragraph_id,
                    before=section,
                    after=section,
                    reason="multiple paragraphs claim the same structural section",
                )
            )
    return PaperReviewResult(nodes=reviewed, diagnostics=tuple(diagnostics))


review_document = review_shadow


__all__ = ["review_document", "review_shadow"]
