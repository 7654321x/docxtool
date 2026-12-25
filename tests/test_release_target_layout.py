"""Per-system release staging must preserve all historical artifacts."""
from pathlib import Path
import shutil
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/release"))
from organize_artifacts import (  # noqa: E402
    TARGETS,
    organize_target,
    project_version,
    register_artifact,
    series_directory,
)


def test_all_targets_share_one_product_minor_version_directory():
    assert set(TARGETS) == {"windows", "web", "linux-x86_64", "linux-aarch64"}
    assert series_directory("8.0.0") == "8.0"
    assert series_directory("8.0.12") == "8.0"
    with pytest.raises(ValueError, match="RELEASE_VERSION_INVALID"):
        series_directory("8.0")


def test_artifacts_copy_without_deleting_sources_or_overwriting(tmp_path):
    home = tmp_path / "release"
    home.mkdir()
    source = tmp_path / "staging"
    source.mkdir()
    app = source / "WPS一键排版工具-7.0.0-aarch64.AppImage"
    deb = source / "wps-one-click-format_7.0.0_arm64.deb"
    app.write_bytes(b"TEST ARM64 APP")
    deb.write_bytes(b"TEST ARM64 DEB")
    result = organize_target("linux-aarch64", deployment_root=home,
                             version="7.0.0", source_dir=source, strict=True)
    delivered_deb, delivered_app = result
    assert delivered_deb.name == "wps-one-click-format_7.0.0_arm64_国产系统.deb"
    assert delivered_app.name == "WPS一键排版工具-7.0.0-aarch64_国产系统.AppImage"
    assert delivered_deb.read_bytes() == deb.read_bytes()
    assert delivered_app.read_bytes() == app.read_bytes()
    assert app.is_file() and deb.is_file()
    manifest = home / "7.0/SHA256SUMS.txt"
    assert manifest.is_file()
    assert delivered_app.name in manifest.read_text(encoding="utf-8")
    assert delivered_deb.name in manifest.read_text(encoding="utf-8")
    assert organize_target("linux-aarch64", deployment_root=home,
                           version="7.0.0", source_dir=source, strict=True) == result
    assert organize_target("linux-aarch64", deployment_root=home,
                           version="7.0.0", repo_root=tmp_path, strict=True) == result
    result[0].write_bytes(b"conflicting historical archive")
    with pytest.raises(RuntimeError, match="RELEASE_DESTINATION_CONFLICT"):
        organize_target("linux-aarch64", deployment_root=home,
                        version="7.0.0", source_dir=source, strict=True)
    assert result[0].read_bytes() == b"conflicting historical archive"
    assert app.read_bytes() == b"TEST ARM64 APP"


def test_failed_artifact_copy_does_not_leave_partial_delivery(tmp_path, monkeypatch):
    home = tmp_path / "release"
    home.mkdir()
    source = tmp_path / "staging"
    source.mkdir()
    artifact = source / "WPS一键排版工具-7.0.0.exe"
    artifact.write_bytes(b"complete artifact")
    destination = home / "7.0" / artifact.name
    original_copy = shutil.copyfileobj

    def fail_delivery(stream, output, *args, **kwargs):
        if Path(output.name) == destination:
            output.write(b"partial")
            raise OSError("injected copy failure")
        return original_copy(stream, output, *args, **kwargs)

    with monkeypatch.context() as scoped:
        scoped.setattr(shutil, "copyfileobj", fail_delivery)
        with pytest.raises(OSError, match="injected copy failure"):
            organize_target("windows", deployment_root=home, version="7.0.0",
                            source_dir=source, strict=True)
    assert not destination.exists()
    assert not (destination.parent / "SHA256SUMS.txt").exists()
    assert artifact.read_bytes() == b"complete artifact"
    assert organize_target("windows", deployment_root=home, version="7.0.0",
                           source_dir=source, strict=True) == [destination]


def test_linux_compatibility_notes_coexist_for_patch_versions(tmp_path):
    home = tmp_path / "release"
    home.mkdir()
    source = tmp_path / "staging"
    source.mkdir()
    for version in ("8.0.0", "8.0.1"):
        (source / f"WPS一键排版工具-{version}-x86_64.AppImage").write_bytes(b"APP")
        (source / f"wps-one-click-format_{version}_amd64.deb").write_bytes(b"DEB")
        delivered = organize_target("linux-x86_64", deployment_root=home,
                                    version=version, source_dir=source, strict=True)
        assert [p.name for p in delivered] == [
            f"wps-one-click-format_{version}_amd64_国产系统.deb",
            f"WPS一键排版工具-{version}-x86_64_国产系统.AppImage",
        ]
        note = home / "8.0" / f"兼容性说明-{version}-x86_64.txt"
        assert f"WPS一键排版工具 {version}" in note.read_text(encoding="utf-8")
    assert len((home / "8.0" / "SHA256SUMS.txt").read_text(encoding="utf-8").splitlines()) == 4


def test_dry_run_does_not_create_directory(tmp_path):
    home = tmp_path / "release"
    home.mkdir()
    source = tmp_path / "input"
    source.mkdir()
    (source / "WPS一键排版工具-7.0.0.exe").write_bytes(b"EXE")
    result = organize_target("windows", deployment_root=home,
                             version="7.0.0", source_dir=source, strict=True,
                             dry_run=True)
    assert len(result) == 1
    assert not (home / "7.0").exists()


def test_release_does_not_declare_missing_artifacts_present(tmp_path):
    home = tmp_path / "release"
    home.mkdir()
    assert organize_target("linux-aarch64", deployment_root=home,
                           version="7.0.0", source_dir=home, strict=False) == []
    with pytest.raises(FileNotFoundError, match="RELEASE_INPUT_MISSING"):
        organize_target("linux-aarch64", deployment_root=home,
                        version="7.0.0", source_dir=home, strict=True)


def test_per_target_scripts_and_docker_profiles_agree():
    folder = ROOT / "scripts/release"
    yaml = (folder / "compose.yaml").read_text(encoding="utf-8")
    shell = (folder / "build-linux-target.sh").read_text(encoding="utf-8")
    for arch in ("x86_64", "aarch64"):
        assert (folder / f"build-linux-{arch}.ps1").is_file()
        assert f"linux_{arch}:" in yaml
        for os_label in ("uos", "kylin"):
            old = (folder / f"build-{os_label}-{arch}.ps1").read_text(encoding="utf-8")
            assert f"build-linux-{arch}.ps1" in old
            assert "-System" not in old
    assert "uos_x86_64:" not in yaml and "kylin_aarch64:" not in yaml
    assert "python:3.10-slim-bullseye" in (folder / "Dockerfile.builder").read_text(encoding="utf-8")
    assert 'docker compose -f "$COMPOSE"' in shell
    assert "RELEASE_STAGING_CONFLICT" in shell
    assert "LINUX_ARCH_BUILD_PASS" in shell
    assert "linux_${ARCH}" in shell
    assert (folder / "build-windows.ps1").exists()
    assert (folder / "build-web.ps1").exists()
    # Build targets must read the current source version, not the 7.0.0
    # preserved historical fixture version used by the tests above.
    import re

    manifest = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    version = re.search(r'(?m)^version\s*=\s*"([0-9]+\.[0-9]+\.[0-9]+)"', manifest)
    assert version is not None
    assert project_version() == version.group(1)

def test_legacy_system_prefixes_are_only_merged_when_hashes_match(tmp_path):
    home = tmp_path / "release"
    home.mkdir()
    version = "7.0.0"
    filename = "WPS一键排版工具-7.0.0-aarch64.AppImage"
    paths = [home / "统信UOS/aarch64" / version, home / "银河麒麟/aarch64" / version]
    for directory, prefix in zip(paths, ("(统信arm64)", "(麒麟arm64)")):
        directory.mkdir(parents=True)
        (directory / f"{prefix}{filename}").write_bytes(b"identical ARM64 AppImage")
    (home / "wps-one-click-format_7.0.0_arm64.deb").write_bytes(b"original ARM64 DEB")
    result = organize_target("linux-aarch64", deployment_root=home, version=version,
                             repo_root=tmp_path, strict=True)
    assert len(result) == 2
    app = home / "7.0" / "WPS一键排版工具-7.0.0-aarch64_国产系统.AppImage"
    assert app.read_bytes() == b"identical ARM64 AppImage"
    assert all(any(directory.glob("*" + filename)) for directory in paths)
    (paths[1] / f"(麒麟arm64){filename}").write_bytes(b"mismatched ARM64 AppImage")
    with pytest.raises(RuntimeError, match="RELEASE_LEGACY_ARCH_CONFLICT"):
        organize_target("linux-aarch64", deployment_root=home,
                        version=version, repo_root=tmp_path, strict=True)
    assert app.read_bytes() == b"identical ARM64 AppImage"


def test_targets_append_artifacts_to_a_shared_manifest(tmp_path):
    home = tmp_path / "release"
    home.mkdir()
    for target, names in (
        ("windows", ("WPS一键排版工具-7.0.0.exe",)),
        ("web", ("cf-pages-frontend-7.0.0.zip",)),
    ):
        source = tmp_path / target
        source.mkdir()
        for name in names:
            (source / name).write_bytes(f"{target} artifact".encode())
        organize_target(target, deployment_root=home, version="7.0.0",
                        source_dir=source, strict=True)

    series = home / "7.0"
    manifest_lines = (series / "SHA256SUMS.txt").read_text(encoding="utf-8").splitlines()
    assert len(manifest_lines) == 2
    assert (series / "WPS一键排版工具-7.0.0.exe").is_file()
    assert (series / "cf-pages-frontend-7.0.0.zip").is_file()
    assert not (home / "Windows").exists()
    assert not (home / "Web前端").exists()


def test_manifest_cannot_hide_changed_or_missing_shared_artifact(tmp_path):
    home = tmp_path / "release"
    home.mkdir()
    source = tmp_path / "staging"
    source.mkdir()
    filename = "WPS一键排版工具-7.0.0.exe"
    (source / filename).write_bytes(b"EXE")
    delivered = organize_target("windows", deployment_root=home, version="7.0.0",
                                source_dir=source, strict=True)[0]
    manifest = home / "7.0" / "SHA256SUMS.txt"
    delivered.unlink()
    web_source = tmp_path / "web"
    web_source.mkdir()
    (web_source / "cf-pages-frontend-7.0.0.zip").write_bytes(b"ZIP")
    with pytest.raises(RuntimeError, match="RELEASE_MANIFEST_ENTRY_MISMATCH"):
        organize_target("web", deployment_root=home, version="7.0.0",
                        source_dir=web_source, strict=True)
    assert filename in manifest.read_text(encoding="utf-8")


def test_register_candidate_preserves_and_extends_shared_manifest(tmp_path):
    home = tmp_path / "release"
    home.mkdir()
    source = tmp_path / "staging"
    source.mkdir()
    official = "cf-pages-frontend-7.0.0.zip"
    (source / official).write_bytes(b"official zip")
    series = home / "7.0"
    organize_target("web", deployment_root=home, version="7.0.0",
                    source_dir=source, strict=True)
    earlier = series / "cf-pages-frontend-7.0.0-earlier-candidate.zip"
    earlier.write_bytes(b"earlier zip")

    digest = register_artifact(series, earlier)

    manifest = (series / "SHA256SUMS.txt").read_text(encoding="utf-8")
    assert f"{digest}  {earlier.name}" in manifest
    assert official in manifest
