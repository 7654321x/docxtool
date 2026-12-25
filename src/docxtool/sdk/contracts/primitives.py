"""SDK contract component: primitives. Public imports remain sdk.models."""

from __future__ import annotations

from ..constants import BINDING_PRECONDITION_FIELDS
from ..errors import InvalidRequestError
from typing import Any
from typing import Dict
from typing import Mapping
from typing import Optional
from typing import Sequence
from typing import Tuple
import hashlib
import json

def _sha256_text(value: str) -> str:
    return hashlib.sha256((value or "").encode("utf-8")).hexdigest()


def stable_id(prefix: str, *parts: Any) -> str:
    """Create a deterministic, text-free public ID from JSON-safe inputs.

    这些 ID 会跨进程和宿主适配器流转，因此不能依赖数组下标或对象
    地址。参与摘要的字段只包含哈希、协议版本、状态和前置条件，避免把正文
    或本机路径写进 plan_id、block_id 或 binding_id。
    """
    payload = json.dumps(parts, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
    return "{0}_{1}".format(prefix, _sha256_text(payload)[:32])


def mapping_digest(value: Any) -> str:
    """Return a deterministic digest for options without exposing their content."""
    payload = json.dumps(value or {}, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
    return _sha256_text(payload)


def _tuple_str(value: Any) -> Tuple[str, ...]:
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes)):
        return ()
    return tuple(str(item) for item in value)


def _optional_int(value: Any) -> Optional[int]:
    return value if isinstance(value, int) else None


def _bool(value: Any, default: bool = False, *, path: str = "") -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    raise InvalidRequestError(
        "字段必须是 JSON boolean",
        details={"path": path or "$", "actual_type": type(value).__name__},
    )


def _review_status(level: str, locator_status: str = "confirmed") -> str:
    if locator_status == "unresolved":
        return "unresolved"
    if level in {"review", "critical_review"}:
        return "review"
    return "confirmed"


def _stable_preconditions(value: Mapping[str, Any]) -> Dict[str, Any]:
    return {field: value.get(field) for field in BINDING_PRECONDITION_FIELDS if field in value}
