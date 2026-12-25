"""One internal execution boundary for Official/Paper applications and hosts.

This is NOT a second renderer or a public transport contract. It enforces
domain/operation capabilities, ordered stages and redacted timing metadata;
the injected stage callbacks retain each domain's existing errors and owners.
Web, SDK and WPS enter through their established compatibility adapters.
"""

from __future__ import annotations

from dataclasses import dataclass
import logging
from time import perf_counter
from typing import Callable, TypeVar

T = TypeVar("T")
_PIPELINE_LOGGER = logging.getLogger("docxtool.application.pipeline")

_STAGE_ORDER = (
    "config", "acquire", "convert", "import", "recognize",
    "normalize", "plan", "render", "verify", "deliver",
)
_CAPABILITIES = {
    "official": frozenset(("recognize", "format")),
    "paper": frozenset(("recognize", "format", "bind")),
}


class DocumentPipelineError(ValueError):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


@dataclass(frozen=True)
class StageTiming:
    stage: str
    elapsed_ms: float
    status: str


class DocumentPipeline:
    """Instance-scoped stage coordinator; never stores source DOCX or user text."""

    def __init__(self, document_type: str, operation: str) -> None:
        if document_type not in _CAPABILITIES:
            raise DocumentPipelineError("PIPELINE_DOCUMENT_TYPE_INVALID")
        if operation not in _CAPABILITIES[document_type]:
            raise DocumentPipelineError("PIPELINE_OPERATION_UNSUPPORTED")
        self.document_type = document_type
        self.operation = operation
        self._stage_cursor = -1
        self._failed = False
        self._timings: list[StageTiming] = []

    @classmethod
    def from_job(cls, payload: object, operation: str) -> "DocumentPipeline":
        """Check the internal v1 envelope before choosing a domain capability.

        Legacy formats must first pass an explicitly approved host converter;
        Web or SDK cannot acquire old-format support by choosing a JSON field.
        """
        from .document_job import normalize_document_job

        job = normalize_document_job(payload)
        if job["source"]["original_format"] != "docx":
            raise DocumentPipelineError("PIPELINE_INPUT_CONVERSION_REQUIRED")
        return cls(str(job["document_type"]), operation)

    def run_stage(self, stage: str, callback: Callable[[], T]) -> T:
        """Preserve callback errors; a failed pipeline cannot resume or publish."""
        if self._failed:
            raise DocumentPipelineError("PIPELINE_TERMINATED")
        try:
            index = _STAGE_ORDER.index(stage)
        except ValueError as exc:
            raise DocumentPipelineError("PIPELINE_STAGE_UNKNOWN") from exc
        if index <= self._stage_cursor:
            raise DocumentPipelineError("PIPELINE_STAGE_ORDER_INVALID")
        if not callable(callback):
            raise DocumentPipelineError("PIPELINE_CALLBACK_INVALID")
        self._stage_cursor = index
        started = perf_counter()
        status = "failed"
        try:
            value = callback()
            status = "passed"
            return value
        finally:
            if status != "passed":
                self._failed = True
            timing = StageTiming(
                stage=stage,
                elapsed_ms=round((perf_counter() - started) * 1000, 3),
                status=status,
            )
            self._timings.append(timing)
            try:
                _PIPELINE_LOGGER.info(
                    "document.pipeline.stage",
                    extra={
                        "document_type": self.document_type,
                        "operation": self.operation,
                        "stage": stage,
                        "duration_ms": timing.elapsed_ms,
                        "result_status": status,
                    },
                )
            except Exception:
                # Diagnostic logging must never replace a domain exception or
                # turn an otherwise valid document result into a failure.
                pass

    @property
    def timings(self) -> tuple[StageTiming, ...]:
        return tuple(self._timings)

    def diagnostics(self) -> tuple[dict[str, object], ...]:
        """Safe internal telemetry: no files, paths, raw errors or paragraphs."""
        return tuple({
            "stage": timing.stage,
            "elapsed_ms": timing.elapsed_ms,
            "status": timing.status,
        } for timing in self._timings)


__all__ = [
    "DocumentPipeline", "DocumentPipelineError", "StageTiming",
]
