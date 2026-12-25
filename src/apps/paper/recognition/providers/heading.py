"""Heading candidate provider driven by template rules and Word facts."""

from __future__ import annotations

import re

from ...core.models import FormatConfig
from ..model import PaperCandidate, PaperParagraphFeatures


def _configured_match(feature: PaperParagraphFeatures, config: FormatConfig | None):
    if config is None:
        return None
    for rule in sorted(config.heading_rules, key=lambda item: item.level, reverse=True):
        try:
            match = re.match(rule.pattern, feature.raw_text)
        except re.error:
            continue
        if match and not (
            match.end() < len(feature.raw_text)
            and feature.raw_text[match.end()] in "0123456789.．"
        ):
            return rule, match
    return None


def _style_level(style_name: str) -> int | None:
    normalized = re.sub(r"\s+", "", style_name or "").casefold()
    match = re.search(r"(?:heading|标题)([1-4])$", normalized)
    return int(match.group(1)) if match else None


def _level_type(level: int | None) -> str | None:
    return f"heading{level}" if level is not None and 1 <= level <= 4 else None


def _physical_evidence(feature: PaperParagraphFeatures) -> tuple[str, ...]:
    evidence: list[str] = []
    if feature.bold is True:
        evidence.append("bold-run")
    if feature.font_size is not None:
        evidence.append(f"font-size:{feature.font_size}")
    if feature.alignment:
        evidence.append(f"alignment:{feature.alignment}")
    return tuple(evidence)


def heading_candidates(
    feature: PaperParagraphFeatures, config: FormatConfig | None = None
) -> tuple[PaperCandidate, ...]:
    """Return heading candidates without assigning any final type."""

    if (
        feature.is_table
        or feature.figure_prefix
        or feature.table_prefix
        or feature.equation_prefix
    ):
        return ()
    result: list[PaperCandidate] = []
    physical_evidence = _physical_evidence(feature)
    configured = _configured_match(feature, config)
    if configured is not None:
        rule, _match = configured
        result.append(
            PaperCandidate(
                type_id=rule.type_id,
                score=0.88,
                source="template-heading-rule",
                evidence=(f"template-rule:{rule.node}", f"heading-level:{rule.level}"),
            )
        )
    elif feature.numeric_heading_level is not None and feature.heading_number_prefix:
        type_id = _level_type(feature.numeric_heading_level)
        if type_id is not None:
            result.append(
                PaperCandidate(
                type_id=type_id,
                score=0.82,
                source="structural-numbering",
                evidence=(
                        "numbered-heading-prefix",
                        f"heading-level:{feature.numeric_heading_level}",
                    ) + physical_evidence,
                )
            )

    if feature.outline_level is not None:
        type_id = _level_type(feature.outline_level)
        if type_id is not None:
            result.append(
                PaperCandidate(
                type_id=type_id,
                score=0.70,
                source="word-outline-level",
                evidence=(
                    "word-outline-level",
                    f"outline-level:{feature.outline_level}",
                ) + physical_evidence,
                )
            )

    style_level = _style_level(feature.style_name)
    if style_level is not None:
        result.append(
            PaperCandidate(
                type_id=f"heading{style_level}",
                score=0.66,
                source="word-heading-style",
                evidence=(f"style-heading-level:{style_level}",) + physical_evidence,
            )
        )

    return tuple(result)


__all__ = ["heading_candidates"]
