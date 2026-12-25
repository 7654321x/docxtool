"""Candidate providers for the paper-recognition Shadow pipeline."""

from .content import content_candidates
from .heading import heading_candidates
from .references import reference_candidates
from .section import section_candidates
from .toc import toc_candidates

__all__ = [
    "content_candidates",
    "heading_candidates",
    "reference_candidates",
    "section_candidates",
    "toc_candidates",
]
