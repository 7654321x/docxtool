"""静态页面路由处理辅助。

本模块只负责把已经定位到的前端资源或渲染好的页面内容写入 HTTP handler，不读取
数据库、不处理任务队列，也不触碰 DOCX 识别和渲染链路。
"""

from __future__ import annotations

from collections.abc import Callable
import logging
from pathlib import Path
import queue
import re
import threading
from stat import S_ISREG

from docxtool.document.diagnostics import log_event
from docxtool.paths import resource_path


_LOGGER = logging.getLogger(__name__)
_DEV_RELOAD_SUFFIXES = frozenset({".html", ".css", ".js", ".json"})
_DEV_RELOAD_CACHE_CONTROL = "no-store, no-cache, must-revalidate"
_DEV_RELOAD_POLL_SECONDS = 0.2
_DEV_RELOAD_DEBOUNCE_SECONDS = 0.15
_DEV_RELOAD_SERVICE_ATTR = "_docxtool_frontend_dev_reload"
_DEV_RELOAD_SCRIPT = (
    b"<script>(function(){const es=new EventSource('/__dev/reload');"
    b"es.onmessage=e=>{if(e.data==='reload')location.reload();};})();</script>"
)


class FrontendDevReloadService:
    """在开发模式下监视前端文件并向 SSE 客户端广播刷新事件。"""

    def __init__(
        self,
        pages_root: str | Path,
        *,
        poll_seconds: float = _DEV_RELOAD_POLL_SECONDS,
        debounce_seconds: float = _DEV_RELOAD_DEBOUNCE_SECONDS,
    ) -> None:
        self.pages_root = Path(pages_root)
        self.poll_seconds = max(0.1, float(poll_seconds))
        self.debounce_seconds = max(0.1, min(0.3, float(debounce_seconds)))
        self._stop_event = threading.Event()
        self._clients: set[queue.Queue[str | None]] = set()
        self._clients_lock = threading.Lock()
        self._lifecycle_lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._scan_unavailable = False
        self._initial_snapshot: dict[str, tuple[int, int]] | None = None

    @property
    def running(self) -> bool:
        """返回 watcher 是否正在运行。"""
        thread = self._thread
        return bool(thread and thread.is_alive())

    def start(self) -> None:
        """启动唯一 watcher；重复调用不会创建第二个线程。"""
        with self._lifecycle_lock:
            if self.running:
                return
            self._stop_event.clear()
            self._scan_unavailable = False
            self._initial_snapshot = self._scan()
            self._thread = threading.Thread(
                target=self._watch,
                name="docxtool-frontend-dev-reload",
                daemon=True,
            )
            self._thread.start()

    def stop(self) -> None:
        """停止 watcher 并唤醒仍在等待的 SSE 客户端。"""
        with self._lifecycle_lock:
            self._stop_event.set()
            thread = self._thread
        with self._clients_lock:
            clients = tuple(self._clients)
        for client in clients:
            self._offer(client, None)
        if thread and thread is not threading.current_thread():
            thread.join(timeout=1.0)
        with self._lifecycle_lock:
            if self._thread is thread:
                self._thread = None

    def subscribe(self) -> queue.Queue[str | None]:
        """注册一个 SSE 客户端并返回其事件队列。"""
        client: queue.Queue[str | None] = queue.Queue(maxsize=1)
        with self._clients_lock:
            self._clients.add(client)
        return client

    def unsubscribe(self, client: queue.Queue[str | None]) -> None:
        """移除一个断开的 SSE 客户端。"""
        with self._clients_lock:
            self._clients.discard(client)

    def serve(self, handler) -> None:
        """把当前 HTTP 请求保持为 SSE 流，直到断开或服务停止。"""
        client = self.subscribe()
        handler.close_connection = False
        handler.send_response(200)
        handler.send_header("Content-Type", "text/event-stream; charset=utf-8")
        handler.send_header("Cache-Control", "no-store, no-cache, must-revalidate")
        handler.send_header("Connection", "keep-alive")
        handler.send_header("X-Accel-Buffering", "no")
        handler._set_cors_headers()
        handler._set_security_headers()
        handler.end_headers()
        try:
            handler.wfile.write(b": connected\n\n")
            handler.wfile.flush()
            while not self._stop_event.is_set():
                try:
                    event = client.get(timeout=15.0)
                except queue.Empty:
                    handler.wfile.write(b": keep-alive\n\n")
                    handler.wfile.flush()
                    continue
                if event is None:
                    break
                handler.wfile.write(f"data: {event}\n\n".encode("utf-8"))
                handler.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        finally:
            self.unsubscribe(client)

    def _watch(self) -> None:
        try:
            previous = self._initial_snapshot
            self._initial_snapshot = None
            while not self._stop_event.wait(self.poll_seconds):
                current = self._scan()
                if current is None:
                    continue
                if previous is None:
                    previous = current
                    continue
                if current == previous:
                    continue
                while not self._stop_event.wait(self.debounce_seconds):
                    settled = self._scan()
                    if settled is None:
                        break
                    if settled == current:
                        if settled != previous:
                            previous = settled
                            self._broadcast("reload")
                        break
                    current = settled
        except Exception as exc:
            log_event(
                _LOGGER,
                logging.WARNING,
                "frontend.live_reload.watcher.failed",
                "前端热更新监视器异常停止",
                module="web",
                component="frontend",
                error=exc,
            )

    def _scan(self) -> dict[str, tuple[int, int]] | None:
        try:
            snapshot = self._snapshot()
        except OSError as exc:
            log_event(
                _LOGGER,
                logging.DEBUG if self._scan_unavailable else logging.WARNING,
                "frontend.live_reload.snapshot.unavailable",
                "前端目录暂时无法完整读取，保留上次快照并继续监视",
                module="web",
                component="frontend",
                fields={"stage": "scan"},
                error=exc,
            )
            self._scan_unavailable = True
            return None
        self._scan_unavailable = False
        return snapshot

    def _snapshot(self) -> dict[str, tuple[int, int]]:
        snapshot: dict[str, tuple[int, int]] = {}
        for path in self.pages_root.rglob("*"):
            if path.suffix.lower() not in _DEV_RELOAD_SUFFIXES:
                continue
            try:
                stat = path.stat()
            except FileNotFoundError:
                # A normal atomic replace or deletion may race the directory walk.
                continue
            if S_ISREG(stat.st_mode):
                snapshot[str(path)] = (stat.st_mtime_ns, stat.st_size)
        return snapshot

    def _broadcast(self, event: str) -> None:
        with self._clients_lock:
            clients = tuple(self._clients)
        for client in clients:
            self._offer(client, event)

    @staticmethod
    def _offer(client: queue.Queue[str | None], event: str | None) -> None:
        try:
            client.put_nowait(event)
        except queue.Full:
            pass


def start_frontend_dev_reload(server, *, pages_root: str | Path | None = None) -> FrontendDevReloadService:
    """在 HTTP server 上启动唯一前端开发 watcher。"""
    service = getattr(server, _DEV_RELOAD_SERVICE_ATTR, None)
    if service is None:
        root = pages_root if pages_root is not None else resource_path("frontend", "pages")
        service = FrontendDevReloadService(root)
        setattr(server, _DEV_RELOAD_SERVICE_ATTR, service)
    service.start()
    return service


def stop_frontend_dev_reload(server) -> None:
    """停止 HTTP server 上的前端开发 watcher。"""
    service = getattr(server, _DEV_RELOAD_SERVICE_ATTR, None)
    if service is not None:
        service.stop()
        setattr(server, _DEV_RELOAD_SERVICE_ATTR, None)


def handle_frontend_resource(
    handler,
    *,
    relative_path: str,
    load_resource_bytes: Callable[..., object],
    send_bytes: Callable[..., None],
    send_body: bool = True,
    dev_mode: bool = False,
) -> None:
    """传入 handler 与资源读取回调，发送前端公开资源；非法路径或缺失时返回 404。

    HEAD 请求传 send_body=False：响应头与 GET 一致，不发送正文。
    """
    loaded = load_resource_bytes(relative_path)
    if loaded is None:
        handler.send_error(404)
        return
    resource, data = loaded
    body = _inject_dev_reload_script(data) if dev_mode and resource.content_type == "text/html" else data
    send_bytes(
        handler,
        body=body if send_body else b"",
        mime=resource.content_type,
        cors_headers=handler._set_cors_headers,
        security_headers=handler._set_security_headers,
        extra_headers=[
            (
                "Cache-Control",
                _cache_control_for_path(
                    relative_path,
                    request_path=getattr(handler, "path", ""),
                    dev_mode=dev_mode,
                ),
            )
        ],
        content_length=len(body),
    )


def _cache_control_for_path(
    path: str,
    *,
    request_path: str = "",
    dev_mode: bool = False,
) -> str:
    p = str(path or "").lower().replace("\\", "/")
    if dev_mode and Path(p).suffix in _DEV_RELOAD_SUFFIXES:
        return _DEV_RELOAD_CACHE_CONTROL
    if p.endswith(".html") or p.startswith("data/") or p.endswith(".json"):
        return "no-cache"
    if p.startswith("assets/") and Path(p).suffix in {".css", ".js"}:
        request_target = str(request_path or "").lower()
        if re.search(r"(?:[?&])v=[0-9a-f]{16}(?:[&#]|$)", request_target):
            return "public, max-age=31536000, immutable"
        return "public, max-age=300, must-revalidate"
    if p.startswith("assets/"):
        return "public, max-age=300, must-revalidate"
    return "no-cache"


def handle_frontend_dev_reload(handler, *, dev_mode: bool, pages_root: str | Path | None = None) -> None:
    """开发模式下提供 SSE；生产模式下对该路径保持不可访问。"""
    if not dev_mode:
        handler.send_error(404)
        return
    service = start_frontend_dev_reload(handler.server, pages_root=pages_root)
    service.serve(handler)


def _inject_dev_reload_script(data: bytes) -> bytes:
    """在 HTML 关闭 body 前插入最小开发刷新脚本。"""
    lowered = data.lower()
    for marker in (b"</body>", b"</html>"):
        position = lowered.find(marker)
        if position >= 0:
            return data[:position] + _DEV_RELOAD_SCRIPT + data[position:]
    return data + _DEV_RELOAD_SCRIPT


def handle_admin_login_page(handler, *, render_login_html: Callable[[], str]) -> None:
    """传入 HTTP handler 和登录页渲染回调，发送管理员登录 HTML。"""
    handler._text(render_login_html(), "text/html")
