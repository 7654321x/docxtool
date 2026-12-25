"""Build the Cloudflare Pages frontend with content-based cache busting.

The frontend source keeps ``__DOCXTOOL_ASSET_VERSION__`` in versioned URLs.
This builder hashes the normalized source tree, writes the resulting digest
back to the canonical source and deployment mirror, and creates flat Pages
ZIP archives from the rendered files.
"""

from __future__ import annotations

import hashlib
import os
import re
import tempfile
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable


ASSET_VERSION_TOKEN = "__DOCXTOOL_ASSET_VERSION__"
ASSET_VERSION_LENGTH = 16
TEXT_SUFFIXES = {".css", ".html", ".js"}
EXCLUDED_LEGACY_FRONTEND_FILES = frozenset(
    {
        Path("assets/official-format-settings-wps-adapter.js"),
        Path("assets/paper-format-settings-wps-adapter.js"),
    }
)
VERSION_QUERY_RE = re.compile(
    r"(?P<prefix>/(?:assets|data)/[^\"'`\s?]+)"
    r"\?v=[A-Za-z0-9._-]+"
)
VERSION_ASSIGNMENT_RE = re.compile(
    r"(?P<prefix>FRONTEND_ASSET_VERSION\s*=\s*[\"'])"
    r"[^\"']*"
    r"(?P<suffix>[\"'])"
)
EMBED_MARKERS = {
    "official": (
        "<!-- DOCXTOOL_EMBED_OFFICIAL_SETTINGS_START -->",
        "<!-- DOCXTOOL_EMBED_OFFICIAL_SETTINGS_END -->",
        Path("assets/official-format-settings.html"),
    ),
    "paper": (
        "<!-- DOCXTOOL_EMBED_PAPER_SETTINGS_START -->",
        "<!-- DOCXTOOL_EMBED_PAPER_SETTINGS_END -->",
        Path("assets/paper-format-settings.html"),
    ),
}
FORMAT_TYPES_MARKERS = (
    "<!-- DOCXTOOL_EMBED_FORMAT_TYPES_START -->",
    "<!-- DOCXTOOL_EMBED_FORMAT_TYPES_END -->",
    Path("data/format-types.json"),
)


@dataclass(frozen=True)
class BuildResult:
    version: str
    source_root: Path
    deployment_roots: tuple[Path, ...]
    archives: tuple[Path, ...]


def _relative_files(root: Path) -> list[Path]:
    return sorted(
        (
            relative
            for path in root.rglob("*")
            if path.is_file()
            for relative in (path.relative_to(root),)
            if relative not in EXCLUDED_LEGACY_FRONTEND_FILES
        ),
        key=lambda path: path.as_posix(),
    )


def _normalise_asset_version(text: str) -> str:
    text = VERSION_QUERY_RE.sub(
        lambda match: f"{match.group('prefix')}?v={ASSET_VERSION_TOKEN}",
        text,
    )
    return VERSION_ASSIGNMENT_RE.sub(
        lambda match: f"{match.group('prefix')}{ASSET_VERSION_TOKEN}{match.group('suffix')}",
        text,
    )


def _normalised_bytes(relative_path: Path, data: bytes) -> bytes:
    if relative_path.suffix.lower() not in TEXT_SUFFIXES:
        return data
    return _normalise_asset_version(data.decode("utf-8")).encode("utf-8")


def _source_version(files: dict[Path, bytes]) -> str:
    digest = hashlib.sha256()
    for relative_path in sorted(files, key=lambda path: path.as_posix()):
        digest.update(relative_path.as_posix().encode("utf-8"))
        digest.update(b"\0")
        digest.update(_normalised_bytes(relative_path, files[relative_path]))
        digest.update(b"\0")
    return digest.hexdigest()[:ASSET_VERSION_LENGTH]


def _render_files(files: dict[Path, bytes], version: str) -> dict[Path, bytes]:
    rendered: dict[Path, bytes] = {}
    for relative_path, data in files.items():
        if relative_path.suffix.lower() in TEXT_SUFFIXES:
            normalized = _normalise_asset_version(data.decode("utf-8"))
            rendered[relative_path] = normalized.replace(ASSET_VERSION_TOKEN, version).encode("utf-8")
        else:
            rendered[relative_path] = data
    return rendered


def _read_source(source_root: Path) -> dict[Path, bytes]:
    if not source_root.is_dir():
        raise FileNotFoundError(f"frontend source directory does not exist: {source_root}")
    files: dict[Path, bytes] = {}
    for relative_path in _relative_files(source_root):
        data = (source_root / relative_path).read_bytes()
        if relative_path.suffix.lower() in TEXT_SUFFIXES:
            # Checkouts must produce the same asset bytes on Windows and Linux.
            data = data.replace(b"\r\n", b"\n")
        files[relative_path] = data
    return files


def _embed_settings_markup(files: dict[Path, bytes]) -> dict[Path, bytes]:
    """Embed the small settings fragments into the format page at build time."""
    page_path = Path("format.html")
    page = files.get(page_path)
    if page is None:
        return files
    rendered_page = page.decode("utf-8")
    for start, end, fragment_path in EMBED_MARKERS.values():
        fragment = files.get(fragment_path)
        if fragment is None:
            continue
        pattern = re.compile(re.escape(start) + r".*?" + re.escape(end), re.DOTALL)
        replacement = f"{start}\n{fragment.decode('utf-8').strip()}\n{end}"
        rendered_page, count = pattern.subn(lambda _: replacement, rendered_page, count=1)
        if count == 0:
            continue
    files[page_path] = rendered_page.encode("utf-8")
    return files


def _embed_format_types_data(files: dict[Path, bytes]) -> dict[Path, bytes]:
    """Embed format type data so the format page does not fetch it on startup."""
    page_path = Path("format.html")
    page = files.get(page_path)
    data = files.get(FORMAT_TYPES_MARKERS[2])
    if page is None or data is None:
        return files
    start, end, _ = FORMAT_TYPES_MARKERS
    rendered_page = page.decode("utf-8")
    pattern = re.compile(re.escape(start) + r".*?" + re.escape(end), re.DOTALL)
    json_text = data.decode("utf-8").strip().replace("</script", "<\\/script")
    replacement = (
        f"{start}\n"
        f'<script id="formatTypesData" type="application/json">{json_text}</script>\n'
        f"{end}"
    )
    rendered_page, count = pattern.subn(lambda _: replacement, rendered_page, count=1)
    if count:
        files[page_path] = rendered_page.encode("utf-8")
    return files


def _write_tree(root: Path, files: dict[Path, bytes]) -> None:
    root.mkdir(parents=True, exist_ok=True)
    for relative_path, data in files.items():
        target = root / relative_path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)


def _assert_mirror_shape(root: Path, expected: set[Path]) -> None:
    if not root.exists():
        return
    actual = set(_relative_files(root))
    extra = sorted(actual - expected, key=lambda path: path.as_posix())
    if extra:
        joined = ", ".join(path.as_posix() for path in extra[:8])
        suffix = "..." if len(extra) > 8 else ""
        raise RuntimeError(f"deployment frontend mirror contains extra files: {joined}{suffix}")


def _write_archive(path: Path, files: dict[Path, bytes]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary_name = tempfile.mkstemp(prefix=f".{path.stem}-", suffix=".tmp", dir=path.parent)
    os.close(fd)
    temporary = Path(temporary_name)
    try:
        with zipfile.ZipFile(temporary, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for relative_path in sorted(files, key=lambda item: item.as_posix()):
                info = zipfile.ZipInfo(relative_path.as_posix(), date_time=(1980, 1, 1, 0, 0, 0))
                info.compress_type = zipfile.ZIP_DEFLATED
                info.create_system = 0
                info.external_attr = 0o100644 << 16
                archive.writestr(info, files[relative_path])
        os.replace(temporary, path)
    finally:
        if temporary.exists():
            temporary.unlink()


def build_frontend_package(
    *,
    source_root: Path,
    deployment_roots: Iterable[Path],
    output_root: Path,
    archive_names: Iterable[str] = ("cf-pages-frontend.zip",),
) -> BuildResult:
    source_root = source_root.resolve()
    deployment_roots = tuple(Path(root).resolve() for root in deployment_roots)
    output_root = output_root.resolve()
    files = _embed_settings_markup(_read_source(source_root))
    files = _embed_format_types_data(files)
    version = _source_version(files)
    rendered = _render_files(files, version)

    _write_tree(source_root, rendered)
    for deployment_root in deployment_roots:
        _assert_mirror_shape(deployment_root, set(rendered))
        _write_tree(deployment_root, rendered)

    archives = tuple(output_root / name for name in archive_names)
    for archive in archives:
        _write_archive(archive, rendered)

    return BuildResult(
        version=version,
        source_root=source_root,
        deployment_roots=deployment_roots,
        archives=archives,
    )