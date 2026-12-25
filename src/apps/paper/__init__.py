"""Independent thesis and academic-paper formatting domain."""

from .models import PaperAnalysis, PaperNode, PaperNodeKind, PaperTemplate
from .service import PaperError, PaperService

__all__ = [
    "PaperAnalysis",
    "PaperError",
    "PaperNode",
    "PaperNodeKind",
    "PaperService",
    "PaperTemplate",
]
