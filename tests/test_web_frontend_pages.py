from __future__ import annotations

import logging
import os

from docxtool.web.frontend_pages import (
    FrontendResource,
    load_frontend_resource_bytes,
    resolve_frontend_resource,
)


def _resource_path(*parts: str) -> str:
    """传入资源路径片段，返回测试用的拼接路径。"""
    return "/resources/" + "/".join(parts)


def test_resolve_maps_public_pages_and_static_resources() -> None:
    """公开页面（clean URL 与 .html 直达）和静态资源应映射到 pages 内受限路径。"""
    cases = {
        "/": "index.html",
        "/index.html": "index.html",
        "/format": "format.html",
        "/format.html": "format.html",
        "/download": "download.html",
        "/download.html": "download.html",
        "/changelog": "changelog.html",
        "/changelog.html": "changelog.html",
        "/help": "help.html",
        "/help.html": "help.html",
        "/assets/site.css": "assets/site.css",
        "/assets/landing.css": "assets/landing.css",
        "/assets/format.js": "assets/format.js",
        "/assets/format.css": "assets/format.css",
        "/assets/download.css": "assets/download.css",
        "/assets/changelog.css": "assets/changelog.css",
        "/assets/help.css": "assets/help.css",
        "/assets/help.js": "assets/help.js",
        "/assets/images/wps-ribbon-open.png": "assets/images/wps-ribbon-open.png",
        "/assets/images/wps-taskpane-guide.png": "assets/images/wps-taskpane-guide.png",
        "/data/changelog.json": "data/changelog.json",
        "/data/format-types.json": "data/format-types.json",
    }
    for request_path, relative_path in cases.items():
        resource = resolve_frontend_resource(request_path)

        assert resource == FrontendResource(
            relative_path=relative_path,
            content_type={
                ".html": "text/html",
                ".css": "text/css",
                ".js": "application/javascript",
                ".json": "application/json",
                ".avif": "image/avif",
                ".png": "image/png",
                ".webp": "image/webp",
            }[("." + relative_path.rsplit(".", 1)[-1])],
        )


def test_resolve_assigns_expected_content_types() -> None:
    """资源解析应按扩展名返回对应 Content-Type。"""
    assert resolve_frontend_resource("/").content_type == "text/html"
    assert resolve_frontend_resource("/format").content_type == "text/html"
    assert resolve_frontend_resource("/assets/site.css").content_type == "text/css"
    assert resolve_frontend_resource("/assets/landing.css").content_type == "text/css"
    assert resolve_frontend_resource("/assets/format.js").content_type == "application/javascript"
    assert resolve_frontend_resource("/assets/images/wps-ribbon-open.png").content_type == "image/png"
    assert resolve_frontend_resource("/assets/images/wps-taskpane-guide.png").content_type == "image/png"
    assert resolve_frontend_resource("/data/changelog.json").content_type == "application/json"
    assert resolve_frontend_resource("/data/format-types.json").content_type == "application/json"


def test_resolve_rejects_traversal_and_unknown_resource_types() -> None:
    """路径穿越、百分号编码、盘符和未知资源类型都必须被拒绝。"""
    for request_path in (
        "/assets/../index.html",
        "/assets/../../pyproject.toml",
        "/data/../../pyproject.toml",
        "/data/../index.html",
        "/assets/%2e%2e/site.css",
        "/assets/..%2findex.html",
        "/assets/C:\\Windows\\win.ini",
        "/assets/site.css.txt",
        "/assets/",
        "/data/",
        "",
    ):
        assert resolve_frontend_resource(request_path) is None, request_path


def test_load_frontend_resource_bytes_reads_file_inside_pages_root(tmp_path) -> None:
    """pages 根目录内的资源应返回资源定义与文件字节。"""
    pages_root = tmp_path / "pages"
    (pages_root / "assets").mkdir(parents=True)
    (pages_root / "assets" / "site.css").write_bytes(b".hero{color:red}")

    loaded = load_frontend_resource_bytes(
        "assets/site.css",
        resource_path_func=lambda *parts: pages_root.joinpath(*parts[2:]),
        exists=os.path.exists,
        open_file=open,
    )

    assert loaded is not None
    resource, data = loaded
    assert resource == FrontendResource(relative_path="assets/site.css", content_type="text/css")
    assert data == b".hero{color:red}"


def test_load_frontend_resource_bytes_returns_none_when_missing() -> None:
    """文件缺失时加载器应返回 None，由调用方发送 404。"""
    loaded = load_frontend_resource_bytes(
        "assets/not-found.css",
        resource_path_func=lambda *parts: "/resources/" + "/".join(parts),
        exists=lambda path: False,
        open_file=open,
    )

    assert loaded is None


def test_load_frontend_resource_bytes_rejects_paths_outside_pages_root(tmp_path) -> None:
    """相对路径再次校验后仍必须落在 pages 根目录内。"""
    outside = tmp_path / "outside.txt"
    outside.write_bytes(b"secret")

    loaded = load_frontend_resource_bytes(
        "../outside.txt",
        resource_path_func=lambda *parts: tmp_path.joinpath(*parts[2:]),
        exists=os.path.exists,
        open_file=open,
    )

    assert loaded is None


def test_load_frontend_resource_bytes_logs_unexpected_read_failure_without_path(tmp_path, caplog) -> None:
    pages_root = tmp_path / "pages"
    pages_root.mkdir()

    def fail_open(_path, _mode):
        raise PermissionError("private static resource path")

    with caplog.at_level(logging.DEBUG, logger="docx_tool.web.frontend"):
        loaded = load_frontend_resource_bytes(
            "assets/site.css",
            resource_path_func=lambda *_parts: pages_root,
            exists=lambda _path: True,
            open_file=fail_open,
        )

    assert loaded is None
    failure = next(record for record in caplog.records if getattr(record, "event", "") == "web.frontend.resource.read.failed")
    assert failure.error_type == "PermissionError"
    assert failure.exception_chain == "PermissionError"
    assert "private static resource path" not in caplog.text
    assert str(pages_root) not in caplog.text


def test_load_frontend_resource_bytes_rejects_empty_and_absolute_paths(tmp_path) -> None:
    """资源加载器只接受受限相对路径，不得把绝对路径归一化为首页或资源。"""
    pages_root = tmp_path / "pages"
    pages_root.mkdir()

    for relative_path in ("", "/", "/assets/site.css", "\\assets\\site.css"):
        loaded = load_frontend_resource_bytes(
            relative_path,
            resource_path_func=lambda *parts: pages_root,
            exists=os.path.exists,
            open_file=open,
        )

        assert loaded is None, relative_path
