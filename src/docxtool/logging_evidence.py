"""Shared, privacy-safe facts for logging a failed operation.

No domain imports, user input, exception messages, filesystem probing or
network calls are performed here. Only observed exception *types* and safe
integer status values may be used for human-facing conclusions.
"""

from __future__ import annotations

import json
import re
import sqlite3
from typing import Any, Dict, List, Optional


_MAX_CHAIN = 5
_SAFE_TYPE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,79}$")


def exception_chain(error: BaseException) -> List[BaseException]:
    """Return a bounded chain of real exception instances, without messages."""
    result: List[BaseException] = []
    seen = set()
    current: Optional[BaseException] = error
    while current is not None and id(current) not in seen and len(result) < _MAX_CHAIN:
        result.append(current)
        seen.add(id(current))
        current = current.__cause__ or (
            current.__context__ if not current.__suppress_context__ else None
        )
    return result


def failure_facts(error: BaseException) -> Dict[str, Any]:
    """Safe diagnostic fields: no repr/str/traceback or arbitrary object attrs."""
    chain = exception_chain(error)
    names = [
        type(item).__name__ if _SAFE_TYPE.fullmatch(type(item).__name__) else "Exception"
        for item in chain
    ]
    data: Dict[str, Any] = {
        "error_type": names[0] if names else "Exception",
        "exception_chain": ">".join(names),
    }
    for item in chain:
        status = getattr(item, "status", None)
        if type(status) is int and 100 <= status <= 599:
            data["http_status"] = status
            break
    for item in chain:
        errno = getattr(item, "errno", None)
        if type(errno) is int and 0 <= errno <= 65535:
            data["exception_errno"] = errno
            break
    return data


def failure_description(error: BaseException) -> str:
    """Describe evidence only; never infer network outage from a request error."""
    for item in exception_chain(error):
        if isinstance(item, FileNotFoundError):
            return "当前步骤尝试访问的文件不存在；请核对输入、配置或临时文件状态"
        if isinstance(item, PermissionError):
            return "系统拒绝了文件或资源访问；请检查相应操作权限或资源占用"
        if isinstance(item, ConnectionRefusedError):
            return "目标服务拒绝建立连接；需检查服务进程和端口，不能据此认定本机断网"
        if isinstance(item, ConnectionResetError):
            return "已建立的连接被重置；需检查实际连接中断及服务端状态"
        if isinstance(item, TimeoutError):
            return "操作已超时；请核对当前阶段耗时、超时阈值及服务响应"
        if isinstance(item, UnicodeDecodeError):
            return "文本无法按指定字符编码解析；请核对实际文件编码"
        if isinstance(item, json.JSONDecodeError):
            return "收到或读取的 JSON 不符合语法；请核对对应读取或响应阶段"
        if isinstance(item, sqlite3.IntegrityError):
            return "数据库报告完整性约束冲突；需核对本次写入的约束及事务状态"
        status = getattr(item, "status", None)
        if type(status) is int and 100 <= status <= 599:
            return "服务端已实际返回 HTTP %d；请核查响应所对应的业务阶段" % status
    return "尚无足够证据判断根因；需核对随本次失败写出的阶段状态和异常类型链"
