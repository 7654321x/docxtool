"""Stable local machine identity for Windows and Linux WPS clients."""

from __future__ import annotations

import hashlib
from pathlib import Path
import re
import sys


MACHINE_GUID_REGISTRY_PATH = r"SOFTWARE\Microsoft\Cryptography"
MACHINE_GUID_VALUE_NAME = "MachineGuid"
_MACHINE_CODE_RE = re.compile(r"^DCT-[0-9A-F]{4}(?:-[0-9A-F]{4}){3}$")


class MachineIdentityError(RuntimeError):
    """Stable failure raised when Windows cannot provide MachineGuid."""

    code = "WPS_MACHINE_ID_UNAVAILABLE"

    def __init__(self) -> None:
        super().__init__(self.code)


def read_machine_guid(*, registry=None) -> str:
    """Read MachineGuid without logging or returning it to the network layer."""
    if registry is None:
        if sys.platform != "win32":
            raise MachineIdentityError()
        try:
            import winreg
        except ImportError as exc:  # pragma: no cover - Windows supplies winreg
            raise MachineIdentityError() from exc
        registry = winreg

    try:
        access = registry.KEY_READ
        wow64 = getattr(registry, "KEY_WOW64_64KEY", 0)
        with registry.OpenKey(
            registry.HKEY_LOCAL_MACHINE,
            MACHINE_GUID_REGISTRY_PATH,
            0,
            access | wow64,
        ) as key:
            value, _value_type = registry.QueryValueEx(key, MACHINE_GUID_VALUE_NAME)
    except (OSError, AttributeError, TypeError, ValueError) as exc:
        raise MachineIdentityError() from exc

    if not isinstance(value, str) or not value.strip():
        raise MachineIdentityError()
    return value.strip()


def machine_code_from_guid(machine_guid: str) -> str:
    """Derive the readable machine code without exposing the source GUID."""
    if not isinstance(machine_guid, str) or not machine_guid.strip():
        raise MachineIdentityError()
    digest = hashlib.sha256(
        ("DocxTool-WPS-v1:" + machine_guid.strip()).encode("utf-8")
    ).hexdigest().upper()
    return "DCT-" + "-".join(digest[index:index + 4] for index in range(0, 16, 4))


def read_linux_machine_id(*, paths=None) -> str:
    """Read an OS-provided installation ID, never logging or transmitting it."""
    candidates = paths if paths is not None else (
        Path("/etc/machine-id"), Path("/var/lib/dbus/machine-id"),
    )
    for path in candidates:
        try:
            raw = Path(path).read_text(encoding="ascii").strip().lower()
        except (OSError, UnicodeError):
            continue
        if re.fullmatch(r"[0-9a-f]{32}", raw) and raw != "0" * 32:
            return raw
    raise MachineIdentityError()


def get_machine_code(*, registry=None) -> str:
    """Derive a stable platform-namespaced ID without exposing machine secrets."""
    if registry is not None or sys.platform == "win32":
        return machine_code_from_guid(read_machine_guid(registry=registry))
    if sys.platform == "linux":
        return machine_code_from_guid("linux:" + read_linux_machine_id())
    raise MachineIdentityError()


def is_machine_code(value: object) -> bool:
    """Return whether a value is in the canonical machine-code format."""
    return isinstance(value, str) and _MACHINE_CODE_RE.fullmatch(value) is not None
