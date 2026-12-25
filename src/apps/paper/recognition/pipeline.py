"""End-to-end Paper Recognition v2 Shadow orchestration."""

from __future__ import annotations

from typing import Sequence

from ..core.models import DocumentData, FormatConfig
from .candidates import generate_candidates
from .context import build_document_context
from .decoder import decode_document
from .features import extract_features
from .model import (
    PaperRecognitionComparison,
    PaperRecognitionV2Error,
    PaperShadowNode,
    PaperShadowResult,
)
from .review import review_shadow


def compare_recognition(
    document: DocumentData,
    nodes: Sequence[PaperShadowNode],
) -> tuple[PaperRecognitionComparison, ...]:
    """Build a non-mutating legacy-versus-Shadow comparison."""

    if len(document.paragraphs) != len(nodes):
        raise ValueError("Paper document/shadow sequence length mismatch")
    return tuple(
        PaperRecognitionComparison(
            paragraph_id=node.paragraph_id,
            paragraph_index=node.paragraph_index,
            existing_type=node.existing_type_id,
            shadow_type=node.type_id,
            same=node.existing_type_id == node.type_id,
            selected_score=node.selected_score,
            decision_score=node.decision_score,
            runner_up_score=node.runner_up_score,
            decision_margin=node.decision_margin,
            candidate_summary=node.candidate_summary,
            evidence=node.evidence,
        )
        for node in nodes
    )


def recognize_shadow(
    document: DocumentData, config: FormatConfig
) -> PaperShadowResult:
    """Run the complete v2 chain without changing ``document``.

    The caller owns whether the result is displayed, logged, or compared.  No
    result is written into ``DocumentData.meta`` or ``ParagraphData.meta``.
    """

    try:
        features = extract_features(document, config)
        candidates = generate_candidates(features, config)
        context = build_document_context(features, candidates)
        decoded = decode_document(features, candidates, context)
        review = review_shadow(features, decoded, context)
        comparisons = compare_recognition(document, review.nodes)
        return PaperShadowResult(
            features=features,
            candidates=candidates,
            context=context,
            nodes=review.nodes,
            diagnostics=review.diagnostics,
            comparisons=comparisons,
        )
    except PaperRecognitionV2Error:
        raise
    except (TypeError, ValueError, KeyError, AttributeError) as exc:
        raise PaperRecognitionV2Error("PAPER_V2_FAILED") from exc


run_shadow_pipeline = recognize_shadow


__all__ = ["compare_recognition", "recognize_shadow", "run_shadow_pipeline"]
