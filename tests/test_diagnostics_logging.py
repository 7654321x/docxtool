from __future__ import annotations

import logging

from docxtool.document.diagnostics import logging as diagnostics_logging


def test_disabling_file_logging_closes_the_active_handler(tmp_path, monkeypatch) -> None:
    """关闭进程级文件日志时，必须同时释放 Windows 文件句柄。"""
    root_logger = logging.getLogger(diagnostics_logging.LOGGER_NAME)
    handler = logging.FileHandler(tmp_path / "process.log", encoding="utf-8")
    root_logger.addHandler(handler)
    monkeypatch.setattr(diagnostics_logging, "_FILE_HANDLER", handler)
    monkeypatch.setattr(diagnostics_logging, "_CURRENT_LOG_PATH", handler.baseFilename)
    monkeypatch.setattr(diagnostics_logging, "LOG_TO_FILE", True)
    monkeypatch.setattr(diagnostics_logging, "_LOG_DIR", str(tmp_path))

    try:
        diagnostics_logging.configure_logging(str(tmp_path), to_file=False)

        assert diagnostics_logging._FILE_HANDLER is None
        assert diagnostics_logging._CURRENT_LOG_PATH is None
        assert handler not in root_logger.handlers
        assert handler.stream is None
    finally:
        if handler in root_logger.handlers:
            root_logger.removeHandler(handler)
        handler.close()


def test_wps_child_logger_renders_the_wps_module() -> None:
    record = logging.getLogger("docx_tool.wps").makeRecord(
        "docx_tool.wps",
        logging.INFO,
        __file__,
        1,
        "wps.lifecycle.start",
        (),
        None,
    )

    rendered = diagnostics_logging.DocxToolFormatter().format(record)

    assert "[WPS] wps.lifecycle.start" in rendered
    assert "[CORE]" not in rendered


def test_structured_fields_are_rendered_and_unknown_fields_are_dropped(caplog) -> None:
    logger = logging.getLogger("docx_tool.web")
    with caplog.at_level(logging.INFO, logger=diagnostics_logging.LOGGER_NAME):
        diagnostics_logging.log_event(
            logger,
            logging.INFO,
            "task.complete",
            "任务完成",
            module="web",
            component="task",
            fields={
                "task_id": "task-1",
                "document_id": "document-1",
                "duration_ms": 12,
                "request_id": "request-1",
                "token": "must-not-be-logged",
            },
        )

    record = next(record for record in caplog.records if record.event == "task.complete")
    rendered = diagnostics_logging.DocxToolFormatter().format(record)

    assert "[WEB][task] task.complete | 任务完成" in rendered
    assert "document_id=document-1" in rendered
    assert "duration_ms=12" in rendered
    assert "request_id=request-1" in rendered
    assert "task_id=task-1" in rendered
    assert "must-not-be-logged" not in rendered
    assert not hasattr(record, "token")


def test_heading_inline_diagnostic_fields_are_rendered_without_text(caplog) -> None:
    logger = logging.getLogger("docx_tool.engine")
    with caplog.at_level(logging.DEBUG, logger=diagnostics_logging.LOGGER_NAME):
        diagnostics_logging.log_event(
            logger,
            logging.DEBUG,
            "render.heading2.inline_body.result",
            "二级标题行内正文样式诊断",
            module="engine",
            component="paragraph_renderer",
            fields={
                "paragraph_index": 9,
                "source_inline_body_start": 11,
                "rendered_inline_body_start": 11,
                "run_count_before": 1,
                "run_count_after": 2,
                "run_style_signature": "11:楷体:::eastAsia:16:True;20:仿宋_GB2312:::eastAsia:16:False",
                "split_applied": True,
            },
        )

    record = next(
        record
        for record in caplog.records
        if record.event == "render.heading2.inline_body.result"
    )
    rendered = diagnostics_logging.DocxToolFormatter().format(record)

    assert "[ENGINE][paragraph_renderer] render.heading2.inline_body.result" in rendered
    assert "paragraph_index=9" in rendered
    assert "run_count_before=1" in rendered
    assert "run_count_after=2" in rendered
    assert "split_applied=True" in rendered
    assert "run_style_signature=" in rendered
