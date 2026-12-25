"""Independent anonymous Web visit and WPS device growth queries for admin pages."""

from __future__ import annotations

from collections.abc import Callable
from datetime import date, datetime, time, timedelta

from docxtool.web.page_visits import get_page_visit_stats


_RANGE_DAYS = {"7d": 7, "30d": 30, "90d": 90}
_SORT_COLUMNS = {"date": "date", "page_views": "page_views", "wps_new": "wps_new"}


def _iso_date(value: object) -> str:
    text = str(value or "").strip()
    if len(text) != 10:
        return ""
    try:
        return date.fromisoformat(text).isoformat()
    except ValueError:
        return ""


def growth_window(
    *,
    range_name: object = "30d",
    start_date: object = "",
    end_date: object = "",
    now: int | None = None,
) -> tuple[str, str, str]:
    """Normalize a supported quick range or custom local-calendar date window."""
    normalized_range = str(range_name or "30d").strip().lower()
    if normalized_range not in _RANGE_DAYS:
        normalized_range = "30d"
    today = datetime.fromtimestamp(int(now) if now is not None else datetime.now().timestamp()).date()
    start = _iso_date(start_date)
    end = _iso_date(end_date)
    if start or end:
        start_day = date.fromisoformat(start) if start else today - timedelta(days=_RANGE_DAYS[normalized_range] - 1)
        end_day = date.fromisoformat(end) if end else today
        if start_day > end_day:
            start_day, end_day = end_day, start_day
        return normalized_range, start_day.isoformat(), end_day.isoformat()
    end_day = today
    start_day = end_day - timedelta(days=_RANGE_DAYS[normalized_range] - 1)
    return normalized_range, start_day.isoformat(), end_day.isoformat()


def _query_source(
    *,
    connect: Callable,
    lock,
    table: str,
    where: str,
    start_date: str,
    end_date: str,
) -> tuple[int, dict[str, int]]:
    # Preserve local-calendar boundaries, including 23/25-hour DST days.
    start_epoch = int(datetime.combine(date.fromisoformat(start_date), time.min).timestamp())
    end_epoch = int(datetime.combine(date.fromisoformat(end_date) + timedelta(days=1), time.min).timestamp())
    with lock:
        conn = connect()
        try:
            if table == "wps_devices" and not conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='wps_device_credentials'"
            ).fetchone():
                # Read-only compatibility for historic v6 databases before
                # normal startup migration; never create tables in statistics.
                where = " WHERE machine_code<>''"
            timestamp_col = 'first_seen_at' if table == 'wps_machine_registry' else 'created_at'
            total = int(conn.execute(f"SELECT COUNT(*) FROM {table}{where}").fetchone()[0])
            rows = conn.execute(
                f"""SELECT date({timestamp_col},'unixepoch','localtime') AS date,COUNT(*) AS count
                    FROM {table}{where}
                    AND {timestamp_col}>=?
                    AND {timestamp_col}<?
                    GROUP BY date({timestamp_col},'unixepoch','localtime')""",
                (start_epoch, end_epoch),
            ).fetchall()
        finally:
            conn.close()
    return total, {str(row["date"]): int(row["count"] or 0) for row in rows}


def get_growth_data(
    *,
    web_connect: Callable,
    web_lock,
    wps_connect: Callable,
    wps_lock,
    range_name: object = "30d",
    start_date: object = "",
    end_date: object = "",
    sort: object = "date",
    order: object = "asc",
    now: int | None = None,
) -> dict:
    """Query each product database independently, then merge daily counts in memory."""
    current_time = int(now) if now is not None else int(datetime.now().timestamp())
    normalized_range, start, end = growth_window(
        range_name=range_name,
        start_date=start_date,
        end_date=end_date,
        now=current_time,
    )
    visits = get_page_visit_stats(
        connect=web_connect,
        sql_lock=web_lock,
        now=current_time,
        start_date=start,
        end_date=end,
    )
    safe_sort = str(sort or "date").strip()
    if safe_sort not in _SORT_COLUMNS:
        safe_sort = "date"
    safe_order = "DESC" if str(order or "asc").strip().lower() == "desc" else "ASC"
    # Canonical metrics refer only to the new machine registry. Historical
    # accounts/devices remain available to read-only archive queries.
    with wps_lock:
        conn = wps_connect()
        try:
            has_registry = bool(conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='wps_machine_registry'"
            ).fetchone())
            if has_registry:
                identity_rows = conn.execute(
                    """SELECT machine_code,first_seen_at FROM wps_machine_registry"""
                ).fetchall()
            else:
                identity_rows = None
        finally:
            conn.close()
    if identity_rows is None:
        # Historic pre-v10 databases may lack this table; the canonical
        # machine metric must then be zero, never a legacy account count.
        wps_total, wps_counts = 0, {}
    else:
        wps_total = len(identity_rows)
        wps_counts = {}
        for identity in identity_rows:
            day = datetime.fromtimestamp(int(identity["first_seen_at"])).date().isoformat()
            if start <= day <= end:
                wps_counts[day] = wps_counts.get(day, 0) + 1
    first = date.fromisoformat(start)
    last = date.fromisoformat(end)
    daily = []
    current = first
    while current <= last:
        key = current.isoformat()
        daily.append({
            "date": key,
            "page_views": visits["daily_counts"].get(key, 0),
            "wps_new": wps_counts.get(key, 0),
        })
        current += timedelta(days=1)
    sort_key = _SORT_COLUMNS[safe_sort]
    daily.sort(key=lambda row: (row[sort_key], row["date"]), reverse=safe_order == "DESC")
    return {
        "range": normalized_range,
        "start_date": start,
        "end_date": end,
        "page_views_total": visits["total"],
        "page_views_today": visits["today"],
        "page_views_7d": visits["last_7_days"],
        "page_views_30d": visits["last_30_days"],
        "wps_total": wps_total,
        "wps_new": sum(wps_counts.values()),
        "daily": daily,
        "sort": safe_sort,
        "order": safe_order.lower(),
    }
