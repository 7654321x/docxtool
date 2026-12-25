"""Current machine-code identity contracts; retired device session tests removed."""
from __future__ import annotations

import pytest

from apps.wps import machine_identity
from apps.wps.device_identity import (
    MachineIdentityError,
    get_machine_code,
    is_machine_code,
    machine_code_from_guid,
)

class _Registry:
    HKEY_LOCAL_MACHINE = object()
    KEY_READ = 0x20019
    KEY_WOW64_64KEY = 0x100

    def __init__(self, value):
        self.value = value

    def OpenKey(self, *_args):  # noqa: N802
        if isinstance(self.value, BaseException):
            raise self.value
        return self

    def QueryValueEx(self, *_args):  # noqa: N802
        return self.value, 1

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False


def test_machine_code_is_stable_and_does_not_expose_machine_guid():
    machine_guid = "9f6d6b4e-4c8e-4f44-9fd8-0123456789ab"

    first = machine_code_from_guid(machine_guid)
    second = get_machine_code(registry=_Registry(machine_guid))

    assert first == second
    assert is_machine_code(first)
    assert machine_guid not in first


def test_machine_code_fails_stably_when_machine_guid_is_unavailable():
    with pytest.raises(MachineIdentityError) as exc_info:
        get_machine_code(registry=_Registry(OSError("registry unavailable")))

    assert str(exc_info.value) == "WPS_MACHINE_ID_UNAVAILABLE"


@pytest.mark.parametrize("platform_name,platform_label", [("win32", "windows"), ("linux", "linux")])
def test_machine_registration_payload_contains_only_public_metadata(monkeypatch, platform_name, platform_label):
    monkeypatch.setattr(machine_identity.sys, "platform", platform_name)
    machine_code = "DCT-1234-ABCD-5678-90EF"
    monkeypatch.setattr(machine_identity, "get_machine_code", lambda **_kwargs: machine_code)
    monkeypatch.setattr(machine_identity, "package_version", lambda: "5.8.9")

    payload = machine_identity.machine_registration_payload(
        registry=_Registry("machine-guid"),
        device_name="DESKTOP-ABC",
    )

    assert payload == {
        "machine_code": machine_code,
        "device_name": "DESKTOP-ABC",
        "platform": platform_label,
        "app_version": "5.8.9",
    }
    assert not {"ip", "client_ip", "remote_ip", "location"} & set(payload)
