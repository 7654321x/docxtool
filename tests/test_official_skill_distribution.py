"""Rules-only distribution excludes product/runtime/private files."""
import importlib.util
from pathlib import Path
import shutil
import sys
import zipfile

import pytest

ROOT = Path(__file__).resolve().parents[1]


def load_builder():
    spec = importlib.util.spec_from_file_location("skill_builder", ROOT / "scripts/package_official_skill.py")
    builder = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(builder)
    return builder


def test_only_rules_exported_even_with_stale_runtime(tmp_path, monkeypatch):
    builder = load_builder()
    project = tmp_path / "project"
    template = project / "skills/docxtool-skill"
    shutil.copytree(ROOT / "skills/docxtool-skill", template)
    for relative in (".env", ".venv/pyvenv.cfg", "private.docx", "scripts/official.py",
                     "scripts/vendor/engine.py", "requirements.txt", "SOURCE.json"):
        excluded = template / relative
        excluded.parent.mkdir(parents=True, exist_ok=True)
        excluded.write_text("synthetic excluded fixture", encoding="utf-8")
    monkeypatch.setattr(builder, "ROOT", project)
    output = tmp_path / "distribution/docxtool-skill"
    monkeypatch.setattr(sys, "argv", ["package_official_skill.py", "--output", str(output)])
    builder.main()
    expected = {"SKILL.md", "README.md", "agents/openai.yaml", "references/official-format.md",
                "references/recognition-and-preservation.md"}
    assert {p.relative_to(output).as_posix() for p in output.rglob("*") if p.is_file()} == expected
    with zipfile.ZipFile(next(output.parent.glob("*.zip"))) as bundle:
        assert set(bundle.namelist()) == {"docxtool-skill/" + name for name in expected}
        for name in expected:
            assert bundle.read("docxtool-skill/" + name) == (template / name).read_bytes()


@pytest.mark.parametrize("existing", ["directory", "archive"])
def test_refuses_existing_outputs(tmp_path, monkeypatch, existing):
    builder = load_builder()
    output = tmp_path / "docxtool-skill"
    archive = tmp_path / ("docxtool-skill-" + builder.DISTRIBUTION_VERSION + ".zip")
    target = archive
    if existing == "directory":
        output.mkdir()
        target = output / "keep.txt"
    target.write_bytes(b"existing content")
    monkeypatch.setattr(sys, "argv", ["package_official_skill.py", "--output", str(output)])
    with pytest.raises(SystemExit) as error:
        builder.main()
    assert error.value.code != 0
    assert target.read_bytes() == b"existing content"
    if existing == "archive":
        assert not output.exists()


def test_missing_template_does_not_create_distribution(tmp_path, monkeypatch):
    builder = load_builder()
    monkeypatch.setattr(builder, "ROOT", tmp_path / "missing-project")
    output = tmp_path / "docxtool-skill"
    monkeypatch.setattr(sys, "argv", ["package_official_skill.py", "--output", str(output)])
    with pytest.raises(FileNotFoundError):
        builder.main()
    assert not output.exists()
    assert not list(tmp_path.glob("*.zip"))
