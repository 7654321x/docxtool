"""Offline native list contracts. Real WPS membership is never inferred from numId."""

from copy import deepcopy
from dataclasses import asdict
from hashlib import sha256
from io import BytesIO
from pathlib import Path

import pytest
from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn

from apps.wps.control.format_current_document import format_current_document
from apps.wps.control.native_format_plan import (
    NativeFormatPlanError, _host_rows, _simple_paragraph, build_native_format_plan, verify_numbering_receipt,
)
from apps.wps.control.native_numbering import prepare, split_rendered_prefix
from docxtool.document.engine.render_provenance import TRACE_KEY
from scripts.wps_paired_corpus_verify import paired_files, simulate_host_snapshot


def witness(rows, i, members, label, trailing=2, kind=3, level=1):
    rows[i]["numbering_witness"] = {
        "list_type": kind, "label": label, "level": level, "trailing": trailing,
        "member_starts": [rows[j]["range_start"] for j in members],
    }


def test_t201_real_engine_singleton_and_missing_live_evidence(tmp_path):
    corpus = Path(__file__).resolve().parents[2] / "test_docx" / "test2"
    if not any((corpus / "初稿").glob("*.docx")):
        pytest.skip("local T2 corpus unavailable")
    path, final = paired_files(corpus)["T2-01"]
    before = path.read_bytes(), final.read_bytes()
    original = Document(path)
    snapshot = simulate_host_snapshot(original, "T2-01")
    rows = _host_rows(snapshot, original)
    # Replay the isolated WPS read-only observation, never manufacture
    # membership in the offline corpus runner or in product code.
    witness(rows, 18, [18], "（二）")
    result = format_current_document(
        str(path), str(tmp_path / "engine.docx"), operation_id="T2-01", log_dir=tmp_path,
        host_snapshot=snapshot, request_id="T2-01", recognition_relay=lambda d, _: d,
        capture_native_provenance=True, strict_source_trial=True,
    )
    stats = deepcopy(result.export_stats)

    def build():
        return build_native_format_plan(
            path, result.output_path, result.export_stats, host_snapshot=snapshot,
            document_identity=snapshot["document_identity"], document_revision=snapshot["document_revision"],
            host_generation=1, enable_verified_page_boxes=True, enable_native_grid=True,
        )

    plan = build()
    assert len(plan["paragraphs"]) == 68
    group, = plan["numbering"]["groups"]
    entry, = group
    assert (entry["source_index"], entry["host_index"], entry["separator"]) == (18, 18, "")
    row, = [p for p in plan["paragraphs"] if p["source_index"] == 18]
    text = original.paragraphs[18].text
    assert row["text_sha256"] == sha256(text.encode()).hexdigest()
    assert row["text_length_utf16"] == 14 and row["style_id"] == "Normal"
    assert entry["projected_sha256"] == sha256(("（二）" + text).encode()).hexdigest()
    assert sum(run["length"] for run in entry["prefix_runs"]) == 3
    assert result.export_stats == stats
    changed = Document(path)
    p = changed.paragraphs[18]
    p._p.pPr.remove(p._p.pPr.numPr)
    p._p.pPr.addnext(p.add_run("（二）")._r)
    assert verify_numbering_receipt(Document(path), changed, plan["numbering"]) == {18: "（二）"}
    with pytest.raises(NativeFormatPlanError):
        verify_numbering_receipt(Document(path), original, plan["numbering"])
    for evidence in ({"protected": True}, {"member_starts": [0]}, {"label": "（一）"}, None):
        witness(rows, 18, [18], "（二）")
        if evidence:
            rows[18]["numbering_witness"].update(evidence)
        else:
            del rows[18]["numbering_witness"]
        held = build()
        assert held["numbering"] == {"groups": [], "held": [18]}
        assert len(held["paragraphs"]) == 67 and all(p["source_index"] != 18 for p in held["paragraphs"])
        assert not any(s["style_id"] == "Normal" for s in held["styles"])
        assert verify_numbering_receipt(Document(path), original, held["numbering"]) == {}
        with pytest.raises(NativeFormatPlanError):
            verify_numbering_receipt(Document(path), changed, held["numbering"])
    result.export_stats[TRACE_KEY][18]["source_sha256"] = "0" * 64
    with pytest.raises(NativeFormatPlanError, match="SOURCE_MAPPING"):
        build()
    assert (path.read_bytes(), final.read_bytes()) == before


@pytest.mark.parametrize("renamed", [False, True])
def test_native_held_rows_freeze_the_shared_normal_binding_without_blocking_safe_rows(tmp_path, renamed):
    source, output = tmp_path / "held.docx", tmp_path / "planned.docx"
    document = Document()
    if renamed:
        document.styles["Normal"]._element.set(qn("w:styleId"), "1")
        for reference in document.styles.element.xpath(".//w:basedOn[@w:val='Normal'] | .//w:next[@w:val='Normal']"):
            reference.set(qn("w:val"), "1")
    held = document.add_paragraph("需要保留原编号和原样式的段落。")
    held._p.get_or_add_pPr().get_or_add_numPr().get_or_add_numId().val = 1
    document.add_paragraph("不依赖编号的普通正文继续正常排版。")
    document.save(source)
    host = simulate_host_snapshot(document, "native-held-style-binding")

    result = format_current_document(
        str(source), str(output), operation_id="native-held-style-binding", log_dir=tmp_path, host_snapshot=host,
        capture_native_provenance=True, strict_source_trial=True, preserve_native_section_layout=True,
        recognition_relay=lambda doc, _kind: doc,
    )
    plan = build_native_format_plan(
        source, result.output_path, result.export_stats, host_snapshot=host,
        document_identity=host["document_identity"], document_revision=host["document_revision"],
        host_generation=1,
    )
    assert plan["numbering"] == {"groups": [], "held": [0]}
    assert "Normal" not in {style["style_id"] for style in plan["styles"]}
    row, = plan["paragraphs"]
    assert row["source_index"] == 1 and row["style_id"] == "Normal"
    assert row["format"]["LineSpacing"] > 0 and row["runs"][0]["font"]["Size"] > 0
    before, live = Document(source), Document(source)
    assert verify_numbering_receipt(before, live, plan["numbering"]) == {}
    live.styles["Normal"]._element.get_or_add_pPr().append(OxmlElement("w:contextualSpacing"))
    with pytest.raises(NativeFormatPlanError, match="PROTECTED_RANGE") as err:
        verify_numbering_receipt(before, live, plan["numbering"])
    assert err.value.evidence["failure_reason"] == "retained_style_ancestry_changed"
    assert err.value.evidence["output_index"] == 0


@pytest.mark.parametrize("mode", ["level", "zero", "active_base", "live", "change", "duplicate"])
def test_unbound_level_and_disabled_list_do_not_hide_ordinary_text(mode):
    doc = Document()
    p = doc.add_paragraph("正文。", style="Subtitle")
    mark = p.style.element.get_or_add_pPr().get_or_add_numPr()
    mark.get_or_add_ilvl().val = 1
    if mode == "active_base":
        p.style.base_style.element.get_or_add_pPr().get_or_add_numPr().get_or_add_numId().val = 7
    if mode == "zero":
        p._p.get_or_add_pPr().get_or_add_numPr().get_or_add_numId().val = 0
    if mode == "change":
        mark.append(OxmlElement("w:numberingChange"))
    if mode == "duplicate":
        mark.append(deepcopy(mark.ilvl))
    rows = _host_rows(simulate_host_snapshot(doc, "list"), doc)
    if mode == "live":
        witness(rows, 0, [0], "1.")
    result = prepare(doc, rows)
    assert not result.groups
    assert result.held_source_indexes == (() if mode in ("level", "zero") else (0,))


def numbered_fixture():
    doc = Document()
    for i in range(4):
        p = doc.add_paragraph("正文😀e\u0301")
        num = p._p.get_or_add_pPr().get_or_add_numPr()
        num.get_or_add_numId().val = i + 1
    rows = _host_rows(simulate_host_snapshot(doc, "synthetic"), doc)
    for i in range(4):
        witness(rows, i, [i // 2 * 2, i // 2 * 2 + 1], str(i + 1) + ".", i % 2)
    return doc, rows


@pytest.mark.parametrize("marker", ["bare", "with_level", "active", "wrong_level", "extra", "duplicate", "changed_suffix"])
def test_receipt_checks_only_the_converted_row_cleared_numbering_markup(marker):
    source, rows = numbered_fixture()
    clean_copy = BytesIO()
    source.save(clean_copy)
    original = clean_copy.getvalue()
    converted = Document(BytesIO(original))
    group = prepare(source, rows, selected_host_indexes=[0, 1]).groups[0]
    receipt = {"groups": [[asdict(entry) for entry in group]], "held": [2, 3]}
    for entry in group:
        p = converted.paragraphs[entry.source_index]
        mark = p._p.pPr.numPr
        mark.numId.val = 7 if marker == "active" else 0
        if marker not in ("bare",):
            mark.get_or_add_ilvl().val = 8 if marker == "wrong_level" else entry.level - 1
        if marker == "extra":
            mark.append(OxmlElement("w:numberingChange"))
        if marker == "duplicate":
            p._p.pPr.append(deepcopy(mark))
        p._p.pPr.addnext(p.add_run(entry.prefix)._r)
        if marker == "changed_suffix":
            p.runs[1].text += "改字"
    if marker in ("bare", "with_level"):
        assert verify_numbering_receipt(Document(BytesIO(original)), converted, receipt) == {
            x.source_index: x.prefix for x in group
        }
    else:
        with pytest.raises(NativeFormatPlanError, match="PRESERVATION_MISMATCH") as err:
            verify_numbering_receipt(Document(BytesIO(original)), converted, receipt)
        assert err.value.evidence["property_action"] == "verify_native_list_receipt"
        assert err.value.evidence["failure_reason"] == (
            "converted_prefix_or_suffix_changed" if marker == "changed_suffix" else "numbering_not_cleared"
        )
        assert err.value.evidence["source_index"] == 0
        assert "改字" not in repr(err.value.evidence)


@pytest.mark.parametrize("mutation", ["none", "retained_level", "retained_ref", "unowned_number",
                                      "shared_consumed", "extra_abstract", "retained_override"])
def test_compaction_is_only_for_consumed_number_with_exact_other_definitions(mutation):
    source = Document()
    numbered = source.add_paragraph("保留原文。")
    mark = numbered._p.get_or_add_pPr().get_or_add_numPr()
    mark.get_or_add_ilvl().val = 0
    mark.get_or_add_numId().val = 55
    definitions = source.part.numbering_part._element
    a = deepcopy(definitions.findall(qn("w:abstractNum"))[0])
    a.set(qn("w:abstractNumId"), "55")
    definitions.findall(qn("w:abstractNum"))[-1].addnext(a)
    n = deepcopy(definitions.findall(qn("w:num"))[0])
    n.set(qn("w:numId"), "55")
    n.find(qn("w:abstractNumId")).set(qn("w:val"), "55")
    definitions.append(n)
    if mutation == "shared_consumed":
        source.styles.element.xpath(".//w:numPr/w:numId")[0].set(qn("w:val"), "55")
    rows = _host_rows(simulate_host_snapshot(source, "isolated-list-compaction"), source)
    witness(rows, 0, [0], "一、")
    group, = prepare(source, rows).groups
    receipt = {"groups": [[asdict(entry) for entry in group]], "held": []}

    stream = BytesIO()
    source.save(stream)
    target = Document(BytesIO(stream.getvalue()))
    paragraph = target.paragraphs[0]
    paragraph._p.pPr.numPr.numId.val = 0
    paragraph._p.pPr.addnext(paragraph.add_run("一、")._r)
    after = target.part.numbering_part._element
    for node in list(after):
        if node.get(qn("w:abstractNumId")) == "55" or node.get(qn("w:numId")) == "55":
            after.remove(node)
        elif node.tag == qn("w:abstractNum"):
            node.set(qn("w:abstractNumId"), str(int(node.get(qn("w:abstractNumId"))) + 20))
        elif node.tag == qn("w:num"):
            child = node.find(qn("w:abstractNumId"))
            child.set(qn("w:val"), str(int(child.get(qn("w:val"))) + 20))
    if mutation == "retained_level":
        after.xpath("./w:abstractNum/w:lvl/w:lvlText")[0].set(qn("w:val"), "位置不应变")
    elif mutation == "retained_ref":
        target.styles.element.xpath(".//w:numPr/w:numId")[0].set(qn("w:val"), "2")
    elif mutation == "unowned_number":
        after.remove(after.findall(qn("w:num"))[0])
    elif mutation == "extra_abstract":
        replacement = deepcopy(after.findall(qn("w:abstractNum"))[0])
        replacement.set(qn("w:abstractNumId"), "123")
        after.insert(0, replacement)
    elif mutation == "retained_override":
        override = OxmlElement("w:lvlOverride")
        override.set(qn("w:ilvl"), "0")
        after.findall(qn("w:num"))[0].append(override)

    if mutation == "none":
        proof = verify_numbering_receipt(source, target, receipt)
        assert proof == {0: "一、"} and proof.compaction_count == 1
        assert not any(proof.owns_relation(rel) for rel in target.part.rels.values()
                       if rel.reltype.rsplit("/", 1)[-1] != "numbering")
    else:
        with pytest.raises(NativeFormatPlanError, match="PROTECTED_PART_CHANGED") as exc:
            verify_numbering_receipt(source, target, receipt)
        assert exc.value.evidence["property_action"] == "verify_definition_compaction"
        assert "位置不应变" not in repr(exc.value.evidence)


@pytest.mark.parametrize("bad", ["none", "partial", "conflict", "field", "bookmark", "foreign", "duplicate", "wrong_type"])
def test_complete_group_only_preserves_all_unbound_members(bad):
    doc, rows = numbered_fixture()
    if bad == "partial":
        rows[2].pop("numbering_witness")
    if bad == "conflict":
        witness(rows, 3, [3], "4.")
    if bad in ("field", "bookmark"):
        mark = OxmlElement("w:fldChar" if bad == "field" else "w:bookmarkStart")
        if bad == "field":
            mark.set(qn("w:fldCharType"), "begin")
        doc.paragraphs[1]._p.append(mark)
    if bad == "foreign":
        rows[2]["numbering_witness"]["member_starts"].append(5000)
    if bad == "duplicate":
        rows[2]["numbering_witness"]["member_starts"].append(rows[2]["range_start"])
    if bad == "wrong_type":
        rows[3]["numbering_witness"]["trailing"] = True
    receipt = prepare(doc, rows, selected_host_indexes=[1, 2, 3])
    if bad != "none":
        assert not receipt.groups and receipt.held_source_indexes == (0, 1, 2, 3)
        return
    assert receipt.held_source_indexes == (0, 1)
    group, = receipt.groups
    assert [e.prefix for e in group] == ["3.\t", "4. "]
    left = doc.paragraphs[2]
    after = Document().add_paragraph("3." + left.text)
    suffix, runs = split_rendered_prefix(left, after, group[0])
    assert suffix.text == left.text and runs[0][0] == "3.\t"
    after.text = "3.\t" + left.text
    assert not _simple_paragraph(after)
    assert _simple_paragraph(after, materialized_prefix="3.\t")
    assert not _simple_paragraph(after, materialized_prefix="4.\t")
    after.add_run("\t")
    assert not _simple_paragraph(after, materialized_prefix="3.\t")
