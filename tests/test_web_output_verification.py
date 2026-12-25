"""Web verification: real Web export plus controlled independent style witnesses."""
from dataclasses import replace
from hashlib import sha256
from io import BytesIO
import base64
import json
from pathlib import Path

from docx import Document
from docx.document import Document as DocxDocument
from docx.enum.style import WD_STYLE_TYPE
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.shared import Pt
import pytest

from docxtool.document.configuration.validation import load_default_format_config
from docxtool.web.format_request import decode_format_config
from docxtool.document.verification.interval_proof import Binding, State
from docxtool.document.verification.web_output import (
    W,
    ExpectedParagraph,
    ParagraphLayout,
    PlannedParagraph,
    WebIntent,
    WebObservation,
    format_and_verify_web_copy,
    plan_web_paragraph_layout,
    verify_web_output,
    verify_web_size,
    web_profile_fingerprint,
)


def _digest(value):
    return sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


def _intent(text, spans, *, rows=1, row=0, config=None):
    return WebIntent(
        Binding("web-docxtool-v1", web_profile_fingerprint(config or {"test": "controlled fixture"}),
                _digest([rows, row, text, spans])),
        (W("p"),) * rows + (W("sectPr"),),
        (ExpectedParagraph(row, text, spans),),
    )


def _package(doc):
    io = BytesIO()
    doc.save(io)
    return io.getvalue()


def _verify(intent, doc):
    package = _package(doc)
    return verify_web_size(intent, WebObservation(intent.binding, sha256(package).hexdigest(), package))


def _inherited():
    doc = Document()
    parent = doc.styles.add_style("Known Size Parent", WD_STYLE_TYPE.PARAGRAPH)
    parent.font.size = Pt(16)
    child = doc.styles.add_style("Known Size Child", WD_STYLE_TYPE.PARAGRAPH)
    child.base_style = parent
    char_parent = doc.styles.add_style("Known Character Parent", WD_STYLE_TYPE.CHARACTER)
    char_parent.font.size = Pt(14)
    char_child = doc.styles.add_style("Known Character Child", WD_STYLE_TYPE.CHARACTER)
    char_child.base_style = char_parent
    p = doc.add_paragraph(style=child)
    p.add_run("A")
    p.add_run("B", style=char_child)
    p.add_run("C", style=char_child).font.size = Pt(12)
    return doc, p, parent, char_parent


def test_paragraph_and_character_inheritance_then_direct_override():
    doc, _, _, _ = _inherited()
    out = _verify(_intent("ABC", ((0, 1, 32), (1, 2, 28), (2, 3, 24))), doc)
    assert [t.state for t in out] == [State.MATCH] * 3


def test_one_changed_middle_override_cannot_disappear_in_first_run():
    doc, p, _, _ = _inherited()
    p.runs[1].font.size = Pt(17)
    out = _verify(_intent("ABC", ((0, 1, 32), (1, 2, 28), (2, 3, 24))), doc)
    assert [(t.start, t.end, t.state) for t in out] == [
        (0, 1, State.MATCH), (1, 2, State.MISMATCH), (2, 3, State.MATCH),
    ]


def test_wrong_inherited_size_is_found_even_when_direct_size_stays_unchanged():
    doc, _, parent, char_parent = _inherited()
    parent.font.size = Pt(18)
    char_parent.font.size = Pt(17)
    out = _verify(_intent("ABC", ((0, 1, 32), (1, 2, 28), (2, 3, 24))), doc)
    assert [t.state for t in out] == [State.MISMATCH, State.MISMATCH, State.MATCH]


@pytest.mark.parametrize("case", ["text", "table", "style_cycle", "styles_duplicate", "complex_slot", "num"])
def test_refuses_unproven_input_or_binding(case):
    doc, p, parent, _ = _inherited()
    if case == "text":
        p.runs[1].text = "X"
    elif case == "table":
        doc.add_table(rows=1, cols=1)
    elif case == "style_cycle":
        parent.base_style = p.style
    elif case == "styles_duplicate":
        from copy import deepcopy
        doc.styles.element.append(deepcopy(parent.element))
    elif case == "complex_slot":
        parent.element.rPr.append(OxmlElement("w:cs"))
    elif case == "num":
        parent.element.get_or_add_pPr().append(OxmlElement("w:numPr"))
    result = _verify(_intent("ABC", ((0, 3, 32),)), doc)
    assert {t.state for t in result} == {State.NEEDS_MORE_EVIDENCE}


def test_merge_and_split_with_same_effective_values_are_equivalent():
    doc = Document()
    p = doc.add_paragraph()
    for txt in ("A", "\u6d4b\u8bd5", "D"):
        p.add_run(txt).font.size = Pt(16)
    out = _verify(_intent("A\u6d4b\u8bd5D", ((0, 4, 32),)), doc)
    assert [t.state for t in out] == [State.MATCH] * 3
    assert [(t.start, t.end) for t in out] == [(0, 1), (1, 3), (3, 4)]


def test_untrusted_output_or_other_renderer_are_not_semantic_checks():
    doc, _, _, _ = _inherited()
    intent = _intent("ABC", ((0, 1, 32),))
    package = _package(doc)
    observed = WebObservation(intent.binding, "a" * 64, package)
    assert verify_web_size(intent, observed)[0].reason == "unbound_output_package"
    wrong = replace(observed, binding=replace(intent.binding, renderer="wps_builtin"),
                    output_digest=sha256(package).hexdigest())
    assert verify_web_size(intent, wrong)[0].reason == "unbound_output_package"


NOTICE = (
    "\u5173\u4e8e\u5f00\u5c55\u793e\u533a\u516c\u5171\u670d\u52a1\u4e13\u9879\u6838\u67e5\u7684\u901a\u77e5",
    "\u5404\u793e\u533a\u670d\u52a1\u7ad9\uff1a",
    "\u4e00\u3001\u5de5\u4f5c\u76ee\u6807",
    "\uff08\u4e00\uff09\u6838\u67e5\u5de5\u4f5c\u8303\u56f4",
    "1. \u6838\u67e5\u91cd\u70b9",
    "\uff081\uff09\u767b\u8bb0\u6838\u67e5\u7ed3\u679c",
    "\u7b2c29\u9879\u6838\u67e5\u8bb0\u5f55\u7cfb\u7edf\u7f16\u53f7ABC\uff0c\u6838\u5bf9\u6587\u5b57\u4fdd\u6301\u539f\u6837\u3002",
    "\u9644\u4ef6\uff1a1. \u516c\u5171\u670d\u52a1\u6838\u67e5\u6e05\u5355",
    "2. \u95ee\u9898\u6574\u6539\u8bb0\u5f55\u8868",
    "\u67d0\u793e\u533a\u516c\u5171\u670d\u52a1\u4e2d\u5fc3",
    "2026\u5e7412\u670810\u65e5",
)


@pytest.mark.parametrize("corrupted", [False, True])
def test_actual_web_profile_public_entry_size_overrides(tmp_path, monkeypatch, corrupted):
    # The two obligations are the same independent expected settings in
    # tests/test_web_profile_authority.py, not a second rendering of the output.
    config = load_default_format_config()
    config["styles"][6].update(font="Arial", size="\u56db\u53f7")
    config["styles"][7].update(font="Calibri", size="\u4e94\u53f7")
    config["styles"][8].update(font="\u4eff\u5b8b")
    raw = base64.urlsafe_b64encode(json.dumps(config, ensure_ascii=False).encode()).decode().rstrip("=")
    parsed = decode_format_config(
        {"X-Format-Config": raw, "X-Format-Config-Encoding": "base64url-json"},
        max_header_bytes=96 * 1024, max_json_bytes=64 * 1024,
    )
    # Offsets belong to the authored fixture, not observed tone or output.
    fixture = _intent(NOTICE[6], ((1, 3, 28), (12, 15, 21)), rows=len(NOTICE), row=6, config=parsed)
    s, o = tmp_path / "fixture.docx", tmp_path / "formatted.docx"
    src = Document()
    for line in NOTICE:
        src.add_paragraph(line)
    src.save(s)
    original = s.read_bytes()
    if corrupted:
        save = DocxDocument.save

        def altered_save(doc, path):
            if isinstance(path, (str, Path)) and Path(path) == o:
                run, = [item for item in doc.paragraphs[6].runs if item.text == "ABC"]
                run.font.size = Pt(15)
            return save(doc, path)

        monkeypatch.setattr(DocxDocument, "save", altered_save)
    receipt = format_and_verify_web_copy(s, o, format_config=parsed, intent=fixture)
    assert s.read_bytes() == original
    assert Path(receipt.formatted.output_path) == o
    findings = receipt.findings
    assert [(i.start, i.end, i.state) for i in findings] == [
        (1, 3, State.MATCH), (12, 15, State.MISMATCH if corrupted else State.MATCH),
    ]



def test_web_acceptance_refuses_wrong_profile_and_existing_output_before_render(tmp_path):
    input_path = tmp_path / "fixture.docx"
    out = tmp_path / "not-created.docx"
    doc = Document()
    doc.add_paragraph("ABC")
    doc.save(input_path)
    config = load_default_format_config()
    fixture = _intent("ABC", ((0, 3, 32),), config=config)
    wrong = json.loads(json.dumps(config))
    wrong["styles"][7]["font"] = "Calibri" if config["styles"][7]["font"] != "Calibri" else "Arial"
    with pytest.raises(ValueError, match="does not match"):
        format_and_verify_web_copy(input_path, out, format_config=wrong, intent=fixture)
    assert not out.exists()
    before = input_path.read_bytes()
    with pytest.raises(ValueError, match="new isolated copy"):
        format_and_verify_web_copy(input_path, input_path, format_config=config, intent=fixture)
    assert input_path.read_bytes() == before



def _layout_profile(title_align, body_align, page_pt, title_pt, body_pt):
    config = load_default_format_config()
    config["styles"][0]["align"] = title_align
    config["styles"][5]["align"] = body_align
    config["page"]["line_spacing_pt"] = page_pt
    for i, pt in ((0, title_pt), (5, body_pt)):
        if pt is None:
            config["styles"][i].pop("line_spacing_pt", None)
        else:
            config["styles"][i]["line_spacing_pt"] = pt
    raw = base64.urlsafe_b64encode(json.dumps(config, ensure_ascii=False).encode()).decode().rstrip("=")
    return decode_format_config(
        {"X-Format-Config": raw, "X-Format-Config-Encoding": "base64url-json"},
        max_header_bytes=96 * 1024, max_json_bytes=64 * 1024,
    )


def _layout_fixture(tmp_path, profile):
    source = tmp_path / "layout-fixture.docx"
    document = Document()
    for line in NOTICE:
        document.add_paragraph(line)
    document.save(source)
    rows = (PlannedParagraph(0, NOTICE[0], "title"), PlannedParagraph(6, NOTICE[6], "body"))
    tags = (W("p"),) * len(NOTICE) + (W("sectPr"),)
    return source, plan_web_paragraph_layout(source, format_config=profile, body_child_tags=tags, paragraphs=rows)


def _field_states(findings):
    return {(v.key.owner.physical_index, v.key.property): v.state for v in findings}


@pytest.mark.parametrize("settings, expected", [
    (("\u53f3\u5bf9\u9f50", "\u5c45\u4e2d", 25.75, 32.5, None), (("right", 650), ("center", 515))),
    (("\u5de6\u5bf9\u9f50", "\u53f3\u5bf9\u9f50", 30.25, None, 27.35), (("left", 605), ("right", 547))),
])
def test_configured_plain_layout_through_real_web_output(tmp_path, settings, expected):
    profile = _layout_profile(*settings)
    document, intent = _layout_fixture(tmp_path, profile)
    before = document.read_bytes()
    # The role and the numeric expectation are independent of the exported file.
    assert tuple((r.layout.alignment, r.layout.fixed_line_twips) for r in intent.paragraphs) == expected
    assert intent.source_digest == sha256(before).hexdigest()
    output = tmp_path / "layout-output.docx"
    receipt = format_and_verify_web_copy(document, output, format_config=profile, intent=intent)
    assert Path(receipt.formatted.output_path) == output
    assert document.read_bytes() == before
    assert _field_states(receipt.findings) == {
        (i, key): State.MATCH for i in (0, 6) for key in ("alignment", "line_spacing")
    }


def test_wrong_values_in_actual_web_export_are_not_blessed_by_its_new_digest(tmp_path, monkeypatch):
    profile = _layout_profile("right", "center", 25.75, 32.5, None)
    source, intent = _layout_fixture(tmp_path, profile)
    output = tmp_path / "altered-output.docx"
    before = source.read_bytes()
    save = DocxDocument.save

    def altered_save(document, path):
        if isinstance(path, (str, Path)) and Path(path) == output:
            document.paragraphs[0].alignment = WD_ALIGN_PARAGRAPH.LEFT
            spacing = document.paragraphs[6]._p.pPr.find(W("spacing"))
            assert spacing.get(W("line")) == "515"
            spacing.set(W("lineRule"), "auto")  # Same digits, different units.
        return save(document, path)

    monkeypatch.setattr(DocxDocument, "save", altered_save)
    receipt = format_and_verify_web_copy(source, output, format_config=profile, intent=intent)
    assert _field_states(receipt.findings) == {
        (0, "alignment"): State.MISMATCH, (0, "line_spacing"): State.MATCH,
        (6, "alignment"): State.MATCH, (6, "line_spacing"): State.MISMATCH,
    }
    assert source.read_bytes() == before


def _single_paragraph_layout(doc, size_checks=()):
    p = doc.paragraphs[0]
    return replace(_intent(p.text, size_checks), paragraphs=(
        ExpectedParagraph(0, p.text, size_checks, ParagraphLayout("center", 595)),
    ))


def _style_layout():
    doc = Document()
    parent = doc.styles.add_style("Layout Parent", WD_STYLE_TYPE.PARAGRAPH)
    parent.paragraph_format.alignment = WD_ALIGN_PARAGRAPH.CENTER
    child = doc.styles.add_style("Layout Child", WD_STYLE_TYPE.PARAGRAPH)
    child.base_style = parent
    child.paragraph_format.space_after = Pt(3)
    p = doc.add_paragraph("Exact line", style=child)
    spacing = parent.element.get_or_add_pPr().get_or_add_spacing()
    spacing.set(W("line"), "595")
    spacing.set(W("lineRule"), "exact")
    return doc, p, parent


@pytest.mark.parametrize("change, line_result, align_result", [
    ("style_parent_exact", State.MATCH, State.MATCH),
    ("style_wrong_alignment", State.MATCH, State.MISMATCH),
    ("style_same_number_auto", State.MISMATCH, State.MATCH),
    ("style_same_number_at_least", State.MISMATCH, State.MATCH),
    ("style_wrong_twips", State.MISMATCH, State.MATCH),
    ("style_missing_mode", State.NEEDS_MORE_EVIDENCE, State.MATCH),
    ("style_split_pair", State.NEEDS_MORE_EVIDENCE, State.MATCH),
    ("direct_overrides_style", State.MISMATCH, State.MISMATCH),
    ("section_change", State.NEEDS_MORE_EVIDENCE, State.NEEDS_MORE_EVIDENCE),
])
def test_layout_style_modes_and_independent_fields(change, line_result, align_result):
    doc, p, parent = _style_layout()
    spacing = parent.element.pPr.spacing
    if change == "style_wrong_alignment":
        parent.paragraph_format.alignment = WD_ALIGN_PARAGRAPH.LEFT
    elif change == "style_same_number_auto":
        spacing.set(W("lineRule"), "auto")
    elif change == "style_same_number_at_least":
        spacing.set(W("lineRule"), "atLeast")
    elif change == "style_wrong_twips":
        spacing.set(W("line"), "30")
    elif change == "style_missing_mode":
        spacing.attrib.pop(W("lineRule"))
    elif change == "style_split_pair":
        p._p.get_or_add_pPr().get_or_add_spacing().set(W("line"), "595")
    elif change == "direct_overrides_style":
        p.alignment = WD_ALIGN_PARAGRAPH.RIGHT
        direct = p._p.get_or_add_pPr().get_or_add_spacing()
        direct.set(W("lineRule"), "exact")
        direct.set(W("line"), "615")
    elif change == "section_change":
        parent.element.get_or_add_pPr().append(OxmlElement("w:sectPr"))
    assert _field_states(_verify(_single_paragraph_layout(doc), doc)) == {
        (0, "alignment"): align_result, (0, "line_spacing"): line_result,
    }


def test_web_layout_intent_rejects_different_request_or_source_before_export(tmp_path):
    current = _layout_profile("right", "center", 25.75, 32.5, None)
    source, intent = _layout_fixture(tmp_path, current)
    other = _layout_profile("left", "right", 30.25, None, 27.35)
    output = tmp_path / "not-created.docx"
    with pytest.raises(ValueError, match="does not match this format configuration"):
        format_and_verify_web_copy(source, output, format_config=other, intent=intent)
    edit = Document(source)
    edit.add_paragraph("Changed original")
    edit.save(source)
    with pytest.raises(ValueError, match="does not match this source package"):
        format_and_verify_web_copy(source, output, format_config=current, intent=intent)
    assert not output.exists()


def test_wrong_body_coordinates_or_unbound_bytes_are_not_layout_evidence():
    doc, p, _ = _style_layout()
    intent = _single_paragraph_layout(doc)
    p.runs[0].text = "Other line"
    assert {finding.state for finding in _verify(intent, doc)} == {State.NEEDS_MORE_EVIDENCE}
    p.runs[0].text = intent.paragraphs[0].exact_text
    doc.add_table(rows=1, cols=1)
    assert {finding.reason for finding in _verify(intent, doc)} == {"different_body_topology"}
    package = _package(doc)
    result = verify_web_output(intent, WebObservation(intent.binding, "0" * 64, package))
    assert {finding.reason for finding in result} == {"unbound_output_package"}


def test_one_layout_obligation_cannot_claim_font_size_for_unproven_run():
    doc, p, _ = _style_layout()
    p.runs[0].font.size = Pt(16)
    findings = _verify(_single_paragraph_layout(doc, ((0, 1, 40),)), doc)
    assert _field_states(findings) == {(0, "font_size"): State.MISMATCH,
                                       (0, "alignment"): State.MATCH, (0, "line_spacing"): State.MATCH}


def test_web_layout_planner_does_not_use_fallback_config_or_special_roles(tmp_path):
    profile = _layout_profile("right", "center", 25.75, 32.5, None)
    source, intent = _layout_fixture(tmp_path, profile)
    fields = (PlannedParagraph(1, NOTICE[1], "addressing"),)
    with pytest.raises(ValueError, match="unsupported planned plain Web paragraph"):
        plan_web_paragraph_layout(source, format_config=profile,
                                  body_child_tags=intent.body_child_tags, paragraphs=fields)
    with pytest.raises(ValueError, match="missing parsed Web format configuration"):
        plan_web_paragraph_layout(source, format_config={},
                                  body_child_tags=intent.body_child_tags, paragraphs=fields)


def test_actual_export_digest_cannot_stand_in_for_source_binding(tmp_path):
    profile = _layout_profile("right", "center", 25.75, 32.5, None)
    source, intent = _layout_fixture(tmp_path, profile)
    output = tmp_path / "layout-output.docx"
    assert all(row.state is State.MATCH for row in
               format_and_verify_web_copy(source, output, format_config=profile, intent=intent).findings)
    package = output.read_bytes()
    wrong = WebObservation(intent.binding, sha256(package).hexdigest(), package, "a" * 64)
    assert {row.reason for row in verify_web_output(intent, wrong)} == {"unbound_output_package"}
