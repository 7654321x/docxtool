"""WPS six-layer logging routes real execution records without losing diagnostics."""
from __future__ import annotations

import io
import logging
from pathlib import Path

import pytest

from apps.wps.control import logging_adapter as adapter
from docxtool.application.document_pipeline import DocumentPipeline


@pytest.fixture
def log_home(tmp_path):
    previous_pipeline_level = adapter._PIPELINE_LOGGER.level
    adapter.configure_wps_logging(tmp_path)
    try:
        yield tmp_path / "logs"
    finally:
        adapter._close_wps_handlers(adapter.LOGGER)
        adapter._PIPELINE_LOGGER.setLevel(previous_pipeline_level)
        for handler in adapter.LOGGER.handlers:
            for item in list(handler.filters):
                if isinstance(item, adapter._WpsConsoleFilter):
                    handler.removeFilter(item)


def test_six_pipeline_stages_share_one_rotating_operations_file(log_home):
    assert adapter._WPS_OPERATION_HANDLER.maxBytes == adapter.WPS_LOG_MAX_BYTES
    assert adapter._WPS_OPERATION_HANDLER.backupCount == adapter.WPS_LOG_BACKUP_COUNT
    source = log_home / "private.docx"
    source.write_bytes(b"example")
    adapter.log_event("INFO", "host", "taskpane.layout.snapshot", "宿主布局细节")
    with adapter.document_log_context(source, log_home, "oper123456789", "req-abc") as logfile:
        assert adapter._ACTIVE_WPS_DOCUMENT_TASK.get() == {
            'operation_id_short': 'oper12345678', 'request_id': 'req-abc',
        }
        pipe = DocumentPipeline("official", "format")
        for stage in ("convert", "import", "recognize", "normalize", "render", "verify"):
            assert pipe.run_stage(stage, lambda: "ok") == "ok"
        adapter.log_event("INFO", "format", "engine.export.completed", "排版渲染已结束",
                          {"request_id": "req-abc", "operation_id_short": "oper123456"})
    assert adapter._ACTIVE_WPS_DOCUMENT_TASK.get() is None
    assert Path(logfile).is_file()  # Legacy per-operation diagnostic path remains valid.
    operations = (log_home / "operations.log").read_text(encoding="utf-8")
    runtime = (log_home / "runtime.log").read_text(encoding="utf-8")
    for index, title in adapter.PIPELINE_STAGES:
        assert f"[L{index} {title}]" in operations
    for stage in ("convert", "import", "recognize", "normalize", "render", "verify"):
        assert f"stage={stage} result=passed duration_ms=" in operations
    assert "排版渲染已结束" in operations
    assert "宿主布局细节" not in operations
    assert "宿主布局细节" in runtime
    assert runtime.index("宿主布局细节") < runtime.index("[WPS][host] taskpane.layout.snapshot")
    assert "document.pipeline.stage" not in runtime
    assert "operation_id_short=oper12345678 request_id=req-abc" in operations


def test_preview_marks_only_executed_stages(log_home):
    source = log_home / "source.docx"
    with adapter.document_log_context(source, log_home, "prev-123456", "req-prev"):
        pipe = DocumentPipeline("official", "recognize")
        for stage in ("convert", "import", "recognize"):
            pipe.run_stage(stage, lambda: None)
    content = (log_home / "operations.log").read_text(encoding="utf-8")
    assert "[L01 格式统一]" in content
    assert "[L02 导入与分段]" in content
    assert "[L03 语义识别]" in content
    assert "[L05 排版渲染]" not in content
    assert "[L06 输出校验]" not in content


def test_console_keeps_interface_milestones_and_errors_not_debug_or_layout(log_home):
    sink = io.StringIO()
    handler = logging.StreamHandler(sink)
    handler.addFilter(adapter._WpsConsoleFilter())
    adapter.LOGGER.addHandler(handler)
    try:
        adapter.log_event("INFO", "taskpane", "taskpane.layout.snapshot", "尺寸详细快照")
        adapter.log_event("DEBUG", "http", "access", "HTTP 预检")
        logging.getLogger("docx_tool.paper").info("paper.template.loaded")
        adapter.log_event("INFO", "taskpane", "taskpane.loaded", "窗格已加载")
        adapter.log_event("INFO", "format", "pipeline.completed", "排版完成")
        adapter.log_event("INFO", "host", "format.native.checkpoint", "清理统计",
                          {"checkpoint": "direct_format_cleanup", "eligible_count": 0, "skipped_count": 42})
        adapter.log_event("INFO", "host", "format.native.checkpoint", "其他详细步骤",
                          {"checkpoint": "preflight_step"})
        adapter.log_event("INFO", "host", "format.native.completed", "原位写入已核验",
                          {"change_count": 245, "save_called": False})
        adapter.log_event("INFO", "host", "format.native.cancelled", "原位排版已取消")
        adapter.log_event("ERROR", "host", "taskpane.width.failed", "窗格宽度设置失败",
                          {"error_code": "WPS_TASKPANE_WIDTH_FAILED"})
        adapter.LOGGER.error("非 WPS 核心错误仍需显示")
    finally:
        adapter.LOGGER.removeHandler(handler)
        handler.close()
    output = sink.getvalue()
    assert "尺寸详细快照" not in output
    assert "HTTP 预检" not in output
    assert "paper.template.loaded" not in output
    assert "paper.template.loaded" in (log_home / "runtime.log").read_text(encoding="utf-8")
    assert "窗格已加载" in output
    assert "排版完成" in output
    assert "清理统计" in output and "eligible_count=0" in output and "skipped_count=42" in output
    assert "其他详细步骤" not in output
    assert "原位写入已核验" in output and "change_count=245" in output and "原位排版已取消" in output
    assert "WPS_TASKPANE_WIDTH_FAILED" in output
    assert "窗格宽度设置失败 | [WPS][host] taskpane.width.failed" in output
    runtime_output = (log_home / "runtime.log").read_text(encoding="utf-8")
    assert "【错误】【WPS 宿主】窗格宽度设置失败 | [WPS][host] taskpane.width.failed" in runtime_output
    assert "（错误码：" not in runtime_output
    assert "非 WPS 核心错误仍需显示" in output


def test_outside_context_operation_errors_and_runtime_events_are_routed(log_home):
    adapter.log_event("ERROR", "preview", "recognition.pipeline.failed", "识别失败",
                      {"request_id": "req-fail", "error_code": "RECOGNITION_FAILED"})
    adapter.log_event("INFO", "host", "bridge.state.published", "桥接状态")
    ops = (log_home / "operations.log").read_text(encoding="utf-8")
    runtime = (log_home / "runtime.log").read_text(encoding="utf-8")
    assert "RECOGNITION_FAILED" in ops
    assert "【错误】【WPS 宿主】识别失败 | [WPS][preview] recognition.pipeline.failed" in ops
    assert "（错误码：" not in ops
    assert "[WPS][preview] recognition.pipeline.failed" in ops
    assert "[L03 语义识别]" in ops
    assert "桥接状态" not in ops
    assert "桥接状态" in runtime
    assert "RECOGNITION_FAILED" in runtime  # External errors remain discoverable.


def test_failure_diagnostic_keeps_observed_exception_chain_not_raw_text(log_home):
    class HttpResponseFailure(RuntimeError):
        status = 503

    try:
        raise HttpResponseFailure("private request details")
    except HttpResponseFailure as cause:
        error = RuntimeError("private document content")
        error.__cause__ = cause

    adapter.log_failure_diagnostics(
        "format", "recognition.relay.failed.diagnostic", error,
        {"request_id": "req-incident", "stage": "recognition_relay",
         "relay_configured": True},
    )
    output = (log_home / "runtime.log").read_text(encoding="utf-8")
    assert "exception_chain=RuntimeError>HttpResponseFailure" in output
    assert "http_status=503" in output
    assert "relay_configured=True" in output
    assert "stage=recognition_relay" in output
    assert "private request details" not in output
    assert "private document content" not in output
    assert "HTTP 503" in adapter.describe_failure(error)
    assert "网络未连接" not in adapter.describe_failure(error)


def test_native_diagnostic_keeps_safe_readback_fields_on_disk(log_home):
    from apps.wps.control.transport.protocol import safe_log_details

    adapter.log_event("ERROR", "host", "format.native.failed", "原位写入后读回不一致", safe_log_details({
        "request_id": "ribbon-test-evidence", "host_phase": "write", "property_group": "section", "property_name": "CharsLine",
        "property_origin": "native_section", "section_index": 0, "save_called": False,
        "expected_value": 28, "actual_value": 27, "rollback_snapshot_matches": True,
        "rollback_saved_matches": False, "document_name": "private-document.docx",
        "word_open_xml": "private-document-text",
    }))
    adapter.log_event("ERROR", "host", "format.native.binding_changed", "原位写入前快照不一致", safe_log_details({
        "request_id": "ribbon-test-evidence", "checkpoint": "before_write", "reason": "source_snapshot_changed",
        "expected_part": "settings", "observed_part": "settings", "offset_utf16": 172,
        "word_open_xml": "private-document-text",
    }))
    adapter.log_event("ERROR", "format", "native.prepare.host_snapshot_unbound", "Host binding failed", {
        "expected_count": 32, "observed_count": 34, "word_open_xml": "private-document-text",
    })
    output = (log_home / "runtime.log").read_text(encoding="utf-8")
    assert "expected_count=32" in output and "observed_count=34" in output
    for evidence in ("checkpoint=before_write", "reason=source_snapshot_changed",
                     "expected_part=settings", "observed_part=settings", "offset_utf16=172"):
        assert evidence in output
    for value in ("host_phase=write", "property_name=CharsLine", "expected_value=28",
                  "actual_value=27", "rollback_snapshot_matches=True", "rollback_saved_matches=False",
                  "request_id=ribbon-test-evidence", "property_origin=native_section", "section_index=0", "save_called=False"):
        assert value in output
    assert "private-document" not in output


def test_native_staged_batches_keep_numeric_level_and_omit_private_heading_text(log_home):
    from apps.wps.control.transport.protocol import safe_log_details

    details = {
        "request_id": "ribbon-stage-test", "checkpoint": "paragraph_batch_yielded", "stage": "headings",
        "heading_level": 2, "interval_ms": 80, "change_count": 3, "document_text": "private-title",
    }
    adapter.log_event("DEBUG", "host", "format.native.checkpoint", "标题批次已恢复", safe_log_details(details))
    output = (log_home / "runtime.log").read_text(encoding="utf-8")
    for field in ("stage=headings", "heading_level=2", "interval_ms=80", "change_count=3"):
        assert field in output
    assert "private-title" not in output
    for invalid in ("private-title", 5, -1, True, None):
        assert "heading_level" not in safe_log_details(dict(details, heading_level=invalid))


def test_document_batch_telemetry_keeps_coverage_without_source_text(log_home):
    from apps.wps.control.transport.protocol import safe_log_details

    fields = {
        "write_mode": "document_batch", "merged_write_count": 3, "merged_target_count": 21,
        "native_batch_proven_property_count": 8, "native_batch_range_count": 2,
        "native_batch_getter_count": 2, "native_readback_property_count": 17,
    }
    details = safe_log_details(dict(fields, paragraph_text="private-text", document_xml="private-xml"))
    adapter.log_event("DEBUG", "host", "format.native.checkpoint", "已核对批量写入范围", details)
    output = (log_home / "runtime.log").read_text(encoding="utf-8")
    for key, value in fields.items():
        assert f"{key}={value}" in output
    assert "private-text" not in output and "private-xml" not in output


def test_unstarted_monitor_adds_thread_state_diagnostic(log_home):
    from apps.wps.control.monitor import CommandMonitor, CommandMonitorError

    monitor = CommandMonitor(lambda path, body, request_id: {})
    with pytest.raises(CommandMonitorError) as exc:
        monitor.submit("/v1/recognize", {}, "req-observed")
    assert exc.value.code == "WPS_MONITOR_NOT_RUNNING"
    output = (log_home / "runtime.log").read_text(encoding="utf-8")
    assert "monitor.command.blocked.diagnostic" in output
    assert "monitor_running=False" in output
    assert "thread_alive=False" in output
    assert "fatal_error_present=False" in output
    assert "queue_depth_observed=0" in output
    assert "命令监控服务未启动" in output
    assert "（错误码：" not in output


def test_format_failure_adds_correlated_document_diagnostics(log_home, monkeypatch):
    from apps.wps.control import format_current_document as format_module

    source = log_home / "source.docx"
    source.write_bytes(b"example")
    target = log_home / "output.docx"

    def fail_recognition(*_args, **_kwargs):
        try:
            raise FileNotFoundError("private absolute path")
        except FileNotFoundError as cause:
            raise RuntimeError("private document content") from cause

    monkeypatch.setattr(format_module, "recognize_official_document", fail_recognition)
    with pytest.raises(RuntimeError, match="WPS_FORMAT_IMPORT_FAILED"):
        format_module.format_current_document(
            str(source), str(target), operation_id="failure-op-001",
            log_dir=log_home, request_id="req-actual-stage",
            format_config={"private": "must-not-log"},
        )

    # An active document context routes diagnostics to the per-task file,
    # not the process-wide runtime stream.
    document_logs = list(log_home.glob("*document_wps-failure-*.log"))
    assert len(document_logs) == 1
    content = document_logs[0].read_text(encoding="utf-8")
    assert "import.failed.diagnostic" in content
    assert "exception_chain=RuntimeError>FileNotFoundError" in content
    assert "config_provided=True" in content
    assert "source_file_present=True" in content
    assert "request_id=req-actual-stage" in content
    assert "当前步骤尝试访问的文件不存在" in content
    assert "private absolute path" not in content
    assert "private document content" not in content
    assert "must-not-log" not in content


def test_reconfigure_does_not_multiply_file_handlers(log_home):
    adapter.configure_wps_logging(log_home.parent)
    assert sum(getattr(h, "baseFilename", "").endswith("operations.log")
               for h in adapter.LOGGER.handlers) == 1
    assert sum(getattr(h, "baseFilename", "").endswith("runtime.log")
               for h in adapter.LOGGER.handlers) == 1
    assert sum(h is adapter._WPS_OPERATION_HANDLER
               for h in adapter._PIPELINE_LOGGER.handlers) == 1


def test_file_rollover_retains_recent_events(log_home, monkeypatch):
    # Rotation is verified in an isolated tmp directory, never with real logs.
    monkeypatch.setattr(adapter, "WPS_LOG_MAX_BYTES", 800)
    adapter.configure_wps_logging(log_home.parent)
    for i in range(24):
        adapter.log_event("INFO", "preview", "recognition.completed", "识别已完成",
                          {"request_id": f"req-{i:02d}", "operation_id_short": "test-operation"})
    handler = adapter._WPS_OPERATION_HANDLER
    handler.flush()
    assert (log_home / "operations.log.1").exists()
    assert "req-23" in (log_home / "operations.log").read_text(encoding="utf-8")
