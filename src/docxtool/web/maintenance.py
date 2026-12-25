"""Web 后台维护线程辅助。

用户原件、生成文件、运行日志和任务记录永久保留。维护线程默认只定时唤醒，
单独授权后可运行独立 WPS 诊断库的过期清理。
"""

from __future__ import annotations

import time
from typing import Callable


def cleaner_loop(
    interval_minutes: int, *, sleep: Callable[[float], None] = time.sleep,
    diagnosis_maintenance: Callable[[], None] | None = None,
) -> None:
    """按原间隔唤醒，获授权时仅维护独立诊断库。"""
    while True:
        sleep(max(60, interval_minutes * 60))
        if diagnosis_maintenance is not None:
            diagnosis_maintenance()
