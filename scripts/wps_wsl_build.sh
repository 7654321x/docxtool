#!/usr/bin/env bash
# Execute from Ubuntu WSL2, never from Windows bash emulation.
set -euo pipefail
if [[ $# -ne 3 ]]; then
  echo "Usage: bash wps_wsl_build.sh <capsule.run> <output-dir> <version>" >&2
  exit 2
fi
CAPSULE="$1"
OUTPUT="$2"
VERSION="$3"
[[ "$(uname -s)" == "Linux" && "$(uname -m)" == "x86_64" ]] || {
  echo "WSL_NATIVE_BUILD_REQUIRES_LINUX_X86_64" >&2; exit 1;
}
[[ "$(id -u)" != "0" ]] || { echo "WSL_NATIVE_BUILD_REFUSES_ROOT" >&2; exit 1; }
[[ "$VERSION" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || {
  echo "WSL_BUILD_VERSION_INVALID" >&2; exit 1;
}
[[ -f "$CAPSULE" ]] || { echo "WSL_BUILD_CAPSULE_MISSING" >&2; exit 1; }
for binary in dpkg-deb bash cp sha256sum mktemp; do
  command -v "$binary" >/dev/null || {
    echo "WSL_BUILD_MISSING_COMMAND: $binary" >&2; exit 1;
  }
done
WORK="$(mktemp -d -t docxtool-wsl-deb.XXXXXXXX)"
cleanup() { rm -rf -- "$WORK"; }
trap cleanup EXIT
cp -- "$CAPSULE" "$WORK/"
cd "$WORK"
bash "./$(basename "$CAPSULE")"
DEB="$WORK/wps-one-click-format-linux-output/wps-one-click-format_${VERSION}_amd64.deb"
[[ -s "$DEB" ]] || { echo "WSL_NATIVE_DEB_MISSING" >&2; exit 1; }
PKG="$(dpkg-deb -f "$DEB" Package)"
ARCH="$(dpkg-deb -f "$DEB" Architecture)"
DEB_VERSION="$(dpkg-deb -f "$DEB" Version)"
[[ "$PKG" == "docxtool-wps" && "$ARCH" == "amd64" && "$DEB_VERSION" == "$VERSION" ]] || {
  echo "WSL_NATIVE_DEB_METADATA_INVALID" >&2; exit 1;
}
mkdir -p -- "$OUTPUT"
TARGET="$OUTPUT/$(basename "$DEB")"
[[ ! -e "$TARGET" ]] || { echo "WSL_NATIVE_DEB_EXISTS: $TARGET" >&2; exit 1; }
cp -- "$DEB" "$TARGET"
cmp -s "$DEB" "$TARGET" || { echo "WSL_NATIVE_DEB_COPY_CORRUPT" >&2; exit 1; }
sha256sum "$TARGET"
echo "WSL_NATIVE_DEB_CREATED: $TARGET"
