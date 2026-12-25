"""Shared date shapes; front metadata and standalone dates have distinct bounds."""

from __future__ import annotations

import re


_DATE_LINE_VALUE = (
    r"(?:(?:19|20)\d{2}|[零〇○一二两三四五六七八九]{4})\s*年\s*"
    r"(?:[0-9一二两三四五六七八九十〇○×X]{1,3})\s*月\s*"
    r"(?:[0-9一二两三四五六七八九十〇○×X]{0,3})\s*(?:日|号)"
)
_NUMERIC_DATE_VALUE = (
    r"(?:19|20)\d{2}\s*[./-]\s*[0-9]{1,2}\s*[./-]\s*[0-9]{1,2}"
)
_FRONT_DATE_VALUE = rf"(?:{_DATE_LINE_VALUE}|{_NUMERIC_DATE_VALUE})"
# Front metadata may continue with a time and location after the date.  Keep
# this prefix matcher and the finder below as the canonical date shape used by
# recognition instead of maintaining another front-local date expression.
HEADER_DATE_PREFIX_RE = re.compile(rf"^[（(]?\s*{_FRONT_DATE_VALUE}")
_FRONT_DATE_RE = re.compile(
    rf"(?:[（(]\s*{_FRONT_DATE_VALUE}\s*[）)]?|{_FRONT_DATE_VALUE})"
)
_STANDALONE_DATE_RE = re.compile(
    rf"(?:{_FRONT_DATE_VALUE}|[（(]\s*{_FRONT_DATE_VALUE}\s*[）)])"
)


def find_front_date_shapes(text: str) -> tuple[re.Match[str], ...]:
    """Find date-shaped spans, including parenthesized and numeric forms.

    The match intentionally stops at the date.  Time, location and other
    trailing metadata remain available to the independent entity extractors.
    """
    return tuple(_FRONT_DATE_RE.finditer(text or ""))


def find_standalone_date_suffix_span(text: str) -> tuple[int, int] | None:
    """Find a complete date suffix without inferring its semantic role."""
    source = text or ""
    for match in find_front_date_shapes(source):
        start, end = match.span()
        if start > 0 and is_standalone_date_line(source[start:]):
            return start, len(source.rstrip())
    return None


def is_standalone_date_line(text: str) -> bool:
    """Match a complete date, including Chinese/placeholder or parenthesized forms.

    This establishes only a text shape, not a signature role or calendar validity.
    Unlike document-front metadata, a standalone date cannot contain trailing prose.
    """
    return bool(_STANDALONE_DATE_RE.fullmatch((text or "").strip()))
