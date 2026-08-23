from __future__ import annotations

import json
from pathlib import Path
import threading

from jsonschema import Draft202012Validator, RefResolver

from docxtool.wps_server import database
from docxtool.wps_server.auth import authenticated_session
from docxtool.wps_server.route_handlers import _envelope, _error
from docxtool.wps_server.service import (
    authorize_format,
    heartbeat,
    record_format_result,
    register_user,
)


ROOT = Path(__file__).resolve().parents[1]
SCHEMA_ROOT = ROOT / "src" / "docxtool" / "resources" / "schemas"
NODE_FIXTURE = ROOT / "apps" / "wps" / "tests" / "fixtures" / "cross-end-contract-v1.json"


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


def test_wps_envelope_and_heartbeat_contracts_validate_required_fields() -> None:
    heartbeat = {
        "account_status": "active",
        "device_status": "active",
        "session_expires_at": 1000,
        "features": {"format": True},
        "config_version": "v1",
        "heartbeat_interval_seconds": 600,
        "notifications": [],
    }
    _validate("wps-heartbeat-v1.schema.json", heartbeat)
    _validate(
        "wps-envelope-v1.schema.json",
        {
            "ok": True,
            "api_version": "wps-api-v1",
            "request_id": "request-1",
            "server_time": 1,
            "data": heartbeat,
        },
    )


def test_wps_format_and_node_fixture_contracts_match_schemas() -> None:
    fixture = json.loads(NODE_FIXTURE.read_text(encoding="utf-8"))

    _validate("wps-heartbeat-v1.schema.json", fixture["heartbeat"])
    _validate("wps-format-authorize-v1.schema.json", fixture["format_authorize"])
    _validate("wps-format-result-v1.schema.json", fixture["format_result"])
    _validate("reader-progress-v2.schema.json", fixture["reader_progress"])


def test_actual_wps_service_responses_match_contract_schemas(tmp_path: Path) -> None:
    database_path = tmp_path / "wps-contract.db"
    lock = threading.Lock()

    def connect():
        return database.connect(database_path)

    database.initialize_database(connect, lock)
    registered = register_user(
        {
            "username": "SchemaUser01",
            "password": "Pass01",
            "device": {
                "device_key": "schema-device-key-001",
                "device_name": "契约测试电脑",
                "platform": "windows",
                "app_version": "5.8",
            },
        },
        connect_func=connect,
        sql_lock=lock,
        client_ip="127.0.0.1",
        now_func=lambda: 1000,
        config_version="config-1",
    )
    principal = authenticated_session(
        {"Authorization": "Bearer " + registered["session_token"]},
        connect_func=connect,
        sql_lock=lock,
        now_func=lambda: 1001,
    )
    request_id = "schema-request-001"
    heartbeat_data = heartbeat(
        principal,
        {"device_id": principal["device_id"], "app_version": "5.8"},
        connect_func=connect,
        sql_lock=lock,
        client_ip="127.0.0.1",
        now_func=lambda: 1100,
        config_version="config-1",
    )
    authorization_data = authorize_format(
        principal,
        {"request_id": request_id, "command": "apply", "app_version": "5.8"},
        connect_func=connect,
        sql_lock=lock,
        format_profile={"config_version": "config-1", "format_config": {"features": {}}},
        now_func=lambda: 1101,
    )
    result_data = record_format_result(
        principal,
        {
            "request_id": request_id,
            "status": "success",
            "duration_ms": 10,
            "error_code": "",
            "app_version": "5.8",
        },
        connect_func=connect,
        sql_lock=lock,
        now_func=lambda: 1102,
    )

    _validate("wps-heartbeat-v1.schema.json", heartbeat_data)
    _validate("wps-format-authorize-v1.schema.json", authorization_data)
    _validate("wps-format-result-v1.schema.json", result_data)
    _validate("wps-envelope-v1.schema.json", _envelope(heartbeat_data, request_id, 1100))
    _validate(
        "wps-envelope-v1.schema.json",
        _error("REQUEST_ID_REQUIRED", "请求缺少排版请求编号", request_id, 1100),
    )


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
