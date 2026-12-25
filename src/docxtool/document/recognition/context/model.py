"""Document-wide recognition context data models."""

from __future__ import annotations

from dataclasses import dataclass, field

from .front_semantics import FrontLineEvidence
from .regions import RegionEvidence


@dataclass(frozen=True)
class PhysicalFormatBaseline:
    status: str = "weak"  # "normal" or "weak"
    body_font: str = ""
    body_size_pt: float | None = None
    body_indent: float = 0.0
    body_indent_known: bool = False
    body_bold_ratio: float = 0.0
    body_alignment: str = ""
    sample_count: int = 0
    body_indent_sample_count: int = 0
    font_counts: dict[str, int] = field(default_factory=dict)
    alignment_counts: dict[str, int] = field(default_factory=dict)


@dataclass(frozen=True)
class PhysicalParagraphEvidence:
    font_differs_from_body: bool = False
    font_rarity: float = 0.0
    size_contrast_pt: float = 0.0
    bold_contrast: float = 0.0
    indent_contrast: float = 0.0
    alignment_rare: bool = False
    evidence: tuple[str, ...] = ()


@dataclass(frozen=True)
class HeadingRecoveryHint:
    position: int
    level: int
    ordinal: int
    damage_evidence: str
    evidences: tuple[str, ...]


@dataclass(frozen=True)
class HeadingFamily:
    level: int
    positions: tuple[int, ...]
    supported_positions: tuple[int, ...]
    parent_scope: tuple[int, ...] = ()
    source_family: str = ""

    @property
    def count(self) -> int:
        return len(self.positions)


@dataclass(frozen=True)
class DocumentContext:
    """Document-wide, index-addressable recognition evidence."""

    front_positions: tuple[int, ...]
    title_scores: tuple[float, ...]
    title_evidence: tuple[tuple[str, ...], ...]
    body_start: int | None
    body_start_reason: str
    front_scan_reason: str
    front_soft_threshold_exceeded: bool
    front_scan_soft_threshold: int
    heading_families: tuple[HeadingFamily, ...]
    heading_evidence: tuple[tuple[str, ...], ...]
    front_metadata_kinds: tuple[str | None, ...]
    attachment_note_evidence: tuple[tuple[str, ...], ...]
    attachment_item_evidence: tuple[tuple[str, ...], ...]
    signature_date_evidence: tuple[tuple[str, ...], ...]
    signature_org_evidence: tuple[tuple[str, ...], ...]
    format_baseline: PhysicalFormatBaseline | None = None
    format_evidences: tuple[PhysicalParagraphEvidence, ...] = ()
    heading_recovery_hints: tuple[HeadingRecoveryHint, ...] = ()
    front_line_evidences: tuple[FrontLineEvidence, ...] = ()
    region_evidences: tuple[RegionEvidence, ...] = ()

    def region_for(self, position: int) -> RegionEvidence | None:
        return self.region_evidences[position] if 0 <= position < len(self.region_evidences) else None

    def title_score(self, position: int) -> float:
        return self.title_scores[position] if 0 <= position < len(self.title_scores) else 0.0

    def title_reasons(self, position: int) -> tuple[str, ...]:
        return self.title_evidence[position] if 0 <= position < len(self.title_evidence) else ()

    def before_body(self, position: int) -> bool:
        # Paragraph providers consume the first-pass region result rather
        # than deriving a parallel front/body boundary.
        region = self.region_for(position)
        if region is not None and self.body_start is not None:
            return region.region == "front"
        return self.body_start is None or position < self.body_start

    def after_proved_body_start(self, position: int) -> bool:
        return (
            self.body_start is not None
            and position > self.body_start
            and self.body_start_reason in {
                "body-paragraph", "numbered-heading-after-front", "recipient-following-body",
            }
        )

    def heading_family(self, position: int) -> HeadingFamily | None:
        for family in self.heading_families:
            if position in family.positions:
                return family
        return None

    def heading_reasons(self, position: int) -> tuple[str, ...]:
        return self.heading_evidence[position] if 0 <= position < len(self.heading_evidence) else ()

    def front_metadata_kind(self, position: int) -> str | None:
        return self.front_metadata_kinds[position] if 0 <= position < len(self.front_metadata_kinds) else None

    def front_line_evidence(self, position: int) -> FrontLineEvidence | None:
        return self.front_line_evidences[position] if 0 <= position < len(self.front_line_evidences) else None

    def attachment_note_reasons(self, position: int) -> tuple[str, ...]:
        return self.attachment_note_evidence[position] if 0 <= position < len(self.attachment_note_evidence) else ()

    def attachment_item_reasons(self, position: int) -> tuple[str, ...]:
        return self.attachment_item_evidence[position] if 0 <= position < len(self.attachment_item_evidence) else ()

    def signature_date_reasons(self, position: int) -> tuple[str, ...]:
        return self.signature_date_evidence[position] if 0 <= position < len(self.signature_date_evidence) else ()

    def signature_org_reasons(self, position: int) -> tuple[str, ...]:
        return self.signature_org_evidence[position] if 0 <= position < len(self.signature_org_evidence) else ()

    def heading_recovery_hint(self, position: int) -> HeadingRecoveryHint | None:
        for hint in self.heading_recovery_hints:
            if hint.position == position:
                return hint
        return None

    def format_evidence(self, position: int) -> tuple[str, ...]:
        return self.format_evidences[position].evidence if 0 <= position < len(self.format_evidences) else ()

    def diagnostic_summary(self) -> dict:
        result = {
            "front_matter_positions": list(self.front_positions),
            "regions": [
                {"position": index, **item.to_diagnostic()}
                for index, item in enumerate(self.region_evidences)
            ],
            "body_start": self.body_start,
            "body_start_reason": self.body_start_reason,
            "front_scan_reason": self.front_scan_reason,
            "front_soft_threshold_exceeded": self.front_soft_threshold_exceeded,
            "front_scan_soft_threshold": self.front_scan_soft_threshold,
            "heading_families": [
                _family_diagnostic(family)
                for family in self.heading_families
            ],
            "attachment_notes": [
                {"position": position, "evidence": list(evidence)}
                for position, evidence in enumerate(self.attachment_note_evidence)
                if evidence
            ],
            "attachment_note_items": [
                {"position": position, "evidence": list(evidence)}
                for position, evidence in enumerate(self.attachment_item_evidence)
                if evidence
            ],
            "signature_orgs": [
                {"position": position, "evidence": list(evidence)}
                for position, evidence in enumerate(self.signature_org_evidence)
                if evidence
            ],
            "signature_dates": [
                {"position": position, "evidence": list(evidence)}
                for position, evidence in enumerate(self.signature_date_evidence)
                if evidence
            ],
            "front_metadata": [
                {"position": position, "kind": kind}
                for position, kind in enumerate(self.front_metadata_kinds)
                if kind
            ],
            "front_line_evidence": [
                {"position": position, **evidence.to_diagnostic()}
                for position, evidence in enumerate(self.front_line_evidences)
                if evidence.evidence or evidence.entities
            ],
        }
        if self.format_baseline is not None:
            result["format_baseline"] = {
                "status": self.format_baseline.status,
                "body_font": self.format_baseline.body_font,
                "body_size_pt": self.format_baseline.body_size_pt,
                "body_indent": self.format_baseline.body_indent,
                "body_indent_known": self.format_baseline.body_indent_known,
                "sample_count": self.format_baseline.sample_count,
            }
        else:
            result["format_baseline"] = None
        result["heading_recovery_hints"] = [
            {
                "position": hint.position,
                "level": hint.level,
                "ordinal": hint.ordinal,
                "damage_evidence": hint.damage_evidence,
                "evidence": list(hint.evidences),
            }
            for hint in self.heading_recovery_hints
        ]
        return result


def _family_diagnostic(family: HeadingFamily) -> dict:
    result = {
        "level": family.level,
        "count": family.count,
        "positions": list(family.positions),
        "supported_count": len(family.supported_positions),
    }
    if family.parent_scope:
        result["parent_scope"] = list(family.parent_scope)
    if family.source_family:
        result["source_family"] = family.source_family
    return result
