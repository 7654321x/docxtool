"""Guard the explicitly accepted Python 3.8 / Windows 7 product baseline.

These are source-contract tests; an actual Windows 7 WPS smoke remains a
separate release gate and must not be reported as passing based on this file.
"""
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def test_product_runtime_stays_python38_compatible() -> None:
    pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    lock = (ROOT / "requirements.lock").read_text(encoding="utf-8")
    assert 'requires-python = ">=3.8,<3.11"' in pyproject
    assert 'jsonschema==4.17.3' in pyproject
    assert "rpds-py native extension" in pyproject
    assert "pip-compile with Python 3.8" in lock
    assert "jsonschema==4.17.3" in lock


def test_ci_retains_python38_and_win7_product_support_statement() -> None:
    ci = (ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
    download_html = (ROOT / "src/frontend/site/download.html").read_text(
        encoding="utf-8"
    )
    assert 'python-version: ["3.8", "3.10"]' in ci
    assert 'python-version: "3.8"' in ci
    assert "支持 Windows 7 / 8.1 / 10 / 11" in download_html


def test_user_files_have_no_implicit_startup_purge() -> None:
    bootstrap = (ROOT / "src/docxtool/web/bootstrap.py").read_text(encoding="utf-8")
    task_paths = (ROOT / "src/docxtool/web/task_paths.py").read_text(
        encoding="utf-8"
    )
    assert 'file_retention_policy="permanent"' in bootstrap
    assert "file_ttl=None" in bootstrap
    assert "task_retention_hours=None" in bootstrap
    assert "no-op" in task_paths or "return" in task_paths
