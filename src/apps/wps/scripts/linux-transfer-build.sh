#!/usr/bin/env bash
# Executed after the portable source capsule passes SHA-256 verification.
set -euo pipefail
if [[ "$(uname -s)" != "Linux" || "$(uname -m)" != "x86_64" ]]; then
  echo "LINUX_TARGET_UNSUPPORTED: Linux x86-64 required." >&2
  exit 1
fi
if [[ "$(id -u)" == "0" ]]; then
  echo "Run this builder as a normal desktop user, not root." >&2
  exit 1
fi
command -v dpkg-deb >/dev/null || { echo "dpkg-deb is required" >&2; exit 1; }
PYTHON=""
for candidate in python3.10 python3.9 python3.8 python3; do
  if command -v "$candidate" >/dev/null 2>&1 &&
      "$candidate" -c 'import sys; assert (3,8) <= sys.version_info[:2] < (3,11)' >/dev/null 2>&1; then
    PYTHON="$candidate"
    break
  fi
done
if [[ -z "$PYTHON" ]]; then
  echo "Python 3.8–3.10 is required, plus its venv module." >&2
  exit 1
fi
WORK_ROOT="$PWD"
BUILD_VENV="$WORK_ROOT/.linux-build-venv"
if [[ -e "$BUILD_VENV" ]]; then
  echo "Refusing to overwrite an existing venv: $BUILD_VENV" >&2
  exit 1
fi
"$PYTHON" -m venv "$BUILD_VENV" || {
  echo "Python venv unavailable: install matching python3-venv first." >&2
  exit 1
}
VENV_PY="$BUILD_VENV/bin/python"
# Requires network for Linux wheels unless the caller configured a trusted
# local pip mirror. Nothing here modifies installed WPS or system Python.
"$VENV_PY" -m pip install --disable-pip-version-check --upgrade   'setuptools>=68' wheel 'PyInstaller==6.22.0'
"$VENV_PY" -m pip install --disable-pip-version-check   --require-hashes -r requirements.lock
bash src/apps/wps/scripts/build-linux-deb.sh   --public-api-base-url '__PUBLIC_API_BASE_URL__' --python "$VENV_PY"
DEB="dist/wps-linux/wps-one-click-format___BUILD_VERSION___amd64.deb"
[[ -s "$DEB" ]] || { echo "Built .deb missing: $DEB" >&2; exit 1; }
DEST="$DOCXTOOL_TRANSFER_OUTPUT"
mkdir -p "$DEST"
if [[ -e "$DEST/$(basename "$DEB")" ]]; then
  echo "Refusing to overwrite existing Linux .deb in $DEST" >&2
  exit 1
fi
cp "$DEB" "$DEST/"
echo "LINUX_TRANSFER_DEB_BUILD_PASS: $DEST/$(basename "$DEB")"
echo "Install with: sudo apt install '$DEST/$(basename "$DEB")'"
echo "Start as normal user: docxtool-wps start"
echo "Real UOS/Kylin WPS compatibility remains NOT_RUN."
