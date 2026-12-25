from __future__ import annotations

import threading
from collections import OrderedDict
from pathlib import Path

from docxtool.web.task_result import record_task_result


class FakeLogger:
    """测试 logger：记录 info/warning/exception 调用，便于断言。"""

    def __init__(self) -> None:
        """无需传入数据，初始化空日志列表。"""
        self.info_calls = []
        self.warning_calls = []
        self.exception_calls = []
        self.records = []

    def log(self, level: int, message: str, *args, **kwargs) -> None:
        """传入结构化日志调用，记录事件和字段。"""
        extra = dict(kwargs.get("extra", {}) or {})
        self.records.append((level, message, extra, bool(kwargs.get("exc_info"))))
        if level >= 40:
            if kwargs.get("exc_info"):
                self.exception_calls.append((message, extra))
        elif level >= 30:
            self.warning_calls.append((message, extra))
        else:
            self.info_calls.append((message, extra))

    def info(self, *args) -> None:
        """传入日志参数，记录 info 调用并返回 None。"""
        self.info_calls.append(args)

    def warning(self, *args) -> None:
        """传入日志参数，记录 warning 调用并返回 None。"""
        self.warning_calls.append(args)

    def exception(self, *args) -> None:
        """传入日志参数，记录 exception 调用并返回 None。"""
        self.exception_calls.append(args)


def _base_dependencies(tasks: OrderedDict):
    """传入内存任务映射，返回 record_task_result 测试依赖字典。"""
    calls = {"log": [], "cleanup": [], "prune": 0}
    logger = FakeLogger()

    def log_task_result(*args, **kwargs) -> None:
        """传入统计参数，记录一次 SQL 写入调用。"""
        calls["log"].append((args, kwargs))

    def cleanup_output_path(path: str) -> None:
        """传入输出目录路径，记录一次失败清理调用。"""
        calls["cleanup"].append(path)

    def task_output_dir(task_id: str) -> str:
        """传入任务 ID，返回测试输出目录。"""
        return f"outputs/{task_id}"

    def prune_task_cache() -> None:
        """无需传入数据，记录一次缓存裁剪调用。"""
        calls["prune"] += 1

    return {
        "tasks": tasks,
        "tasks_lock": threading.Lock(),
        "log_task_result": log_task_result,
        "cleanup_output_path": cleanup_output_path,
        "task_output_dir": task_output_dir,
        "prune_task_cache": prune_task_cache,
        "safe_file_identifier": lambda value: f"id:{value}",
        "logger": logger,
        "process_timeout": 60,
        "_calls": calls,
        "_logger": logger,
    }


def test_record_task_result_updates_done_task_and_statistics(tmp_path: Path) -> None:
    input_path = tmp_path / "input.docx"
    input_path.write_bytes(b"12345")
    tasks = OrderedDict(
        {
            "task-a": {
                "status": "processing",
                "processing_options": "{}",
                "preset_id": "preset-a",
                "compatibility_warnings": ["old"],
            }
        }
    )
    deps = _base_dependencies(tasks)

    record_task_result(
        "task-a",
        str(input_path),
        "input.docx",
        "203.0.113.7",
        "ua",
        {
            "status": "done",
            "duration_ms": 2500,
            "duration_s": 2.5,
            "doc_mode": "NORMAL",
            "paragraphs": 8,
            "headings": 2,
            "body": 6,
            "log_filename": "task.log",
            "log_path": "logs/task.log",
            "output_dir": "outputs/task-a",
            "output_filename": "input_out.docx",
            "output_path": "outputs/task-a/input_out.docx",
            "compatibility_warnings": ["old", "new"],
            "recognition_summary": {"review": 0},
        },
        **{key: value for key, value in deps.items() if not key.startswith("_")},
    )

    task = tasks["task-a"]
    args, kwargs = deps["_calls"]["log"][0]
    assert args[:11] == (
        "task-a",
        "203.0.113.7",
        "ua",
        "input.docx",
        5,
        "NORMAL",
        8,
        2,
        6,
        2500,
        "done",
    )
    assert kwargs["processing_options"] == "{}"
    assert kwargs["preset_id"] == "preset-a"
    assert deps["_calls"]["cleanup"] == []
    assert deps["_calls"]["prune"] == 1
    assert task["status"] == "done"
    assert task["output"] == "outputs/task-a/input_out.docx"
    assert task["compatibility_warnings"] == ["old", "new"]
    assert task["error"] == ""
    assert deps["_logger"].info_calls
    assert [
        record[2].get("event")
        for record in deps["_logger"].records
        if record[2].get("event") == "task.complete"
    ] == ["task.complete"]


def test_record_task_result_cleans_output_and_records_error_for_failed_task(tmp_path: Path) -> None:
    input_path = tmp_path / "input.docx"
    input_path.write_bytes(b"abc")
    tasks = OrderedDict({"task-b": {"status": "processing"}})
    deps = _base_dependencies(tasks)

    record_task_result(
        "task-b",
        str(input_path),
        "broken.docx",
        "203.0.113.8",
        "ua",
        {
            "status": "error",
            "duration_ms": 100,
            "error": "failed",
            "error_code": "TASK_FAILED",
            "error_message": "failed",
        },
        **{key: value for key, value in deps.items() if not key.startswith("_")},
    )

    task = tasks["task-b"]
    args, kwargs = deps["_calls"]["log"][0]
    assert args[10] == "error"
    assert kwargs["error_code"] == "TASK_FAILED"
    assert deps["_calls"]["cleanup"] == ["outputs/task-b"]
    assert task["status"] == "error"
    assert task["error_code"] == "TASK_FAILED"
    assert task["output_path"] == ""
    assert any(
        record[2].get("event") == "task.failed"
        and record[2].get("error_code") == "TASK_FAILED"
        for record in deps["_logger"].records
    )


def test_record_task_result_keeps_terminal_state_when_input_size_read_fails(tmp_path: Path, monkeypatch) -> None:
    input_path = tmp_path / "input.docx"
    input_path.write_bytes(b"abc")
    tasks = OrderedDict({"task-size-failure": {"status": "processing"}})
    deps = _base_dependencies(tasks)

    def fail_getsize(_path):
        raise PermissionError("simulated size read failure")

    monkeypatch.setattr("docxtool.web.task_queue.os.path.getsize", fail_getsize)

    record_task_result(
        "task-size-failure",
        str(input_path),
        "input.docx",
        "203.0.113.10",
        "ua",
        {"status": "done", "duration_ms": 100, "output_path": "out.docx"},
        **{key: value for key, value in deps.items() if not key.startswith("_")},
    )

    assert deps["_calls"]["log"][0][0][4] == 0
    assert tasks["task-size-failure"]["status"] == "done"
    assert deps["_calls"]["prune"] == 1


def test_record_task_result_does_not_publish_success_when_persistence_raises(tmp_path: Path) -> None:
    input_path = tmp_path / "input.docx"
    input_path.write_bytes(b"abc")
    tasks = OrderedDict({"task-c": {"status": "processing"}})
    deps = _base_dependencies(tasks)

    def failing_log_task_result(*_args, **_kwargs) -> None:
        """传入统计参数，模拟数据库写入失败。"""
        raise RuntimeError("db down")

    deps["log_task_result"] = failing_log_task_result

    record_task_result(
        "task-c",
        str(input_path),
        "input.docx",
        "203.0.113.9",
        "ua",
        {"status": "done", "duration_ms": 100, "output_path": "out.docx"},
        **{key: value for key, value in deps.items() if not key.startswith("_")},
    )

    assert tasks["task-c"]["status"] == "processing"
    assert tasks["task-c"]["persistence_pending"] is True
    assert tasks["task-c"]["output_path"] == "out.docx"
    assert not deps["_calls"]["cleanup"]
    assert not any(extra.get("event") == "task.complete" for _, _, extra, _ in deps["_logger"].records)
    assert any(
        level >= 40
        and extra.get("event") == "task.statistics.persist.failed"
        and extra.get("error_type") == "RuntimeError"
        and extra.get("exception_chain") == "RuntimeError"
        and not exc_info
        for level, _message, extra, exc_info in deps["_logger"].records
    )


def test_pending_result_survives_restart_and_replay_is_idempotent(tmp_path: Path) -> None:
    import sqlite3
    from functools import partial
    from docx import Document
    from docxtool.web.database_schema import initialize_web_database
    from docxtool.web.task_records import record_task_queued
    from docxtool.web.task_recovery import recover_inflight_tasks_on_startup
    from docxtool.web.task_result import replay_pending_result
    from docxtool.web.task_statistics import log_task_result

    task_id = "a" * 32
    task_dir = tmp_path / task_id
    task_dir.mkdir()
    output = task_dir / "result.docx"
    Document().save(output)
    before = output.read_bytes()
    lock = threading.Lock()
    def connect():
        conn = sqlite3.connect(tmp_path / "tasks.db")
        conn.row_factory = sqlite3.Row
        return conn

    def now():
        return "2026-12-16 12:00:00"
    initialize_web_database(connect, lock, lambda _: None)
    record_task_queued(task_id, "127.0.0.1", "ua", "input.docx", owner_id="owner",
                       connect=connect, sql_lock=lock, now_func=now, safe_download_filename=lambda name: name)
    tasks = OrderedDict({task_id: {"status": "processing", "owner_id": "owner"}})
    deps = _base_dependencies(tasks)
    def unavailable(*args, **kwargs):
        raise sqlite3.OperationalError("simulated database failure")
    deps["log_task_result"] = unavailable
    deps["task_output_dir"] = lambda _: str(task_dir)
    assert record_task_result(task_id, "", "input.docx", "127.0.0.1", "ua", {
        "status": "done", "output_path": str(output), "output_dir": str(task_dir),
        "output_filename": "custom.docx", "paragraphs": 4,
    }, **{key: value for key, value in deps.items() if not key.startswith("_")}) is False
    receipt = task_dir / ".pending-result.json"
    saved_receipt = receipt.read_bytes()
    assert tasks[task_id]["persistence_pending"] and output.read_bytes() == before
    persist = partial(log_task_result, connect=connect, sql_lock=lock, now_func=now)
    def recover(key):
        return replay_pending_result(str(task_dir), key, persist, deps["_logger"])
    assert recover_inflight_tasks_on_startup(connect=connect, sql_lock=lock, now_func=now,
                                            recover_result=recover) == 0
    assert not receipt.exists()
    receipt.write_bytes(saved_receipt)  # Simulate a crash after DB commit, before receipt cleanup.
    assert recover(task_id) is True
    with connect() as conn:
        assert tuple(conn.execute("SELECT status,owner_id,output_filename FROM tasks WHERE id=?", (task_id,)).fetchone()) == (
            "done", "owner", "custom.docx")
        assert tuple(conn.execute("SELECT total,done FROM daily_stats").fetchone()) == (1, 1)
    assert output.read_bytes() == before and not receipt.exists()
