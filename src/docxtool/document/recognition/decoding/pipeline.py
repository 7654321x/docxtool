"""Whole-document beam decoding pipeline."""

from __future__ import annotations

from dataclasses import asdict, replace
import hashlib
import math
import re
from typing import Any

from docx.oxml.ns import qn

from ...classifier import is_standalone_closing
from ..candidates import Candidate, DEFAULT_PROVIDERS
from ..compatibility import to_paragraph_type
from ..config import DEFAULT_CONFIG, RecognitionConfig
from ..features import detect_mode, extract_blocks, extract_features
from ..context.front import _body_like
from ..context.tail import _signature_date_like, _signature_org_shape
from ..global_context import analyze_document_context
from ..model import ParagraphType, RecognitionSummary, SectionKind
from ..numbering import resolve_native_numbering_levels
from ..validators import reconcile_sequence_reviews, validate_diagnostics
from ..version import (
    RECOGNITION_DIAGNOSTIC_SCHEMA_VERSION,
    RECOGNITION_ENGINE_VERSION,
    RECOGNITION_VERSION_TAG,
)
from .candidate_selection import _candidates, _limit_candidates, _mode_as_legacy
from .model import MAIN_TITLE_BLOCK_TYPES, _Beam, _Context, _RuntimeBeam, _TraceStep, _materialize_beam
from .review import _review_assessment
from .transitions import _hard_veto, _transition


_BOUNDARY_BLOCK_KINDS = frozenset({"table", "image", "page_break", "section_break"})
_NEIGHBOR_WINDOW = 8
_PPR, _RUN, _RPR, _TEXT, _SECTION = (qn(f"w:{name}") for name in ("pPr", "r", "rPr", "t", "sectPr"))


def _resolve_boundaries_before(
    blocks,
    paragraph_blocks,
) -> tuple[bool, ...]:
    """Resolve physical boundaries once for every decoded paragraph."""
    boundaries: list[bool] = []
    previous = None
    for block in paragraph_blocks:
        start_index = previous.index + 1 if previous is not None else 0
        has_intervening_boundary = any(
            item.kind in _BOUNDARY_BLOCK_KINDS
            for item in blocks[start_index:block.index]
        )
        boundaries.append(
            bool(
                block.page_break_before
                or (
                    previous is not None
                    and (previous.page_break_after or previous.section_break)
                )
                or has_intervening_boundary
            )
        )
        previous = block
    return tuple(boundaries)


def _prune_beams(next_beams: list[_Beam], beam_width: int):
    """Preserve (-score, full types, full reasons) order using ranked prefixes.

    All paths at a given decoding step have the same length. Lexicographic
    ordering therefore equals (prefix rank, newly appended token). Rankings
    are recomputed for the surviving paths, independently of score order.
    """
    next_beams.sort(
        key=lambda beam: (-beam.score, beam.type_path_key, beam.reason_path_key)
    )
    selected = next_beams[:beam_width]
    type_ranks = {
        key: rank
        for rank, key in enumerate(sorted({beam.type_path_key for beam in selected}))
    }
    reason_ranks = {
        key: rank
        for rank, key in enumerate(sorted({beam.reason_path_key for beam in selected}))
    }
    return selected, type_ranks, reason_ranks


def _source_gap_check(data):
    """Use retained physical blocks to spot content omitted by preview."""
    positions: dict[int, int] = {}
    blanks = set()
    barriers = [0]
    for kind, index, source, *rest in getattr(data, "source_body_blocks", ()):
        blank = False
        if kind == "paragraph":
            positions[index] = len(barriers) - 1
            features = rest[0]
            if not (features.source_physical_text or features.page_break_before or features.native_numbering):
                blank = all(
                    (part.tag == _PPR and part.find(_SECTION) is None)
                    or (part.tag == _RUN and all(
                        child.tag == _RPR or (child.tag == _TEXT and not child.text)
                        for child in part
                    ))
                    for part in source._element
                )
        if blank:
            blanks.add(index)
        barriers.append(barriers[-1] + int(not blank))

    def permits(left, right):
        left_index = getattr(getattr(left.raw_reference, "features", None), "source_physical_paragraph_index", None)
        right_index = getattr(getattr(right.raw_reference, "features", None), "source_physical_paragraph_index", None)
        first, last = positions.get(left_index), positions.get(right_index)
        if first is not None and last is not None and first < last:
            return barriers[last] == barriers[first + 1]
        # Synthetic recognition inputs and several logical spans in a single
        # physical paragraph have no intervening physical blocks to check.
        return True

    return permits, blanks


def _soft_line_tail(block, previous, current):
    """Recover the last logical neighbour without splitting the physical block."""
    if ("\n" not in block.text or previous.native_numbering_present or block.has_image
            or block.section_break or block.page_break_after or "\f" in block.text):
        return None
    lines = [part.strip() for part in block.text.split("\n") if part.strip()]
    if len(lines) < 2:
        return None
    tail = extract_features(replace(block, text=lines[-1], raw_reference=None))
    if _signature_org_shape(tail) and _signature_date_like(current):
        return ParagraphType.SIGNATURE_ORG
    first = extract_features(replace(block, text=lines[0], raw_reference=None))
    if _signature_date_like(tail) and len(lines) == 2 and _signature_org_shape(first):
        return ParagraphType.SIGNATURE_DATE
    if first.numbering_prefix and _body_like(tail) and not tail.key_value_label and not tail.recipient_match:
        return ParagraphType.BODY
    return None


def apply_recognition(
    data: Any,
    config: RecognitionConfig | None = None,
    *,
    providers=DEFAULT_PROVIDERS,
) -> None:
    """Resolve all text blocks using a width-12 beam and preserve diagnostics."""
    config = config or DEFAULT_CONFIG
    blocks = extract_blocks(data)
    execution_mode = config.mode
    source_gap_permits, blanks = _source_gap_check(data)
    if blanks and getattr(data, "strict_preservation", False) and execution_mode == "authoritative":
        # Structural import omits pure layout blanks. Match its semantic
        # neighbours while keeping every physical paragraph and source index.
        visible = [b for b in blocks if not (
            b.kind == "empty" and not b.page_break_before and not b.page_break_after and not b.section_break
            and getattr(b.raw_reference.features, "source_physical_paragraph_index", None) in blanks
        )]
        retained = []
        blank_count = 0
        for b in visible:
            retained.append(replace(b, index=len(retained), preceding_blank_count=min(
                b.preceding_blank_count, blank_count
            )))
            blank_count = blank_count + 1 if b.kind == "empty" else 0
        blocks = tuple(retained)
    paragraph_blocks = [
        block
        for block in blocks
        if block.paragraph_index is not None and block.kind in {"paragraph", "empty", "caption"}
    ]
    boundaries_before = _resolve_boundaries_before(blocks, paragraph_blocks)
    extracted = []
    for pos, block in enumerate(paragraph_blocks):
        previous = paragraph_blocks[pos - 1] if pos else None
        following = paragraph_blocks[pos + 1] if pos + 1 < len(paragraph_blocks) else None
        extracted.append(extract_features(block, previous, following))
    extracted = resolve_native_numbering_levels(extracted)
    document_context = analyze_document_context(extracted)
    decision = detect_mode(extracted)
    mode = decision.mode
    beams = [_RuntimeBeam(0.0)]
    type_path_ranks = {(0, ""): 0}
    reason_path_ranks = {(0, ""): 0}
    candidate_trace: list[dict[str, Any]] = []
    all_veto_positions: set[int] = set()
    for pos, (block, features) in enumerate(zip(paragraph_blocks, extracted)):
        previous_features = extracted[pos - 1] if pos else None
        next_beams: list[_RuntimeBeam] = []
        beam_lifecycles = []
        boundary_before = boundaries_before[pos]
        lookahead = extracted[pos + 1 : pos + 1 + _NEIGHBOR_WINDOW]
        # Strict import keeps layout blanks that structural preview removes.
        # Short-title context may skip such blanks without crossing a section,
        # explicit page break, or another block in the document flow.
        following_in_flow = None
        for distance, item in enumerate(lookahead, start=1):
            if boundaries_before[pos + distance] or item.block_index != block.index + distance:
                break
            if item.compact_text:
                if source_gap_permits(block, paragraph_blocks[pos + distance]):
                    following_in_flow = item
                break
        preceding_distance = block.preceding_blank_count + 1
        preceding_pos = pos - preceding_distance
        has_preceding_in_flow = (
            preceding_distance <= _NEIGHBOR_WINDOW
            and preceding_pos >= 0
            and block.index - paragraph_blocks[preceding_pos].index == preceding_distance
            and not any(boundaries_before[preceding_pos + 1 : pos + 1])
            and source_gap_permits(paragraph_blocks[preceding_pos], block)
        )
        tail_type = None
        if (has_preceding_in_flow and preceding_distance == 1 and execution_mode == "authoritative"
                and getattr(data, "strict_preservation", False)):
            tail_type = _soft_line_tail(paragraph_blocks[preceding_pos], previous_features, features)
        # Default providers also inspect the recent paragraph-type history
        # (notably glossary continuation). Cache only identical contexts;
        # injected providers remain uncached because they may be stateful.
        paragraph_candidates: dict[
            tuple[ParagraphType | None, tuple[ParagraphType, ...]], tuple[Candidate, ...]
        ] = {}
        for beam in beams:
            context = _Context(
                mode,
                beam.recent_types[-1] if beam.recent_types else None,
                pos,
                previous_types=beam.recent_types,
                following_features=tuple(lookahead),
                boundary_before=boundary_before,
                document_context=document_context,
                main_title_started=beam.main_title_started,
                main_title_closed=beam.main_title_closed,
                previous_in_flow=(
                    tail_type or beam.recent_types[-preceding_distance]
                    if has_preceding_in_flow and preceding_distance <= len(beam.recent_types)
                    else None
                ),
                following_in_flow=following_in_flow,
            )
            cache_key = (context.previous_type, context.previous_types)
            if providers is DEFAULT_PROVIDERS and cache_key in paragraph_candidates:
                raw_candidates = paragraph_candidates[cache_key]
            else:
                raw_candidates = tuple(
                    _candidates(
                        block, features, context, previous_features, lookahead, config, providers
                    )
                )
                if providers is DEFAULT_PROVIDERS:
                    paragraph_candidates[cache_key] = raw_candidates
            vetoed_candidates = []
            non_vetoed_candidates = []
            for candidate in raw_candidates:
                if _hard_veto(candidate, features, mode, context, block):
                    vetoed_candidates.append(candidate)
                else:
                    non_vetoed_candidates.append(candidate)
            limited_candidates = tuple(_limit_candidates(list(raw_candidates), config))
            eligible_candidates = tuple(
                _limit_candidates(non_vetoed_candidates, config)
            )
            hard_types = {
                item.paragraph_type for item in eligible_candidates if item.hard
            }
            competitive_candidates = tuple(
                candidate
                for candidate in eligible_candidates
                if not hard_types or candidate.paragraph_type in hard_types
            )
            beam_lifecycles.append(
                (
                    raw_candidates,
                    limited_candidates,
                    tuple(vetoed_candidates),
                    eligible_candidates,
                    competitive_candidates,
                )
            )
            for candidate in competitive_candidates:
                reason = f"{candidate.source}:{','.join(candidate.evidence)}"
                section = candidate.section_hint or SectionKind.BODY
                title_block_started = (
                    beam.main_title_started
                    or candidate.paragraph_type in MAIN_TITLE_BLOCK_TYPES
                )
                title_block_closed = beam.main_title_closed or (
                    title_block_started
                    and candidate.paragraph_type not in MAIN_TITLE_BLOCK_TYPES
                )
                next_beams.append(
                    _RuntimeBeam(
                        score=beam.score
                        + candidate.score
                        + _transition(
                            context.previous_type,
                            candidate,
                            beam.last_section,
                            mode,
                            boundary_before,
                            context.document_context.front_line_evidence(context.index)
                            if context.document_context is not None
                            else None,
                        ),
                        step=_TraceStep(
                            beam.step, candidate.paragraph_type, reason, section,
                            limited_candidates, candidate, raw_candidates,
                            tuple(vetoed_candidates), eligible_candidates,
                            competitive_candidates,
                        ),
                        recent_types=(
                            beam.recent_types + (candidate.paragraph_type,)
                        )[-_NEIGHBOR_WINDOW:],
                        last_section=section,
                        main_title_started=title_block_started,
                        main_title_closed=title_block_closed,
                        type_path_key=(
                            type_path_ranks[beam.type_path_key],
                            candidate.paragraph_type.value,
                        ),
                        reason_path_key=(
                            reason_path_ranks[beam.reason_path_key], reason
                        ),
                    )
                )
        if not next_beams:
            if execution_mode == "authoritative":
                raise RuntimeError(
                    "RECOGNITION_ALL_CANDIDATES_VETOED: "
                    f"paragraph_index={features.paragraph_index}"
                )
            all_veto_positions.add(pos)
            fallback = Candidate(
                ParagraphType.BODY,
                0.0,
                "candidate-conflict",
                ("all-candidates-vetoed",),
                section_hint=SectionKind.BODY,
            )
            next_beams = [
                _RuntimeBeam(
                    score=beam.score,
                    step=_TraceStep(
                        beam.step, ParagraphType.BODY,
                        "candidate-conflict:all-candidates-vetoed",
                        SectionKind.BODY, limited_candidates, fallback,
                        raw_candidates, vetoed_candidates, eligible_candidates,
                        (fallback,),
                    ),
                    recent_types=(beam.recent_types + (ParagraphType.BODY,))[-_NEIGHBOR_WINDOW:],
                    last_section=SectionKind.BODY,
                    main_title_started=beam.main_title_started,
                    main_title_closed=beam.main_title_closed or beam.main_title_started,
                    type_path_key=(
                        type_path_ranks[beam.type_path_key],
                        ParagraphType.BODY.value,
                    ),
                    reason_path_key=(
                        reason_path_ranks[beam.reason_path_key],
                        "candidate-conflict:all-candidates-vetoed",
                    ),
                )
                for beam, (
                    raw_candidates, limited_candidates, vetoed_candidates,
                    eligible_candidates, _competitive_candidates,
                ) in zip(beams, beam_lifecycles)
            ]
        beams, type_path_ranks, reason_path_ranks = _prune_beams(
            next_beams, config.beam_width
        )
    diagnostics = []
    candidate_summary: dict[int, tuple[Candidate, ...]] = {}
    competitive_candidate_summary: dict[int, tuple[Candidate, ...]] = {}
    if beams:
        best = _materialize_beam(beams[0])
        if config.enable_diagnostics:
            for position, (block, features) in enumerate(
                zip(paragraph_blocks, extracted)
            ):
                options = best.candidate_options[position]
                raw_options = best.raw_candidate_options[position]
                vetoed_options = best.vetoed_candidate_options[position]
                eligible_options = best.eligible_candidate_options[position]
                competitive_options = best.competitive_candidate_options[position]
                boundary_before = boundaries_before[position]
                candidate_trace.append(
                    {
                        "paragraph_index": features.paragraph_index,
                        "candidate_count": len(options),
                        "raw_candidate_count": len(raw_options),
                        "vetoed_candidate_count": len(vetoed_options),
                        "eligible_candidate_count": len(eligible_options),
                        "competitive_candidate_count": len(competitive_options),
                        "candidates": [
                            {
                                "type": item.paragraph_type.value,
                                "score": item.score,
                                "source": item.source,
                                "hard": item.hard,
                                "evidence": item.evidence,
                                "vetoes": sorted(value.value for value in item.vetoes),
                                "contributions": [
                                    {
                                        "source": part.source,
                                        "score": part.score,
                                        "evidence": list(part.evidence),
                                        "hard": part.hard,
                                        "vetoes": sorted(value.value for value in part.vetoes),
                                    }
                                    for part in item.contributions
                                ],
                            }
                            for item in options
                        ],
                        "vetoed_candidates": [
                            {
                                "type": item.paragraph_type.value,
                                "score": item.score,
                                "source": item.source,
                                "hard": item.hard,
                            }
                            for item in vetoed_options
                        ],
                        "raw_candidate_types": [
                            item.paragraph_type.value for item in raw_options
                        ],
                        "eligible_candidate_types": [
                            item.paragraph_type.value for item in eligible_options
                        ],
                        "competitive_candidate_types": [
                            item.paragraph_type.value for item in competitive_options
                        ],
                        "boundary_before": boundary_before,
                    }
                )
        for position, (block, features, type_value, reason, section) in enumerate(
            zip(paragraph_blocks, extracted, best.types, best.reasons, best.sections)
        ):
            paragraph = getattr(block, "raw_reference", None)
            if paragraph is None:
                continue
            existing_meta = dict(getattr(paragraph, "meta", {}) or {})
            legacy_record = existing_meta.get("legacy_type_id")
            legacy_type_id = (
                legacy_record.get("value") if isinstance(legacy_record, dict) else legacy_record
            ) or paragraph.type_id
            compatible = to_paragraph_type(type_value)
            # Narrow legacy compatibility: concatenated responsibility labels
            # used to be split into Word manual lines. Ordinary key:value
            # fields, including one responsibility label, stay generic.
            if (
                type_value == ParagraphType.KEY_VALUE
                and features.key_value_label == "责任单位"
                and len(re.findall(
                    r"责\s*任\s*单\s*位\s*[:：]", features.raw_text
                )) >= 2
            ):
                compatible = "responsibility_line"
            mapping_failed = compatible is None
            mapping_applied = execution_mode == "authoritative" and not mapping_failed
            if mapping_applied:
                paragraph.type_id = compatible
            final_type_id = paragraph.type_id
            meta = existing_meta
            if not isinstance(meta.get("legacy_type_id"), dict):
                meta["legacy_type_id"] = {
                    "value": legacy_type_id,
                    "source": "observed_input",
                    "recognition_version": RECOGNITION_VERSION_TAG,
                }
            options = (
                best.candidate_options[position] if position < len(best.candidate_options) else ()
            )
            raw_options = (
                best.raw_candidate_options[position]
                if position < len(best.raw_candidate_options)
                else options
            )
            vetoed_options = (
                best.vetoed_candidate_options[position]
                if position < len(best.vetoed_candidate_options)
                else ()
            )
            eligible_options = (
                best.eligible_candidate_options[position]
                if position < len(best.eligible_candidate_options)
                else ()
            )
            competitive_options = (
                best.competitive_candidate_options[position]
                if position < len(best.competitive_candidate_options)
                else ()
            )
            candidate_summary[features.paragraph_index] = tuple(options)
            competitive_candidate_summary[features.paragraph_index] = tuple(competitive_options)
            selected = (
                best.selected_candidates[position]
                if position < len(best.selected_candidates)
                else None
            )
            if selected is not None and selected.paragraph_type != type_value:
                selected = next(
                    (item for item in competitive_options if item.paragraph_type == type_value), None
                )
            final_score = selected.score if selected else 0.0

            scores = [item.score for item in options]
            max_score = max(scores, default=0.0)
            weights = [math.exp(score - max_score) for score in scores]
            denominator = sum(weights)
            selected_index = next(
                (index for index, item in enumerate(options) if item.paragraph_type == type_value),
                None,
            )
            local_confidence = (
                weights[selected_index] / denominator
                if selected_index is not None and denominator > 0
                else 0.0
            )
            competing_scores = sorted(
                (item.score for item in options if item.paragraph_type != type_value), reverse=True
            )
            margin = final_score - competing_scores[0] if competing_scores else None

            competitive_scores = [item.score for item in competitive_options]
            competitive_max_score = max(competitive_scores, default=0.0)
            competitive_weights = [
                math.exp(score - competitive_max_score) for score in competitive_scores
            ]
            competitive_denominator = sum(competitive_weights)
            competitive_selected_index = next(
                (
                    index
                    for index, item in enumerate(competitive_options)
                    if item.paragraph_type == type_value
                ),
                None,
            )
            competitive_local_confidence = (
                competitive_weights[competitive_selected_index] / competitive_denominator
                if competitive_selected_index is not None and competitive_denominator > 0
                else 0.0
            )
            competitive_competing_scores = sorted(
                (
                    item.score
                    for item in competitive_options
                    if item.paragraph_type != type_value
                ),
                reverse=True,
            )
            competitive_margin = (
                final_score - competitive_competing_scores[0]
                if competitive_competing_scores
                else None
            )
            previous_type = best.types[position - 1] if position else None
            previous_section = best.sections[position - 1] if position else None
            boundary_before = boundaries_before[position]
            transition_contribution = _transition(
                previous_type,
                selected or Candidate(type_value, final_score, "selected"),
                previous_section,
                mode,
                boundary_before,
                document_context.front_line_evidence(position),
            )
            review_legacy_type_id = legacy_type_id if config.enable_legacy_candidates else ""
            review_confidence, review_level, review_reasons, evidence_summary = _review_assessment(
                selected,
                features,
                review_legacy_type_id,
                compatible,
                mapping_failed,
                final_score,
                competitive_margin,
                config,
                execution_mode,
                document_context.heading_reasons(position),
            )
            if position in all_veto_positions:
                review_confidence = 0.0
                review_level = "critical_review"
                review_reasons = ["ALL_CANDIDATES_VETOED"]
                evidence_summary = ["all-candidates-vetoed"]
            # Second-pass consistency review: strong region anchors flag
            # implausible types but never force a new semantic classification.
            region = document_context.region_for(position)
            region_conflict = bool(
                region is not None and region.confidence >= 0.85 and (
                    (region.region == "front" and type_value in {
                        ParagraphType.SIGNATURE_ORG, ParagraphType.SIGNATURE_DATE,
                        ParagraphType.ATTACHMENT_NOTE, ParagraphType.ATTACHMENT_NOTE_ITEM,
                    })
                    or (region.region == "tail" and type_value in {
                        ParagraphType.MAIN_TITLE, ParagraphType.TITLE_CONTINUATION,
                        ParagraphType.DISPATCH_NUMBER, ParagraphType.ROLE_NAME,
                    })
                )
            )
            if region_conflict:
                review_reasons = [*review_reasons, "REGION_TYPE_CONFLICT"]
                if review_level not in {"critical_review", "review"}:
                    review_level = "review"
            # Keep the authoritative type unchanged. Only a complete physical
            # paragraph may supply this formatting hint, never a sentence prefix.
            if (
                final_type_id == "body" and type_value == ParagraphType.BODY
                and section == SectionKind.BODY and review_level != "critical_review"
                and meta.get("classification_kind") == "closing"
                and meta.get("classification_auto_format") is True
                and (physical := getattr(paragraph.features, "source_physical_text", None))
                and physical.strip() == (paragraph.original_text or paragraph.text).strip()
                and is_standalone_closing(physical)
            ):
                evidence_summary = [*evidence_summary, "standalone-closing"]
            meta.update(
                {
                    "document_region": region.region if region else None,
                    "document_region_confidence": region.confidence if region else 0.0,
                    "document_region_conflict": region_conflict,
                    "recognition_type": type_value.value,
                    "recognized_type": type_value.value,
                    "recognition_section": section.value,
                    "recognition_provider": reason,
                    "recognition_mode": execution_mode,
                    "document_mode": mode.value,
                    "recognition_block_index": block.index,
                    "recognition_paragraph_index": features.paragraph_index,
                    # This remains the limited, pre-veto candidate-distribution
                    # diagnostic for backwards compatibility. It is not user-facing.
                    "recognition_confidence": round(local_confidence, 4),
                    "competitive_recognition_confidence": round(
                        competitive_local_confidence, 4
                    ),
                    "review_confidence": review_confidence,
                    "review_level": review_level,
                    "recognition_evidence": evidence_summary,
                    "review_reasons": review_reasons,
                    "mapping_applied": mapping_applied,
                    "mapping_failed": mapping_failed,
                    "final_type": final_type_id,
                }
            )
            if features.numbered_heading2_colon_inline_body and final_type_id == "heading2":
                meta["numbered_heading2_colon_inline_body"] = True
            if features.numbered_heading2_period_inline_body and final_type_id == "heading2":
                meta["numbered_heading2_period_inline_body"] = True
            if (
                final_type_id == "heading1"
                and selected is not None
                and "annual-review-unnumbered-heading" in selected.evidence
            ):
                meta["unnumbered_heading"] = True
            if final_type_id == "key_value_line":
                meta["colon_bold"] = True
            if final_type_id == "glossary_item":
                content = features.content_without_numbering
                colon_pos = next(
                    (content.find(mark) for mark in ("：", ":") if content.find(mark) > 0),
                    -1,
                )
                meta.update({"glossary_item": True, "colon_pos": colon_pos})
            if final_type_id != "body":
                meta.pop("body_continuation_from_previous", None)
            paragraph.meta = meta
            diagnostics.append(
                {
                    "paragraph_index": features.paragraph_index,
                    "block_index": block.index,
                    "text_preview": hashlib.sha256(
                        features.normalized_text.encode("utf-8")
                    ).hexdigest()[: config.text_preview_length],
                    "document_mode": mode.value,
                    "recognition_mode": execution_mode,
                    "result_applied": execution_mode == "authoritative",
                    "state_before": previous_section.value
                    if previous_section
                    else SectionKind.BODY.value,
                    "state_after": section.value,
                    "front_matter": position in document_context.front_positions,
                    "document_region": region.region if region else None,
                    "document_region_confidence": region.confidence if region else 0.0,
                    "document_region_conflict": region_conflict,
                    "body_start": document_context.body_start == position,
                    "body_start_reason": document_context.body_start_reason
                    if document_context.body_start == position
                    else "",
                    "title_context_evidence": list(document_context.title_reasons(position)),
                    "heading_context_evidence": list(document_context.heading_reasons(position)),
                    "candidate_count": len(options),
                    "raw_candidate_count": len(raw_options),
                    "vetoed_candidate_count": len(vetoed_options),
                    "eligible_candidate_count": len(eligible_options),
                    "competitive_candidate_count": len(competitive_options),
                    "candidate_types": [item.paragraph_type.value for item in options],
                    "raw_candidate_types": [
                        item.paragraph_type.value for item in raw_options
                    ],
                    "vetoed_candidate_types": [
                        item.paragraph_type.value for item in vetoed_options
                    ],
                    "eligible_candidate_types": [
                        item.paragraph_type.value for item in eligible_options
                    ],
                    "competitive_candidate_types": [
                        item.paragraph_type.value for item in competitive_options
                    ],
                    "provider": reason,
                    "legacy_type": legacy_type_id,
                    "legacy_type_id": legacy_type_id,
                    "recognized_type": type_value.value,
                    "final_type": final_type_id,
                    "mapping_applied": mapping_applied,
                    "mapping_failed": mapping_failed,
                    "recognition_confidence": round(local_confidence, 4),
                    "competitive_recognition_confidence": round(
                        competitive_local_confidence, 4
                    ),
                    "review_confidence": review_confidence,
                    "review_level": review_level,
                    "evidence_summary": evidence_summary,
                    "selected_candidate_score": round(final_score, 4),
                    "document_path_score": round(best.score, 4),
                    "transition_contribution": round(transition_contribution, 4),
                    "final_score": round(final_score, 4),
                    "candidate_margin": round(margin, 4) if margin is not None else None,
                    "competitive_candidate_margin": (
                        round(competitive_margin, 4)
                        if competitive_margin is not None
                        else None
                    ),
                    "single_candidate": len(options) == 1,
                    "competitive_single_candidate": len(competitive_options) == 1,
                    "needs_review": review_level in {"review", "critical_review"},
                    "review_reasons": review_reasons,
                    "validator_actions": [],
                }
            )
    if execution_mode == "authoritative":
        setattr(data, "doc_mode", _mode_as_legacy(mode))
    report = {
        "engine_version": RECOGNITION_ENGINE_VERSION,
        "schema_version": RECOGNITION_DIAGNOSTIC_SCHEMA_VERSION,
        "config": {
            "mode": execution_mode,
            "beam_width": config.beam_width,
            "max_candidates_per_paragraph": config.max_candidates_per_paragraph,
            "diagnostics": config.enable_diagnostics,
            "review_low_score": config.review_low_score,
            "review_margin": config.review_margin,
        },
        "recognition_mode": execution_mode,
        "result_applied": execution_mode == "authoritative",
        "mode": mode.value,
        "mode_confidence": decision.confidence,
        "mode_evidence": decision.evidence,
        "beam_width": config.beam_width,
        "blocks": [
            {"index": block.index, "kind": block.kind, "paragraph_index": block.paragraph_index}
            for block in blocks
        ],
        "candidate_trace": candidate_trace,
        "paragraphs": diagnostics,
        "document_context": document_context.diagnostic_summary(),
    }
    report["validation"] = validate_diagnostics(report)
    # Global consistency findings must be visible in the affected paragraph's
    # review status, not only in the report footer. Never rewrite its type.
    changed_reviews = reconcile_sequence_reviews(
        diagnostics, report["validation"]["issues"]
    )
    if changed_reviews:
        paragraph_by_index = {
            block.paragraph_index: getattr(block, "raw_reference", None)
            for block in paragraph_blocks
        }
        for index in changed_reviews:
            item = diagnostics[index]
            paragraph = paragraph_by_index.get(item["paragraph_index"])
            if paragraph is not None:
                paragraph.meta["review_level"] = item["review_level"]
                paragraph.meta["review_reasons"] = list(item["review_reasons"])
    candidate_counts = [item["candidate_count"] for item in diagnostics]
    competitive_candidate_counts = [
        item["competitive_candidate_count"] for item in diagnostics
    ]
    hard_count = sum(
        any(candidate.hard for candidate in options) for options in candidate_summary.values()
    )
    competitive_hard_count = sum(
        any(candidate.hard for candidate in options)
        for options in competitive_candidate_summary.values()
    )
    provider_counts: dict[str, int] = {}
    competitive_provider_counts: dict[str, int] = {}
    selected_provider_counts: dict[str, int] = {}
    for options in candidate_summary.values():
        for candidate in options:
            provider_counts[candidate.source] = provider_counts.get(candidate.source, 0) + 1
    for options in competitive_candidate_summary.values():
        for candidate in options:
            competitive_provider_counts[candidate.source] = (
                competitive_provider_counts.get(candidate.source, 0) + 1
            )
    for item in diagnostics:
        provider = item["provider"].split(":", 1)[0]
        selected_provider_counts[provider] = selected_provider_counts.get(provider, 0) + 1
    report["candidate_quality"] = {
        "single_candidate_count": sum(count == 1 for count in candidate_counts),
        "double_candidate_count": sum(count == 2 for count in candidate_counts),
        "three_or_more_candidate_count": sum(count >= 3 for count in candidate_counts),
        "hard_candidate_paragraph_count": hard_count,
        "provider_candidate_counts": provider_counts,
        "selected_provider_counts": selected_provider_counts,
        "veto_count": sum(
            bool(candidate.vetoes)
            for options in candidate_summary.values()
            for candidate in options
        ),
        "global_veto_count": sum(
            len(options) for options in best.vetoed_candidate_options
        ),
    }
    report["competitive_candidate_quality"] = {
        "single_candidate_count": sum(
            count == 1 for count in competitive_candidate_counts
        ),
        "double_candidate_count": sum(
            count == 2 for count in competitive_candidate_counts
        ),
        "three_or_more_candidate_count": sum(
            count >= 3 for count in competitive_candidate_counts
        ),
        "hard_candidate_paragraph_count": competitive_hard_count,
        "provider_candidate_counts": competitive_provider_counts,
    }
    summary = RecognitionSummary(
        engine_version=RECOGNITION_ENGINE_VERSION,
        diagnostic_schema_version=RECOGNITION_DIAGNOSTIC_SCHEMA_VERSION,
        document_mode=mode.value,
        block_count=len(blocks),
        paragraph_count=len(diagnostics),
        table_count=sum(block.kind == "table" for block in blocks),
        image_count=sum(block.kind == "image" for block in blocks),
        low_confidence_count=sum(
            item["review_confidence"] < config.review_low_score for item in diagnostics
        ),
        needs_review_count=sum(item["needs_review"] for item in diagnostics),
        validator_action_count=sum(len(item["validator_actions"]) for item in diagnostics),
        unknown_type_fallback_count=sum(
            item["final_type"] == ParagraphType.UNKNOWN.value for item in diagnostics
        ),
        candidate_count_total=sum(candidate_counts),
        max_candidate_count=max(candidate_counts, default=0),
        beam_width=config.beam_width,
        competitive_candidate_count_total=sum(competitive_candidate_counts),
        max_competitive_candidate_count=max(competitive_candidate_counts, default=0),
    )
    report["summary"] = asdict(summary)
    native_heading_clues = sum(
        features.native_numbering_level is not None for features in extracted
    )
    native_heading_preserved = sum(
        features.native_numbering_level is not None
        and paragraph.type_id in {"heading1", "heading2", "heading3", "heading4"}
        for features, paragraph in zip(
            extracted,
            (block.raw_reference for block in paragraph_blocks),
        )
    )
    report["summary"].update(
        {
            "confirmed_count": sum(item["review_level"] == "confirmed" for item in diagnostics),
            "info_count": sum(item["review_level"] == "info" for item in diagnostics),
            "review_count": sum(item["review_level"] == "review" for item in diagnostics),
            "critical_review_count": sum(
                item["review_level"] == "critical_review" for item in diagnostics
            ),
            "source_native_heading_clue_count": native_heading_clues,
            "source_native_heading_unpreserved_count": (
                native_heading_clues - native_heading_preserved
            ),
        }
    )
    setattr(data, "recognition_diagnostics", report)
