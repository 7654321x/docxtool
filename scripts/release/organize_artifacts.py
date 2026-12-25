"""Safely organize release files into one product minor-version directory.

Linux x86-64 and ARM64 artifacts are shared by UOS and Kylin; existing
platform folders remain historical sources and are never changed. Conflicting
historic copies are rejected, not silently selected.
"""
from __future__ import annotations

import argparse
import hashlib
import os
import re
import shutil
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_ROOT = Path(os.environ.get("DOCXTOOL_DEPLOYMENT_ROOT") or PROJECT_ROOT / "dist" / "release")
TARGETS = ("windows", "web", "linux-x86_64", "linux-aarch64")
HISTORIC_TARGET_PATHS = {
    "windows": (Path("Windows"),),
    "web": (Path("Web前端"),),
    "linux-x86_64": (Path("国产Linux/x86_64"),),
    "linux-aarch64": (Path("国产Linux/aarch64"),),
}
LEGACY_LINUX_PATHS = {
    "linux-x86_64": (Path("统信UOS/x86_64"), Path("银河麒麟/x86_64")),
    "linux-aarch64": (Path("统信UOS/aarch64"), Path("银河麒麟/aarch64")),
}


def project_version(root: Path = PROJECT_ROOT) -> str:
    project = (root / "pyproject.toml").read_text(encoding="utf-8")
    match = re.search(r'^version\s*=\s*"(\d+\.\d+\.\d+)"', project, re.M)
    if not match:
        raise RuntimeError("RELEASE_PROJECT_VERSION_MISSING")
    return match.group(1)


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def series_directory(version: str) -> str:
    match = re.fullmatch(r"(\d+)\.(\d+)\.\d+", version)
    if not match:
        raise ValueError("RELEASE_VERSION_INVALID")
    return f"{match.group(1)}.{match.group(2)}"


def _read_manifest_entries(directory: Path) -> dict[str, str]:
    manifest = directory / "SHA256SUMS.txt"
    entries: dict[str, str] = {}
    if not manifest.exists():
        return entries
    for line in manifest.read_text(encoding="utf-8").splitlines():
        match = re.fullmatch(r"([0-9a-f]{64})  ([^/\\]+)", line)
        if not match:
            raise RuntimeError(f"RELEASE_MANIFEST_INVALID: {manifest}")
        digest, name = match.groups()
        if name in entries and entries[name] != digest:
            raise RuntimeError(f"RELEASE_MANIFEST_CONFLICT: {manifest}")
        artifact = directory / name
        if not artifact.is_file() or sha256(artifact) != digest:
            raise RuntimeError(f"RELEASE_MANIFEST_ENTRY_MISMATCH: {artifact}")
        entries[name] = digest
    return entries


def _write_manifest_entries(directory: Path, entries: dict[str, str]) -> None:
    manifest = directory / "SHA256SUMS.txt"
    manifest_data = "".join(
        f"{digest}  {name}\n" for name, digest in sorted(entries.items())
    )
    if not manifest.exists():
        with manifest.open("x", encoding="utf-8", newline="\n") as stream:
            stream.write(manifest_data)
    elif manifest.read_text(encoding="utf-8") != manifest_data:
        temporary = manifest.with_name(f".{manifest.name}.updating")
        if temporary.exists():
            raise RuntimeError(f"RELEASE_TEMPORARY_CONFLICT: {temporary}")
        try:
            with temporary.open("x", encoding="utf-8", newline="\n") as stream:
                stream.write(manifest_data)
            os.replace(temporary, manifest)
        finally:
            temporary.unlink(missing_ok=True)


def register_artifact(directory: Path, artifact: Path) -> str:
    """Add one already-placed candidate to the series manifest without replacing it."""
    directory = directory.resolve()
    artifact = artifact.resolve()
    if artifact.parent != directory or not artifact.is_file():
        raise RuntimeError(f"RELEASE_MANIFEST_ARTIFACT_INVALID: {artifact}")
    entries = _read_manifest_entries(directory)
    digest = sha256(artifact)
    previous = entries.get(artifact.name)
    if previous is not None and previous != digest:
        raise RuntimeError(f"RELEASE_MANIFEST_CONFLICT: {artifact.name}")
    entries[artifact.name] = digest
    _write_manifest_entries(directory, entries)
    return digest


def _resolve_source(target: str, filename: str, deployment_root: Path,
                    source_dir: Path | None, repo_root: Path, version: str) -> Path:
    candidates: list[Path] = []
    if source_dir is not None:
        candidates.append(source_dir / filename)
    else:
        # The series directory is also a valid source for an idempotent run.
        candidates.append(deployment_root / series_directory(version) / filename)
        if target == "web":
            candidates.extend([
                repo_root / "local_recycle/test-runs/frontend-repack-20261027" / filename,
                deployment_root / "frontend-repack-20261027" / filename,
                deployment_root / filename,
            ])
        else:
            candidates.append(deployment_root / filename)
        for folder in HISTORIC_TARGET_PATHS[target]:
            candidates.append(deployment_root / folder / version / filename)
        if target.startswith("linux-"):
            candidates.append(repo_root / "dist/wps-linux" / filename)
        if target in LEGACY_LINUX_PATHS:
            legacy: list[Path] = []
            for folder in LEGACY_LINUX_PATHS[target]:
                directory = deployment_root / folder / version
                if directory.is_dir():
                    # Old uploaded AppImages may be prefixed with a Chinese OS
                    # label; match only the complete canonical filename suffix.
                    legacy.extend(candidate for candidate in directory.glob("*" + filename)
                                  if candidate.is_file() and candidate.name.endswith(filename))
            if len({sha256(candidate) for candidate in legacy}) > 1:
                raise RuntimeError(f"RELEASE_LEGACY_ARCH_CONFLICT: {filename}")
            candidates.extend(legacy)
        if target == "windows":
            candidates.append(repo_root / "dist/wps" / filename)
    return next((candidate for candidate in candidates if candidate.is_file()), Path(""))


def _names(target: str, version: str) -> list[str]:
    if target == "windows":
        return [f"WPS一键排版工具-{version}.exe"]
    if target == "web":
        return [f"cf-pages-frontend-{version}.zip"]
    arch = "amd64" if target.endswith("x86_64") else "arm64"
    app_arch = "x86_64" if arch == "amd64" else "aarch64"
    return [f"wps-one-click-format_{version}_{arch}.deb",
            f"WPS一键排版工具-{version}-{app_arch}.AppImage"]


def _delivery_name(target: str, filename: str) -> str:
    if target.startswith("linux-"):
        stem, extension = os.path.splitext(filename)
        return f"{stem}_国产系统{extension}"
    return filename


def organize_target(target: str, *, deployment_root: Path, version: str,
                    source_dir: Path | None = None, repo_root: Path = PROJECT_ROOT,
                    dry_run: bool = False, strict: bool = False) -> list[Path]:
    if target not in TARGETS:
        raise ValueError("RELEASE_TARGET_UNKNOWN")
    if not re.fullmatch(r"\d+\.\d+\.\d+", version):
        raise ValueError("RELEASE_VERSION_INVALID")
    if not deployment_root.is_dir():
        raise FileNotFoundError("RELEASE_DEPLOYMENT_ROOT_MISSING")
    destination_dir = deployment_root / series_directory(version)
    files: list[tuple[Path, Path, str]] = []
    missing: list[str] = []
    for name in _names(target, version):
        dest = destination_dir / _delivery_name(target, name)
        source = _resolve_source(target, name, deployment_root, source_dir, repo_root, version)
        if not source.is_file() and source_dir is None and dest.is_file():
            source = dest
        if not source.is_file():
            missing.append(name)
            continue
        if source.resolve() == dest.resolve():
            digest = sha256(source)
        else:
            digest = sha256(source)
            if dest.exists() and sha256(dest) != digest:
                raise RuntimeError(f"RELEASE_DESTINATION_CONFLICT: {dest}")
        files.append((source, dest, digest))
    if strict and missing:
        raise FileNotFoundError(f"RELEASE_INPUT_MISSING: {', '.join(missing)}")
    if not files:
        return []
    if not dry_run:
        destination_dir.mkdir(parents=True, exist_ok=True)
        # Validate the existing shared manifest before adding any new target files.
        entries = _read_manifest_entries(destination_dir)
        for source, dest, digest in files:
            if not dest.exists():
                # Copy to a uniquely named temporary file, then publish.
                temp = dest.with_name(f".{dest.name}.copying")
                if temp.exists():
                    raise RuntimeError(f"RELEASE_TEMPORARY_CONFLICT: {temp}")
                created = False
                try:
                    shutil.copy2(source, temp)
                    if sha256(temp) != digest:
                        raise RuntimeError("RELEASE_COPY_MISMATCH")
                    # Exclusive destination creation: do not replace existing data.
                    with temp.open("rb") as stream, dest.open("xb") as output:
                        created = True
                        shutil.copyfileobj(stream, output)
                    if sha256(dest) != digest:
                        raise RuntimeError(f"RELEASE_SHA256_FAILED: {dest}")
                except BaseException:
                    # Only clean up a destination created by this attempt.
                    if created:
                        dest.unlink(missing_ok=True)
                    raise
                finally:
                    temp.unlink(missing_ok=True)
            elif sha256(dest) != digest:
                raise RuntimeError(f"RELEASE_SHA256_FAILED: {dest}")
        # Merge each target into one verifiable manifest for the whole version series.
        for _, dest, digest in files:
            previous = entries.get(dest.name)
            if previous is not None and previous != digest:
                raise RuntimeError(
                    f"RELEASE_MANIFEST_CONFLICT: {destination_dir / 'SHA256SUMS.txt'}"
                )
            entries[dest.name] = digest
        _write_manifest_entries(destination_dir, entries)
        if target.startswith("linux-"):
            note = destination_dir / f"兼容性说明-{version}-{target[len('linux-'):]}.txt"
            note_data = (
                f"WPS一键排版工具 {version} {target}: 同架构通用 Linux 候选程序。\n"
                "统信 UOS 与银河麒麟按 CPU 架构共用相同 AppImage/DEB，不是各自独立认证版本。\n"
                "统信 UOS / 银河麒麟 WPS 实机、系统执行策略、数字签名和分发适配仍需测试。\n"
                "不得将 Docker Debian bullseye 构建自检等同于国产操作系统实机验收。\n"
            )
            if note.exists():
                if note.read_text(encoding="utf-8") != note_data:
                    raise RuntimeError(f"RELEASE_COMPATIBILITY_NOTE_CONFLICT: {note}")
            else:
                with note.open("x", encoding="utf-8", newline="\n") as stream:
                    stream.write(note_data)
    for _, dest, digest in files:
        print(f"{'PLANNED' if dry_run else 'DELIVERED'} {target} {dest} SHA256={digest}")
    if missing:
        print(f"NOT_FOUND {target}: {', '.join(missing)}")
    if not dry_run:
        print(f"RELEASE_CANDIDATE_ONLY {target}: not certified or signed")
    return [dest for _, dest, _ in files]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target", choices=["all", *TARGETS], default="all")
    parser.add_argument("--version", default=project_version())
    parser.add_argument("--deployment-root", type=Path, default=DEFAULT_ROOT)
    parser.add_argument("--source-dir", type=Path)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--strict", action="store_true")
    args = parser.parse_args()
    targets = list(TARGETS) if args.target == "all" else [args.target]
    for target in targets:
        organize_target(target, deployment_root=args.deployment_root, version=args.version,
                        source_dir=args.source_dir, dry_run=args.dry_run, strict=args.strict)
    return 0


if __name__ == "__main__":
    sys.exit(main())
