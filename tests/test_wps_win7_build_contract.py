from __future__ import annotations

from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def test_wps_build_uses_python_38_and_the_win7_schema_dependency() -> None:
    build_script = (ROOT / "src" / "apps" / "wps" / "scripts" / "build-exe.ps1").read_text(
        encoding="utf-8"
    )
    pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    lock_text = "\n".join(
        (ROOT / filename).read_text(encoding="utf-8")
        for filename in ("requirements.lock", "requirements-dev.lock")
    )

    assert 'pythonVersion -ne "3.8"' in build_script
    assert 'jsonschema==4.17.3' in pyproject
    assert 'jsonschema==4.17.3' in lock_text
    for forbidden in ("rpds-py==", "referencing==", "jsonschema-specifications=="):
        assert forbidden not in lock_text


def test_wps_build_refreshes_the_project_metadata_before_freezing() -> None:
    build_script = (ROOT / "src" / "apps" / "wps" / "scripts" / "build-exe.ps1").read_text(
        encoding="utf-8"
    )

    assert "--force-reinstall" in build_script
    assert "--no-build-isolation" in build_script
    assert "metadata.version('docxtool')" in build_script
    assert "WPS_BUILD_PACKAGE_VERSION_MISMATCH" in build_script


def test_wps_build_dependencies_are_hash_locked() -> None:
    build_script = (ROOT / "src" / "apps" / "wps" / "scripts" / "build-exe.ps1").read_text(
        encoding="utf-8"
    )
    lock_text = (ROOT / "src" / "apps" / "wps" / "requirements-build.lock").read_text(
        encoding="utf-8"
    )

    assert "--require-hashes" in build_script
    assert "requirements-build.lock" in build_script
    for package in ("pyinstaller==6.22.0", "pyside2 @", "shiboken2 @"):
        assert package in lock_text
    assert lock_text.count("--hash=sha256:") >= 10


def test_windows_ci_uses_the_same_hash_locked_build_dependencies() -> None:
    workflow = (ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
    build_script = (ROOT / "src/apps/wps/scripts/build-exe.ps1").read_text(encoding="utf-8")
    install_lines = [line for line in workflow.splitlines() if "pip install" in line and "requirements-build" in line]
    assert len(install_lines) == 1
    assert "--require-hashes -r src/apps/wps/requirements-build.lock" in install_lines[0]
    assert '"src\\apps\\wps\\requirements-build.lock"' in build_script
    assert "requirements-build.txt" not in workflow
    assert "requirements-build.txt" not in build_script


def test_windows_powershell_reads_chinese_artifact_name_as_utf8() -> None:
    from codecs import BOM_UTF8

    script = ROOT / "src/apps/wps/scripts/build-exe.ps1"
    raw = script.read_bytes()
    # powershell.exe 5.1 chooses ANSI for a BOM-less .ps1, unlike pwsh.
    assert raw.startswith(BOM_UTF8)
    assert '$versionedExeName = "WPS一键排版工具-$projectVersion.exe"' in raw.decode("utf-8-sig")


def test_build_success_is_not_reported_before_versioned_artifacts() -> None:
    script = (ROOT / "src/apps/wps/scripts/build-exe.ps1").read_text(encoding="utf-8-sig")
    assert script.index('Write-Host "WPS_EXE_BUILD_PASS"') > script.rindex('Copy-Item -LiteralPath $exe')
