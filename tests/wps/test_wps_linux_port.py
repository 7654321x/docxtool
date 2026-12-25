"""Linux UOS/Kylin compatibility contracts; does not claim live WPS host testing."""

from __future__ import annotations

from pathlib import Path
from xml.etree import ElementTree

import pytest

from apps.wps import device_identity, machine_identity, main as wps_main
from apps.wps import linux_runtime, platform_paths


@pytest.mark.parametrize('machine', ['x86_64', 'amd64', 'aarch64', 'arm64'])
def test_linux_cpu_architectures_accept_native_supported_build(monkeypatch, machine):
    monkeypatch.setattr(linux_runtime.sys, 'platform', 'linux')
    monkeypatch.setattr(linux_runtime.platform, 'machine', lambda: machine)
    monkeypatch.setattr(linux_runtime.os, 'geteuid', lambda: 10001, raising=False)
    assert linux_runtime.ensure_linux_compatibility() is None


def test_linux_cpu_architecture_rejects_unsupported(monkeypatch):
    monkeypatch.setattr(linux_runtime.sys, 'platform', 'linux')
    monkeypatch.setattr(linux_runtime.platform, 'machine', lambda: 'loongarch64')
    monkeypatch.setattr(linux_runtime.os, 'geteuid', lambda: 10001, raising=False)
    with pytest.raises(RuntimeError, match='WPS_LINUX_ARCH_UNSUPPORTED'):
        linux_runtime.ensure_linux_compatibility()


def test_windows_local_storage_root_is_unchanged(monkeypatch, tmp_path):
    monkeypatch.setattr(platform_paths.sys, "platform", "win32")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    assert platform_paths.wps_data_root() == tmp_path / "DocxTool" / "wps"


@pytest.mark.parametrize("xdg", ["", "relative/state", None])
def test_linux_data_root_uses_private_user_state(monkeypatch, tmp_path, xdg):
    monkeypatch.setattr(platform_paths.sys, "platform", "linux")
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    if xdg is None:
        monkeypatch.delenv("XDG_STATE_HOME", raising=False)
    else:
        monkeypatch.setenv("XDG_STATE_HOME", xdg)
    assert platform_paths.wps_data_root() == tmp_path / ".local" / "state" / "docxtool" / "wps"


def test_linux_data_root_respects_absolute_xdg_state(monkeypatch, tmp_path):
    monkeypatch.setattr(platform_paths.sys, "platform", "linux")
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    assert platform_paths.wps_data_root() == tmp_path / "docxtool" / "wps"


def test_linux_machine_identity_is_stable_and_os_namespaced(tmp_path, monkeypatch):
    path = tmp_path / "machine-id"
    path.write_text("a" * 32 + "\n", encoding="ascii")
    assert device_identity.read_linux_machine_id(paths=[path]) == "a" * 32
    monkeypatch.setattr(device_identity.sys, "platform", "linux")
    monkeypatch.setattr(device_identity, "read_linux_machine_id", lambda: "a" * 32)
    first = device_identity.get_machine_code()
    assert device_identity.is_machine_code(first)
    assert first == device_identity.machine_code_from_guid("linux:" + "a" * 32)
    assert first != device_identity.machine_code_from_guid("a" * 32)
    assert "a" * 32 not in first
    assert len(first) == 23


@pytest.mark.parametrize("contents", ["0" * 32, "uninitialized", "abc", "a" * 32 + "\nb" * 32])
def test_linux_invalid_machine_id_fails_closed(tmp_path, contents):
    path = tmp_path / "machine-id"
    path.write_text(contents, encoding="ascii")
    with pytest.raises(device_identity.MachineIdentityError):
        device_identity.read_linux_machine_id(paths=[path])


def test_linux_device_bootstrap_payload_keeps_server_contract(monkeypatch):
    monkeypatch.setattr(machine_identity.sys, "platform", "linux")
    monkeypatch.setattr(machine_identity, "get_machine_code", lambda registry=None: "DCT-AAAA-BBBB-CCCC-DDDD")
    payload = machine_identity.machine_registration_payload(device_name="Kylin-PC", app_version="6.0.23")
    assert payload == {
        "machine_code": "DCT-AAAA-BBBB-CCCC-DDDD",
        "device_name": "Kylin-PC",
        "platform": "linux",
        "app_version": "6.0.23",
    }
    assert "machine_id" not in payload and "ip" not in payload


def test_linux_machine_registration_never_writes_old_account_db(monkeypatch, tmp_path):
    monkeypatch.setattr(machine_identity, "get_machine_code",
                        lambda **_kwargs: "DCT-AAAA-BBBB-CCCC-DDDD")
    monkeypatch.setattr(machine_identity.sys, "platform", "linux")
    class Api:
        def identify_machine(self, payload):
            assert "session_token" not in payload and "device_secret" not in payload
            return {"machine_code": payload["machine_code"], "recorded": True}
    assert machine_identity.identify_machine(Api())["recorded"] is True
    assert not (tmp_path / "account.db").exists()


def test_linux_plugin_registration_preserves_other_addins(monkeypatch, tmp_path):
    monkeypatch.setattr(wps_main.sys, "platform", "linux")
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    target = wps_main._publish_xml_path()
    assert target == tmp_path / ".local" / "share" / "Kingsoft" / "wps" / "jsaddons" / "publish.xml"
    target.parent.mkdir(parents=True)
    target.write_text('<jsplugins><jspluginonline name="other" url="https://example.invalid"/></jsplugins>', encoding="utf-8")
    wps_main._publish_addin(3889)
    entries = ElementTree.parse(target).getroot().findall("jspluginonline")
    assert len(entries) == 2
    owned = [item for item in entries if item.get("name") == "docxtool-wps-app"]
    assert len(owned) == 1 and owned[0].get("url") == "http://127.0.0.1:3889/"
    assert "debug" not in owned[0].attrib
    assert owned[0].get("enable") == "enable_dev"
    wps_main._unpublish_addin()
    remaining = ElementTree.parse(target).getroot().findall("jspluginonline")
    assert [item.get("name") for item in remaining] == ["other"]


def test_linux_service_never_binds_before_bootstrap(monkeypatch, tmp_path):
    from apps.wps import machine_identity as session

    monkeypatch.setattr(linux_runtime.os, "umask", lambda _mode: 0)
    monkeypatch.setattr(linux_runtime, "ensure_linux_compatibility", lambda: None)
    monkeypatch.setattr(platform_paths, "wps_data_root", lambda: tmp_path / "state")
    def unavailable(_api):
        raise RuntimeError("WPS_PUBLIC_SERVER_UNAVAILABLE")
    monkeypatch.setattr(session, "identify_machine", unavailable)
    called = []
    with pytest.raises(RuntimeError, match="WPS_PUBLIC_SERVER_UNAVAILABLE"):
        linux_runtime.run_linux_service(
            api_factory=lambda: object(),
            service=lambda *_args, **_kwargs: called.append("started"),
        )
    assert called == []
    assert not (tmp_path / "state").exists()


def test_linux_service_uses_machine_runtime_without_account_auth(monkeypatch, tmp_path):
    from apps.wps import machine_identity as session

    monkeypatch.setattr(linux_runtime.os, "umask", lambda _mode: 0)
    monkeypatch.setattr(linux_runtime, "ensure_linux_compatibility", lambda: None)
    monkeypatch.setattr(platform_paths, "wps_data_root", lambda: tmp_path / "state")
    monkeypatch.setattr(session, "identify_machine", lambda api: {"machine_code": "DCT-1234-ABCD-5678-90EF", "recorded": True})
    monkeypatch.setattr(linux_runtime.signal, "signal", lambda sig, handler: None)
    calls = []
    def serve(port, runtime, *, stop_event):
        calls.append((port, runtime.summary()["machine_code"], stop_event.is_set()))
    assert linux_runtime.run_linux_service(
        0, api_factory=lambda: object(), service=serve,
    ) == 0
    assert calls == [(0, "DCT-1234-ABCD-5678-90EF", False)]
    assert (tmp_path / "state").is_dir()


def test_linux_deb_builder_supports_native_x86_arm64_and_https():
    path = Path("src/apps/wps/scripts/build-linux-deb.sh")
    shell = path.read_text(encoding="utf-8")
    assert 'uname -s' in shell and 'uname -m' in shell
    assert 'x86_64' in shell and 'aarch64' in shell and 'dpkg-deb' in shell
    assert 'PKG_ARCH=amd64' in shell and 'PKG_ARCH=arm64' in shell
    assert 'Architecture: $PKG_ARCH' in shell
    assert 'parsed.scheme != "https"' in shell
    assert '--onefile' in shell and '--exclude-module PySide2' in shell
    assert 'client-config.json' in shell and 'os.environ' not in shell
    assert 'XDG_STATE_HOME' not in shell
    assert '--no-build-isolation' in shell
    assert 'BUILD_VERSION_MISMATCH' in shell
    assert 'LINUX_DEB_BUILD_PASS' in shell
