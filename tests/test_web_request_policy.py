from __future__ import annotations

from docxtool.web import handler as handler_module
from docxtool.web.handler import Handler
from docxtool.web.request_policy import (
    DEFAULT_BODY_LIMIT_BYTES,
    DIRECT_ORIGIN_PATHS,
    SYNC_BODY_LIMIT_BYTES,
    gateway_required,
    prebody_rate_limit,
    request_body_limit,
    route_request_policy,
)
from docxtool.web.routing import (
    match_delete_route,
    match_get_route,
    match_post_route,
    match_put_route,
)


def test_request_body_policy_bounds_all_mutation_routes_before_reading() -> None:
    assert request_body_limit("/auth/login", "POST", upload_limit=10_000_000) == DEFAULT_BODY_LIMIT_BYTES
    assert request_body_limit("/admin/login", "POST", upload_limit=10_000_000) == DEFAULT_BODY_LIMIT_BYTES
    assert request_body_limit("/presets/sync", "POST", upload_limit=10_000_000) == SYNC_BODY_LIMIT_BYTES
    assert request_body_limit("/upload", "POST", upload_limit=10_000_000) == 10_000_000
    assert request_body_limit("/auth/login", "GET", upload_limit=10_000_000) is None
    assert request_body_limit("/wps-api/v1/recognition/relay", "POST", upload_limit=10_000_000) == 8 * 1024 * 1024
    assert request_body_limit("/wps-api/v1/recognition/relay", "POST", upload_limit=1024) == 1024
    assert prebody_rate_limit("/wps-api/v1/recognition/relay").limit == 1800


def test_every_route_including_health_and_ready_is_covered_by_the_gateway() -> None:
    assert DIRECT_ORIGIN_PATHS == frozenset()
    for path in ("/health", "/ready", "/version", "/admin/login", "/auth/login", "/wps-api/v1/device/session", "/upload"):
        policy = route_request_policy(path, "GET", upload_limit=10_000_000)
        assert policy.gateway_required is True
        assert gateway_required(path) is True

    mutation = route_request_policy("/admin/login", "POST", upload_limit=10_000_000)
    assert mutation.body_limit_bytes == DEFAULT_BODY_LIMIT_BYTES
    assert mutation.prebody_rate_limit is not None

    upload = route_request_policy("/upload", "POST", upload_limit=10_000_000)
    assert upload.body_limit_bytes == 10_000_000
    assert upload.prebody_rate_limit is None


def test_all_known_routes_inherit_fail_closed_gateway_and_mutation_body_policy() -> None:
    route_samples = {
        "GET": (
            "/",
            "/admin/login",
            "/admin/session",
            "/health",
            "/ready",
            "/version",
            "/client-config",
            "/api/client-config",
            "/paper/templates",
            "/paper/overlays/sync",
            "/wps-api/v1/client/version",
            "/auth/me",
            "/wps-api/v1/auth/me",
            "/admin",
            "/admin/growth",
            "/admin/web",
            "/admin/web/tasks",
            "/admin/web/security",
            "/admin/web/runtime",
            "/admin/web/logs",
            "/admin/wps",
            "/admin/wps/users",
            "/admin/wps/devices",
            "/admin/wps/tasks",
            "/admin/wps/users/wusr_1",
            "/stats",
            "/monitor",
            "/ip",
            "/presets",
            "/presets/sync",
            "/presets/preset-1",
            "/status/task-1",
            "/api/status/task-1",
            "/download/file-1",
            "/api/download/file-1",
            "/log/task-1",
            "/__dev/reload",
        ),
        "POST": (
            "/upload",
            "/auth/register",
            "/auth/login",
            "/auth/logout",
            "/wps-api/v1/auth/register",
            "/wps-api/v1/auth/login",
            "/wps-api/v1/device/session",
            "/wps-api/v1/auth/logout",
            "/wps-api/v1/heartbeat",
            "/wps-api/v1/notifications/read",
            "/wps-api/v1/format/authorize",
            "/wps-api/v1/format/result",
            "/admin/wps/users/wusr_1/status",
            "/admin/wps/users/wusr_1/password",
            "/admin/wps/users/wusr_1/delete",
            "/admin/wps/users/wusr_1/notifications",
            "/admin/wps/devices/wdev_1/status",
            "/admin/login",
            "/admin/logout",
            "/ban",
            "/unban",
            "/limit",
            "/cleanup",
            "/presets",
            "/presets/preset-1",
        ),
        "PUT": (
            "/upload",
            "/paper/overlays/xizheng",
            "/presets/preset-1",
        ),
        "DELETE": (
            "/paper/overlays/xizheng",
            "/presets/preset-1",
        ),
    }
    matchers = {
        "GET": match_get_route,
        "POST": match_post_route,
        "PUT": match_put_route,
        "DELETE": match_delete_route,
    }

    for method, paths in route_samples.items():
        for path in paths:
            assert matchers[method](path).action != "not_found", (method, path)
            policy = route_request_policy(path, method, upload_limit=10_000_000)
            assert policy.gateway_required is True, (method, path)
            if method == "GET":
                assert policy.body_limit_bytes is None, (method, path)
            else:
                assert policy.body_limit_bytes is not None and policy.body_limit_bytes > 0, (
                    method,
                    path,
                )

    assert gateway_required("/future/new-route") is True
    assert route_request_policy(
        "/future/new-route", "POST", upload_limit=10_000_000
    ).body_limit_bytes == DEFAULT_BODY_LIMIT_BYTES


def test_prebody_rate_policy_covers_login_register_admin_and_device_bootstrap() -> None:
    for path in (
        "/auth/login",
        "/auth/register",
        "/admin/login",
        "/wps-api/v1/auth/login",
        "/wps-api/v1/auth/register",
        "/wps-api/v1/device/session",
    ):
        policy = prebody_rate_limit(path)
        assert policy is not None
        assert policy.window_seconds > 0
        assert policy.limit > 0


class _CostPreflightHandler:
    def __init__(self, *, length: int, peer_ip: str = "198.51.100.23") -> None:
        self.command = "POST"
        self.headers = {"Content-Length": str(length)}
        self.client_address = (peer_ip, 43210)
        self.errors: list[tuple[str, str, int, int]] = []

    def _json_error(self, code: str, message: str, status: int, *, retry_after: int = 0, **_kwargs) -> None:
        self.errors.append((code, message, status, retry_after))


def test_handler_cost_preflight_rejects_oversize_body_before_rate_limit(monkeypatch) -> None:
    handler = _CostPreflightHandler(length=DEFAULT_BODY_LIMIT_BYTES + 1)
    rate_calls: list[tuple] = []
    monkeypatch.setattr(handler_module, "MAX_SIZE", 10_000_000, raising=False)
    monkeypatch.setattr(handler_module, "_auth_rate_allow", lambda *args: rate_calls.append(args) or (True, 0), raising=False)

    allowed = Handler._request_cost_preflight.__wrapped__(handler, "/admin/login")

    assert allowed is False
    assert rate_calls == []
    assert handler.errors == [
        ("REQUEST_BODY_TOO_LARGE", "请求体过大", 413, 0),
    ]


def test_admin_login_prebody_rate_limit_uses_socket_peer_before_body(monkeypatch) -> None:
    handler = _CostPreflightHandler(length=128, peer_ip="198.51.100.77")
    rate_calls: list[tuple[str, str, int, int]] = []
    monkeypatch.setattr(handler_module, "MAX_SIZE", 10_000_000, raising=False)
    monkeypatch.setattr(handler_module, "_gateway_request_authorized", lambda *_args: False, raising=False)
    monkeypatch.setattr(
        handler_module,
        "_auth_rate_allow",
        lambda scope, key, window, limit: rate_calls.append((scope, key, window, limit)) or (False, 7),
        raising=False,
    )

    allowed = Handler._request_cost_preflight.__wrapped__(handler, "/admin/login")

    assert allowed is False
    assert rate_calls == [("admin-login-prebody-ip", "198.51.100.77", 600, 30)]
    assert handler.errors == [
        ("RATE_LIMITED", "请求过于频繁，请在 7 秒后重试", 429, 7),
    ]
