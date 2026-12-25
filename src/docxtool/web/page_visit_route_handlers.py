"""Anonymous visit collection with the existing Web origin and request-cost gates."""

from __future__ import annotations

from collections.abc import Callable
import logging
import sqlite3
from threading import Lock

from docxtool.document.diagnostics import log_event
from docxtool.web.auth_payloads import is_json_content_type
from docxtool.web.page_visits import record_page_visit
from docxtool.web.request_utils import parse_json_body
from docxtool.web.stream_io import read_exact


_LOGGER = logging.getLogger(__name__)


def handle_page_visit(
    handler,
    *,
    origin_allowed: Callable,
    connect: Callable[[], sqlite3.Connection],
    sql_lock: Lock,
    now_func: Callable[[], int],
) -> None:
    """Record a JSON page load after gateway/pre-body dispatch; no user session is required."""
    if not origin_allowed(handler.headers):
        handler._json_error("ORIGIN_INVALID", "请求来源不被允许", 403)
        return
    if not is_json_content_type(handler.headers):
        handler._json_error("CONTENT_TYPE_INVALID", "请求必须使用 application/json", 415)
        return
    length = int(handler.headers.get("Content-Length", 0) or 0)
    try:
        payload = parse_json_body(read_exact(handler.rfile, length))
    except ValueError:
        handler._json_error("JSON_INVALID", "请求体必须是有效的 JSON 对象", 400)
        return
    except OSError as exc:
        log_event(
            _LOGGER,
            logging.WARNING,
            "web.page_visit.body_read.failed",
            "页面访问统计请求体读取失败",
            module="web",
            component="page_visit",
            error=exc,
        )
        handler._json_error("BODY_READ_FAILED", "读取请求失败", 400)
        return
    try:
        record_page_visit(
            payload.get("path"), connect=connect, sql_lock=sql_lock, now=int(now_func())
        )
    except ValueError as exc:
        handler._json_error("PAGE_PATH_INVALID", str(exc), 400)
        return
    except sqlite3.Error as exc:
        log_event(
            _LOGGER,
            logging.ERROR,
            "web.page_visit.record.failed",
            "页面访问统计写入失败",
            module="web",
            component="page_visit",
            error=exc,
        )
        handler._json_error("VISIT_STATS_UNAVAILABLE", "访问记录暂时不可用", 503)
        return
    _LOGGER.debug("web_page_visit_recorded")
    handler._json({"ok": True})
