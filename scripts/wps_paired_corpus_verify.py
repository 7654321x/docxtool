"""Offline WPS native-plan regression against the local test2 draft/final pairs.

The old final is an informational baseline, not a golden image and not a
source for the new plan. Never launch WPS or send document data to a service.
"""
from __future__ import annotations

import argparse
from collections import Counter
from difflib import SequenceMatcher
import json
import logging
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory
import warnings

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from docx import Document  # noqa: E402
from docx.oxml import parse_xml  # noqa: E402
from docx.oxml.ns import qn  # noqa: E402
from docx.text.paragraph import Paragraph  # noqa: E402

from apps.wps.control.format_current_document import format_current_document  # noqa: E402
from apps.wps.control.native_format_plan import (  # noqa: E402
    NativeFormatPlanError,
    build_native_format_plan,
)
from docxtool.document.effective_format import resolve_effective_run_format  # noqa: E402
from docxtool.document.source_tape import utf16_length  # noqa: E402
from docxtool.wps_server.format_config import execution_profile  # noqa: E402


def paired_files(root):
    """Stable two-digit corpus IDs; fail rather than silently mispairing."""
    def index(directory):
        indexed = {}
        for path in directory.glob("*.docx"):
            key = path.name[:2]
            if not re.fullmatch(r"[0-9]{2}", key) or key in indexed:
                raise ValueError("CORPUS_AMBIGUOUS_ID")
            indexed[key] = path
        return indexed

    source, final = index(root / "初稿"), index(root / "排版终稿")
    if not source or source.keys() != final.keys():
        raise ValueError("CORPUS_UNPAIRED")
    return {f"T2-{key}": (source[key], final[key]) for key in sorted(source)}


def simulate_host_snapshot(doc, case):
    """Build local OOXML-derived ranges, not measured native WPS ranges."""
    rows, start = [], 0

    def append(element, in_table):
        nonlocal start
        text = Paragraph(element, doc._body).text
        if not in_table and element.xpath("./w:r/w:br[@w:type='page']"):
            from docxtool.document.importing.binding_view import raw_binding_text
            text = raw_binding_text(element)
        size = utf16_length(text)
        # A compound page/section boundary has no measured native paragraph
        # IDs here. Model the CR-terminated form, never invent a second FF
        # or the three live identities needed to bind that host variant.
        if not in_table and "\f" not in text and element.pPr is not None and element.pPr.sectPr is not None:
            text += "\f"  # One normal Writer representation of a section mark.
        idx = len(rows)
        end = start + size + 1
        rows.append({
            "host_paragraph_id": f"main:{idx:06d}",
            "host_paragraph_index": idx,
            "story_id": "main",
            "story_type": "main",
            "story_paragraph_index": idx,
            "section_index": None,
            "is_in_table": in_table,
            "raw_text": text,
            "range_start": start,
            "range_end": end,
        })
        start = end

    paragraph, table = qn("w:p"), qn("w:tbl")
    for block in doc._element.body:
        if block.tag == paragraph:
            append(block, False)
        elif block.tag == table:
            for element in block.iter(paragraph):
                if not any(parent.tag == paragraph for parent in element.iterancestors()):
                    append(element, True)
    return {
        "schema_version": "host-snapshot-v1",
        "integration_contract_version": "integration-contract-v1",
        "snapshot_id": case,
        "document_identity": case,
        "document_revision": f"{case}-offline",
        "host": {"kind": "wps", "platform": "windows"},
        "host_type": "wps",
        "text_contract_version": "host-text-v1",
        "offset_encoding": "utf16_code_unit",
        "paragraphs": rows,
    }


def structure(doc):
    xml = doc._element.body
    references = list(xml.iter(qn("w:footerReference")))
    footers = {doc.part.related_parts[node.get(qn("r:id"))] for node in references}
    page_fields, marker_candidates = 0, 0
    for foot in footers:
        root = parse_xml(foot.blob)
        instructions = [n.get(qn("w:instr"), "") for n in root.iter(qn("w:fldSimple"))]
        instructions.extend(n.text or "" for n in root.iter(qn("w:instrText")))
        page_fields += sum(bool(re.match(r"^\s*PAGE\b", value, re.I)) for value in instructions)
        marker_candidates += sum(n.get(qn("w:name"), "").lower().startswith("dctwpspn1_")
                                 for n in root.iter(qn("w:bookmarkStart")))
    return {
        "paragraphs": len(doc.paragraphs),
        "tables": sum(1 for _ in xml.iter(qn("w:tbl"))),
        "sections": len(doc.sections),
        "header_refs": sum(1 for _ in xml.iter(qn("w:headerReference"))),
        "footer_refs": len(references),
        "footer_parts": len(footers),
        "page_field_occurrences": page_fields,
        "plugin_page_marker_candidates": marker_candidates,
        "drawings": sum(1 for tag in ("w:drawing", "w:pict", "w:object") for _ in xml.iter(qn(tag))),
    }


def paragraph_format(paragraph):
    """Representative effective font, and effective paragraph inheritance."""
    run = next((r for r in paragraph.runs if r.text.strip()), None)
    font = resolve_effective_run_format(run, paragraph) if run is not None else None
    values = [(key, getattr(font, key, None)) for key in (
        "east_asia_font_name", "ascii_font_name", "font_size_pt", "bold",
    )]

    def get_paragraph_value(key):
        result = getattr(paragraph.paragraph_format, key)
        style = paragraph.style
        seen = set()
        while result is None and style is not None and style.style_id not in seen:
            seen.add(style.style_id)
            result = getattr(style.paragraph_format, key)
            style = style.base_style
        return result

    values.extend((key, get_paragraph_value(key)) for key in (
        "alignment", "left_indent", "right_indent", "first_line_indent",
        "space_before", "space_after", "line_spacing", "line_spacing_rule",
    ))
    return dict(values)


def compare_reference(current, reference):
    """Compare unambiguously aligned paragraphs; only print totals."""
    left, right = current.paragraphs, reference.paragraphs
    a, b = [["".join(p.text.split()) for p in row] for row in (left, right)]
    differences, measured = Counter(), Counter()
    by_role = {}
    for block in SequenceMatcher(None, a, b, autojunk=False).get_matching_blocks():
        for offset in range(block.size):
            i, j = block.a + offset, block.b + offset
            if not a[i]:
                continue
            role = paragraph_role(left[i]) or "unknown"
            measured[role] += 1
            actual, old = paragraph_format(left[i]), paragraph_format(right[j])
            changed = [key for key in actual if actual[key] != old[key]]
            differences.update(changed)
            by_role.setdefault(role, Counter()).update(changed)
    return {
        "normalized_text_sequence_equal": a == b,
        "matched_nonblank_paragraphs": sum(measured.values()),
        "current_nonblank_paragraphs": sum(bool(x) for x in a),
        "old_nonblank_paragraphs": sum(bool(x) for x in b),
        "format_difference_counts": dict(differences),
        "format_by_current_role": {
            role: {"matched": count, "difference_counts": dict(by_role[role])}
            for role, count in measured.items()
        },
        "changed_page_property_groups": [
            group for group in ("pgSz", "pgMar", "docGrid", "pgNumType", "titlePg")
            if section_properties(current, group) != section_properties(reference, group)
        ],
    }


def paragraph_role(paragraph):
    style = paragraph.style.style_id
    if style.isascii() and style.isdecimal():
        # Resolve numeric IDs by their unique catalog binding, never by number.
        from apps.wps.control.native_format_plan import _source_style_binding, _style_map
        from docxtool.document.engine.style_catalog import is_catalog_custom_paragraph_style

        node = paragraph.style.element
        names = node.xpath("./w:name/@w:val")
        if len(names) != 1:
            return None
        name = names[0]
        if name == "Normal" and node.get(qn("w:default")) in ("1", "true", "on"):
            key = "Normal"
        elif re.fullmatch("heading [1-4]", name):
            key = "Heading" + name[-1]
        elif name.startswith("Docxtool ") and is_catalog_custom_paragraph_style(
                "DCT-" + name[9:].replace(" ", ""), name):
            key = "DCT-" + name[9:].replace(" ", "")
        else:
            return None
        try:
            bound, _ = _source_style_binding(key, name, _style_map(paragraph.part.document))
        except NativeFormatPlanError:
            return None
        if bound != style:
            return None
        style = key
    if style in {"Title", "DCT-Title", "DCT-AttachmentTitle"} or re.fullmatch(r"(?:DCT-)?Heading[1-9]", style):
        return "heading"
    if style in {"Normal", "BodyText", "DCT-Body", "DCT-AttachmentBody"}:
        return "body"
    return "other"


def section_properties(doc, group):
    return [
        tuple(tuple(sorted(node.attrib.items())) for node in section._sectPr.findall(qn("w:" + group)))
        for section in doc.sections
    ]


def prepare_case(case, source, final, work, config):
    original, old = Document(source), Document(final)
    snapshot = simulate_host_snapshot(original, case)
    result = format_current_document(
        str(source), str(work / "engine-reference.docx"), format_config=config,
        operation_id=case, log_dir=work, host_snapshot=snapshot, request_id=case,
        recognition_relay=lambda document, _kind: document, capture_native_provenance=True,
        strict_source_trial=True, preserve_native_section_layout=len(original.sections) > 1,
    )
    engine = Document(result.output_path)
    row = {
        "original": structure(original), "old_final": structure(old), "engine_reference": structure(engine),
        "old_vs_reference": compare_reference(engine, old),
        "source_vs_reference": {
            "same_paragraph_count": len(original.paragraphs) == len(engine.paragraphs),
            "exact_body_text_difference_indexes": [
                i for i, (draft, reference) in enumerate(zip(original.paragraphs, engine.paragraphs))
                if draft.text != reference.text
            ],
        },
    }
    try:
        plan = build_native_format_plan(
            source, result.output_path, result.export_stats, host_snapshot=snapshot,
            document_identity=snapshot["document_identity"], document_revision=snapshot["document_revision"],
            host_generation=1, enable_verified_page_boxes=True, enable_native_grid=True,
            table_format=config.get("table_format"), chinese_line_break=config.get("chinese_line_break"),
        )
    except NativeFormatPlanError as exc:
        row.update(status="PLAN_ERROR", error_code=exc.code, source_index=exc.evidence.get("source_index"))
        return row
    row.update(
        status="PLAN_PASS", planned_paragraphs=len(plan["paragraphs"]), planned_tables=len(plan.get("tables", ())),
        planned_page_boxes=len(plan.get("page_boxes", ())),
        preserve_section_layout=bool(plan.get("preserve_section_layout")),
    )
    return row


def run(root, selected=None):
    pairs = paired_files(root)
    if selected is not None and selected not in pairs:
        raise ValueError("CORPUS_UNKNOWN_ID")
    config = execution_profile(None)
    level = logging.root.manager.disable
    logging.disable(logging.CRITICAL)
    rows = []
    try:
        for case, (source, reference) in pairs.items():
            if selected is not None and case != selected:
                continue
            def input_stamp():
                return [(s.st_size, s.st_mtime_ns) for s in (source.stat(), reference.stat())]

            warning_count = 0
            try:
                stamps = input_stamp()
                # A third-party warning can contain an absolute input path.
                with TemporaryDirectory(prefix="wps-paired-corpus-") as tmp, warnings.catch_warnings(record=True) as notices:
                    row = prepare_case(case, source, reference, Path(tmp), config)
                    warning_count = len(notices)
                if stamps != input_stamp():
                    row.update(status="INPUT_CHANGED", error_code="CORPUS_INPUT_CHANGED")
            except Exception as exc:
                row = {"status": "ENGINE_ERROR", "error_code": type(exc).__name__}
            row["warning_count"] = warning_count
            rows.append({"case": case, **row})
    finally:
        logging.disable(level)
    return {
        "mode": "offline_engine_and_synthetic_host_plan",
        "real_wps": "NOT_RUN",
        "old_final_differences": "INFORMATIONAL_ONLY",
        "status_counts": dict(Counter(row["status"] for row in rows)),
        "rows": rows,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT / "test_docx" / "test2")
    parser.add_argument("--case", metavar="T2-NN", help="run one local numbered pair")
    args = parser.parse_args()
    try:
        result = run(args.root, args.case)
    except ValueError as exc:
        code = str(exc)
        print(json.dumps({"error": code if re.fullmatch(r"CORPUS_[A-Z_]+", code) else type(exc).__name__}))
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return int(any(row["status"] != "PLAN_PASS" for row in result["rows"]))


if __name__ == "__main__":
    raise SystemExit(main())
