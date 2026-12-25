"""Compatibility facade: real DOCX export finalization in document.exporting."""

from ..exporting.finalize import (
    _sync_from_core as _sync_from_core,
    finalize_export as finalize_export,
)

__all__ = ["finalize_export"]
