"""WPS logging bridge that reuses the shared application logging contract.

WPS runtime logs and core document logs share the same timestamp/level/logger
format. This module owns only WPS-specific message shaping and never changes
the shared global logging implementation.
"""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
import hashlib
import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any, Dict, Iterator, Optional

from docxtool.logging_evidence import failure_description, failure_facts

from docxtool.document.diagnostics.logging import (
    OneClickFormatFormatter,
    SharingSafeRotatingFileHandler as _SharingSafeRotatingFileHandler,
    configure_logging,
    get_logger,
    make_document_log_path,
    mark_failure_diagnostic_logged,
    reset_context_log_path,
    set_context_log_path,
)

LOGGER = get_logger()
WPS_LOG_MAX_BYTES = 10 * 1024 * 1024
WPS_LOG_BACKUP_COUNT = 5
NATIVE_LOG_BATCH_LIMIT = 32
_WPS_FILE_HANDLER: Optional[RotatingFileHandler] = None
SAFE_WPS_LOG_FIELDS = frozenset(
    {
        "active_document_present", "active_element_id", "active_element_tag", "active_window_present", "at_end",
        "host_phase", "property_group", "property_name", "property_action", "actual_state", "actual_value",
        "rollback_attempted", "rollback_setter_failed", "rollback_property_readback_matches",
        "rollback_snapshot_matches", "rollback_saved_matches",
        "rollback_saved_state_stable", "rollback_standard_property_readback_matches",
        "rollback_drawing_grid_readback_matches", "rollback_text_grid_readback_matches",
        "rollback_drawing_grid_failed_property", "rollback_text_grid_failed_property",
        "section_index", "source_footer_count", "target_footer_count", "page_box_plan_ready",
        "source_grid_present", "grid_char_space_matches", "grid_line_pitch_matches",
        "grid_alignment", "chars_per_line", "lines_per_page",
        "property_origin", "source_index", "output_index", "run_start_utf16",
        "table_count", "table_index", "row_index", "cell_index", "paragraph_index",
        "expected_length", "actual_length", "range_start_matches", "range_end_matches",
        "raw_utf16_length", "source_section_break", "terminal_form_feed",
        "expected_in_table", "observed_in_table", "source_line_break_count",
        "expected_count", "observed_count",
        "planned_property_count", "write_attempted", "save_called", "ownership_lost", "chunk_count",
        "font_range_count", "font_property_op_count", "font_write_count", "paragraph_batch_count",
        "animation_unit", "batch_kind", "grapheme_index", "grapheme_count", "grapheme_range_count", "grapheme_range_start", "grapheme_range_end",
        "grapheme_start_utf16", "grapheme_end_utf16", "grapheme_utf16_length", "grapheme_source_run_count",
        "grapheme_property_op_count", "planned_grapheme_range_count", "grapheme_batch_count",
        "changed_grapheme_batch_count", "unchanged_grapheme_batch_count", "grapheme_refresh_count",
        "changed_grapheme_count", "grapheme_write_count", "paragraph_duration_ms", "yield_method", "last_refresh_state",
        "write_mode", "property_op_count", "refresh_count", "refresh_attempt_count", "refresh_trace_count", "setup_batch_count",
        "write_duration_ms", "refresh_duration_ms", "snapshot_before_ms", "snapshot_after_ms",
        "snapshot_duration_ms", "safety_check_ms", "host_check_performed", "host_check_count", "host_check_ms",
        "snapshot_read_count", "snapshot_mode", "readback_duration_ms",
        "flat_opc_ms", "engine_ms", "native_plan_ms", "transaction_ms", "capture_rows_ms", "capture_xml_ms",
        "snapshot_upload_ms", "prepare_ms", "host_apply_ms", "structure_verify_ms", "commit_ms", "presentation_ms",
        "packet_compile_ms", "packet_count", "packet_changed_property_count", "packet_eligible_count",
        "writer_version", "wps_build", "format_verification", "transaction_integrity_verified",
        "command_font_count", "command_paragraph_count", "command_binding_count",
        "retained_original_validation_obligations_count", "rollback_snapshot_only_property_count",
        "rollback_command_fields_verification", "rollback_retained_property_readback_matches",
        "rollback_retained_standard_property_readback_matches",
        "rollback_undo_count", "rollback_single_undo_confirmed", "rollback_grid_verification",
        "rollback_snapshot_receipt_verified", "rollback_snapshot_receipt_accepted",
        "xml_readback_property_count", "native_readback_property_count", "xml_readback_disagreement_count",
        "xml_color_readback_property_count", "xml_underline_readback_property_count", "xml_font_slot_readback_property_count",
        "xml_paragraph_readback_property_count",
        "native_batch_proven_property_count", "native_batch_getter_count", "native_batch_range_count",
        "merged_write_count", "merged_target_count",
        "eligible_count", "unchanged_count", "protected_count", "unavailable_count",
        "host_check_interval", "host_check_policy", "yield_mode",
        "event_loop_yield_ms", "total_yield_ms", "property_range_start", "property_range_end",
        "expected_part", "observed_part", "previous_part", "next_part", "offset_utf16",
        "actual_delay_ms", "application_available",
        "applied_count", "applied_total", "backup_state",
        "batch_index", "binding_status", "block_count", "block_index", "blocks", "book_count",
        "body_client_height", "body_client_width", "body_count", "body_scroll_height",
        "body_scroll_width", "bootstrap_id", "busy", "callbacks_registered", "cause_event",
        "checkpoint", "cleared_count", "command", "compatibility_warnings", "config_file", "config_present", "config_source", "config_version", "profile_revision", "separator_color_verified",
        "chapter_end_offset", "chapter_index", "confirmed", "confirmed_count", "content_bottom", "content_client_height",
        "content_client_width", "content_end_offset", "content_height", "content_scroll_height", "content_top",
        "control_host", "control_port", "control_url_present",
        "current_status",
        "deleted_count", "device_id_short", "device_pixel_ratio", "document_client_height", "document_client_width",
        "document_has_focus", "document_id_short", "document_matches_expected", "document_mode",
        "document_ready_state", "document_scroll_height", "document_scroll_width",
        "direction", "docxtool_version", "duration_ms", "end_offset", "end_utf16", "error_code", "error_type",
        "event_sequence", "executable", "failed_count", "file_id", "flushed_count",
        "generation_changed", "headings", "heading_count", "heading_level", "host", "host_generation",
        "header_bottom", "header_clipped_top", "header_display", "header_height",
        "header_offset_height", "header_offset_top", "header_opacity", "header_overflow",
        "header_position", "header_top", "header_transform", "header_visibility", "header_z_index",
        "host_instance_id_short", "host_paragraph_index", "host_ready",
        "host_runtime_present", "http_status", "inner_height", "inner_width", "interval_ms",
        "layout_event_count", "log_file", "method", "network_available",
        "locator_status", "locator_verified", "observed_delay_ms", "operation_id_short", "outer_height", "outer_width",
        "page_persisted", "page_version", "page_x_offset", "page_y_offset", "pane_branch",
        "notification_count", "pending_notification_count", "acknowledged_count",
        "pane_dock_position", "pane_dock_position_after", "pane_dock_position_before",
        "pane_dock_position_effective", "pane_dock_position_requested", "pane_expected_dock_position",
        "pane_found", "pane_id", "pane_instance_id", "pane_instance_id_present",
        "pane_reference_matches", "pane_visible", "pane_visible_after", "pane_visible_before",
        "pane_visible_effective", "pane_visible_requested", "pane_width", "pane_width_after",
        "pane_width_before", "pane_width_effective", "pane_width_requested", "paragraph_count",
        "paragraphs", "path", "pending_present", "plan_id_short", "plugin_storage_available", "processing_strategy",
        "physical_occurrence_index", "physical_paragraph_index", "physical_text_length_utf16",
        "poll_interval_ms", "port", "previous_state", "previous_status", "primary_error_code", "punctuation_safe_enabled",
        "process_count", "queued_count", "raw_length", "raw_present", "readback_present", "reader_client_height", "reader_scroll_height", "reader_scroll_top", "rendered_paragraph_count", "requested_start_offset",
        "characters_count", "first_ordinal", "end_ordinal", "first_boundary_present", "last_boundary_present", "set_range_available",
        "navigation_mode", "overlap_px", "page_distance_px", "progress_offset", "progress_percent", "scroll_top_before", "scroll_top_after", "line_height_px", "speed", "previous_window_end_offset",
        "reason", "recognition_mode", "recommended_action", "replaced", "previous_request_id", "request_id", "request_id_match",
        "request_key", "request_status", "response_ok", "return_code", "review", "review_count",
        "result_sync_error_code", "result_sync_status",
        "ribbon_ui_available", "segment_count", "segment_index", "skipped_count", "slot_occupied", "source_state", "stage",
        "root_scroll_top", "body_scroll_top", "content_scroll_top", "scheduled_delay_ms",
        "screen_avail_height", "screen_avail_left", "screen_avail_top", "screen_avail_width",
        "screen_height", "screen_width",
        "sdk_error_code", "sdk_error_path", "sdk_error_reason",
        "start_offset", "start_utf16", "state", "state_revision", "status", "style_profile", "table_paragraph_count", "target_in_current_window", "target_offset", "temporary_state", "text_chars",
        "state_wait_in_flight", "state_wait_stopped", "stored_pane_id_present", "timer_drift_ms", "token_present",
        "top_element_id", "top_element_tag", "total_duration_ms", "trigger", "type_id",
        "unresolved", "unresolved_count", "numbering_enabled",
        "validated_count", "value_present", "wait_attempts", "wait_timed_out", "warning_code", "warning_count",
        "visibility_state", "visual_viewport_height", "visual_viewport_offset_top",
        "visual_viewport_page_top", "visual_viewport_width",
        "frame_element_present", "physical_header_height", "physical_inner_height", "physical_inner_width",
        "window_screen_left", "window_screen_top", "window_screen_x", "window_screen_y",
        "window_top_is_self", "user_id_short",
        "source", "style_key", "lookup_mode", "builtin_id", "lookup_success", "builtin_confirmed", "style_name_kind",
        "style_index", "style_count", "change_count", "matched_style_count", "hidden_style_count", "failed_style_count", "gallery_warning_count", "profile_style_count",
        "reference_matches", "target_identity_readable", "active_identity_readable",
        "expected_color_index", "observed_color_index",
        "unit", "observed_indent_pt",
        "scanned_paragraph_count", "matched_paragraph_count", "migrated_paragraph_count",
        "line_spacing_pt", "document_read_only", "failure_reason", "field_name", "expected_value", "observed_value",
        "exception_chain", "exception_errno", "config_provided", "source_file_present",
        "output_file_present", "relay_configured", "monitor_running", "thread_alive",
        "monitor_occupied", "fatal_error_present", "queue_depth_observed",
        "expected_font", "observed_font", "expected_size_pt", "observed_size_pt", "expected_bold", "observed_bold",
        "expected_alignment", "observed_alignment", "readback_ok", "rollback_count", "rollback_failed",
        "bridge_ready", "command_sequence",
        "book_id_short", "chapter_count", "encoding", "size_bytes",
        "preview_confirmed_count", "preview_eligible_count", "preview_review_count", "bound_count", "skipped_blank_count",
        "body_node_count", "body_bound_count", "body_unresolved_count", "node_count",
        "conversion_state", "inline_shape_count", "mismatch_count", "section_count",
        "shape_count", "source_format", "target_format", "target_state", "wpsjs_version",
        "document_number_length", "mark_length", "replaceable", "separator_style",
        "signer_present", "strict_preservation", "inline_heading_body_count",
        "toc_title_count", "toc1_count", "toc2_count", "toc3_count", "toc_page_number_count",
        "format_failed_count", "collection_read_failure_count", "range_read_failure_count",
        "toc_present", "contract_available", "toc_result_located", "formatted_entry_count",
        "unrecognized_entry_count", "complete",
    }
)


_WPS_OPERATION_HANDLER: Optional[RotatingFileHandler] = None
_PIPELINE_LOGGER = logging.getLogger('docxtool.application.pipeline')
_PIPELINE_LEVEL_BEFORE_WPS: Optional[int] = None
_ACTIVE_WPS_DOCUMENT_TASK: ContextVar[Optional[dict]] = ContextVar('active_wps_document_task', default=None)

# Six product stages; only tag events actually emitted by the processing chain.
PIPELINE_STAGES = (
    ('01', '格式统一'), ('02', '导入与分段'), ('03', '语义识别'),
    ('04', '规范化'), ('05', '排版渲染'), ('06', '输出校验'),
)
_PIPELINE_STAGE_INDEX = {
    'convert': 0, 'import': 1, 'recognize': 2, 'normalize': 3,
    'plan': 4, 'render': 4, 'verify': 5, 'deliver': 5,
}
_CORE_MODULE_STAGE = {
    'importer': 1, 'segmentation': 1, 'recognition': 2,
    'normalization': 3, 'engine': 4, 'exporter': 5,
}


def _six_layer_stage(record: logging.LogRecord) -> Optional[int]:
    """Infer *observed* processing stages; never synthesize absent stages."""
    if record.name == _PIPELINE_LOGGER.name and record.msg == 'document.pipeline.stage':
        return _PIPELINE_STAGE_INDEX.get(str(getattr(record, 'stage', '')))
    module = str(getattr(record, 'docxtool_module', '')).lower()
    if module in _CORE_MODULE_STAGE:
        return _CORE_MODULE_STAGE[module]
    if record.name.startswith('docx_tool.'):
        module = record.name.split('.')[1]
        if module in _CORE_MODULE_STAGE:
            return _CORE_MODULE_STAGE[module]
    component = str(getattr(record, 'wps_component', ''))
    event = str(getattr(record, 'wps_event', ''))
    if component == 'preview' and event.startswith('recognition.'):
        return 2
    if component == 'format':
        if event.startswith('conversion.'):
            return 0
        if event.startswith('import.'):
            return 1
        if event.startswith('recognition.'):
            return 2
        if event.startswith('normalization.'):
            return 3
        if event.startswith('engine.export.'):
            return 4
        if event.startswith('integrity.validate.'):
            return 5
    return None


class _OperationsFormatter(OneClickFormatFormatter):
    """Prefix the existing redacted message with a stage or task marker."""

    def format(self, record: logging.LogRecord) -> str:
        base = super().format(record)
        stage = _six_layer_stage(record)
        tag = 'TASK' if stage is None else f'L{PIPELINE_STAGES[stage][0]} {PIPELINE_STAGES[stage][1]}'
        result = base.replace('] ', f'] [{tag}] ', 1)
        if record.name == _PIPELINE_LOGGER.name and record.msg == 'document.pipeline.stage':
            # Show the real pipeline stage, status and timing, not an assumed
            # six-stage success sequence.
            result += (
                f" | stage={_safe_value(getattr(record, 'stage', ''))}"
                f" result={_safe_value(getattr(record, 'result_status', ''))}"
                f" duration_ms={_safe_value(getattr(record, 'duration_ms', ''))}"
            )
        task = _ACTIVE_WPS_DOCUMENT_TASK.get()
        if task is not None and not getattr(record, 'wps_component', None):
            # Core events are not WPS-aware; stamp correlation metadata without
            # adding it to the shared DocumentPipeline or the user document.
            result += (
                f" | operation_id_short={_safe_value(task['operation_id_short'])}"
                f" request_id={_safe_value(task['request_id'])}"
            )
        return result


class _OperationFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        if _ACTIVE_WPS_DOCUMENT_TASK.get() is not None:
            return True
        component = str(getattr(record, 'wps_component', ''))
        event = str(getattr(record, 'wps_event', ''))
        fields = getattr(record, 'wps_fields', {})
        if not (fields.get('operation_id_short') or fields.get('request_id')):
            return False
        return component in {'format', 'preview', 'transaction', 'conversion'} or (
            component == 'control' and event.startswith(('format.', 'preview.', 'recognition.'))
        )


class _RuntimeFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        # WPS/Host operational envelopes remain searchable in the runtime log;
        # high-volume document engine records have one main owner: operations.
        return _ACTIVE_WPS_DOCUMENT_TASK.get() is None


class _WpsConsoleFilter(logging.Filter):
    """Keep user-facing WPS milestones and all real warnings/errors visible."""

    _UI_EVENTS = {
        'launcher.session.start', 'launcher.desktop.service.ready',
        'host.start.completed', 'taskpane.loaded', 'taskpane.rebuild.completed',
        'taskpane.show.completed', 'taskpane.panel_ready.completed',
        'wps.format_settings.open.begin', 'wps.format_settings.click.received',
        'recognition.start', 'recognition.completed', 'pipeline.start',
        'pipeline.completed', 'commit.completed', 'finalize.completed',
        'format.native.completed', 'format.native.cancelled',
    }

    def filter(self, record: logging.LogRecord) -> bool:
        if record.levelno >= logging.WARNING:
            return True
        if record.levelno < logging.INFO:
            return False
        event = str(getattr(record, 'wps_event', ''))
        component = str(getattr(record, 'wps_component', ''))
        if event in self._UI_EVENTS:
            return True
        if component == 'host' and event == 'format.native.checkpoint':
            return getattr(record, 'wps_fields', {}).get('checkpoint') == 'direct_format_cleanup'
        if component in {'format-settings', 'paper-settings', 'ribbon'}:
            return event.endswith(('.completed', '.saved', '.opened', '.closed'))
        return False


def _close_wps_handlers(logger: logging.Logger) -> None:
    global _WPS_FILE_HANDLER, _WPS_OPERATION_HANDLER, _PIPELINE_LEVEL_BEFORE_WPS
    for handler in (_WPS_FILE_HANDLER, _WPS_OPERATION_HANDLER):
        if handler is None:
            continue
        logger.removeHandler(handler)
        _PIPELINE_LOGGER.removeHandler(handler)
        handler.close()
    _WPS_FILE_HANDLER = None
    _WPS_OPERATION_HANDLER = None
    if _PIPELINE_LEVEL_BEFORE_WPS is not None:
        _PIPELINE_LOGGER.setLevel(_PIPELINE_LEVEL_BEFORE_WPS)
        _PIPELINE_LEVEL_BEFORE_WPS = None
    for target_handler in logger.handlers:
        for existing_filter in list(target_handler.filters):
            if isinstance(existing_filter, _WpsConsoleFilter):
                target_handler.removeFilter(existing_filter)


def configure_wps_logging(app_root: Path) -> Path:
    """Enable shared-format file logging under the local WPS runtime root."""
    global _WPS_FILE_HANDLER, _WPS_OPERATION_HANDLER, _PIPELINE_LEVEL_BEFORE_WPS
    log_dir = Path(app_root) / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    configure_logging(str(log_dir), to_file=False)
    logger = get_logger()
    _close_wps_handlers(logger)

    # Only WPS startup attaches this filter: Web logging stays unchanged.
    for handler in logger.handlers:
        if isinstance(handler, logging.StreamHandler) and not isinstance(handler, logging.FileHandler):
            if not any(isinstance(existing, _WpsConsoleFilter) for existing in handler.filters):
                handler.addFilter(_WpsConsoleFilter())

    runtime = _SharingSafeRotatingFileHandler(
        log_dir / "runtime.log",
        maxBytes=WPS_LOG_MAX_BYTES,
        backupCount=WPS_LOG_BACKUP_COUNT,
        encoding="utf-8",
    )
    runtime.setLevel(logging.DEBUG)
    runtime.setFormatter(OneClickFormatFormatter())
    runtime.addFilter(_RuntimeFilter())
    logger.addHandler(runtime)
    _WPS_FILE_HANDLER = runtime

    operations = _SharingSafeRotatingFileHandler(
        log_dir / "operations.log",
        maxBytes=WPS_LOG_MAX_BYTES,
        backupCount=WPS_LOG_BACKUP_COUNT,
        encoding="utf-8",
    )
    operations.setLevel(logging.DEBUG)
    operations.setFormatter(_OperationsFormatter())
    operations.addFilter(_OperationFilter())
    logger.addHandler(operations)
    # The canonical shared document pipeline uses a distinct Python logger.
    # Its stage timings are captured for WPS document operations only.
    _PIPELINE_LOGGER.addHandler(operations)
    _PIPELINE_LEVEL_BEFORE_WPS = _PIPELINE_LOGGER.level
    _PIPELINE_LOGGER.setLevel(logging.INFO)
    _WPS_OPERATION_HANDLER = operations
    return log_dir


def _safe_value(value: Any) -> str:
    text = str(value)
    return text.replace("\r", " ").replace("\n", " ")[:240]


def sanitize_wps_log_fields(fields: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    if not fields:
        return {}
    result = {}
    for key, value in fields.items():
        if (
            key not in SAFE_WPS_LOG_FIELDS
            or not (isinstance(value, (str, int, float, bool)) or value is None)
        ):
            continue
        if key == "heading_level" and (type(value) is not int or not 0 <= value <= 4):
            continue
        if key == "path" and (
            not isinstance(value, str)
            or not value.startswith("/v1/")
            or "\\" in value
            or ":" in value
        ):
            continue
        result[str(key)] = value
    return result


def _fields_text(fields: Optional[Dict[str, Any]]) -> str:
    safe_fields = sanitize_wps_log_fields(fields)
    if not safe_fields:
        return ""
    parts = [
        f"{key}={_safe_value(value)}" for key, value in sorted(safe_fields.items())
    ]
    return " | " + " ".join(parts)


def log_event(
    level: str,
    component: str,
    event: str,
    message: str,
    fields: Optional[Dict[str, Any]] = None,
) -> None:
    """Write one WPS event through the shared ``docx_tool`` logger."""
    numeric = {
        "DEBUG": 10,
        "INFO": 20,
        "WARNING": 30,
        "WARN": 30,
        "ERROR": 40,
        "CRITICAL": 50,
    }.get(str(level or "INFO").upper(), 20)
    safe_fields = sanitize_wps_log_fields(fields)
    LOGGER.log(
        numeric,
        "%s | [WPS][%s] %s%s",
        _safe_value(message or ""),
        _safe_value(component or "app"),
        _safe_value(event or "event"),
        _fields_text(safe_fields),
        extra={
            "wps_component": str(component or "app"),
            "wps_event": str(event or "event"),
            "wps_fields": safe_fields,
        },
    )


def describe_failure(error: BaseException) -> str:
    """Public WPS compatibility entrypoint for the shared evidence translator."""
    return failure_description(error)


def log_failure_diagnostics(
    component: str,
    event: str,
    error: BaseException,
    fields: Optional[Dict[str, Any]] = None,
) -> None:
    """Add a safe, correlated diagnostic event at the failing owner boundary."""
    extra: Dict[str, Any] = dict(fields or {})
    extra.update(failure_facts(error))
    log_event(
        "DEBUG", component, event,
        "失败现场补充诊断：记录实际状态、异常类型链及可确认的响应信息；未进行额外网络请求",
        extra,
    )
    mark_failure_diagnostic_logged(error)


def file_identity(path: Path) -> str:
    """Return a short non-reversible identifier for a local path."""
    return hashlib.sha256(str(Path(path).resolve()).encode("utf-8")).hexdigest()[:12]


@contextmanager
def document_log_context(
    source_path: Path,
    log_dir: Path,
    operation_id: str,
    request_id: str = "",
) -> Iterator[str]:
    """Route core logs for one WPS operation to a filename-safe log."""
    log_path = make_document_log_path(
        "document",
        log_dir=str(log_dir),
        suffix=f"wps-{operation_id[:8]}",
    )
    Path(log_path).parent.mkdir(parents=True, exist_ok=True)
    token = set_context_log_path(log_path)
    operation_token = _ACTIVE_WPS_DOCUMENT_TASK.set({
        'operation_id_short': operation_id[:12], 'request_id': request_id,
    })
    try:
        log_event(
            "INFO",
            "format",
            "document.log.start",
            "WPS 文档任务日志已建立",
            {
                "operation_id_short": operation_id[:12],
                "request_id": request_id,
                "file_id": file_identity(source_path),
                "log_file": Path(log_path).name,
            },
        )
        yield log_path
    finally:
        _ACTIVE_WPS_DOCUMENT_TASK.reset(operation_token)
        reset_context_log_path(token)
