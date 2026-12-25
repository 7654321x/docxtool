from __future__ import annotations

import json
import re
import zipfile
from pathlib import Path

from scripts.build_frontend_package import (
    ASSET_VERSION_TOKEN,
    EXCLUDED_LEGACY_FRONTEND_FILES,
    build_frontend_package,
)


def test_frontend_builder_renders_stable_content_version_and_flat_archives(tmp_path: Path) -> None:
    source = tmp_path / "source"
    mirror = tmp_path / "mirror"
    output = tmp_path / "output"
    (source / "assets").mkdir(parents=True)
    (source / "index.html").write_text(
        '<link rel="stylesheet" href="/assets/site.css?v=__DOCXTOOL_ASSET_VERSION__">\n'
        '<script src="/assets/site.js?v=__DOCXTOOL_ASSET_VERSION__"></script>\n',
        encoding="utf-8",
    )
    (source / "assets" / "site.js").write_text(
        "const FRONTEND_ASSET_VERSION='__DOCXTOOL_ASSET_VERSION__';\n",
        encoding="utf-8",
    )

    result = build_frontend_package(
        source_root=source,
        deployment_roots=(mirror,),
        output_root=output,
    )

    assert len(result.archives) == 1
    assert result.archives[0].name == "cf-pages-frontend.zip"
    assert len(result.version) == 16
    assert ASSET_VERSION_TOKEN not in (source / "index.html").read_text(encoding="utf-8")
    assert f"?v={result.version}" in (source / "index.html").read_text(encoding="utf-8")
    assert (source / "index.html").read_bytes() == (mirror / "index.html").read_bytes()
    assert (source / "assets" / "site.js").read_bytes() == (mirror / "assets" / "site.js").read_bytes()

    with zipfile.ZipFile(result.archives[0]) as archive:
        assert set(archive.namelist()) == {"index.html", "assets/site.js"}
        assert ASSET_VERSION_TOKEN not in archive.read("index.html").decode("utf-8")
        assert f"?v={result.version}" in archive.read("index.html").decode("utf-8")

    second = build_frontend_package(
        source_root=source,
        deployment_roots=(mirror,),
        output_root=output,
    )
    assert second.version == result.version


def test_frontend_builder_embeds_format_types_data(tmp_path: Path) -> None:
    source = tmp_path / "source"
    output = tmp_path / "output"
    (source / "data").mkdir(parents=True)
    (source / "format.html").write_text(
        "<!-- DOCXTOOL_EMBED_FORMAT_TYPES_START -->\n"
        '<script id="formatTypesData" type="application/json">{}</script>\n'
        "<!-- DOCXTOOL_EMBED_FORMAT_TYPES_END -->\n",
        encoding="utf-8",
    )
    payload = '{"schema_version":1,"types":[{"id":"official","name":"公文排版","description":"公文"}]}'
    (source / "data" / "format-types.json").write_text(payload, encoding="utf-8")

    build_frontend_package(
        source_root=source,
        deployment_roots=(),
        output_root=output,
    )

    rendered = (source / "format.html").read_text(encoding="utf-8")
    assert 'id="formatTypesData" type="application/json"' in rendered
    assert payload in rendered

def test_frontend_source_uses_one_rendered_asset_version() -> None:
    root = Path(__file__).resolve().parents[1] / "src" / "frontend" / "site"
    assignment = re.compile(r"FRONTEND_ASSET_VERSION\s*=\s*['\"]([0-9a-f]{16})['\"]")
    query = re.compile(r"/(?:assets|data)/[^\"'\s?]+\?v=([0-9a-f]{16})")

    declared: set[str] = set()
    for relative in (Path("assets/site.js"), Path("assets/format.js")):
        match = assignment.search((root / relative).read_text(encoding="utf-8"))
        assert match is not None, relative.as_posix()
        declared.add(match.group(1))
    assert len(declared) == 1
    expected = next(iter(declared))

    for relative in (Path("format.html"), Path("download.html"), Path("help.html")):
        versions = query.findall((root / relative).read_text(encoding="utf-8"))
        assert versions, relative.as_posix()
        assert set(versions) == {expected}, (relative.as_posix(), versions)

    # The entry page and old changelog URL are zero-asset compatibility redirects.
    for relative, target in ((Path("index.html"), "/format"), (Path("changelog.html"), "/download#latest-updates")):
        redirect = (root / relative).read_text(encoding="utf-8")
        assert f'location.replace(\'{target}' in redirect
        assert not query.findall(redirect)


def test_frontend_builder_excludes_legacy_wps_adapters(tmp_path: Path) -> None:
    source = tmp_path / "source"
    mirror = tmp_path / "mirror"
    output = tmp_path / "output"
    (source / "assets").mkdir(parents=True)
    (mirror / "assets").mkdir(parents=True)
    (source / "index.html").write_text(
        '<script src="/assets/site.js?v=__DOCXTOOL_ASSET_VERSION__"></script>\n',
        encoding="utf-8",
    )
    (source / "assets" / "site.js").write_text(
        "const FRONTEND_ASSET_VERSION='__DOCXTOOL_ASSET_VERSION__';\n",
        encoding="utf-8",
    )
    for relative in EXCLUDED_LEGACY_FRONTEND_FILES:
        target = source / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("legacy wps adapter", encoding="utf-8")
        mirror_target = mirror / relative
        mirror_target.parent.mkdir(parents=True, exist_ok=True)
        mirror_target.write_text("stale deployed adapter", encoding="utf-8")

    result = build_frontend_package(
        source_root=source,
        deployment_roots=(mirror,),
        output_root=output,
    )

    with zipfile.ZipFile(result.archives[0]) as archive:
        archived = set(archive.namelist())
    for relative in EXCLUDED_LEGACY_FRONTEND_FILES:
        assert relative.as_posix() not in archived
        assert (mirror / relative).read_text(encoding="utf-8") == "stale deployed adapter"


def test_frontend_builder_uses_same_bytes_for_lf_and_crlf_checkouts(tmp_path: Path) -> None:
    results = []
    for name, newline in (("linux", b"\n"), ("windows", b"\r\n")):
        source = tmp_path / name
        (source / "assets").mkdir(parents=True)
        (source / "index.html").write_bytes(
            b'<link rel="stylesheet" href="/assets/site.css?v=old">' + newline
        )
        (source / "assets" / "site.css").write_bytes(b"body { margin: 0; }" + newline)
        result = build_frontend_package(
            source_root=source, deployment_roots=(), output_root=tmp_path / "out",
            archive_names=(),
        )
        results.append((result.version, (source / "index.html").read_bytes()))
    assert results[0] == results[1]


def test_frontend_builder_preserves_json_escapes(tmp_path: Path) -> None:
    source = tmp_path / "source"
    (source / "data").mkdir(parents=True)
    (source / "format.html").write_text(
        "<!-- DOCXTOOL_EMBED_FORMAT_TYPES_START -->\n"
        "<!-- DOCXTOOL_EMBED_FORMAT_TYPES_END -->\n",
        encoding="utf-8",
    )
    payload = {"description": "line one\nline two\\literal"}
    (source / "data" / "format-types.json").write_text(json.dumps(payload), encoding="utf-8")

    build_frontend_package(
        source_root=source, deployment_roots=(), output_root=tmp_path / "out", archive_names=(),
    )

    html = (source / "format.html").read_text(encoding="utf-8")
    match = re.search(r'<script id="formatTypesData" type="application/json">(.*?)</script>', html, re.S)
    assert match is not None
    assert json.loads(match[1]) == payload
