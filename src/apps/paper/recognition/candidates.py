"""Candidate aggregation for Paper Recognition v2."""

from __future__ import annotations

from typing import Sequence

from ..core.models import FormatConfig
from .model import PaperCandidate, PaperParagraphFeatures
from .providers import (
    content_candidates,
    heading_candidates,
    reference_candidates,
    section_candidates,
    toc_candidates,
)


def _has_conflicting_evidence(candidates: Sequence[PaperCandidate]) -> bool:
    """Recognize explicit negative evidence without guessing from provider order."""

    return any(
        any(
            marker in evidence.casefold()
            for marker in ("conflict:", "contradict", "negative:")
        )
        for candidate in candidates
        for evidence in candidate.evidence
    )


def merge_candidates(candidates: Sequence[PaperCandidate]) -> tuple[PaperCandidate, ...]:
    """Merge same-type evidence with deterministic bounded corroboration.

    A provider contributes at most once.  Independent providers add a small
    bounded bonus when their evidence is not explicitly conflicting; repeated
    evidence or repeated calls from one provider cannot inflate the score.
    """

    grouped: dict[str, list[PaperCandidate]] = {}
    for candidate in candidates:
        grouped.setdefault(candidate.type_id, []).append(candidate)

    merged: list[PaperCandidate] = []
    for type_id, group in grouped.items():
        strongest = max(group, key=lambda item: (item.score, item.source))
        sources = {candidate.source for candidate in group}
        conflict = _has_conflicting_evidence(group)
        bonus = 0.0
        if not conflict:
            bonus = min(0.18, 0.08 * max(0, len(sources) - 1))
        merged.append(
            PaperCandidate(
                type_id=type_id,
                score=min(0.99, strongest.score + bonus),
                source=strongest.source,
                evidence=tuple(sorted({evidence for candidate in group for evidence in candidate.evidence})),
                hard=any(candidate.hard for candidate in group),
            )
        )
    return tuple(sorted(merged, key=lambda item: (-item.score, item.type_id)))


_merge_candidates = merge_candidates


def candidates_for_paragraph(
    feature: PaperParagraphFeatures, config: FormatConfig | None = None
) -> tuple[PaperCandidate, ...]:
    """Generate explicit alternatives for one paragraph.

    ``body`` is a deliberate candidate rather than an implicit decoder
    fallback.  No provider mutates the source paragraph.
    """

    generated: list[PaperCandidate] = [
        PaperCandidate(
            type_id="body",
            score=0.22,
            source="baseline-body",
            evidence=("non-specialized-default",),
        )
    ]
    generated.extend(section_candidates(feature))
    generated.extend(content_candidates(feature))
    generated.extend(heading_candidates(feature, config))
    generated.extend(toc_candidates(feature))
    generated.extend(reference_candidates(feature))
    return merge_candidates(generated)


def generate_candidates(
    features: Sequence[PaperParagraphFeatures], config: FormatConfig | None = None
) -> tuple[tuple[PaperCandidate, ...], ...]:
    """Generate candidates for the complete feature sequence."""

    return tuple(candidates_for_paragraph(feature, config) for feature in features)


generate_document_candidates = generate_candidates


__all__ = [
    "candidates_for_paragraph",
    "generate_candidates",
    "generate_document_candidates",
    "merge_candidates",
]
