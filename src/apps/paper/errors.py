"""Stable failures for the independent paper formatting domain."""

from __future__ import annotations


class PaperError(RuntimeError):
    def __init__(self, code: str, message: str | None = None) -> None:
        self.code = code
        super().__init__(message or code)


class PaperTemplateError(PaperError):
    pass


class PaperProfileError(PaperTemplateError):
    """Stable profile validation, storage or optimistic-concurrency failure."""


class PaperDocumentError(PaperError):
    pass


class PaperRenderError(PaperError):
    pass
