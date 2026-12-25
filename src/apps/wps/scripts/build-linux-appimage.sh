#!/usr/bin/env bash
# Package an architecture-matching x86-64 or ARM64 Linux PyInstaller ELF.
# Follows the public AppDir/AppRun/appimagetool approach, not a UOS signature flow.
set -euo pipefail
umask 022

if [[ $# -lt 5 || $# -gt 6 ]]; then
  echo "Usage: bash build-linux-appimage.sh <frozen-linux-elf> <icon.svg> <appimagetool-extracted-AppRun> <output.AppImage> <version> [target-architecture]" >&2
  exit 2
fi
BINARY="$1"
ICON="$2"
APPIMAGETOOL="$3"
OUTPUT="$4"
VERSION="$5"

[[ "$(uname -s)" == Linux ]] || { echo "APPIMAGE_LINUX_REQUIRED" >&2; exit 1; }
# The ELF must match the selected target. Packaging can run on x86-64
# for an already-built native ARM64 ELF using ARCH=aarch64 appimagetool.
case "${6:-$(uname -m)}" in
  x86_64|amd64) ARCH_VALUE=x86_64; ELF_MACHINE="Advanced Micro Devices X86-64|X86-64" ;;
  aarch64|arm64) ARCH_VALUE=aarch64; ELF_MACHINE="AArch64|ARM aarch64" ;;
  *) echo "APPIMAGE_ARCH_UNSUPPORTED" >&2; exit 1 ;;
esac
[[ "$(id -u)" != 0 ]] || { echo "APPIMAGE_BUILD_REFUSES_ROOT" >&2; exit 1; }
[[ "$VERSION" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || {
  echo "APPIMAGE_VERSION_INVALID" >&2; exit 1;
}
[[ -s "$BINARY" && -s "$ICON" && -x "$APPIMAGETOOL" ]] || {
  echo "APPIMAGE_INPUT_MISSING" >&2; exit 1;
}
[[ "$OUTPUT" == *.AppImage && ! -e "$OUTPUT" ]] || {
  echo "APPIMAGE_OUTPUT_EXISTS_OR_INVALID" >&2; exit 1;
}
for program in readelf mktemp install grep chmod ln; do
  command -v "$program" >/dev/null || {
    echo "APPIMAGE_BUILD_MISSING_TOOL: $program" >&2; exit 1;
  }
done
readelf -h "$BINARY" | grep -Eq "Machine:.*($ELF_MACHINE)" || {
  echo "APPIMAGE_INPUT_ARCH_MISMATCH" >&2; exit 1;
}
WORK="$(mktemp -d -t wps-one-click-format-appdir.XXXXXXXX)"
cleanup() { rm -rf -- "$WORK"; }
trap cleanup EXIT
APPDIR="$WORK/WPSOneClickFormat.AppDir"
mkdir -p "$APPDIR/usr/bin"
install -m 0755 "$BINARY" "$APPDIR/usr/bin/docxtool-wps"
install -m 0644 "$ICON" "$APPDIR/docxtool-wps.svg"
ln -s docxtool-wps.svg "$APPDIR/.DirIcon"

cat > "$APPDIR/AppRun" <<'SH'
#!/bin/sh
HERE="$(dirname "$(readlink -f "$0")")"
if [ "$#" -eq 0 ]; then
  set -- start
fi
exec "$HERE/usr/bin/docxtool-wps" "$@"
SH
chmod 0755 "$APPDIR/AppRun"

cat > "$APPDIR/docxtool-wps.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=WPS一键排版工具
Comment=WPS一键排版工具本地公文和论文排版服务
Exec=docxtool-wps
Icon=docxtool-wps
Terminal=true
Categories=Office;Utility;
X-AppImage-Version=$VERSION
EOF
chmod 0644 "$APPDIR/docxtool-wps.desktop"

mkdir -p "$(dirname "$OUTPUT")"
ARCH="$ARCH_VALUE" "$APPIMAGETOOL" "$APPDIR" "$OUTPUT"
[[ -s "$OUTPUT" ]] || { echo "APPIMAGE_OUTPUT_MISSING" >&2; exit 1; }
chmod 0755 "$OUTPUT"
echo "DOCXTOOL_APPIMAGE_BUILD_PASS: $OUTPUT"
echo "NOTE: This AppImage is unsigned; UOS execution policy and WPS integration require real-host testing."
