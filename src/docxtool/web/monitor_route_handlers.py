"""管理员统计 JSON 接口：鉴权后委托现行统计查询。"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any


def handle_stats(
    handler,
    parsed,
    *,
    require_admin: Callable[[Any], bool],
    monitor_query_from: Callable[[Any], dict[str, int]],
    get_sql_stats: Callable[[dict[str, int]], dict[str, object]],
) -> None:
    """传入 handler、URL 和查询回调，通过管理员鉴权后发送统计 JSON。"""
    if not require_admin(parsed):
        return
    handler._json(get_sql_stats(monitor_query_from(parsed)))
