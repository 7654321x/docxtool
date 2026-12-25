#!/usr/bin/env bash
# Build architecture-native x86-64 or ARM64 Debian package for UOS/Kylin test.
# This script must run on Linux using the intended oldest-supported glibc.
set -euo pipefail
umask 077

usage() {
  printf 'Usage: %s --public-api-base-url https://your-origin.example [--python /path/to/python]\n' "$0" >&2
  exit 2
}
ORIGIN=""
PYTHON="python3"
while (($#)); do
  case "$1" in
    --public-api-base-url) (($# >= 2)) || usage; ORIGIN="$2"; shift 2 ;;
    --python) (($# >= 2)) || usage; PYTHON="$2"; shift 2 ;;
    *) usage ;;
  esac
done
[[ -n "$ORIGIN" ]] || usage
[[ "$(uname -s)" == "Linux" ]] || { echo "Build only on Linux" >&2; exit 1; }
case "$(uname -m)" in
  x86_64|amd64) PKG_ARCH=amd64 ;;
  aarch64|arm64) PKG_ARCH=arm64 ;;
  *) echo "LINUX_BUILD_ARCH_UNSUPPORTED" >&2; exit 1 ;;
esac
for command in dpkg-deb "$PYTHON"; do
  command -v "$command" >/dev/null || { echo "Missing: $command" >&2; exit 1; }
done
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../../.." && pwd)"
cd "$ROOT"
export PYTHONPATH="$ROOT/src${PYTHONPATH:+:$PYTHONPATH}"
"$PYTHON" - "$ORIGIN" <<'PY'
import sys
from urllib.parse import urlparse
origin = sys.argv[1]
parsed = urlparse(origin)
if (parsed.scheme != "https" or not parsed.hostname or parsed.username or
        parsed.password or parsed.path not in ("", "/") or parsed.query or
        parsed.fragment or parsed.params):
    raise SystemExit("Production public API must be a bare HTTPS origin")
if not (3, 8) <= sys.version_info[:2] < (3, 11):
    raise SystemExit("Requires Python 3.8–3.10 on the Linux build host")
import PyInstaller  # noqa: F401 (build dependency, not a runtime requirement)
PY
# The build venv may still contain older project dist-info. Refresh only the
# editable project metadata, not the locked dependencies, before freezing.
"$PYTHON" -m pip install --no-deps --no-build-isolation -e "$ROOT"
VERSION="$("$PYTHON" - <<'PY'
from docxtool.version import _SOURCE_VERSION, package_version
runtime_version = package_version()
if runtime_version != _SOURCE_VERSION:
    raise SystemExit("BUILD_VERSION_MISMATCH: checkout and installed metadata differ")
print(_SOURCE_VERSION)
PY
)"
[[ "$VERSION" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || { echo "Bad package version" >&2; exit 1; }
BUILD_ROOT="$ROOT/local_recycle/test-runs/wps-linux-build/$VERSION-$PKG_ARCH"
[[ ! -e "$BUILD_ROOT" ]] || { echo "Build work directory already exists: $BUILD_ROOT" >&2; exit 1; }
OUT="$ROOT/dist/wps-linux"
mkdir -p "$BUILD_ROOT" "$OUT"
STAGE="$BUILD_ROOT/stage"
mkdir -p "$STAGE"

# Stage only public TaskPane assets. Never copy .env, tokens, runtime DBs or build caches.
"$PYTHON" - "$ROOT/src/apps/wps" "$STAGE" "$ORIGIN" <<'PY'
import json
from pathlib import Path
import shutil
import sys

source, dest, api = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]
allowed = {".js", ".html", ".css", ".json", ".xml", ".svg", ".png", ".webp", ".ico"}
skip_names = {"client-config.json", "package-lock.json"}
for path in source.rglob("*"):
    if not path.is_file() or path.suffix.lower() not in allowed:
        continue
    rel = path.relative_to(source)
    if (path.name in skip_names or any(part in {
        "node_modules", "__pycache__", "runtime", "logs", "dist", ".git",
    } for part in rel.parts)):
        continue
    target = dest / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(path, target)
(dest / "client-config.json").write_text(
    json.dumps({"public_api_base_url": api.rstrip("/")}) + "\n", encoding="utf-8"
)
PY
"$PYTHON" -m PyInstaller --noconfirm --clean --onefile \
  --name docxtool-wps --paths "$ROOT/src" \
  --distpath "$BUILD_ROOT/py-dist" --workpath "$BUILD_ROOT/py-work" \
  --specpath "$BUILD_ROOT" \
  --collect-submodules docxtool --collect-submodules apps.paper \
  --collect-submodules apps.wps.control \
  --collect-data docxtool --collect-data apps.paper \
  --hidden-import apps.wps.linux_runtime \
  --exclude-module winreg --exclude-module PySide2 \
  --exclude-module apps.wps.windows_startup \
  --exclude-module apps.wps.desktop_runtime \
  --add-data "$STAGE:." \
  --add-data "$ROOT/src/apps/paper/resources/templates:apps/paper/resources/templates" \
  "$ROOT/src/wps.py"
EXE="$BUILD_ROOT/py-dist/docxtool-wps"
"$EXE" verify | grep -q 'WPS_APP_VERIFY_PASS' || {
  echo "Frozen WPS resource verification failed" >&2; exit 1;
}

PKG="$BUILD_ROOT/pkg"
mkdir -p "$PKG/DEBIAN" "$PKG/opt/docxtool-wps" "$PKG/usr/share/applications" "$PKG/usr/bin"
cp "$EXE" "$PKG/opt/docxtool-wps/docxtool-wps"
chmod 0755 "$PKG/opt/docxtool-wps/docxtool-wps"
cat > "$PKG/DEBIAN/control" <<EOF
Package: docxtool-wps
Version: $VERSION
Section: office
Priority: optional
Architecture: $PKG_ARCH
Maintainer: WPS一键排版工具
Depends: libc6
Description: WPS one-click formatting tool for compatible UOS and Kylin Linux desktops
 Reuses the existing WPS JavaScript add-in and local DOCX formatting engine.
EOF
cat > "$PKG/usr/share/applications/docxtool-wps.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=WPS一键排版工具
Comment=启动 WPS一键排版工具插件服务
Exec=/opt/docxtool-wps/docxtool-wps start
Icon=applications-office
Terminal=true
Categories=Office;Utility;
EOF
cat > "$PKG/usr/bin/docxtool-wps" <<'EOF'
#!/bin/sh
exec /opt/docxtool-wps/docxtool-wps "$@"
EOF
chmod 0755 "$PKG/usr/bin/docxtool-wps"
find "$PKG" -type d -exec chmod 0755 {} +
chmod 0644 "$PKG/DEBIAN/control" "$PKG/usr/share/applications/docxtool-wps.desktop"
DEB="$OUT/wps-one-click-format_${VERSION}_${PKG_ARCH}.deb"
[[ ! -e "$DEB" ]] || { echo "Refusing to overwrite existing package: $DEB" >&2; exit 1; }
dpkg-deb --root-owner-group --build "$PKG" "$DEB"
dpkg-deb --info "$DEB"
echo "LINUX_DEB_BUILD_PASS: $DEB"
echo "NOTE: WPS real-host compatibility must still be tested on UOS and Kylin."
