from __future__ import annotations

import logging

from docxtool.document.diagnostics import logging as diagnostics_logging
from docxtool.web.server_runtime import (
    DocxToolThreadingHTTPServer,
    print_cli_help,
    run_http_service,
)


def test_print_cli_help_writes_existing_usage_lines() -> None:
    """启动帮助输出应保持旧入口提示内容不变。"""
    lines: list[str] = []

    print_cli_help(printer=lines.append)

    assert lines == [
        "Usage: python server.py",
        "   or: python -m docxtool",
        "Configure ADMIN_TOKEN and PROXY_SECRET before starting the service.",
    ]


def test_run_http_service_help_returns_before_startup() -> None:
    """传入 --help 时只打印帮助，不执行密钥、建库或启动服务回调。"""
    calls: list[str] = []

    run_http_service(
        argv=["server.py", "--help"],
        server_class=object,
        handler_class=object,
        bind_address=lambda: ("127.0.0.1", 9527),
        startup_urls=lambda: {},
        public_urls=lambda: {},
        validate_secrets=lambda: calls.append("validate"),
        startup_cleanup=lambda: calls.append("cleanup"),
        init_database=lambda: calls.append("sql"),
        recover_inflight_tasks=lambda: calls.append("recover"),
        ensure_workers_started=lambda: calls.append("workers"),
        max_workers=4,
        max_queue=8,
        max_size=10 * 1024 * 1024,
        rate_window=2,
        production_mode=False,
        printer=calls.append,
    )

    assert calls == [
        "Usage: python server.py",
        "   or: python -m docxtool",
        "Configure ADMIN_TOKEN and PROXY_SECRET before starting the service.",
    ]


def test_run_http_service_starts_in_existing_order_and_closes_on_interrupt() -> None:
    """传入启动依赖后，应按旧顺序初始化、启动服务，并在中断时关闭服务。"""
    calls: list[str] = []

    class FakeSocket:
        def setsockopt(self, *_args) -> None:
            calls.append("setsockopt")

    class FakeServer:
        socket = FakeSocket()

        def __init__(self, address, handler) -> None:
            calls.append(f"server:{address[0]}:{address[1]}:{handler.__name__}")

        def serve_forever(self) -> None:
            calls.append("serve_forever")
            raise KeyboardInterrupt

        def server_close(self) -> None:
            calls.append("server_close")

    class FakeHandler:
        """测试用 handler 类型，只提供稳定类名供断言使用。"""

    run_http_service(
        argv=["server.py"],
        server_class=FakeServer,
        handler_class=FakeHandler,
        bind_address=lambda: ("127.0.0.1", 9527),
        startup_urls=lambda: {
            "tool": "http://127.0.0.1:9527",
            "admin_login": "http://127.0.0.1:9527/admin/login",
            "monitor": "http://127.0.0.1:9527/monitor",
            "health": "http://127.0.0.1:9527/health",
            "ready": "http://127.0.0.1:9527/ready",
        },
        public_urls=lambda: {
            "frontend": "https://docx.toolpp.cn",
            "admin_login": "https://docx.toolpp.cn/admin/login",
        },
        validate_secrets=lambda: calls.append("validate"),
        startup_cleanup=lambda: calls.append("cleanup"),
        init_database=lambda: calls.append("sql"),
        recover_inflight_tasks=lambda: calls.append("recover"),
        ensure_workers_started=lambda: calls.append("workers"),
        max_workers=4,
        max_queue=8,
        max_size=10 * 1024 * 1024,
        rate_window=2,
        production_mode=True,
        printer=lambda line: calls.append(f"print:{line}"),
    )

    assert calls[:7] == [
        "validate",
        "cleanup",
        "sql",
        "recover",
        "workers",
        "server:127.0.0.1:9527:FakeHandler",
        "setsockopt",
    ]
    assert "serve_forever" in calls
    assert "server_close" in calls
    printed = [call[len("print:"):] for call in calls if call.startswith("print:")]
    assert printed == [
        "访问地址:",
        "前端网站:       https://docx.toolpp.cn",
        "管理后台:       https://docx.toolpp.cn/admin/login",
        "本地前端:       http://127.0.0.1:9527",
        "本地管理后台:   http://127.0.0.1:9527/admin/login",
        "Ctrl+C 停止",
        "\n已停止",
    ]


def test_run_http_service_starts_and_stops_dev_reload_service() -> None:
    """开发服务退出时应释放 live reload watcher。"""
    calls: list[str] = []

    class FakeSocket:
        def setsockopt(self, *_args) -> None:
            return None

    class FakeServer:
        socket = FakeSocket()

        def __init__(self, _address, _handler) -> None:
            return None

        def serve_forever(self) -> None:
            raise KeyboardInterrupt

        def server_close(self) -> None:
            calls.append("server_close")

    run_http_service(
        argv=["server.py"],
        server_class=FakeServer,
        handler_class=object,
        bind_address=lambda: ("127.0.0.1", 9527),
        startup_urls=lambda: {"tool": "http://127.0.0.1:9527", "admin_login": ""},
        public_urls=lambda: {"frontend": "https://example.test", "admin_login": ""},
        validate_secrets=lambda: None,
        startup_cleanup=lambda: None,
        init_database=lambda: None,
        recover_inflight_tasks=lambda: None,
        ensure_workers_started=lambda: None,
        max_workers=1,
        max_queue=1,
        max_size=1,
        rate_window=1,
        production_mode=False,
        dev_mode=True,
        start_dev_reload=lambda _server: calls.append("reload_start"),
        stop_dev_reload=lambda _server: calls.append("reload_stop"),
        printer=lambda _line: None,
    )

    assert calls == ["reload_start", "reload_stop", "server_close"]


def test_dev_reload_start_failure_is_logged_and_web_service_continues(caplog) -> None:
    class FakeSocket:
        def setsockopt(self, *_args) -> None:
            return None

    class FakeServer:
        socket = FakeSocket()

        def __init__(self, _address, _handler) -> None:
            return None

        def serve_forever(self) -> None:
            raise KeyboardInterrupt

        def server_close(self) -> None:
            return None

    messages = []

    def fail_reload(_server):
        raise RuntimeError("private watcher path")

    with caplog.at_level(logging.DEBUG, logger="docx_tool.web.server_runtime"):
        run_http_service(
            argv=["server.py"],
            server_class=FakeServer,
            handler_class=object,
            bind_address=lambda: ("127.0.0.1", 9527),
            startup_urls=lambda: {"tool": "http://127.0.0.1:9527", "admin_login": ""},
            public_urls=lambda: {"frontend": "https://example.test", "admin_login": ""},
            validate_secrets=lambda: None,
            startup_cleanup=lambda: None,
            init_database=lambda: None,
            recover_inflight_tasks=lambda: None,
            ensure_workers_started=lambda: None,
            max_workers=1,
            max_queue=1,
            max_size=1,
            rate_window=1,
            production_mode=False,
            dev_mode=True,
            start_dev_reload=fail_reload,
            stop_dev_reload=lambda _server: None,
            printer=messages.append,
        )

    failure = next(record for record in caplog.records if getattr(record, "event", "") == "web.dev_reload.start.failed")
    assert failure.error_type == "RuntimeError"
    assert "private watcher path" not in caplog.text
    assert "前端开发刷新 watcher 启动失败，Web 服务继续运行" in messages


def test_http_server_handle_error_logs_redacted_failure_without_traceback(caplog):
    error = RuntimeError("private request body and local path")

    with caplog.at_level(logging.DEBUG, logger=diagnostics_logging.LOGGER_NAME):
        try:
            raise error
        except RuntimeError:
            DocxToolThreadingHTTPServer.handle_error(None, None, None)

    failure = next(
        record for record in caplog.records
        if getattr(record, "event", "") == "web.http.request.failed"
    )
    assert failure.stage == "request_thread"
    assert failure.exception_chain == "RuntimeError"
    assert "private request body and local path" not in caplog.text
    assert "Traceback" not in caplog.text


def test_http_server_handle_error_does_not_duplicate_dispatch_diagnostic(caplog):
    logger = logging.getLogger("docx_tool.web.http")
    error = RuntimeError("private route error")

    with caplog.at_level(logging.DEBUG, logger=diagnostics_logging.LOGGER_NAME):
        diagnostics_logging.log_event(
            logger,
            logging.ERROR,
            "web.http.request.failed",
            "HTTP 请求处理发生未预期异常，当前请求未能完成",
            module="web",
            component="http",
            fields={"stage": "request_dispatch"},
            error=error,
        )
        try:
            raise error
        except RuntimeError:
            DocxToolThreadingHTTPServer.handle_error(None, None, None)

    assert sum(
        getattr(record, "event", "") == "web.http.request.failed"
        for record in caplog.records
    ) == 1
    assert "private route error" not in caplog.text


def test_http_server_handle_error_ignores_expected_client_disconnect(caplog):
    error = BrokenPipeError("private client detail")

    with caplog.at_level(logging.DEBUG, logger=diagnostics_logging.LOGGER_NAME):
        try:
            raise error
        except BrokenPipeError:
            DocxToolThreadingHTTPServer.handle_error(None, None, None)

    assert not any(
        getattr(record, "event", "") == "web.http.request.failed"
        for record in caplog.records
    )
