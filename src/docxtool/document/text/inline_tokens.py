"""Visible-text helpers independent of the DOCX importing layer."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any


def inline_tokens_text(tokens: Iterable[Any]) -> str:
    """Return visible text represented by inline token objects."""
    parts: list[str] = []
    for token in tokens or ():
        if token.kind == "text":
            parts.append(str(token.text or ""))
        elif token.kind == "tab":
            parts.append("\t")
        elif token.kind == "line_break":
            parts.append("\n")
    return "".join(parts)
