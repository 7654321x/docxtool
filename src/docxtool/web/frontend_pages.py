"""前端页面资源读取辅助。

本模块是本地 Web 服务的前端公开资源定位 canonical owner：把公开 URL 安全解析为
resources/frontend/pages/ 内的资源文件，并读取其字节内容。不处理 HTTP 响应、
不访问任务或 DOCX；任何解析结果都必须落在 pages 根目录内，禁止路径穿越。
"""

from __future__ import annotations

import logging
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from docxtool.document.diagnostics import log_event
from docxtool.paths import resource_path


_LOGGER = logging.getLogger("docx_tool.web.frontend")


@dataclass(frozen=True)
class FrontendResource:
    """前端公开资源定义。

    relative_path：相对 pages 根目录的受限路径，只含 ``[A-Za-z0-9._-/]``；
    content_type：响应 MIME（不含 charset，发送方统一追加 ``; charset=utf-8``）。
    """

    relative_path: str
    content_type: str


# 页面路由表：公开页面 URL（含 clean URL 与 .html 直达）→ pages 内相对路径。
FRONTEND_PAGE_ROUTES: dict[str, str] = {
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
}

# 静态资源前缀：URL 前缀 → pages 内资源目录。
FRONTEND_RESOURCE_PREFIX_ROUTES: tuple[tuple[str, str], ...] = (
    ("/assets/", "assets"),
    ("/data/", "data"),
)

# 允许对外发送的资源扩展名与 Content-Type；其余类型一律拒绝。
FRONTEND_RESOURCE_CONTENT_TYPES: dict[str, str] = {
    ".html": "text/html",
    ".css": "text/css",
    ".js": "application/javascript",
    ".json": "application/json",
    ".avif": "image/avif",
    ".png": "image/png",
    ".webp": "image/webp",
}

# 公开资源文件名白名单：字母数字开头，仅含字母数字、点、下划线、连字符。
# 同时拒绝空片段、点片段、反斜杠、百分号编码与盘符等任意穿越形式。
_SAFE_RESOURCE_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")


def resolve_frontend_resource(request_path: str) -> FrontendResource | None:
    """传入已归一化请求路径，返回前端公开资源定义；非公开资源时返回 None。

    本函数是纯映射，不做文件系统 I/O；文件是否存在由加载方在发送前检查。
    """
    path = request_path or ""
    relative = FRONTEND_PAGE_ROUTES.get(path)
    if relative is None:
        for prefix, base in FRONTEND_RESOURCE_PREFIX_ROUTES:
            if path.startswith(prefix):
                relative = _safe_resource_relative(base, path[len(prefix):])
                break
    if relative is None:
        return None
    content_type = FRONTEND_RESOURCE_CONTENT_TYPES.get(Path(relative).suffix.lower())
    if content_type is None:
        return None
    return FrontendResource(relative_path=relative, content_type=content_type)


def load_frontend_resource_bytes(
    relative_path: str,
    *,
    resource_path_func: Callable[..., object] = resource_path,
    exists: Callable[[str], bool] = os.path.exists,
    open_file: Callable[..., object] = open,
) -> tuple[FrontendResource, bytes] | None:
    """传入受限相对路径，重新校验后读取资源字节；非法路径或文件缺失时返回 None。

    返回 (资源定义, 文件字节)。加载前再次执行 URL 级校验，并把解析后的真实路径
    约束在 pages 根目录内，防止符号链接或平台差异导致的目录逃逸。
    """
    if not isinstance(relative_path, str) or not relative_path or relative_path.startswith(("/", "\\")):
        return None
    resource = resolve_frontend_resource(f"/{relative_path}")
    if resource is None:
        return None
    root = Path(str(resource_path_func("frontend", "pages"))).resolve()
    candidate = root.joinpath(*resource.relative_path.split("/"))
    try:
        resolved = candidate.resolve()
        resolved.relative_to(root)
    except (ValueError, OSError):
        return None
    if not exists(str(resolved)):
        return None
    try:
        with open_file(str(resolved), "rb") as file_obj:
            return resource, file_obj.read()
    except OSError as exc:
        log_event(
            _LOGGER,
            logging.WARNING,
            "web.frontend.resource.read.failed",
            "前端静态资源读取失败",
            module="web",
            component="frontend",
            fields={"stage": "resource_read"},
            error=exc,
        )
        return None


def _safe_resource_relative(base: str, tail: str) -> str | None:
    """传入资源目录和 URL 尾段，返回受限相对路径；包含非法片段时返回 None。"""
    segments = tail.split("/") if tail else []
    if not segments or any(not _SAFE_RESOURCE_NAME.match(segment) for segment in segments):
        return None
    return "/".join((base, *segments))
