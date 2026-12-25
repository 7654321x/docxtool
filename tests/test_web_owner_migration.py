from __future__ import annotations

import json
import logging
import sqlite3
import tempfile
import threading
from pathlib import Path

from docxtool.web.paper_overlay_store import sync_overlays
from docxtool.web.owner_migration import (
    _preset_migration_payload,
    is_anonymous_owner_id,
    migrate_anonymous_owner,
    migrate_anonymous_resources,
)
from docxtool.web.preset_config import preset_row_to_dict
from docxtool.web.preset_store import sync_presets


ANON_ID = "usr_aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
USER_ID = "usr_real_user"


def _connect_factory(path: Path):
    def connect() -> sqlite3.Connection:
        conn = sqlite3.connect(path)
        conn.row_factory = sqlite3.Row
        return conn

    return connect


def _init_db(connect) -> None:
    conn = connect()
    conn.execute("CREATE TABLE tasks(id TEXT PRIMARY KEY, owner_id TEXT)")
    conn.execute(
        """
        CREATE TABLE presets(
            id TEXT PRIMARY KEY,
            name TEXT,
            description TEXT DEFAULT '',
            config_json TEXT DEFAULT '{}',
            is_system INTEGER DEFAULT 0,
            is_default INTEGER DEFAULT 0,
            owner_id TEXT,
            visibility TEXT,
            version INTEGER DEFAULT 1,
            created_at INTEGER,
            updated_at TEXT DEFAULT ''
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE preset_changes(
            sequence INTEGER PRIMARY KEY AUTOINCREMENT,
            preset_id TEXT NOT NULL,
            owner_id TEXT DEFAULT '',
            visibility TEXT DEFAULT 'private',
            operation TEXT NOT NULL,
            version INTEGER DEFAULT 0,
            changed_at TEXT NOT NULL,
            payload_json TEXT DEFAULT '{}'
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE paper_overlays(
            owner_id TEXT NOT NULL,
            template_id TEXT NOT NULL,
            overlay_json TEXT NOT NULL,
            version INTEGER DEFAULT 1,
            updated_at TEXT NOT NULL,
            PRIMARY KEY(owner_id, template_id)
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE paper_overlay_changes(
            sequence INTEGER PRIMARY KEY AUTOINCREMENT,
            owner_id TEXT NOT NULL,
            template_id TEXT NOT NULL,
            operation TEXT NOT NULL,
            version INTEGER DEFAULT 0,
            changed_at TEXT NOT NULL,
            overlay_json TEXT DEFAULT '{}'
        )
        """
    )
    conn.commit()
    conn.close()


def _seed_rows(connect) -> None:
    conn = connect()
    conn.executemany(
        "INSERT INTO tasks(id, owner_id) VALUES(?,?)",
        [("task-anon", ANON_ID), ("task-user", USER_ID), ("task-other", "usr_other")],
    )
    conn.executemany(
        "INSERT INTO presets(id, name, owner_id, visibility, created_at, updated_at) VALUES(?,?,?,?,?,?)",
        [
            ("existing", "常用模板", USER_ID, "private", 1, "1"),
            ("anon-conflict", "常用模板", ANON_ID, "private", 2, "2"),
            ("anon-unique", "匿名模板", ANON_ID, "private", 3, "3"),
            ("anon-public", "公开模板", ANON_ID, "public", 4, "4"),
        ],
    )
    conn.executemany(
        "INSERT INTO paper_overlays(owner_id, template_id, overlay_json, version, updated_at) VALUES(?,?,?,?,?)",
        [
            (USER_ID, "xizheng", "{\"font\":\"宋体\"}", 4, "2026-01-01"),
            (ANON_ID, "xizheng", "{\"font\":\"仿宋\"}", 2, "2026-01-02"),
            (ANON_ID, "science_general", "{\"font\":\"宋体\"}", 1, "2026-01-03"),
        ],
    )
    conn.commit()
    conn.close()


def test_is_anonymous_owner_id_validates_shape() -> None:
    assert is_anonymous_owner_id(ANON_ID)
    assert not is_anonymous_owner_id("usr_not_hex")
    assert not is_anonymous_owner_id(USER_ID)


def test_migrate_anonymous_owner_moves_tasks_and_private_presets() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        connect = _connect_factory(Path(tmp) / "owner.db")
        _init_db(connect)
        _seed_rows(connect)
        conn = connect()
        migrate_anonymous_owner(conn, ANON_ID, USER_ID)
        conn.commit()
        tasks = conn.execute("SELECT id, owner_id FROM tasks ORDER BY id").fetchall()
        presets = conn.execute("SELECT id, name, owner_id FROM presets ORDER BY id").fetchall()
        overlays = conn.execute("SELECT template_id, owner_id, overlay_json FROM paper_overlays ORDER BY template_id").fetchall()
        conn.close()

    task_map = {row["id"]: row["owner_id"] for row in tasks}
    preset_map = {row["id"]: (row["name"], row["owner_id"]) for row in presets}
    assert task_map["task-anon"] == USER_ID
    assert task_map["task-user"] == USER_ID
    assert preset_map["anon-conflict"] == ("常用模板（导入 2）", USER_ID)
    assert preset_map["anon-unique"] == ("匿名模板", USER_ID)
    assert preset_map["anon-public"] == ("公开模板", ANON_ID)
    overlay_map = {row["template_id"]: (row["owner_id"], row["overlay_json"]) for row in overlays}
    assert overlay_map["xizheng"] == (USER_ID, '{"font":"宋体"}')
    assert overlay_map["science_general"] == (USER_ID, '{"font":"宋体"}')


def test_invalid_legacy_preset_payload_is_logged_and_migration_uses_safe_default(caplog) -> None:
    with caplog.at_level(logging.DEBUG, logger="docx_tool.web.owner_migration"):
        payload = _preset_migration_payload({"owner_id": ANON_ID, "config_json": "{"})

    assert payload["config_json"] == {}
    failure = next(record for record in caplog.records if getattr(record, "event", "") == "web.owner_migration.preset_config.decode.failed")
    assert failure.error_type == "JSONDecodeError"
    assert failure.exception_chain == "JSONDecodeError"
    assert "config_json" not in caplog.text


def test_invalid_anonymous_owner_does_not_move_rows() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        connect = _connect_factory(Path(tmp) / "owner.db")
        _init_db(connect)
        _seed_rows(connect)
        conn = connect()
        migrate_anonymous_owner(conn, "invalid", USER_ID)
        conn.commit()
        task_owner = conn.execute("SELECT owner_id FROM tasks WHERE id='task-anon'").fetchone()[0]
        preset_owner = conn.execute("SELECT owner_id FROM presets WHERE id='anon-unique'").fetchone()[0]
        conn.close()

    assert task_owner == ANON_ID
    assert preset_owner == ANON_ID


def test_migrate_anonymous_resources_opens_transaction() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        connect = _connect_factory(Path(tmp) / "owner.db")
        _init_db(connect)
        _seed_rows(connect)

        migrate_anonymous_resources(ANON_ID, USER_ID, connect=connect, sql_lock=threading.Lock())

        conn = connect()
        owner = conn.execute("SELECT owner_id FROM tasks WHERE id='task-anon'").fetchone()[0]
        conn.close()

    assert owner == USER_ID


def test_migration_appends_owner_change_feed_rows_for_nonzero_cursors() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        connect = _connect_factory(Path(tmp) / "owner.db")
        _init_db(connect)
        _seed_rows(connect)
        conn = connect()
        conn.execute(
            """INSERT INTO preset_changes
               (preset_id, owner_id, visibility, operation, version, changed_at, payload_json)
               VALUES (?,?,?,?,?,?,?)""",
            ("anon-unique", ANON_ID, "private", "upsert", 1, "before", '{"id":"anon-unique"}'),
        )
        conn.execute(
            """INSERT INTO paper_overlay_changes
               (owner_id, template_id, operation, version, changed_at, overlay_json)
               VALUES (?,?,?,?,?,?)""",
            (ANON_ID, "science_general", "upsert", 1, "before", '{"font":"宋体"}'),
        )
        conn.commit()
        preset_before = sync_presets(
            USER_ID,
            0,
            connect=connect,
            sql_lock=threading.Lock(),
            row_to_dict=preset_row_to_dict,
            json_loads=json.loads,
        )
        paper_before = sync_overlays(USER_ID, 0, connect=connect, sql_lock=threading.Lock(), json_loads=json.loads)
        migrate_anonymous_owner(conn, ANON_ID, USER_ID, now_func=lambda: "after")
        conn.commit()
        historical_preset = conn.execute(
            "SELECT owner_id FROM preset_changes WHERE preset_id='anon-unique' ORDER BY sequence LIMIT 1"
        ).fetchone()[0]
        historical_overlay = conn.execute(
            "SELECT owner_id FROM paper_overlay_changes WHERE template_id='science_general' ORDER BY sequence LIMIT 1"
        ).fetchone()[0]
        conn.close()

        preset_incremental = sync_presets(
            USER_ID,
            preset_before["cursor"],
            connect=connect,
            sql_lock=threading.Lock(),
            row_to_dict=preset_row_to_dict,
            json_loads=json.loads,
        )
        paper_incremental = sync_overlays(
            USER_ID,
            paper_before["cursor"],
            connect=connect,
            sql_lock=threading.Lock(),
            json_loads=json.loads,
        )

    assert historical_preset == ANON_ID
    assert historical_overlay == ANON_ID
    migrated_preset_ids = {change["id"] for change in preset_incremental["changes"] if change["operation"] == "upsert"}
    assert {"anon-conflict", "anon-unique"}.issubset(migrated_preset_ids)
    paper_changes = {change["template_id"]: change for change in paper_incremental["changes"]}
    assert paper_changes["science_general"]["operation"] == "upsert"
    assert "xizheng" not in paper_changes
    assert int(preset_incremental["cursor"]) > int(preset_before["cursor"])
    assert int(paper_incremental["cursor"]) > int(paper_before["cursor"])
