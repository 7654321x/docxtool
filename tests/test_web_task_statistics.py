from __future__ import annotations

import sqlite3
import threading
from pathlib import Path
from urllib.parse import parse_qs

from docxtool.web.admin_workspace_page import render_admin_home_page
from docxtool.web.database_schema import initialize_web_database
from docxtool.web.monitoring import normalize_monitor_query, page_count
from docxtool.web.task_records import record_task_queued
from docxtool.web.task_statistics import get_admin_task_detail, get_task_statistics, log_task_result


def _connect_factory(db_path: Path):
    """传入数据库路径，返回测试用 SQLite 连接工厂。"""

    def connect():
        """无需传入数据，返回带 Row 工厂的 SQLite 连接。"""
        conn = sqlite3.connect(db_path)
        conn.row_factory = sqlite3.Row
        return conn

    return connect


def _empty_seed(_conn: sqlite3.Connection) -> None:
    """传入初始化连接，测试统计模块时不写默认模板并返回 None。"""
    return None


def _init_stats_db(tmp_path: Path):
    """传入 pytest 临时目录，返回已初始化的连接工厂和线程锁。"""
    db_path = tmp_path / "stats.db"
    connect = _connect_factory(db_path)
    lock = threading.Lock()
    initialize_web_database(connect, lock, _empty_seed)
    return connect, lock


def _log_sample_task(connect, lock, task_id: str, ip: str, filename: str, status: str = "done") -> None:
    """传入连接工厂、锁和任务字段，写入一条测试统计记录。"""
    log_task_result(
        task_id,
        ip,
        "ua",
        filename,
        1024,
        "NORMAL",
        3,
        1,
        2,
        1200,
        status,
        "err" if status != "done" else "",
        connect=connect,
        sql_lock=lock,
        now_func=lambda: "2026-08-02 01:00:00",
    )


def test_log_task_result_updates_task_row_and_daily_stats(tmp_path: Path) -> None:
    connect, lock = _init_stats_db(tmp_path)

    log_task_result(
        "task-a",
        "203.0.113.7",
        "ua",
        "a.docx",
        2048,
        "NORMAL",
        8,
        2,
        6,
        2500,
        "done",
        "",
        "task-a.log",
        "logs/task-a.log",
        "outputs",
        "a_out.docx",
        "outputs/a_out.docx",
        "{}",
        "preset-a",
        "",
        "",
        connect=connect,
        sql_lock=lock,
        now_func=lambda: "2026-08-02 01:02:03",
    )

    conn = connect()
    try:
        task = conn.execute("SELECT * FROM tasks WHERE id='task-a'").fetchone()
        day = conn.execute("SELECT * FROM daily_stats WHERE date='2026-08-02'").fetchone()
    finally:
        conn.close()

    assert task["status"] == "done"
    assert task["log_filename"] == "task-a.log"
    assert task["safe_download_filename"] == "a_out.docx"
    assert task["processing_options"] == "{}"
    assert task["preset_id"] == "preset-a"
    assert dict(day) == {
        "date": "2026-08-02",
        "total": 1,
        "done": 1,
        "error": 0,
        "total_bytes": 2048,
        "total_ms": 2500,
        "unique_ips": 1,
    }


def test_daily_statistics_failure_does_not_rollback_business_result(tmp_path: Path) -> None:
    connect, lock = _init_stats_db(tmp_path)
    with connect() as conn:
        conn.execute("CREATE TRIGGER reject_stats BEFORE INSERT ON daily_stats "
                     "BEGIN SELECT RAISE(ABORT, 'statistics unavailable'); END")
    _log_sample_task(connect, lock, "durable", "203.0.113.7", "a.docx")
    with connect() as conn:
        assert conn.execute("SELECT status FROM tasks WHERE id='durable'").fetchone()[0] == "done"
        assert conn.execute("SELECT COUNT(*) FROM daily_stats").fetchone()[0] == 0


def test_get_task_statistics_returns_monitor_counts_and_top_ips(tmp_path: Path) -> None:
    connect, lock = _init_stats_db(tmp_path)
    _log_sample_task(connect, lock, "t1", "203.0.113.8", "old.docx", "done")
    _log_sample_task(connect, lock, "t2", "203.0.113.8", "new.docx", "failed")
    _log_sample_task(connect, lock, "t3", "198.51.100.2", "other.docx", "done")

    stats = get_task_statistics(
        {"recent_size": 2, "recent_page": 1, "ip_size": 10, "ip_page": 1},
        connect=connect,
        sql_lock=lock,
        normalize_query=normalize_monitor_query,
        page_count=page_count,
    )

    top = {row["ip"]: row for row in stats["top_ips"]}
    assert stats["total"] == 3
    assert stats["done"] == 2
    assert stats["error"] == 1
    assert stats["unique_ips"] == 2
    assert stats["recent_pages"] == 2
    assert [row["filename"] for row in stats["recent"]] == ["other.docx", "new.docx"]
    assert top["203.0.113.8"]["c"] == 2
    assert top["203.0.113.8"]["done"] == 1
    assert top["203.0.113.8"]["error"] == 1
    assert top["203.0.113.8"]["last_filename"] == "new.docx"

    conn = connect()
    try:
        conn.execute("INSERT INTO banned_ips(ip,reason) VALUES(?,?)", ("203.0.113.8", "test"))
        conn.commit()
    finally:
        conn.close()
    banned = get_task_statistics(
        {"ip_status": "banned", "ip_sort": "failed", "start_date": "2026-08-02", "end_date": "2026-08-02", "ip_size": 20},
        connect=connect,
        sql_lock=lock,
        normalize_query=normalize_monitor_query,
        page_count=page_count,
    )
    normal = get_task_statistics(
        {"ip_status": "normal", "ip_size": 20},
        connect=connect,
        sql_lock=lock,
        normalize_query=normalize_monitor_query,
        page_count=page_count,
    )
    assert [row["ip"] for row in banned["top_ips"]] == ["203.0.113.8"]
    assert [row["ip"] for row in normal["top_ips"]] == ["198.51.100.2"]


def test_get_task_statistics_clamps_pages_for_empty_database(tmp_path: Path) -> None:
    connect, lock = _init_stats_db(tmp_path)

    stats = get_task_statistics(
        {"recent_page": 99, "ip_page": 99},
        connect=connect,
        sql_lock=lock,
        normalize_query=normalize_monitor_query,
        page_count=page_count,
    )

    assert stats["total"] == 0
    assert stats["recent_page"] == 1
    assert stats["ip_page"] == 1
    assert stats["recent"] == []
    assert stats["top_ips"] == []


def test_get_task_statistics_filters_web_task_and_log_results_without_sql_guessing(tmp_path: Path) -> None:
    connect, lock = _init_stats_db(tmp_path)
    _log_sample_task(connect, lock, "task-report", "203.0.113.8", "report.docx", "done")
    _log_sample_task(connect, lock, "task-other", "203.0.113.9", "other.docx", "failed")

    stats = get_task_statistics(
        {"task_q": "report", "task_status": "done", "recent_size": 20, "ip_size": 20},
        connect=connect,
        sql_lock=lock,
        normalize_query=normalize_monitor_query,
        page_count=page_count,
    )

    assert stats["total"] == 1
    assert stats["done"] == 1
    assert stats["error"] == 0
    assert [row["id"] for row in stats["recent"]] == ["task-report"]
    assert stats["query"]["task_q"] == "report"
    assert stats["query"]["task_status"] == "done"


def test_admin_task_identity_is_persisted_searchable_and_returned_in_detail(tmp_path: Path) -> None:
    connect, lock = _init_stats_db(tmp_path)
    record_task_queued(
        "web-task",
        "203.0.113.88",
        "ua",
        "web.docx",
        owner_id="anonymous-user",
        web_device_id="device_1234567890",
        connect=connect,
        sql_lock=lock,
        now_func=lambda: "2026-12-01 09:00:00",
        safe_download_filename=lambda name: name,
    )
    _log_sample_task(connect, lock, "web-task", "203.0.113.88", "web.docx", "done")
    conn = connect()
    try:
        conn.execute("UPDATE tasks SET client_ip='', ip_location=? WHERE id='web-task'", ("中国 · 广东省 · 深圳市",))
        conn.commit()
    finally:
        conn.close()

    detail = get_admin_task_detail("web-task", connect=connect, sql_lock=lock)
    assert detail["client_ip"] == "203.0.113.88"
    assert detail["web_device_id"] == "device_1234567890"
    assert detail["ip_location"] == "中国 · 广东省 · 深圳市"

    for search in ("203.0.113.88", "device_1234567890", "深圳市"):
        stats = get_task_statistics(
            {"task_q": search, "recent_size": 20, "ip_size": 20},
            connect=connect,
            sql_lock=lock,
            normalize_query=normalize_monitor_query,
            page_count=page_count,
        )
        assert [row["id"] for row in stats["recent"]] == ["web-task"]


def test_web_format_mode_filter_includes_history_as_unrecorded_and_sort_is_allowlisted(tmp_path: Path) -> None:
    connect, lock = _init_stats_db(tmp_path)
    _log_sample_task(connect, lock, "official-task", "203.0.113.8", "official.docx", "done")
    _log_sample_task(connect, lock, "paper-task", "203.0.113.9", "paper.docx", "done")
    _log_sample_task(connect, lock, "legacy-task", "203.0.113.10", "legacy.docx", "done")
    conn = connect()
    try:
        conn.execute("UPDATE tasks SET format_mode='official' WHERE id='official-task'")
        conn.execute("UPDATE tasks SET format_mode='paper' WHERE id='paper-task'")
        conn.commit()
    finally:
        conn.close()

    def query(**params):
        return get_task_statistics(
            {"recent_size": 20, "ip_size": 20, **params},
            connect=connect,
            sql_lock=lock,
            normalize_query=normalize_monitor_query,
            page_count=page_count,
        )

    official = query(format_mode="official")
    paper = query(format_mode="paper")
    legacy = query(format_mode="unrecorded")
    unsafe_sort = query(sort="created_at DESC; DROP TABLE tasks", ip_sort="last; DROP TABLE banned_ips")

    assert [row["id"] for row in official["recent"]] == ["official-task"]
    assert [row["id"] for row in paper["recent"]] == ["paper-task"]
    assert [row["id"] for row in legacy["recent"]] == ["legacy-task"]
    assert len(unsafe_sort["recent"]) == 3
    conn = connect()
    try:
        assert conn.execute("SELECT COUNT(*) FROM tasks").fetchone()[0] == 3
        assert conn.execute("SELECT COUNT(*) FROM banned_ips").fetchone()[0] == 0
    finally:
        conn.close()


def test_admin_metrics_link_to_same_day_and_status_groups(tmp_path: Path) -> None:
    connect, lock = _init_stats_db(tmp_path)
    failures = {"error", "timeout", "failed", "expired", "interrupted"}
    for status in [*failures, "processing", "done"]:
        _log_sample_task(connect, lock, status, "198.51.100.1", "test.docx", status)
    _log_sample_task(connect, lock, "old", "198.51.100.2", "old.docx", "error")
    conn = connect()
    try:
        assert conn.execute("SELECT SUM(error) FROM daily_stats").fetchone()[0] == 6
        conn.execute("UPDATE tasks SET created_at=datetime('now','localtime')")
        conn.execute("UPDATE tasks SET created_at=datetime('now','localtime','-1 day') WHERE id='old'")
        conn.commit()
    finally:
        conn.close()
    html = render_admin_home_page(
        web_summary={"today_total": 7, "failed_today": 5, "processing": 1},
        wps_summary={}, readiness={"ok": True}, csrf_input="",
    )
    for query, expected in [
        ("date_range=today", failures | {"processing", "done"}),
        ("status=processing", {"processing"}),
        ("status=errors&date_range=today", failures),
        ("status=error&date_range=today", {"error"}),
    ]:
        if not query.startswith("status=error&"):
            assert f'href="/admin/web/tasks?{query}"' in html
        data = get_task_statistics(
            parse_qs(query), connect=connect, sql_lock=lock, normalize_query=normalize_monitor_query,
            page_count=page_count,
        )
        assert {row["id"] for row in data["recent"]} == expected
        assert data["trend"][-1]["error"] == 5
        assert max(item["error"] for item in data["top_ips"]) == 5
