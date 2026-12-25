"""Machine-code registration for the default WPS client.

The machine code is a locally derived, untrusted public label. Registration is
anonymous telemetry, never authentication: no account credentials, device
secrets, sessions, Bearer tokens or historical records are involved.
"""

from __future__ import annotations

import socket
import sys

from docxtool.version import package_version
from .device_identity import get_machine_code
from .public_api import PublicApiError

# Fields that would indicate the server leaked or accepted an authenticated
# identity through a public machine label.
_PRIVATE_RESPONSE_FIELDS = (
    "session_token",
    "user",
    "device",
    "user_id",
    "device_id",
    "notifications",
    "credential_hash",
    "device_secret",
)


def machine_registration_payload(
    *,
    registry=None,
    device_name: str | None = None,
    app_version: str | None = None,
) -> dict:
    """Build the registration payload without any client-supplied network data."""
    machine_code = get_machine_code(registry=registry)
    normalized_name = (device_name if device_name is not None else socket.gethostname()).strip()
    is_linux = sys.platform == "linux"
    return {
        "machine_code": machine_code,
        "device_name": normalized_name or ("Linux 设备" if is_linux else "Windows 设备"),
        "platform": "linux" if is_linux else "windows",
        "app_version": app_version or package_version(),
    }


def identify_machine(api, *, registry=None, device_name=None) -> dict:
    """Record a machine label; never generate credentials or resume a session.

    A public label is not an authorization requirement, so a transport failure,
    HTTP 429 or a server-side 5xx failure returns ``recorded=False`` and local
    services can start, including when a gateway returns a non-WPS error body.
    Formatting still requires a successful recognition relay. Client faults
    (4xx), malformed successful responses and identity leakage raise instead of
    pretending the registration succeeded.
    """
    payload = machine_registration_payload(registry=registry, device_name=device_name)
    machine_code = payload["machine_code"]
    try:
        result = api.identify_machine(payload)
    except PublicApiError as exc:
        if exc.degradable or 500 <= exc.status < 600:
            return {"machine_code": machine_code, "recorded": False}
        raise
    if not isinstance(result, dict) or result.get("recorded") is not True:
        raise RuntimeError("WPS_MACHINE_IDENTIFY_INVALID")
    if result.get("machine_code") != machine_code:
        raise RuntimeError("WPS_DEVICE_MACHINE_CODE_MISMATCH")
    if any(key in result for key in _PRIVATE_RESPONSE_FIELDS):
        raise RuntimeError("WPS_MACHINE_IDENTIFY_PRIVATE_DATA")
    return {"machine_code": machine_code, "recorded": True}


__all__ = ["identify_machine", "machine_registration_payload"]
