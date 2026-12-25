"""Finite, side-effect-free structural validators."""

from __future__ import annotations

from collections.abc import Sequence

from .model import ParagraphType


def validate_sequence(types: Sequence[str]) -> tuple[dict, ...]:
    issues: list[dict] = []
    normalized = [str(item) for item in types]
    for index, value in enumerate(normalized):
        if value in {ParagraphType.DISPATCH_NUMBER.value, ParagraphType.TITLE_CONTINUATION.value} and index > 0 and normalized[index - 1] == ParagraphType.BODY.value:
            issues.append({"code": "HEAD_AFTER_BODY", "index": index, "type": value})
        if value == ParagraphType.MEETING_META.value and index == 0:
            issues.append({"code": "MEETING_META_AT_DOCUMENT_START", "index": index})
    return tuple(issues)


def reconcile_sequence_reviews(paragraphs: list[dict], issues: Sequence[dict]) -> tuple[int, ...]:
    """Reflect full-document findings in paragraph review, without retyping.

    The selected candidate, scores and final type remain immutable here.
    This is the final (global) audit after document-wide Beam decoding.
    """
    changed: list[int] = []
    for issue in issues:
        index = issue.get("index")
        code = issue.get("code")
        if not isinstance(index, int) or not 0 <= index < len(paragraphs):
            continue
        if not isinstance(code, str) or not code:
            continue
        item = paragraphs[index]
        reason = f"GLOBAL_SEQUENCE_{code}"
        reasons = item.setdefault("review_reasons", [])
        if reason in reasons:
            continue
        reasons.append(reason)
        if item.get("review_level") in {"confirmed", "info"}:
            item["review_level"] = "review"
        item["needs_review"] = True
        changed.append(index)
    return tuple(changed)


def validate_diagnostics(diagnostics: dict) -> dict:
    paragraphs = diagnostics.get("paragraphs", ()) if isinstance(diagnostics, dict) else ()
    types = [item.get("recognized_type", item.get("final_type", item.get("type", ""))) for item in paragraphs if isinstance(item, dict)]
    issues = validate_sequence(types)
    return {"ok": not issues, "issues": list(issues)}
