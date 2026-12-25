"""Canonical project-version policy mechanics (Python 3.8 compatible).

All first-party production source changes require one task-scoped PATCH bump,
regardless of whether their behavior or UI changes. Version metadata is exempt.
"""
from __future__ import annotations

import json
import re
from pathlib import Path, PurePosixPath
from typing import Any, Dict, List, Optional, Sequence, Tuple

_VERSION_RE = r"(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)"
_PYPROJECT = re.compile(r'(?m)^(version\s*=\s*")(' + _VERSION_RE + r')(".*)$')
_SOURCE = re.compile(r'(?m)^(_SOURCE_VERSION\s*=\s*")(' + _VERSION_RE + r')(".*)$')
_README = re.compile(r'(?m)^(#?\s*一键排版工具\s+)(' + _VERSION_RE + r')(\b.*)$')
_TASK_ID = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{4,100}$")
_LEDGER = Path(".agent/version-bumps.json")
_FILES = (
    Path("pyproject.toml"),
    Path("src/docxtool/version.py"),
    Path("README.md"),
    Path("src/frontend/site/data/changelog.json"),
)


class VersionPolicyError(ValueError):
    """Fail closed on an ambiguous or inconsistent version transition."""


def normalized_paths(paths: Sequence[str]) -> List[str]:
    if not paths:
        raise VersionPolicyError("At least one task-scoped changed path is required")
    normalized = []
    for raw in paths:
        cleaned = str(raw).replace("\\", "/").strip()
        if not cleaned or cleaned.startswith("/") or ":" in cleaned:
            raise VersionPolicyError("Unsafe changed path: " + cleaned)
        path = PurePosixPath(cleaned)
        if ".." in path.parts or "." == str(path):
            raise VersionPolicyError("Unsafe changed path: " + cleaned)
        normalized.append(str(path))
    return sorted(set(normalized))


_VERSION_METADATA = {
    "src/docxtool/version.py",
    "src/frontend/site/data/changelog.json",
}
_SOURCE_EXTENSIONS = (
    ".py", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".vue",
    ".html", ".htm", ".css", ".scss", ".less",
    ".json", ".yaml", ".yml", ".toml", ".xml",
)
_EXCLUDED_TOOLS = {
    "scripts/project_version_policy.py",
    "scripts/bump_project_version.py",
    "scripts/check_version_policy.py",
    "scripts/build_frontend_package.py",
    "scripts/sync_deployment_package.py",
}


_WPS_FRONTEND_UI_JS = {
    "src/apps/wps/taskpane/modes.js",
    "src/apps/wps/js/user-error-messages.js",
    "src/apps/wps/official-format-settings-ui.js",
    "src/apps/wps/paper/paper-format-settings-ui.js",
    "src/apps/wps/paper/paper-ui.js",
    "src/apps/wps/reader/reader-ui.js",
}
_WPS_MIXED_UI_JS = {
    "src/apps/wps/taskpane.js",
    "src/apps/wps/format-settings.js",
    "src/apps/wps/main.js",
    "src/apps/wps/official-format-settings-adapter.js",
    "src/apps/wps/paper/paper-format-settings-adapter.js",
    "src/apps/wps/paper/paper-format-settings.js",
}


def classify_path(path: str) -> str:
    """Separate user-controlled frontend versioning from automatic core PATCH.

    frontend_manual may be explicitly bumped at the user's request. WPS JS
    mixing taskpane actions and business behavior must be reviewed by diff.
    """
    p = path.lower()
    name = PurePosixPath(p).name
    if (
        p in _VERSION_METADATA | _EXCLUDED_TOOLS
        or p.startswith((".agent/", "docs/", "tests/"))
        or "/tests/" in p
        or p in {"agents.md", "readme.md", "changelog.md", "pyproject.toml"}
        or name.endswith((".md", ".rst", ".svg", ".png", ".ico", ".jpg", ".jpeg", ".webp", ".woff", ".woff2"))
    ):
        return "excluded"
    if p.startswith("src/frontend/"):
        return "frontend_manual" if name.endswith(_SOURCE_EXTENSIONS) else "excluded"
    if p.startswith("src/apps/wps/"):
        if name.endswith((".html", ".htm", ".css", ".scss", ".less")) or p in _WPS_FRONTEND_UI_JS:
            return "frontend_manual"
        if p in _WPS_MIXED_UI_JS:
            return "mixed"
    if p.startswith("src/apps/reader/") and name.endswith((".html", ".htm", ".css", ".scss", ".less", ".tsx", ".vue")):
        return "frontend_manual"
    if p.startswith("src/"):
        return "business_candidate" if name.endswith(_SOURCE_EXTENSIONS) else "excluded"
    return "mixed"


def validate_impact(impact: str, paths: Sequence[str], reason: str) -> Dict[str, str]:
    if impact not in ("business", "nonbusiness"):
        raise VersionPolicyError("Impact must be business or nonbusiness")
    classified = {p: classify_path(p) for p in normalized_paths(paths)}
    if impact == "business" and all(k == "excluded" for k in classified.values()):
        raise VersionPolicyError("Only excluded files changed; version bump refused")
    if impact == "business" and not reason.strip():
        raise VersionPolicyError("Version bump requires a concrete change rationale")
    if impact == "nonbusiness" and "business_candidate" in classified.values():
        raise VersionPolicyError("Core product source change requires automatic PATCH bump, including refactors")
    if impact == "nonbusiness" and "mixed" in classified.values() and not reason.strip():
        raise VersionPolicyError("Mixed tool paths require a no-product-code-change rationale")
    return classified


def parse_version(value: str) -> Tuple[int, int, int]:
    if re.fullmatch(_VERSION_RE, value) is None:
        raise VersionPolicyError("Expected strict MAJOR.MINOR.PATCH version: " + value)
    return tuple(int(x) for x in value.split("."))  # type: ignore[return-value]


def patch_version(value: str) -> str:
    major, minor, patch = parse_version(value)
    return "{}.{}.{}".format(major, minor, patch + 1)


def validate_release_transition(old: str, target: str) -> None:
    major, minor, _ = parse_version(old)
    if parse_version(target) not in ((major + 1, 0, 0), (major, minor + 1, 0)):
        raise VersionPolicyError("Explicit release must be the next MAJOR.0.0 or MINOR.0")


def _single_match(pattern: re.Pattern, text: str, location: str) -> re.Match:
    found = list(pattern.finditer(text))
    if len(found) != 1:
        raise VersionPolicyError("Expected exactly one project version in " + location)
    return found[0]


def load_version_sources(root: Path) -> Tuple[str, Dict[Path, str], Dict[str, Any]]:
    originals = {p: (root / p).read_text(encoding="utf-8") for p in _FILES}
    versions = [
        _single_match(_PYPROJECT, originals[_FILES[0]], str(_FILES[0])).group(2),
        _single_match(_SOURCE, originals[_FILES[1]], str(_FILES[1])).group(2),
        _single_match(_README, originals[_FILES[2]], str(_FILES[2])).group(2),
    ]
    site = json.loads(originals[_FILES[3]])
    versions.append(site["currentVersion"]["version"])
    for value in versions:
        parse_version(value)
    if len(set(versions)) != 1:
        raise VersionPolicyError("Project version sources disagree: " + repr(versions))
    if not isinstance(site["currentVersion"].get("date"), str):
        raise VersionPolicyError("Invalid public currentVersion date")
    if not isinstance(site.get("versions"), list):
        raise VersionPolicyError("Public changelog versions is not an array")
    return versions[0], originals, site


def load_receipts(root: Path) -> Dict[str, Any]:
    target = root / _LEDGER
    if not target.is_file():
        raise VersionPolicyError("Missing tracked .agent/version-bumps.json; restore ledger before proceeding")
    ledger = json.loads(target.read_text(encoding="utf-8"))
    if ledger.get("schema") != 1 or not isinstance(ledger.get("bumps"), list):
        raise VersionPolicyError("Invalid version bump receipt format")
    ids = set()
    for entry in ledger["bumps"]:
        if not isinstance(entry, dict):
            raise VersionPolicyError("Invalid version bump receipt")
        task = entry.get("task_id")
        if not isinstance(task, str) or not _TASK_ID.fullmatch(task) or task in ids:
            raise VersionPolicyError("Duplicate or invalid version-bump task ID")
        ids.add(task)
        if patch_version(entry.get("from", "")) != entry.get("to"):
            raise VersionPolicyError("Receipt does not describe one patch increment")
        if entry.get("impact") != "business":
            raise VersionPolicyError("Only business changes may have bump receipts")
    releases = ledger.get("releases", [])
    if not isinstance(releases, list):
        raise VersionPolicyError("Invalid release receipt format")
    for entry in releases:
        if not isinstance(entry, dict):
            raise VersionPolicyError("Invalid release receipt")
        task = entry.get("task_id")
        if not isinstance(task, str) or not _TASK_ID.fullmatch(task) or task in ids:
            raise VersionPolicyError("Duplicate or invalid release task ID")
        ids.add(task)
        validate_release_transition(entry.get("from", ""), entry.get("to", ""))
        if not re.fullmatch(r"[0-9a-f]{40}", entry.get("source_commit", "")):
            raise VersionPolicyError("Release receipt requires a full source commit")
    return ledger


def validate_task(root: Path, task_id: str) -> None:
    if not _TASK_ID.fullmatch(task_id):
        raise VersionPolicyError("Invalid task ID")
    if not (root / ".agent/task-prompts" / (task_id + ".md")).is_file():
        raise VersionPolicyError("Task Prompt must exist before bump: " + task_id)


def receipt_for(ledger: Dict[str, Any], task_id: str) -> Optional[Dict[str, Any]]:
    return next((item for item in ledger["bumps"] if item["task_id"] == task_id), None)


def prepared_version_edits(
    originals: Dict[Path, str], site: Dict[str, Any], old: str,
    target: str, day: str,
) -> Dict[Path, str]:
    modified: Dict[Path, str] = {}
    for path, regex in zip(_FILES[:3], (_PYPROJECT, _SOURCE, _README)):
        text = originals[path]
        m = _single_match(regex, text, str(path))
        modified[path] = text[:m.start(2)] + target + text[m.end(2):]
    site = dict(site)
    site["currentVersion"] = dict(site["currentVersion"])
    site["currentVersion"]["version"] = target
    site["currentVersion"]["date"] = day
    modified[_FILES[3]] = json.dumps(site, ensure_ascii=False, indent=2) + "\n"
    return modified
