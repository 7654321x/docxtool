#!/usr/bin/env bash
# Call from WSL. Builds one universal Linux CPU architecture for UOS/Kylin.
# Debian bullseye build containers are not official UOS/Kylin runtimes.
set -euo pipefail
if [[ $# -ne 4 ]]; then
  echo "Usage: build-linux-target.sh <source-tar.gz> <output-dir> <x86_64|aarch64> <version>" >&2
  exit 2
fi
SOURCE="$1"; OUTPUT="$2"; ARCH="$3"; VERSION="$4"
case "$ARCH" in
  x86_64|aarch64) ;;
  *) echo "RELEASE_TARGET_UNSUPPORTED" >&2; exit 2;;
esac
[[ -s "$SOURCE" && -d "$OUTPUT" ]] || { echo "RELEASE_INPUT_MISSING" >&2; exit 1; }
[[ "$VERSION" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || { echo "RELEASE_VERSION_INVALID" >&2; exit 1; }
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
COMPOSE="$ROOT/scripts/release/compose.yaml"
SERVICE="linux_${ARCH}"
IMAGE="docxtool-release-linux-${ARCH}:py310-bullseye"
PLATFORM="linux/amd64"
PKG_ARCH="amd64"
APP_ARCH="x86_64"
if [[ "$ARCH" == aarch64 ]]; then
  PLATFORM="linux/arm64"; PKG_ARCH="arm64"; APP_ARCH="aarch64"
fi
DEB="wps-one-click-format_${VERSION}_${PKG_ARCH}.deb"
APP="WPS一键排版工具-${VERSION}-${APP_ARCH}.AppImage"
[[ ! -e "$OUTPUT/$DEB" && ! -e "$OUTPUT/$APP" ]] || {
  echo "RELEASE_STAGING_CONFLICT" >&2; exit 1;
}
WORK="$(mktemp -d -t docxtool-release-${SERVICE}.XXXXXXXX)"
# Only clean this task-created isolated WSL build directory on success.
mkdir -p "$WORK/source" "$WORK/results" "$WORK/home"
cp "$SOURCE" "$WORK/source.tar.gz"
tar -xzf "$WORK/source.tar.gz" -C "$WORK/source"
chown -R 10001:10001 "$WORK"
echo "BUILD_PROFILE=$SERVICE OS_ROOTFS=Debian_bullseye NOT_NATIVE_UOS_KYLIN"
docker compose -f "$COMPOSE" --profile linux build "$SERVICE"
docker run --rm --platform "$PLATFORM" -v "$WORK:/work" \
  -e HOME=/work/home -e TMPDIR=/tmp "$IMAGE" /bin/bash -lc '
  set -euo pipefail
  cd /work/source/docxtool-linux-source
  python -m venv /work/venv
  /work/venv/bin/python -m pip install --disable-pip-version-check --no-cache-dir \
    "setuptools>=68" wheel "PyInstaller==6.22.0"
  /work/venv/bin/python -m pip install --disable-pip-version-check --no-cache-dir \
    --require-hashes -r requirements.lock
  bash src/apps/wps/scripts/build-linux-deb.sh \
    --public-api-base-url https://docx.toolpp.cn --python /work/venv/bin/python
  dpkg-deb -f "dist/wps-linux/'"$DEB"'" Architecture | grep -qx "'"$PKG_ARCH"'"
  dpkg-deb -x "dist/wps-linux/'"$DEB"'" /work/results/extracted
  /work/results/extracted/opt/docxtool-wps/docxtool-wps verify | grep -q WPS_APP_VERIFY_PASS
  cp "dist/wps-linux/'"$DEB"'" /work/results/'"$DEB"'
  '
# Package the already architecture-native ELF with an amd64 appimagetool.
# Its runtime is selected using ARCH and embedded for the TARGET architecture.
docker compose -f "$COMPOSE" --profile linux build linux_x86_64
docker run --rm --platform linux/amd64 -v "$WORK:/work" \
  -v "$ROOT/src/apps/wps/scripts/build-linux-appimage.sh:/input/build-appimage.sh:ro" \
  -v "$ROOT/src/apps/wps/images/taskpane.svg:/input/icon.svg:ro" \
  -e HOME=/work/home -e TMPDIR=/tmp "docxtool-release-linux-x86_64:py310-bullseye" \
  /bin/bash -lc '
  set -euo pipefail
  TOOL=/work/home/appimagetool.AppImage
  python - "$TOOL" <<\PYTOOL
import pathlib, sys, urllib.request
url = "https://github.com/AppImage/appimagetool/releases/download/1.9.1/appimagetool-x86_64.AppImage"
with urllib.request.urlopen(url, timeout=120) as response:
    data = response.read()
if len(data) < 1000000 or data[:4] != b"\x7fELF":
    raise SystemExit("APPIMAGETOOL_DOWNLOAD_INVALID")
pathlib.Path(sys.argv[1]).write_bytes(data)
PYTOOL
  chmod 0755 "$TOOL"
  cd /work/home
  "$TOOL" --appimage-extract >/dev/null
  bash /input/build-appimage.sh /work/results/extracted/opt/docxtool-wps/docxtool-wps \
    /input/icon.svg /work/home/squashfs-root/AppRun \
    /work/results/'"$APP"' '"$VERSION"' '"$ARCH"'
  python - /work/results/'"$APP"' <<\PY
import pathlib,struct,sys
b=pathlib.Path(sys.argv[1]).read_bytes()
valid=[]
offset=0
while True:
 offset=b.find(b"hsqs",offset)
 if offset<0: break
 if offset>=1024 and len(b)-offset>=48:
  fields=struct.unpack_from("<IIIIIHHHHHH",b,offset)
  major,minor=fields[9:11]
  block_size=fields[3]
  bytes_used=struct.unpack_from("<Q",b,offset+40)[0]
  if (major==4 and minor==0 and 4096<=block_size<=1048576
      and block_size&(block_size-1)==0 and bytes_used>=96
      and offset+bytes_used<=len(b)):
   valid.append(offset)
 offset+=4
if len(valid)!=1: raise SystemExit("INVALID_SQUASHFS_OFFSET")
pathlib.Path("/work/results/squashfs.offset").write_text(str(valid[0]))
PY
  unsquashfs -offset "$(cat /work/results/squashfs.offset)" \
    -d /work/results/appdir /work/results/'"$APP"' >/dev/null
  cmp /work/results/appdir/usr/bin/docxtool-wps \
    /work/results/extracted/opt/docxtool-wps/docxtool-wps
  '
# No overwrite on publication: staging folder is caller-created and unique.
for NAME in "$DEB" "$APP"; do
  cp -n -- "$WORK/results/$NAME" "$OUTPUT/$NAME"
  cmp -s "$WORK/results/$NAME" "$OUTPUT/$NAME" || {
    echo "RELEASE_STAGE_COPY_MISMATCH" >&2; exit 1;
  }
  sha256sum "$OUTPUT/$NAME"
done
echo "LINUX_ARCH_BUILD_PASS: $ARCH (UOS/Kylin real WPS host NOT_RUN)"
rm -rf -- "$WORK"
