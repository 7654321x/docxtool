"""Real HTTP + Engine tests; WPS Writer acceptance is deliberately separate."""
from __future__ import annotations

import http.client
import json
import threading
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace

import pytest
from docx import Document
from docx.oxml.ns import qn

from apps.wps.control import native_letterhead, server
from apps.wps.format_profile_store import FormatProfileStore
from docxtool.wps_server.format_config import load_active_format_profile
from apps.wps.control.add_letterhead import normalize_letterhead_request, render_letterhead, _page_settings
from docxtool.document.analysis.letterhead import detect_letterhead
from tests.wps.test_flat_opc import flat_opc_fixture


BASE = "/v1/letterhead/native/"
PAYLOAD = {"mark_text": "示例机关文件", "document_number": "测发〔2026〕1号", "signer": "张三",
           "separator_style": "star", "replace_existing": False}
IDENTITY = "a" * 64
REQUEST = "ribbon-native-letterhead"
OWNER = "machine:letterhead-test"


@pytest.fixture
def profiles(tmp_path):
    return FormatProfileStore(tmp_path / "profiles.db")


@pytest.fixture
def control(tmp_path, profiles):
    listener = server.create_server(tmp_path, "test-token", 0, format_profile_store=profiles,
                                    machine_runtime=SimpleNamespace(profile_owner=lambda: OWNER))
    worker = threading.Thread(target=listener.serve_forever, daemon=True)
    worker.start()
    auth = {"host_context_id": "writer-test"}

    def post(path, *, expected="", **fields):
        client = http.client.HTTPConnection("127.0.0.1", listener.server_address[1], timeout=5)
        try:
            client.request("POST", path if path.startswith("/") else BASE + path,
                           body=json.dumps({**auth, **fields}), headers={
                               "Authorization": "Bearer test-token", "Content-Type": "application/json",
                               "X-DocxTool-Request-Id": REQUEST,
                           })
            response = client.getresponse()
            result = json.loads(response.read())
            if expected:
                assert response.status == 400 and result["error_code"] == expected, result
                return None
            assert response.status == 200, result
            return result["data"]
        finally:
            client.close()

    try:
        auth["host_generation"] = post("/v1/bridge/host/register")["host_generation"]
        post("/v1/bridge/state", state={"host_ready": True, "status": "READY"})
        yield post
    finally:
        listener.shutdown()
        listener.server_close()
        worker.join(timeout=3)


def _inspect(post, doc, expected=""):
    xml, _ = flat_opc_fixture(doc)
    ref = {"document_identity": IDENTITY, "document_revision": sha256(xml).hexdigest()}
    upload = post("snapshot-start", **ref)
    post("snapshot-chunk", **upload, index=0, text=xml.decode())
    return ref, post("inspect", **upload, chunk_count=1, expected=expected)


def _deliver(post, payload, **extra):
    # The dialog submits through HostBridge; prepare must use that exact form.
    post("/v1/bridge/command", request_id=REQUEST, command="add_letterhead", source="ribbon", pane_instance_id="",
         document_path_hash=IDENTITY, letterhead=payload, **extra)
    delivered = post("/v1/bridge/host/wait", timeout_seconds=0)
    assert delivered["command"]["request_id"] == REQUEST
    return delivered["command"]


def _doc(with_header=False):
    document = Document()
    document.add_paragraph("未保存的原文不可带入临时片段")
    document.add_table(1, 2)
    document.sections[0].header.paragraphs[0].text = "用户已有页眉"
    if with_header:
        render_letterhead(document, normalize_letterhead_request(PAYLOAD), detect_letterhead(document),
                          _page_settings(document))
    return document


@pytest.mark.parametrize("style", ["star", "straight"])
def test_http_fragment_is_bounded_and_tied_to_live_document(control, style):
    ref, inspection = _inspect(control, _doc())
    assert not inspection["exists"]
    control("prepare", **ref, expected="WPS_REQUEST_COMMAND_INVALID")
    _deliver(control, dict(PAYLOAD, separator_style=style))
    control("prepare", **dict(ref, document_revision="b" * 64), expected="WPS_LETTERHEAD_DOCUMENT_CHANGED")
    control("prepare", **dict(ref, document_identity="b" * 64), expected="WPS_LETTERHEAD_DOCUMENT_CHANGED")
    plan = control("prepare", **ref)
    path = Path(plan["fragment_path"])
    doc = Document(path)
    assert plan["previous"] == [] and len(plan["paragraphs"]) == 8
    assert plan["mark_size_pt"] == 42 and plan["mark_index"] == 3
    assert plan["separator_color"] == 255
    assert plan["paragraphs"][-1]["star"] is (style == "star")
    assert plan["paragraphs"][6]["text"] == "测发〔2026〕1号\t签发人：张三"
    assert len(doc.sections) == len(doc.tables) == 0
    assert len(doc.paragraphs) == 9 and doc.paragraphs[-1].text == ""
    assert doc.paragraphs[0]._p.find(qn("w:bookmarkStart")).get(qn("w:name")) == plan["bookmark"]
    assert doc.paragraphs[-1]._p.find(qn("w:bookmarkEnd")) is not None
    assert "未保存的原文" not in doc._element.xml
    assert not any("header" in str(p.partname) for p in doc.part.package.parts)
    control("prepare", **ref, expected="WPS_LETTERHEAD_DOCUMENT_CHANGED")
    if style == "star":
        control("release")
    else:
        control("/v1/bridge/host/register", host_context_id="replacement")
        control("release", expected="WPS_HOST_CONTEXT_MISMATCH")
    assert not path.parent.exists()


@pytest.mark.parametrize("custom", [False, True], ids=["system-override", "local-profile"])
def test_http_fragment_uses_frozen_profile_and_explicit_dialog_values(control, profiles, custom, monkeypatch):
    config = load_active_format_profile()["format_config"]
    config["letterhead"].update(enabled=False, mark_font_name="黑体", mark_font_size_pt=36.5,
                                mark_color="B22222", separator_style="straight", separator_color="C00000")
    config["styles"][6].update(font="Arial", size=12)
    config["styles"][7].update(font="Calibri", size=18)
    config["page"].update(line_spacing_pt=29.5, width_cm=12)
    if custom:
        profiles.create(OWNER, "局部单机关", config)
    else:
        profiles.save_system_override(OWNER, config)
    events = []
    monkeypatch.setattr(native_letterhead, "log_event", lambda *args: events.append(args))
    doc = _doc()
    ref, _ = _inspect(control, doc)
    other = load_active_format_profile()["format_config"]
    payload = dict(PAYLOAD, mark_text="单位A2文件", document_number="AB〔2026〕9号", signer="")
    command = _deliver(control, payload, format_config=other)
    assert command["format_config"]["letterhead"]["mark_font_size_pt"] == 36.5
    # Changing the active profile AFTER submission or attaching a forged
    # config to prepare must not affect this particular insertion.
    profiles.save_system_override(OWNER, other)
    plan = control("prepare", **ref, format_config=other)
    fragment = Document(plan["fragment_path"])
    assert len(fragment.sections) == 0
    mark = fragment.paragraphs[3]
    assert mark.text == "单位A2文件"
    assert [(r.text, r.font.name, r.font.size.pt) for r in mark.runs] == [
        ("单位", "黑体", 36.5), ("A", "Calibri", 18), ("2", "Arial", 12), ("文件", "黑体", 36.5)]
    assert all(str(r.font.color.rgb) == "B22222" for r in mark.runs)
    assert (mark.style.font.name, mark.style.font.size.pt, str(mark.style.font.color.rgb)) == ("黑体", 36.5, "B22222")
    assert mark.paragraph_format.line_spacing == 1
    assert fragment.paragraphs[4].paragraph_format.line_spacing.pt == 29.5
    number = fragment.paragraphs[6]
    assert number.text == "AB〔2026〕9号" and number.alignment == 1
    assert [(r.text, r.font.name, r.font.size.pt) for r in number.runs if r.text.isascii()] == [
        ("AB", "Calibri", 18), ("2026", "Arial", 12), ("9", "Arial", 12)]
    assert plan["separator_style"] == "star"
    separator = fragment.paragraphs[7]
    assert separator.paragraph_format.space_after.pt == 59
    # Width uses the source page (not the narrower template page).
    assert "width:425.20pt;" in separator._p.xml
    assert plan["separator_color"] == 0x0000C0
    assert separator._p.xml.count('strokecolor="#C00000"') == 3
    assert separator._p.xml.count('fillcolor="#C00000"') == 1
    assert plan["mark_size_pt"] == 36.5 and plan["mark_color"] == 0x2222B2
    assert [(run["start"], run["end"]) for run in plan["font_runs"] if run["index"] == 3] == [
        (0, 2), (2, 3), (3, 4), (4, 6)]
    record = next(entry[-1] for entry in events if entry[2] == "letterhead.native.prepare.completed")
    assert record["config_provided"] and record["profile_style_count"] == 24 and record["line_spacing_pt"] == 29.5
    assert record["segment_count"] == len(plan["font_runs"]) and "replaced" not in record
    assert payload["mark_text"] not in str(events) and payload["document_number"] not in str(events)
    control("release")


def test_http_straight_separator_color_is_independent_of_mark(control, profiles):
    profiles.create(OWNER, "普通分隔线", {"letterhead": {"separator_color": "B22222", "mark_font_size_pt": 38.5}})
    ref, _ = _inspect(control, _doc())
    _deliver(control, dict(PAYLOAD, separator_style="straight"))
    plan = control("prepare", **ref)
    doc = Document(plan["fragment_path"])
    assert plan["separator_color"] == 0x2222B2
    assert plan["mark_size_pt"] == 38.5 and plan["mark_color"] == 255
    assert doc.paragraphs[3].runs[0].font.size.pt == 38.5
    border = doc.paragraphs[7]._p.find(".//" + qn("w:bottom"))
    assert (border.get(qn("w:color")), border.get(qn("w:sz"))) == ("B22222", "12")
    assert plan["separator_style"] == "straight"
    control("release")


@pytest.mark.parametrize("upward", [False, True])
def test_http_number_label_signer_and_global_fonts_have_independent_runs(control, profiles, upward):
    config = load_active_format_profile()["format_config"]
    config["letterhead"].update(
        document_number_font_name="黑体", document_number_font_size_pt=10.5,
        signer_font_name="宋体", signer_font_size_pt=18.5,
    )
    config["styles"][6].update(font="Arial", size=12)
    config["styles"][7].update(font="Calibri", size=15)
    profiles.create(OWNER, "签发人样式", config)
    ref, _ = _inspect(control, _doc())
    _deliver(control, dict(PAYLOAD, signer="张A三" if upward else ""))
    plan = control("prepare", **ref)
    doc = Document(plan["fragment_path"])
    number = doc.paragraphs[6]
    assert number.text == "测发〔2026〕1号" + ("\t签发人：张A三" if upward else "")
    assert (number.style.font.name, number.style.font.size.pt) == ("黑体", 10.5)
    assert number.paragraph_format.left_indent.pt == (16 if upward else 0)
    expected = [
        ("测发〔", "黑体", 10.5), ("2026", "Arial", 12), ("〕", "黑体", 10.5),
        ("1", "Arial", 12), ("号", "黑体", 10.5),
    ]
    if upward:
        expected.extend([("签发人：", "黑体", 10.5), ("张", "宋体", 18.5), ("A", "Calibri", 15), ("三", "宋体", 18.5)])
    assert [(r.text, r.font.name, r.font.size.pt) for r in number.runs if r.text != "\t"] == expected
    assert [(number.text[r["start"]:r["end"]], r["font"], r["size_pt"]) for r in plan["font_runs"]
            if r["index"] == 6] == expected
    control("release")


def test_legacy_profile_keeps_implicit_sizes_and_honors_independent_body_pitch(control, profiles):
    config = {
        "global": {"number": {"font": "Arial"}, "letter": {"font": "Calibri"}},
        "page": {"line_spacing": "27磅"}, "style_rules": [{}] * 5 + [{"line_spacing_pt": 30.5}],
    }
    profiles.create(OWNER, "旧模板", config)
    ref, _ = _inspect(control, _doc())
    _deliver(control, dict(PAYLOAD, mark_text="𠮷A2文件"))
    plan = control("prepare", **ref)
    doc = Document(plan["fragment_path"])
    assert plan["mark_size_pt"] == 42 and plan["mark_color"] == 255
    assert [r.font.size.pt for r in doc.paragraphs[3].runs] == [42] * 4
    assert [r["font"] for r in plan["font_runs"] if r["index"] == 3] == [
        "方正小标宋简体", "Calibri", "Arial", "方正小标宋简体"]
    assert [r["start"] for r in plan["font_runs"] if r["index"] == 3] == [0, 2, 3, 4]
    assert doc.paragraphs[0].paragraph_format.line_spacing.pt == 28
    assert doc.paragraphs[5].paragraph_format.line_spacing.pt == 30.5
    assert doc.paragraphs[7].paragraph_format.space_after.pt == 61
    assert all(r["size_pt"] == 16 for r in plan["font_runs"] if r["index"] == 6)
    assert doc.paragraphs[6].text == "测发〔2026〕1号\t签发人：张三"
    assert [r.font.name for r in doc.paragraphs[6].runs[-2:]] == ["仿宋_GB2312", "楷体_GB2312"]
    control("release")


def test_profile_font_size_used_for_fit_before_write(control, profiles):
    config = load_active_format_profile()["format_config"]
    config["letterhead"].update(mark_font_size_pt=72)
    profiles.create(OWNER, "大字号", config)
    ref, _ = _inspect(control, _doc())
    _deliver(control, dict(PAYLOAD, mark_text="关于社区公共服务事项测试文件"))
    control("prepare", **ref, expected="WPS_LETTERHEAD_MARK_TOO_LONG")
    control("release")


@pytest.mark.parametrize("confirmed", [False, True])
def test_managed_header_requires_confirmation_on_delivered_form(control, confirmed):
    ref, inspection = _inspect(control, _doc(True))
    assert inspection["exists"] and inspection["replaceable"]
    assert inspection["fields"]["mark_text"] == PAYLOAD["mark_text"]
    _deliver(control, dict(PAYLOAD, replace_existing=confirmed, mark_text="更换机关文件"))
    if not confirmed:
        control("prepare", **ref, letterhead=dict(PAYLOAD, replace_existing=True),
                expected="WPS_LETTERHEAD_ALREADY_EXISTS")
        return
    plan = control("prepare", **ref)
    assert len(plan["previous"]) == 8 and plan["previous"][3]["text"] == PAYLOAD["mark_text"]
    assert plan["previous"][-1]["star"]
    assert plan["paragraphs"][3]["text"] == "更换机关文件"
    path = Path(plan["fragment_path"])
    control("/v1/bridge/state", state={"host_ready": True, "status": "PASS", "active_request": {
        "request_id": REQUEST, "command": "add_letterhead", "request_status": "PASS"}})
    assert not path.parent.exists()


@pytest.mark.parametrize("kind", ["table", "unknown", "bookmark"])
def test_no_replacement_of_ambiguous_prefix(control, kind):
    doc = Document()
    if kind == "table":
        doc.add_table(1, 1)
        doc.add_paragraph("原文")
    elif kind == "unknown":
        doc.add_paragraph("测发〔2026〕1号")
        doc.add_paragraph("原文")
    else:
        from docx.oxml import OxmlElement
        doc = _doc(True)
        doc.paragraphs[0]._p.append(OxmlElement("w:bookmarkStart"))
    _inspect(control, doc, "WPS_LETTERHEAD_EXISTING_AMBIGUOUS")


@pytest.mark.parametrize("tag", ["vanish", "webHidden", "rPrChange", "pPrChange", "ins", "del", "inherited"])
def test_managed_prefix_with_invisible_or_tracked_content_is_never_deleted(tag):
    from docx.oxml import OxmlElement
    from apps.wps.control.native_letterhead import _prefix
    from apps.wps.control.add_letterhead import LetterheadCommandError

    doc = _doc(True)
    paragraph = doc.paragraphs[3]
    if tag == "inherited":
        paragraph.style.font.hidden = True
    else:
        parent = (paragraph._p.get_or_add_pPr() if tag == "pPrChange"
                  else paragraph.runs[0]._r.get_or_add_rPr())
        parent.append(OxmlElement("w:" + tag))
    with pytest.raises(LetterheadCommandError, match="WPS_LETTERHEAD_EXISTING_AMBIGUOUS"):
        _prefix(doc, detect_letterhead(doc))
