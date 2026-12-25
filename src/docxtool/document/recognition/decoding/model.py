"""Internal beam-search data models."""

from __future__ import annotations

from dataclasses import dataclass

from ..candidates import Candidate, CandidateContext
from ..features import ParagraphFeatures
from ..global_context import DocumentContext
from ..model import DocumentMode, ParagraphType, SectionKind


MAIN_TITLE_BLOCK_TYPES = frozenset(
    {ParagraphType.MAIN_TITLE, ParagraphType.TITLE_CONTINUATION}
)


@dataclass(frozen=True)
class _Context(CandidateContext):
    mode: DocumentMode
    previous_type: ParagraphType | None
    index: int
    previous_types: tuple[ParagraphType, ...] = ()
    following_features: tuple[ParagraphFeatures, ...] = ()
    boundary_before: bool = False
    document_context: DocumentContext | None = None
    main_title_started: bool = False
    main_title_closed: bool = False
    previous_in_flow: ParagraphType | None = None
    following_in_flow: ParagraphFeatures | None = None


@dataclass(frozen=True)
class _Beam:
    score: float
    types: tuple[ParagraphType, ...]
    reasons: tuple[str, ...]
    sections: tuple[SectionKind, ...]
    # Diagnostic v1.0 compatibility: limited candidates before global veto.
    candidate_options: tuple[tuple[Candidate, ...], ...] = ()
    selected_candidates: tuple[Candidate, ...] = ()
    # Additive lifecycle audit and competitive-path histories.
    raw_candidate_options: tuple[tuple[Candidate, ...], ...] = ()
    vetoed_candidate_options: tuple[tuple[Candidate, ...], ...] = ()
    eligible_candidate_options: tuple[tuple[Candidate, ...], ...] = ()
    competitive_candidate_options: tuple[tuple[Candidate, ...], ...] = ()
    main_title_started: bool = False
    main_title_closed: bool = False
    # (rank of the prior lexicographic path, newly appended token).
    # These compact keys preserve full-path tie-breaking without rescanning history.
    type_path_key: tuple[int, str] = (0, "")
    reason_path_key: tuple[int, str] = (0, "")


@dataclass(frozen=True)
class _TraceStep:
    """Persistent Beam prefix; each branch adds O(1) history storage."""
    parent: "_TraceStep | None"
    paragraph_type: ParagraphType
    reason: str
    section: SectionKind
    candidate_options: tuple[Candidate, ...]
    selected: Candidate
    raw_options: tuple[Candidate, ...]
    vetoed_options: tuple[Candidate, ...]
    eligible_options: tuple[Candidate, ...]
    competitive_options: tuple[Candidate, ...]


@dataclass(frozen=True)
class _RuntimeBeam:
    """Small working state; full legacy tuples materialize only for the winner."""
    score: float
    step: _TraceStep | None = None
    recent_types: tuple[ParagraphType, ...] = ()
    last_section: SectionKind | None = None
    main_title_started: bool = False
    main_title_closed: bool = False
    type_path_key: tuple[int, str] = (0, "")
    reason_path_key: tuple[int, str] = (0, "")


def _materialize_beam(beam: _RuntimeBeam) -> _Beam:
    """Reconstruct the exact public audit history once after final pruning."""
    history: list[_TraceStep] = []
    step = beam.step
    while step is not None:
        history.append(step)
        step = step.parent
    history.reverse()
    return _Beam(
        score=beam.score,
        types=tuple(item.paragraph_type for item in history),
        reasons=tuple(item.reason for item in history),
        sections=tuple(item.section for item in history),
        candidate_options=tuple(item.candidate_options for item in history),
        selected_candidates=tuple(item.selected for item in history),
        raw_candidate_options=tuple(item.raw_options for item in history),
        vetoed_candidate_options=tuple(item.vetoed_options for item in history),
        eligible_candidate_options=tuple(item.eligible_options for item in history),
        competitive_candidate_options=tuple(item.competitive_options for item in history),
        main_title_started=beam.main_title_started,
        main_title_closed=beam.main_title_closed,
        type_path_key=beam.type_path_key,
        reason_path_key=beam.reason_path_key,
    )
