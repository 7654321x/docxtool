"""Export a deterministic CycloneDX inventory from Python 3.8-compatible locks.

This is an *offline component inventory*, not an online vulnerability scan or
Windows 7 wheel compatibility test. It makes no dependency or environment changes.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
OUTPUT_DIR = ROOT / "docs/design"
PINS = re.compile(r"(?m)^([A-Za-z0-9_.-]+)==([^\s;\\]+)")


def lock_digest(path: Path) -> str:
    """Hash canonical LF lock text independently of Git checkout line endings."""
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def build_inventory() -> dict:
    production = ROOT / "requirements.lock"
    dev = ROOT / "requirements-dev.lock"
    versions: dict = {}
    production_names: set = set()
    locks = [production, dev]
    for path in locks:
        for raw_name, version in PINS.findall(path.read_text(encoding="utf-8")):
            name = re.sub(r"[-_.]+", "-", raw_name).lower()
            if path == production:
                production_names.add(name)
            prior = versions.get(name)
            if prior is not None and prior != version:
                raise ValueError("Conflict between locked versions for " + name)
            versions[name] = version
    version_match = re.search(
        r'(?m)^version\s*=\s*"([0-9]+\.[0-9]+\.[0-9]+)"',
        (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    )
    if not version_match or not versions:
        raise ValueError("Project version or dependency lock is unavailable")
    return {
        "bomFormat": "CycloneDX",
        "specVersion": "1.5",
        "version": 1,
        "metadata": {
            "component": {
                "type": "application", "name": "docxtool",
                "version": version_match.group(1),
            },
            "properties": [
                {"name": "docxtool:lock-sha256:" + path.name,
                 "value": lock_digest(path)}
                for path in locks
            ] + [
                {"name": "docxtool:verification", "value": "offline-inventory-only; CVE/Windows7 runtime NOT_RUN"}
            ],
        },
        "components": [
            {"type": "library", "bom-ref": "pkg:pypi/{0}@{1}".format(name, version),
             "name": name, "version": version,
             "scope": "required" if name in production_names else "optional",
             "purl": "pkg:pypi/{0}@{1}".format(name, version)}
            for name, version in sorted(versions.items())
        ],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    opts = parser.add_mutually_exclusive_group(required=True)
    opts.add_argument("--check", action="store_true")
    opts.add_argument("--update", action="store_true")
    args = parser.parse_args()
    inventory = build_inventory()
    expected = json.dumps(inventory, ensure_ascii=False, indent=2) + "\n"
    output = OUTPUT_DIR / ("dependency-sbom-" + inventory["metadata"]["component"]["version"] + ".cdx.json")
    if args.check:
        if not output.exists() or output.read_text(encoding="utf-8") != expected:
            print("DEPENDENCY_INVENTORY_DRIFT")
            return 1
        print("DEPENDENCY_INVENTORY_PASS")
        return 0
    output.write_text(expected, encoding="utf-8")
    print("DEPENDENCY_INVENTORY_UPDATED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
