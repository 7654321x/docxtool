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
