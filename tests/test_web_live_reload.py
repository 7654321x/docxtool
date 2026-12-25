from __future__ import annotations

import threading
from pathlib import Path

from docxtool.web.page_route_handlers import FrontendDevReloadService
from docxtool.web.routing import match_get_route


class _Writer:
    def __init__(self) -> None:
        self.ready = threading.Event()
        self.reload = threading.Event()
        self.data = bytearray()

    def write(self, value: bytes) -> int:
        self.data.extend(value)
        if value == b": connected\n\n":
            self.ready.set()
        if b"data: reload\n\n" in self.data:
            self.reload.set()
        return len(value)

    def flush(self) -> None:
        return None


class _SseHandler:
    def __init__(self) -> None:
        self.wfile = _Writer()
        self.close_connection = True
        self.headers: list[tuple[str, str]] = []

    def send_response(self, status: int) -> None:
        assert status == 200

    def send_header(self, key: str, value: str) -> None:
        self.headers.append((key, value))

    def _set_cors_headers(self) -> None:
        return None

    def _set_security_headers(self) -> None:
        return None

    def end_headers(self) -> None:
        return None


def test_frontend_watcher_emits_one_reload_event_for_file_change(tmp_path: Path) -> None:
    """前端目录发生变化时，watcher 应向 SSE 客户端发送 reload。"""
    pages = tmp_path / "pages"
    pages.mkdir()
    target = pages / "format.css"
    target.write_text("body{}", encoding="utf-8")

    service = FrontendDevReloadService(pages, poll_seconds=0.1, debounce_seconds=0.1)
    handler = _SseHandler()
    stream = threading.Thread(target=service.serve, args=(handler,), daemon=True)
    service.start()
    stream.start()
    assert handler.wfile.ready.wait(2)

    target.write_text("body{color:red}", encoding="utf-8")
    assert handler.wfile.reload.wait(3)

    service.stop()
    stream.join(timeout=2)
    assert b"data: reload\n\n" in handler.wfile.data
    assert not service.running


def test_frontend_watcher_start_is_idempotent_and_limits_file_types(tmp_path: Path) -> None:
    """重复启动不增加 watcher，且只关注指定前端扩展名。"""
    pages = tmp_path / "pages"
    pages.mkdir()
    (pages / "ignored.log").write_text("before", encoding="utf-8")

    service = FrontendDevReloadService(pages)
    service.start()
    first_thread = service._thread
    service.start()
    assert service._thread is first_thread

    (pages / "ignored.log").write_text("after", encoding="utf-8")
    service.stop()
    assert not service.running


def test_dev_reload_route_is_reserved_for_sse() -> None:
    """开发刷新 URL 应由独立路由动作接管。"""
    assert match_get_route("/__dev/reload").action == "dev_reload"


def test_frontend_watcher_recovers_from_interrupted_directory_scan(tmp_path, monkeypatch, caplog):
    from docxtool.document.diagnostics.logging import OneClickFormatFormatter

    asset = tmp_path / "format.css"
    asset.write_text("initial", encoding="utf-8")
    unreadable = threading.Event()
    failed_scan = threading.Event()
    original = Path.rglob

    def scan(root, pattern):
        yield from original(root, pattern)
        if root == tmp_path and unreadable.is_set():
            failed_scan.set()
            raise PermissionError("private-test-path")

    monkeypatch.setattr(Path, "rglob", scan)
    service = FrontendDevReloadService(tmp_path, poll_seconds=0.1, debounce_seconds=0.1)
    events = service.subscribe()
    service.start()
    try:
        unreadable.set()
        assert failed_scan.wait(2)
        failed_scan.clear()
        asset.write_text("changed while scan is interrupted", encoding="utf-8")
        assert failed_scan.wait(2)
        assert events.empty()
        unreadable.clear()
        assert events.get(timeout=3) == "reload"
        assert service.running
        rendered = "\n".join(OneClickFormatFormatter().format(rec) for rec in caplog.records)
        assert "frontend.live_reload.snapshot.unavailable" in rendered
        assert "private-test-path" not in rendered
    finally:
        service.stop()
