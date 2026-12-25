"""Offline pinned dependency inventory must be deterministic and match locks."""
from __future__ import annotations

import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def test_offline_dependency_inventory_matches_current_python38_locks() -> None:
    result = subprocess.run(
        [sys.executable, str(ROOT / "scripts/export_dependency_inventory.py"), "--check"],
        cwd=str(ROOT), capture_output=True, text=True, check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    # The active venv may have stale installed distribution metadata. An
    # offline source-lock inventory must follow THIS checkout pyproject.toml,
    # not an unrelated installed wheel or editable package.
    match = re.search(
        r'(?m)^version\s*=\s*"([0-9]+\.[0-9]+\.[0-9]+)"',
        (ROOT / "pyproject.toml").read_text(encoding="utf-8"),
    )
    assert match is not None
    current_version = match.group(1)
    inventory = json.loads(
        (ROOT / ("docs/design/dependency-sbom-" + current_version + ".cdx.json")).read_text(encoding="utf-8")
    )
    assert inventory["bomFormat"] == "CycloneDX"
    assert inventory["specVersion"] == "1.5"
    assert inventory["metadata"]["component"]["version"] == current_version
    components = inventory["components"]
    assert len(components) == len({item["name"] for item in components})
    assert any(
        item["name"] == "jsonschema" and item["version"] == "4.17.3"
        and item["scope"] == "required" for item in components
    )
    properties = {
        item["name"]: item["value"]
        for item in inventory["metadata"]["properties"]
    }
    for name in ("requirements.lock", "requirements-dev.lock"):
        assert properties["docxtool:lock-sha256:" + name] == hashlib.sha256(
            (ROOT / name).read_bytes().replace(b"\r\n", b"\n")
        ).hexdigest()
    assert "NOT_RUN" in properties["docxtool:verification"]


def test_lock_digest_is_checkout_line_ending_independent(tmp_path):
    from scripts.export_dependency_inventory import lock_digest

    lock = tmp_path / "test.lock"
    lock.write_bytes(b"example==1.0\n")
    expected = lock_digest(lock)
    lock.write_bytes(b"example==1.0\r\n")
    assert lock_digest(lock) == expected
    lock.write_bytes(b"example==1.1\n")
    assert lock_digest(lock) != expected
