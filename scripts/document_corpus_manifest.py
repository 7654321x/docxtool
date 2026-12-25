"""One positive-input inventory for the official-document Web/WPS regression.

The installed manifests, not historical output folders, determine fixture roles.
Keep prior baseline IDs and reference pairings even when input bytes coincide.
A source alias represents proven identical input, not an additional test result.
"""
from __future__ import annotations

from collections import defaultdict
import hashlib
import json
from pathlib import Path, PureWindowsPath
import re

DEFAULT_ROOT = Path(__file__).resolve().parents[1] / "test_docx"
T0_GROUPS = ("01_公文文种", "02_真实文稿", "03_随机格式", "04_WPS边界")
BASE_COUNTS = (15, 5, 5, 8)
SPECIAL = {"01_格式扰动": ("SP-F-", r"([0-9]{3})_"),
           "02_公文文种": ("SP-G-", r"T4-([0-9]{3})_")}
# The only separately identified project-owned example outside test_docx.
# Never scan the checkout root for arbitrary user documents.
DEMO_NAME = "demo.docx"
# The public snapshot does not include the local corpus or its digest.
DEMO_DIGEST = ""


def _json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def _components(value, count):
    path = PureWindowsPath(value)
    if path.anchor or len(path.parts) != count or ".." in path.parts:
        raise ValueError("CORPUS_INVALID_RELATIVE_PATH")
    if path.suffix.lower() != ".docx":
        raise ValueError("CORPUS_NOT_DOCX")
    return path.parts


def _file(root, parent, name, expected):
    _components(name, 1)
    path = parent / name
    if not path.is_file() or root not in path.resolve().parents:
        raise ValueError("CORPUS_FILE_MISSING_OR_OUTSIDE: " + name)
    if not re.fullmatch(r"[0-9a-f]{64}", expected):
        raise ValueError("CORPUS_INVALID_DIGEST: " + name)
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    if digest.hexdigest() != expected:
        raise ValueError("CORPUS_DIGEST_MISMATCH: " + name)
    return path


def _check_listing(parent, names):
    if not parent.is_dir():
        raise ValueError("CORPUS_DIRECTORY_MISSING: " + parent.name)
    actual = {p.name for p in parent.iterdir() if p.is_file()
              and not p.name.startswith("~$") and p.suffix.lower() == ".docx"}
    if len(names) != len(set(names)) or actual != set(names):
        raise ValueError("CORPUS_DIRECTORY_DIFFERS_FROM_MAP: " + parent.name)


def _row(case_id, group, path, digest, reference=None, *, suite="baseline46"):
    return {"id": case_id, "group": group, "kind": "official", "suite": suite,
            "source": path, "source_sha256": digest, "reference": reference,
            "expected": {"web": "output", "wps": "output"},
            "aliases": [], "alias_sources": []}


def load_manifest(corpus_root=DEFAULT_ROOT):
    """Verify mapped inputs/refs and return both entry points' shared cases.

    Missing/changed files are errors, not silently dropped cases. Papers have a
    separate product; test2 historical outputs and the specialty template are not
    official-document inputs. No documents are opened in Office or modified.
    """
    root = Path(corpus_root).resolve()
    rows = []
    indexed = defaultdict(list)
    for item in _json(root / "test0" / "样本映射.json"):
        group = item["group"]
        if group == "05_论文":
            continue
        if group not in T0_GROUPS:
            raise ValueError("CORPUS_UNMAPPED_GROUP: " + group)
        top, selected_group, name = _components(item["selected"], 3)
        if top not in ("精选回归样本", "test0") or selected_group != group:
            raise ValueError("CORPUS_INCONSISTENT_GROUP: " + group)
        indexed[group].append((name, item["sha256"]))
    for number, group in enumerate(T0_GROUPS, 1):
        parent = root / "test0" / group
        entries = sorted(indexed[group], key=lambda entry: entry[0].casefold())
        if len(entries) != BASE_COUNTS[number - 1]:
            raise ValueError("CORPUS_BASELINE_COUNT_CHANGED: " + group)
        _check_listing(parent, [name for name, _ in entries])
        for seq, (name, digest) in enumerate(entries, 1):
            path = _file(root, parent, name, digest)
            rows.append(_row(f"T0-{number:02d}-{seq:02d}", group, path, digest))

    paired = _json(root / "test2" / "测试用例映射.json")["cases"]
    if sorted(item["编号"] for item in paired) != [f"{i:02d}" for i in range(1, 14)]:
        raise ValueError("CORPUS_BASELINE_PAIRS_CHANGED")
    for role in ("初稿", "排版终稿"):
        _check_listing(root / "test2" / role, [item[role] for item in paired])
    for item in sorted(paired, key=lambda rec: rec["编号"]):
        no = item["编号"]
        if not re.fullmatch(r"[0-9]{2}", no) or any(
            not item[role].startswith(no + "_") for role in ("初稿", "排版终稿")
        ):
            raise ValueError("CORPUS_INVALID_PAIR")
        src = _file(root, root / "test2" / "初稿", item["初稿"], item["初稿SHA256"])
        ref = _file(root, root / "test2" / "排版终稿", item["排版终稿"], item["终稿SHA256"])
        rows.append(_row("T2-" + no, "test2", src, item["初稿SHA256"], ref))

    by_hash = {}
    for row in rows:
        # Two baseline cases can use identical bytes but have different references.
        # Do not fold either; choose at most one no-reference run for a new alias.
        if row["reference"] is None:
            by_hash[row["source_sha256"]] = row
    seen = {row["id"] for row in rows}
    if len(seen) != len(rows):
        raise ValueError("CORPUS_DUPLICATE_CASE_ID")
    special_dir = root / "专项精选"
    listed = defaultdict(list)
    for item in _json(special_dir / "样本映射.json"):
        group = item["category"]
        top, category, name = _components(item["selected"], 3)
        if top != special_dir.name or category != group or group not in SPECIAL:
            raise ValueError("CORPUS_INVALID_SPECIAL_GROUP")
        prefix, pattern = SPECIAL[group]
        match = re.match(pattern, name)
        if not match:
            raise ValueError("CORPUS_INVALID_SPECIAL_ID: " + name)
        alias = prefix + match.group(1)
        if alias in seen:
            raise ValueError("CORPUS_DUPLICATE_CASE_ID: " + alias)
        seen.add(alias)
        listed[group].append(name)
        digest = item["sha256"]
        path = _file(root, special_dir / group, name, digest)
        if digest in by_hash:
            by_hash[digest]["aliases"].append(alias)
            by_hash[digest]["alias_sources"].append(path.relative_to(root).as_posix())
        else:
            row = _row(alias, group, path, digest, suite="additional")
            rows.append(row)
            by_hash[digest] = row
    for group in SPECIAL:
        _check_listing(special_dir / group, listed[group])
    path = _file(root.parent, root.parent, DEMO_NAME, DEMO_DIGEST)
    rows.append(_row("DEMO-01", "演示文稿", path, DEMO_DIGEST, suite="additional"))
    return rows
