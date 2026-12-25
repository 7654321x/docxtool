"""Build a verified .run source-build capsule on Windows for UOS/Kylin Linux.

This does NOT manufacture a Linux binary on Windows. After transfer, the .run
builds a native .deb on a real x86-64 Linux machine using an isolated venv.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
from pathlib import Path
import re
import tarfile
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
PREFIX = "docxtool-linux-source"
SUFFIXES = {".py", ".json", ".js", ".html", ".css", ".svg", ".png",
            ".webp", ".xml", ".ico", ".yaml", ".yml", ".toml", ".sh", ".md"}
SKIP_PARTS = {".git", ".venv", "__pycache__", "node_modules", "runtime",
              "logs", "dist", "build", ".pytest_cache", ".ruff_cache"}
SKIP_NAMES = {"client-config.json", "package-lock.json", ".env", ".env.example"}
HEADER = """#!/usr/bin/env bash
set -euo pipefail
if [[ "$(uname -s)" != "Linux" || "$(uname -m)" != "x86_64" ]]; then
  echo "This Linux builder requires Linux x86-64." >&2
  exit 1
fi
if [[ "$(id -u)" == "0" ]]; then
  echo "Run the builder as a normal user, not root." >&2
  exit 1
fi
for tool in tail sha256sum tar mktemp; do
  command -v "$tool" >/dev/null || { echo "Missing: $tool" >&2; exit 1; }
done
START_DIR="$PWD"
TEMP_ROOT="$(mktemp -d -t docxtool-build-XXXXXXXX)"
trap 'rm -rf -- "$TEMP_ROOT"' EXIT
tail -c __SIZE__ "$0" > "$TEMP_ROOT/project.tar.gz"
ACTUAL="$(sha256sum "$TEMP_ROOT/project.tar.gz" | cut -d' ' -f1)"
if [[ "$ACTUAL" != "__HASH__" ]]; then
  echo "TRANSFER_SHA256_MISMATCH: file damaged during transfer." >&2
  exit 1
fi
tar -xzf "$TEMP_ROOT/project.tar.gz" -C "$TEMP_ROOT"
export DOCXTOOL_TRANSFER_OUTPUT="$START_DIR/wps-one-click-format-linux-output"
cd "$TEMP_ROOT/docxtool-linux-source"
bash src/apps/wps/scripts/linux-transfer-build.sh
exit 0
# Compressed source payload follows; only the verified archive is executed.
__SOURCE_PAYLOAD__
"""


def current_version() -> str:
    text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    found = re.search(r'^version\s*=\s*"(\d+\.\d+\.\d+)"', text, re.M)
    if not found:
        raise RuntimeError("VERSION_NOT_FOUND")
    version = found.group(1)
    fallback = (ROOT / "src/docxtool/version.py").read_text(encoding="utf-8")
    if f'_SOURCE_VERSION = "{version}"' not in fallback:
        raise RuntimeError("VERSION_SOURCES_CONFLICT")
    return version


def selected_files() -> list[Path]:
    roots = [ROOT / f"src/{p}" for p in
             ("docxtool", "apps/paper", "apps/reader", "apps/wps")]
    result = [ROOT / p for p in
              ("pyproject.toml", "README.md", "requirements.lock", "src/wps.py")]
    possible = ROOT / "src/apps/__init__.py"
    if possible.is_file():
        result.append(possible)
    for base in roots:
        for path in base.rglob("*"):
            if not path.is_file() or path.is_symlink():
                continue
            rel = path.relative_to(ROOT)
            if (path.name in SKIP_NAMES or path.suffix.lower() not in SUFFIXES
                    or SKIP_PARTS.intersection(rel.parts)):
                continue
            result.append(path)
    result = sorted(set(result))
    if len(result) < 250:
        raise RuntimeError("TRANSFER_SOURCES_INCOMPLETE")
    return result


def archive_bytes(version: str) -> tuple[bytes, dict]:
    manifest = {"version": version, "sha256": {}}
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode="w:gz", compresslevel=8) as bundle:
        for source in selected_files():
            name = source.relative_to(ROOT).as_posix()
            data = source.read_bytes()
            manifest["sha256"][name] = hashlib.sha256(data).hexdigest()
            info = tarfile.TarInfo(f"{PREFIX}/{name}")
            info.size, info.mtime = len(data), 0
            info.mode = 0o755 if source.suffix == ".sh" else 0o644
            bundle.addfile(info, io.BytesIO(data))
        info = tarfile.TarInfo(f"{PREFIX}/transfer-manifest.json")
        data = json.dumps(manifest, ensure_ascii=False, sort_keys=True, indent=2).encode()
        info.size, info.mtime, info.mode = len(data), 0, 0o644
        bundle.addfile(info, io.BytesIO(data))
    return stream.getvalue(), manifest


def make_transfer(origin: str) -> Path:
    if not re.fullmatch(r"https://[A-Za-z0-9.-]+(?::\d{1,5})?/?", origin):
        raise RuntimeError("BUILD_ORIGIN_MUST_BE_HTTPS")
    parsed = urlsplit(origin)
    if not parsed.hostname or parsed.username or parsed.password:
        raise RuntimeError("BUILD_ORIGIN_INVALID")
    version = current_version()
    payload, manifest = archive_bytes(version)
    header = (HEADER.replace("__SIZE__", str(len(payload)))
              .replace("__HASH__", hashlib.sha256(payload).hexdigest()))
    script = ROOT / "src/apps/wps/scripts/linux-transfer-build.sh"
    if "__PUBLIC_API_BASE_URL__" not in script.read_text(encoding="utf-8"):
        raise RuntimeError("TRANSFER_BUILDER_MISSING_ORIGIN_PLACEHOLDER")
    # The transferred builder carries the public HTTPS origin explicitly.
    # Replace it inside the compressed source only, not in the original repo.
    original = payload
    fixed = io.BytesIO()
    with tarfile.open(fileobj=io.BytesIO(original), mode="r:gz") as old, \
            tarfile.open(fileobj=fixed, mode="w:gz", compresslevel=8) as new:
        for entry in old.getmembers():
            source = old.extractfile(entry)
            if source is None:
                continue
            data = source.read()
            if entry.name.endswith("/src/apps/wps/scripts/linux-transfer-build.sh"):
                data = data.replace(b"__PUBLIC_API_BASE_URL__", origin.rstrip("/").encode())
                data = data.replace(b"__BUILD_VERSION__", version.encode())
            if entry.name.endswith("/transfer-manifest.json"):
                rewritten = dict(manifest)
                rewritten["sha256"] = dict(manifest["sha256"])
                path = "src/apps/wps/scripts/linux-transfer-build.sh"
                builder_data = script.read_bytes().replace(
                    b"__PUBLIC_API_BASE_URL__", origin.rstrip("/").encode()).replace(
                    b"__BUILD_VERSION__", version.encode())
                rewritten["sha256"][path] = hashlib.sha256(builder_data).hexdigest()
                data = json.dumps(rewritten, ensure_ascii=False, sort_keys=True, indent=2).encode()
            entry.size = len(data)
            new.addfile(entry, io.BytesIO(data))
    payload = fixed.getvalue()
    header = (HEADER.replace("__SIZE__", str(len(payload)))
              .replace("__HASH__", hashlib.sha256(payload).hexdigest())).encode("utf-8")
    destination = ROOT / "dist/wps-linux" / f"wps-one-click-format-linux-{version}-x86_64-build.run"
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists():
        raise RuntimeError("TRANSFER_PACKAGE_ALREADY_EXISTS")
    temp = destination.with_suffix(".tmp")
    try:
        temp.write_bytes(header + payload)
        temp.replace(destination)
    finally:
        temp.unlink(missing_ok=True)
    with tarfile.open(fileobj=io.BytesIO(destination.read_bytes()[-len(payload):]), mode="r:gz") as check:
        names = check.getnames()
        if any("client-config.json" in name or ".env" in name
               or "node_modules" in name for name in names):
            raise RuntimeError("TRANSFER_PRIVATE_DATA_EXCLUSION_FAILED")
        if len(names) < 250:
            raise RuntimeError("TRANSFER_ARCHIVE_INCOMPLETE")
        for name in names:
            if name.startswith("/") or ".." in Path(name).parts:
                raise RuntimeError("TRANSFER_ARCHIVE_UNSAFE_PATH")
    print(json.dumps({
        "status": "LINUX_TRANSFER_CAPSULE_PASS",
        "type": "Single file .run to BUILD native Linux .deb on target",
        "version": version,
        "file": str(destination),
        "bytes": destination.stat().st_size,
        "sha256": hashlib.sha256(destination.read_bytes()).hexdigest(),
        "files": len(names),
        "linux_deb_built": False,
    }, ensure_ascii=False))
    return destination


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--public-api-base-url", required=True)
    args = parser.parse_args()
    make_transfer(args.public_api_base_url)
