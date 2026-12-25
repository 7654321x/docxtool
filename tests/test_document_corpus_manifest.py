"""The shared manifest counts intended scenarios, not every DOCX on disk."""
from __future__ import annotations

from collections import Counter
import hashlib
import json
from pathlib import Path

import pytest

from scripts import document_corpus_manifest as manifest
from scripts.document_corpus_manifest import DEFAULT_ROOT, T0_GROUPS, load_manifest


def _put(root, relative, content):
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return hashlib.sha256(content).hexdigest()


def _map(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


@pytest.fixture
def sample(tmp_path, monkeypatch):
    root = tmp_path / "corpus"
    items = []
    for i, group in enumerate(T0_GROUPS, 1):
        for j in range(1, (15, 5, 5, 8)[i - 1] + 1):
            name = f"{j:02d}_sample.docx"
            digest = _put(root, Path("test0") / group / name, f"body-{i}-{j}".encode())
            items.append({"group": group, "selected": rf"精选回归样本\{group}\{name}", "sha256": digest})
    paper = "test0/05_论文/paper.docx"
    paper_hash = _put(root, paper, b"paper")
    items.append({"group": "05_论文", "selected": paper, "sha256": paper_hash})
    _map(root / "test0/样本映射.json", items)
    pairs = []
    for n in range(1, 14):
        i = f"{n:02d}"
        name = i + "_pair.docx"
        src = _put(root, "test2/初稿/" + name, b"shared" if n <= 2 else ("src" + i).encode())
        ref = _put(root, "test2/排版终稿/" + name, ("final" + i).encode())
        pairs.append({"编号": i, "初稿": name, "排版终稿": name, "初稿SHA256": src, "终稿SHA256": ref})
    _map(root / "test2/测试用例映射.json", {"schema_version": 2, "cases": pairs})
    special = []
    for group, name, body in (
        ("01_格式扰动", "001_a.docx", b"body-1-1"),
        ("01_格式扰动", "002_b.docx", b"different-format"),
        ("02_公文文种", "T4-001_a.docx", b"genre"),
    ):
        path = f"专项精选/{group}/{name}"
        special.append({"category": group, "selected": path.replace("/", "\\"),
                        "sha256": _put(root, path, body), "text_sha256": "identical text is not a dedup key"})
    _map(root / "专项精选/样本映射.json", special)
    _put(root, "专项精选/03_参考基准/template.docx", b"template")
    _put(root, "test2/测试结果/generated.docx", b"output")
    _put(root, "test0/04_WPS边界/~$owner.docx", b"lockfile")
    monkeypatch.setattr(manifest, "DEMO_DIGEST", _put(tmp_path, manifest.DEMO_NAME, b"demo"))
    _put(tmp_path, "unrelated-personal-file.docx", b"not in the fixture corpus")
    return root


def test_roles_id_and_format_variant_identity(sample):
    rows = load_manifest(sample)
    assert len(rows) == 49 and len({r["source_sha256"] for r in rows}) == 48
    by_id = {row["id"]: row for row in rows}
    first = by_id["T0-01-01"]
    assert first["aliases"] == ["SP-F-001"]
    assert first["alias_sources"] == ["专项精选/01_格式扰动/001_a.docx"]
    assert by_id["SP-F-002"]["suite"] == by_id["SP-G-001"]["suite"] == "additional"
    assert by_id["T2-01"]["source_sha256"] == by_id["T2-02"]["source_sha256"]
    assert by_id["T2-01"]["reference"] != by_id["T2-02"]["reference"]
    assert by_id["DEMO-01"]["source"] == sample.parent / manifest.DEMO_NAME
    assert not any(r["source"].name == "unrelated-personal-file.docx" for r in rows)
    assert all(r["expected"] == {"web": "output", "wps": "output"} for r in rows)
    assert all(isinstance(r["source"], Path) for r in rows)
    assert not any(any(p in r["source"].parts for p in ("测试结果", "03_参考基准", "05_论文")) for r in rows)


@pytest.mark.parametrize("action,code", [
    ("missing", "CORPUS_FILE_MISSING_OR_OUTSIDE"),
    ("tamper-source", "CORPUS_DIGEST_MISMATCH"),
    ("tamper-reference", "CORPUS_DIGEST_MISMATCH"),
    ("not-in-map", "CORPUS_DIRECTORY_DIFFERS_FROM_MAP"),
    ("duplicate-id", "CORPUS_DUPLICATE_CASE_ID"),
    ("outside-path", "CORPUS_INVALID_RELATIVE_PATH"),
    ("lost-baseline", "CORPUS_BASELINE_COUNT_CHANGED"),
    ("missing-demo", "CORPUS_FILE_MISSING_OR_OUTSIDE"),
])
def test_missing_modified_unmapped_and_unsafe_entries_are_not_dropped(sample, action, code):
    catalog = sample / "专项精选/样本映射.json"
    entries = json.loads(catalog.read_text(encoding="utf-8"))
    source = sample / "专项精选/01_格式扰动/001_a.docx"
    if action == "missing":
        source.unlink()
    elif action == "tamper-source":
        source.write_bytes(b"replacement")
    elif action == "tamper-reference":
        (sample / "test2/排版终稿/01_pair.docx").write_bytes(b"wrong reference")
    elif action == "not-in-map":
        _put(sample, "专项精选/01_格式扰动/099_extra.docx", b"not registered")
    elif action == "duplicate-id":
        entries.append(dict(entries[0]))
    elif action == "missing-demo":
        (sample.parent / manifest.DEMO_NAME).unlink()
    elif action == "lost-baseline":
        base = sample / "test0/样本映射.json"
        records = json.loads(base.read_text(encoding="utf-8"))
        records.pop(0)
        (sample / "test0" / T0_GROUPS[0] / "01_sample.docx").unlink()
        _map(base, records)
    else:
        entries[0]["selected"] = r"..\..\unrelated.docx"
    _map(catalog, entries)
    with pytest.raises(ValueError, match=code):
        load_manifest(sample)


# An empty test_docx directory can be created by synthetic tests in a public
# checkout. Only the private corpus maps grant this local-inventory test input.
@pytest.mark.skipif(
    not any((DEFAULT_ROOT / rel).is_file() for rel in (
        "test0/样本映射.json", "test2/测试用例映射.json", "专项精选/样本映射.json"
    )),
    reason="local document regression corpus not installed",
)
def test_current_corpus_inventory_and_reference_pairings():
    rows = load_manifest()
    assert Counter(r["suite"] for r in rows) == {"baseline46": 46, "additional": 31}
    assert Counter(r["group"] for r in rows if r["suite"] == "additional") == {
        "01_格式扰动": 11, "02_公文文种": 19, "演示文稿": 1}
    assert sum(len(r["aliases"]) for r in rows) == 10
    assert len({r["source_sha256"] for r in rows}) == 76
    assert sum(r["reference"] is not None for r in rows) == 13
