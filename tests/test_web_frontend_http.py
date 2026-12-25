"""官网前端资源的真实 HTTP focused 测试。

启动 loopback Web handler，验证本地多页面、静态资源和数据文件的 GET/HEAD 行为、
Content-Type 与路径穿越拒绝，与 frontend_resource 路由契约保持同步。
"""

from __future__ import annotations

import http.client
import json
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime

from docxtool.web import app as web_app


@contextmanager
def running_web_server():
    """启动 loopback Web handler，并在测试结束后关闭。"""
    httpd = web_app.ThreadingHTTPServer(("127.0.0.1", 0), web_app.Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield httpd.server_address[1]
    finally:
        httpd.shutdown()
        thread.join(timeout=5)
        httpd.server_close()


def _request(method: str, port: int, target: str, *, headers=None, body=None) -> tuple[int, dict[str, str], bytes]:
    """按指定 HTTP 方法请求本地前端 URL，返回状态、响应头和正文。"""
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        connection.request(method, target, body=body, headers=headers or {})
        response = connection.getresponse()
        body = response.read()
        return response.status, {key: value for key, value in response.getheaders()}, body
    finally:
        connection.close()


def test_anonymous_visits_over_http_keep_gateway_origin_and_admin_auth(monkeypatch, tmp_path):
    path = tmp_path / "visits.db"
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE web_page_visits_daily(date TEXT PRIMARY KEY, views INTEGER NOT NULL)")

    def connect():
        conn = sqlite3.connect(path)
        conn.row_factory = sqlite3.Row
        return conn

    proxy_secret = "proxy-for-isolated-page-visit-test"
    origin = "https://frontend.example"
    monkeypatch.setattr(web_app, "_sql", connect)
    monkeypatch.setattr(web_app, "PRODUCTION_MODE", True)
    monkeypatch.setattr(web_app, "PROXY_SECRET", proxy_secret)
    monkeypatch.setattr(web_app, "FRONTEND_ORIGIN", origin)
    monkeypatch.setattr(web_app, "_now_unix", lambda: int(datetime(2026, 9, 24, 12).timestamp()))
    headers = {"X-Proxy-Secret": proxy_secret, "Origin": origin, "Content-Type": "application/json"}
    body = json.dumps({"path": "/format"})

    with running_web_server() as port:
        for _ in range(2):
            status, response_headers, response_body = _request("POST", port, "/api/page-visit", headers=headers, body=body)
            assert status == 200
            assert json.loads(response_body) == {"ok": True}
            assert "Set-Cookie" not in response_headers
        for request_headers, expected_code in (
            ({"Origin": origin, "Content-Type": "application/json"}, "PUBLIC_GATEWAY_REQUIRED"),
            ({**headers, "Origin": "https://untrusted.example"}, "ORIGIN_INVALID"),
        ):
            status, _, response_body = _request("POST", port, "/api/page-visit", headers=request_headers, body=body)
            assert status == 403
            assert json.loads(response_body)["code"] == expected_code
        for method in ("GET", "HEAD"):
            assert _request(method, port, "/api/page-visit", headers={"X-Proxy-Secret": proxy_secret})[0] == 405
        status, _, response_body = _request("GET", port, "/admin/growth", headers={"X-Proxy-Secret": proxy_secret})
        assert status == 403
        assert json.loads(response_body)["code"] == "UNAUTHORIZED"

    with sqlite3.connect(path) as conn:
        assert conn.execute("SELECT date,views FROM web_page_visits_daily").fetchall() == [("2026-09-24", 2)]


def test_frontend_pages_and_resources_are_served_over_http():
    """官网页面、静态资源和数据文件应按正确状态码与 Content-Type 提供服务。"""
    cases = [
        ("/", 200, "text/html; charset=utf-8"),
        ("/index.html", 200, "text/html; charset=utf-8"),
        ("/format", 200, "text/html; charset=utf-8"),
        ("/format.html", 200, "text/html; charset=utf-8"),
        ("/download", 200, "text/html; charset=utf-8"),
        ("/download.html", 200, "text/html; charset=utf-8"),
        ("/changelog", 200, "text/html; charset=utf-8"),
        ("/changelog.html", 200, "text/html; charset=utf-8"),
        ("/help", 200, "text/html; charset=utf-8"),
        ("/help.html", 200, "text/html; charset=utf-8"),
        ("/assets/site.css", 200, "text/css; charset=utf-8"),
        ("/assets/site.css?v=0123456789abcdef", 200, "text/css; charset=utf-8"),
        ("/assets/landing.css", 200, "text/css; charset=utf-8"),
        ("/assets/format.css", 200, "text/css; charset=utf-8"),
        ("/assets/official-format-settings.css", 200, "text/css; charset=utf-8"),
        ("/assets/download.css", 200, "text/css; charset=utf-8"),
        ("/assets/changelog.css", 200, "text/css; charset=utf-8"),
        ("/assets/help.css", 200, "text/css; charset=utf-8"),
        ("/assets/site.js", 200, "application/javascript; charset=utf-8"),
        ("/assets/format-vue.css", 200, "text/css; charset=utf-8"),
        ("/assets/format-vue.js", 200, "application/javascript; charset=utf-8"),
        ("/assets/format.js", 200, "application/javascript; charset=utf-8"),
        ("/assets/official-format-settings.js", 200, "application/javascript; charset=utf-8"),
        ("/assets/official-format-settings.html", 200, "text/html; charset=utf-8"),
        ("/assets/help.js", 200, "application/javascript; charset=utf-8"),
        ("/assets/images/wps-ribbon-open.png", 200, "image/png; charset=utf-8"),
        ("/assets/images/wps-taskpane-guide.png", 200, "image/png; charset=utf-8"),
        ("/data/changelog.json", 200, "application/json; charset=utf-8"),
        ("/data/format-types.json", 200, "application/json; charset=utf-8"),
    ]

    with running_web_server() as port:
        for target, expected_status, expected_type in cases:
            status, headers, body = _request("GET", port, target)

            assert status == expected_status, target
            assert headers.get("Content-Type") == expected_type, target
            assert headers.get("Content-Length") == str(len(body)), target
            versioned_asset = target.startswith("/assets/") and "?v=" in target and target.split("?v=", 1)[-1][:16].isalnum()
            asset_path = target.split("?", 1)[0]
            if versioned_asset and asset_path.endswith((".css", ".js")):
                expected_cache = "public, max-age=31536000, immutable"
            elif asset_path.startswith("/assets/") and not asset_path.endswith((".html", ".json")):
                expected_cache = "public, max-age=300, must-revalidate"
            else:
                expected_cache = "no-cache"
            assert headers.get("Cache-Control") == expected_cache, target
            assert body, target
            if target.endswith(".html") or target in {"/", "/format", "/download", "/changelog", "/help"}:
                assert b"EventSource('/__dev/reload')" not in body, target


def test_dev_reload_endpoint_is_disabled_by_default(monkeypatch):
    """未启用开发模式时，SSE 路径不可访问。"""
    monkeypatch.setattr(web_app, "DOCXTOOL_DEV_MODE", False)

    with running_web_server() as port:
        status, _headers, _body = _request("GET", port, "/__dev/reload")

    assert status == 404


def test_dev_mode_disables_frontend_cache_and_injects_reload_script(monkeypatch):
    """开发模式应让页面资源即时读取并注入浏览器刷新脚本。"""
    monkeypatch.setattr(web_app, "DOCXTOOL_DEV_MODE", True)

    with running_web_server() as port:
        page_status, page_headers, page_body = _request("GET", port, "/format")
        css_status, css_headers, css_body = _request("GET", port, "/assets/format.css")
        json_status, json_headers, json_body = _request("GET", port, "/data/changelog.json")

    assert page_status == css_status == json_status == 200
    assert page_headers["Cache-Control"] == "no-store, no-cache, must-revalidate"
    assert css_headers["Cache-Control"] == "no-store, no-cache, must-revalidate"
    assert json_headers["Cache-Control"] == "no-store, no-cache, must-revalidate"
    assert b"EventSource('/__dev/reload')" in page_body
    assert b"EventSource('/__dev/reload')" not in css_body
    assert b"EventSource('/__dev/reload')" not in json_body


def test_frontend_missing_resource_and_traversal_return_404():
    """未知前端资源和路径穿越请求都必须返回 404。"""
    with running_web_server() as port:
        for target in (
            "/assets/not-found.css",
            "/assets/not-found.js",
            "/assets/home.css",
            "/assets/images/hero-bg.png",
            "/assets/images/hero-bg-1280.avif",
            "/assets/images/hero-bg-1280.webp",
            "/assets/images/hero-bg-1920.avif",
            "/assets/images/hero-bg-1920.webp",
            "/data/not-found.json",
            "/assets/../pyproject.toml",
            "/assets/../../pyproject.toml",
            "/assets/%2e%2e/site.css",
            "/changelog/../../pyproject.toml",
        ):
            status, _headers, _body = _request("GET", port, target)

            assert status == 404, target


def test_paper_template_catalog_is_served_with_details_without_internal_paths():
    """论文模板 API 应返回 canonical 规则且不泄露内部路径。"""
    with running_web_server() as port:
        status, headers, body = _request("GET", port, "/paper/templates")

    assert status == 200
    assert headers.get("Content-Type") == "application/json"
    payload = json.loads(body)
    assert payload["default_template_id"] == "xizheng"
    assert payload["templates"]
    assert payload["templates"][0]["id"] == "xizheng"
    assert payload["templates"][0]["name"] == "文科类通用格式"
    for template in payload["templates"]:
        assert set(template) == {"id", "name", "description", "details"}
        assert template["details"]["template_id"] == template["id"]
        assert template["details"]["global_settings"]["page_size"] == "A4"
        assert template["details"]["style_rules"]["正文_段落"]["properties"]["font_size"] == "小四"
        assert "apps" not in template
        assert "resources" not in template["description"]
        assert "\\" not in template["description"]


def test_client_config_returns_the_current_upload_limit(monkeypatch):
    """客户端配置路由应返回默认、合法和非法环境值的稳定 JSON。"""
    monkeypatch.delenv("MAX_UPLOAD_SIZE_MB", raising=False)

    with running_web_server() as port:
        status, headers, body = _request("GET", port, "/client-config")
        assert status == 200
        assert headers.get("Content-Type") == "application/json"
        assert json.loads(body) == {"max_upload_size_mb": 10}

        monkeypatch.setenv("MAX_UPLOAD_SIZE_MB", "25")
        status, _headers, body = _request("GET", port, "/api/client-config")
        assert status == 200
        assert json.loads(body) == {"max_upload_size_mb": 25}

        monkeypatch.setenv("MAX_UPLOAD_SIZE_MB", "invalid")
        status, _headers, body = _request("GET", port, "/client-config")
        assert status == 200
        assert json.loads(body) == {"max_upload_size_mb": 10}


def test_frontend_resources_support_head_without_body():
    """HEAD 请求应返回与 GET 一致的响应头，但不发送正文。"""
    with running_web_server() as port:
        for target in ("/download", "/format", "/assets/site.css", "/data/changelog.json", "/data/format-types.json"):
            head_status, head_headers, head_body = _request("HEAD", port, target)
            get_status, _get_headers, get_body = _request("GET", port, target)

            assert head_status == 200, target
            assert head_body == b"", target
            assert head_headers.get("Content-Length") == str(len(get_body)), target
            assert head_headers.get("Content-Type") == _get_headers.get("Content-Type"), target
