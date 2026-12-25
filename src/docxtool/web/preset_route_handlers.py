"""Preset API route handlers for the Web compatibility app."""

from __future__ import annotations

from typing import Any


def handle_presets_list(handler: Any, *, principal, list_presets, optional_set_cookie_headers) -> None:
    """传入 handler、principal 和列表回调，发送当前 owner 可见 preset 列表。"""
    principal_data = principal(handler.headers, handler.client_address)
    handler._json(
        {"presets": list_presets(principal_data["owner_id"])},
        extra_headers=optional_set_cookie_headers(principal_data.get("cookie", "")),
    )


def handle_presets_sync(handler: Any, *, principal, sync_presets, optional_set_cookie_headers) -> None:
    """传入 handler 和同步回调，发送当前 owner 的全量或增量模板变更。"""
    principal_data = principal(handler.headers, handler.client_address)
    params = getattr(handler, "_parsed_query_params", {}) or {}
    cursor = params.get("cursor", "0")
    if isinstance(cursor, list):
        cursor = cursor[0] if cursor else "0"
    payload = sync_presets(principal_data["owner_id"], cursor)
    if params.get("scope") == "personal":
        payload["changes"] = [
            change for change in payload["changes"]
            if change.get("is_system") or change.get("visibility") == "private"
        ]
    handler._json(
        payload,
        extra_headers=optional_set_cookie_headers(principal_data.get("cookie", "")),
    )


def _handle_preset_exception(
    handler: Any,
    exc: ValueError,
    preset_error_from_exception,
    optional_set_cookie_headers,
    cookie_header: str = "",
) -> None:
    current = getattr(exc, "current", None)
    if current is not None:
        handler._json(
            {
                "error": {
                    "code": "TEMPLATE_VERSION_CONFLICT",
                    "message": "模板版本冲突",
                    "current_version": int(getattr(exc, "current_version", current.get("version", 0)) or 0),
                    "current_updated_at": str(getattr(exc, "current_updated_at", current.get("updated_at", "")) or ""),
                    "current": current,
                }
            },
            409,
            extra_headers=optional_set_cookie_headers(cookie_header),
        )
        return
    handler._json_error_fields(preset_error_from_exception(exc))


def handle_preset_detail(handler: Any, preset_id: str, *, principal, get_preset, optional_set_cookie_headers) -> None:
    """传入 handler、模板 ID 和查询回调，发送单个 preset 或稳定错误响应。"""
    normalized_id = str(preset_id or "").strip()
    if not normalized_id:
        handler._json_error("TEMPLATE_ID_INVALID", "无效的模板 ID", 400)
        return
    principal_data = principal(handler.headers, handler.client_address)
    preset = get_preset(normalized_id, owner_id=principal_data["owner_id"])
    if not preset:
        handler._json_error("TEMPLATE_NOT_FOUND", "模板不存在", 404)
        return
    handler._json(preset, extra_headers=optional_set_cookie_headers(principal_data.get("cookie", "")))


def handle_preset_create(
    handler: Any,
    *,
    insert_preset,
    preset_error_from_exception,
    optional_set_cookie_headers,
) -> None:
    """传入 handler 和插入回调，根据缓存请求参数创建 preset 并发送 JSON 响应。"""
    payload = getattr(handler, "_request_params_cache", {})
    try:
        preset = insert_preset(
            payload.get("name", ""),
            payload.get("description", ""),
            payload.get("config_json", {}),
            preset_id=payload.get("id", ""),
            owner_id=getattr(handler, "_preset_owner_id", ""),
            visibility="public" if getattr(handler, "_preset_admin", False) else "private",
        )
    except ValueError as exc:
        handler._json_error_fields(preset_error_from_exception(exc, not_found_status=400))
        return
    handler._json(
        preset,
        201,
        extra_headers=optional_set_cookie_headers(getattr(handler, "_preset_cookie_header", "")),
    )


def handle_preset_update(
    handler: Any,
    preset_id: str,
    *,
    update_preset,
    preset_error_from_exception,
    optional_set_cookie_headers,
) -> None:
    """传入 handler、模板 ID 和更新回调，根据缓存请求参数更新 preset 并发送 JSON。"""
    payload = getattr(handler, "_request_params_cache", {})
    try:
        preset = update_preset(
            preset_id,
            payload.get("name", ""),
            payload.get("description", ""),
            payload.get("config_json", {}),
            owner_id=getattr(handler, "_preset_owner_id", ""),
            public_only=getattr(handler, "_preset_public_only", True),
            base_version=payload.get("base_version"),
        )
    except ValueError as exc:
        _handle_preset_exception(
            handler,
            exc,
            preset_error_from_exception,
            optional_set_cookie_headers,
            getattr(handler, "_preset_cookie_header", ""),
        )
        return
    handler._json(preset, extra_headers=optional_set_cookie_headers(getattr(handler, "_preset_cookie_header", "")))


def handle_preset_delete(
    handler: Any,
    preset_id: str,
    *,
    delete_preset,
    preset_error_from_exception,
    optional_set_cookie_headers,
) -> None:
    """传入 handler、模板 ID 和删除回调，删除 preset 并发送 JSON 结果。"""
    kwargs = {
        "owner_id": getattr(handler, "_preset_owner_id", ""),
        "public_only": getattr(handler, "_preset_public_only", True),
    }
    base_version = getattr(handler, "_request_params_cache", {}).get("base_version")
    if base_version is not None:
        kwargs["base_version"] = base_version
    try:
        result = delete_preset(preset_id, **kwargs)
    except ValueError as exc:
        _handle_preset_exception(
            handler,
            exc,
            preset_error_from_exception,
            optional_set_cookie_headers,
            getattr(handler, "_preset_cookie_header", ""),
        )
        return
    handler._json(
        result,
        200,
        extra_headers=optional_set_cookie_headers(getattr(handler, "_preset_cookie_header", "")),
    )
