"""Section-anchor candidate provider."""

from __future__ import annotations

from ..features import title_key
from ..model import PaperCandidate, PaperParagraphFeatures


_SECTION_TYPES = {
    "摘要": "chinese_abstract",
    "中文摘要": "chinese_abstract",
    "abstract": "english_abstract",
    "目录": "toc",
    "参考文献": "references",
    "结论": "conclusion",
    "结语": "conclusion",
    "致谢": "acknowledgments",
    "后记": "afterword",
    "附录": "appendix",
    "引言": "introduction",
    "绪论": "introduction",
    "独创性声明": "originality_statement",
    "版权授权书": "authorization",
    "授权书": "authorization",
}


def section_candidates(feature: PaperParagraphFeatures) -> tuple[PaperCandidate, ...]:
    """Return exact-title candidates; TOC ambiguity is deliberately soft."""

    type_id = _SECTION_TYPES.get(title_key(feature.raw_text))
    if type_id is None or feature.is_table:
        return ()
    in_toc = feature.is_in_toc_container
    score = 0.72 if in_toc and type_id == "references" else 0.96
    hard = not in_toc and type_id not in {"introduction", "references_category"}
    evidence = ("exact-section-title",)
    if in_toc:
        evidence += ("inside-toc-container",)
    return (
        PaperCandidate(
            type_id=type_id,
            score=score,
            source="section-title",
            evidence=evidence,
            hard=hard,
        ),
    )


__all__ = ["section_candidates"]
