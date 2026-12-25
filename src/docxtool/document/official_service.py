"""Public recognition and rendering API of the official-document domain.

Web, WPS and SDK callers use this module as the application boundary.  The
document importer, recognition pipeline and optional engine remain owned by
their existing layers; this module only loads their shared configuration,
passes the explicit boundary arguments through, and records which stage
failed when an application call cannot complete.
"""

from __future__ import annotations

from dataclasses import dataclass
import logging

from docxtool.document.diagnostics.logging import log_event, log_failure_evidence
from docxtool.logging_evidence import failure_description
from pathlib import Path
from typing import Any, Mapping

from docxtool.application.document_pipeline import DocumentPipeline
from docxtool.document.configuration.processing import DEFAULT_PROCESSING_STRATEGY, normalize_processing_strategy
from docxtool.document.configuration.validation import load_rules_and_settings
from docxtool.document.engine import export_doc
from docxtool.document.importer import DocxImporter
from docxtool.security import validate_docx_integrity


_LOGGER = logging.getLogger("docx_tool.application.official")

_PASSTHROUGH_SCOPE_ERRORS = {
    "WPS_FORMAT_SCOPE_BIND_FAILED",
    "WPS_FORMAT_SCOPE_INVALID",
    "WPS_FORMAT_SCOPE_SNAPSHOT_REQUIRED",
}


@dataclass(frozen=True)
class OfficialRecognitionResult:
    """The shared result of configuration loading and DOCX recognition."""

    document: object
    rules: tuple[object, ...]
    settings: object
    features: dict[str, Any]


@dataclass(frozen=True)
class OfficialFormatResult:
    """The result of formatting an already recognized document."""

    recognition: OfficialRecognitionResult
    output_path: str
    export_stats: dict[str, Any]


class OfficialDocumentStageError(RuntimeError):
    """Identify the application stage that failed while preserving its cause."""

    def __init__(self, stage: str, message: str | None = None) -> None:
        self.stage = str(stage)
        super().__init__(message or f"official document stage failed: {self.stage}")


def _merge_feature_mappings(
    base: Mapping[str, Any] | None,
    overrides: Mapping[str, Any] | None,
) -> dict[str, Any]:
    """Recursively merge feature overrides without mutating parser output."""
    merged = dict(base or {})
    if overrides is None:
        return merged
    if not isinstance(overrides, Mapping):
        raise TypeError("feature_overrides 必须是配置对象")
    for key, value in overrides.items():
        current = merged.get(key)
        if isinstance(current, Mapping) and isinstance(value, Mapping):
            merged[key] = _merge_feature_mappings(current, value)
        else:
            merged[key] = value
    return merged


def _effective_strategy(
    configured_features: Mapping[str, Any],
    requested_strategy: str | None,
) -> str:
    configured_processing = configured_features.get("processing", {})
    if not isinstance(configured_processing, Mapping):
        configured_processing = {}
    raw = requested_strategy
    if raw is None or not str(raw).strip():
        raw = configured_processing.get("strategy", DEFAULT_PROCESSING_STRATEGY)
    try:
        return normalize_processing_strategy(raw)
    except ValueError as exc:
        raise ValueError(
            "processing_strategy 必须是 smart、strict、normalize 或 structural"
        ) from exc


def _feature_value(
    features: Mapping[str, Any],
    key: str,
    default: Any,
) -> Any:
    value = features.get(key, default)
    return default if value is None else value


def recognize_official_document(
    filepath: str | Path,
    *,
    format_config: Mapping[str, Any] | None = None,
    processing_strategy: str | None = None,
    recognition_mode: str = "authoritative",
    strict_preservation: bool = True,
    feature_overrides: Mapping[str, Any] | None = None,
    format_scope: object | None = None,
    format_scope_resolver: object | None = None,
) -> OfficialRecognitionResult:
    """Load configuration and recognize one official DOCX document."""
    pipeline = DocumentPipeline("official", "recognize")
    try:
        config = None if format_config is None else dict(format_config)
        rules, settings, configured_features = pipeline.run_stage(
            "config", lambda: load_rules_and_settings(config)
        )
        features = _merge_feature_mappings(configured_features, feature_overrides)
        processing = _merge_feature_mappings(features.get("processing"), None)
        processing["strategy"] = _effective_strategy(features, processing_strategy)
        features["processing"] = processing
        recognition = _merge_feature_mappings(features.get("recognition"), None)
        recognition["mode"] = str(recognition_mode or "authoritative")
        features["recognition"] = recognition
    except Exception as exc:
        log_failure_evidence(
            _LOGGER, "official.config.load.failed.diagnostic", exc,
            module="core", component="official",
            fields={"stage": "config_load", "config_provided": format_config is not None},
        )
        log_event(_LOGGER, logging.ERROR, "official.config.load.failed",
                  "公文配置加载失败；" + failure_description(exc) + "；请核对同任务配置诊断",
                  module="core", component="official")
        raise OfficialDocumentStageError("config_load") from exc

    try:
        document = pipeline.run_stage(
            "recognize",
            lambda: DocxImporter().load(
                str(filepath),
                rules,
                features=features,
                strict_preservation=bool(strict_preservation),
                recognition_mode=recognition["mode"],
                format_scope=format_scope,
                format_scope_resolver=format_scope_resolver,
            ),
        )
    except Exception as exc:
        if str(exc) in _PASSTHROUGH_SCOPE_ERRORS:
            raise
        log_failure_evidence(
            _LOGGER, "official.recognition.failed.diagnostic", exc,
            module="core", component="official",
            fields={"stage": "recognition", "strict_preservation": bool(strict_preservation)},
        )
        log_event(_LOGGER, logging.ERROR, "official.recognition.failed",
                  "公文导入与识别未完成；" + failure_description(exc) + "；请核对同任务识别诊断",
                  module="core", component="official")
        raise OfficialDocumentStageError("recognition") from exc
    return OfficialRecognitionResult(
        document=document,
        rules=tuple(rules or ()),
        settings=settings,
        features=features,
    )


def format_recognized_official_document(
    recognition: OfficialRecognitionResult,
    output_path: str | Path,
    *,
    numbered_bold_enabled: bool | None = None,
    page_number_enabled: bool | None = None,
    numbering_options: Mapping[str, Any] | None = None,
    page_number_options: Mapping[str, Any] | None = None,
    signature_block_options: Mapping[str, Any] | None = None,
    table_format_options: Mapping[str, Any] | None = None,
    cleanup_options: Mapping[str, Any] | None = None,
    letterhead_options: Mapping[str, Any] | None = None,
    style_profile: str = "docxtool",
) -> OfficialFormatResult:
    """Format an existing recognition result and validate the output package."""
    features = recognition.features if isinstance(recognition.features, Mapping) else {}
    engine_numbered_bold = (
        _feature_value(features, "numbered_bold_enabled", True)
        if numbered_bold_enabled is None
        else numbered_bold_enabled
    )
    engine_page_number = (
        _feature_value(features, "page_number_enabled", True)
        if page_number_enabled is None
        else page_number_enabled
    )
    engine_numbering = (
        features.get("numbering") if numbering_options is None else numbering_options
    )
    engine_page_number_options = (
        features.get("page_number")
        if page_number_options is None
        else page_number_options
    )
    engine_signature = (
        features.get("signature_block")
        if signature_block_options is None
        else signature_block_options
    )
    engine_table = (
        features.get("table_format")
        if table_format_options is None
        else table_format_options
    )
    engine_line_break = features.get("chinese_line_break")
    engine_cleanup = features.get("cleanup") if cleanup_options is None else cleanup_options
    engine_letterhead = (
        features.get("letterhead") if letterhead_options is None else letterhead_options
    )
    target = str(output_path)
    pipeline = DocumentPipeline("official", "format")
    try:
        export_stats = pipeline.run_stage("render", lambda: export_doc(
            recognition.document,
            recognition.rules,
            recognition.settings,
            target,
            numbered_bold_enabled=bool(engine_numbered_bold),
            page_number_enabled=bool(engine_page_number),
            numbering_options=engine_numbering,
            page_number_options=engine_page_number_options,
            signature_block_options=engine_signature,
            table_format_options=engine_table,
            **({"chinese_line_break_options": engine_line_break}
               if engine_line_break is not None else {}),
            cleanup_options=engine_cleanup,
            letterhead_options=engine_letterhead,
            style_profile=style_profile,
        )) or {}
    except Exception as exc:
        log_failure_evidence(_LOGGER, "official.export.failed.diagnostic", exc,
                             module="core", component="official",
                             fields={"stage": "engine_export"})
        log_event(_LOGGER, logging.ERROR, "official.export.failed",
                  "公文排版导出中断；" + failure_description(exc) + "；请查看导出阶段诊断",
                  module="core", component="official")
        raise OfficialDocumentStageError("engine_export") from exc
    try:
        pipeline.run_stage("verify", lambda: validate_docx_integrity(target))
    except Exception as exc:
        log_failure_evidence(_LOGGER, "official.integrity.failed.diagnostic", exc,
                             module="core", component="official",
                             fields={"stage": "integrity_validation"})
        log_event(_LOGGER, logging.ERROR, "official.integrity.failed",
                  "公文输出完整性校验未通过；" + failure_description(exc) + "；请核对校验诊断",
                  module="core", component="official")
        raise OfficialDocumentStageError("integrity_validation") from exc
    return OfficialFormatResult(
        recognition=recognition,
        output_path=target,
        export_stats=dict(export_stats),
    )


def format_official_document(
    filepath: str | Path,
    output_path: str | Path,
    *,
    format_config: Mapping[str, Any] | None = None,
    processing_strategy: str | None = None,
    recognition_mode: str = "authoritative",
    strict_preservation: bool = True,
    feature_overrides: Mapping[str, Any] | None = None,
    format_scope: object | None = None,
    format_scope_resolver: object | None = None,
    numbered_bold_enabled: bool | None = None,
    page_number_enabled: bool | None = None,
    numbering_options: Mapping[str, Any] | None = None,
    page_number_options: Mapping[str, Any] | None = None,
    signature_block_options: Mapping[str, Any] | None = None,
    table_format_options: Mapping[str, Any] | None = None,
    cleanup_options: Mapping[str, Any] | None = None,
    letterhead_options: Mapping[str, Any] | None = None,
    style_profile: str = "docxtool",
) -> OfficialFormatResult:
    """Recognize and then format one official DOCX document."""
    recognition = recognize_official_document(
        filepath,
        format_config=format_config,
        processing_strategy=processing_strategy,
        recognition_mode=recognition_mode,
        strict_preservation=strict_preservation,
        feature_overrides=feature_overrides,
        format_scope=format_scope,
        format_scope_resolver=format_scope_resolver,
    )
    return format_recognized_official_document(
        recognition,
        output_path,
        numbered_bold_enabled=numbered_bold_enabled,
        page_number_enabled=page_number_enabled,
        numbering_options=numbering_options,
        page_number_options=page_number_options,
        signature_block_options=signature_block_options,
        table_format_options=table_format_options,
        cleanup_options=cleanup_options,
        letterhead_options=letterhead_options,
        style_profile=style_profile,
    )
