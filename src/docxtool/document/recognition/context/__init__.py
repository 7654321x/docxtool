"""Document-wide recognition context analysis."""

from .analyzer import analyze_document_context
from .front_semantics import FrontEntity, FrontLineEvidence, extract_front_entities, score_front_line
from .model import (
    DocumentContext,
    HeadingFamily,
    HeadingRecoveryHint,
    PhysicalFormatBaseline,
    PhysicalParagraphEvidence,
)

__all__ = [
    "DocumentContext",
    "FrontEntity",
    "FrontLineEvidence",
    "HeadingFamily",
    "HeadingRecoveryHint",
    "PhysicalFormatBaseline",
    "PhysicalParagraphEvidence",
    "analyze_document_context",
    "extract_front_entities",
    "score_front_line",
]
