from __future__ import annotations

import json
import logging
import sqlite3
import tempfile
import threading
from pathlib import Path

import pytest

from docxtool.web.paper_overlay_store import PaperOverlayVersionConflict, _decode, delete_overlay, sync_overlays, upsert_overlay


OWNER_A = "usr_aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"


def _connect_factory(path: Path):
    def connect():
        conn = sqlite3.connect(path)
        conn.row_factory = sqlite3.Row
        return conn

    return connect


def _validate(template_id: str, overlay: dict):
    assert overlay["template_id"] == template_id


def test_invalid_persisted_overlay_json_is_logged_and_returns_empty_config(caplog):
    with caplog.at_level(logging.DEBUG, logger="docx_tool.web.paper"):
        assert _decode("{", json.loads) == {}

    failure = next(record for record in caplog.records if getattr(record, "event", "") == "web.paper.overlay.decode.failed")
    assert failure.error_type == "JSONDecodeError"
    assert failure.exception_chain == "JSONDecodeError"
    assert "payload_json" not in caplog.text


def test_paper_overlay_sync_is_owner_scoped_and_versioned():
    with tempfile.TemporaryDirectory() as tmp:
        connect = _connect_factory(Path(tmp) / "paper.db")
        lock = threading.Lock()
        first = upsert_overlay(
            OWNER_A, "xizheng", {"template_id": "xizheng", "global_settings": {"margin_top": "3.6cm"}},
            connect=connect, sql_lock=lock, validate_overlay=_validate,
            json_dumps=lambda value: json.dumps(value, ensure_ascii=False), now_func=lambda: "10",
            json_loads=json.loads, base_version=0,
        )
        assert first["version"] == 1
        initial = sync_overlays(OWNER_A, 0, connect=connect, sql_lock=lock, json_loads=json.loads)
        assert initial["full_sync"] is True
        assert initial["changes"][0]["template_id"] == "xizheng"
        updated = upsert_overlay(
            OWNER_A, "xizheng", {"template_id": "xizheng", "global_settings": {"margin_top": "3.7cm"}},
            connect=connect, sql_lock=lock, validate_overlay=_validate,
            json_dumps=lambda value: json.dumps(value, ensure_ascii=False), now_func=lambda: "11",
            json_loads=json.loads, base_version=1,
        )
        assert updated["version"] == 2
        with pytest.raises(PaperOverlayVersionConflict):
            upsert_overlay(
                OWNER_A, "xizheng", {"template_id": "xizheng", "global_settings": {}},
                connect=connect, sql_lock=lock, validate_overlay=_validate,
                json_dumps=lambda value: json.dumps(value), now_func=lambda: "12",
                json_loads=json.loads, base_version=1,
            )
        incremental = sync_overlays(OWNER_A, initial["cursor"], connect=connect, sql_lock=lock, json_loads=json.loads)
        assert any(change["version"] == 2 for change in incremental["changes"])
        deleted = delete_overlay(
            OWNER_A, "xizheng", connect=connect, sql_lock=lock,
            json_dumps=lambda value: json.dumps(value), now_func=lambda: "13",
            json_loads=json.loads, base_version=2,
        )
        assert deleted == {"deleted": True, "template_id": "xizheng", "version": 3, "updated_at": "13"}
        assert delete_overlay(
            OWNER_A, "xizheng", connect=connect, sql_lock=lock,
            json_dumps=lambda value: json.dumps(value), now_func=lambda: "14",
            json_loads=json.loads, base_version=2,
        ) == {"deleted": True, "template_id": "xizheng", "version": 3, "updated_at": "13"}
        with pytest.raises(PaperOverlayVersionConflict):
            upsert_overlay(
                OWNER_A, "xizheng", {"template_id": "xizheng", "global_settings": {"margin_top": "3.8cm"}},
                connect=connect, sql_lock=lock, validate_overlay=_validate,
                json_dumps=lambda value: json.dumps(value), now_func=lambda: "15",
                json_loads=json.loads, base_version=2,
            )
        deleted = sync_overlays(OWNER_A, incremental["cursor"], connect=connect, sql_lock=lock, json_loads=json.loads)
        assert any(change["deleted"] and change["template_id"] == "xizheng" for change in deleted["changes"])
        assert sync_overlays("usr_bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb", 0, connect=connect, sql_lock=lock, json_loads=json.loads)["changes"] == []


def test_delete_tombstone_allows_recreate_only_from_current_version():
    with tempfile.TemporaryDirectory() as tmp:
        connect = _connect_factory(Path(tmp) / "paper.db")
        lock = threading.Lock()
        deleted = delete_overlay(
            OWNER_A,
            "xizheng",
            connect=connect,
            sql_lock=lock,
            json_dumps=lambda value: json.dumps(value),
            now_func=lambda: "20",
            json_loads=json.loads,
            base_version=0,
        )
        assert deleted["version"] == 1
        assert deleted["updated_at"] == "20"
        with pytest.raises(PaperOverlayVersionConflict) as stale:
            upsert_overlay(
                OWNER_A,
                "xizheng",
                {"template_id": "xizheng", "global_settings": {"margin_top": "3.8cm"}},
                connect=connect,
                sql_lock=lock,
                validate_overlay=_validate,
                json_dumps=lambda value: json.dumps(value),
                now_func=lambda: "21",
                json_loads=json.loads,
                base_version=0,
            )
        recreated = upsert_overlay(
            OWNER_A,
            "xizheng",
            {"template_id": "xizheng", "global_settings": {"margin_top": "3.8cm"}},
            connect=connect,
            sql_lock=lock,
            validate_overlay=_validate,
            json_dumps=lambda value: json.dumps(value),
            now_func=lambda: "22",
            json_loads=json.loads,
            base_version=1,
        )
        synced = sync_overlays(OWNER_A, 0, connect=connect, sql_lock=lock, json_loads=json.loads)

    assert stale.value.code == "PAPER_OVERLAY_VERSION_CONFLICT"
    assert recreated["version"] == 2
    assert any(change["operation"] == "delete" and change["version"] == 1 for change in synced["changes"])
    assert any(change["operation"] == "upsert" and change["version"] == 2 for change in synced["changes"])
