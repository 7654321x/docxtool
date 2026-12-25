"""Validate the current thirteen curated test2 fixture pairs and SHA manifest."""
from pathlib import Path
import hashlib
import json
import re
import pytest

CORPUS = Path(__file__).resolve().parents[1] / "test_docx" / "test2"

def _cases():
    f = CORPUS / "测试用例映射.json"
    if not f.is_file():
        pytest.skip("Local test2 corpus not installed")
    m = json.loads(f.read_text(encoding="utf-8"))
    assert m["schema_version"] == 2
    return m["cases"]

def test_test2_numbered_input_and_reference_pairing_is_complete():
    cases = _cases()
    assert len(cases) == 13
    assert [x["编号"] for x in cases] == [f"{i:02d}" for i in range(1,14)]
    a = CORPUS / "初稿"
    b = CORPUS / "排版终稿"
    assert {p.name for p in a.glob("*.docx")} == {c["初稿"] for c in cases}
    assert {p.name for p in b.glob("*.docx")} == {c["排版终稿"] for c in cases}
    for c in cases:
        n = c["编号"]
        assert re.match(rf"^{n}_.+\.docx$",c["初稿"])
        assert re.match(rf"^{n}_.+\.docx$",c["排版终稿"])
        assert hashlib.sha256((a/c["初稿"]).read_bytes()).hexdigest()==c["初稿SHA256"]
        assert hashlib.sha256((b/c["排版终稿"]).read_bytes()).hexdigest()==c["终稿SHA256"]

def test_test2_manifest_has_unique_pairs():
    cases=_cases()
    assert len(set(x["初稿"] for x in cases)) == len(cases)
    assert len(set(x["排版终稿"] for x in cases)) == len(cases)
