"""Daily anonymous public-page visit aggregates in the Web database."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta
import sqlite3
from threading import Lock
from typing import TypedDict

from docxtool.web.frontend_pages import FRONTEND_PAGE_ROUTES


class PageVisitStats(TypedDict):
    """Fixed calendar-window counts and daily counts for the selected window."""

    total: int
    today: int
    last_7_days: int
    last_30_days: int
    daily_counts: dict[str, int]


def record_page_visit(
    page_path: object,
    *,
    connect: Callable[[], sqlite3.Connection],
    sql_lock: Lock,
    now: int,
) -> None:
    """Count one allowed public-page load; invalid paths raise ValueError, DB errors propagate."""
    if not isinstance(page_path, str) or page_path not in FRONTEND_PAGE_ROUTES:
        raise ValueError("只能记录公开网页的访问")
    today = datetime.fromtimestamp(now).date().isoformat()
    with sql_lock:
        conn = connect()
        try:
            with conn:
                conn.execute(
                    "INSERT INTO web_page_visits_daily(date,views) VALUES(?,1) "
                    "ON CONFLICT(date) DO UPDATE SET views=web_page_visits_daily.views+1",
                    (today,),
                )
        finally:
            conn.close()


def get_page_visit_stats(
    *,
    connect: Callable[[], sqlite3.Connection],
    sql_lock: Lock,
    now: int,
    start_date: str,
    end_date: str,
) -> PageVisitStats:
    """Read PV counts; fixed windows include today and use the server's local calendar."""
    today = datetime.fromtimestamp(now).date()
    today_key = today.isoformat()
    seven_day_start = (today - timedelta(days=6)).isoformat()
    thirty_day_start = (today - timedelta(days=29)).isoformat()
    with sql_lock:
        conn = connect()
        try:
            summary = conn.execute(
                """SELECT COALESCE(SUM(views),0) AS total,
                    COALESCE(SUM(CASE WHEN date=? THEN views ELSE 0 END),0) AS today,
                    COALESCE(SUM(CASE WHEN date BETWEEN ? AND ? THEN views ELSE 0 END),0) AS last_7_days,
                    COALESCE(SUM(CASE WHEN date BETWEEN ? AND ? THEN views ELSE 0 END),0) AS last_30_days
                    FROM web_page_visits_daily""",
                (today_key, seven_day_start, today_key, thirty_day_start, today_key),
            ).fetchone()
            daily = conn.execute(
                "SELECT date,views FROM web_page_visits_daily WHERE date BETWEEN ? AND ?",
                (start_date, end_date),
            ).fetchall()
        finally:
            conn.close()
    return {
        "total": int(summary["total"]),
        "today": int(summary["today"]),
        "last_7_days": int(summary["last_7_days"]),
        "last_30_days": int(summary["last_30_days"]),
        "daily_counts": {str(row["date"]): int(row["views"]) for row in daily},
    }
