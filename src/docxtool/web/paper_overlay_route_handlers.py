"""HTTP handlers for owner-scoped Paper format overlays."""

from __future__ import annotations


def handle_paper_overlays_sync(handler, *, principal, sync_overlays, optional_set_cookie_headers) -> None:
    principal_data = principal(handler.headers, handler.client_address)
    params = getattr(handler, "_parsed_query_params", {}) or {}
    cursor = params.get("cursor", "0")
    if isinstance(cursor, list):
        cursor = cursor[0] if cursor else "0"
    handler._json(
        sync_overlays(principal_data["owner_id"], cursor),
        extra_headers=optional_set_cookie_headers(principal_data.get("cookie", "")),
    )


def _paper_overlay_error(handler, exc: ValueError, optional_set_cookie_headers, cookie_header: str = "") -> None:
    current = getattr(exc, "current", None)
    if current is not None:
        handler._json(
            {
                "error": {
                    "code": getattr(exc, "code", "PAPER_OVERLAY_VERSION_CONFLICT"),
                    "message": "论文模板覆盖版本冲突",
                    "current_version": int(getattr(exc, "current_version", current.get("version", 0)) or 0),
                    "current_updated_at": str(getattr(exc, "current_updated_at", current.get("updated_at", "")) or ""),
                    "current": current,
                }
            },
            409,
            extra_headers=optional_set_cookie_headers(cookie_header),
        )
        return
    handler._json_error(
        str(getattr(exc, "code", "PAPER_FORMAT_CONFIG_INVALID") or "PAPER_FORMAT_CONFIG_INVALID"),
        str(getattr(exc, "message", "论文格式覆盖无效") or "论文格式覆盖无效"),
        int(getattr(exc, "status", 400) or 400),
    )


def handle_paper_overlay_upsert(
    handler,
    template_id: str,
    *,
    upsert_overlay,
    optional_set_cookie_headers,
) -> None:
    payload = getattr(handler, "_request_params_cache", {}) or {}
    overlay = payload.get("overlay", payload)
    try:
        result = upsert_overlay(
            getattr(handler, "_preset_owner_id", ""),
            template_id,
            overlay,
            base_version=payload.get("base_version"),
        )
    except ValueError as exc:
        _paper_overlay_error(handler, exc, optional_set_cookie_headers, getattr(handler, "_preset_cookie_header", ""))
        return
    handler._json(result, extra_headers=optional_set_cookie_headers(getattr(handler, "_preset_cookie_header", "")))


def handle_paper_overlay_delete(
    handler,
    template_id: str,
    *,
    delete_overlay,
    optional_set_cookie_headers,
) -> None:
    payload = getattr(handler, "_request_params_cache", {}) or {}
    try:
        result = delete_overlay(
            getattr(handler, "_preset_owner_id", ""),
            template_id,
            base_version=payload.get("base_version"),
        )
    except ValueError as exc:
        _paper_overlay_error(handler, exc, optional_set_cookie_headers, getattr(handler, "_preset_cookie_header", ""))
        return
    handler._json(result, extra_headers=optional_set_cookie_headers(getattr(handler, "_preset_cookie_header", "")))
