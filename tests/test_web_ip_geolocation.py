from __future__ import annotations

import json
import logging
import sqlite3
import threading
from pathlib import Path
from urllib.error import HTTPError

import pytest

from docxtool.web.database_schema import initialize_web_database
from docxtool.web.ip_geolocation import (
    IPGeolocationError,
    IPGeolocationWorker,
    lookup_ip_location,
    main as geolocation_main,
    normalize_public_ip,
)
from docxtool.web.task_records import record_task_queued


def _connect_factory(db_path: Path):
    def connect():
        conn = sqlite3.connect(db_path)
        conn.row_factory = sqlite3.Row
        return conn

    return connect


def _init_db(tmp_path: Path):
    connect = _connect_factory(tmp_path / "ip-location.db")
    lock = threading.Lock()
    initialize_web_database(connect, lock, lambda _conn: None)
    return connect, lock


def _add_task(connect, lock, task_id: str, ip: str) -> None:
    record_task_queued(
        task_id,
        ip,
        "ua",
        "{}.docx".format(task_id),
        connect=connect,
        sql_lock=lock,
        now_func=lambda: "2026-12-01 12:00:00",
        safe_download_filename=lambda name: name,
    )


class _Response:
    status = 200

    def __init__(self, payload):
        self._body = json.dumps(payload, ensure_ascii=False).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return None

    def read(self, _size=-1):
        return self._body


def test_normalize_public_ip_accepts_ipv4_ipv6_and_rejects_private_or_reserved():
    assert normalize_public_ip("8.8.8.8") == "8.8.8.8"
    assert normalize_public_ip("2001:4860:4860::8888") == "2001:4860:4860::8888"
    assert normalize_public_ip("127.0.0.1") == ""
    assert normalize_public_ip("203.0.113.8") == ""
    assert normalize_public_ip("not-an-ip") == ""


def test_lookup_ip_location_uses_https_chinese_json_fields_and_normalizes_response():
    captured = {}

    def opener(request, timeout):
        captured["url"] = request.full_url
        captured["timeout"] = timeout
        captured["accept"] = request.get_header("Accept")
        captured["user_agent"] = request.get_header("User-agent")
        return _Response({
            "success": True,
            "country": "中国",
            "region": "广东省",
            "city": "深圳市",
        })

    result = lookup_ip_location("8.8.8.8", opener=opener)

    assert captured["url"].startswith("https://ipwho.is/8.8.8.8?")
    assert "lang=zh-CN" in captured["url"]
    assert "fields=success%2Cmessage%2Ccountry%2Cregion%2Ccity" in captured["url"]
    assert captured["timeout"] == 3
    assert captured["accept"] == "application/json"
    assert captured["user_agent"] == "OneClickFormat-IP-Geolocation/1.0"
    assert result == {
        "ip": "8.8.8.8",
        "country": "中国",
        "region": "广东省",
        "city": "深圳市",
        "location": "中国 · 广东省 · 深圳市",
    }


def test_lookup_ip_location_supports_ipv6_and_rejects_provider_failure():
    requested = []

    def opener(request, timeout):
        requested.append(request.full_url)
        return _Response({
            "success": False,
            "message": "Reserved range",
        })

    with pytest.raises(IPGeolocationError, match="Reserved range"):
        lookup_ip_location("2001:4860:4860::8888", opener=opener)

    assert requested[0].startswith("https://ipwho.is/2001:4860:4860::8888?")


def test_lookup_ip_location_preserves_retry_after_for_rate_limit():
    def opener(request, timeout):
        raise HTTPError(
            request.full_url,
            429,
            "Too Many Requests",
            {"Retry-After": "3600"},
            None,
        )

    with pytest.raises(IPGeolocationError) as error:
        lookup_ip_location("8.8.8.8", opener=opener)

    assert error.value.retry_after_seconds == 3600
    assert error.value.rate_limited is True


def test_worker_caches_location_and_backfills_existing_tasks(tmp_path: Path):
    connect, lock = _init_db(tmp_path)
    _add_task(connect, lock, "old-task", "8.8.8.8")
    _add_task(connect, lock, "second-task", "8.8.8.8")
    conn = connect()
    try:
        conn.execute("UPDATE tasks SET client_ip='' WHERE id='old-task'")
        conn.commit()
    finally:
        conn.close()

    calls = []

    def lookup(ip):
        calls.append(ip)
        return {
            "ip": ip,
            "country": "美国",
            "region": "加利福尼亚州",
            "city": "圣何塞",
            "location": "美国 · 加利福尼亚州 · 圣何塞",
        }

    worker = IPGeolocationWorker(
        connect=connect,
        sql_lock=lock,
        lookup=lookup,
        now_func=lambda: 1000,
    )

    assert worker.process_ip("8.8.8.8") is True

    conn = connect()
    try:
        rows = conn.execute(
            "SELECT id,ip_location FROM tasks ORDER BY id"
        ).fetchall()
    finally:
        conn.close()

    assert {row["id"]: row["ip_location"] for row in rows} == {
        "old-task": "美国 · 加利福尼亚州 · 圣何塞",
        "second-task": "美国 · 加利福尼亚州 · 圣何塞",
    }

    _add_task(connect, lock, "new-task", "8.8.8.8")
    assert worker.process_ip("8.8.8.8") is True
    assert calls == ["8.8.8.8"]

    conn = connect()
    try:
        cached = conn.execute(
            "SELECT location,fetched_at,retry_after FROM ip_geolocation_cache WHERE ip='8.8.8.8'"
        ).fetchone()
        new_location = conn.execute(
            "SELECT ip_location FROM tasks WHERE id='new-task'"
        ).fetchone()["ip_location"]
    finally:
        conn.close()

    assert cached["location"] == "美国 · 加利福尼亚州 · 圣何塞"
    assert cached["fetched_at"] == 1000
    assert cached["retry_after"] == 0
    assert new_location == "美国 · 加利福尼亚州 · 圣何塞"


def test_worker_failure_cooldown_prevents_repeated_provider_requests(tmp_path: Path):
    connect, lock = _init_db(tmp_path)
    calls = []

    def lookup(ip):
        calls.append(ip)
        raise IPGeolocationError("rate limited", retry_after_seconds=600)

    worker = IPGeolocationWorker(
        connect=connect,
        sql_lock=lock,
        lookup=lookup,
        now_func=lambda: 1000,
    )

    assert worker.process_ip("1.1.1.1") is False
    assert worker.process_ip("1.1.1.1") is False
    assert calls == ["1.1.1.1"]

    conn = connect()
    try:
        cached = conn.execute(
            "SELECT location,fetched_at,retry_after FROM ip_geolocation_cache WHERE ip='1.1.1.1'"
        ).fetchone()
    finally:
        conn.close()

    assert cached["location"] == ""
    assert cached["fetched_at"] == 0
    assert cached["retry_after"] == 1600


def test_worker_schedule_runs_in_background_and_deduplicates_pending_ip(tmp_path: Path):
    connect, lock = _init_db(tmp_path)
    _add_task(connect, lock, "async-task", "8.8.8.8")
    lookup_started = threading.Event()
    finish_lookup = threading.Event()

    def lookup(ip):
        lookup_started.set()
        finish_lookup.wait(timeout=5)
        return {
            "ip": ip,
            "country": "美国",
            "region": "加利福尼亚州",
            "city": "圣何塞",
            "location": "美国 · 加利福尼亚州 · 圣何塞",
        }

    worker = IPGeolocationWorker(connect=connect, sql_lock=lock, lookup=lookup)

    assert worker.schedule("8.8.8.8") is True
    assert lookup_started.wait(timeout=2) is True
    assert worker.schedule("8.8.8.8") is False
    finish_lookup.set()
    worker._queue.join()

    conn = connect()
    try:
        location = conn.execute(
            "SELECT ip_location FROM tasks WHERE id='async-task'"
        ).fetchone()["ip_location"]
    finally:
        conn.close()

    assert location == "美国 · 加利福尼亚州 · 圣何塞"


def test_worker_schedule_logs_queue_full_without_ip_details(tmp_path: Path, caplog):
    connect, lock = _init_db(tmp_path)
    worker = IPGeolocationWorker(connect=connect, sql_lock=lock, queue_size=1)
    worker._queue.put_nowait("already-queued")

    with caplog.at_level(logging.DEBUG, logger="docxtool.web.ip_geolocation"):
        assert worker.schedule("8.8.8.8") is False

    failure = next(
        record for record in caplog.records
        if getattr(record, "event", "") == "web.ip_geolocation.queue.full"
    )
    assert failure.error_type == "Full"
    assert failure.exception_chain == "Full"
    assert "8.8.8.8" not in caplog.text
    assert "already-queued" not in caplog.text


def test_worker_rate_limit_pauses_other_ip_requests(tmp_path: Path):
    connect, lock = _init_db(tmp_path)
    calls = []

    def lookup(ip):
        calls.append(ip)
        raise IPGeolocationError(
            "rate limited",
            retry_after_seconds=600,
            rate_limited=True,
        )

    worker = IPGeolocationWorker(
        connect=connect,
        sql_lock=lock,
        lookup=lookup,
        now_func=lambda: 1000,
    )

    assert worker.process_ip("1.1.1.1") is False
    assert worker.process_ip("8.8.8.8") is False
    assert calls == ["1.1.1.1"]


def test_manual_geolocation_cli_logs_safely_and_does_not_print_exception_text(monkeypatch, caplog, capsys):
    from docxtool.web import ip_geolocation

    def fail_lookup(_ip):
        raise OSError("private provider URL and token")

    monkeypatch.setattr(ip_geolocation, "lookup_ip_location", fail_lookup)
    with caplog.at_level(logging.DEBUG, logger="docx_tool.web.ip_geolocation"):
        assert geolocation_main(["8.8.8.8"]) == 1

    payload = json.loads(capsys.readouterr().out)
    assert payload == {
        "success": False,
        "message": "IP 归属地查询失败",
        "error_type": "OSError",
    }
    failure = next(record for record in caplog.records if getattr(record, "event", "") == "web.ip_geolocation.cli.failed")
    assert failure.error_type == "OSError"
    assert "private provider URL and token" not in caplog.text


def test_worker_does_not_schedule_private_or_reserved_addresses(tmp_path: Path):
    connect, lock = _init_db(tmp_path)
    worker = IPGeolocationWorker(connect=connect, sql_lock=lock)

    assert worker.schedule("127.0.0.1") is False
    assert worker.schedule("203.0.113.7") is False
