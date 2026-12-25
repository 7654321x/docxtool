"""Validate the optional, unsigned Linux AppImage packaging contract."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "src/apps/wps/scripts/build-linux-appimage.sh"


def test_appimage_builder_preserves_service_entrypoint_and_nonroot_boundaries():
    text = SCRIPT.read_text(encoding="utf-8")
    assert 'APPIMAGE_BUILD_REFUSES_ROOT' in text
    assert 'APPIMAGE_LINUX_REQUIRED' in text
    assert '${6:-$(uname -m)}' in text  # optional cross-arch packaging after native ELF freeze
    assert 'aarch64|arm64) ARCH_VALUE=aarch64' in text
    assert 'APPIMAGE_OUTPUT_EXISTS_OR_INVALID' in text
    assert 'APPIMAGE_INPUT_ARCH_MISMATCH' in text
    assert 'exec "$HERE/usr/bin/docxtool-wps" "$@"' in text
    assert 'set -- start' in text
    assert 'X-AppImage-Version=$VERSION' in text
    assert 'Terminal=true' in text
    assert 'APPIMAGE_OUTPUT_MISSING' in text
    assert 'UOS execution policy and WPS integration require real-host testing' in text


def test_appimage_builder_keeps_tool_and_frozen_binary_separate():
    text = SCRIPT.read_text(encoding="utf-8")
    assert 'install -m 0755 "$BINARY" "$APPDIR/usr/bin/docxtool-wps"' in text
    assert 'install -m 0644 "$ICON" "$APPDIR/docxtool-wps.svg"' in text
    assert 'ln -s docxtool-wps.svg "$APPDIR/.DirIcon"' in text
    assert 'ARCH="$ARCH_VALUE" "$APPIMAGETOOL" "$APPDIR" "$OUTPUT"' in text
    assert 'dpkg-deb --build' not in text
    assert 'curl ' not in text and 'wget ' not in text


def test_arm64_build_workflow_requires_native_elf_and_checks_both_outputs():
    build = (ROOT / 'scripts/build_wps_arm64_appimage.sh').read_text(encoding='utf-8')
    workflow = (ROOT / '.github/workflows/build-wps-linux-arm64.yml').read_text(encoding='utf-8')
    assert 'ARM64_NATIVE_HOST_REQUIRED' in build
    assert 'ARM64_BUILD_REFUSES_ROOT' in build
    assert 'ARM64_OUTPUT_EXISTS_REFUSE_OVERWRITE' in build
    assert 'wps-one-click-format_${VERSION}_arm64.deb' in build
    assert 'Machine:.*AArch64' in build
    assert 'WPS_APP_VERIFY_PASS' in build
    assert 'ARM64_APPIMAGE_BUILD_PASS' in build
    assert 'unsquashfs -offset' in build
    assert 'ARM64_APPIMAGE_ELF_MISMATCH' in build
    assert 'squashfs-tools' in workflow
    assert 'ubuntu-22.04-arm' in workflow
    assert 'python:3.10-slim-bullseye' in workflow
    assert 'PyInstaller==6.22.0' in workflow
    assert '--require-hashes -r requirements.lock' in workflow
    assert 'workflow_dispatch' in workflow
    assert 'contents: read' in workflow
    assert 'upload-artifact@v4' in workflow
    assert 'action-gh-release' not in workflow
