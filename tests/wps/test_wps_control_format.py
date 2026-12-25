"""Split regression tests from the former test_wps_app module (test_wps_control_format.py)."""

# ruff: noqa: F405


from copy import deepcopy
import json

from apps.wps.recognition_relay import relay_recognition

from docx.shared import Pt

from tests.wps.support.wps_app_support import *  # noqa: F401,F403,F405
from docxtool.document.configuration.models import PageSettings
from docxtool.application.official_document import OfficialRecognitionResult


def _test_relay(document, kind):
    class Echo:
        def relay_recognition(self, payload):
            return json.loads(json.dumps(payload, ensure_ascii=False))
    return relay_recognition(document, kind, Echo())



@pytest.mark.parametrize("old_title_style", [False, True])
def test_title_and_service_station_recipient_agree_before_and_after_native_format(tmp_path, old_title_style):
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from apps.wps.control.native_format_plan import build_native_format_plan
    from docxtool.document.source_tape import utf16_length

    texts = ["关于开展社区公共服务专项核查的通知", "各社区服务站：", "一、工作目标", "请认真组织开展专项检查。"]
    source, output = tmp_path / "source.docx", tmp_path / "result.docx"
    document = Document()
    for text in texts:
        document.add_paragraph(text)
    if old_title_style:
        for paragraph, size in zip(document.paragraphs, [16, 22]):
            paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
            paragraph.runs[0].font.size = Pt(size)
            paragraph.runs[0].bold = True
        stale = document.paragraphs[1].paragraph_format
        stale.left_indent, stale.right_indent, stale.first_line_indent = Pt(32), Pt(16), Pt(-16)
        outline = OxmlElement("w:outlineLvl")
        outline.set(qn("w:val"), "0")
        document.paragraphs[1]._p.get_or_add_pPr().append(outline)
    document.save(source)
    snapshot = _multi_paragraph_snapshot(texts)
    offset = 0
    for row in snapshot["paragraphs"]:
        end = offset + utf16_length(row["raw_text"]) + 1
        row.update(range_start=offset, range_end=end)
        offset = end
    result = format_module.format_current_document(
        str(source), str(output), recognition_relay=_test_relay, operation_id="station-recipient",
        log_dir=tmp_path / "logs", host_snapshot=snapshot, strict_source_trial=True,
        capture_native_provenance=True, request_id="station-recipient",
    )
    rendered = Document(output)
    assert [p.text for p in rendered.paragraphs] == texts
    title, recipient = rendered.paragraphs[:2]
    assert title.style.style_id == "DCT-Title" and title.alignment == WD_ALIGN_PARAGRAPH.CENTER
    assert recipient.style.style_id == "DCT-Recipient" and recipient.alignment == WD_ALIGN_PARAGRAPH.LEFT
    native = build_native_format_plan(
        source, output, result.export_stats, host_snapshot=snapshot, document_identity=snapshot["document_identity"],
        document_revision=snapshot["document_revision"], host_generation=1, selected_host_paragraph_indexes=None,
        enable_verified_page_boxes=True, enable_native_grid=True,
    )
    fmt = native["paragraphs"][1]["format"]
    assert fmt["Alignment"] == 0 and fmt["OutlineLevel"] == 10
    assert fmt["LineUnitBefore"] == 1 and fmt["LineUnitAfter"] == 0
    assert fmt["LineSpacingRule"] == 4 and fmt["LineSpacing"] == 28
    assert fmt["DisableLineHeightGrid"] is False
    indent = recipient._p.pPr.find(qn("w:ind"))
    for side in ("left", "right", "firstLine"):
        assert indent.get(qn("w:" + side)) == indent.get(qn("w:" + side + "Chars")) == "0"
        assert fmt["CharacterUnit" + side[0].upper() + side[1:] + "Indent"] == 0
        assert fmt[side[0].upper() + side[1:] + "Indent"] == 0
    assert all(qn("w:" + key) not in indent.attrib for key in ("hanging", "hangingChars"))
    for paragraph, font, size in ((title, "方正小标宋简体", 22), (recipient, "仿宋_GB2312", 16)):
        run = paragraph.runs[0]
        assert run._r.rPr.rFonts.get(qn("w:eastAsia")) == font
        assert run.font.size == Pt(size) and run.bold is False

    for path in (source, output):
        plan = recognize_docx(path, processing_mode="structural", recognition_mode="authoritative")
        rows = bind_preview(plan, snapshot)["items"][:2]
        assert [row["type_id"] for row in rows] == ["title", "addressing"]
        assert [row["format_role"] for row in rows] == ["title", "recipient"]
        assert [row["host_paragraph_index"] for row in rows] == [0, 1]
        assert all(row["preview_eligible"] for row in rows)


@pytest.mark.parametrize(("line", "recipient"), [("各社区服务站：", True), ("各位委员：", False)])
def test_native_dual_zero_for_all_recipient_roles_with_old_wps_styles(tmp_path, line, recipient):
    from docx.enum.style import WD_STYLE_TYPE
    from apps.wps.control.native_format_plan import build_native_format_plan
    from docxtool.document.engine.render_provenance import TRACE_KEY

    texts = ["关于开展社区公共服务专项核查的通知", line, "一、工作目标", "请认真组织开展专项检查。"]
    source, output = tmp_path / "old.docx", tmp_path / "out.docx"
    doc = Document()
    # WPS round-trip: the child has a zero character indent but only its
    # parent carries the physical fallback (850 twips = 42.5 pt).
    normal = doc.styles["Normal"]
    old = doc.styles.add_style("Docxtool Recipient", WD_STYLE_TYPE.PARAGRAPH)
    old.base_style = normal
    old.element.set(qn("w:styleId"), "11")
    for owner, pairs in ((normal, {"firstLine": "850", "firstLineChars": "200"}), (old, {"firstLineChars": "0"})):
        indent = OxmlElement("w:ind")
        for key, val in pairs.items():
            indent.set(qn("w:" + key), val)
        owner.element.get_or_add_pPr().append(indent)
    for index, text in enumerate(texts):
        doc.add_paragraph(text, style=old if index == 1 else normal)
    doc.save(source)
    snapshot = _multi_paragraph_snapshot(texts)
    offset = 0
    for row in snapshot["paragraphs"]:
        end = offset + len(row["raw_text"]) + 1
        row.update(range_start=offset, range_end=end)
        offset = end
    result = format_module.format_current_document(
        str(source), str(output), recognition_relay=_test_relay, operation_id="recipient-inherit",
        log_dir=tmp_path / "logs", host_snapshot=snapshot, strict_source_trial=True,
        capture_native_provenance=True, request_id="recipient-inherit",
    )
    plan = build_native_format_plan(
        source, output, result.export_stats, host_snapshot=snapshot, document_identity=snapshot["document_identity"],
        document_revision=snapshot["document_revision"], host_generation=1, selected_host_paragraph_indexes=None,
        enable_verified_page_boxes=True, enable_native_grid=True,
    )
    assert [p.text for p in Document(output).paragraphs] == texts
    assert result.export_stats[TRACE_KEY][1].get("front_recipient", False) is recipient
    main = plan["paragraphs"][1]
    assert main["style_id"] == "DCT-Recipient"
    assert main["format"]["CharacterUnitFirstLineIndent"] == 0
    assert main["format"].get("FirstLineIndent") == 0
    assert plan["paragraphs"][3]["format"]["CharacterUnitFirstLineIndent"] == 2
    assert "FirstLineIndent" not in plan["paragraphs"][3]["format"]


@pytest.mark.parametrize("text", ["各部门：", "各位委员："])
def test_preview_maps_front_recipient_and_salutation_to_one_role(tmp_path, text):
    texts = ["工作会议讲话", text, "请认真组织开展专项检查。"]
    source = tmp_path / "salutation.docx"
    doc = Document()
    for line in texts:
        doc.add_paragraph(line)
    doc.save(source)
    plan = recognize_docx(source, processing_mode="structural", recognition_mode="authoritative")
    item = bind_preview(plan, _multi_paragraph_snapshot(texts))["items"][1]
    assert item["type_id"] == "addressing"
    assert item["format_role"] == "recipient"


def test_legacy_salutation_style_name_normalizes_without_changing_values():
    from docxtool.document.configuration.models import StyleRule

    styles = [{} for _ in range(24)]
    styles[10] = {"name": "称呼", "font": "宋体", "indent": 0, "spacing_before": 1}
    rule = StyleRule.from_config_dict({"styles": styles})[10]

    assert rule.level_name == "主送对象"
    assert rule.font == "宋体"
    assert rule.first_line_indent == 0
    assert rule.spacing_before == 1


def test_preview_binding_uses_sdk_confirmed_host_range(tmp_path):
    source = tmp_path / "source.docx"
    document = Document()
    document.add_paragraph("普通正文内容")
    document.save(source)

    plan = recognize_docx(source, recognition_mode="authoritative")
    result = bind_preview(plan, _snapshot("普通正文内容"))

    assert result["confirmed_count"] >= 1
    eligible = [item for item in result["items"] if item["preview_eligible"]]
    assert eligible
    assert all(item["binding_status"] == "confirmed" for item in eligible)
    assert all(item["host_paragraph_index"] == 0 for item in eligible)
    assert all(item["raw_fragment_sha256"] for item in eligible)


@pytest.mark.parametrize("same_physical_paragraph", [False, True])
def test_preview_binding_includes_signature_date_comment_range(tmp_path, same_physical_paragraph):
    agency = "北京市人民政府办公室"
    date = "2026年1月1日"
    text_lines = [
        "关于加强机关日常管理工作的通知",
        "各部门：",
        "请认真做好机关日常管理工作。",
    ]
    if same_physical_paragraph:
        text_lines.append(agency + "\n" + date)
    else:
        text_lines.extend((agency, date))
    source = tmp_path / "signature-date.docx"
    document = Document()
    for text in text_lines:
        document.add_paragraph(text)
    document.save(source)

    plan = recognize_docx(source, processing_mode="structural", recognition_mode="authoritative")
    result = bind_preview(plan, _multi_paragraph_snapshot(text_lines))
    signature_items = [
        item for item in result["items"] if item["type_id"] in {"sign_org", "sign_date"}
    ]
    assert [item["type_id"] for item in signature_items] == ["sign_org", "sign_date"]
    assert all(item["preview_eligible"] for item in signature_items)
    assert all(item["host_raw_end_utf16"] > item["host_raw_start_utf16"] for item in signature_items)
    assert signature_items[1]["format_role"] == "sign_date"
    assert signature_items[0]["host_paragraph_index"] == len(text_lines) - (1 if same_physical_paragraph else 2)
    assert signature_items[1]["host_paragraph_index"] == len(text_lines) - 1


def test_preview_signature_date_context_clarifies_generic_date_without_reclassifying(
    tmp_path, monkeypatch
):
    from dataclasses import replace

    from docxtool.sdk import bind_recognition_plan

    agency = "北京市人民政府办公室"
    date = "2026年1月1日"
    texts = ["关于机关日常管理工作的通知", "各部门：", "请遵照执行。", agency, date]
    source = tmp_path / "tail-date.docx"
    document = Document()
    for text in texts:
        document.add_paragraph(text)
    document.save(source)

    original_plan = recognize_docx(
        source, processing_mode="structural", recognition_mode="authoritative"
    )
    assert [block.type_id for block in original_plan.blocks[-2:]] == ["sign_org", "sign_date"]
    snapshot = _multi_paragraph_snapshot(texts)
    validated_binding = bind_recognition_plan(original_plan, snapshot)
    # Simulate a compatible plan whose final date has the generic date_line
    # label, while keeping the independent SDK-verified binding unchanged.
    generic_plan = replace(
        original_plan,
        blocks=tuple(
            replace(block, type_id="date_line", format_role="date_line")
            if block.type_id == "sign_date" else block
            for block in original_plan.blocks
        ),
    )
    monkeypatch.setattr(
        recognition_module, "bind_recognition_plan", lambda _plan, _snap: validated_binding
    )
    result = bind_preview(generic_plan, snapshot)
    assert result["items"][-1]["type_id"] == "date_line"
    assert result["items"][-1]["format_role"] == "sign_date"
    assert result["items"][-1]["preview_eligible"] is True

    # Without a preceding signature agency, a normal document date retains
    # its generic label; this rule is presentation-only.
    first_date_plan = recognize_docx(
        source, processing_mode="structural", recognition_mode="authoritative"
    )
    generic_first = replace(
        first_date_plan, blocks=(
            replace(first_date_plan.blocks[0], type_id="date_line", format_role="date_line"),
            *first_date_plan.blocks[1:],
        ),
    )
    first_result = bind_preview(generic_first, snapshot)
    assert first_result["items"][0]["format_role"] == "date_line"


@pytest.mark.parametrize(
    "date",
    [
        "2026年1月1日",
        "二〇二六年一月一日",
        "2026年×月×日",
        "（2026年1月1日）",
        "2026-01-01",
        "2026/01/01",
    ],
)
@pytest.mark.parametrize("concatenated", [False, True], ids=["separate", "same-line"])
def test_short_body_signature_date_variants_remain_wps_comment_bindable(
    tmp_path, date, concatenated
):
    from hashlib import sha256

    agency = "北京市人民政府办公室"
    texts = ["关于机关管理工作的通知", "各部门：", "请遵照执行。"]
    if concatenated:
        texts.append(agency + date)
    else:
        texts.extend((agency, date))
    source = tmp_path / "tail-date-variants.docx"
    doc = Document()
    for value in texts:
        doc.add_paragraph(value)
    doc.save(source)
    original_sha = sha256(source.read_bytes()).hexdigest()
    plan = recognize_docx(
        source, processing_mode="structural", recognition_mode="authoritative",
        include_text=True,
    )
    bound = bind_preview(plan, _multi_paragraph_snapshot(texts))
    assert [b.type_id for b in plan.blocks[-2:]] == ["sign_org", "sign_date"]
    items = bound["items"][-2:]
    assert all(item["preview_eligible"] for item in items)
    assert all(item["binding_status"] in {"confirmed", "review"} for item in items)
    assert [item["format_role"] for item in items] == ["sign_org", "sign_date"]
    if concatenated:
        assert items[0]["host_paragraph_index"] == items[1]["host_paragraph_index"]
        assert items[0]["host_raw_start_utf16"] == 0
        assert items[0]["host_raw_end_utf16"] == len(agency)
        assert items[1]["host_raw_start_utf16"] == len(agency)
        assert items[1]["host_raw_end_utf16"] == len(agency + date)
        assert [block.recognized_text for block in plan.blocks[-2:]] == [agency, date]
    assert sha256(source.read_bytes()).hexdigest() == original_sha


@pytest.mark.parametrize(
    "paragraphs,expected_tail",
    [
        (
            ["关于机关管理工作的通知", "各部门：", "请遵照执行。",
             "北京市人民政府办公室2026年1月1日", "后续仍有正文安排。"],
            ["body", "body"],
        ),
        (
            ["北京市人民政府办公室2026年1月1日"],
            ["date_line"],
        ),
        (
            ["关于机关管理工作的通知", "各部门：", "请遵照执行。",
             "北京市人民政府办公室", "备注：详情见附件", "2026年1月1日"],
            ["body", "note", "body"],
        ),
        (
            ["关于机关管理工作的通知", "各部门：", "请遵照执行。",
             "备注：详情已列明。", "北京市人民政府办公室2026年1月1日"],
            ["body", "body"],
        ),
    ],
    ids=["not-terminal", "front-without-body", "intervening-remark",
         "remarks-before-concatenated-tail"],
)
def test_unsafe_signature_pairing_remains_unmodified(
    tmp_path, paragraphs, expected_tail
):
    source = tmp_path / "ambiguous-signature.docx"
    doc = Document()
    for value in paragraphs:
        doc.add_paragraph(value)
    doc.save(source)
    plan = recognize_docx(
        source, processing_mode="structural", recognition_mode="authoritative",
    )
    observed = [b.type_id for b in plan.blocks]
    assert observed[-len(expected_tail):] == expected_tail
    assert not (
        "sign_org" in observed[-len(expected_tail):]
        and "sign_date" in observed[-len(expected_tail):]
    )


@pytest.mark.parametrize("alignment,kind,char_grid", [
    ("文字对齐字符网络", "linesAndChars", True), ("只指定行网格", "lines", False),
    ("只指定字符网格", "snapToChars", True), ("无网格", "default", False),
])
def test_wps_one_click_uses_profile_grid_and_preserves_normal_style(tmp_path, alignment, kind, char_grid):
    source = tmp_path / "stale-grid-source.docx"
    target = tmp_path / "stale-grid-output.docx"
    document = Document()
    document.styles["Normal"].font.size = Pt(11)
    document.add_paragraph("普通正文内容")
    sect_pr = document.sections[0]._sectPr
    for old in sect_pr.findall(qn("w:docGrid")):
        sect_pr.remove(old)
    source_grid = OxmlElement("w:docGrid")
    source_grid.set(qn("w:type"), "linesAndChars")
    source_grid.set(qn("w:charSpace"), "-842")
    source_grid.set(qn("w:linePitch"), "560")
    sect_pr.append(source_grid)
    document.save(source)

    stale_config = deepcopy(load_active_format_profile()["format_config"])
    stale_config["page"].update(chars_per_line=30, lines_per_page=24, grid_alignment=alignment, line_spacing_pt=26)
    format_module.format_current_document(
        str(source),
        str(target),
        recognition_relay=_test_relay,
        operation_id="operation-page-grid",
        log_dir=tmp_path / "logs",
        format_config=stale_config,
        request_id="request-page-grid",
    )

    output_document = Document(target)
    output_grid = output_document.sections[0]._sectPr.find(qn("w:docGrid"))
    normal_run_properties = output_document.styles["Normal"].element.find(qn("w:rPr"))
    assert output_grid.get(qn("w:type")) == kind
    assert output_grid.get(qn("w:charsPerLine")) == ("30" if char_grid else None)
    assert output_grid.get(qn("w:linesPerPage")) == (None if kind == "default" else "24")
    assert output_grid.get(qn("w:charSpace")) == ("-5155" if char_grid else None)
    assert output_grid.get(qn("w:linePitch")) == (None if kind == "default" else "520")
    assert normal_run_properties.find(qn("w:sz")).get(qn("w:val")) == "32"
    assert normal_run_properties.find(qn("w:szCs")).get(qn("w:val")) == "32"

    body = next(
        paragraph
        for paragraph in output_document.paragraphs
        if paragraph.style.style_id == "Normal"
    )
    assert body._p.get_or_add_pPr().find(qn("w:snapToGrid")).get(qn("w:val")) == "1"
    for run in body.runs:
        if not run.text:
            continue
        run_properties = run._element.rPr
        assert run_properties is None or run_properties.find(qn("w:sz")) is None
        assert body.style.font.size == Pt(16)
        run_spacing = run_properties.find(qn("w:spacing")) if run_properties is not None else None
        assert run_spacing is None or int(run_spacing.get(qn("w:val"), "0")) <= 0


def test_preview_binding_marks_canonical_review_range_as_preview_eligible(
    tmp_path, monkeypatch
):
    source = tmp_path / "source.docx"
    document = Document()
    document.add_paragraph("正文\u00a0内容")
    document.save(source)

    plan = recognize_docx(source, recognition_mode="authoritative")
    events = []
    monkeypatch.setattr(
        recognition_module,
        "log_event",
        lambda _level, _component, event, _message, fields=None: events.append(
            (event, fields)
        ),
    )
    result = bind_preview(plan, _snapshot("正文 内容"))

    assert result["binding_review_count"] >= 1
    eligible = [item for item in result["items"] if item["preview_eligible"]]
    assert eligible
    assert result["confirmed_count"] == 0
    assert result["preview_eligible_count"] == len(eligible)
    assert all(item["binding_status"] == "review" for item in eligible)
    assert all(item["recommended_action"] == "preview_only" for item in eligible)
    warning_events = [
        fields for event, fields in events if event == "binding.item.warning"
    ]
    assert warning_events
    assert all(fields["warning_code"] == "RAW_TEXT_NORMALIZED" for fields in warning_events)
    assert all(fields["physical_paragraph_index"] == 0 for fields in warning_events)
    assert all(fields["physical_occurrence_index"] == 0 for fields in warning_events)
    assert all(fields["physical_text_length_utf16"] == 5 for fields in warning_events)
    assert all(fields["segment_index"] == 0 for fields in warning_events)
    assert all(fields["segment_count"] == 1 for fields in warning_events)
    assert all(fields["locator_verified"] is True for fields in warning_events)
    assert all(fields["locator_status"] == "confirmed" for fields in warning_events)

def test_preview_binding_keeps_ambiguous_range_unresolved_and_ineligible(tmp_path):
    source = tmp_path / "source.docx"
    document = Document()
    document.add_paragraph("重复内容")
    document.save(source)

    plan = recognize_docx(source, recognition_mode="authoritative")
    snapshot = _snapshot("重复内容")
    duplicate = dict(snapshot["paragraphs"][0])
    duplicate.update(
        host_paragraph_id="main:000001",
        host_paragraph_index=1,
        story_paragraph_index=1,
    )
    snapshot["paragraphs"].append(duplicate)
    result = bind_preview(plan, snapshot)

    assert result["unresolved_count"] >= 1
    assert result["preview_eligible_count"] == 0
    assert not any(item["preview_eligible"] for item in result["items"])


def test_preview_binding_labels_inline_heading_body_without_splitting_physical_paragraph(tmp_path):
    source = tmp_path / "inline-heading-body.docx"
    document = Document()
    title = document.add_paragraph("人民检察院工作报告")
    title.alignment = 1
    title.runs[0].bold = True
    document.add_paragraph("（一）工作开展情况。这里是同一物理段落中的正文说明。")
    document.save(source)

    plan = recognize_docx(source, recognition_mode="authoritative")
    result = bind_preview(plan, _snapshot("（一）工作开展情况。这里是同一物理段落中的正文说明。"))

    heading = next(item for item in result["items"] if item["type_id"] == "heading2")
    assert heading["inline_body"] is True
    assert heading["segment_count"] == 1

def test_preview_binding_sdk_failure_logs_exact_boundary(tmp_path, monkeypatch):
    source = tmp_path / "source.docx"
    document = Document()
    document.add_paragraph("脱敏正文")
    document.save(source)
    plan = recognize_docx(source)
    events = []
    monkeypatch.setattr(
        recognition_module,
        "log_event",
        lambda _level, _component, event, _message, fields=None: events.append(
            (event, fields)
        ),
    )
    monkeypatch.setattr(
        recognition_module,
        "bind_recognition_plan",
        lambda _plan, _snapshot: (_ for _ in ()).throw(
            recognition_module.DocxToolSdkError(
                "binder failed",
                code="INVALID_RECOGNITION_PLAN",
                details={"path": "$.blocks[1].block_id", "reason": "duplicate_id"},
            )
        ),
    )

    with pytest.raises(RuntimeError, match="WPS_BINDING_SDK_FAILED"):
        recognition_module.bind_preview(plan, {}, request_id="request-binding-fail")

    assert [event for event, _fields in events] == [
        "binding.start",
        "binding.sdk.failed",
    ]
    assert events[-1][1]["request_id"] == "request-binding-fail"
    assert events[-1][1]["error_code"] == "WPS_BINDING_SDK_FAILED"
    assert events[-1][1]["sdk_error_code"] == "INVALID_RECOGNITION_PLAN"
    assert events[-1][1]["sdk_error_path"] == "$.blocks[1].block_id"
    assert events[-1][1]["sdk_error_reason"] == "duplicate_id"

@pytest.mark.parametrize(
    ("case", "expected_event", "expected_code"),
    [
        ("config", "config.load.failed", "WPS_FORMAT_CONFIG_FAILED"),
        ("import", "import.failed", "WPS_FORMAT_IMPORT_FAILED"),
        ("export", "engine.export.failed", "WPS_FORMAT_EXPORT_FAILED"),
        ("integrity", "integrity.validate.failed", "WPS_FORMAT_INTEGRITY_FAILED"),
    ],
)
def test_format_pipeline_failure_logs_exact_stage(
    tmp_path, monkeypatch, case, expected_event, expected_code
):
    source = tmp_path / "source.docx"
    target = tmp_path / "output.docx"
    source.write_bytes(b"source")
    events = []

    recognition = OfficialRecognitionResult(
        document=SimpleNamespace(
            doc_mode="NORMAL",
            paragraphs=[SimpleNamespace(type_id="body", meta={})],
            processing_strategy="structural",
            strict_preservation=True,
        ),
        settings=PageSettings(),
        features={
            "processing": {"strategy": "structural"},
            "numbering": {"enabled": False},
            "punctuation": {"enabled": False},
        },
        rules=(),
    )

    def recognize_success(*_args, **_kwargs):
        return recognition

    def format_success(_recognition, output_path, **_kwargs):
        Path(output_path).write_bytes(b"output")
        return SimpleNamespace(export_stats={})

    monkeypatch.setattr(format_module, "recognize_official_document", recognize_success)
    monkeypatch.setattr(
        format_module,
        "format_recognized_official_document",
        format_success,
    )
    monkeypatch.setattr(
        format_module,
        "log_event",
        lambda _level, _component, event, _message, fields=None: events.append(
            (event, fields)
        ),
    )

    def fail_at(stage):
        def fail(*_args, **_kwargs):
            raise format_module.OfficialDocumentStageError(stage)

        return fail

    if case == "config":
        monkeypatch.setattr(
            format_module,
            "recognize_official_document",
            fail_at("config_load"),
        )
    elif case == "import":
        monkeypatch.setattr(
            format_module,
            "recognize_official_document",
            fail_at("recognition"),
        )
    elif case == "export":
        monkeypatch.setattr(
            format_module,
            "format_recognized_official_document",
            fail_at("engine_export"),
        )
    elif case == "integrity":
        monkeypatch.setattr(
            format_module,
            "format_recognized_official_document",
            fail_at("integrity_validation"),
        )

    with pytest.raises(RuntimeError, match=expected_code):
        format_module.format_current_document(
            str(source),
            str(target),
        recognition_relay=_test_relay,
            operation_id="operation-test",
            log_dir=tmp_path / "logs",
            request_id="request-format-fail",
        )

    failure = next(fields for event, fields in events if event == expected_event)
    assert failure["request_id"] == "request-format-fail"
    assert failure["error_code"] == expected_code

def test_wps_one_click_passes_native_builtin_style_profile_to_engine(tmp_path, monkeypatch):
    source = tmp_path / "source.docx"
    target = tmp_path / "output.docx"
    source.write_bytes(b"source")
    captured = {}
    recognition = OfficialRecognitionResult(
        document=SimpleNamespace(
            doc_mode="NORMAL",
            paragraphs=[SimpleNamespace(type_id="body", meta={})],
            processing_strategy="structural",
            strict_preservation=True,
        ),
        settings=PageSettings(),
        features={"processing": {"strategy": "structural"}},
        rules=(),
    )

    monkeypatch.setattr(
        format_module,
        "recognize_official_document",
        lambda *_args, **_kwargs: recognition,
    )

    returned_document = deepcopy(recognition.document)

    def fake_format(_recognition, output_path, **kwargs):
        captured["document"] = _recognition.document
        captured.update(kwargs)
        target.write_bytes(b"output")
        return SimpleNamespace(export_stats={})

    monkeypatch.setattr(format_module, "format_recognized_official_document", fake_format)

    format_module.format_current_document(
        str(source),
        str(target),
        recognition_relay=lambda _document, _kind: returned_document,
        operation_id="operation-style-profile",
        log_dir=tmp_path / "logs",
        request_id="request-style-profile",
    )

    assert captured["style_profile"] == "wps_builtin"
    assert captured["document"] is returned_document

def test_wps_one_click_format_rebuilds_heading_numbering_by_default(tmp_path):
    source = tmp_path / "source.docx"
    target = tmp_path / "output.docx"
    document = Document()
    for text in (
        "测试材料",
        "一、第一部分",
        "（六）第二层",
        "5.第三层",
        "（6）第四层",
        "正文内容正文内容正文内容。",
    ):
        document.add_paragraph(text)
    document.save(source)

    format_module.format_current_document(
        str(source),
        str(target),
        recognition_relay=_test_relay,
        operation_id="operation-numbering",
        log_dir=tmp_path / "logs",
        request_id="request-numbering",
    )

    headings = [
        paragraph.text
        for paragraph in Document(target).paragraphs
        if paragraph.style.style_id
        in {"Heading1", "Heading2", "Heading3", "Heading4"}
    ]
    assert headings == [
        "一、第一部分",
        "（一）第二层",
        "1.第三层",
        "（1）第四层",
    ]
    heading3 = next(
        paragraph
        for paragraph in Document(target).paragraphs
        if paragraph.style.style_id == "Heading3"
    )
    assert heading3.text == "1.第三层"
    assert heading3.style.font.bold is True
    # Numbering emphasis may still use intentional run-level styling.

def test_wps_one_click_migrates_old_docxtool_paragraphs_to_black_native_styles(tmp_path):
    from docx.enum.style import WD_STYLE_TYPE
    from docx.oxml import OxmlElement

    source = tmp_path / "old-docxtool.docx"
    target = tmp_path / "native-output.docx"
    document = Document()
    document.add_paragraph("测试材料")
    rows = [
        ("heading1", "一、第一部分", "DCT-Heading1", "Heading1"),
        ("heading2", "（一）第二层", "DCT-Heading2", "Heading2"),
        ("heading3", "1.第三层", "DCT-Heading3", "Heading3"),
        ("heading4", "（1）第四层", "DCT-Heading4", "Heading4"),
        ("body", "这是测试正文，旧文档重新排版后应当使用内置正文样式并保留完整文字。", "DCT-Body", "Normal"),
    ]
    for _kind, text, legacy_id, _native_id in rows:
        style = document.styles.add_style("Docxtool " + legacy_id, WD_STYLE_TYPE.PARAGRAPH)
        style.element.set(qn("w:styleId"), legacy_id)
        color = OxmlElement("w:color")
        color.set(qn("w:val"), "4472C4")
        color.set(qn("w:themeColor"), "accent1")
        style.element.get_or_add_rPr().append(color)
        paragraph = document.add_paragraph(text, style=style)
        paragraph.runs[0]._r.get_or_add_rPr().append(deepcopy(color))
    document.save(source)
    source_bytes = source.read_bytes()

    format_module.format_current_document(
        str(source), str(target),
        recognition_relay=_test_relay, operation_id="legacy-native-black",
        log_dir=tmp_path / "logs", request_id="request-legacy-native-black",
    )

    output = Document(target)
    paragraphs = {paragraph.text: paragraph for paragraph in output.paragraphs}
    for _kind, text, _legacy_id, native_id in rows:
        paragraph = paragraphs[text]
        assert paragraph.style.style_id == native_id
        assert not paragraph.style.name.lower().startswith("docxtool")
        assert paragraph.style.element.find(qn("w:rPr")).find(qn("w:color")).attrib == {qn("w:val"): "000000"}
        for run in paragraph.runs:
            properties = run._r.rPr
            if properties is not None:
                assert properties.find(qn("w:color")) is None
                assert properties.find(qn("w:rStyle")) is None
    assert source.read_bytes() == source_bytes


def test_wps_saved_custom_font_size_and_bold_reach_final_docx(tmp_path):
    """Saved WPS profile typography must survive SQLite -> Official -> OOXML."""
    from apps.wps.control.native_format_plan import _style_map, _style_record
    from apps.wps.format_profile_store import FormatProfileStore

    source = tmp_path / "custom-source.docx"
    target = tmp_path / "custom-output.docx"
    document = Document()
    document.add_paragraph("关于测试的通知")
    document.add_paragraph("一、工作安排")
    document.add_paragraph("这里是用于测试自定义格式的正文。")
    document.save(source)

    config = deepcopy(load_active_format_profile()["format_config"])
    config["styles"][1].update(font="楷体_GB2312", size="小二", bold=True)
    config["styles"][5].update(font="宋体", size="小四", bold=True)
    store = FormatProfileStore(tmp_path / "format_profiles.db")
    store.create("wps_tester", "自定义字体字号", config)
    saved = FormatProfileStore(store.database_path).active_profile("wps_tester")
    assert saved is not None

    format_module.format_current_document(
        str(source),
        str(target),
        recognition_relay=_test_relay,
        operation_id="operation-custom-typography",
        log_dir=tmp_path / "logs",
        request_id="request-custom-typography",
        format_config=saved["format_config"],
    )
    rendered = Document(target)
    target_styles, source_styles = _style_map(rendered), _style_map(document)
    for style_id, size_pt, bold, east_asia in (
        ("Heading1", 18, True, "楷体_GB2312"),
        ("Normal", 12, True, "宋体"),
    ):
        paragraph = next(
            item for item in rendered.paragraphs if item.style.style_id == style_id
        )
        # A style stores a toggle relative to its base, while WPS consumes
        # the absolute weight. Heading1 inherits the configured bold Normal.
        style = _style_record(style_id, target_styles, source_styles)
        assert style["based_on"] == ("Normal" if style_id == "Heading1" else None)
        assert paragraph.style.font.bold is (style_id == "Normal")
        assert style["font"]["Bold"] is bold and style["font"]["BoldBi"] is bold
        assert paragraph.runs
        for run in paragraph.runs:
            if not run.text.strip():
                continue
            assert paragraph.style.font.size == Pt(size_pt)
            assert paragraph.style._element.rPr.rFonts.get(qn("w:eastAsia")) == east_asia
            # Ordinary body text inherits Normal. Generated heading numbering
            # may intentionally carry inline emphasis and font overrides.
            if style_id == "Normal":
                assert run.font.size is None
                assert run.font.bold is None


def test_wps_page_scope_recognizes_only_selected_source_paragraphs(tmp_path):
    source = tmp_path / "scoped-source.docx"
    target = tmp_path / "scoped-output.docx"
    document = Document()
    document.sections[0].top_margin = 720000
    first = document.add_paragraph("范围外首段")
    first.style = document.styles["Caption"]
    document.add_paragraph("一、范围内标题")
    table = document.add_table(rows=1, cols=1)
    table.cell(0, 0).text = "范围外表格"
    last = document.add_paragraph("范围外末段")
    last.style = document.styles["Quote"]
    document.save(source)
    source_top_margin = Document(source).sections[0].top_margin

    result = format_module.format_current_document(
        str(source),
        str(target),
        recognition_relay=_test_relay,
        operation_id="operation-page-scope",
        log_dir=tmp_path / "logs",
        request_id="request-page-scope",
        host_snapshot=_multi_paragraph_snapshot(
            ["范围外首段", "一、范围内标题", "范围外表格\r\x07", "范围外末段"]
        ),
        selected_host_paragraph_indexes=[1],
    )

    output = Document(target)
    assert result.paragraph_count == 1
    assert result.heading_count == 1
    assert [paragraph.text for paragraph in output.paragraphs] == [
        "范围外首段",
        "一、范围内标题",
        "范围外末段",
    ]
    assert output.paragraphs[0].style.name == "Caption"
    assert output.paragraphs[1].style.style_id == "Heading1"
    assert output.paragraphs[2].style.name == "Quote"
    assert output.tables[0].cell(0, 0).text == "范围外表格"
    assert output.sections[0].top_margin == source_top_margin

def test_wps_page_scope_rejects_unbound_nonempty_host_paragraph(tmp_path):
    source = tmp_path / "scope-bind-source.docx"
    target = tmp_path / "scope-bind-output.docx"
    document = Document()
    document.add_paragraph("源文档正文")
    document.save(source)

    with pytest.raises(ValueError, match="WPS_FORMAT_SCOPE_BIND_FAILED"):
        format_module.format_current_document(
            str(source),
            str(target),
        recognition_relay=_test_relay,
            operation_id="operation-page-bind-failed",
            log_dir=tmp_path / "logs",
            request_id="request-page-bind-failed",
            host_snapshot=_multi_paragraph_snapshot(["宿主新增正文"]),
            selected_host_paragraph_indexes=[0],
        )

    assert not target.exists()

def test_wps_one_click_rebuilds_native_heading_numbering_from_server_config(tmp_path):
    source = tmp_path / "native-source.docx"
    target = tmp_path / "native-output.docx"
    document = Document()
    document.add_paragraph("测试材料", style="Title")
    document.add_paragraph("正文内容已经开始，并完整说明有关工作情况。")
    _add_native_heading2_numbering(document, "自动编号二级标题")
    document.add_paragraph("后续正文对该标题展开具体说明。")
    document.save(source)

    server_config = load_active_format_profile()["format_config"]
    server_config["numbering"]["enabled"] = False
    assert server_config["numbering"]["enabled"] is False
    format_module.format_current_document(
        str(source),
        str(target),
        recognition_relay=_test_relay,
        operation_id="operation-native-numbering",
        log_dir=tmp_path / "logs",
        format_config=server_config,
        request_id="request-native-numbering",
    )

    output = Document(target)
    heading = next(
        paragraph
        for paragraph in output.paragraphs
        if paragraph.style.style_id == "Heading2"
    )
    assert heading.text == "（一）自动编号二级标题"
    assert heading._p.get_or_add_pPr().find(qn("w:numPr")) is None
    assert heading.runs[0].text == "（一）"
    assert heading.runs[0].bold is True

@pytest.mark.parametrize("enabled", [True, False])
def test_wps_one_click_format_uses_safe_punctuation_by_default(tmp_path, monkeypatch, enabled):
    source = tmp_path / "source.docx"
    target = tmp_path / "output.docx"
    captured = {}
    recognize = format_module.recognize_official_document

    def capture_recognition(*args, **kwargs):
        recognized = recognize(*args, **kwargs)
        captured["features"] = recognized.features
        return recognized

    monkeypatch.setattr(
        format_module,
        "recognize_official_document",
        capture_recognition,
    )
    document = Document()
    document.add_paragraph("测试材料")
    document.add_paragraph(
        "请访问 https://example.com/a,b?x=1.2, 并说明:可以吗?"
    )
    document.save(source)

    config = None
    if not enabled:
        config = load_active_format_profile()["format_config"]
        config["punctuation"]["enabled"] = False
        config["numbering"]["enabled"] = False
    format_module.format_current_document(
        str(source),
        str(target),
        format_config=config,
        recognition_relay=_test_relay,
        operation_id="operation-punctuation",
        log_dir=tmp_path / "logs",
        request_id="request-punctuation",
    )

    body_texts = [
        paragraph.text
        for paragraph in Document(target).paragraphs
        if paragraph.style.style_id == "Normal"
    ]
    assert captured["features"]["punctuation"]["enabled"] is enabled
    assert captured["features"]["punctuation"]["mode"] == "safe"
    assert captured["features"]["numbering"]["enabled"] is enabled
    expected = "并说明：可以吗？" if enabled else "并说明:可以吗?"
    assert "请访问 https://example.com/a,b?x=1.2, " + expected in body_texts

def test_document_log_name_does_not_expose_source_filename(tmp_path):
    source = tmp_path / "private-name.docx"
    source.write_bytes(b"x")
    log_dir = tmp_path / "logs"
    with document_log_context(source, log_dir, "1234567890abcdef") as log_path:
        assert "private-name" not in Path(log_path).name
        assert "document" in Path(log_path).name

def test_file_identity_does_not_expose_path(tmp_path):
    source = tmp_path / "private-name.docx"
    value = file_identity(source)
    assert len(value) == 12
    assert "private-name" not in value

def test_wps_log_rejects_document_name_and_document_path():
    fields = sanitize_wps_log_fields(
        {
            "document_name": "sample.docx",
            "source_path": r"C:\\fixtures\\sample.docx",
        }
    )
    assert fields == {}

def test_wps_log_accepts_style_profile_diagnostic():
    assert sanitize_wps_log_fields({"style_profile": "wps_docxtool"}) == {
        "style_profile": "wps_docxtool"
    }


def test_wps_log_accepts_paper_body_binding_diagnostics():
    assert sanitize_wps_log_fields(
        {
            "node_count": 130,
            "bound_count": 126,
            "body_node_count": 110,
            "body_bound_count": 108,
            "body_unresolved_count": 2,
            "skipped_blank_count": 4,
            "raw_text": "正文不应进入日志",
        }
    ) == {
        "node_count": 130,
        "bound_count": 126,
        "body_node_count": 110,
        "body_bound_count": 108,
        "body_unresolved_count": 2,
        "skipped_blank_count": 4,
    }


def test_wps_log_accepts_taskpane_scroll_diagnostics():
    fields = sanitize_wps_log_fields(
        {
            "stage": "load_settled",
            "root_scroll_top": 80,
            "body_scroll_top": 80,
            "content_scroll_top": 80,
            "inner_width": 390,
            "inner_height": 720,
            "header_top": -64,
            "header_height": 64,
            "header_clipped_top": True,
            "document_has_focus": True,
            "active_element_tag": "BODY",
            "top_element_id": "taskpane_header",
            "scheduled_delay_ms": 100,
            "timer_drift_ms": 4,
            "state_wait_in_flight": True,
        }
    )
    assert fields == {
        "stage": "load_settled",
        "root_scroll_top": 80,
        "body_scroll_top": 80,
        "content_scroll_top": 80,
        "inner_width": 390,
        "inner_height": 720,
        "header_top": -64,
        "header_height": 64,
        "header_clipped_top": True,
        "document_has_focus": True,
        "active_element_tag": "BODY",
        "top_element_id": "taskpane_header",
        "scheduled_delay_ms": 100,
        "timer_drift_ms": 4,
        "state_wait_in_flight": True,
    }

def test_wps_log_accepts_taskpane_host_properties():
    fields = sanitize_wps_log_fields(
        {
            "page_version": "7",
            "pane_branch": "created",
            "pane_dock_position": 2,
            "pane_expected_dock_position": 2,
            "pane_found": True,
            "pane_id": "1",
            "pane_visible": True,
            "pane_width": 390,
        }
    )
    assert fields == {
        "page_version": "7",
        "pane_branch": "created",
        "pane_dock_position": 2,
        "pane_expected_dock_position": 2,
        "pane_found": True,
        "pane_id": "1",
        "pane_visible": True,
        "pane_width": 390,
    }

def test_wps_log_accepts_taskpane_transition_diagnostics():
    fields = sanitize_wps_log_fields(
        {
            "checkpoint": "after_target_activated",
            "observed_delay_ms": 500,
            "active_document_present": True,
            "active_window_present": True,
            "document_matches_expected": True,
            "pane_width_before": 640,
            "pane_width_requested": 390,
            "pane_width_after": 325,
            "pane_width_effective": False,
            "window_screen_x": 80,
            "window_screen_y": 120,
            "screen_width": 1920,
            "screen_avail_height": 1040,
            "physical_header_height": 104,
            "window_top_is_self": True,
            "frame_element_present": False,
            "header_transform": "none",
            "source_path": r"C:\\fixtures\\sample.docx",
        }
    )
    assert fields == {
        "checkpoint": "after_target_activated",
        "observed_delay_ms": 500,
        "active_document_present": True,
        "active_window_present": True,
        "document_matches_expected": True,
        "pane_width_before": 640,
        "pane_width_requested": 390,
        "pane_width_after": 325,
        "pane_width_effective": False,
        "window_screen_x": 80,
        "window_screen_y": 120,
        "screen_width": 1920,
        "screen_avail_height": 1040,
        "physical_header_height": 104,
        "window_top_is_self": True,
        "frame_element_present": False,
        "header_transform": "none",
    }

def test_wps_log_accepts_bridge_diagnostics():
    fields = sanitize_wps_log_fields(
        {
            "bridge_ready": True,
            "command_sequence": 3,
            "generation_changed": False,
            "host_generation": 2,
            "replaced": True,
            "state_revision": 9,
            "wait_timed_out": False,
        }
    )
    assert fields == {
        "bridge_ready": True,
        "command_sequence": 3,
        "generation_changed": False,
        "host_generation": 2,
        "replaced": True,
        "state_revision": 9,
        "wait_timed_out": False,
    }
