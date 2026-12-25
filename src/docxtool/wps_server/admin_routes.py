"""HTTP handlers for the unified administrator workspace."""

from __future__ import annotations

from datetime import datetime, timedelta
import json
import logging
import sqlite3
from urllib.parse import parse_qs, urlencode

from docxtool.document.diagnostics.logging import log_event

from .diagnostic_contract import PHASES, VERSION
from .admin import (
    list_admin_audit_logs,
    list_devices,
    list_machine_registry,
    list_format_requests,
    list_users,
    overview,
    overview_trend,
    format_request_detail,
    user_detail,
)


def _filters(parsed) -> dict[str, str]:
    """Extract bounded page filters; the query layer remains the canonical validator."""
    values = parse_qs(parsed.query, keep_blank_values=True)
    return {
        "q": values.get("q", [""])[0][:80],
        "status": values.get("status", [""])[0][:20],
        "online": values.get("online", [""])[0][:20],
        "version": values.get("version", [""])[0][:40],
        "region": values.get("region", [""])[0][:80],
        "first_seen_range": values.get("first_seen_range", [""])[0][:20],
        "command": values.get("command", [""])[0][:32],
        "date_range": values.get("date_range", [""])[0][:20],
        "start_date": values.get("start_date", [""])[0][:10],
        "end_date": values.get("end_date", [""])[0][:10],
        "sort": values.get("sort", [""])[0][:32],
        "order": values.get("order", [""])[0][:8],
        "page": values.get("page", ["1"])[0],
        "page_size": values.get("page_size", ["20"])[0],
        "user_id": values.get("user_id", [""])[0][:120],
        "device_id": values.get("device_id", [""])[0][:120],
        "source": values.get("source", [""])[0][:20],
    }


def _result_filters(filters: dict[str, str], result: dict) -> dict[str, object]:
    """Reflect canonical server pagination values back into page links and forms."""
    return {
        **filters,
        "page": result["page"],
        "page_size": result["page_size"],
    }


def _mutation_disabled(handler) -> None:
    """Return the stable fail-closed response before any WPS business write."""
    handler._json_error("WPS_ADMIN_MUTATIONS_DISABLED", "WPS 管理写操作尚未启用", 403)


def handle_workspace(
    handler,
    parsed,
    *,
    require_admin,
    web_stats,
    web_runtime,
    wps_connect,
    wps_lock,
    now_func,
    growth_data,
    ready_payload,
    csrf_input,
    render_page,
) -> None:
    """Render the compact overview after independent Web/WPS queries."""
    if not require_admin(parsed):
        return
    values = parse_qs(parsed.query, keep_blank_values=True)
    range_name = values.get("range", ["7d"])[0]
    if range_name not in {"7d", "30d"}:
        range_name = "7d"
    days = 30 if range_name == "30d" else 7

    now = int(now_func())
    last_day = datetime.fromtimestamp(now).date()
    yesterday = last_day - timedelta(days=1)
    web_range = dict(
        web_stats(
            {
                "date_range": range_name,
                "sort": "duration_ms",
                "order": "desc",
                "recent_size": 5,
            }
        )
    )
    runtime = dict(web_runtime())
    wps_summary = overview(connect_func=wps_connect, sql_lock=wps_lock, now=now)
    wps_trend = overview_trend(
        connect_func=wps_connect,
        sql_lock=wps_lock,
        now=now,
        days=days,
    )
    wps_slow = list_format_requests(
        connect_func=wps_connect,
        sql_lock=wps_lock,
        source="current",
        duration_only=True,
        date_range=range_name,
        now=now,
        sort="duration_ms",
        order="desc",
        page_size=5,
    )
    growth = growth_data(range_name="7d")

    web_detail_by_date = {
        str(row.get("date") or ""): row
        for row in web_range.get("trend", [])
        if isinstance(row, dict)
    }
    web_by_date = {
        key: int(row.get("total", 0) or 0)
        for key, row in web_detail_by_date.items()
    }
    wps_detail_by_date = {
        str(row.get("date") or ""): row
        for row in wps_trend
        if isinstance(row, dict)
    }

    trend = []
    for offset in range(days - 1, -1, -1):
        day = (last_day - timedelta(days=offset)).isoformat()
        web_count = web_by_date.get(day, 0)
        wps_count = int(wps_detail_by_date.get(day, {}).get("total", 0) or 0)
        trend.append(
            {
                "date": day,
                "web_tasks": web_count,
                "wps_tasks": wps_count,
                "total_tasks": web_count + wps_count,
            }
        )

    today_web = web_detail_by_date.get(
        last_day.isoformat(),
        {"total": 0, "done": 0, "error": 0},
    )
    yesterday_web = web_detail_by_date.get(
        yesterday.isoformat(),
        {"total": 0, "done": 0, "error": 0},
    )
    today_wps = wps_detail_by_date.get(
        last_day.isoformat(),
        {"total": 0, "success": 0, "failed": 0},
    )
    yesterday_wps = wps_detail_by_date.get(
        yesterday.isoformat(),
        {"total": 0, "success": 0, "failed": 0},
    )
    successful_today = int(today_web.get("done", 0) or 0)
    failed_today = int(today_web.get("error", 0) or 0)
    successful_yesterday = int(yesterday_web.get("done", 0) or 0)
    failed_yesterday = int(yesterday_web.get("error", 0) or 0)
    wps_successful_today = int(today_wps.get("success", 0) or 0)
    wps_failed_today = int(today_wps.get("failed", 0) or 0)
    wps_successful_yesterday = int(yesterday_wps.get("success", 0) or 0)
    wps_failed_yesterday = int(yesterday_wps.get("failed", 0) or 0)

    slow_tasks = []
    for row in web_range.get("recent", []):
        if not isinstance(row, dict):
            continue
        duration_ms = int(row.get("duration_ms", 0) or 0)
        if duration_ms <= 0:
            continue
        task_id = str(row.get("id") or "")
        slow_tasks.append(
            {
                "source": "Web",
                "name": row.get("filename") or task_id or "未命名任务",
                "duration_ms": duration_ms,
                "status": row.get("status") or "",
                "href": f"/admin/web/tasks?task_id={task_id}",
            }
        )
    for row in wps_slow.get("rows", []):
        request_id = str(row.get("request_id") or "")
        slow_tasks.append(
            {
                "source": "WPS",
                "name": row.get("document_name") or request_id or "未命名任务",
                "duration_ms": int(row.get("duration_ms", 0) or 0),
                "status": row.get("status") or "",
                "href": "/admin/wps/tasks?" + urlencode({"source": "current", "request_id": request_id}),
            }
        )
    slow_tasks.sort(key=lambda item: int(item["duration_ms"]), reverse=True)

    web_summary = {
        "today_total": int(today_web.get("total", 0) or 0),
        "yesterday_total": int(yesterday_web.get("total", 0) or 0),
        "today_success_rate": successful_today * 100 / (successful_today + failed_today)
        if successful_today + failed_today
        else 0,
        "yesterday_success_rate": successful_yesterday
        * 100
        / (successful_yesterday + failed_yesterday)
        if successful_yesterday + failed_yesterday
        else 0,
        "processing": int(runtime.get("processing", 0) or 0),
        "web_failed_today": int(today_web.get("error", 0) or 0),
        "failed_today": failed_today,
    }
    wps_completed_today = wps_successful_today + wps_failed_today
    wps_completed_yesterday = wps_successful_yesterday + wps_failed_yesterday
    wps_summary = {
        **wps_summary,
        "today_failed": wps_failed_today,
        "today_success_rate": (
            wps_successful_today * 100 / wps_completed_today
            if wps_completed_today else None
        ),
        "yesterday_requests": int(yesterday_wps.get("total", 0) or 0),
        "yesterday_success_rate": (
            wps_successful_yesterday * 100 / wps_completed_yesterday
            if wps_completed_yesterday else None
        ),
    }
    handler._text(
        render_page(
            web_summary=web_summary,
            wps_summary=wps_summary,
            growth_summary=growth,
            trend=trend,
            range_name=range_name,
            slow_tasks=slow_tasks[:5],
            readiness=ready_payload(),
            csrf_input=csrf_input(handler._admin_csrf_token(parsed)),
        ),
        "text/html; charset=utf-8",
    )


def handle_overview(handler, parsed, *, require_admin, wps_connect, wps_lock, now_func, csrf_input, render_page) -> None:
    """Render the Phase A read-only WPS operation overview."""
    if not require_admin(parsed):
        return
    now = int(now_func())
    handler._text(
        render_page(
            summary=overview(connect_func=wps_connect, sql_lock=wps_lock, now=now),
            trend=overview_trend(connect_func=wps_connect, sql_lock=wps_lock, now=now),
            csrf_input=csrf_input(handler._admin_csrf_token(parsed)),
        ),
        "text/html; charset=utf-8",
    )


def handle_users(handler, parsed, *, require_admin, wps_connect, wps_lock, now_func, csrf_input, render_page, mutations_enabled: bool = False) -> None:
    if not require_admin(parsed):
        return
    filters = _filters(parsed)
    result = list_users(
        connect_func=wps_connect,
        sql_lock=wps_lock,
        now=int(now_func()),
        query=filters["q"],
        status=filters["status"],
        online=filters["online"],
        version=filters["version"],
        region=filters["region"],
        first_seen_range=filters["first_seen_range"],
        date_range=filters["date_range"],
        start_date=filters["start_date"],
        end_date=filters["end_date"],
        sort=filters["sort"],
        order=filters["order"],
        page=filters["page"],
        page_size=filters["page_size"],
    )
    handler._text(
        render_page(
            result=result,
            filters=_result_filters(filters, result),
            csrf_input=csrf_input(handler._admin_csrf_token(parsed)),
            mutations_enabled=mutations_enabled,
        ),
        "text/html; charset=utf-8",
    )


def handle_machines(handler, parsed, *, require_admin, wps_connect, wps_lock,
                    csrf_input, render_page) -> None:
    if not require_admin(parsed):
        return
    filters = _filters(parsed)
    result = list_machine_registry(
        connect_func=wps_connect, sql_lock=wps_lock,
        query=filters["q"], version=filters["version"],
        page=filters["page"], page_size=filters["page_size"],
    )
    handler._text(
        render_page(result=result, filters=_result_filters(filters, result),
                    csrf_input=csrf_input(handler._admin_csrf_token(parsed))),
        "text/html; charset=utf-8",
    )


def handle_devices(handler, parsed, *, require_admin, wps_connect, wps_lock, now_func, csrf_input, render_page, mutations_enabled: bool = False) -> None:
    """Render the server-paged read-only device page."""
    if not require_admin(parsed):
        return
    filters = _filters(parsed)
    result = list_devices(
        connect_func=wps_connect,
        sql_lock=wps_lock,
        now=int(now_func()),
        query=filters["q"],
        status=filters["status"],
        online=filters["online"],
        version=filters["version"],
        page=filters["page"],
        page_size=filters["page_size"],
    )
    handler._text(
        render_page(
            result=result,
            filters=_result_filters(filters, result),
            csrf_input=csrf_input(handler._admin_csrf_token(parsed)),
            mutations_enabled=mutations_enabled,
        ),
        "text/html; charset=utf-8",
    )


def _diagnostic_filters(values: dict) -> tuple[dict, dict, int]:
    query = {field: values.get(field, [""])[0][:limit] for field, limit in
             (("outcome", 8), ("stage", 32), ("version", 32), ("start_date", 10), ("end_date", 10))}
    query["outcome"] = query["outcome"] if query["outcome"] in ("failed", "unknown") else ""
    query["stage"] = query["stage"] if query["stage"] in PHASES else ""
    query["version"] = query["version"] if VERSION.fullmatch(query["version"]) else ""
    page_value = values.get("page", ["1"])[0][:6]
    page = max(1, min(100_000, int(page_value))) if page_value.isascii() and page_value.isdecimal() else 1
    filters = {"outcome": query["outcome"], "stage": query["stage"], "app_version": query["version"]}
    for source, target, days in (("start_date", "received_from", 0), ("end_date", "received_until", 1)):
        if query[source]:
            try:
                day = datetime.strptime(query[source], "%Y-%m-%d")
                filters[target] = int((day + timedelta(days=days)).timestamp())
            except (ValueError, OverflowError, OSError):
                query[source] = ""
    return query, filters, page


def _log_diagnostic_read_failure(exc):
    log_event(logging.getLogger("docx_tool.wps"), logging.ERROR,
              "wps.diagnostic.query.failed", "读取 WPS 排版诊断库失败",
              module="wps", component="diagnostic", fields={"stage": "admin_read"}, error=exc)


def _handle_diagnostics(handler, parsed, values, store, render, csrf_input) -> None:
    identifier = values.get("diagnostic_id", [""])[0]
    try:
        if identifier:
            report = store.get(identifier)
            if report is None:
                handler.send_error(404)
                return
            handler._text(
                json.dumps(report, ensure_ascii=False, indent=2),
                "application/json; charset=utf-8",
                extra_headers={"Cache-Control": "no-store",
                               "Content-Disposition": f'attachment; filename="wps-diagnostic-{identifier}.json"'},
            )
            return
        query, filters, page = _diagnostic_filters(values)
        rows = store.page(filters, page)
    except (OSError, sqlite3.Error) as exc:
        _log_diagnostic_read_failure(exc)
        handler._text("排版诊断暂时无法读取", "text/plain; charset=utf-8", status=503,
                      extra_headers={"Cache-Control": "no-store"})
        return
    handler._text(
        render(rows=rows[:30], has_next=len(rows) > 30, filters=query, page=page,
               csrf_input=csrf_input(handler._admin_csrf_token(parsed))),
        "text/html; charset=utf-8",
        extra_headers={"Cache-Control": "no-store"},
    )


def handle_tasks(
    handler, parsed, *, require_admin, wps_connect, wps_lock, csrf_input, render_page,
    now_func=None, diagnostic_store=None, render_diagnostics=None,
) -> None:
    """Render the server-paged read-only WPS formatting task page."""
    if not require_admin(parsed):
        return
    filters = _filters(parsed)
    values = parse_qs(parsed.query, keep_blank_values=True)
    if diagnostic_store is not None and values.get("view") == ["diagnostics"]:
        _handle_diagnostics(handler, parsed, values, diagnostic_store, render_diagnostics, csrf_input)
        return
    request_id = str((values.get("request_id") or [""])[0]).strip()[:160]
    if request_id:
        detail = format_request_detail(request_id, connect_func=wps_connect, sql_lock=wps_lock)
        if not detail:
            handler.send_error(404)
            return
        if diagnostic_store is not None:
            try:
                detail["diagnostic"] = diagnostic_store.for_task(detail)
            except (OSError, sqlite3.Error) as exc:
                _log_diagnostic_read_failure(exc)
                detail["diagnostic_unavailable"] = True
        handler._text(
            render_page(detail=detail, result=None, filters=filters, csrf_input=csrf_input(handler._admin_csrf_token(parsed)), drawer=(values.get("drawer") or [""])[0] == "1"),
            "text/html; charset=utf-8",
            extra_headers={"Cache-Control": "no-store"},
        )
        return
    result = list_format_requests(
        connect_func=wps_connect,
        sql_lock=wps_lock,
        query=filters["q"],
        status=filters["status"],
        command=filters["command"],
        version=filters["version"],
        user_id=filters["user_id"],
        device_id=filters["device_id"],
        source=filters["source"],
        date_range=filters["date_range"],
        start_date=filters["start_date"],
        end_date=filters["end_date"],
        sort=filters["sort"],
        order=filters["order"],
        now=int(now_func()) if now_func is not None else None,
        page=filters["page"],
        page_size=filters["page_size"],
    )
    handler._text(
        render_page(
            result=result,
            filters=_result_filters(filters, result),
            csrf_input=csrf_input(handler._admin_csrf_token(parsed)),
        ),
        "text/html; charset=utf-8",
    )


def handle_user(handler, parsed, user_id: str, *, require_admin, wps_connect, wps_lock, now_func, csrf_input, render_page, mutations_enabled: bool = False) -> None:
    if not require_admin(parsed):
        return
    values = parse_qs(parsed.query, keep_blank_values=True)
    device_id = str((values.get("device_id") or [""])[0]).strip()[:120]
    detail = user_detail(user_id, connect_func=wps_connect, sql_lock=wps_lock, now=int(now_func()), device_id=device_id)
    if not detail:
        handler.send_error(404)
        return
    tab = values.get("tab", ["overview"])[0]
    if tab in {"logs", "security"}:
        tab = "manage"
    if tab not in {"overview", "devices", "tasks", "manage"}:
        tab = "overview"
    drawer = values.get("drawer", [""])[0] == "1"
    filters = _filters(parsed)
    result = None
    audit_result = None
    if tab == "devices":
        result = list_devices(
            connect_func=wps_connect,
            sql_lock=wps_lock,
            now=int(now_func()),
            user_id=user_id,
            page=filters["page"],
            page_size=filters["page_size"],
        )
    elif tab == "manage":
        audit_result = list_admin_audit_logs(
            user_id,
            connect_func=wps_connect,
            sql_lock=wps_lock,
            page=filters["page"],
            page_size=filters["page_size"],
        )
        filters = _result_filters(filters, audit_result)
    if result is not None:
        filters = _result_filters(filters, result)
    handler._text(
        render_page(
            detail=detail,
            tab=tab,
            result=result,
            audit_result=audit_result,
            filters=filters,
            csrf_input=csrf_input(handler._admin_csrf_token(parsed)),
            mutations_enabled=mutations_enabled,
            drawer=drawer,
        ),
        "text/html; charset=utf-8",
    )


def handle_user_status(handler, parsed, user_id: str, *, require_admin_post, **_unused) -> None:
    """Retired WPS account/device write path: permanently refuse changes."""
    if not require_admin_post(parsed):
        return
    _mutation_disabled(handler)


def handle_device_status(handler, parsed, device_id: str, *, require_admin_post, **_unused) -> None:
    """Retired WPS account/device write path: permanently refuse changes."""
    if not require_admin_post(parsed):
        return
    _mutation_disabled(handler)


def handle_user_password_reset(handler, parsed, user_id: str, *, require_admin_post, **_unused) -> None:
    """Retired WPS account/device write path: permanently refuse changes."""
    if not require_admin_post(parsed):
        return
    _mutation_disabled(handler)


def handle_user_notification(handler, parsed, user_id: str, *, require_admin_post, **_unused) -> None:
    """Retired WPS account/device write path: permanently refuse changes."""
    if not require_admin_post(parsed):
        return
    _mutation_disabled(handler)


def handle_user_delete(handler, parsed, user_id: str, *, require_admin_post, **_unused) -> None:
    """Retired WPS account/device write path: permanently refuse changes."""
    if not require_admin_post(parsed):
        return
    _mutation_disabled(handler)
