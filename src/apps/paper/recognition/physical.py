"""Compatibility facade adapting shared physical facts to Paper's public model."""

from __future__ import annotations

from docxtool.document.importing.physical_facts import read_physical_facts as _read_common
from .model import PaperPhysicalFacts


def read_physical_facts(paragraph) -> PaperPhysicalFacts:
    """Preserve the historical PaperPhysicalFacts value contract."""
    physical = _read_common(paragraph)
    return PaperPhysicalFacts(
        style_name=physical.style_name,
        alignment=physical.alignment,
        font_size=physical.font_size,
        bold=physical.bold,
        outline_level=physical.outline_level,
    )


__all__ = ["read_physical_facts"]
