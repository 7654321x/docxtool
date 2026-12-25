"""Central request-cost and gateway policy for the public Web handler.

Every HTTP route derives its public-gateway requirement, pre-body size limit, and
pre-body rate-limit phase from this module. Business handlers may impose
stricter limits after this gate.
"""

from __future__ import annotations

from dataclasses import dataclass

from docxtool.wps_server.diagnostic_contract import MAX_BYTES as WPS_DIAGNOSTIC_MAX_BYTES


DEFAULT_BODY_LIMIT_BYTES = 128 * 1024
SYNC_BODY_LIMIT_BYTES = 2 * 1024 * 1024
DIRECT_ORIGIN_PATHS = frozenset()


@dataclass(frozen=True)
class PreBodyRateLimit:
    scope: str
    window_seconds: int
    limit: int


@dataclass(frozen=True)
class RouteRequestPolicy:
    gateway_required: bool
    body_limit_bytes: int | None
    prebody_rate_limit: PreBodyRateLimit | None


_PREBODY_RATE_LIMITS = {
    "/auth/login": PreBodyRateLimit("login-prebody-ip", 600, 60),
    "/auth/register": PreBodyRateLimit("register-prebody-ip", 3600, 10),
    "/admin/login": PreBodyRateLimit("admin-login-prebody-ip", 600, 30),
    "/wps-api/v1/auth/login": PreBodyRateLimit("wps-login-prebody-ip", 600, 60),
    "/wps-api/v1/auth/register": PreBodyRateLimit("wps-register-prebody-ip", 3600, 10),
    "/wps-api/v1/device/session": PreBodyRateLimit("wps-device-prebody-ip", 600, 120),
    "/wps-api/v1/recognition/relay": PreBodyRateLimit("wps-recognition-relay-ip", 600, 1800),
    "/wps-api/v1/machine/format-result": PreBodyRateLimit("wps-machine-result-ip", 600, 1800),
    "/wps-api/v1/machine/format-diagnostic": PreBodyRateLimit("wps-machine-diagnostic-ip", 600, 180),
}


def gateway_required(path: str) -> bool:
    """Return whether a route is covered by the public gateway in secured deployments."""

    return True


def _body_limit(path: str, method: str, *, upload_limit: int) -> int | None:
    if str(method or "").upper() not in {"POST", "PUT", "DELETE"}:
        return None
    if path == "/upload":
        return max(0, int(upload_limit))
    if path == "/wps-api/v1/recognition/relay":
        return min(max(0, int(upload_limit)), 8 * 1024 * 1024)
    if path == "/wps-api/v1/machine/format-diagnostic":
        return WPS_DIAGNOSTIC_MAX_BYTES
    if path in {"/presets/sync", "/paper/overlays/sync"}:
        return SYNC_BODY_LIMIT_BYTES
    return DEFAULT_BODY_LIMIT_BYTES


def route_request_policy(path: str, method: str, *, upload_limit: int) -> RouteRequestPolicy:
    """Resolve the complete pre-dispatch request policy for one route."""

    normalized_path = str(path or "")
    return RouteRequestPolicy(
        gateway_required=gateway_required(normalized_path),
        body_limit_bytes=_body_limit(normalized_path, method, upload_limit=upload_limit),
        prebody_rate_limit=_PREBODY_RATE_LIMITS.get(normalized_path),
    )


def request_body_limit(path: str, method: str, *, upload_limit: int) -> int | None:
    """Return the maximum accepted Content-Length before the body is read."""

    return route_request_policy(path, method, upload_limit=upload_limit).body_limit_bytes


def prebody_rate_limit(path: str) -> PreBodyRateLimit | None:
    """Return the IP rate-limit policy that must run before reading a body."""

    return _PREBODY_RATE_LIMITS.get(str(path or ""))


__all__ = [
    "DEFAULT_BODY_LIMIT_BYTES",
    "DIRECT_ORIGIN_PATHS",
    "SYNC_BODY_LIMIT_BYTES",
    "PreBodyRateLimit",
    "RouteRequestPolicy",
    "gateway_required",
    "prebody_rate_limit",
    "request_body_limit",
    "route_request_policy",
]
