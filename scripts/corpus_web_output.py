"""Web side of the shared corpus gate: emit and reopen an isolated official DOCX.

The verdict covers the named legacy structural checks (plus any reference
observations), not browser operation, native WPS or exhaustive typography.
"""
from __future__ import annotations

from pathlib import Path
from time import perf_counter

from docx import Document

from scripts import benchmark_real_docx_corpus as benchmark
from docxtool.document.source_tape import utf16_length
from docxtool.document.verification.web_output import (
    CONTENT, Styles, Unproven, W, _child, _has, _no_unparsed_children,
    _runs, _val, web_profile_fingerprint,
)


def _prove_off(rpr):
    """Only absent/off on every contributing layer; do not guess toggle precedence."""
    _no_unparsed_children(rpr)
    if _has(rpr, "rPrChange"):
        raise Unproven
    for name in ("b", "bCs", "rtl", "cs"):
        if _child(rpr, name) is not None and _val(rpr, name) not in ("0", "false", "off"):
            raise Unproven


def _plain_nonbold(para, styles):
    layers, chain = styles.paragraph_layers(_child(para._p, "pPr"))
    _prove_off(styles.rdefault)
    for layer in layers:
        _prove_off(_child(layer, "rPr"))
    default = styles.default.get("character")

    def inspect_chain(nodes):
        for style in nodes:
            _prove_off(_child(style, "rPr"))
            link = _val(style, "link")
            if link is not None:
                kind = "character" if style.get(W("type")) == "paragraph" else "paragraph"
                for linked in styles.chain(link, kind):
                    _prove_off(_child(linked, "rPr"))

    inspect_chain(chain)
    inspect_chain(styles.chain(default, "character"))
    seen = []
    for text, run in _runs(para._p):
        rpr = _child(run, "rPr")
        if text and not CONTENT.fullmatch(text):
            raise Unproven
        character = _val(rpr, "rStyle")
        if character is not None:
            inspect_chain(styles.chain(character, "character"))
        _prove_off(rpr)
        seen.append(text)
    if not seen or not para.text or "".join(seen) != para.text:
        raise Unproven


def _legacy_bold_equivalence(reference, output, indexes):
    """Fresh semantic evidence only for the raw benchmark's reported delta.

    Do not special-case a corpus ID. Read all runs, inherited/default properties
    and links in the affected paragraphs of both actual packages. Any opaque
    branch, complex script or positive bold remains REVIEW.
    """
    if not indexes or len(set(indexes)) != len(indexes):
        return None
    try:
        docs = [Document(p) for p in (reference, output)]
        if any(any(n.tag not in (W("p"), W("sectPr")) for n in d.element.body) for d in docs):
            return None
        paragraphs = [d.paragraphs for d in docs]
        styles = [Styles(d) for d in docs]
        n = 0
        for index in indexes:
            old, new = (p[index] for p in paragraphs)
            if old.text != new.text:
                return None
            _plain_nonbold(old, styles[0])
            _plain_nonbold(new, styles[1])
            n += utf16_length(new.text)
        return {"paragraph_indexes": indexes, "covered_utf16": n,
                "verified": "reference_and_output_effective_noncomplex_bold_off"}
    except Unproven:
        return None


def run_web(case: dict, output_path: Path, profile: dict) -> dict:
    """Run the same official Web formatting service on the caller's isolated copy."""
    start = perf_counter()
    output = Path(output_path)
    source = Path(case["source"])
    record = {
        "id": case["id"], "status": "FAIL", "output_valid": False, "observations": [],
        "scope": "official_web_service_export_and_legacy_structural_audit",
        "full_format_verified": False, "profile_format_status": "NOT_VERIFIED",
    }
    try:
        if case["kind"] != "official":
            raise ValueError("UNSUPPORTED_CORPUS_KIND")
        ref = case.get("reference")
        if (output.exists() or output.is_symlink() or output.suffix.lower() != ".docx"
                or output.resolve() == source.resolve()
                or (ref is not None and output.resolve() == Path(ref).resolve())):
            raise ValueError("NEW_ISOLATED_DOCX_REQUIRED")
        if not isinstance(profile, dict) or not profile:
            raise ValueError("EXPLICIT_FORMAT_PROFILE_REQUIRED")
        record["profile_sha256"] = web_profile_fingerprint(profile)
        before = benchmark.signature(source)
        rendered = benchmark.format_official_document(source, output, format_config=profile)
        record["effective_strategy"] = rendered.recognition.features.get("processing", {}).get("strategy")
        record["effective_numbering"] = rendered.recognition.features.get("numbering")
        if Path(rendered.output_path).resolve() != output.resolve():
            raise ValueError("UNEXPECTED_EXPORT_PATH")
        paired = bool(ref is not None or case["group"] == "test2")
        benchmark.audit_output(case, source, output, before, "paired" if paired else "official", record)
        record["output_valid"] = True
        record["raw_structural_status"] = record["status"]
        if record["observations"] == ["REFERENCE_DIRECT_BOLD_DIFF_REVIEW"]:
            indexes = record["reference_style_comparison"]["explicit_bold_difference_indexes"]
            proof = _legacy_bold_equivalence(ref, output, indexes)
            if proof is not None:
                record["reference_bold_equivalence"] = proof
                record["status"] = "PASS"
        record["output_bytes"] = output.stat().st_size
    except Exception as exc:
        # safe_error omits document contents and paths. Keep explicit local
        # policy rejections inspectable, never claim correctness on exceptions.
        reason = str(exc) if type(exc) is ValueError else ""
        record.update(status="FAIL", error_code=reason if reason in {
            "UNSUPPORTED_CORPUS_KIND", "NEW_ISOLATED_DOCX_REQUIRED",
            "EXPLICIT_FORMAT_PROFILE_REQUIRED", "UNEXPECTED_EXPORT_PATH",
        } else benchmark.safe_error(exc))
    record["elapsed_ms"] = round((perf_counter() - start) * 1000, 1)
    return record
