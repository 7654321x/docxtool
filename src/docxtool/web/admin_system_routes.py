"""Administrator-only route for the read-only server monitoring page."""

from __future__ import annotations

import logging

from docxtool.document.diagnostics import log_event

from .server_metrics import empty_system_metrics


LOGGER = logging.getLogger("docx_tool.web.admin_system")


def handle_system_page(
    handler,
    parsed,
    *,
    require_admin,
    collect_metrics,
    csrf_input,
    render_page,
) -> None:
    """Render a server metrics snapshot only after workspace admin authorization."""
    if not require_admin(parsed):
        return
    try:
        metrics = collect_metrics()
    except Exception as exc:
        log_event(
            LOGGER,
            logging.ERROR,
            "admin.system.metrics.failed",
            "服务器监控指标采集失败，当前页面将显示未知值",
            module="web",
            component="admin_system",
            error=exc,
        )
        metrics = empty_system_metrics()
    handler._text(
        render_page(
            metrics=metrics,
            csrf_input=csrf_input(handler._admin_csrf_token(parsed)),
        ),
        "text/html; charset=utf-8",
    )
