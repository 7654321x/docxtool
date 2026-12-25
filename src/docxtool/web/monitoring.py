"""Shared statistics query normalization and pagination helpers."""

from __future__ import annotations

from datetime import date
from urllib.parse import parse_qs

DEFAULT_MONITOR_PAGE_SIZE = 50
MAX_MONITOR_PAGE_SIZE = 100


def first_query_value(values: dict, key: str, default: object = "") -> object:
    """传入查询参数字典和键名，返回该键第一个值或默认值。"""
    raw = values.get(key, default) if values else default
    if isinstance(raw, list):
        return raw[0] if raw else default
    return raw


def clamp_int(
    value: object,
    default: int,
    min_value: int = 1,
    max_value: int = MAX_MONITOR_PAGE_SIZE,
) -> int:
    """传入任意值和整数边界，返回限制在范围内的整数。"""
    try:
        n = int(value)
    except (TypeError, ValueError):
        n = default
    return max(min_value, min(max_value, n))


def normalize_monitor_query(values: dict | None = None) -> dict[str, object]:
    """传入 parse_qs 风格字典，返回监控页分页和任务筛选配置。"""
    values = values or {}
    recent_page_value = first_query_value(values, "page", first_query_value(values, "recent_page", 1))
    recent_size_value = first_query_value(
        values, "page_size", first_query_value(values, "recent_size", DEFAULT_MONITOR_PAGE_SIZE)
    )
    mode = str(first_query_value(values, "format_mode", "") or "").strip().lower()
    date_range = str(first_query_value(values, "date_range", "") or "").strip().lower()
    if date_range not in {"today", "7d", "30d"}:
        date_range = ""
    start_date = _iso_date(first_query_value(values, "start_date", ""))
    end_date = _iso_date(first_query_value(values, "end_date", ""))
    sort = str(first_query_value(values, "sort", "created_at") or "created_at").strip()[:32]
    ip_sort = str(first_query_value(values, "ip_sort", "last") or "last").strip()[:20]
    order = str(first_query_value(values, "order", "desc") or "desc").strip().lower()
    if order not in {"asc", "desc"}:
        order = "desc"
    task_status = str(first_query_value(values, "status", first_query_value(values, "task_status", "")) or "").strip()[:20]
    ip_status = str(first_query_value(values, "ip_status", "") or "").strip().lower()
    if ip_status not in {"banned", "normal"}:
        ip_status = ""
    return {
        "recent_page": clamp_int(recent_page_value, 1),
        "recent_size": clamp_int(
            recent_size_value,
            DEFAULT_MONITOR_PAGE_SIZE,
        ),
        "ip_page": clamp_int(first_query_value(values, "ip_page", 1), 1),
        "ip_size": clamp_int(
            first_query_value(values, "ip_size", DEFAULT_MONITOR_PAGE_SIZE),
            DEFAULT_MONITOR_PAGE_SIZE,
        ),
        "task_q": str(first_query_value(values, "q", first_query_value(values, "task_q", "")) or "").strip()[:80],
        "task_status": task_status,
        "task_format_mode": mode if mode in {"official", "paper", "unrecorded"} else "",
        "date_range": date_range,
        "start_date": start_date,
        "end_date": end_date,
        "sort": sort,
        "order": order,
        "ip_q": str(first_query_value(values, "q", first_query_value(values, "ip_q", "")) or "").strip()[:80],
        "ip_status": ip_status,
        "ip_sort": ip_sort,
    }


def _iso_date(value: object) -> str:
    text = str(value or "").strip()
    if len(text) != 10:
        return ""
    try:
        date.fromisoformat(text)
    except ValueError:
        return ""
    return text


def monitor_query_from(parsed) -> dict[str, int]:
    """传入 urlparse 结果，返回归一化后的分页、筛选和排序查询。"""
    return normalize_monitor_query(parse_qs(parsed.query))


def where_sql(clauses) -> str:
    """传入 SQL 条件片段列表，返回可拼接的 WHERE 子句。"""
    return " WHERE " + " AND ".join(clauses) if clauses else ""


def page_count(total: int, size: int) -> int:
    """传入总数和每页数量，返回至少为 1 的页数。"""
    return max(1, (int(total) + int(size) - 1) // int(size))
