from __future__ import annotations

import logging
import sqlite3
import tempfile
import threading
from collections import OrderedDict
from pathlib import Path

import pytest

from docxtool.web.rate_limits import (
    allow,
    auth_rate_allow,
    ban_ip,
    banned_ips,
    ip_activity,
    ip_upload_count,
    is_ip_banned,
    limit_settings,
    save_limit_settings,
    settings_get,
    settings_set,
    unban_ip,
    upload_limit_exceeded,
)


def _connect_factory(path: Path):
    def connect() -> sqlite3.Connection:
        conn = sqlite3.connect(path)
        conn.row_factory = sqlite3.Row
        return conn

    return connect


def _init_db(connect) -> None:
    conn = connect()
    conn.executescript(
        """
        CREATE TABLE settings(key TEXT PRIMARY KEY, value TEXT NOT NULL);
        CREATE TABLE banned_ips(ip TEXT PRIMARY KEY, reason TEXT, created_at TEXT);
        CREATE TABLE tasks(
            id TEXT PRIMARY KEY,
            ip TEXT,
            filename TEXT,
            status TEXT,
            created_at TEXT,
            done_at TEXT
        );
        """
    )
    conn.commit()
    conn.close()


@pytest.fixture()
def db_tools():
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "stats.db"
        connect = _connect_factory(path)
        _init_db(connect)
        yield connect, threading.Lock()


def test_allow_uses_time_window() -> None:
    rate_limit: dict[str, float] = {}
    lock = threading.Lock()

    assert allow("203.0.113.8", rate_limit=rate_limit, rate_lock=lock, rate_window=2, now=10)
    assert not allow("203.0.113.8", rate_limit=rate_limit, rate_lock=lock, rate_window=2, now=11)
    assert allow("203.0.113.8", rate_limit=rate_limit, rate_lock=lock, rate_window=2, now=13)


def test_allow_evicts_oldest_bucket_and_keeps_the_configured_capacity() -> None:
    rate_limit: dict[str, float] = {}
    lock = threading.Lock()

    for index in range(5):
        assert allow(
            f"203.0.113.{index}", rate_limit=rate_limit, rate_lock=lock,
            rate_window=0, now=100 + index, max_buckets=3,
        )

    assert list(rate_limit) == ["203.0.113.2", "203.0.113.3", "203.0.113.4"]


def test_auth_rate_allow_prunes_window_and_old_buckets() -> None:
    buckets: OrderedDict[str, list[float]] = OrderedDict()
    lock = threading.Lock()

    assert auth_rate_allow("login", "user", 10, 2, auth_rate_limit=buckets, rate_lock=lock, now=100) == (True, 0)
    assert auth_rate_allow("login", "user", 10, 2, auth_rate_limit=buckets, rate_lock=lock, now=101) == (True, 0)
    allowed, retry = auth_rate_allow("login", "user", 10, 2, auth_rate_limit=buckets, rate_lock=lock, now=102)
    assert not allowed
    assert retry == 8
    assert auth_rate_allow("login", "user", 10, 2, auth_rate_limit=buckets, rate_lock=lock, now=111) == (True, 0)


def test_auth_rate_allow_caps_lru_buckets_without_refreshing_denied_entries() -> None:
    buckets: OrderedDict[str, list[float]] = OrderedDict()
    lock = threading.Lock()

    for index in range(3):
        assert auth_rate_allow(
            "login", f"user-{index}", 100, 1,
            auth_rate_limit=buckets, rate_lock=lock, now=10 + index, max_buckets=3,
        ) == (True, 0)
    assert auth_rate_allow(
        "login", "user-0", 100, 1,
        auth_rate_limit=buckets, rate_lock=lock, now=13, max_buckets=3,
    )[0] is False
    assert auth_rate_allow(
        "login", "user-3", 100, 1,
        auth_rate_limit=buckets, rate_lock=lock, now=14, max_buckets=3,
    ) == (True, 0)

    assert list(buckets) == ["login:user-1", "login:user-2", "login:user-3"]
    assert auth_rate_allow(
        "login", "user-4", 100, 1,
        auth_rate_limit=buckets, rate_lock=lock, now=15, max_buckets=0,
    ) == (True, 0)
    assert len(buckets) == 1


def test_settings_and_upload_limit_are_persisted(db_tools) -> None:
    connect, lock = db_tools

    assert settings_get("missing", "fallback", connect=connect, sql_lock=lock) == "fallback"
    settings_set("custom", "value", connect=connect, sql_lock=lock)
    assert settings_get("custom", "", connect=connect, sql_lock=lock) == "value"

    assert limit_settings(connect=connect, sql_lock=lock, default_window_seconds=3600, default_count=10) == {
        "enabled": False,
        "window_seconds": 3600,
        "count": 10,
    }
    save_limit_settings(True, 1800, 2, connect=connect, sql_lock=lock)
    assert limit_settings(connect=connect, sql_lock=lock, default_window_seconds=3600, default_count=10) == {
        "enabled": True,
        "window_seconds": 1800,
        "count": 2,
    }


def test_invalid_persisted_upload_limit_values_log_safe_fallbacks(db_tools, caplog) -> None:
    connect, lock = db_tools
    settings_set("upload_limit_window_seconds", "private-window-value", connect=connect, sql_lock=lock)
    settings_set("upload_limit_count", "private-count-value", connect=connect, sql_lock=lock)

    with caplog.at_level(logging.DEBUG, logger="docx_tool.web.rate_limits"):
        result = limit_settings(
            connect=connect,
            sql_lock=lock,
            default_window_seconds=3600,
            default_count=10,
        )

    assert result == {"enabled": False, "window_seconds": 3600, "count": 10}
    failures = [record for record in caplog.records if getattr(record, "event", "") == "web.rate_limit.settings.invalid"]
    assert {record.stage for record in failures} == {"window_seconds", "count"}
    assert all(record.error_type == "ValueError" for record in failures)
    assert "private-window-value" not in caplog.text
    assert "private-count-value" not in caplog.text


def test_ban_unban_and_activity_queries(db_tools) -> None:
    connect, lock = db_tools
    conn = connect()
    conn.executemany(
        "INSERT INTO tasks(id, ip, filename, status, created_at, done_at) VALUES(?,?,?,?,?,?)",
        [
            ("t1", "203.0.113.8", "a.docx", "done", "2026-01-01 10:00:00", "2026-01-01 10:01:00"),
            ("t2", "203.0.113.8", "b.docx", "error", "2026-01-01 11:00:00", "2026-01-01 11:01:00"),
            ("t3", "198.51.100.2", "c.docx", "done", "2026-01-01 12:00:00", "2026-01-01 12:01:00"),
        ],
    )
    conn.commit()
    conn.close()

    assert not is_ip_banned("203.0.113.8", connect=connect, sql_lock=lock)
    ban_ip("203.0.113.8", "manual test", connect=connect, sql_lock=lock)
    assert is_ip_banned("203.0.113.8", connect=connect, sql_lock=lock)
    assert banned_ips(connect=connect, sql_lock=lock)[0]["reason"] == "manual test"
    with pytest.raises(ValueError):
        ban_ip("not-an-ip", connect=connect, sql_lock=lock)

    assert [row["filename"] for row in ip_activity("203.0.113.8", connect=connect, sql_lock=lock)] == ["b.docx", "a.docx"]
    assert ip_upload_count("203.0.113.8", connect=connect, sql_lock=lock) == 2

    unban_ip("203.0.113.8", connect=connect, sql_lock=lock)
    assert not is_ip_banned("203.0.113.8", connect=connect, sql_lock=lock)


def test_upload_limit_exceeded_respects_enabled_flag(db_tools) -> None:
    connect, lock = db_tools
    conn = connect()
    conn.executemany(
        "INSERT INTO tasks(id, ip, filename, status, created_at, done_at) VALUES(?,?,?,?,datetime('now','localtime'),datetime('now','localtime'))",
        [
            ("t1", "203.0.113.8", "a.docx", "done"),
            ("t2", "203.0.113.8", "b.docx", "done"),
        ],
    )
    conn.commit()
    conn.close()

    assert not upload_limit_exceeded(
        "203.0.113.8",
        connect=connect,
        sql_lock=lock,
        default_window_seconds=3600,
        default_count=1,
    )
    save_limit_settings(True, 3600, 1, connect=connect, sql_lock=lock)
    assert upload_limit_exceeded(
        "203.0.113.8",
        connect=connect,
        sql_lock=lock,
        default_window_seconds=3600,
        default_count=1,
    )
