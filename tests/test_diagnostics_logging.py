from __future__ import annotations

import logging

from docxtool.document.diagnostics import logging as diagnostics_logging


def test_file_log_failure_does_not_print_private_exception_or_record(tmp_path, monkeypatch, capsys):
    def fail(*args, **kwargs):
        raise PermissionError("private-log-path.docx")

    record = logging.LogRecord("docx_tool", logging.INFO, __file__, 1,
                               "private-record=%s", ("private-body",), None)
    context = diagnostics_logging._ContextFileHandler()
    monkeypatch.setattr(diagnostics_logging._os, "makedirs", fail)
    token = diagnostics_logging._CONTEXT_LOG_PATH.set(str(tmp_path / "document.log"))
    try:
        context.emit(record)
    finally:
        diagnostics_logging._CONTEXT_LOG_PATH.reset(token)
        context.close()

    rotating = diagnostics_logging.SharingSafeRotatingFileHandler(
        tmp_path / "rotating.log", encoding="utf-8"
    )
    try:
        monkeypatch.setattr(rotating, "shouldRollover", fail)
        rotating.emit(record)
    finally:
        rotating.close()

    stderr = capsys.readouterr().err
    assert "文档日志写入失败" in stderr
    assert "轮转日志写入失败" in stderr
    assert "PermissionError" in stderr
    assert "private-" not in stderr
    assert "Traceback" not in stderr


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

    rendered = diagnostics_logging.OneClickFormatFormatter().format(record)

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
    rendered = diagnostics_logging.OneClickFormatFormatter().format(record)

    assert "【网页服务】任务完成 | [WEB][task] task.complete" in rendered
    assert rendered.index("任务完成") < rendered.index("task.complete")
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
    rendered = diagnostics_logging.OneClickFormatFormatter().format(record)

    assert "【排版渲染】二级标题行内正文样式诊断 | [ENGINE][paragraph_renderer] render.heading2.inline_body.result" in rendered
    assert rendered.index("二级标题行内正文样式诊断") < rendered.index("render.heading2.inline_body.result")
    assert "paragraph_index=9" in rendered
    assert "run_count_before=1" in rendered
    assert "run_count_after=2" in rendered
    assert "split_applied=True" in rendered
    assert "run_style_signature=" in rendered


def test_error_shows_chinese_cause_without_promoting_machine_code(caplog) -> None:
    logger = logging.getLogger("docx_tool.engine")
    with caplog.at_level(logging.ERROR, logger=diagnostics_logging.LOGGER_NAME):
        diagnostics_logging.log_event(
            logger,
            logging.ERROR,
            "render.failed",
            "段落排版失败",
            module="engine",
            component="paragraph_renderer",
            fields={
                "error_code": "RENDER_STYLE_FAILED",
                "paragraph_index": 7,
                "request_id": "req-demo",
            },
        )
    record = next(record for record in caplog.records if record.event == "render.failed")
    rendered = diagnostics_logging.OneClickFormatFormatter().format(record)
    assert "【错误】【排版渲染】段落排版失败 | [ENGINE][paragraph_renderer] render.failed" in rendered
    assert "（错误码：" not in rendered
    assert rendered.index("段落排版失败") < rendered.index("[ENGINE][paragraph_renderer] render.failed")
    assert "error_code=RENDER_STYLE_FAILED" in rendered
    assert "paragraph_index=7" in rendered
    assert "request_id=req-demo" in rendered


def test_error_events_emit_redacted_cause_chain_without_traceback(caplog) -> None:
    logger = logging.getLogger("docx_tool.engine")
    try:
        raise FileNotFoundError("C:/SECRET/PRIVATE.docx")
    except FileNotFoundError as error:
        with caplog.at_level(logging.DEBUG, logger=diagnostics_logging.LOGGER_NAME):
            diagnostics_logging.log_event(
                logger,
                logging.ERROR,
                "render.failed",
                "文档渲染失败",
                module="engine",
                component="render",
                fields={"stage": "render"},
                error=error,
                exc_info=True,
            )

    diagnostic = next(
        record for record in caplog.records if record.event == "render.failed.diagnostic"
    )
    failure = next(record for record in caplog.records if record.event == "render.failed")
    assert diagnostic.exception_chain == "FileNotFoundError"
    assert failure.error_type == "FileNotFoundError"
    assert failure.exc_info is False
    rendered = "\n".join(
        diagnostics_logging.OneClickFormatFormatter().format(record)
        for record in (diagnostic, failure)
    )
    assert "当前步骤尝试访问的文件不存在" in rendered
    assert "FileNotFoundError" in rendered
    assert "PRIVATE.docx" not in rendered
    assert "C:/SECRET" not in rendered
    assert "Traceback" not in rendered


def test_formatter_never_renders_exception_or_stack_traceback() -> None:
    logger = logging.getLogger("docx_tool.engine")
    try:
        raise RuntimeError("C:/SECRET/PRIVATE.docx")
    except RuntimeError as error:
        record = logger.makeRecord(
            logger.name,
            logging.ERROR,
            __file__,
            1,
            "render.failed",
            (),
            (type(error), error, error.__traceback__),
        )
    record.stack_info = "C:/SECRET/PRIVATE.docx"

    rendered = diagnostics_logging.OneClickFormatFormatter().format(record)

    assert "Traceback" not in rendered
    assert "PRIVATE.docx" not in rendered
    assert "C:/SECRET" not in rendered


def test_legacy_debug_keeps_chinese_step_and_original_machine_fields() -> None:
    record = logging.getLogger("docx_tool.core").makeRecord(
        "docx_tool.core",
        logging.DEBUG,
        __file__,
        1,
        "[打分] chars=17 text_sha256=2732eaedb123 | opening_speech_title:100 → title",
        (),
        None,
    )
    rendered = diagnostics_logging.OneClickFormatFormatter().format(record)
    assert "【核心处理】[打分] chars=17" in rendered
    assert "[CORE]" in rendered
    assert "opening_speech_title:100 → title" in rendered


def test_web_log_filename_uses_one_click_product_name(tmp_path, monkeypatch) -> None:
    diagnostics_logging.close_file_log()
    monkeypatch.setattr(diagnostics_logging, "_LOG_DIR", str(tmp_path))
    monkeypatch.setattr(diagnostics_logging, "LOG_TO_FILE", True)
    monkeypatch.setattr(diagnostics_logging, "_FILE_HANDLER", None)
    monkeypatch.setattr(diagnostics_logging, "_CURRENT_LOG_PATH", None)
    try:
        diagnostics_logging.get_logger()
        assert diagnostics_logging._CURRENT_LOG_PATH == str(tmp_path / "一键排版工具.log")
    finally:
        diagnostics_logging.close_file_log()
