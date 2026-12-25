"""Public source-root consolidation invariants."""

from __future__ import annotations

import ast
from pathlib import Path

from docxtool.paths import resource_path


ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"


def test_all_first_party_source_is_colocated_with_launchers():
    assert (SRC / "server.py").is_file()
    assert (SRC / "wps.py").is_file()
    assert (SRC / ".env.example").is_file()
    assert (SRC / "docxtool").is_dir()
    assert (SRC / "apps" / "paper").is_dir()
    assert (SRC / "apps" / "reader").is_dir()
    assert (SRC / "apps" / "wps").is_dir()
    assert (SRC / "frontend" / "format-app").is_dir()
    assert (SRC / "frontend" / "site").is_dir()
    assert (ROOT / "tests" / "wps" / "run-node-tests.mjs").is_file()
    assert not (ROOT / "server.py").exists()
    assert not (ROOT / "frontend" / "format-app").exists()
    assert not (ROOT / "resources" / "frontend" / "pages").exists()
    # An existing WPS instance may lock ignored node_modules/runtime cache,
    # but old apps/ must never retain product code.
    if (ROOT / "apps").exists():
        excluded = {"node_modules", "__pycache__", "runtime", "shared", "logs"}
        for file in (ROOT / "apps").rglob("*"):
            if excluded.isdisjoint(file.relative_to(ROOT / "apps").parts):
                assert file.is_dir() or file.suffix not in {".py", ".js", ".mjs", ".ts"}


def test_frontend_source_location_preserves_public_resource_api():
    assert resource_path("frontend", "pages", "index.html").resolve() == (
        SRC / "frontend" / "site" / "index.html"
    ).resolve()


def test_local_launchers_do_not_embed_absolute_machine_paths():
    for name in ("server.py", "wps.py"):
        source = (SRC / name).read_text(encoding="utf-8")
        ast.parse(source)
        assert "D:\\\\" not in source
    assert "load_dotenv_file(SRC / \".env\")" in (SRC / "server.py").read_text(
        encoding="utf-8"
    )
