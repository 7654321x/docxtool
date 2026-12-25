"""Reproducible Linux source-transfer capsule safety checks (not a Linux build)."""

from __future__ import annotations

import hashlib
import io
import json
from pathlib import Path
import tarfile

import pytest

from scripts import package_wps_linux_transfer as transfer


def test_transfer_manifest_is_complete_and_all_sources_are_integral():
    version = transfer.current_version()
    archive, manifest = transfer.archive_bytes(version)
    assert manifest["version"] == version
    assert len(manifest["sha256"]) >= 250
    with tarfile.open(fileobj=io.BytesIO(archive), mode="r:gz") as handle:
        names = set(handle.getnames())
        assert "docxtool-linux-source/transfer-manifest.json" in names
        for relative, expected in manifest["sha256"].items():
            extracted = handle.extractfile("docxtool-linux-source/" + relative)
            assert extracted is not None, relative
            assert hashlib.sha256(extracted.read()).hexdigest() == expected
        saved = json.load(handle.extractfile("docxtool-linux-source/transfer-manifest.json"))
        assert saved == manifest


def test_transfer_is_explicit_allowlist_and_never_includes_secret_config():
    names = [file.relative_to(transfer.ROOT).as_posix()
             for file in transfer.selected_files()]
    assert "src/apps/wps/scripts/linux-transfer-build.sh" in names
    assert "src/apps/wps/scripts/build-linux-deb.sh" in names
    assert "src/apps/wps/linux_runtime.py" in names
    assert "src/apps/wps/main.py" in names
    assert "requirements.lock" in names
    assert "pyproject.toml" in names
    assert all(not any(secret in name for secret in (
        "client-config.json", ".env", "node_modules", "__pycache__", ".git/"
    )) for name in names)
    assert all(not name.endswith((".ttf", ".otf", ".woff", ".woff2"))
               for name in names)


@pytest.mark.parametrize("origin", [
    "http://example.com", "https://example.com/path",
    "https://example.com;echo hacked",
    "https://user:password@example.com",
    "https://example.com\nmalicious",
])
def test_transfer_builder_rejects_unsafe_origin_without_writing(origin):
    with pytest.raises(RuntimeError, match="BUILD_ORIGIN"):
        transfer.make_transfer(origin)


def test_transfer_shell_builder_pins_api_origin_and_checks_native_arch():
    script = Path("src/apps/wps/scripts/linux-transfer-build.sh").read_text(
        encoding="utf-8"
    )
    assert 'uname -s' in script and 'uname -m' in script
    assert '--require-hashes -r requirements.lock' in script
    assert "'PyInstaller==6.22.0'" in script
    assert 'python3.10 python3.9 python3.8' in script
    assert '__PUBLIC_API_BASE_URL__' in script
    assert '__BUILD_VERSION__' in script
    assert 'DEB="dist/wps-linux/wps-one-click-format___BUILD_VERSION___amd64.deb"' in script
    assert 'LINUX_TRANSFER_DEB_BUILD_PASS' in script
