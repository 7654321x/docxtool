from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

import scripts.build_format_vue as build_module


def _write_package(root: Path) -> Path:
    app = root / 'src' / 'frontend' / 'format-app'
    app.mkdir(parents=True)
    (app / 'package.json').write_text('{}', encoding='utf-8')
    (app / 'package-lock.json').write_text('{}', encoding='utf-8')
    return app


def test_build_format_vue_requires_installed_dependencies(tmp_path: Path) -> None:
    _write_package(tmp_path)

    with pytest.raises(RuntimeError, match='npm ci --prefix src/frontend/format-app'):
        build_module.build_format_vue(repository_root=tmp_path)


def test_build_format_vue_runs_vite_and_requires_expected_outputs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _write_package(tmp_path)
    (app / 'node_modules').mkdir()
    calls: list[tuple[list[str], Path]] = []

    monkeypatch.setattr(build_module, '_npm_executable', lambda: 'npm')

    def fake_run(args, *, cwd, check):
        calls.append((list(args), Path(cwd)))
        for relative in build_module.FORMAT_APP_OUTPUTS:
            target = tmp_path / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text('built', encoding='utf-8')
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(build_module.subprocess, 'run', fake_run)

    outputs = build_module.build_format_vue(repository_root=tmp_path)

    assert calls == [(['npm', 'run', 'build'], app)]
    assert outputs == tuple(tmp_path / relative for relative in build_module.FORMAT_APP_OUTPUTS)
