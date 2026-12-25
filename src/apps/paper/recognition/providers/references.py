"""Reference-section and reference-entry candidate provider."""

from __future__ import annotations

from ..features import title_key
from ..model import PaperCandidate, PaperParagraphFeatures


_REFERENCE_CATEGORY_KEYS = {"中文著作", "中文论文", "外文著作", "外文论文"}


def reference_candidates(feature: PaperParagraphFeatures) -> tuple[PaperCandidate, ...]:
    result: list[PaperCandidate] = []
    key = title_key(feature.raw_text)
    if key in _REFERENCE_CATEGORY_KEYS:
        result.append(
            PaperCandidate(
                type_id="references_category",
                score=0.88,
                source="reference-category-title",
                evidence=("reference-category-title",),
            )
        )
    if feature.reference_number_prefix and not feature.is_in_toc_container:
        result.append(
            PaperCandidate(
                type_id="references_entry",
                score=0.82,
                source="reference-number-prefix",
                evidence=("leading-reference-number",),
            )
        )
    return tuple(result)


__all__ = ["reference_candidates"]
