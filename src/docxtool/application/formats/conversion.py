"""Host-agnostic, fail-closed input format normalization.

This layer does *not* implement a converter and does not claim that a server
can open DOC/WPS. WPS Host owns SaveAs2 and the transaction/journal. A host may
inject an explicitly approved converter for a legacy format, and this module
verifies the resulting DOCX without modifying the original document.
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import os
import stat
import tempfile
from pathlib import Path
from typing import Callable

from docxtool.security import validate_docx_integrity


class DocumentConversionError(ValueError):
    """A stable format conversion error, without filesystem path disclosure."""

    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


@dataclass(frozen=True)
class ConvertedDocument:
    source_path: Path
    docx_path: Path
    source_format: str
    source_sha256: str
    docx_sha256: str
    converted: bool


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def normalize_to_docx(
    source: str | Path,
    *,
    destination: str | Path | None = None,
    converter: Callable[[Path, Path], Path | None] | None = None,
    validate: Callable[[Path], object] = validate_docx_integrity,
) -> ConvertedDocument:
    """Verify DOCX or invoke one explicit host converter for DOC/WPS.

    The injected converter writes a unique staging DOCX in the destination
    directory and may return that staging path. Only a fully validated file
    can be atomically published at the requested output name. Publication
    never replaces an existing file (including a dangling symlink). The
    caller still owns its host transaction and final commit.
    """
    source_path = Path(source).expanduser().resolve()
    if not source_path.is_file():
        raise DocumentConversionError("DOCUMENT_SOURCE_MISSING")
    source_format = source_path.suffix.lower().lstrip(".")
    if source_format not in {"docx", "doc", "wps"}:
        raise DocumentConversionError("DOCUMENT_FORMAT_UNSUPPORTED")
    before_hash = _sha256_file(source_path)

    if source_format == "docx":
        if converter is not None or destination is not None:
            raise DocumentConversionError("DOCUMENT_CONVERSION_UNNECESSARY")
        try:
            validate(source_path)
        except Exception as exc:
            raise DocumentConversionError("DOCUMENT_DOCX_INVALID") from exc
        after_hash = _sha256_file(source_path)
        if before_hash != after_hash:
            raise DocumentConversionError("DOCUMENT_SOURCE_CHANGED")
        return ConvertedDocument(
            source_path, source_path, source_format, before_hash, after_hash, False
        )

    if converter is None:
        raise DocumentConversionError("DOCUMENT_CONVERTER_UNAVAILABLE")
    if destination is None:
        raise DocumentConversionError("DOCUMENT_CONVERSION_TARGET_REQUIRED")
    requested = Path(destination).expanduser()
    target = requested.parent.resolve() / requested.name
    if (
        target.suffix.lower() != ".docx"
        or target == source_path
        or os.path.lexists(str(target))
        or not target.parent.is_dir()
    ):
        raise DocumentConversionError("DOCUMENT_CONVERSION_TARGET_INVALID")

    # The converter only ever sees an isolated staging path. The final target
    # is created in one no-clobber filesystem operation *after* verification.
    # Hard-link publication requires the same filesystem; unsupported filesystems
    # fail closed rather than falling back to a check-then-write copy/rename.
    try:
        with tempfile.TemporaryDirectory(
            prefix=".docxtool-convert-", dir=str(target.parent)
        ) as staging_dir:
            staging = Path(staging_dir) / "converted.docx"
            result = converter(source_path, staging)
            if result is not None and Path(result).expanduser().resolve() != staging:
                raise DocumentConversionError("DOCUMENT_CONVERSION_TARGET_INVALID")
            if not os.path.lexists(str(staging)):
                raise DocumentConversionError("DOCUMENT_CONVERSION_FAILED")
            identity = os.lstat(str(staging))
            if not stat.S_ISREG(identity.st_mode) or os.path.samefile(staging, source_path):
                raise DocumentConversionError("DOCUMENT_CONVERSION_TARGET_INVALID")
            validate(staging)
            if before_hash != _sha256_file(source_path):
                raise DocumentConversionError("DOCUMENT_SOURCE_CHANGED")
            target_hash = _sha256_file(staging)
            try:
                os.link(str(staging), str(target))
            except FileExistsError as exc:
                raise DocumentConversionError("DOCUMENT_CONVERSION_TARGET_INVALID") from exc
    except DocumentConversionError:
        raise
    except Exception as exc:
        raise DocumentConversionError("DOCUMENT_CONVERSION_FAILED") from exc

    return ConvertedDocument(
        source_path, target, source_format, before_hash, target_hash, True
    )




__all__ = ["ConvertedDocument", "DocumentConversionError", "normalize_to_docx", "_sha256_file"]
