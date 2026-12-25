from __future__ import annotations

import json
from pathlib import Path
import threading

from jsonschema import Draft202012Validator, RefResolver

from docxtool.wps_server import database
from docxtool.wps_server.route_handlers import _envelope, _error
from docxtool.wps_server.service import identify_machine


ROOT = Path(__file__).resolve().parents[1]
SCHEMA_ROOT = ROOT / "src" / "docxtool" / "resources" / "schemas"
NODE_FIXTURE = ROOT / "tests" / "wps" / "fixtures" / "cross-end-contract-v1.json"


def _schema(name: str) -> dict:
    return json.loads((SCHEMA_ROOT / name).read_text(encoding="utf-8"))


def _validate(name: str, value: dict) -> None:
    schema = _schema(name)
    store = {
        item["$id"]: item
        for item in (
            schema,
            _schema("reader-progress-v2.schema.json"),
        )
        if "$id" in item
    }
    Draft202012Validator(
        schema,
        resolver=RefResolver.from_schema(schema, store=store),
    ).validate(value)


def test_machine_identify_and_envelope_contract_without_account(tmp_path: Path) -> None:
    lock = threading.Lock()
    path = tmp_path / "wps-machine-contract.db"
    def connect():
        return database.connect(path)
    database.initialize_database(connect, lock)
    machine = "DCT-1234-ABCD-5678-90EF"
    identified = identify_machine(
        {"machine_code": machine, "device_name": "测试机",
         "platform": "windows", "app_version": "6.0.48"},
        connect_func=connect, sql_lock=lock, now_func=lambda: 1000,
    )
    assert identified == {"machine_code": machine, "recorded": True}
    _validate("wps-envelope-v1.schema.json", _envelope(identified, "r-1", 1000))
    _validate("wps-envelope-v1.schema.json",
              _error("WPS_ACCOUNT_MODE_RETIRED", "retired", "r-2", 1000))
    with connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM wps_users").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM wps_sessions").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM wps_format_requests").fetchone()[0] == 0


def test_reader_state_and_progress_v2_contracts_validate_revision() -> None:
    book = {
        "id": "book-1",
        "display_name": "测试书籍",
        "encoding": "utf-8",
        "size_bytes": 10,
        "chapter_count": 1,
        "imported_at": 1,
    }
    progress = {
        "book_id": "book-1",
        "chapter_index": 0,
        "text_offset": 2,
        "scroll_ratio": 0.2,
        "updated_at": 1,
        "revision": 3,
    }
    _validate("reader-progress-v2.schema.json", progress)
    _validate(
        "reader-state-v2.schema.json",
        {
            "books": [book],
            "current_book": book,
            "progress": progress,
            "chapters": [
                {
                    "book_id": "book-1",
                    "chapter_index": 0,
                    "title": "正文",
                    "start_offset": 0,
                    "end_offset": 10,
                }
            ],
            "settings": {"font_size": 16},
        },
    )
