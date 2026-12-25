"""The repository-local scratch parent must exist in a completely fresh checkout."""
import importlib.util
from pathlib import Path
from types import SimpleNamespace


def _workspace_hook():
    spec = importlib.util.spec_from_file_location("workspace_conftest", Path(__file__).with_name("conftest.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.pytest_configure


def test_fresh_relative_basetemp_creates_repository_parent(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    relative = Path("local_recycle/test-runs/pytest/default")
    assert not relative.parent.exists()
    _workspace_hook()(SimpleNamespace(rootpath=tmp_path, getoption=lambda _name: str(relative)))
    assert relative.parent.is_dir()


def test_external_basetemp_is_left_to_pytest(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    outside = tmp_path / "external-scratch" / "example"
    _workspace_hook()(SimpleNamespace(rootpath=tmp_path, getoption=lambda _name: str(outside)))
    assert not outside.parent.exists()
