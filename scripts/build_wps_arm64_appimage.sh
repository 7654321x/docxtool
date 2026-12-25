#!/usr/bin/env bash
# Native aarch64 Linux PyInstaller + AppImage, using the shared WPS package builder.
# Run in a disposable ARM64 container/runner as an unprivileged user.
set -euo pipefail
umask 077
if [[ $# -ne 3 ]]; then
  echo "Usage: bash scripts/build_wps_arm64_appimage.sh <https-api-origin> <python3.8-3.10> <extracted-appimagetool-AppRun>" >&2
  exit 2
fi
ORIGIN="$1"; PYTHON="$2"; TOOL="$3"
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
[[ "$(uname -s)" == Linux && "$(uname -m)" == aarch64 ]] || {
  echo "ARM64_NATIVE_HOST_REQUIRED" >&2; exit 1;
}
[[ "$(id -u)" != 0 ]] || { echo "ARM64_BUILD_REFUSES_ROOT" >&2; exit 1; }
[[ -x "$TOOL" ]] || { echo "ARM64_APPIMAGETOOL_MISSING" >&2; exit 1; }
"$PYTHON" - "$ORIGIN" <<'PY'
import sys
from urllib.parse import urlparse
assert (3, 8) <= sys.version_info[:2] < (3, 11), "ARM64_REQUIRES_PYTHON_3_8_TO_3_10"
url = urlparse(sys.argv[1])
assert url.scheme == "https" and url.hostname and url.path in ("", "/")
assert not (url.username or url.password or url.query or url.fragment or url.params), "ARM64_ORIGIN_INVALID"
PY
VERSION="$("$PYTHON" - <<'PY'
import pathlib, re
text = pathlib.Path("pyproject.toml").read_text(encoding="utf-8")
match = re.search(r'^version\s*=\s*"(\d+\.\d+\.\d+)"', text, re.M)
if not match:
    raise SystemExit("ARM64_VERSION_MISSING")
print(match.group(1))
PY
)"
OUT="$ROOT/dist/wps-linux"
PACKAGE="$OUT/wps-one-click-format_${VERSION}_arm64.deb"
APPIMAGE="$OUT/WPS一键排版工具-${VERSION}-aarch64.AppImage"
[[ ! -e "$PACKAGE" && ! -e "$APPIMAGE" ]] || {
  echo "ARM64_OUTPUT_EXISTS_REFUSE_OVERWRITE" >&2; exit 1;
}
bash src/apps/wps/scripts/build-linux-deb.sh --public-api-base-url "$ORIGIN" --python "$PYTHON"
[[ -s "$PACKAGE" ]] || { echo "ARM64_DEB_NOT_BUILT" >&2; exit 1; }
[[ "$(dpkg-deb -f "$PACKAGE" Architecture)" == arm64 ]] || {
  echo "ARM64_DEB_ARCH_INVALID" >&2; exit 1;
}
WORK="$(mktemp -d -t docxtool-aarch64-appimage.XXXXXXXX)"
trap 'rm -rf -- "$WORK"' EXIT
dpkg-deb -x "$PACKAGE" "$WORK/pkg"
ELF="$WORK/pkg/opt/docxtool-wps/docxtool-wps"
readelf -h "$ELF" | grep -q "Machine:.*AArch64" || {
  echo "ARM64_ELF_ARCH_INVALID" >&2; exit 1;
}
"$ELF" verify | grep -q WPS_APP_VERIFY_PASS || {
  echo "ARM64_ELF_VERIFY_FAILED" >&2; exit 1;
}
bash src/apps/wps/scripts/build-linux-appimage.sh \
  "$ELF" "$ROOT/src/apps/wps/images/taskpane.svg" "$TOOL" "$APPIMAGE" "$VERSION"
# GitHub/Docker runners normally have no FUSE. Extract SquashFS directly
# instead of requiring the AppImage runtime to mount itself.
OFFSET="$("$PYTHON" - "$APPIMAGE" <<'PY'
from pathlib import Path
import sys
image = Path(sys.argv[1]).read_bytes()
offset = image.find(b"hsqs")
if offset < 1024 or image.find(b"hsqs", offset + 4) != -1:
    raise SystemExit("ARM64_APPIMAGE_SQUASHFS_OFFSET_INVALID")
print(offset)
PY
)"
command -v unsquashfs >/dev/null || { echo "ARM64_UNSQUASHFS_REQUIRED" >&2; exit 1; }
unsquashfs -offset "$OFFSET" -d "$WORK/appdir" "$APPIMAGE" >/dev/null
[[ -x "$WORK/appdir/AppRun" ]] || { echo "ARM64_APPIMAGE_APPRUN_MISSING" >&2; exit 1; }
cmp -s "$WORK/appdir/usr/bin/docxtool-wps" "$ELF" || {
  echo "ARM64_APPIMAGE_ELF_MISMATCH" >&2; exit 1;
}
"$WORK/appdir/AppRun" verify | grep -q WPS_APP_VERIFY_PASS || {
  echo "ARM64_APPIMAGE_VERIFY_FAILED" >&2; exit 1;
}
sha256sum "$APPIMAGE" "$PACKAGE"
echo "ARM64_APPIMAGE_BUILD_PASS: $APPIMAGE"
echo "NOTE: Kylin ARM64 real WPS TaskPane, system policy and GUI remain NOT_RUN."
