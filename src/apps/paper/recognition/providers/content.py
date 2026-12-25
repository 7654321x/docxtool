"""Direct content and physical-fact candidates for paper paragraphs."""

from __future__ import annotations

import re

from ..features import title_key
from ..model import PaperCandidate, PaperParagraphFeatures


_COVER_FIELD_RE = re.compile(
    r"(?:本科毕业论文|毕业论文|论文题目|题目\s*[:：]|学生姓名|姓名\s*[:：]|"
    r"学号\s*[:：]|专业\s*[:：]|指导教师)"
)
_SCHOOL_NAME_RE = re.compile(r"(?:大学|学院)$")
_KEYWORD_RE = re.compile(r"^(?:中文)?关键词\s*(?:[:：].*)?$", re.IGNORECASE)
_ENGLISH_KEYWORD_RE = re.compile(r"^(?:key\s*words?|keywords?)\s*(?:[:：].*)?$", re.IGNORECASE)
_ABSTRACT_BODY_RE = re.compile(r"^摘要\s*[:：]\s*\S+")
_ENGLISH_ABSTRACT_BODY_RE = re.compile(r"^abstract\s*[:：]\s*\S+", re.IGNORECASE)
_APPENDIX_SUBHEADING_RE = re.compile(r"^附录\s*[A-ZＡ-Ｚ](?:\s|$)", re.IGNORECASE)
_SIGNATURE_RE = re.compile(r"(?:作者)?签\s*名\s*[:：]?")
_DATE_RE = re.compile(r"^\d{4}\s*年\d{1,2}\s*月\d{1,2}\s*日\s*$")


def _candidate(
    type_id: str,
    score: float,
    source: str,
    *evidence: str,
    hard: bool = False,
) -> PaperCandidate:
    return PaperCandidate(
        type_id=type_id,
        score=score,
        source=source,
        evidence=tuple(evidence),
        hard=hard,
    )


def _physical_evidence(feature: PaperParagraphFeatures) -> tuple[str, ...]:
    evidence: list[str] = []
    if feature.alignment:
        evidence.append(f"alignment:{feature.alignment}")
    if feature.font_size is not None:
        evidence.append(f"font-size:{feature.font_size}")
    if feature.bold is True:
        evidence.append("bold-run")
    return tuple(evidence)


def content_candidates(feature: PaperParagraphFeatures) -> tuple[PaperCandidate, ...]:
    """Return candidates directly supported by visible content or facts.

    Section-body candidates are intentionally omitted here: their identity is
    determined by the active section in the document decoder.  This provider
    only emits types that can be explained from the paragraph itself.
    """

    if feature.is_blank:
        return ()
    text = feature.normalized_text
    result: list[PaperCandidate] = []
    physical_evidence = _physical_evidence(feature)

    if _COVER_FIELD_RE.search(text) or _SCHOOL_NAME_RE.search(text):
        result.append(
            _candidate(
                "cover",
                0.78,
                "cover-content",
                "cover-field-or-school-name",
                *physical_evidence,
            )
        )

    if (
        feature.contains_cjk
        and 6 <= feature.text_length <= 80
        and not feature.ends_with_sentence_punctuation
        and not feature.heading_number_prefix
        and feature.outline_level is None
        and not _COVER_FIELD_RE.search(text)
        and not _SCHOOL_NAME_RE.search(text)
        and feature.alignment in {None, "center"}
        and title_key(text) not in {"摘要", "abstract", "目录"}
    ):
        result.append(
            _candidate(
                "title",
                0.70,
                "title-shape",
                "cjk-title-length",
                *physical_evidence,
            )
        )

    if _KEYWORD_RE.match(text):
        result.append(
            _candidate(
                "chinese_abstract_key",
                0.90,
                "chinese-keyword-label",
                "keyword-label",
            )
        )
    if _ENGLISH_KEYWORD_RE.match(text):
        result.append(
            _candidate(
                "english_abstract_key",
                0.90,
                "english-keyword-label",
                "keyword-label",
            )
        )
    if _ABSTRACT_BODY_RE.match(text):
        result.append(
            _candidate(
                "chinese_abstract_body",
                0.80,
                "chinese-abstract-label-body",
                "abstract-label-body",
            )
        )
    if _ENGLISH_ABSTRACT_BODY_RE.match(text):
        result.append(
            _candidate(
                "english_abstract_body",
                0.80,
                "english-abstract-label-body",
                "abstract-label-body",
            )
        )

    if _APPENDIX_SUBHEADING_RE.match(text):
        result.append(
            _candidate(
                "appendix_subheading",
                0.88,
                "appendix-subheading-prefix",
                "appendix-letter-prefix",
            )
        )

    if feature.is_table:
        result.append(
            _candidate("table", 0.98, "table-block", "table-block-fact", hard=True)
        )
    elif feature.figure_prefix:
        result.append(
            _candidate("figure", 0.94, "figure-prefix", "figure-label-prefix", hard=True)
        )
    elif feature.table_prefix:
        result.append(
            _candidate("table", 0.94, "table-prefix", "table-label-prefix", hard=True)
        )
    elif feature.equation_prefix:
        result.append(
            _candidate(
                "equation", 0.94, "equation-prefix", "equation-number-prefix", hard=True
            )
        )

    if _SIGNATURE_RE.search(text):
        result.append(
            _candidate("signature", 0.84, "signature-label", "signature-label")
        )
    if _DATE_RE.match(text):
        result.append(_candidate("date", 0.86, "date-shape", "date-pattern"))

    return tuple(result)


__all__ = ["content_candidates"]
