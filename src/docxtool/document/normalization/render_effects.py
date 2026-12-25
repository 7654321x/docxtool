"""Prepare explicit inline-render instructions after semantic recognition."""

from __future__ import annotations

from typing import Any

from docxtool.document.models import NormalizationChange
from docxtool.document.diagnostics.logging import log_event, logger
from docxtool.document.recognition.colon import analyze_colon_structure, colon_bold_range
from docxtool.document.normalization.responsibility import normalize_responsibility_line


INLINE_HEADING_BODY_MIN_CHARS = 5
_HEADING_TYPES = {"heading1", "heading2", "heading3", "heading4"}


def prepare_render_effects(
    data: Any,
    *,
    strict_preservation: bool,
    record_heading_period_changes: bool = False,
) -> None:
    """Attach code-point ranges and perform editable heading punctuation cleanup."""
    for paragraph_index, paragraph in enumerate(data.paragraphs):
        text = str(paragraph.text or "")
        effects: dict[str, Any] = {}
        stripped = text.rstrip()
        period = stripped.find("。")
        inline_body_start = None
        if period >= 0 and len(stripped[period + 1 :].strip()) >= INLINE_HEADING_BODY_MIN_CHARS:
            inline_body_start = period + 1
            effects["inline_body_start"] = inline_body_start
        standalone_heading_period = (
            paragraph.type_id in _HEADING_TYPES
            and stripped.endswith("。")
            and inline_body_start is None
            and not paragraph.meta.get("numbered_heading2_colon_inline_body")
        )
        if standalone_heading_period:
            normalized_text = stripped[:-1]
            if strict_preservation:
                data.normalization_changes.append(NormalizationChange(
                    paragraph_index=paragraph_index,
                    action="normalize_heading_terminal_period",
                    before=text,
                    after=normalized_text,
                    reason_code="HEADING_TERMINAL_PERIOD_NORMALIZATION_SUGGESTED",
                    confidence=1.0,
                    applied=False,
                ))
            else:
                paragraph.text = normalized_text
                text = paragraph.text
                if record_heading_period_changes:
                    data.normalization_changes.append(NormalizationChange(
                        paragraph_index=paragraph_index,
                        action="normalize_heading_terminal_period",
                        before=stripped,
                        after=normalized_text,
                        reason_code="HEADING_TERMINAL_PERIOD_NORMALIZED",
                        confidence=1.0,
                        applied=True,
                    ))

        if paragraph.meta.get("colon_bold"):
            matched = colon_bold_range(text)
            if matched is not None:
                effects["colon_bold_range"] = list(matched)

        if paragraph.meta.get("numbered_heading2_colon_inline_body"):
            analysis = analyze_colon_structure(text)
            if analysis.separator_index is not None:
                effects["inline_body_start"] = analysis.separator_index + 1

        if paragraph.type_id == "responsibility_line":
            if not strict_preservation:
                paragraph.text = normalize_responsibility_line(text)
                text = paragraph.text
            effects["responsibility_lines"] = [
                line.strip() for line in text.splitlines() if line.strip()
            ]

        paragraph.meta["render_effects"] = effects

        if paragraph.type_id == "heading2":
            body_text_length = (
                len(stripped[inline_body_start:].strip())
                if inline_body_start is not None
                else 0
            )
            log_event(
                logger,
                10,
                "render_effects.heading2.plan",
                "已生成二级标题行内正文切分计划",
                module="normalization",
                component="render_effects",
                fields={
                    "paragraph_index": paragraph_index,
                    "original_text_length": len(text),
                    "source_inline_body_start": inline_body_start,
                    "period_index": period,
                    "body_text_length": body_text_length,
                    "strict_preservation": strict_preservation,
                },
            )
