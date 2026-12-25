"""Compatibility facade for input format normalization.

Canonical implementations live in application.formats.conversion and
application.formats.registry. Preserve historic public symbols/import paths.
"""

from .formats.conversion import (
    ConvertedDocument as ConvertedDocument,
    DocumentConversionError as DocumentConversionError,
    _sha256_file as _sha256_file,
    normalize_to_docx as normalize_to_docx,
)
from .formats.registry import ConverterRegistry as ConverterRegistry

# Existing external users may pickle these classes by their legacy module.
for _legacy_class in (ConvertedDocument, ConverterRegistry, DocumentConversionError):
    _legacy_class.__module__ = __name__
del _legacy_class
normalize_to_docx.__module__ = __name__

__all__ = [
    "ConvertedDocument", "ConverterRegistry",
    "DocumentConversionError", "normalize_to_docx",
]
