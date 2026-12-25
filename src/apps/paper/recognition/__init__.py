"""Paper semantic recognition.

``recognition.legacy`` owns the single production-authoritative classifier.
V2 candidates, decoder and review remain explicit non-mutating Shadow
diagnostics, enabled via ``PaperService(shadow_diagnostics=True)``.
"""

from .candidates import candidates_for_paragraph, generate_candidates, generate_document_candidates
from .context import analyze_document_context, build_document_context
from .features import (
    PaperFeatureExtractor,
    compact_text,
    extract_features,
    extract_paragraph_features,
    normalize_text,
    title_key,
)
from .model import (
    PaperCandidate,
    PaperDocumentContext,
    PaperPhysicalFacts,
    PaperParagraphFeatures,
    PaperRecognitionComparison,
    PaperRecognitionV2Error,
    PaperReviewDiagnostic,
    PaperReviewResult,
    PaperShadowNode,
    PaperShadowResult,
)
from .pipeline import compare_recognition, recognize_shadow, run_shadow_pipeline
from .review import review_document, review_shadow

__all__ = [
    "PaperCandidate",
    "PaperDocumentContext",
    "PaperFeatureExtractor",
    "PaperPhysicalFacts",
    "PaperParagraphFeatures",
    "PaperRecognitionComparison",
    "PaperRecognitionV2Error",
    "PaperReviewDiagnostic",
    "PaperReviewResult",
    "PaperShadowNode",
    "PaperShadowResult",
    "analyze_document_context",
    "build_document_context",
    "candidates_for_paragraph",
    "compare_recognition",
    "compact_text",
    "extract_features",
    "extract_paragraph_features",
    "generate_candidates",
    "generate_document_candidates",
    "normalize_text",
    "recognize_shadow",
    "review_document",
    "review_shadow",
    "run_shadow_pipeline",
    "title_key",
]
