"""Working-tree identity for an isolated document-corpus run; not a release pin."""
from __future__ import annotations

from hashlib import sha256
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def candidate_identity():
    """Hash dirty source, profile-independent resources and test host code, not old receipts."""
    from importlib import metadata
    from scripts.project_version_policy import load_version_sources

    source_version = load_version_sources(ROOT)[0]
    try:
        runtime_version = metadata.version("docxtool")
    except metadata.PackageNotFoundError:
        runtime_version = None

    files = set()
    for folder in ("src/docxtool", "src/apps/wps/control", "src/apps/wps/host_runtime"):
        for f in (ROOT / folder).rglob("*"):
            if f.suffix in {".py", ".js", ".json", ".xml", ".toml"} and f.is_file():
                files.add(f)
    writer = ROOT / "src/apps/wps/host_runtime/native_formatter_version.json"
    files.update(ROOT / f for f in (
        "src/apps/wps/host-runtime.js", "src/apps/wps/main.js", "src/apps/wps/index.html",
        "tests/wps/support/native-com-runner.mjs",
        "scripts/benchmark_real_docx_corpus.py", "scripts/wps_native_background_verify.py",
        "scripts/document_corpus_acceptance.py", "scripts/document_corpus_manifest.py",
        "scripts/document_corpus_identity.py", "scripts/corpus_web_output.py",
        "scripts/wps_background_isolation.py", "scripts/wps_background_helpers.ps1",
        "scripts/document_corpus_compare.py", "scripts/wps_paired_corpus_verify.py",
        "scripts/project_version_policy.py", "pyproject.toml",
    ))
    digest = sha256()
    for path in sorted(files):
        digest.update(path.relative_to(ROOT).as_posix().encode("utf-8") + b"\0")
        digest.update(sha256(path.read_bytes()).digest())
    return {"product_version": source_version, "runtime_package_version": runtime_version, "writer_version": json.loads(
        writer.read_text(encoding="utf-8"))["version"], "code_sha256": digest.hexdigest()}
