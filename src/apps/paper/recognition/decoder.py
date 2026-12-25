"""Small whole-document decoder for Paper Recognition v2 Shadow results."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence

from .candidates import merge_candidates
from .features import title_key
from .model import (
    PaperCandidate,
    PaperDocumentContext,
    PaperParagraphFeatures,
    PaperShadowNode,
)


_SECTION_TYPES = {
    "chinese_abstract",
    "english_abstract",
    "toc",
    "introduction",
    "references",
    "appendix",
    "acknowledgments",
    "afterword",
    "conclusion",
    "originality_statement",
    "authorization",
}

_FRONT_MATTER = "FRONT_MATTER"
_TOC = "TOC"
_MAIN_BODY = "MAIN_BODY"
_BACK_MATTER = "BACK_MATTER"

_FRONT_ONLY_TYPES = {
    "cover",
    "title",
    "chinese_abstract",
    "chinese_abstract_body",
    "chinese_abstract_key",
    "english_abstract",
    "english_abstract_body",
    "english_abstract_key",
}
_SECTION_BODY_TYPES = {
    "chinese_abstract": "chinese_abstract_body",
    "english_abstract": "english_abstract_body",
    "introduction": "introduction_body",
    "references": "references_entry",
    "references_category": "references_entry",
    "conclusion": "conclusion_body",
    "acknowledgments": "acknowledgments_body",
    "afterword": "afterword_body",
    "originality_statement": "originality_statement_body",
    "authorization": "authorization_body",
    "appendix": "appendix_body",
    "appendix_subheading": "appendix_body",
}


@dataclass(frozen=True)
class _PaperSemanticState:
    """Persistent document semantics carried by one beam path."""

    phase: str = _FRONT_MATTER
    active_section: str | None = None
    previous_type: str | None = None
    heading_level: int | None = None


@dataclass(frozen=True)
class _BeamPath:
    score: float
    selected: tuple[PaperCandidate, ...]
    reasons: tuple[str, ...]
    state: _PaperSemanticState = _PaperSemanticState()
    decision_scores: tuple[float, ...] = ()
    runner_up_scores: tuple[float | None, ...] = ()
    decision_margins: tuple[float | None, ...] = ()

    @property
    def previous_type(self) -> str | None:
        return self.state.previous_type


def _is_heading(type_id: str) -> bool:
    return type_id.startswith("heading") and type_id[-1:].isdigit()


def _heading_level(type_id: str) -> int | None:
    return int(type_id[-1]) if _is_heading(type_id) else None


def _is_toc_item(type_id: str) -> bool:
    return type_id in {"toc", "toc1", "toc2", "toc3", "toc4", "toc_field"}


def _is_reference_entry(type_id: str) -> bool:
    return type_id == "references_entry"


def _is_front_only(type_id: str) -> bool:
    return type_id in _FRONT_ONLY_TYPES


def _is_structural_boundary(type_id: str) -> bool:
    return (
        type_id in _SECTION_TYPES
        or _is_heading(type_id)
        or _is_toc_item(type_id)
        or type_id in {"appendix_subheading", "references_category"}
    )


def _section_body_candidate(
    state: _PaperSemanticState,
    feature: PaperParagraphFeatures,
    row: Sequence[PaperCandidate],
) -> PaperCandidate | None:
    """Materialize the active section's body semantics as a candidate."""

    if state.active_section is None or feature.is_blank or feature.is_table:
        return None
    if any(
        candidate.type_id in {"chinese_abstract_key", "english_abstract_key"}
        for candidate in row
    ):
        return None
    if any(
        _is_structural_boundary(candidate.type_id)
        or candidate.type_id in {"figure", "table", "equation", "signature", "date"}
        for candidate in row
    ):
        return None
    type_id = _SECTION_BODY_TYPES.get(state.active_section)
    if type_id is None or any(candidate.type_id == type_id for candidate in row):
        return None
    return PaperCandidate(
        type_id=type_id,
        score=0.58,
        source="active-section-context",
        evidence=(f"active-section:{state.active_section}", "section-body-propagation"),
    )


def _state_adjustment(
    state: _PaperSemanticState,
    candidate: PaperCandidate,
    *,
    in_toc: bool,
) -> tuple[float, str]:
    """Apply phase and active-section constraints to one candidate."""

    type_id = candidate.type_id
    if state.phase != _FRONT_MATTER and _is_front_only(type_id):
        return -3.4, "phase-front-only-veto"

    active_body = _SECTION_BODY_TYPES.get(state.active_section or "")
    if active_body is not None:
        if type_id == active_body:
            return 0.48, "active-section-body"
        if type_id == "body":
            return -0.34, "generic-body-in-active-section"

    if state.phase == _TOC and in_toc and not _is_toc_item(type_id) and type_id != "body":
        return -1.1, "toc-phase-boundary"
    return 0.0, "state-compatible"


def _next_state(
    state: _PaperSemanticState,
    candidate: PaperCandidate,
) -> _PaperSemanticState:
    """Advance the persistent phase, section, and heading context."""

    type_id = candidate.type_id
    phase = state.phase
    active_section = state.active_section
    heading_level = state.heading_level

    if _is_toc_item(type_id):
        phase = _TOC
        active_section = None
    elif type_id == "heading1":
        phase = _MAIN_BODY
        active_section = None
        heading_level = 1
    elif _is_heading(type_id):
        phase = _MAIN_BODY if phase in {_TOC, _FRONT_MATTER} else phase
        active_section = None
        heading_level = _heading_level(type_id)
    elif type_id in {"chinese_abstract", "english_abstract"}:
        phase = _FRONT_MATTER
        active_section = type_id
    elif type_id in {"chinese_abstract_key", "english_abstract_key"}:
        active_section = None
    elif type_id == "introduction":
        phase = _MAIN_BODY
        active_section = type_id
    elif type_id in {"originality_statement", "authorization"}:
        phase = _FRONT_MATTER
        active_section = type_id
    elif type_id in {
        "references",
        "conclusion",
        "acknowledgments",
        "afterword",
        "appendix",
    }:
        phase = _BACK_MATTER
        active_section = type_id
    elif type_id == "references_category":
        phase = _BACK_MATTER
        active_section = "references"
    elif type_id == "appendix_subheading":
        phase = _BACK_MATTER
        active_section = "appendix"

    return _PaperSemanticState(
        phase=phase,
        active_section=active_section,
        previous_type=type_id,
        heading_level=heading_level,
    )


def _confidence(selected_score: float, decision_margin: float | None) -> float:
    """Return bounded decision strength, never a probability estimate."""

    margin_bonus = max(0.0, min(1.0, decision_margin or 0.0)) * 0.25
    return max(0.0, min(1.0, selected_score + margin_bonus))


def _introduction_body_window(
    index: int,
    features: Sequence[PaperParagraphFeatures],
    context: PaperDocumentContext,
) -> bool:
    introduction = context.anchor("introduction")
    if introduction is None or index <= introduction:
        return False
    first_heading_after_introduction = len(features)
    for later in range(introduction + 1, len(features)):
        feature = features[later]
        if feature.numeric_heading_level == 1 and feature.heading_number_prefix:
            first_heading_after_introduction = later
            break
    return index < first_heading_after_introduction


def _front_boundary(context: PaperDocumentContext) -> int | None:
    boundaries = [
        value
        for name, value in context.section_anchors.items()
        if name
        in {
            "originality_statement",
            "authorization",
            "chinese_abstract",
            "english_abstract",
            "toc",
            "introduction",
            "body",
        }
        and value is not None
    ]
    return min(boundaries) if boundaries else None


def _context_adjustment(
    index: int,
    feature: PaperParagraphFeatures,
    candidate: PaperCandidate,
    context: PaperDocumentContext,
    state: _PaperSemanticState,
    features: Sequence[PaperParagraphFeatures],
) -> tuple[float, str]:
    type_id = candidate.type_id
    adjustment = 0.0
    reasons: list[str] = []
    in_toc = context.is_toc_position(index)

    if in_toc:
        if _is_toc_item(type_id):
            adjustment += 0.85
            reasons.append("toc-position")
        elif type_id == "body":
            adjustment -= 0.45
            reasons.append("toc-body-penalty")
        elif type_id in _SECTION_TYPES or _is_heading(type_id) or _is_reference_entry(type_id):
            adjustment -= 3.2
            reasons.append("toc-veto")
    elif _is_toc_item(type_id):
        adjustment -= 2.4
        reasons.append("outside-toc-penalty")

    if type_id == "title":
        if state.phase != _FRONT_MATTER:
            adjustment -= 3.0
            reasons.append("title-outside-front-matter")
        else:
            first_front_boundary = _front_boundary(context)
            if first_front_boundary is not None and index >= first_front_boundary:
                adjustment -= 3.0
                reasons.append("title-after-front-boundary")
            else:
                adjustment += 0.35
                reasons.append("pre-front-title-position")

    if type_id == "references":
        if context.references_anchor == index and not in_toc:
            adjustment += 0.45
            reasons.append("reference-anchor")
        else:
            adjustment -= 1.4
            reasons.append("non-anchor-reference-title")
    elif _is_reference_entry(type_id):
        if context.is_reference_position(index):
            adjustment += 0.85
            reasons.append("reference-range")
        elif context.references_anchor is None:
            adjustment -= 1.45
            reasons.append("no-reference-anchor")
        else:
            adjustment -= 0.85
            reasons.append("outside-reference-range")
    elif type_id == "body" and context.is_reference_position(index) and feature.reference_number_prefix:
        adjustment -= 0.75
        reasons.append("explicit-reference-prefix")

    if type_id == "english_abstract":
        if title_key(feature.raw_text) != "abstract":
            adjustment -= 2.5
            reasons.append("not-exact-abstract-title")
        elif context.body_anchor is None or index <= context.body_anchor:
            adjustment += 0.35
            reasons.append("front-abstract-position")
        else:
            adjustment -= 2.8
            reasons.append("abstract-after-body")
    elif type_id == "chinese_abstract":
        if context.body_anchor is not None and index > context.body_anchor:
            adjustment -= 1.6
            reasons.append("abstract-after-body")

    if type_id == "introduction":
        if in_toc:
            adjustment -= 2.0
        elif context.anchor("introduction") == index:
            adjustment += 0.4
            reasons.append("introduction-anchor")
        elif context.body_anchor is not None and index > context.body_anchor:
            adjustment -= 1.4
            reasons.append("late-introduction-title")

    if _is_heading(type_id):
        if feature.heading_number_prefix:
            adjustment += 0.35
            reasons.append("numbered-heading")
        elif candidate.source in {"word-heading-style", "word-outline-level"}:
            stable_style = context.has_stable_style(feature.style_name)
            if feature.outline_level is not None or stable_style:
                adjustment += 0.12
                reasons.append("stable-heading-physical-context")
                if feature.bold is True:
                    adjustment += 0.08
                    reasons.append("bold-heading-context")
                if feature.font_size is not None:
                    adjustment += 0.04
                    reasons.append("font-size-heading-context")
                if feature.alignment in {"center", "right", "left"}:
                    adjustment += 0.03
                    reasons.append("alignment-heading-context")
            else:
                adjustment -= 1.2
                reasons.append("insufficient-unnumbered-heading-context")
        if context.is_reference_position(index) and type_id != "heading1":
            adjustment -= 0.6
            reasons.append("heading-inside-reference-range")

    if type_id == "introduction_body":
        if _introduction_body_window(index, features, context):
            adjustment += 0.25
            reasons.append("introduction-body-window")
        else:
            adjustment -= 1.0
            reasons.append("outside-introduction-window")

    state_adjustment, state_reason = _state_adjustment(
        state,
        candidate,
        in_toc=in_toc,
    )
    adjustment += state_adjustment
    reasons.append(state_reason)

    return adjustment, ";".join(reasons) or "local-candidate-score"


def _transition(
    state: _PaperSemanticState,
    current_type: str,
    *,
    in_toc: bool,
) -> tuple[float, str]:
    previous_type = state.previous_type
    if previous_type is None:
        return 0.0, "document-start"
    if _is_toc_item(previous_type) and _is_toc_item(current_type):
        return 0.65, "toc-continuation"
    if _is_toc_item(previous_type) and _is_heading(current_type):
        if in_toc:
            return -0.55, "toc-to-heading-penalty"
        return 0.0, "toc-to-main-body"
    if _is_toc_item(previous_type) and current_type == "body":
        return 0.1, "toc-body-boundary"
    if previous_type in {"references", "references_category"} and _is_reference_entry(current_type):
        return 1.15, "references-to-entry"
    if _is_reference_entry(previous_type) and _is_reference_entry(current_type):
        return 0.65, "reference-entry-continuation"
    if _is_reference_entry(previous_type) and current_type in {"acknowledgments", "afterword", "appendix"}:
        return 0.35, "reference-block-closed"
    if previous_type == "references" and _is_heading(current_type):
        return -1.0, "references-to-heading-penalty"
    if previous_type == "introduction" and current_type in {"body", "introduction_body"}:
        return 0.45, "introduction-body-continuation"
    if previous_type == "introduction" and current_type == "heading1":
        return 0.25, "introduction-to-main-heading"

    active_body = _SECTION_BODY_TYPES.get(state.active_section or "")
    if active_body is not None and current_type == active_body:
        return 0.7, "active-section-continuation"
    if current_type == "body" and state.active_section is not None:
        return -0.35, "generic-body-section-boundary"

    previous_level = state.heading_level or _heading_level(previous_type)
    current_level = _heading_level(current_type)
    if previous_level is not None and current_level is not None:
        delta = current_level - previous_level
        if delta == 1:
            return 0.45, "heading-next-level"
        if delta == 0:
            return 0.05, "heading-same-level"
        if delta < 0:
            return 0.2, "heading-new-ancestor"
        return -1.15 * (delta - 1), "heading-level-jump-penalty"
    return 0.0, "neutral-transition"


def _candidate_row(
    index: int,
    feature: PaperParagraphFeatures,
    row: Sequence[PaperCandidate],
    context: PaperDocumentContext,
    state: _PaperSemanticState,
    features: Sequence[PaperParagraphFeatures],
) -> tuple[tuple[PaperCandidate, float, str], ...]:
    values: list[PaperCandidate] = list(row)
    contextual = _section_body_candidate(state, feature, values)
    if contextual is not None:
        values.append(contextual)
    if any(candidate.source == "section-title" for candidate in values):
        values = [candidate for candidate in values if candidate.type_id != "title"]

    result: list[tuple[PaperCandidate, float, str]] = []
    for candidate in merge_candidates(values):
        adjustment, reason = _context_adjustment(
            index, feature, candidate, context, state, features
        )
        if candidate.hard and adjustment <= -2.0:
            continue
        effective = candidate.score + adjustment
        result.append((candidate, effective, reason))
    return tuple(sorted(result, key=lambda item: (-item[1], item[0].type_id)))


def decode_document(
    features: Sequence[PaperParagraphFeatures],
    candidates: Sequence[Sequence[PaperCandidate]],
    context: PaperDocumentContext,
    *,
    beam_width: int = 8,
) -> tuple[PaperShadowNode, ...]:
    """Select one globally coherent candidate per paragraph."""

    if len(features) != len(candidates):
        raise ValueError("Paper feature/candidate sequence length mismatch")
    if not features:
        return ()
    beam: list[_BeamPath] = [_BeamPath(0.0, (), ())]
    for index, feature in enumerate(features):
        next_paths: list[_BeamPath] = []
        for path in beam:
            row = _candidate_row(index, feature, candidates[index], context, path.state, features)
            scored_row = tuple(
                (
                    candidate,
                    effective
                    + _transition(
                        path.state,
                        candidate.type_id,
                        in_toc=context.is_toc_position(index),
                    )[0],
                )
                for candidate, effective, _reason in row
            )
            for candidate, effective, context_reason in row:
                transition_score, transition_reason = _transition(
                    path.state,
                    candidate.type_id,
                    in_toc=context.is_toc_position(index),
                )
                decision_score = effective + transition_score
                runner_up = max(
                    (
                        value
                        for other, value in scored_row
                        if other.type_id != candidate.type_id
                    ),
                    default=None,
                )
                decision_margin = (
                    decision_score - runner_up if runner_up is not None else None
                )
                next_paths.append(
                    _BeamPath(
                        score=path.score + effective + transition_score,
                        selected=path.selected + (candidate,),
                        reasons=path.reasons
                        + (f"{context_reason};{transition_reason}",),
                        state=_next_state(path.state, candidate),
                        decision_scores=path.decision_scores + (decision_score,),
                        runner_up_scores=path.runner_up_scores + (runner_up,),
                        decision_margins=path.decision_margins + (decision_margin,),
                    )
                )
        if not next_paths:
            raise ValueError(f"No decodable candidates at paragraph index {index}")
        next_paths.sort(key=lambda path: (-path.score, tuple(candidate.type_id for candidate in path.selected)))
        beam = next_paths[: max(1, beam_width)]

    best = beam[0]
    nodes: list[PaperShadowNode] = []
    for index, (
        feature,
        selected,
        reason,
        decision_score,
        runner_up_score,
        decision_margin,
    ) in enumerate(
        zip(
            features,
            best.selected,
            best.reasons,
            best.decision_scores,
            best.runner_up_scores,
            best.decision_margins,
        )
    ):
        summary_items = [
            f"{candidate.type_id}:{candidate.score:.2f}:{candidate.source}"
            for candidate in candidates[index]
        ]
        if not any(candidate.type_id == selected.type_id for candidate in candidates[index]):
            summary_items.append(
                f"{selected.type_id}:{selected.score:.2f}:{selected.source}"
            )
        summary = tuple(summary_items)
        evidence = tuple(dict.fromkeys(selected.evidence + (f"transition:{reason}",)))
        nodes.append(
            PaperShadowNode(
                paragraph_id=feature.paragraph_id,
                paragraph_index=feature.paragraph_index,
                existing_type_id=feature.legacy_type_id,
                type_id=selected.type_id,
                confidence=_confidence(selected.score, decision_margin),
                selected_score=selected.score,
                decision_score=decision_score,
                runner_up_score=runner_up_score,
                decision_margin=decision_margin,
                candidate_summary=summary,
                evidence=evidence,
                reason=reason,
            )
        )
    return tuple(nodes)


global_decode = decode_document


__all__ = ["decode_document", "global_decode"]
