"""Small paper-domain logging adapter with body/path redaction."""

from __future__ import annotations

from contextlib import contextmanager
import contextvars
import logging
import time
from typing import Any, Iterator

from docxtool.logging_evidence import failure_description, failure_facts


_LOGGER = logging.getLogger("docx_tool.paper")
_CONTEXT: contextvars.ContextVar[dict[str, Any]] = contextvars.ContextVar(
    "docxtool_paper_log_context", default={}
)
_REDACTED_FIELDS = frozenset(
    {
        "text_preview",
        "preview",
        "path",
        "input_path",
        "output_path",
        "config_path",
        "source_path",
        "target_path",
        "text",
        "raw_text",
        "source_text",
        "original_text",
        "title",
        "label",
        "number_prefix",
        "document_name",
        "file_name",
        "log_file",
    }
)
_DROPPED_FIELDS = frozenset({"traceback", "raw_xml", "document_text", "original_xml", "asset_source_part"})
_DROP = object()


def _safe_value(key: str, value: Any) -> Any:
    normalized_key = str(key).lower()
    if normalized_key in _DROPPED_FIELDS:
        return _DROP
    if normalized_key in _REDACTED_FIELDS or normalized_key.endswith("_path"):
        return "[REDACTED]" if value else ""
    if isinstance(value, dict):
        safe: dict[Any, Any] = {}
        for nested_key, nested_value in value.items():
            nested_safe = _safe_value(str(nested_key), nested_value)
            if nested_safe is not _DROP:
                safe[nested_key] = nested_safe
        return safe
    if isinstance(value, (list, tuple)):
        return [
            nested_safe
            for item in value
            for nested_safe in [_safe_value(key, item)]
            if nested_safe is not _DROP
        ]
    return value


def _safe_fields(fields: dict[str, Any]) -> dict[str, Any]:
    safe_fields: dict[str, Any] = {}
    for key, value in fields.items():
        safe_value = _safe_value(str(key), value)
        if safe_value is not _DROP:
            safe_fields[key] = safe_value
    return safe_fields


@contextmanager
def bind_log_context(**fields: Any) -> Iterator[dict[str, Any]]:
    current = dict(_CONTEXT.get())
    current.update(_safe_fields(fields))
    token = _CONTEXT.set(current)
    try:
        yield current
    finally:
        _CONTEXT.reset(token)


@contextmanager
def log_stage(
    stage: str,
    *,
    engine: str,
    module: str,
    event: str,
    start_fields: dict[str, Any] | None = None,
) -> Iterator[None]:
    started = time.perf_counter()
    with bind_log_context(stage=stage, engine=engine, module=module):
        log_event(f"{event}.start", **(start_fields or {}))
        try:
            yield
        except Exception as exc:
            log_event(
                f"{event}.failed.diagnostic", level="DEBUG",
                reason_summary=failure_description(exc),
                **failure_facts(exc),
            )
            log_event(
                f"{event}.failed",
                level="ERROR",
                error_code=getattr(exc, "code", type(exc).__name__),
                error_type=type(exc).__name__,
                reason_summary=failure_description(exc),
                duration_ms=int((time.perf_counter() - started) * 1000),
            )
            raise
        else:
            log_event(
                f"{event}.complete",
                duration_ms=int((time.perf_counter() - started) * 1000),
            )


def preview_text(text: str, limit: int = 28) -> str:
    del limit
    return "[REDACTED]" if text else ""


def log_event(event: str, **fields: Any) -> None:
    level = str(fields.pop("level", "INFO")).upper()
    payload = dict(_CONTEXT.get())
    payload.update(_safe_fields(fields))
    payload["event"] = event
    _LOGGER.log(getattr(logging, level, logging.INFO), event, extra={"paper_event": payload})
