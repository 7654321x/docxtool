"""Independent data contracts for the paper-recognition Shadow pipeline.

The models in this module intentionally do not reuse the official paper
``ParagraphData.type_id`` as an authoritative decision.  They carry facts,
candidate evidence, document-level context, and the resulting diagnostic
sequence in separate immutable records.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Mapping


@dataclass(frozen=True)
class PaperPhysicalFacts:
    """Immutable paragraph facts read directly from the source DOCX.

    ``outline_level`` uses the one-based semantic level consumed by the
    Shadow candidates.  Word stores ``w:outlineLvl`` as a zero-based value,
    so an XML value of ``1`` represents a level-2 heading.  The remaining
    values are direct paragraph/run properties; ``None`` means the source
    does not provide one unambiguously.
    """

    style_name: str = ""
    alignment: str | None = None
    font_size: float | None = None
    bold: bool | None = None
    outline_level: int | None = None


@dataclass(frozen=True)
class PaperParagraphFeatures:
    """Facts extracted from one paper paragraph without changing its source.

    ``raw_text`` is the reader's preserved semantic source text when it is
    available.  It may still contain a heading/reference prefix even though
    the legacy reader later removes that prefix from ``ParagraphData.text``.
    Word properties are optional: ``None`` means the importer did not expose a
    reliable value, not that the property was absent in the DOCX.
    """

    paragraph_id: str
    paragraph_index: int
    raw_text: str
    normalized_text: str
    compact_text: str
    text_length: int
    contains_cjk: bool
    contains_ascii: bool
    ends_with_sentence_punctuation: bool
    contains_colon: bool
    heading_number_prefix: str = ""
    numeric_heading_level: int | None = None
    reference_number_prefix: str = ""
    figure_prefix: str = ""
    table_prefix: str = ""
    equation_prefix: str = ""
    style_name: str = ""
    alignment: str | None = None
    font: str | None = None
    dominant_font: str | None = None
    font_size: str | int | float | None = None
    bold: bool | None = None
    outline_level: int | None = None
    paragraph_source_index: int | None = None
    container_kind: str = ""
    is_in_toc_container: bool = False
    is_table: bool = False
    is_blank: bool = False
    has_page_break: bool | None = None
    has_section_break: bool | None = None
    field_instructions: str = ""
    toc_level: int | None = None
    legacy_type_id: str = ""

    @property
    def index(self) -> int:
        """Compatibility shorthand for the logical paragraph position."""

        return self.paragraph_index

    @property
    def is_toc_position_hint(self) -> bool:
        """Return only the physical/container TOC fact, not a semantic guess."""

        return self.is_in_toc_container


@dataclass(frozen=True)
class PaperCandidate:
    """One explainable semantic candidate for a paragraph."""

    type_id: str
    score: float
    source: str
    evidence: tuple[str, ...] = ()
    hard: bool = False


@dataclass(frozen=True)
class PaperDocumentContext:
    """Small set of whole-document facts used by the Shadow decoder."""

    toc_positions: tuple[int, ...] = ()
    toc_start: int | None = None
    toc_end: int | None = None
    section_anchors: Mapping[str, int | None] = field(default_factory=dict)
    reference_positions: tuple[int, ...] = ()
    numbering_family: str | None = None
    numbering_levels: tuple[tuple[int, int], ...] = ()
    style_families: tuple[tuple[str, int], ...] = ()

    def is_toc_position(self, paragraph_index: int) -> bool:
        return paragraph_index in self.toc_positions

    def anchor(self, section: str) -> int | None:
        return self.section_anchors.get(section)

    @property
    def body_anchor(self) -> int | None:
        return self.anchor("body")

    @property
    def references_anchor(self) -> int | None:
        return self.anchor("references")

    def is_reference_position(self, paragraph_index: int) -> bool:
        return paragraph_index in self.reference_positions

    def has_stable_style(self, style_name: str) -> bool:
        if not style_name:
            return False
        return any(name == style_name and count >= 2 for name, count in self.style_families)


@dataclass(frozen=True)
class PaperReviewDiagnostic:
    """A thin, machine-readable review finding about decoded semantics."""

    code: str
    severity: str
    paragraph_id: str | None = None
    before: str | None = None
    after: str | None = None
    reason: str = ""


@dataclass(frozen=True)
class PaperShadowNode:
    """One selected Shadow result, still separate from official ParagraphData.

    ``selected_score`` is the selected candidate's local score.  ``decision_score``
    is that candidate after document-context and immediate-transition scoring;
    neither is a probability.  ``confidence`` is a bounded decision-strength
    indicator derived from the local score and positive decision margin, also
    not a calibrated probability.  ``runner_up_score`` and ``decision_margin``
    expose the local ambiguity observed by the decoder.
    """

    paragraph_id: str
    paragraph_index: int
    existing_type_id: str
    type_id: str
    confidence: float
    selected_score: float
    decision_score: float = 0.0
    runner_up_score: float | None = None
    decision_margin: float | None = None
    candidate_summary: tuple[str, ...] = ()
    evidence: tuple[str, ...] = ()
    reason: str = ""

    @property
    def shadow_type(self) -> str:
        return self.type_id


@dataclass(frozen=True)
class PaperReviewResult:
    nodes: tuple[PaperShadowNode, ...]
    diagnostics: tuple[PaperReviewDiagnostic, ...] = ()


@dataclass(frozen=True)
class PaperRecognitionComparison:
    """Comparable legacy-versus-Shadow diagnostic for one paragraph."""

    paragraph_id: str
    paragraph_index: int
    existing_type: str
    shadow_type: str
    same: bool
    selected_score: float
    decision_score: float = 0.0
    runner_up_score: float | None = None
    decision_margin: float | None = None
    candidate_summary: tuple[str, ...] = ()
    evidence: tuple[str, ...] = ()


@dataclass(frozen=True)
class PaperShadowResult:
    """Complete, immutable output of the v2 Shadow pipeline."""

    features: tuple[PaperParagraphFeatures, ...]
    candidates: tuple[tuple[PaperCandidate, ...], ...]
    context: PaperDocumentContext
    nodes: tuple[PaperShadowNode, ...]
    diagnostics: tuple[PaperReviewDiagnostic, ...] = ()
    comparisons: tuple[PaperRecognitionComparison, ...] = ()

    @property
    def paragraph_count(self) -> int:
        return len(self.nodes)

    @property
    def same_count(self) -> int:
        return sum(item.same for item in self.comparisons)

    @property
    def different_count(self) -> int:
        return sum(not item.same for item in self.comparisons)

    @property
    def comparison(self) -> tuple[PaperRecognitionComparison, ...]:
        return self.comparisons


class PaperRecognitionV2Error(RuntimeError):
    """Domain error used to isolate optional Shadow diagnostics."""

    def __init__(self, code: str, message: str | None = None) -> None:
        self.code = code
        super().__init__(message or code)


__all__ = [
    "PaperCandidate",
    "PaperDocumentContext",
    "PaperPhysicalFacts",
    "PaperParagraphFeatures",
    "PaperRecognitionComparison",
    "PaperRecognitionV2Error",
    "PaperReviewDiagnostic",
    "PaperReviewResult",
    "PaperShadowNode",
    "PaperShadowResult",
]
