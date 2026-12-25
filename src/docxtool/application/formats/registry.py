"""Registered host-specific conversion capabilities; never auto-enable DOC/WPS.

Only explicitly injected converters can handle non-DOCX inputs. WPS live
SaveAs2 and transaction journaling remain solely in the WPS adapter.
"""

from __future__ import annotations

from pathlib import Path
from typing import Callable, Dict, Tuple

from .conversion import (
    ConvertedDocument,
    DocumentConversionError,
    normalize_to_docx,
)

class ConverterRegistry:
    """Explicit host-owned format capabilities; no implicit system fallback."""

    def __init__(self) -> None:
        self._registered: Dict[Tuple[str, str], Callable[[Path, Path], Path | None]] = {}

    def register(
        self,
        host: str,
        source_format: str,
        converter: Callable[[Path, Path], Path | None],
    ) -> None:
        if (
            host not in {"web", "wps", "sdk"}
            or source_format not in {"doc", "wps"}
            or not callable(converter)
        ):
            raise DocumentConversionError("DOCUMENT_CAPABILITY_INVALID")
        key = (host, source_format)
        if key in self._registered:
            raise DocumentConversionError("DOCUMENT_CAPABILITY_DUPLICATE")
        self._registered[key] = converter

    def available(self, host: str, source_format: str) -> bool:
        return (host, source_format) in self._registered

    def normalize(
        self,
        source: str | Path,
        *,
        host: str,
        destination: str | Path | None = None,
    ) -> ConvertedDocument:
        source_format = Path(source).suffix.lower().lstrip(".")
        if source_format == "docx":
            return normalize_to_docx(source)
        converter = self._registered.get((host, source_format))
        if converter is None:
            raise DocumentConversionError("DOCUMENT_CONVERTER_UNAVAILABLE")
        return normalize_to_docx(
            source, destination=destination, converter=converter
        )
