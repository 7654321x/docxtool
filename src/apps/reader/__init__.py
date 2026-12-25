"""Independent local TXT reader domain for the DocxTool WPS peripheral."""

from .models import Book, Chapter, ImportResult, ReaderContent, ReaderProgress, ReaderSettings
from .paths import ReaderPaths, reader_paths
from .service import (
    DEFAULT_CONTENT_CHARS,
    MAX_CONTENT_CHARS,
    MAX_IMPORT_BYTES,
    ReaderError,
    ReaderService,
)

__all__ = [
    "Book",
    "Chapter",
    "DEFAULT_CONTENT_CHARS",
    "ImportResult",
    "MAX_CONTENT_CHARS",
    "MAX_IMPORT_BYTES",
    "ReaderContent",
    "ReaderError",
    "ReaderPaths",
    "ReaderProgress",
    "ReaderService",
    "ReaderSettings",
    "reader_paths",
]
