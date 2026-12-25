"""In-memory task cache pruning helpers."""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import MutableMapping


ACTIVE_STATUSES = {"queued", "processing"}


def prune_task_cache(tasks: MutableMapping, max_tasks: int, max_cached_tasks: int) -> int:
    """传入任务有序映射和容量配置，原地裁剪缓存并返回删除的任务数量。"""
    cache_limit = max(1, min(max_tasks, max_cached_tasks))
    original_size = len(tasks)
    if original_size <= cache_limit:
        return 0
    keep = OrderedDict()
    recent = list(tasks.items())
    active = [(key, value) for key, value in recent if value.get("status") in ACTIVE_STATUSES]
    done = [(key, value) for key, value in recent if value.get("status") not in ACTIVE_STATUSES]
    # Active tasks are part of admission accounting and must never be evicted.
    # The configured cache limit applies to terminal history only when active
    # entries already consume some or all of the budget.
    retained = active
    remaining = max(0, cache_limit - len(active))
    if remaining:
        retained.extend(done[-remaining:])
    for key, value in retained:
        keep[key] = value
    tasks.clear()
    tasks.update(keep)
    return original_size - len(tasks)
