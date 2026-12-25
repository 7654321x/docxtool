"""Web 任务入队辅助。

本模块只负责把已通过上传校验的任务写入 queued 记录和内存队列，不执行 DOCX 识别、
排版或导出。调用方负责注入任务容器、锁、记录写入和缓存裁剪回调。
"""

from __future__ import annotations

import logging
import os
import time
from collections.abc import Callable, MutableMapping

from docxtool.document.diagnostics import log_event


_LOGGER = logging.getLogger("docx_tool.web.task_queue")


def input_file_size(input_path: str) -> int:
    """传入上传文件路径，返回文件大小；文件缺失或不可读时返回 0。"""
    try:
        return os.path.getsize(input_path) if input_path and os.path.exists(input_path) else 0
    except OSError as exc:
        log_event(
            _LOGGER,
            logging.WARNING,
            "web.task.input_size.measurement.failed",
            "上传任务输入文件大小读取失败，任务统计值回退为零",
            module="web",
            component="task_queue",
            fields={"stage": "input_file_size_measurement"},
            error=exc,
        )
        return 0


def try_reserve_task_slot(
    queue_cond,
    task_queue: MutableMapping[str, tuple],
    active_count: Callable[[], int],
    reservations: MutableMapping[str, float] | set[str] | list[str],
    max_queue: int,
    task_id: str = "",
) -> bool:
    """在读取上传正文前，在 queue_cond 锁保护下原子检查并预占任务槽位。"""
    with queue_cond:
        active = active_count()
        queued = len(task_queue)
        res_count = len(reservations)
        if active + queued + res_count >= max_queue:
            return False
        if isinstance(reservations, set):
            reservations.add(task_id)
        elif isinstance(reservations, dict):
            reservations[task_id] = time.time()
        elif isinstance(reservations, list):
            reservations.append(task_id)
        return True


def release_task_reservation(
    queue_cond,
    reservations: MutableMapping[str, float] | set[str] | list[str],
    task_id: str = "",
) -> None:
    """在上传异常或放弃时，在 queue_cond 锁保护下释放预占的任务槽位。"""
    with queue_cond:
        if isinstance(reservations, set):
            reservations.discard(task_id)
        elif isinstance(reservations, dict):
            reservations.pop(task_id, None)
        elif isinstance(reservations, list):
            if task_id in reservations:
                reservations.remove(task_id)


def enqueue_task(
    task_id: str,
    input_path: str,
    orig_name: str,
    ip: str,
    ua: str,
    *,
    format_config: dict | None = None,
    request_meta: dict | None = None,
    compatibility_warnings: list | None = None,
    owner_id: str = "",
    web_device_id: str = "",
    task_queue: MutableMapping[str, tuple],
    queue_cond,
    tasks: MutableMapping[str, dict],
    tasks_lock,
    max_queue: int,
    active_count: Callable[[], int],
    record_task_queued: Callable[..., None],
    task_queue_info: Callable[[str], dict[str, object]],
    task_processing_options: Callable[[dict | None, dict | None], str],
    prune_task_cache: Callable[[], None],
    now_func: Callable[[], float] = time.time,
    file_size_func: Callable[[str], int] = input_file_size,
    reservations: MutableMapping[str, float] | set[str] | list[str] | None = None,
) -> dict[str, object]:
    """传入任务信息和队列依赖，写入 queued 记录、内存队列并返回队列位置。"""
    now = now_func()
    file_size = file_size_func(input_path)
    request_meta = request_meta or {}
    processing_options = task_processing_options(format_config, request_meta)
    preset_id = str(request_meta.get("preset_id", "") or "")
    format_mode = str(request_meta.get("format_mode", "") or "").strip().lower()
    if format_mode not in {"official", "paper"}:
        format_mode = ""

    with queue_cond:
        if reservations is not None:
            if isinstance(reservations, set):
                reservations.discard(task_id)
            elif isinstance(reservations, dict):
                reservations.pop(task_id, None)
            elif isinstance(reservations, list):
                if task_id in reservations:
                    reservations.remove(task_id)
        active = active_count()
        queued = len(task_queue)
        if active + queued >= max_queue:
            raise OverflowError("QUEUE_FULL: 服务器繁忙，请稍后再试")
        record_task_queued(
            task_id,
            ip,
            ua,
            orig_name,
            file_size,
            processing_options=processing_options,
            preset_id=preset_id,
            owner_id=owner_id,
            format_mode=format_mode,
            web_device_id=web_device_id,
        )
        task_queue[task_id] = (input_path, orig_name, ip, ua, format_config, request_meta or {})
        # Publish the cache state before waking workers. Queue admission and
        # worker dequeue both use queue_cond -> tasks_lock ordering.
        with tasks_lock:
            tasks[task_id] = {
                "status": "queued",
                "phase": "queued",
                "time": now,
                "queued_at": now,
                "uses_format_config": bool(format_config),
                "preset_name": request_meta.get("preset_name", ""),
                "preset_id": preset_id,
                "processing_mode": request_meta.get("processing_mode", ""),
                "format_mode": format_mode,
                "paper_template_id": request_meta.get("paper_template_id", ""),
                "filename": orig_name,
                "ip": ip,
                "processing_options": processing_options,
                "compatibility_warnings": list(compatibility_warnings or []),
                "owner_id": owner_id,
                "web_device_id": web_device_id,
            }
        info = task_queue_info(task_id)
        queue_cond.notify()
    prune_task_cache()
    return info
