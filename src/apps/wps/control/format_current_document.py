"""Thin WPS adapter for the shared document-formatting pipeline."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from contextvars import copy_context
from dataclasses import dataclass, replace
from pathlib import Path
import time
from typing import Any, Callable, Dict, Optional

from docxtool.document.official_service import (
    OfficialDocumentStageError,
    format_recognized_official_document,
    recognize_official_document,
)
from docxtool.document.models import DocumentData, FormatScope
from docxtool.document.engine.sections import NativePageSettings
from docxtool.document.engine.render_provenance import capture_render_provenance
from docxtool.sdk.binding import bind_physical_paragraphs
from docxtool.document.configuration.wps_profile import execution_profile

from .logging_adapter import (
    describe_failure, document_log_context, log_event, log_failure_diagnostics,
)


WPS_STYLE_PROFILE = "wps_builtin"
_PASSTHROUGH_SCOPE_ERRORS = {
    "WPS_FORMAT_SCOPE_BIND_FAILED",
    "WPS_FORMAT_SCOPE_INVALID",
    "WPS_FORMAT_SCOPE_SNAPSHOT_REQUIRED",
}


@dataclass(frozen=True)
class FormatResult:
    output_path: Path
    log_path: Path
    document_mode: str
    paragraph_count: int
    heading_count: int
    body_count: int
    export_stats: Dict[str, Any]


def format_current_document(
    source_path: str,
    output_path: str,
    *,
    operation_id: str,
    log_dir: Path,
    format_config: Optional[dict] = None,
    request_id: str = "",
    host_snapshot: Optional[dict] = None,
    selected_host_paragraph_indexes: Optional[list[int]] = None,
    recognition_relay: Optional[Callable[[DocumentData, str], DocumentData]] = None,
    recognition_summary_relay: Optional[Callable[[int, str], None]] = None,
    capture_native_provenance: bool = False,
    strict_source_trial: bool = False,
    preserve_native_section_layout: bool = False,
) -> FormatResult:
    """Format one saved DOCX through the authoritative production chain."""
    source = Path(source_path).expanduser().resolve()
    target = Path(output_path).expanduser().resolve()
    if source.suffix.lower() != ".docx" or not source.is_file():
        source_is_docx = source.suffix.lower() == ".docx"
        source_is_file = source.is_file()
        reason = (
            "输入文件扩展名不是 .docx，不能进行 DOCX 排版"
            if not source_is_docx else
            "输入的 DOCX 文件不存在或不是普通文件，需核对来源状态"
        )
        log_event(
            "ERROR", "format", "input.source.invalid", reason,
            {"request_id": request_id, "error_code": "INVALID_DOCX_INPUT",
             "source_file_present": source_is_file},
        )
        raise ValueError("INVALID_DOCX_INPUT")
    if target.suffix.lower() != ".docx":
        log_event(
            "ERROR", "format", "input.output.invalid",
            "输出文件扩展名不是 .docx，当前无法写入 DOCX 格式",
            {"request_id": request_id, "error_code": "INVALID_DOCX_OUTPUT"},
        )
        raise ValueError("INVALID_DOCX_OUTPUT")
    if source == target:
        log_event(
            "ERROR", "format", "input.path_collision", "正式排版输出不能覆盖正在打开的源文件",
            {"request_id": request_id, "error_code": "WPS_FORMAT_OUTPUT_MUST_BE_TEMPORARY"},
        )
        raise ValueError("WPS_FORMAT_OUTPUT_MUST_BE_TEMPORARY")

    with document_log_context(source, log_dir, operation_id, request_id) as log_path, ExitStack() as relay_stack:
        log_event(
            "INFO",
            "format",
            "pipeline.start",
            "开始执行 WPS一键排版工具排版主链",
            {"operation_id_short": operation_id[:12], "request_id": request_id, "recognition_mode": "authoritative"},
        )
        local_scope = selected_host_paragraph_indexes is not None
        scope_resolver = None
        if local_scope:
            if not isinstance(host_snapshot, dict):
                raise ValueError("WPS_FORMAT_SCOPE_SNAPSHOT_REQUIRED")
            selected_host_indexes = frozenset(selected_host_paragraph_indexes)
            if not selected_host_indexes or any(
                isinstance(index, bool) or not isinstance(index, int) or index < 0
                for index in selected_host_indexes
            ):
                raise ValueError("WPS_FORMAT_SCOPE_INVALID")
            host_text = {
                int(item["host_paragraph_index"]): str(item.get("raw_text", ""))
                for item in host_snapshot.get("paragraphs", [])
                if isinstance(item, dict)
                and isinstance(item.get("host_paragraph_index"), int)
                and item.get("story_type") == "main"
                and item.get("is_in_table") is not True
            }

            def resolve_scope(source_paragraphs):
                binding = bind_physical_paragraphs(source_paragraphs, host_snapshot)
                source_indexes = {
                    item.source_physical_paragraph_index
                    for item in binding
                    if item.host_paragraph_index in selected_host_indexes
                    and item.status in {"matched_unique", "matched_review"}
                }
                mapped_host_indexes = {
                    item.host_paragraph_index
                    for item in binding
                    if item.host_paragraph_index is not None
                    and item.status in {"matched_unique", "matched_review"}
                }
                unresolved = {
                    index
                    for index in selected_host_indexes - mapped_host_indexes
                    if host_text.get(index, "").strip()
                }
                if unresolved or not source_indexes:
                    raise ValueError("WPS_FORMAT_SCOPE_BIND_FAILED")
                log_event(
                    "INFO",
                    "format",
                    "scope.bind.completed",
                    "排版前页码范围已固定为源文档段落",
                    {
                        "operation_id_short": operation_id[:12],
                        "request_id": request_id,
                        "selected_count": len(source_indexes),
                        "scope_mode": "pre_format_pages",
                    },
                )
                return FormatScope("pre_format_pages", frozenset(source_indexes))

            scope_resolver = resolve_scope

        stage_started = time.monotonic()
        log_event("INFO", "format", "config.load.start", "开始加载正式排版配置", {"operation_id_short": operation_id[:12], "request_id": request_id})
        log_event("INFO", "format", "import.start", "开始导入并识别当前 DOCX", {"operation_id_short": operation_id[:12], "request_id": request_id, "stage": "import"})
        try:
            recognition = recognize_official_document(
                str(source),
                format_config=execution_profile(format_config),
                processing_strategy="strict" if strict_source_trial else "structural",
                recognition_mode="authoritative",
                strict_preservation=True,
                format_scope_resolver=scope_resolver,
            )
        except Exception as exc:
            if str(exc) in _PASSTHROUGH_SCOPE_ERRORS:
                log_event(
                    "ERROR",
                    "format",
                    "scope.bind.failed",
                    "无法将指定页码绑定到源文档段落",
                    {
                        "operation_id_short": operation_id[:12],
                        "request_id": request_id,
                        "stage": "scope_bind",
                        "error_code": str(exc),
                    },
                )
                log_failure_diagnostics(
                    "format", "scope.bind.failed.diagnostic", exc,
                    {"request_id": request_id, "operation_id_short": operation_id[:12],
                     "stage": "scope_bind", "source_file_present": source.is_file()},
                )
                raise
            error_code = (
                "WPS_FORMAT_CONFIG_FAILED"
                if isinstance(exc, OfficialDocumentStageError)
                and exc.stage == "config_load"
                else "WPS_FORMAT_IMPORT_FAILED"
            )
            event = "config.load.failed" if error_code == "WPS_FORMAT_CONFIG_FAILED" else "import.failed"
            message = (
                "正式排版配置加载中断" if error_code == "WPS_FORMAT_CONFIG_FAILED"
                else "DOCX 导入与识别中断"
            ) + "；" + describe_failure(exc) + "；请查阅同请求的现场诊断记录"
            log_failure_diagnostics(
                "format", event + ".diagnostic", exc,
                {"request_id": request_id, "operation_id_short": operation_id[:12],
                 "stage": "config_load" if error_code == "WPS_FORMAT_CONFIG_FAILED" else "import",
                 "config_provided": format_config is not None,
                 "source_file_present": source.is_file(),
                 "duration_ms": int((time.monotonic() - stage_started) * 1000)},
            )
            log_event(
                "ERROR",
                "format",
                event,
                message,
                {
                    "operation_id_short": operation_id[:12],
                    "request_id": request_id,
                    "stage": "config_load" if error_code == "WPS_FORMAT_CONFIG_FAILED" else "import",
                    "error_type": type(exc).__name__,
                    "error_code": error_code,
                    "duration_ms": int((time.monotonic() - stage_started) * 1000),
                },
            )
            raise RuntimeError(error_code) from exc

        if recognition_relay is None:
            raise RuntimeError("WPS_PUBLIC_SERVER_UNAVAILABLE")
        native_whole_document = capture_native_provenance and strict_source_trial and scope_resolver is None
        original = recognition.document.source_document if native_whole_document else None
        multiple_native_sections = (native_whole_document and original is not None and len(original.sections) > 1)
        if multiple_native_sections:
            log_event("WARNING", "format", "native.prepare.sections_preserved",
                      "\u539f\u6587\u6709\u591a\u8282\uff0c\u4fdd\u7559\u539f\u5206\u8282\u7ed3\u6784\u3001\u7f51\u683c\u548c\u9875\u7801\uff1b\u9875\u7709\u9875\u811a\u8ddd\u79bb\u5355\u72ec\u6838\u5bf9", {
                          "request_id": request_id, "stage": "prepare", "section_count": len(original.sections),
                      })
        settings = replace(NativePageSettings.from_profile(recognition.settings, recognition.rules),
                           preserve_section_layout=preserve_native_section_layout or multiple_native_sections,
                           format_story_distances=multiple_native_sections and not preserve_native_section_layout)
        summary_future = None
        if recognition_summary_relay is None:
            document = recognition_relay(recognition.document, "official")
        else:
            # V2 was explicitly negotiated by the caller. Only immutable metadata
            # crosses the worker boundary. Rendering cannot commit the live WPS
            # document; the receipt is awaited before returning an output plan.
            document = recognition.document
            paragraphs = document.paragraphs
            if type(paragraphs) is not list:
                raise RuntimeError("WPS_RELAY_SERIALIZATION_FAILED")
            executor = relay_stack.enter_context(ThreadPoolExecutor(max_workers=1, thread_name_prefix="wps-summary-relay"))
            summary_future = executor.submit(copy_context().run, recognition_summary_relay, len(paragraphs), "official")
        recognition = replace(recognition, settings=settings, document=document)
        document = recognition.document
        features = recognition.features
        log_event("INFO", "format", "config.page_grid.resolved", "已读取当前 WPS 格式设置的文档网格", {
            "operation_id_short": operation_id[:12], "request_id": request_id,
            "grid_alignment": settings.grid_type, "chars_per_line": settings.chars_per_line,
            "lines_per_page": settings.lines_per_page, "line_spacing_pt": settings.line_spacing_value,
        })
        processing = features.get("processing", {}) if isinstance(features, dict) else {}
        numbering = features.get("numbering", {}) if isinstance(features, dict) else {}
        punctuation = features.get("punctuation", {}) if isinstance(features, dict) else {}
        log_event(
            "INFO",
            "format",
            "config.load.completed",
            "正式排版配置加载完成",
            {
                "operation_id_short": operation_id[:12],
                "request_id": request_id,
                "duration_ms": int((time.monotonic() - stage_started) * 1000),
                "processing_strategy": processing.get("strategy", "structural") if isinstance(processing, dict) else "structural",
                "style_profile": WPS_STYLE_PROFILE,
                "numbering_enabled": bool(numbering.get("enabled", False)) if isinstance(numbering, dict) else False,
                "punctuation_safe_enabled": bool(punctuation.get("enabled", False)) if isinstance(punctuation, dict) else False,
            },
        )
        log_event(
            "INFO",
            "format",
            "import.completed",
            "DOCX 导入识别完成",
            {
                "operation_id_short": operation_id[:12],
                "request_id": request_id,
                "stage": "import",
                "document_mode": document.doc_mode or "UNKNOWN",
                "paragraph_count": len(document.paragraphs),
                "processing_strategy": getattr(
                    document, "processing_strategy", processing["strategy"]
                ),
                "strict_preservation": bool(
                    getattr(document, "strict_preservation", False)
                ),
                "inline_heading_body_count": sum(
                    1
                    for paragraph in document.paragraphs
                    if paragraph.type_id == "heading2"
                    and getattr(paragraph, "meta", {}).get("heading_inline_body")
                ),
                "duration_ms": int((time.monotonic() - stage_started) * 1000),
            },
        )

        stage_started = time.monotonic()
        if features.get("letterhead", {}).get("enabled"):
            log_event(
                "INFO", "format", "config.letterhead.separate_action",
                "版头配置由顶部“添加版头”单独使用，一键排版不插入或替换版头",
                {"operation_id_short": operation_id[:12], "request_id": request_id},
            )
        log_event("INFO", "format", "engine.export.start", "开始执行排版引擎导出", {"operation_id_short": operation_id[:12], "request_id": request_id, "stage": "engine_export"})
        try:
            with capture_render_provenance(capture_native_provenance):
                formatted = format_recognized_official_document(
                    recognition,
                    str(target),
                    style_profile=WPS_STYLE_PROFILE,
                    letterhead_options={"enabled": False},
                )
                if native_whole_document and original is not None and not settings.preserve_section_layout:
                    from docx import Document
                    from .native_format_plan import native_grid_height_conflict, needs_existing_footer_preservation
                    from .native_page_box import wps_page_field_blocker

                    rendered = Document(target)
                    keep_footer = needs_existing_footer_preservation(original, rendered)
                    height_conflict = None if keep_footer else native_grid_height_conflict(original, rendered)
                    if height_conflict:
                        log_event("WARNING", "format", "native.prepare.grid_height_preserved",
                                  "\u8bbe\u5b9a\u7684\u9875\u9762\u7f51\u683c\u8d85\u8fc7\u7eb8\u5f20\u53ef\u7528\u9ad8\u5ea6\uff0c\u4fdd\u7559\u539f\u9875\u9762\u3001\u7f51\u683c\u548c\u9875\u7801\uff0c\u7ee7\u7eed\u6b63\u6587\u6392\u7248", {
                                      "request_id": request_id, "stage": "prepare",
                                      "operation_id_short": operation_id[:12], **height_conflict,
                                  })
                    if keep_footer:
                        log_event("WARNING", "format", "native.prepare.existing_footer_preserved",
                                  "现有页脚不能等价改写；保留原页面设置、网格和页码，继续正文原位排版",
                                  {"request_id": request_id, "stage": "prepare",
                                   "operation_id_short": operation_id[:12],
                                   "failure_reason": wps_page_field_blocker(original) or "target_footer_policy"})
                    if keep_footer or height_conflict:
                        formatted = format_recognized_official_document(
                            replace(recognition, settings=replace(settings, preserve_section_layout=True)),
                            str(target), style_profile=WPS_STYLE_PROFILE, letterhead_options={"enabled": False},
                        )
            export_stats = dict(formatted.export_stats)
        except OfficialDocumentStageError as exc:
            if exc.stage == "integrity_validation":
                event = "integrity.validate.failed"
                message = "输出 DOCX 完整性验证未通过"
                error_code = "WPS_FORMAT_INTEGRITY_FAILED"
                stage = "integrity_validation"
            elif exc.stage == "engine_export":
                event = "engine.export.failed"
                message = "排版引擎导出中断"
                error_code = "WPS_FORMAT_EXPORT_FAILED"
                stage = "engine_export"
            else:
                raise
            log_failure_diagnostics(
                "format", event + ".diagnostic", exc,
                {"request_id": request_id, "operation_id_short": operation_id[:12],
                 "stage": stage, "source_file_present": source.is_file(),
                 "output_file_present": target.is_file()},
            )
            log_event(
                "ERROR",
                "format",
                event,
                message + "；" + describe_failure(exc) + "；请核对相邻验证/导出诊断",
                {
                    "operation_id_short": operation_id[:12],
                    "request_id": request_id,
                    "stage": stage,
                    "error_type": type(exc.__cause__).__name__ if exc.__cause__ else type(exc).__name__,
                    "error_code": error_code,
                    "duration_ms": int((time.monotonic() - stage_started) * 1000),
                },
            )
            raise RuntimeError(error_code) from exc
        except Exception as exc:
            log_failure_diagnostics(
                "format", "engine.export.failed.diagnostic", exc,
                {"request_id": request_id, "operation_id_short": operation_id[:12],
                 "stage": "engine_export", "source_file_present": source.is_file(),
                 "output_file_present": target.is_file()},
            )
            log_event("ERROR", "format", "engine.export.failed",
                      "排版引擎导出中断；" + describe_failure(exc) +
                      "；请检查异常链和导出目标状态", {"operation_id_short": operation_id[:12], "request_id": request_id, "stage": "engine_export", "error_type": type(exc).__name__, "error_code": "WPS_FORMAT_EXPORT_FAILED", "duration_ms": int((time.monotonic() - stage_started) * 1000)})
            raise RuntimeError("WPS_FORMAT_EXPORT_FAILED") from exc
        log_event("INFO", "format", "engine.export.completed", "排版引擎导出完成", {"operation_id_short": operation_id[:12], "request_id": request_id, "stage": "engine_export", "warning_count": len(export_stats.get("compatibility_warnings", [])), "duration_ms": int((time.monotonic() - stage_started) * 1000)})
        log_event("INFO", "format", "integrity.validate.completed", "输出 DOCX 完整性验证完成", {"operation_id_short": operation_id[:12], "request_id": request_id, "stage": "integrity_validation"})

        if summary_future is not None:
            summary_future.result()  # A failed/mismatched receipt never releases a native write plan.

        headings = sum(1 for item in document.paragraphs if item.type_id.startswith("heading"))
        body = sum(1 for item in document.paragraphs if item.type_id == "body")
        log_event(
            "INFO",
            "format",
            "pipeline.completed",
            "WPS一键排版工具排版主链执行完成",
            {
                "operation_id_short": operation_id[:12],
                "request_id": request_id,
                "document_mode": document.doc_mode or "UNKNOWN",
                "paragraphs": len(document.paragraphs),
                "headings": headings,
                "body_count": body,
            },
        )
        return FormatResult(
            output_path=target,
            log_path=Path(log_path),
            document_mode=document.doc_mode or "UNKNOWN",
            paragraph_count=len(document.paragraphs),
            heading_count=headings,
            body_count=body,
            export_stats=dict(export_stats),
        )
