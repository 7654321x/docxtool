from __future__ import annotations

from docxtool.web.frontend_pages import FrontendResource
from docxtool.web.page_route_handlers import (
    handle_admin_login_page,
    handle_frontend_resource,
)


class FakeHandler:
    """测试用 handler，记录页面响应或错误状态。"""

    def __init__(self) -> None:
        self.bytes_calls: list[dict] = []
        self.text_calls: list[tuple[str, str]] = []
        self.errors: list[int] = []
        self.path = ""

    def _text(self, body: str, mime: str) -> None:
        """传入正文和 MIME，记录文本响应并返回 None。"""
        self.text_calls.append((body, mime))

    def _set_cors_headers(self) -> None:
        """无需传入数据，模拟 CORS 响应头回调。"""

    def _set_security_headers(self) -> None:
        """无需传入数据，模拟安全响应头回调。"""

    def send_error(self, status: int) -> None:
        """传入 HTTP 状态码，记录错误响应并返回 None。"""
        self.errors.append(status)


def _record_send_bytes(handler, **kwargs) -> None:
    """记录字节发送回调的完整参数。"""
    handler.bytes_calls.append(kwargs)


def test_handle_frontend_resource_sends_resource_with_content_type() -> None:
    """资源存在时，页面路由处理器应按资源 MIME 发送字节并设置合理缓存策略。"""
    handler = FakeHandler()
    handler.path = "/assets/site.css?v=0123456789abcdef"
    resource = FrontendResource(relative_path="assets/site.css", content_type="text/css")

    handle_frontend_resource(
        handler,
        relative_path=resource.relative_path,
        load_resource_bytes=lambda _path: (resource, b".hero{color:red}"),
        send_bytes=_record_send_bytes,
    )

    assert len(handler.bytes_calls) == 1
    call = handler.bytes_calls[0]
    assert call["body"] == b".hero{color:red}"
    assert call["mime"] == "text/css"
    assert call["extra_headers"] == [("Cache-Control", "public, max-age=31536000, immutable")]
    assert handler.errors == []


def test_unversioned_script_keeps_short_revalidation_cache() -> None:
    """未携带内容哈希的资源 URL 不得获得一年 immutable 缓存。"""
    handler = FakeHandler()
    handler.path = "/assets/site.js"
    resource = FrontendResource(relative_path="assets/site.js", content_type="application/javascript")

    handle_frontend_resource(
        handler,
        relative_path=resource.relative_path,
        load_resource_bytes=lambda _path: (resource, b"console.log('ok')"),
        send_bytes=_record_send_bytes,
    )

    assert handler.bytes_calls[0]["extra_headers"] == [
        ("Cache-Control", "public, max-age=300, must-revalidate")
    ]


def test_handle_frontend_resource_returns_404_when_missing() -> None:
    """资源缺失或路径非法时，页面路由处理器应返回 404。"""
    handler = FakeHandler()

    handle_frontend_resource(
        handler,
        relative_path="assets/not-found.css",
        load_resource_bytes=lambda _path: None,
        send_bytes=_record_send_bytes,
    )

    assert handler.bytes_calls == []
    assert handler.errors == [404]


def test_handle_frontend_resource_head_sends_headers_without_body() -> None:
    """HEAD 请求应发送与 GET 一致的响应头，但不发送正文。"""
    handler = FakeHandler()
    resource = FrontendResource(relative_path="index.html", content_type="text/html")

    handle_frontend_resource(
        handler,
        relative_path=resource.relative_path,
        load_resource_bytes=lambda _path: (resource, b"<html>ok</html>"),
        send_bytes=_record_send_bytes,
        send_body=False,
    )

    assert len(handler.bytes_calls) == 1
    call = handler.bytes_calls[0]
    assert call["body"] == b""
    assert call["mime"] == "text/html"


def test_handle_frontend_resource_dev_mode_disables_cache_and_injects_reload() -> None:
    """开发模式 HTML 应注入刷新脚本，并对 HTML/CSS 使用 no-store。"""
    handler = FakeHandler()
    html_resource = FrontendResource(relative_path="format.html", content_type="text/html")

    handle_frontend_resource(
        handler,
        relative_path=html_resource.relative_path,
        load_resource_bytes=lambda _path: (html_resource, b"<body>format</body>"),
        send_bytes=_record_send_bytes,
        dev_mode=True,
    )

    html_call = handler.bytes_calls[0]
    assert b"EventSource('/__dev/reload')" in html_call["body"]
    assert html_call["extra_headers"] == [
        ("Cache-Control", "no-store, no-cache, must-revalidate")
    ]

    handler = FakeHandler()
    css_resource = FrontendResource(relative_path="assets/format.css", content_type="text/css")
    handle_frontend_resource(
        handler,
        relative_path=css_resource.relative_path,
        load_resource_bytes=lambda _path: (css_resource, b"body{}"),
        send_bytes=_record_send_bytes,
        dev_mode=True,
    )
    assert handler.bytes_calls[0]["extra_headers"] == [
        ("Cache-Control", "no-store, no-cache, must-revalidate")
    ]


def test_handle_admin_login_page_sends_rendered_html() -> None:
    """管理员登录页处理器应发送渲染回调返回的 HTML。"""
    handler = FakeHandler()

    handle_admin_login_page(handler, render_login_html=lambda: "<form></form>")

    assert handler.text_calls == [("<form></form>", "text/html")]
