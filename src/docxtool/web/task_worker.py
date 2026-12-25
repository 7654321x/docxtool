"""Web 任务 worker 编排辅助。

本模块只处理任务执行边界选择和后台线程启动，不执行 DOCX 导入、识别或导出。
"""

from __future__ import annotations

import logging
import threading
import time
from queue import Empty
from typing import Callable

from docxtool.application.document_result import from_web_task_result
from docxtool.document.diagnostics import log_event


_WORKER_METRICS_LOGGER = logging.getLogger("docx_tool.web.worker_metrics")


def run_task_with_execution_boundary(
    task_id: str,
    input_path: str,
    orig_name: str,
    ip: str,
    ua: str,
    format_config: dict | None,
    request_meta: dict | None,
    *,
    is_main_thread: bool,
    direct_runner: Callable[[str, str, str, str, str, dict | None, dict | None], dict],
    subprocess_runner: Callable[[str, str, str, str, str, dict | None, dict | None], dict],
    record_result: Callable[[str, str, str, str, str, dict], bool | None],
    validate_result: Callable[[dict], dict] | None = None,
) -> dict:
    """传入任务参数、执行器和记录回调，选择 direct/subprocess 路径并返回任务结果。"""
    if is_main_thread:
        result = direct_runner(task_id, input_path, orig_name, ip, ua, format_config, request_meta)
    else:
        result = subprocess_runner(task_id, input_path, orig_name, ip, ua, format_config, request_meta)
    if validate_result is not None:
        result = validate_result(result)
    persisted = record_result(task_id, input_path, orig_name, ip, ua, result)
    if persisted is False and isinstance(result, dict) and result.get("status") == "done":
        return {**result, "status": "processing", "phase": "exporting",
                "error_code": "TASK_STATISTICS_PERSIST_FAILED"}
    if isinstance(result, dict) and result.get("status") in {"done", "error"}:
        # Internal v1 result projection is diagnostic only. A malformed legacy
        # response remains owned by the existing validator/recorder; it must
        # not override the public result or break the worker's finalization.
        domain = str((request_meta or {}).get("format_mode") or "official").strip().lower()
        try:
            internal_result = from_web_task_result(task_id, domain, result)
            _WORKER_METRICS_LOGGER.info(
                "document.job.result",
                extra={
                    "document_type": internal_result["document_type"],
                    "result_status": internal_result["status"],
                    "duration_ms": internal_result["timing"]["duration_ms"],
                    "error_code": internal_result["error"]["code"],
                    "task_short": task_id[:8],
                },
            )
        except ValueError:
            _WORKER_METRICS_LOGGER.warning(
                "document.job.result.invalid",
                extra={"task_short": task_id[:8], "document_type": domain},
            )
    return result


def start_worker_threads(
    max_workers: int,
    worker_target: Callable[[], None],
    *,
    thread_factory: Callable[..., threading.Thread] = threading.Thread,
    start_index: int = 0,
) -> list[threading.Thread]:
    """传入 worker 数量和目标函数，启动 daemon 线程并返回线程对象列表。"""
    threads = []
    for index in range(max_workers):
        thread = thread_factory(
            target=worker_target,
            name=f"docx-worker-{start_index + index + 1}",
            daemon=True,
        )
        thread.start()
        threads.append(thread)
    return threads


def ensure_worker_threads_started(
    worker_threads: list,
    workers_lock,
    worker_state: dict,
    *,
    max_workers: int,
    worker_target: Callable[[], None],
    start_threads: Callable[..., list[threading.Thread]] = start_worker_threads,
    now: Callable[[], float] = time.time,
) -> bool:
    """Prune dead workers, replenish configured capacity, and report whether any started."""
    with workers_lock:
        alive_threads = [
            thread
            for thread in worker_threads
            if callable(getattr(thread, "is_alive", None)) and thread.is_alive()
        ]
        worker_threads[:] = alive_threads
        missing = max(0, max_workers - len(alive_threads))
        started_any = False
        try:
            for _ in range(missing):
                created = start_threads(
                    1, worker_target, start_index=len(worker_threads)
                )
                worker_threads.extend(created)
                started_any = started_any or bool(created)
        finally:
            worker_threads[:] = [
                thread for thread in worker_threads
                if callable(getattr(thread, "is_alive", None)) and thread.is_alive()
            ]
            worker_state.update(
                {
                    "started": bool(worker_threads),
                    "alive_count": len(worker_threads),
                    "expected_count": max_workers,
                }
            )
            if started_any:
                worker_state["last_replenished_at"] = now()
        return started_any


def worker_readiness(worker_threads: list, expected_count: int, workers_lock) -> dict[str, int | bool]:
    """Return the configured and currently alive worker capacity under one lock."""
    with workers_lock:
        alive_count = sum(
            1
            for thread in worker_threads
            if callable(getattr(thread, "is_alive", None)) and thread.is_alive()
        )
    return {
        "ok": alive_count == expected_count,
        "alive_count": alive_count,
        "expected_count": expected_count,
    }


def wait_for_next_task(
    task_queue,
    queue_condition,
    *,
    tasks: dict | None = None,
    tasks_lock=None,
    started_at: float | None = None,
    now: Callable[[], float] = time.time,
) -> tuple[str, tuple]:
    """传入有序队列和条件变量，原子地出队并发布 processing 内存状态。"""
    with queue_condition:
        while not task_queue:
            queue_condition.wait()
        task_id, payload = task_queue.popitem(last=False)
        if tasks is not None:
            if tasks_lock is None:
                raise ValueError("tasks_lock is required when publishing processing state")
            mark_memory_task_processing(task_id, tasks, tasks_lock,
                                        started_at=now() if started_at is None else started_at)
        return task_id, payload


def mark_memory_task_processing(
    task_id: str,
    tasks: dict,
    tasks_lock,
    *,
    started_at: float | None = None,
) -> dict:
    """传入任务 ID、内存任务表和锁，写入 processing 状态并返回更新后的任务快照。"""
    if started_at is None:
        started_at = time.time()
    with tasks_lock:
        task = tasks.get(task_id, {})
        task["status"] = "processing"
        task["phase"] = "processing"
        task["started_at"] = started_at
        task["queue_ahead"] = 0
        task["queue_position"] = 0
        tasks[task_id] = task
        return dict(task)


def process_next_queued_task(
    task_queue,
    queue_condition,
    tasks: dict,
    tasks_lock,
    *,
    mark_task_processing: Callable[[str], None],
    process_task: Callable[[str, str, str, str, str, dict | None, dict | None], object],
    handle_unexpected_task_failure: Callable[[str, Exception], None] | None = None,
    now: Callable[[], float] = time.time,
) -> str:
    """传入队列、状态容器和处理回调，消费一个任务并返回已处理的任务 ID。"""
    task_id, payload = wait_for_next_task(
        task_queue,
        queue_condition,
        tasks=tasks,
        tasks_lock=tasks_lock,
        now=now,
    )
    input_path, orig_name, ip, ua, format_config, request_meta = payload
    try:
        mark_task_processing(task_id)
        process_task(task_id, input_path, orig_name, ip, ua, format_config, request_meta)
    except Exception as exc:
        if handle_unexpected_task_failure is not None:
            handle_unexpected_task_failure(task_id, exc)
        raise
    return task_id


def run_worker_loop(
    task_queue,
    queue_condition,
    tasks: dict,
    tasks_lock,
    *,
    mark_task_processing: Callable[[str], None],
    process_task: Callable[[str, str, str, str, str, dict | None, dict | None], object],
    handle_unexpected_task_failure: Callable[[str, Exception], None] | None = None,
    handle_loop_error: Callable[[Exception], None] | None = None,
    error_backoff_seconds: float = 0.1,
    sleep: Callable[[float], None] = time.sleep,
    now: Callable[[], float] = time.time,
) -> None:
    """传入队列、状态容器和处理回调，持续消费后台任务；本函数不返回。"""
    while True:
        try:
            process_next_queued_task(
                task_queue,
                queue_condition,
                tasks,
                tasks_lock,
                mark_task_processing=mark_task_processing,
                process_task=process_task,
                handle_unexpected_task_failure=handle_unexpected_task_failure,
                now=now,
            )
        except Exception as exc:
            if handle_loop_error is not None:
                handle_loop_error(exc)
            sleep(error_backoff_seconds)


def run_task_in_subprocess(
    task_id: str,
    input_path: str,
    orig_name: str,
    ip: str,
    ua: str,
    format_config: dict | None,
    request_meta: dict | None,
    *,
    process_timeout: int,
    context_factory: Callable[[str], object],
    process_target: Callable[..., None],
    cleanup_output_path: Callable[[str], None],
    task_output_dir: Callable[[str], str],
    result_queue_timeout: int = 2,
) -> dict:
    """传入任务参数和子进程依赖，隔离执行任务并返回成功、超时或错误结果字典。"""
    ctx = context_factory("spawn")
    result_queue = ctx.Queue()
    process = ctx.Process(
        target=process_target,
        args=(result_queue, task_id, input_path, orig_name, ip, ua, format_config, request_meta),
        daemon=True,
    )
    spawn_start = time.monotonic()
    process.start()
    spawn_ms = int((time.monotonic() - spawn_start) * 1000)
    deadline = time.monotonic() + process_timeout
    result = None
    # Drain the result pipe *before* joining: a Queue feeder cannot finish
    # flushing a large result while the parent blocks in process.join().
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        try:
            result = result_queue.get(timeout=min(result_queue_timeout, remaining))
            break
        except Empty:
            process.join(0)
            if not process.is_alive():
                # A just-exited child may still have a final feeder message.
                try:
                    result = result_queue.get(timeout=min(result_queue_timeout, max(0, deadline - time.monotonic())))
                except Empty:
                    pass
                break
    join_started = time.monotonic()
    process.join(max(0, deadline - join_started))
    join_ms = int((time.monotonic() - join_started) * 1000)
    if process.is_alive():
        process.terminate()
        process.join(5)
        if process.is_alive():
            try:
                process.kill()
            except Exception as exc:
                log_event(
                    _WORKER_METRICS_LOGGER,
                    logging.WARNING,
                    "web.worker.subprocess.kill.failed",
                    "后台任务子进程强制结束失败",
                    module="web",
                    component="worker",
                    fields={"stage": "process_kill", "task_id": task_id[:8]},
                    error=exc,
                )
            process.join(5)
            if process.is_alive():
                log_event(
                    _WORKER_METRICS_LOGGER,
                    logging.ERROR,
                    "web.worker.subprocess.still_alive",
                    "后台任务子进程在强制结束后仍未退出",
                    module="web",
                    component="worker",
                    fields={"stage": "process_kill", "task_id": task_id[:8]},
                )
        result = {
            "status": "timeout",
            "log_filename": "",
            "log_path": "",
            "output_dir": "",
            "output_filename": "",
            "output_path": "",
            "duration_s": process_timeout,
            "duration_ms": process_timeout * 1000,
            "doc_mode": "",
            "paragraphs": 0,
            "headings": 0,
            "body": 0,
            "error": f"排版超时：超过 {process_timeout} 秒",
            "error_code": "TASK_TIMEOUT",
            "error_message": f"排版超时：超过 {process_timeout} 秒",
        }
        cleanup_output_path(task_output_dir(task_id))
        if _WORKER_METRICS_LOGGER.isEnabledFor(logging.DEBUG):
            _WORKER_METRICS_LOGGER.debug(
                "web.worker.metrics | spawn_ms=%d join_ms=%d outcome=timeout",
                spawn_ms, join_ms,
            )
        return result
    if not isinstance(result, dict):
        log_event(
            _WORKER_METRICS_LOGGER,
            logging.ERROR,
            "web.worker.subprocess.result_missing",
            "后台任务子进程退出但未返回结果",
            module="web",
            component="worker",
            fields={"stage": "result_collection", "task_id": task_id[:8], "exit_code": process.exitcode},
        )
        result = {
            "status": "error",
            "log_filename": "",
            "log_path": "",
            "output_dir": "",
            "output_filename": "",
            "output_path": "",
            "duration_s": 0,
            "duration_ms": 0,
            "doc_mode": "",
            "paragraphs": 0,
            "headings": 0,
            "body": 0,
            "error": f"子进程未返回结果，退出码={process.exitcode}",
            "error_code": "TASK_PROCESSING_ERROR",
            "error_message": f"子进程未返回结果，退出码={process.exitcode}",
        }
    if result.get("status") != "done":
        cleanup_output_path(task_output_dir(task_id))
    if _WORKER_METRICS_LOGGER.isEnabledFor(logging.DEBUG):
        _WORKER_METRICS_LOGGER.debug(
            "web.worker.metrics | spawn_ms=%d join_ms=%d result_ms=%d outcome=%s",
            spawn_ms, join_ms, int((time.monotonic() - spawn_start) * 1000),
            "done" if result.get("status") == "done" else "error",
        )
    return result


def run_task_process_entry(
    result_queue,
    task_id: str,
    input_path: str,
    orig_name: str,
    ip: str,
    ua: str,
    format_config: dict | None,
    request_meta: dict | None,
    *,
    prepare_process: Callable[[], None] | None = None,
    process_task_body: Callable[[str, str, str, str, str, dict | None, dict | None], dict],
    sanitize_error: Callable[[object], str],
) -> dict:
    """传入结果队列、任务参数和处理回调，执行子进程任务并返回已写队列的结果字典。"""
    stage = "prepare_process"
    try:
        if prepare_process is not None:
            prepare_process()
        stage = "process_task_body"
        result = process_task_body(task_id, input_path, orig_name, ip, ua, format_config, request_meta)
    except Exception as exc:
        if stage == "prepare_process":
            log_event(
                _WORKER_METRICS_LOGGER,
                logging.ERROR,
                "web.worker.process.prepare.failed",
                "后台任务子进程运行环境初始化失败",
                module="web",
                component="worker",
                fields={"stage": stage, "task_id": task_id[:8]},
                error=exc,
            )
        result = {
            "status": "error",
            "log_filename": "",
            "log_path": "",
            "output_dir": "",
            "output_filename": "",
            "output_path": "",
            "duration_s": 0,
            "duration_ms": 0,
            "doc_mode": "",
            "paragraphs": 0,
            "headings": 0,
            "body": 0,
            "error": "",
            "error_code": "TASK_PROCESSING_ERROR",
            "error_message": sanitize_error(f"{type(exc).__name__}: {exc}"),
            "recognition_summary": {},
        }
    try:
        result_queue.put(result)
    except Exception as exc:
        log_event(
            _WORKER_METRICS_LOGGER,
            logging.WARNING,
            "web.worker.result_queue.put.failed",
            "后台任务子进程结果发送失败",
            module="web",
            component="worker",
            fields={"stage": "result_queue_put", "task_id": task_id[:8]},
            error=exc,
        )
    return result
