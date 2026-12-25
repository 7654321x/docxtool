"""Application-level Document Preflight: conversion capability + DOCX validation.

The application owns converter registration; physical DOCX recovery has one
canonical implementation in document.importing.preflight.
"""

from __future__ import annotations

import hashlib
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterator, Optional

from docxtool.document.importing.preflight import (
    DocumentPhysicalPreflightError,
    prepare_docx,
)
from docxtool.security import validate_docx_integrity

from .registry import ConverterRegistry


DocumentPreflightError = DocumentPhysicalPreflightError


@dataclass(frozen=True)
class PreparedDocument:
    original_path: Path
    working_docx_path: Path
    source_format: str
    original_sha256: str
    working_sha256: str
    converted: bool
    repaired: bool
    actions: tuple[str, ...] = ()


def _digest(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


@contextmanager
def prepare_document(
    source: str | Path,
    *,
    host: str = "sdk",
    converters: Optional[ConverterRegistry] = None,
    repair_broken_rels_func: Optional[Callable[[str], str]] = None,
    document_validate: Callable = validate_docx_integrity,
) -> Iterator[PreparedDocument]:
    """Produce a validated working DOCX, without modifying the original."""
    original = Path(source).expanduser().resolve()
    if not original.is_file():
        raise DocumentPreflightError("DOCUMENT_SOURCE_MISSING")
    source_format = original.suffix.lower().lstrip(".")
    if source_format not in {"docx", "doc", "wps"}:
        raise DocumentPreflightError("DOCUMENT_FORMAT_UNSUPPORTED")
    original_sha256 = _digest(original)

    if source_format == "docx":
        with prepare_docx(
            original,
            repair_broken_rels_func=repair_broken_rels_func,
            document_validate=document_validate,
        ) as prepared:
            if _digest(original) != original_sha256:
                raise DocumentPreflightError("DOCUMENT_SOURCE_CHANGED")
            yield PreparedDocument(
                original, prepared.path, source_format, original_sha256,
                _digest(prepared.path), False, bool(prepared.actions),
                prepared.actions,
            )
        return

    if converters is None or not converters.available(host, source_format):
        raise DocumentPreflightError("DOCUMENT_CONVERTER_UNAVAILABLE")

    with tempfile.TemporaryDirectory(prefix="docxtool-conversion-") as directory:
        try:
            conversion = converters.normalize(
                original,
                host=host,
                destination=Path(directory) / "converted.docx",
            )
        except Exception as exc:
            raise DocumentPreflightError(
                getattr(exc, "code", "DOCUMENT_CONVERSION_FAILED")
            ) from exc
        if _digest(original) != original_sha256:
            raise DocumentPreflightError("DOCUMENT_SOURCE_CHANGED")
        # Registry-normalize validates the completed conversion before publish.
        yield PreparedDocument(
            original, conversion.docx_path, source_format, original_sha256,
            conversion.docx_sha256, True, False, ("host-converted",),
        )
