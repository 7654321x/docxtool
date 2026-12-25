"""Neutral word-boundary evidence for paragraph-internal special emphasis.

The same pure matcher is used by recognition metadata and DOCX rendering.
No import from the recognition/engine layers is permitted here.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Iterator

from docxtool.document.configuration.models import NB_FIXED, NB_SUFFIXES


_NUMBERED_LEAD_RE = re.compile(
    rf'[一二三四五六七八九十]+(?:{"|".join(map(re.escape, NB_SUFFIXES))})'
)
_SPECIAL_LEAD_RE = re.compile(
    rf'(?:{_NUMBERED_LEAD_RE.pattern}'
    + (rf'|{"|".join(map(re.escape, NB_FIXED))}' if NB_FIXED else '')
    + r')'
)


def iter_special_bold_leads(text: str) -> Iterator[re.Match[str]]:
    """Yield leads only at paragraph start or directly after punctuation.

    Whitespace may follow punctuation or precede the first paragraph word.
    Any ordinary preceding character (even separated by spaces) rejects the
    candidate, preventing '第一要务' and '统一要求' from matching '一要'.
    """
    value = text or ""
    for match in _SPECIAL_LEAD_RE.finditer(value):
        preceding = value[:match.start()].rstrip()
        if not preceding or unicodedata.category(preceding[-1]).startswith("P"):
            yield match
