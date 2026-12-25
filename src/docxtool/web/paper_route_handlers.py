"""HTTP handlers for the public paper-template catalog."""

from __future__ import annotations

import logging
from collections.abc import Callable

from docxtool.document.diagnostics import log_event


_LOGGER = logging.getLogger("docx_tool.web.paper")


def handle_paper_templates(handler, *, list_templates: Callable[[], dict]) -> None:
    """Send the minimal public paper-template catalog or a stable JSON error."""
    try:
        payload = list_templates()
    except Exception as exc:
        code = str(getattr(exc, "code", "PAPER_TEMPLATE_LIST_FAILED") or "PAPER_TEMPLATE_LIST_FAILED")
        message = str(getattr(exc, "message", "论文模板暂时无法加载，请稍后刷新重试") or "论文模板暂时无法加载，请稍后刷新重试")
        status = int(getattr(exc, "status", 503) or 503)
        log_event(
            _LOGGER,
            logging.ERROR,
            "web.paper.templates.list.failed",
            "论文模板目录读取失败",
            module="web",
            component="paper",
            fields={"stage": "template_catalog", "error_code": code, "http_status": status},
            error=exc,
        )
        handler._json_error(code, message, status)
        return
    handler._json(payload)


__all__ = ["handle_paper_templates"]
