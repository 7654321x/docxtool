from __future__ import annotations

import threading
from collections import OrderedDict
from queue import Empty

import pytest

from docxtool.web.task_worker import (
    ensure_worker_threads_started,
    mark_memory_task_processing,
    process_next_queued_task,
    run_worker_loop,
    run_task_process_entry,
    run_task_in_subprocess,
    run_task_with_execution_boundary,
    start_worker_threads,
    wait_for_next_task,
    worker_readiness,
)


def _runner_factory(name: str, calls: list[str]):
    """传入路径名和调用记录列表，返回可断言执行路径的任务 runner。"""

    def _runner(task_id, input_path, orig_name, ip, ua, format_config, request_meta):
        """接收任务参数并返回带路径名的测试结果。"""
        calls.append(name)
        assert task_id == "task-1"
        assert input_path == "input.docx"
        assert orig_name == "upload.docx"
        assert ip == "127.0.0.1"
        assert ua == "pytest"
        assert format_config == {"mode": "smart"}
        assert request_meta == {"owner": "anon"}
        return {"ok": True, "path": name}

    return _runner


def test_run_task_with_execution_boundary_uses_direct_runner_for_main_thread() -> None:
    calls: list[str] = []
    recorded: list[tuple[str, dict]] = []

    def _record(task_id, input_path, orig_name, ip, ua, result):
        """记录任务结果，供测试确认执行后统一收口。"""
        recorded.append((task_id, result))

    result = run_task_with_execution_boundary(
        "task-1",
        "input.docx",
        "upload.docx",
        "127.0.0.1",
        "pytest",
        {"mode": "smart"},
        {"owner": "anon"},
        is_main_thread=True,
        direct_runner=_runner_factory("direct", calls),
        subprocess_runner=_runner_factory("subprocess", calls),
        record_result=_record,
    )

    assert result == {"ok": True, "path": "direct"}
    assert calls == ["direct"]
    assert recorded == [("task-1", result)]


def test_run_task_with_execution_boundary_uses_subprocess_runner_for_worker_thread() -> None:
    calls: list[str] = []
    recorded: list[tuple[str, dict]] = []

    def _record(task_id, input_path, orig_name, ip, ua, result):
        """记录任务结果，供测试确认子进程路径也进入统一收口。"""
        recorded.append((task_id, result))

    result = run_task_with_execution_boundary(
        "task-1",
        "input.docx",
        "upload.docx",
        "127.0.0.1",
        "pytest",
        {"mode": "smart"},
        {"owner": "anon"},
        is_main_thread=False,
        direct_runner=_runner_factory("direct", calls),
        subprocess_runner=_runner_factory("subprocess", calls),
        record_result=_record,
    )

    assert result == {"ok": True, "path": "subprocess"}
    assert calls == ["subprocess"]
    assert recorded == [("task-1", result)]


def test_start_worker_threads_names_daemon_threads_and_starts_them() -> None:
    created: list[_FakeThread] = []

    def _thread_factory(*, target, name, daemon):
        """接收线程参数并返回可观察 start 调用的假线程。"""
        thread = _FakeThread(target=target, name=name, daemon=daemon)
        created.append(thread)
        return thread

    threads = start_worker_threads(2, lambda: None, thread_factory=_thread_factory)

    assert threads == created
    assert [thread.name for thread in threads] == ["docx-worker-1", "docx-worker-2"]
    assert [thread.daemon for thread in threads] == [True, True]
    assert [thread.started for thread in threads] == [True, True]


def test_ensure_worker_threads_started_only_starts_once() -> None:
    worker_threads: list[_FakeThread] = []
    workers_lock = threading.RLock()
    worker_state = {"started": False}
    start_calls: list[tuple[int, object]] = []

    def _worker_target() -> None:
        """无参数无返回值的 fake worker 入口，用于断言启动函数收到的目标函数。"""

    worker_target = _worker_target

    def _start_threads(max_workers: int, target, *, start_index=0):
        """接收 worker 数量、目标函数和全局索引，返回模拟线程列表。"""
        start_calls.append((max_workers, target))
        threads = [
            _FakeThread(target=target, name=f"thread-{start_index + index + 1}", daemon=True)
            for index in range(max_workers)
        ]
        for thread in threads:
            thread.start()
        return threads

    first = ensure_worker_threads_started(
        worker_threads,
        workers_lock,
        worker_state,
        max_workers=2,
        worker_target=worker_target,
        start_threads=_start_threads,
    )
    second = ensure_worker_threads_started(
        worker_threads,
        workers_lock,
        worker_state,
        max_workers=2,
        worker_target=worker_target,
        start_threads=_start_threads,
    )

    assert first is True
    assert second is False
    assert [thread.name for thread in worker_threads] == ["thread-1", "thread-2"]
    assert worker_state["started"] is True
    assert worker_state["alive_count"] == 2
    assert worker_state["expected_count"] == 2
    assert "last_replenished_at" in worker_state
    assert start_calls == [(1, worker_target), (1, worker_target)]


def test_ensure_worker_threads_started_replaces_only_dead_capacity() -> None:
    alive = _FakeThread(target=lambda: None, name="alive", daemon=True)
    alive.start()
    dead = _FakeThread(target=lambda: None, name="dead", daemon=True)
    worker_threads = [alive, dead]
    started: list[int] = []

    def _start_threads(count, target, *, start_index=0):
        started.append(count)
        replacements = []
        for index in range(count):
            thread = _FakeThread(target=target, name=f"replacement-{index}", daemon=True)
            thread.start()
            replacements.append(thread)
        return replacements

    changed = ensure_worker_threads_started(
        worker_threads,
        threading.RLock(),
        {},
        max_workers=2,
        worker_target=lambda: None,
        start_threads=_start_threads,
        now=lambda: 123.0,
    )

    assert changed is True
    assert worker_threads[0] is alive
    assert started == [1]
    assert worker_readiness(worker_threads, 2, threading.RLock())["ok"] is True


def test_ensure_worker_threads_started_retains_partial_success_after_start_failure():
    worker_threads = []
    worker_state = {}
    attempts = []
    fail_second = True

    def start_threads(count, target, *, start_index=0):
        nonlocal fail_second
        attempts.append(start_index)
        if fail_second and start_index == 1:
            raise RuntimeError("simulated thread start failure")
        thread = _FakeThread(target=target, name=f"worker-{start_index + 1}", daemon=True)
        thread.start()
        return [thread]

    with pytest.raises(RuntimeError, match="simulated thread start failure"):
        ensure_worker_threads_started(
            worker_threads, threading.RLock(), worker_state,
            max_workers=2, worker_target=lambda: None, start_threads=start_threads,
        )

    assert len(worker_threads) == 1
    assert worker_threads[0].is_alive()
    assert worker_state["alive_count"] == 1
    assert worker_state["expected_count"] == 2

    fail_second = False
    changed = ensure_worker_threads_started(
        worker_threads, threading.RLock(), worker_state,
        max_workers=2, worker_target=lambda: None, start_threads=start_threads,
    )

    assert changed is True
    assert attempts == [0, 1, 1]
    assert len(worker_threads) == 2
    assert worker_readiness(worker_threads, 2, threading.RLock())["ok"] is True


def test_wait_for_next_task_pops_oldest_payload() -> None:
    task_queue = OrderedDict(
        [
            ("task-1", ("input-1.docx", "one.docx", "ip1", "ua1", None, None)),
            ("task-2", ("input-2.docx", "two.docx", "ip2", "ua2", {"mode": "smart"}, {})),
        ]
    )
    condition = threading.Condition()

    task_id, payload = wait_for_next_task(task_queue, condition)

    assert task_id == "task-1"
    assert payload == ("input-1.docx", "one.docx", "ip1", "ua1", None, None)
    assert list(task_queue) == ["task-2"]


def test_wait_for_next_task_publishes_processing_state_before_return() -> None:
    task_queue = OrderedDict(
        [("task-1", ("input.docx", "upload.docx", "127.0.0.1", "pytest", None, None))]
    )
    tasks = {"task-1": {"status": "queued"}}
    tasks_lock = threading.RLock()

    task_id, payload = wait_for_next_task(
        task_queue,
        threading.Condition(),
        tasks=tasks,
        tasks_lock=tasks_lock,
        started_at=321.0,
    )

    assert task_id == "task-1"
    assert payload[0] == "input.docx"
    assert task_queue == OrderedDict()
    assert tasks["task-1"]["status"] == "processing"
    assert tasks["task-1"]["started_at"] == 321.0


def test_mark_memory_task_processing_updates_queue_fields() -> None:
    tasks = {"task-1": {"status": "queued", "queue_position": 3, "keep": "value"}}
    lock = threading.RLock()

    updated = mark_memory_task_processing("task-1", tasks, lock, started_at=123.5)

    assert updated == {
        "status": "processing",
        "phase": "processing",
        "started_at": 123.5,
        "queue_ahead": 0,
        "queue_position": 0,
        "keep": "value",
    }
    assert tasks["task-1"] == updated


def test_process_next_queued_task_marks_and_processes_one_task() -> None:
    task_queue = OrderedDict(
        [("task-1", ("input.docx", "upload.docx", "127.0.0.1", "pytest", {"mode": "smart"}, {"owner": "u"}))]
    )
    condition = threading.Condition()
    tasks = {"task-1": {"status": "queued"}}
    tasks_lock = threading.RLock()
    marked: list[str] = []
    processed: list[tuple] = []

    def _mark_task_processing(task_id: str) -> None:
        """接收任务 ID，记录数据库处理中状态回调已被调用。"""
        marked.append(task_id)

    def _process_task(task_id, input_path, orig_name, ip, ua, format_config, request_meta):
        """接收任务参数，记录 worker 已把 payload 原样交给处理函数。"""
        processed.append((task_id, input_path, orig_name, ip, ua, format_config, request_meta))

    handled = process_next_queued_task(
        task_queue,
        condition,
        tasks,
        tasks_lock,
        mark_task_processing=_mark_task_processing,
        process_task=_process_task,
        now=lambda: 456.0,
    )

    assert handled == "task-1"
    assert marked == ["task-1"]
    assert processed == [
        ("task-1", "input.docx", "upload.docx", "127.0.0.1", "pytest", {"mode": "smart"}, {"owner": "u"})
    ]
    assert tasks["task-1"]["status"] == "processing"
    assert tasks["task-1"]["started_at"] == 456.0
    assert not task_queue


def test_idle_worker_records_start_only_after_dequeue() -> None:
    clock = [100.0]
    queue = OrderedDict()
    tasks = {"task-1": {"status": "queued", "queued_at": 700.0}}

    class IdleCondition(threading.Condition):
        def wait(self, timeout=None):
            clock[0] = 700.0
            queue["task-1"] = ("input.docx", "upload.docx", "", "", None, None)

    process_next_queued_task(
        queue, IdleCondition(), tasks, threading.RLock(),
        mark_task_processing=lambda task_id: None,
        process_task=lambda *_args: None, now=lambda: clock[0],
    )
    assert tasks["task-1"]["started_at"] == tasks["task-1"]["queued_at"] == 700.0


def test_run_worker_loop_records_one_unexpected_failure_and_continues() -> None:
    failures: list[tuple[str, str]] = []
    loop_errors: list[str] = []
    calls = 0

    def _process(*_args):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RuntimeError("worker failed")
        raise KeyboardInterrupt()

    queue = OrderedDict(
        [
            ("task-1", ("one.docx", "one.docx", "", "", None, None)),
            ("task-2", ("two.docx", "two.docx", "", "", None, None)),
        ]
    )
    try:
        run_worker_loop(
            queue,
            threading.Condition(),
            {"task-1": {}, "task-2": {}},
            threading.RLock(),
            mark_task_processing=lambda _task_id: None,
            process_task=_process,
            handle_unexpected_task_failure=lambda task_id, exc: failures.append(
                (task_id, type(exc).__name__)
            ),
            handle_loop_error=lambda exc: loop_errors.append(type(exc).__name__),
            sleep=lambda _seconds: None,
        )
    except KeyboardInterrupt:
        pass

    assert failures == [("task-1", "RuntimeError")]
    assert loop_errors == ["RuntimeError"]
    assert calls == 2


def test_run_task_in_subprocess_returns_child_result(monkeypatch) -> None:
    # Freeze the fake subprocess clock; real monotonic precision differs by OS.
    from types import SimpleNamespace
    monkeypatch.setattr("docxtool.web.task_worker.time", SimpleNamespace(monotonic=lambda: 1000.0))
    ctx = _FakeProcessContext(queue_value={"status": "done", "output_path": "out.docx"})
    cleaned: list[str] = []

    result = run_task_in_subprocess(
        "task-1",
        "input.docx",
        "upload.docx",
        "127.0.0.1",
        "pytest",
        {"mode": "smart"},
        {},
        process_timeout=60,
        context_factory=lambda method: ctx.with_method(method),
        process_target=lambda *_args: None,
        cleanup_output_path=cleaned.append,
        task_output_dir=lambda task_id: f"out/{task_id}",
    )

    assert result == {"status": "done", "output_path": "out.docx"}
    assert ctx.method == "spawn"
    assert ctx.process.started is True
    assert ctx.process.joins == [60]
    assert cleaned == []


def test_large_real_spawn_queue_result_is_not_misclassified_as_timeout(tmp_path) -> None:
    """Queue feeder must be drained before process.join with a large result."""
    import subprocess
    import sys
    from pathlib import Path

    script = tmp_path / "spawn_probe.py"
    script.write_text(
        "import multiprocessing as mp, sys\n"
        "sys.path.insert(0, 'src')\n"
        "from docxtool.web.task_worker import run_task_in_subprocess\n"
        "def child(q, *args):\n"
        "    q.put({'status': 'done', 'payload': 'X' * 2000000})\n"
        "if __name__ == '__main__':\n"
        "    removed = []\n"
        "    result = run_task_in_subprocess('t', 'i.docx', 'i.docx', '', '', None, None, "
        "process_timeout=5, context_factory=mp.get_context, process_target=child, "
        "cleanup_output_path=removed.append, task_output_dir=lambda t: 'output/t')\n"
        "    assert result['status'] == 'done', result\n"
        "    assert len(result['payload']) == 2000000\n"
        "    assert removed == []\n",
        encoding="utf-8",
    )
    completed = subprocess.run(
        [sys.executable, str(script)], capture_output=True, text=True,
        timeout=12, check=False, cwd=str(Path(__file__).resolve().parents[1]),
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr


def test_worker_metrics_record_spawn_and_result_without_paths(caplog) -> None:
    import logging

    ctx = _FakeProcessContext(queue_value={"status": "done"})
    with caplog.at_level(logging.DEBUG, logger="docx_tool.web.worker_metrics"):
        run_task_in_subprocess(
            "task-private", "input-private.docx", "upload.docx",
            "127.0.0.1", "pytest", None, None,
            process_timeout=10,
            context_factory=lambda method: ctx.with_method(method),
            process_target=lambda *_args: None,
            cleanup_output_path=lambda _path: None,
            task_output_dir=lambda _task_id: "out/private",
        )
    assert "web.worker.metrics" in caplog.text
    assert "spawn_ms=" in caplog.text
    assert "outcome=done" in caplog.text
    assert "input-private.docx" not in caplog.text
    assert "task-private" not in caplog.text


def test_run_task_in_subprocess_times_out_and_cleans_output() -> None:
    ctx = _FakeProcessContext(queue_value=None, alive_sequence=[True, True, False], exitcode=None)
    cleaned: list[str] = []

    result = run_task_in_subprocess(
        "task-2",
        "input.docx",
        "upload.docx",
        "127.0.0.1",
        "pytest",
        None,
        None,
        process_timeout=7,
        context_factory=lambda method: ctx.with_method(method),
        process_target=lambda *_args: None,
        cleanup_output_path=cleaned.append,
        task_output_dir=lambda task_id: f"out/{task_id}",
    )

    assert result["status"] == "timeout"
    assert result["error_code"] == "TASK_TIMEOUT"
    assert result["duration_s"] == 7
    assert ctx.process.terminated is True
    assert ctx.process.killed is True
    assert cleaned == ["out/task-2"]


def test_run_task_in_subprocess_logs_kill_failure_and_live_child(caplog) -> None:
    import logging

    ctx = _FakeProcessContext(
        queue_exception=Empty,
        alive_sequence=[True, True, True],
        exitcode=None,
        kill_error=True,
    )
    with caplog.at_level(logging.DEBUG, logger="docx_tool.web.worker_metrics"):
        result = run_task_in_subprocess(
            "task-kill-private",
            "input.docx",
            "upload.docx",
            "127.0.0.1",
            "pytest",
            None,
            None,
            process_timeout=0,
            context_factory=lambda method: ctx.with_method(method),
            process_target=lambda *_args: None,
            cleanup_output_path=lambda _path: None,
            task_output_dir=lambda _task_id: "out/private",
        )

    assert result["status"] == "timeout"
    assert any(getattr(record, "event", "") == "web.worker.subprocess.kill.failed" for record in caplog.records)
    assert any(getattr(record, "event", "") == "web.worker.subprocess.still_alive" for record in caplog.records)
    assert "task-kill-private" not in caplog.text
    assert "private process handle" not in caplog.text


def test_run_task_in_subprocess_reports_missing_child_result(caplog) -> None:
    import logging

    ctx = _FakeProcessContext(queue_exception=Empty, exitcode=9)
    cleaned: list[str] = []

    with caplog.at_level(logging.DEBUG, logger="docx_tool.web.worker_metrics"):
        result = run_task_in_subprocess(
            "task-3",
            "input.docx",
            "upload.docx",
            "127.0.0.1",
            "pytest",
            None,
            None,
            process_timeout=60,
            context_factory=lambda method: ctx.with_method(method),
            process_target=lambda *_args: None,
            cleanup_output_path=cleaned.append,
            task_output_dir=lambda task_id: f"out/{task_id}",
        )

    assert result["status"] == "error"
    assert result["error_code"] == "TASK_PROCESSING_ERROR"
    assert result["error_message"] == "子进程未返回结果，退出码=9"
    assert cleaned == ["out/task-3"]
    assert any(getattr(record, "event", "") == "web.worker.subprocess.result_missing" for record in caplog.records)


def test_run_task_process_entry_writes_success_result() -> None:
    queue = _FakePutQueue()
    order: list[str] = []

    def _process_body(task_id, input_path, orig_name, ip, ua, format_config, request_meta):
        """接收完整任务参数，返回模拟 DOCX 处理成功结果。"""
        assert order == ["prepare"]
        order.append("process")
        assert (task_id, input_path, orig_name, ip, ua) == (
            "task-1",
            "input.docx",
            "upload.docx",
            "127.0.0.1",
            "pytest",
        )
        assert format_config == {"mode": "smart"}
        assert request_meta == {"owner": "u"}
        return {"status": "done", "output_path": "out.docx"}

    result = run_task_process_entry(
        queue,
        "task-1",
        "input.docx",
        "upload.docx",
        "127.0.0.1",
        "pytest",
        {"mode": "smart"},
        {"owner": "u"},
        prepare_process=lambda: order.append("prepare"),
        process_task_body=_process_body,
        sanitize_error=str,
    )

    assert result == {"status": "done", "output_path": "out.docx"}
    assert queue.items == [result]
    assert order == ["prepare", "process"]


def test_run_task_process_entry_returns_sanitized_error_on_exception() -> None:
    queue = _FakePutQueue()

    def _process_body(*_args):
        """模拟 DOCX 处理函数抛出异常。"""
        raise RuntimeError("secret path C:/private/file.docx")

    result = run_task_process_entry(
        queue,
        "task-2",
        "input.docx",
        "upload.docx",
        "127.0.0.1",
        "pytest",
        None,
        None,
        process_task_body=_process_body,
        sanitize_error=lambda value: "sanitized",
    )

    assert result["status"] == "error"
    assert result["error_code"] == "TASK_PROCESSING_ERROR"
    assert result["error_message"] == "sanitized"
    assert result["recognition_summary"] == {}
    assert queue.items == [result]


def test_run_task_process_entry_logs_queue_put_failure(caplog) -> None:
    import logging

    queue = _FakePutQueue(raise_on_put=True)

    with caplog.at_level(logging.DEBUG, logger="docx_tool.web.worker_metrics"):
        result = run_task_process_entry(
            queue,
            "task-3",
            "input.docx",
            "upload.docx",
            "127.0.0.1",
            "pytest",
            None,
            None,
            process_task_body=lambda *_args: {"status": "done"},
            sanitize_error=str,
        )

    assert result == {"status": "done"}
    assert queue.items == []
    failure = next(record for record in caplog.records if getattr(record, "event", "") == "web.worker.result_queue.put.failed")
    assert failure.error_type == "RuntimeError"
    assert failure.exception_chain == "RuntimeError"


def test_run_task_process_entry_logs_prepare_failure(caplog) -> None:
    import logging

    queue = _FakePutQueue()

    def _prepare():
        raise RuntimeError("private process path")

    with caplog.at_level(logging.DEBUG, logger="docx_tool.web.worker_metrics"):
        result = run_task_process_entry(
            queue,
            "task-prepare",
            "input.docx",
            "upload.docx",
            "127.0.0.1",
            "pytest",
            None,
            None,
            prepare_process=_prepare,
            process_task_body=lambda *_args: {"status": "done"},
            sanitize_error=lambda _value: "sanitized",
        )

    assert result["status"] == "error"
    assert result["error_message"] == "sanitized"
    failure = next(record for record in caplog.records if getattr(record, "event", "") == "web.worker.process.prepare.failed")
    assert failure.error_type == "RuntimeError"
    assert failure.exception_chain == "RuntimeError"
    assert "private process path" not in caplog.text
    assert queue.items == [result]


class _FakeThread:
    """保存线程构造参数和启动状态，避免单元测试创建真实后台线程。"""

    def __init__(self, *, target, name: str, daemon: bool) -> None:
        self.target = target
        self.name = name
        self.daemon = daemon
        self.started = False

    def start(self) -> None:
        """标记线程已启动，供断言使用。"""
        self.started = True

    def is_alive(self) -> bool:
        """Return whether this fake thread has been started."""
        return self.started


class _FakeProcessContext:
    """模拟 multiprocessing context，记录 spawn 方法、队列和进程构造参数。"""

    def __init__(
        self,
        *,
        queue_value=None,
        queue_exception=None,
        alive_sequence: list[bool] | None = None,
        exitcode: int | None = 0,
        kill_error: bool = False,
    ) -> None:
        self.method = ""
        self.queue = _FakeResultQueue(value=queue_value, exception=queue_exception)
        self.process = _FakeProcess(
            alive_sequence=alive_sequence or [False], exitcode=exitcode, kill_error=kill_error
        )

    def with_method(self, method: str):
        """接收启动方法名称，保存后返回自身作为 fake context。"""
        self.method = method
        return self

    def Queue(self):
        """返回 fake 结果队列，模拟子进程向父进程传回结果。"""
        return self.queue

    def Process(self, *, target, args, daemon):
        """接收进程构造参数，返回可观察生命周期调用的 fake process。"""
        self.process.target = target
        self.process.args = args
        self.process.daemon = daemon
        return self.process


class _FakeResultQueue:
    """模拟 multiprocessing Queue，只实现本测试需要的 get 行为。"""

    def __init__(self, *, value=None, exception=None) -> None:
        self.value = value
        self.exception = exception
        self.timeouts: list[int] = []

    def get(self, timeout: int):
        """接收超时时间，返回预置值或抛出预置异常。"""
        self.timeouts.append(timeout)
        if self.exception is not None:
            raise self.exception()
        return self.value


class _FakeProcess:
    """模拟子进程生命周期，记录 start/join/terminate/kill 调用。"""

    def __init__(self, *, alive_sequence: list[bool], exitcode: int | None, kill_error: bool = False) -> None:
        self.alive_sequence = list(alive_sequence)
        self.exitcode = exitcode
        self.kill_error = kill_error
        self.started = False
        self.terminated = False
        self.killed = False
        self.joins: list[int] = []
        self.target = None
        self.args = ()
        self.daemon = False

    def start(self) -> None:
        """标记子进程已启动。"""
        self.started = True

    def join(self, timeout: int) -> None:
        """记录父进程等待子进程的超时时间。"""
        self.joins.append(timeout)

    def is_alive(self) -> bool:
        """按预置序列返回存活状态，用于模拟超时和终止过程。"""
        if self.alive_sequence:
            return self.alive_sequence.pop(0)
        return False

    def terminate(self) -> None:
        """标记 terminate 已调用。"""
        self.terminated = True

    def kill(self) -> None:
        """标记 kill 已调用，或按测试契约模拟强制结束失败。"""
        self.killed = True
        if self.kill_error:
            raise RuntimeError("private process handle")


class _FakePutQueue:
    """模拟子进程结果队列，记录 put 数据或按需抛出写入异常。"""

    def __init__(self, *, raise_on_put: bool = False) -> None:
        self.raise_on_put = raise_on_put
        self.items: list[dict] = []

    def put(self, value: dict) -> None:
        """接收结果字典，记录写入值；配置为失败时抛出异常。"""
        if self.raise_on_put:
            raise RuntimeError("queue closed")
        self.items.append(value)
