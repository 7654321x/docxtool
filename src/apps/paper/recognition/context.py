"""Whole-document context analysis for paper Recognition v2."""

from __future__ import annotations

from collections import Counter
import re
from typing import Sequence

from .features import title_key
from .model import PaperCandidate, PaperDocumentContext, PaperParagraphFeatures


_TOC_LAYOUT_RE = re.compile(
    r"(?:\t|\.{2,}|．{2,}|…{2,})\s*[0-9ivxlcdm]+\s*$", re.IGNORECASE
)
_TOC_STYLE_RE = re.compile(r"(?:toc|目录)\s*[1-4]?", re.IGNORECASE)
_SECTION_KEYS = {
    "摘要": "chinese_abstract",
    "中文摘要": "chinese_abstract",
    "abstract": "english_abstract",
    "目录": "toc",
    "引言": "introduction",
    "绪论": "introduction",
    "参考文献": "references",
    "结论": "conclusion",
    "结语": "conclusion",
    "附录": "appendix",
    "致谢": "acknowledgments",
    "后记": "afterword",
    "独创性声明": "originality_statement",
    "版权授权书": "authorization",
    "授权书": "authorization",
}
_ANCHOR_NAMES = (
    "chinese_abstract",
    "english_abstract",
    "toc",
    "introduction",
    "body",
    "references",
    "conclusion",
    "appendix",
    "acknowledgments",
    "originality_statement",
    "authorization",
)
_REFERENCE_STOP_ANCHORS = ("acknowledgments", "afterword", "appendix", "conclusion")


def _has_toc_field(feature: PaperParagraphFeatures) -> bool:
    return bool(re.search(r"\bTOC\b", feature.field_instructions, re.IGNORECASE))


def _has_toc_style(feature: PaperParagraphFeatures) -> bool:
    return bool(_TOC_STYLE_RE.search(feature.style_name or ""))


def _is_toc_layout(feature: PaperParagraphFeatures) -> bool:
    return bool(_TOC_LAYOUT_RE.search(feature.raw_text))


def _is_explicit_toc(feature: PaperParagraphFeatures) -> bool:
    return feature.is_in_toc_container or _has_toc_field(feature) or _has_toc_style(feature)


def _candidate_type(
    candidates: Sequence[PaperCandidate] | None, type_id: str, minimum: float = 0.0
) -> bool:
    return bool(
        candidates
        and any(candidate.type_id == type_id and candidate.score >= minimum for candidate in candidates)
    )


def _layout_only_positions(
    features: Sequence[PaperParagraphFeatures],
) -> set[int]:
    """Return positions belonging to a run of at least two TOC-like lines."""

    positions: set[int] = set()
    index = 0
    while index < len(features):
        if not _is_toc_layout(features[index]):
            index += 1
            continue
        start = index
        while index < len(features) and _is_toc_layout(features[index]):
            index += 1
        if index - start >= 2:
            positions.update(range(start, index))
    return positions


def _scan_toc(
    features: Sequence[PaperParagraphFeatures],
    candidates: Sequence[Sequence[PaperCandidate]] | None,
) -> tuple[tuple[int, ...], int | None, int | None]:
    positions: list[int] = []
    layout_only = _layout_only_positions(features)
    active = False
    for index, feature in enumerate(features):
        candidate_row = candidates[index] if candidates is not None and index < len(candidates) else ()
        title = title_key(feature.raw_text) == "目录"
        explicit = _is_explicit_toc(feature) or _candidate_type(candidate_row, "toc")
        layout = _is_toc_layout(feature)
        if title or explicit:
            active = True
            if index not in positions:
                positions.append(index)
            continue
        if not active:
            if index in layout_only:
                active = True
                positions.append(index)
            continue
        if feature.is_blank:
            active = False
            continue
        if layout:
            if index not in positions:
                positions.append(index)
            continue
        active = False
    if not positions:
        return (), None, None
    return tuple(positions), min(positions), max(positions)


def _section_anchors(
    features: Sequence[PaperParagraphFeatures], toc_positions: set[int]
) -> dict[str, int | None]:
    anchors: dict[str, int | None] = {name: None for name in _ANCHOR_NAMES}
    for index, feature in enumerate(features):
        if feature.is_blank or feature.is_table:
            continue
        section = _SECTION_KEYS.get(title_key(feature.raw_text))
        if section is None:
            continue
        if section != "toc" and index in toc_positions:
            continue
        if anchors.get(section) is None:
            anchors[section] = index
    return anchors


def _main_heading_positions(
    features: Sequence[PaperParagraphFeatures],
    candidates: Sequence[Sequence[PaperCandidate]] | None,
    toc_positions: set[int],
) -> list[int]:
    positions: list[int] = []
    for index, feature in enumerate(features):
        if index in toc_positions or feature.is_blank:
            continue
        row = candidates[index] if candidates is not None and index < len(candidates) else ()
        if _candidate_type(row, "heading1", 0.5) or (
            feature.numeric_heading_level == 1 and bool(feature.heading_number_prefix)
        ):
            positions.append(index)
    return positions


def _body_anchor(
    features: Sequence[PaperParagraphFeatures],
    anchors: dict[str, int | None],
    toc_end: int | None,
    main_headings: Sequence[int],
    toc_positions: set[int],
) -> int | None:
    introduction = anchors.get("introduction")
    first_heading = min(main_headings) if main_headings else None
    if introduction is not None:
        upper = first_heading if first_heading is not None and first_heading > introduction else len(features)
        for index in range(introduction + 1, upper):
            feature = features[index]
            if feature.is_blank or index in toc_positions or feature.is_table:
                continue
            if title_key(feature.raw_text) in _SECTION_KEYS:
                continue
            return index
        if first_heading is not None:
            return first_heading

    # When there is a numbered main heading, keep the front matter before that
    # heading out of the body anchor.  This is important for a standalone
    # English abstract title following the Chinese abstract.
    if first_heading is not None:
        return first_heading

    # Without an introduction or a reliable main heading there is no
    # document fact that separates front matter from body content.  Keeping
    # the anchor unset lets the decoder classify abstract titles without
    # inventing a body boundary from the first ordinary paragraph.
    return None


def _reference_positions(
    features: Sequence[PaperParagraphFeatures],
    candidates: Sequence[Sequence[PaperCandidate]] | None,
    anchors: dict[str, int | None],
    toc_positions: set[int],
    main_headings: Sequence[int],
) -> tuple[int, ...]:
    start = anchors.get("references")
    if start is None:
        return ()
    possible_stops = [
        index
        for name in _REFERENCE_STOP_ANCHORS
        if (index := anchors.get(name)) is not None and index > start
    ]
    possible_stops.extend(index for index in main_headings if index > start)
    stop = min(possible_stops) if possible_stops else len(features)
    positions: list[int] = [start]
    for index in range(start + 1, stop):
        if index in toc_positions:
            continue
        feature = features[index]
        row = candidates[index] if candidates is not None and index < len(candidates) else ()
        if title_key(feature.raw_text) in {"中文著作", "中文论文", "外文著作", "外文论文"}:
            positions.append(index)
        elif feature.reference_number_prefix:
            positions.append(index)
        elif _candidate_type(row, "references_entry", 0.6):
            positions.append(index)
    return tuple(dict.fromkeys(positions))


def _numbering_stats(
    features: Sequence[PaperParagraphFeatures], toc_positions: set[int]
) -> tuple[str | None, tuple[tuple[int, int], ...]]:
    levels = Counter(
        feature.numeric_heading_level
        for index, feature in enumerate(features)
        if index not in toc_positions
        and feature.numeric_heading_level is not None
        and feature.heading_number_prefix
    )
    if not levels:
        return None, ()
    families: Counter[str] = Counter()
    for index, feature in enumerate(features):
        if index in toc_positions or not feature.heading_number_prefix:
            continue
        prefix = feature.heading_number_prefix.replace(" ", "").replace("\t", "")
        if "." in prefix or "．" in prefix:
            families["arabic-dotted"] += 1
        elif prefix.startswith("第"):
            families["chapter"] += 1
        elif prefix[:1].isdigit():
            families["arabic"] += 1
        else:
            families["chinese"] += 1
    family = families.most_common(1)[0][0] if families else None
    if len([name for name, count in families.items() if count]) > 1:
        family = "mixed"
    return family, tuple(sorted((int(level), count) for level, count in levels.items()))


def _style_stats(features: Sequence[PaperParagraphFeatures], toc_positions: set[int]) -> tuple[tuple[str, int], ...]:
    counts = Counter(
        feature.style_name
        for index, feature in enumerate(features)
        if index not in toc_positions
        and feature.style_name
        and (
            feature.heading_number_prefix
            or feature.outline_level is not None
            or re.search(r"(?:heading|标题)\s*[1-4]$", feature.style_name, re.IGNORECASE)
        )
    )
    return tuple(sorted(counts.items()))


def build_document_context(
    features: Sequence[PaperParagraphFeatures],
    candidates: Sequence[Sequence[PaperCandidate]] | None = None,
) -> PaperDocumentContext:
    """Scan the feature sequence once and produce decoder-relevant context."""

    toc_positions_tuple, toc_start, toc_end = _scan_toc(features, candidates)
    toc_positions = set(toc_positions_tuple)
    anchors = _section_anchors(features, toc_positions)
    if anchors.get("toc") is None and toc_start is not None:
        anchors["toc"] = toc_start
    main_headings = _main_heading_positions(features, candidates, toc_positions)
    anchors["body"] = _body_anchor(
        features, anchors, toc_end, main_headings, toc_positions
    )
    reference_positions = _reference_positions(
        features, candidates, anchors, toc_positions, main_headings
    )
    numbering_family, numbering_levels = _numbering_stats(features, toc_positions)
    style_families = _style_stats(features, toc_positions)
    return PaperDocumentContext(
        toc_positions=toc_positions_tuple,
        toc_start=toc_start,
        toc_end=toc_end,
        section_anchors=anchors,
        reference_positions=reference_positions,
        numbering_family=numbering_family,
        numbering_levels=numbering_levels,
        style_families=style_families,
    )


analyze_document_context = build_document_context


__all__ = ["analyze_document_context", "build_document_context"]
