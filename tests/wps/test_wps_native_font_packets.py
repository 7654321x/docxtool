from copy import deepcopy
from hashlib import sha256
import json
from threading import RLock
from types import SimpleNamespace

import pytest

from apps.wps.control import native_font_packets as packets
from apps.wps.control import native_transport as transport
from apps.wps.control.document_transaction import DocumentTransactionError
from apps.wps.control.native_format_routes import dispatch_native_format
from apps.wps.control.transactions.native import native_document_identity

NS = (
    f'xmlns:pkg="{packets.P}" xmlns:w="{packets.W}" '
    f'xmlns:w14="{packets.W14}"'
)
TEXT = "甲ABC，乙"
ID = "010203AB"


def package(paragraphs, *, template=False, section='<w:pgSz w:w="11906" w:h="16838"/>', settings=""):
    document = ("<pkg:part pkg:name='/word/document.xml' "
                "pkg:contentType='application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml'>"
                f"<pkg:xmlData><w:document><w:body>{paragraphs}<w:sectPr>{section}</w:sectPr>"
                "</w:body></w:document></pkg:xmlData></pkg:part>")
    styles = ("<pkg:part pkg:name='/word/styles.xml'><pkg:xmlData><w:styles>"
              "<w:style w:type='paragraph' w:styleId='Normal' w:default='1'><w:name w:val='Normal'/></w:style>"
              "<w:style w:type='paragraph' w:styleId='Heading1'><w:name w:val='heading 1'/></w:style>"
              "</w:styles></pkg:xmlData></pkg:part>")
    rels = (
        "<pkg:part pkg:name='/_rels/.rels' pkg:contentType='application/vnd.openxmlformats-package.relationships+xml'>"
        f"<pkg:xmlData><Relationships xmlns='{packets.REL}'>"
        "<Relationship Id='rId1' Type='http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument' "
        "Target='word/document.xml'/></Relationships></pkg:xmlData></pkg:part>"
    )
    settings_part = ("<pkg:part pkg:name='/word/settings.xml'><pkg:xmlData>"
                     f"<w:settings>{settings}</w:settings></pkg:xmlData></pkg:part>") if settings else ""
    return f"<pkg:package {NS}>{document}{styles}{rels}{settings_part}</pkg:package>"


def para(*, marker=False, reveal="", text=TEXT, identity=ID, style="Normal"):
    mark = "<w:doNotImportParagraphEnd/>" if marker else ""
    return (
        f"<w:p w14:paraId='{identity}'><w:pPr><w:pStyle w:val='{style}'/>"
        f"<w:rPr><w:sz w:val='28'/></w:rPr>{mark}</w:pPr>"
        f"<w:r><w:rPr><w:rFonts w:eastAsia='Old'/><w:b/><w:lang w:val='en-US'/></w:rPr><w:t>{text[:1]}</w:t></w:r>"
        f"<w:r><w:t>{text[1:]}</w:t></w:r>{reveal}</w:p>"
    )


def state():
    source = package(para())
    template = package(para(marker=True))
    plan = {
        "scope_mode": "whole",
        "paragraphs": [{
            "source_index": 0, "host_paragraph_index": 0,
            "range_start": 0, "range_end": len(TEXT) + 1, "text_length_utf16": len(TEXT),
            "text_sha256": packets.sha_text(TEXT), "style_id": "Normal", "style_name": "Normal",
            "runs": [
                {"start_utf16": 0, "end_utf16": 1, "font": {"NameFarEast": "Target", "Bold": True, "Size": 16}},
                {"start_utf16": 1, "end_utf16": len(TEXT), "font": {"NameFarEast": "Target", "Bold": False, "Size": 18}},
            ],
        }],
    }
    authority = packets.freeze_authority(plan, packets.paragraph_ids(packets.body(packets.parse(source))))
    request = [{
        "source_index": 0, "host_paragraph_index": 0, "para_id": ID, "text": TEXT,
        "spans": [{"start": 0, "end": 1, "change": {"Size": 16}},
                  {"start": 1, "end": len(TEXT), "change": {"NameFarEast": "Target", "Bold": False, "Size": 18}}],
    }]
    return source, template, plan, authority, request


def test_mark_free_packet_copies_text_and_preserves_unplanned_and_inherited_properties():
    source, template, _, authority, rows = state()
    original = source
    (result,) = packets.compile_packets(source, template, rows, authority, "body_base")
    assert source == original and result["para_id"] == ID and result["host_paragraph_index"] == 0
    root = packets.parse(result["xml"])
    assert {part.get(packets.p("name")) for part in root} == {"/word/document.xml", "/_rels/.rels"}
    node = packets.body(root)[0]
    assert node.get(packets.q(packets.W14, "paraId")) == ID and packets.paragraph_text(node) == TEXT
    pp = node.find(packets.w("pPr"))
    assert pp.find(packets.w("doNotImportParagraphEnd")) is not None
    assert pp.find(packets.w("pStyle")) is None
    assert pp.find(packets.w("rPr"))[0].get(packets.w("val")) == "28"  # paragraph mark not imported
    first, second = [run.find(packets.w("rPr")) for run in node.findall(packets.w("r"))]
    assert first.find(packets.w("lang")).get(packets.w("val")) == "en-US"
    assert first.find(packets.w("rFonts")).get(packets.w("eastAsia")) == "Old"
    assert first.find(packets.w("sz")).get(packets.w("val")) == "32"
    assert second.find(packets.w("rFonts")).get(packets.w("eastAsia")) == "Target"
    assert second.find(packets.w("b")).get(packets.w("val")) == "0"
    # Authority cannot be modified by the caller after planning.
    with pytest.raises(TypeError):
        authority[0].runs[0][2]["Size"] = 99


@pytest.mark.parametrize("mutation", [
    "text", "id", "host", "duplicate", "row", "gap", "overflow", "value", "field",
    "cross_run", "pin", "hidden_field", "fractional_size", "duplicate_span",
])
def test_invalid_packet_data_rejected(mutation):
    source, template, _, authority, rows = state()
    row = rows[0]
    if mutation == "text":
        row["text"] = TEXT[:-1] + "丁"
    elif mutation == "id":
        row["para_id"] = "12345678"
    elif mutation == "host":
        row["host_paragraph_index"] = 1
    elif mutation == "duplicate":
        rows.append(deepcopy(row))
    elif mutation == "row":
        row["source_index"] = 1
    elif mutation == "gap":
        row["spans"][1]["start"] = 2
    elif mutation == "overflow":
        row["spans"][1]["end"] = len(TEXT) + 1
    elif mutation == "value":
        row["spans"][0]["change"]["Size"] = 19
    elif mutation == "field":
        row["spans"][0]["change"]["FontName"] = "Any"
    elif mutation == "cross_run":
        row["spans"] = [{"start": 0, "end": len(TEXT), "change": {"Size": 16}}]
    elif mutation == "pin":
        row["spans"][0]["pinLocal"] = True
    elif mutation == "hidden_field":
        row["spans"][0]["change"]["Superscript"] = True
    elif mutation == "fractional_size":
        row["spans"][0]["change"]["Size"] = 16.1
    else:
        row["spans"].append(deepcopy(row["spans"][1]))
    with pytest.raises(packets.PacketInputError):
        packets.compile_packets(source, template, rows, authority, "body_base")


def test_wrong_stage_and_current_source_identity_rejected():
    source, template, _, authority, rows = state()
    with pytest.raises(packets.PacketInputError):
        packets.compile_packets(source, template, rows, authority, "headings")
    with pytest.raises(packets.PacketInputError):
        packets.compile_packets(package(para(identity="32345678")), template, rows, authority, "body_base")
    with pytest.raises(packets.PacketInputError):
        packets.compile_packets(package(para(text=TEXT[:-1] + "丁")), template, rows, authority, "body_base")
    with pytest.raises(packets.PacketInputError):
        packets.compile_packets(package(para() + para()), template, rows, authority, "body_base")


def test_mixed_protected_and_unverifiable_shapes_decline_not_compile():
    source, template, _, authority, rows = state()
    cases = [
        (package(para(reveal='<w:bookmarkStart w:id="1" w:name="a"/>')), template),
        (package(para(), settings="<w:trackRevisions/>"), template),
        (source.replace("w:eastAsia='Old'", "w:eastAsiaTheme='minorEastAsia'"), template),
        (source.replace("w:eastAsia='Old'", "w:eastAsia='Old' w:hint='cs'"), template),
        (package(para(style="Heading1")), template),
        (source, package(para(marker=False))),
        (source, package(para(marker=True), section='<w:pgSz w:w="19999" w:h="16838"/>')),
    ]
    for bad_source, bad_template in cases:
        assert packets.compile_packets(bad_source, bad_template, rows, authority, "body_base") == [
            {"index": 0, "host_paragraph_index": 0, "para_id": ID, "unsupported": True}
        ]


def test_selected_structural_and_missing_original_paraid_not_authorized():
    source, _, plan, authority, _ = state()
    assert authority and packets.freeze_authority(plan, (None,)) == {}
    assert packets.source_packet_ids(package(para(reveal='<w:bookmarkStart w:id="1" w:name="a"/>'))) == ()
    for override in ({"scope_mode": "selected"}, {"numbering": {"groups": [{}]}},
                     {"title_blank_deletions": [0]}):
        assert packets.freeze_authority({**plan, **override}, packets.paragraph_ids(
            packets.body(packets.parse(source)))) == {}


def endpoint(tmp_path):
    source, template, _, authority, rows = state()
    path = str(tmp_path / "owned.docx")
    revision = "a" * 64
    identity = native_document_identity(path)
    pending = {"state": "executing", "command": "apply", "host_generation": 2,
               "operation_id": "operation", "native_packet_authority": authority,
               "native_structure_expectation": SimpleNamespace(requires_structure=True, page_boxes=False)}
    operation = SimpleNamespace(source_path=tmp_path / "owned.docx", generation=2, document_identity=identity,
                                revision=revision, source_sha256="b" * 64, state="prepared")

    def validate_host(context, generation):
        if (context, generation) != ("host", 2):
            raise DocumentTransactionError("WPS_HOST_SESSION_MISMATCH")

    def require_operation(request_id, operation_id, command):
        if (request_id, operation_id, command) != ("request", "operation", "apply"):
            raise DocumentTransactionError("WPS_APPLY_OPERATION_MISMATCH")

    app = SimpleNamespace(
        _authorization_lock=RLock(), _native_snapshots={}, _authorized_requests={"request": pending},
        host_bridge=SimpleNamespace(validate_host=validate_host), _require_apply_operation=require_operation,
        transactions=SimpleNamespace(get_native=lambda *_: operation, finish_native=lambda *a, **k: "rolled_back"),
    )
    common = {"host_context_id": "host", "host_generation": 2, "operation_id": "operation",
              "source_path": path, "document_identity": identity, "document_revision": revision,
              "stage": "body_base", "stage_revision": packets.sha_text(source)}
    envelope = json.dumps({"snapshot_xml": source, "template_xml": template, "rows": rows}, ensure_ascii=False)

    def call(action, **payload):
        result = dispatch_native_format(app, transport.NATIVE_ROUTE_PREFIX + action,
                                        {**common, **payload}, "request")
        if action == "packet-start":
            common["envelope_revision"] = payload["envelope_revision"]
        return result

    return app, call, envelope, common


def start(call, envelope, **extra):
    return call("packet-start", envelope_revision=sha256(envelope.encode()).hexdigest(), **extra)["snapshot_id"]


def test_authorized_packet_stream_is_utf8_bounded_and_identity_bound(tmp_path):
    app, call, envelope, common = endpoint(tmp_path)
    token = start(call, envelope, first_chunk=envelope[:29])
    call("packet-chunk", snapshot_id=token, index=1, text=envelope[29:])
    reply = call("packet-finish", snapshot_id=token, chunk_count=2)
    assert reply["stage"] == "body_base" and reply["stage_revision"] == common["stage_revision"]
    assert reply["envelope_revision"] == sha256(envelope.encode()).hexdigest()
    assert "xml" in reply["fragments"][0] and not app._native_snapshots
    with pytest.raises(DocumentTransactionError, match="WPS_NATIVE_SNAPSHOT_NOT_FOUND"):
        call("packet-finish", snapshot_id=token, chunk_count=2)


def test_bad_binding_failure_cleanup_and_unauthorized_old_stream(tmp_path):
    app, call, envelope, _ = endpoint(tmp_path)
    with pytest.raises(DocumentTransactionError, match="WPS_HOST_SESSION_MISMATCH"):
        start(call, envelope, host_generation=3)
    with pytest.raises(DocumentTransactionError, match="WPS_APPLY_OPERATION_MISMATCH"):
        start(call, envelope, operation_id="stale")
    token = start(call, envelope, first_chunk=envelope)
    stream = app._native_snapshots["request"].stream
    with pytest.raises(DocumentTransactionError, match="WPS_NATIVE_SNAPSHOT_NOT_FOUND"):
        call("verify-finish", snapshot_id=token, chunk_count=1)
    assert not stream.closed
    with pytest.raises(DocumentTransactionError, match="WPS_NATIVE_PACKET_BINDING_MISMATCH"):
        call("packet-finish", snapshot_id=token, chunk_count=1, stage="headings")
    assert stream.closed and not app._native_snapshots
    token = start(call, envelope)
    assert call("packet-abort", snapshot_id=token) == {"discarded": True}
    assert not app._native_snapshots
    app._authorized_requests["request"].pop("native_packet_authority")
    with pytest.raises(DocumentTransactionError, match="WPS_NATIVE_PACKET_NOT_AUTHORIZED"):
        start(call, envelope)


def test_duplicate_json_and_bad_stage_digest_rejected_and_spool_closed(tmp_path):
    app, call, envelope, _ = endpoint(tmp_path)
    duplicate = envelope[:-1] + ',"rows":[]}'
    token = start(call, duplicate, first_chunk=duplicate)
    with pytest.raises(DocumentTransactionError, match="WPS_NATIVE_PACKET_INVALID"):
        call("packet-finish", snapshot_id=token, chunk_count=1)
    token = start(call, envelope, first_chunk=envelope, stage_revision="c" * 64)
    with pytest.raises(DocumentTransactionError, match="WPS_NATIVE_PACKET_REVISION_MISMATCH"):
        call("packet-finish", snapshot_id=token, chunk_count=1, stage_revision="c" * 64)
    assert not app._native_snapshots


def test_packet_stream_obeys_size_and_allows_normal_verify_or_finish_after_half_upload(tmp_path, monkeypatch):
    app, call, envelope, _ = endpoint(tmp_path)
    token = start(call, envelope)
    monkeypatch.setattr(transport, "_MAX_CHUNK_BYTES", 16)
    with pytest.raises(DocumentTransactionError, match="WPS_NATIVE_SNAPSHOT_TOO_LARGE"):
        call("packet-chunk", snapshot_id=token, index=0, text="甲" * 20)
    assert not app._native_snapshots
    monkeypatch.setattr(transport, "_MAX_CHUNK_BYTES", 2 * 1024 * 1024)
    start(call, envelope, first_chunk=envelope[:20])  # response lost, no known token
    first_stream = app._native_snapshots["request"].stream
    result = call("verify-start", proposed_revision="d" * 64)
    assert "snapshot_id" in result and first_stream.closed
    transport.discard_native_snapshot(app, "request")
    start(call, envelope)
    assert call("finish", outcome="rolled_back", save_called=False, verified=True) == {"state": "rolled_back"}
    assert not app._native_snapshots

def test_independent_literal_verification_only_matches_authorized_actual_fields():
    from apps.wps.control.native_packet_literal import verify_packet_literals

    source, template, _, authority, rows = state()
    # No compiler result is trusted by this function. Feed an independently
    # constructed actual marked paragraph with one literal and one inherited value.
    actual = package(para().replace("<w:r><w:t>ABC，乙</w:t></w:r>",
                                  '<w:r><w:rPr><w:sz w:val="36"/><w:b w:val="0"/>'
                                  '<w:rFonts w:eastAsia="Target"/></w:rPr><w:t>ABC，乙</w:t></w:r>'))
    request = [{**{k: rows[0][k] for k in ("source_index", "host_paragraph_index", "para_id", "text")},
                "checks": [{"id": 1, "key": "Size", "start": 1, "end": len(TEXT), "expected": 18},
                           {"id": 2, "key": "NameFarEast", "start": 1, "end": len(TEXT), "expected": "Target"},
                           {"id": 3, "key": "Bold", "start": 1, "end": len(TEXT), "expected": False},
                           {"id": 4, "key": "NameFarEast", "start": 0, "end": len(TEXT), "expected": "Target"},
                           {"id": 5, "key": "Size", "start": 0, "end": 1, "expected": 16}]}]
    assert verify_packet_literals(actual, request, authority) == {"1": 18, "3": False}
    assert verify_packet_literals(actual, request, authority, literal_font_options=True) == {
        "1": 18, "2": "Target", "3": False,
    }
    # Missing/direct inherited/unsupported or mixed values cannot be passed.
    assert verify_packet_literals(actual.replace('w:val="36"', 'w:val="38"'), request, authority) == {"3": False}
    assert verify_packet_literals(actual.replace('<w:sz w:val="36"/>', ""), request, authority) == {"3": False}
    bad = deepcopy(request)
    bad[0]["checks"].append(deepcopy(bad[0]["checks"][0]))
    with pytest.raises(packets.PacketInputError):
        verify_packet_literals(actual, bad, authority)

def test_verify_finish_uses_actual_spooled_xml_and_keeps_structure_verification(tmp_path, monkeypatch):
    from docx import Document
    from io import BytesIO
    from apps.wps.control import flat_opc, native_structure_receipt

    app, call, envelope, _ = endpoint(tmp_path)
    operation = app.transactions.get_native("operation", "request")
    operation.snapshot_path = tmp_path / "original-snapshot.docx"
    original = BytesIO()
    Document().save(original)
    operation.snapshot_path.write_bytes(original.getvalue())
    operation.snapshot_sha256 = sha256(original.getvalue()).hexdigest()
    token = start(call, envelope, first_chunk=envelope)
    call("packet-finish", snapshot_id=token, chunk_count=1)

    actual = package(para().replace("<w:r><w:t>ABC，乙</w:t></w:r>",
                                  '<w:r><w:rPr><w:sz w:val="36"/><w:b w:val="0"/>'
                                  '<w:rFonts w:eastAsia="Target"/></w:rPr><w:t>ABC，乙</w:t></w:r>'))
    converted, checked = [], []

    def convert(raw):
        converted.append(raw)
        return original.getvalue()

    def verify(original_bytes, proposed, expected, observe):
        checked.append(original_bytes)

    monkeypatch.setattr(flat_opc, "flat_opc_to_docx", convert)
    monkeypatch.setattr(native_structure_receipt, "verify_native_structure", verify)
    actual_revision = packets.sha_text(actual)
    request = [{"source_index": 0, "host_paragraph_index": 0, "para_id": ID, "text": TEXT,
                "checks": [{"id": 7, "key": "Size", "start": 1, "end": len(TEXT), "expected": 18},
                           {"id": 8, "key": "NameFarEast", "start": 1, "end": len(TEXT), "expected": "Target"},
                           {"id": 9, "key": "Bold", "start": 1, "end": len(TEXT), "expected": False}]}]
    bad = deepcopy(request)
    bad[0]["checks"][0]["expected"] = 19
    token = call("verify-start", proposed_revision=actual_revision, first_chunk=actual)["snapshot_id"]
    with pytest.raises(DocumentTransactionError, match="WPS_NATIVE_PACKET_INVALID"):
        call("verify-finish", snapshot_id=token, chunk_count=1, packet_literal_rows=bad)
    assert not app._native_snapshots and not app._authorized_requests["request"].get("native_verified_revision")
    token = call("verify-start", proposed_revision=actual_revision, first_chunk=actual)["snapshot_id"]
    result = call("verify-finish", snapshot_id=token, chunk_count=1,
                  packet_literal_rows=request, packet_literal_font_options=True)
    assert result == {"verified": True, "revision": actual_revision,
                      "packet_literal_values": {"7": 18, "8": "Target", "9": False}}
    assert converted == [actual.encode(), actual.encode()] and len(checked) == 2
    assert not app._native_snapshots


@pytest.mark.parametrize("requested", [False, True])
def test_real_prepare_only_negotiates_packets_with_authorized_original_ids(tmp_path, requested):
    from docx import Document
    from docx.oxml.ns import qn
    from apps.wps.control.server import WpsControlApplication
    from tests.wps.test_flat_opc import flat_opc_fixture
    from tests.wps.test_wps_native_format_plan import _host

    app = WpsControlApplication(tmp_path / "control", "test-token",
                                machine_runtime=SimpleNamespace(relay_document=lambda document, _kind: document))
    generation = app.host_bridge.register_host("packet-test-host")["host_generation"]
    app._authorized_requests["r"] = {"state": "authorized", "command": "apply",
                                     "host_generation": generation, "format_config": None}

    def post(action, **body):
        return app.dispatch(transport.NATIVE_ROUTE_PREFIX + action,
                            {"host_context_id": "packet-test-host", "host_generation": generation, **body},
                            request_id="r")

    path = tmp_path / "draft.docx"
    Document().save(path)
    disk = path.read_bytes()
    live = Document()
    texts = ["普通正文内容。", "这是另一段普通正文内容。"]
    for index, text in enumerate(texts):
        live.add_paragraph(text)._p.set(qn("w14:paraId"), f"{index + 101:08X}")
    data, _ = flat_opc_fixture(live)
    identity = native_document_identity(str(path))
    ref = {"source_path": str(path), "document_identity": identity, "document_revision": sha256(data).hexdigest()}
    host = dict(_host(texts), document_identity=identity)
    for i, row in enumerate(host["paragraphs"]):
        row["native_para_id"] = i + 101
    cap = post("snapshot-start", **ref)
    post("snapshot-chunk", **cap, index=0, text=data.decode())
    prepared = post("prepare", **cap, chunk_count=1, host_snapshot=host,
                    **({"font_packets": True} if requested else {}))
    if requested:
        assert prepared["font_packets"] is True and prepared["font_packet_rows"] == [0, 1]
        authorized = app._authorized_requests["r"]["native_packet_authority"]
        assert authorized[0].para_id == "00000065" and authorized[1].para_id == "00000066"
    else:
        assert "font_packets" not in prepared and "font_packet_rows" not in prepared
        assert "native_packet_authority" not in app._authorized_requests["r"]
    assert post("finish", **ref, operation_id=prepared["operation_id"], outcome="rolled_back",
                save_called=False, verified=True)["state"] == "rolled_back"
    assert path.read_bytes() == disk

def test_only_zero_width_goback_allows_other_paragraphs_not_its_own():
    _, _, plan, _, requests = state()
    navigation = '<w:bookmarkStart w:id="1" w:name="_GoBack"/><w:bookmarkEnd w:id="1"/>'
    other_id = "010203AC"
    source = package(para(reveal=navigation) + para(identity=other_id))
    template = package(para(marker=True, identity=other_id))
    plan["paragraphs"].append({
        **plan["paragraphs"][0], "source_index": 1, "host_paragraph_index": 1,
        "range_start": len(TEXT) + 1, "range_end": (len(TEXT) + 1) * 2,
    })
    second = {**requests[0], "source_index": 1, "host_paragraph_index": 1, "para_id": other_id}
    requests.append(second)
    source_ids = packets.source_packet_ids(source)
    assert source_ids == (ID, other_id)
    authority = packets.freeze_authority(plan, source_ids)
    first, second = packets.compile_packets(source, template, requests, authority, "body_base")
    assert first["unsupported"] is True and "xml" not in first
    assert "xml" in second and "_GoBack" not in second["xml"]


@pytest.mark.parametrize("markup", [
    '<w:bookmarkStart w:id="1" w:name="ordinary"/><w:bookmarkEnd w:id="1"/>',
    '<w:bookmarkStart w:id="1" w:name="_GoBack"/>',
    '<w:bookmarkStart w:id="1" w:name="_GoBack"/><w:bookmarkEnd w:id="2"/>',
    '<w:bookmarkStart w:id="1" w:name="_GoBack"/><w:r><w:t>visible</w:t></w:r><w:bookmarkEnd w:id="1"/>',
    '<w:bookmarkStart w:id="1" w:name="_GoBack"/>literal<w:bookmarkEnd w:id="1"/>',
    '<w:bookmarkStart w:id="1" w:name="_GoBack"/><w:bookmarkEnd w:id="1"/>'
    '<w:bookmarkStart w:id="2" w:name="other"/><w:bookmarkEnd w:id="2"/>',
    '<w:bookmarkStart w:id="1" w:name="_GoBack" w:colFirst="0"/><w:bookmarkEnd w:id="1"/>',
])
def test_other_bookmarks_block_all_packets(markup):
    assert packets.source_packet_ids(package(para(reveal=markup))) == ()


def test_cross_paragraph_internal_name_is_not_an_ignorable_bookmark():
    assert packets.source_packet_ids(package(
        para(reveal='<w:bookmarkStart w:id="1" w:name="_GoBack"/>') +
        para(identity="010203AC", reveal='<w:bookmarkEnd w:id="1"/>')
    )) == ()

def test_packet_subsequent_digest_must_match_the_started_envelope(tmp_path):
    app, call, envelope, _ = endpoint(tmp_path)
    token = start(call, envelope, first_chunk=envelope)
    with pytest.raises(DocumentTransactionError, match="WPS_NATIVE_PACKET_BINDING_MISMATCH"):
        call("packet-finish", snapshot_id=token, chunk_count=1, envelope_revision="c"*64)
    assert not app._native_snapshots


def effective_fixture(*, run_xml=None, base_rpr=None, child_rpr="", base_based_on="", extra=""):
    base_rpr = ('<w:sz w:val="32"/><w:szCs w:val="32"/><w:b/><w:color w:val="112233"/>'
                '<w:rFonts w:eastAsia="Target" w:ascii="Old" w:hAnsi="Target" w:cs="Target"/>'
                ) if base_rpr is None else base_rpr
    run_xml = f"<w:r><w:t>{TEXT}</w:t></w:r>" if run_xml is None else run_xml
    paragraph = f'<w:p w14:paraId="{ID}"><w:pPr><w:pStyle w:val="Normal"/></w:pPr>{run_xml}</w:p>'
    source = package(paragraph + extra)
    old = "<w:style w:type='paragraph' w:styleId='Normal' w:default='1'><w:name w:val='Normal'/></w:style>"
    based = f'<w:basedOn w:val="{base_based_on}"/>' if base_based_on else ""
    new = (f'<w:style w:type="paragraph" w:styleId="Base"><w:name w:val="Base"/>{based}'
           f'<w:rPr>{base_rpr}</w:rPr></w:style>'
           '<w:style w:type="paragraph" w:styleId="Normal" w:default="1"><w:name w:val="Normal"/>'
           f'<w:basedOn w:val="Base"/><w:rPr>{child_rpr}</w:rPr></w:style>')
    source = source.replace(old, new)
    _, _, plan, _, _ = state()
    plan["paragraphs"][0]["runs"] = [{
        "start_utf16": 0, "end_utf16": len(TEXT), "font": {
            "Size": 16, "Bold": True, "Color": 0x332211, "NameFarEast": "Target",
            "NameAscii": "Target", "SizeBi": 16, "BoldBi": True, "Spacing": 0,
            "Superscript": False, "Subscript": False, "NameOther": "Target", "NameBi": "Target",
        },
    }]
    authority = packets.freeze_authority(plan, (ID,))
    request = [{"source_index": 0, "host_paragraph_index": 0, "para_id": ID, "text": TEXT,
                "checks": [{"id": i, "key": key, "start": 0, "end": len(TEXT), "expected": value}
                           for i, (key, value) in enumerate(plan["paragraphs"][0]["runs"][0]["font"].items())]}]
    return source, authority, request


def test_effective_exact_build_preserved_only_and_slot_options_gate():
    from apps.wps.control.native_packet_literal import verify_packet_literals

    source, authority, request = effective_fixture()
    assert verify_packet_literals(source, request, authority, literal_font_options=True) == {}
    assert verify_packet_literals(source, request, authority, effective_build="12.1.0.30320",
                                  packet_changes={0: {}}) == {}
    assert verify_packet_literals(source, request, authority, effective_build="12.1.0.30321") == {}
    assert verify_packet_literals(source, request, authority, effective_build="12.1.0.30321",
                                  packet_changes={}) == {}
    # NameBi/SizeBi/BoldBi/Spacing/Sup/Sub remain unavailable. The three
    # measured name slots also require the combined native language option.
    assert verify_packet_literals(source, request, authority, effective_build="12.1.0.30321",
                                  packet_changes={0: {}}, literal_font_options=True) == {
        "0": 16, "1": True, "2": 0x332211, "3": "Target", "10": "Target",
    }
    assert verify_packet_literals(source, request, authority, effective_build="12.1.0.30321",
                                  packet_changes={0: {}}, literal_font_options=False) == {
        "0": 16, "1": True, "2": 0x332211,
    }
    assert verify_packet_literals(source, request, authority, effective_build="12.1.0.30320",
                                  packet_changes={0: {}}, literal_font_options=True) == {}


def test_effective_preserved_mask_blocks_changed_and_compound_siblings_only_at_overlap():
    from apps.wps.control.native_packet_literal import verify_packet_literals

    source, authority, request = effective_fixture()
    changes = {0: {"Superscript": ((0, 1),), "BoldBi": ((0, 1),), "Color": ((0, 1),)}}
    assert verify_packet_literals(source, request, authority, effective_build="12.1.0.30321",
                                  packet_changes=changes) == {}
    for check in request[0]["checks"]:
        check["start"] = 1
    assert verify_packet_literals(source, request, authority, effective_build="12.1.0.30321",
                                  packet_changes=changes) == {"0": 16, "1": True, "2": 0x332211}


def test_effective_whole_interval_rejects_a_single_wrong_character_and_never_overrides_literal(monkeypatch):
    from apps.wps.control.native_packet_literal import verify_packet_literals
    from apps.wps.control.native_packet_effective import EffectiveContext

    runs = (f'<w:r><w:rPr><w:sz w:val="40"/><w:b w:val="0"/><w:color w:val="FFFFFF"/></w:rPr>'
            f'<w:t>{TEXT[:1]}</w:t></w:r><w:r><w:t>{TEXT[1:]}</w:t></w:r>')
    source, authority, request = effective_fixture(run_xml=runs)
    kwargs = {"effective_build": "12.1.0.30321", "packet_changes": {0: {}}}
    assert verify_packet_literals(source, request, authority, **kwargs) == {}
    # Even a hypothetical resolver bug cannot replace a concrete direct disagreement.
    monkeypatch.setattr(EffectiveContext, "values", lambda *a: {"Size": 16, "Bold": True, "Color": 0x332211})
    assert verify_packet_literals(source, request, authority, **kwargs) == {}
    for check in request[0]["checks"]:
        check["start"] = 1
    assert verify_packet_literals(source, request, authority, **kwargs) == {"0": 16, "1": True, "2": 0x332211}


@pytest.mark.parametrize("base, child, basis", [
    ('<w:color w:val="112233" w:themeColor="accent1"/>', "", ""),
    ("<w:b/>", "<w:b/>", ""),                       # repeated style toggle
    ('<w:b w:val="0"/>', "", ""),                   # WPS style-off ambiguity
    ("", "", ""),                                  # no invented default
    ('<w:sz w:val="32"/>', "", "Base"),            # cycle
    ('<w:sz w:val="32"/><w:vertAlign w:val="superscript"/>', "", ""),
    ('<w:sz w:val="32"/><w:lang w:val="ar-SA"/>', "", ""),
])
def test_effective_ambiguity_returns_no_proof(base, child, basis):
    from apps.wps.control.native_packet_literal import verify_packet_literals

    source, authority, request = effective_fixture(base_rpr=base, child_rpr=child, base_based_on=basis)
    assert verify_packet_literals(source, request, authority, effective_build="12.1.0.30321",
                                  packet_changes={0: {}}) == {}


def test_effective_identity_expected_and_range_authority_cannot_roam():
    from apps.wps.control.native_packet_literal import verify_packet_literals

    source, authority, request = effective_fixture()
    kwargs = {"effective_build": "12.1.0.30321", "packet_changes": {0: {}}}
    for mutation in ("host", "text", "id", "range", "expected", "duplicate", "row", "mixed_target"):
        bad = deepcopy(request)
        actual_authority = authority
        if mutation == "host":
            bad[0]["host_paragraph_index"] = 1
        elif mutation == "text":
            bad[0]["text"] = TEXT[:-1] + "丁"
        elif mutation == "id":
            bad[0]["para_id"] = "10008008"
        elif mutation == "range":
            bad[0]["checks"][0]["end"] = len(TEXT) + 1
        elif mutation == "expected":
            bad[0]["checks"][0]["expected"] = 18
        elif mutation == "duplicate":
            bad[0]["checks"].append(deepcopy(bad[0]["checks"][0]))
        elif mutation == "row":
            bad[0]["source_index"] = 1
        else:
            _, _, _, actual_authority, _ = state()  # distinct size targets per run
        with pytest.raises(packets.PacketInputError):
            verify_packet_literals(source, bad, actual_authority, **kwargs)
    duplicate = effective_fixture(extra=f'<w:p w14:paraId="{ID}"><w:r><w:t>other</w:t></w:r></w:p>')[0]
    with pytest.raises(packets.PacketInputError):
        verify_packet_literals(duplicate, request, authority, **kwargs)


def test_effective_verify_finish_uses_compiled_changes_and_actual_spooled_xml(tmp_path, monkeypatch):
    from docx import Document
    from io import BytesIO
    from apps.wps.control import flat_opc, native_structure_receipt

    app, call, _, common = endpoint(tmp_path)
    source, authority, request = effective_fixture()
    app._authorized_requests["request"]["native_packet_authority"] = authority
    template = package(para(marker=True))
    rows = [{"source_index": 0, "host_paragraph_index": 0, "para_id": ID, "text": TEXT,
             "spans": [{"start": 0, "end": len(TEXT), "change": {"NameAscii": "Target"}}]}]
    envelope = json.dumps({"snapshot_xml": source, "template_xml": template, "rows": rows}, ensure_ascii=False)
    common["stage_revision"] = packets.sha_text(source)
    token = start(call, envelope, first_chunk=envelope)
    reply = call("packet-finish", snapshot_id=token, chunk_count=1)
    assert "xml" in reply["fragments"][0]
    assert app._authorized_requests["request"]["native_packet_compiled_changes"] == {
        0: {"NameAscii": ((0, len(TEXT)),)},
    }
    operation = app.transactions.get_native("operation", "request")
    original = BytesIO()
    Document().save(original)
    operation.snapshot_path = tmp_path / "original-snapshot.docx"
    operation.snapshot_path.write_bytes(original.getvalue())
    operation.snapshot_sha256 = sha256(original.getvalue()).hexdigest()
    converted, checked = [], []

    def convert(raw):
        converted.append(raw)
        return original.getvalue()

    def verify(original_bytes, proposed, expected, observe):
        checked.append(original_bytes)

    monkeypatch.setattr(flat_opc, "flat_opc_to_docx", convert)
    monkeypatch.setattr(native_structure_receipt, "verify_native_structure", verify)
    # Actual post-write XML still supplies inherited Size/Bold/Color. Even if
    # a forged receipt labels all fields preserved, only the allowlist applies.
    actual = source.replace("<w:r><w:t>", '<w:r><w:rPr><w:rFonts w:ascii="Target"/></w:rPr><w:t>')
    revision = packets.sha_text(actual)
    token = call("verify-start", proposed_revision=revision, first_chunk=actual)["snapshot_id"]
    result = call("verify-finish", snapshot_id=token, chunk_count=1, packet_literal_rows=request,
                  packet_effective_build="12.1.0.30321")
    assert result == {"verified": True, "revision": revision,
                      "packet_literal_values": {"0": 16, "1": True, "2": 0x332211}}
    assert checked == [original.getvalue()] and converted == [actual.encode()]
    assert not app._native_snapshots

def test_packet_recompile_records_conservative_union_of_direct_patches():
    from apps.wps.control.native_packet_routes import _record_changes
    from apps.wps.control.native_packet_literal import _preserved

    owner = {}
    successful = [{"index": 0, "xml": "compiled"}]
    _record_changes(owner, [{"source_index": 0, "spans": [
        {"start": 4, "end": 6, "change": {"Color": 0}},
        {"start": 0, "end": 2, "change": {"Size": 16}},
    ]}], successful)
    _record_changes(owner, [{"source_index": 0, "spans": [
        {"start": 2, "end": 5, "change": {"Color": 0}},
    ]}], successful)
    masks = owner["native_packet_compiled_changes"][0]
    assert masks == {"Color": ((2, 6),), "Size": ((0, 2),)}
    assert not _preserved(masks, "Color", 3, 4)
    assert not _preserved(masks, "Color", 1, 3)
    assert _preserved(masks, "Color", 0, 2)
    assert _preserved(masks, "Color", 6, 8)
    assert not _preserved(masks, "Size", 0, 1)
    assert _preserved(masks, "Size", 2, 5)


FONT_SLOT_VALUES = {"NameAscii": "Target", "NameOther": "Target", "NameFarEast": "Target"}


def _slot_request(request):
    # Include NameBi in the adversarial request: no receipt may prove it.
    request[0]["checks"] = [check for check in request[0]["checks"] if check["key"].startswith("Name")]
    return request


def _font_slot_proofs(source, authority, request, **overrides):
    from apps.wps.control.native_packet_literal import verify_packet_literals

    kwargs = {"effective_build": "12.1.0.30321", "packet_changes": {0: {}}, "literal_font_options": True}
    kwargs.update(overrides)
    values = verify_packet_literals(source, _slot_request(request), authority, **kwargs)
    return {check["key"]: values[str(check["id"])] for check in request[0]["checks"]
            if str(check["id"]) in values}


@pytest.mark.parametrize("touched", ("NameAscii", "NameOther", "NameFarEast", "NameBi"))
def test_effective_font_family_touch_blocks_all_inherited_slots_only_where_overlapping(touched):
    source, authority, request = effective_fixture(
        base_rpr='<w:rFonts w:eastAsia="Target" w:ascii="Target" w:hAnsi="Target" w:cs="Target"/>',
    )
    assert _font_slot_proofs(source, authority, request) == FONT_SLOT_VALUES
    mask = {0: {touched: ((0, 1),)}}
    assert _font_slot_proofs(source, authority, request, packet_changes=mask) == {}
    for check in request[0]["checks"]:
        check["start"] = 1
    assert _font_slot_proofs(source, authority, request, packet_changes=mask) == FONT_SLOT_VALUES
    assert _font_slot_proofs(source, authority, request, packet_changes={}) == {}
    assert _font_slot_proofs(source, authority, request, literal_font_options=False) == {}


@pytest.mark.parametrize("key,slot,theme", [
    ("NameAscii", "ascii", "asciiTheme"),
    ("NameOther", "hAnsi", "hAnsiTheme"),
    ("NameFarEast", "eastAsia", "eastAsiaTheme"),
])
def test_effective_font_slot_theme_ambiguity_is_slot_specific_and_can_be_explicitly_overridden(key, slot, theme):
    basic = 'w:eastAsia="Target" w:ascii="Target" w:hAnsi="Target" w:cs="Target"'
    source, authority, request = effective_fixture(
        base_rpr=f'<w:rFonts {basic}/>', child_rpr=f'<w:rFonts w:{slot}="Target" w:{theme}="minorHAnsi"/>',
    )
    assert _font_slot_proofs(source, authority, request) == {
        name: value for name, value in FONT_SLOT_VALUES.items() if name != key
    }
    source, authority, request = effective_fixture(
        base_rpr=f'<w:rFonts {basic} w:{theme}="minorHAnsi"/>',
        child_rpr=f'<w:rFonts w:{slot}="Target"/>',
    )
    assert _font_slot_proofs(source, authority, request) == FONT_SLOT_VALUES
    source, authority, request = effective_fixture(
        base_rpr=f'<w:rFonts {basic}/>', child_rpr=f'<w:rFonts w:{slot}=" Target"/>',
    )
    assert _font_slot_proofs(source, authority, request) == {
        name: value for name, value in FONT_SLOT_VALUES.items() if name != key
    }


@pytest.mark.parametrize("run_rpr,style_rpr", [
    ('<w:rStyle w:val="UnknownCharacterStyle"/>', ""),
    ('<w:lang w:val="zh-CN"/>', ""),
    ('<w:rtl/>', ""),
    ('<w:rFonts w:hint="cs"/>', ""),
    ('<w:position w:val="2"/>', ""),
    ("", '<w:rFonts w:hint="cs"/>'),
    ("", '<w:lang w:val="ja-JP"/>'),
    ("", '<w:rFonts w:ascii="Target"/><w:rFonts w:ascii="Target"/>'),
])
def test_effective_font_slots_unknown_shaping_or_language_context_goes_native(run_rpr, style_rpr):
    source, authority, request = effective_fixture(
        base_rpr='<w:rFonts w:eastAsia="Target" w:ascii="Target" w:hAnsi="Target"/>',
        child_rpr=style_rpr, run_xml=f'<w:r><w:rPr>{run_rpr}</w:rPr><w:t>{TEXT}</w:t></w:r>',
    )
    assert _font_slot_proofs(source, authority, request) == {}


def test_effective_font_partial_mismatch_and_literal_disagreement_remain_native(monkeypatch):
    from apps.wps.control.native_packet_effective import EffectiveContext

    runs = (f'<w:r><w:rPr><w:rFonts w:ascii="Wrong" w:eastAsia="Wrong" w:hAnsi="Wrong"/></w:rPr>'
            f'<w:t>{TEXT[:1]}</w:t></w:r><w:r><w:t>{TEXT[1:]}</w:t></w:r>')
    source, authority, request = effective_fixture(
        base_rpr='<w:rFonts w:eastAsia="Target" w:ascii="Target" w:hAnsi="Target"/>', run_xml=runs,
    )
    assert _font_slot_proofs(source, authority, request) == {}
    monkeypatch.setattr(EffectiveContext, "values", lambda *a: FONT_SLOT_VALUES)
    assert _font_slot_proofs(source, authority, request) == {}
    for check in request[0]["checks"]:
        check["start"] = 1
    assert _font_slot_proofs(source, authority, request) == FONT_SLOT_VALUES


@pytest.mark.parametrize("duplicate", ["id", "default"])
def test_indexed_style_match_preserves_explicit_and_default_ambiguity(duplicate):
    source = package(para(style="Normal" if duplicate == "id" else None))
    extra = (
        "<w:style w:type='paragraph' w:styleId='Normal'><w:name w:val='Normal'/></w:style>"
        if duplicate == "id" else
        "<w:style w:type='paragraph' w:styleId='Other' w:default='1'><w:name w:val='Normal'/></w:style>"
    )
    root = packets.parse(source.replace("</w:styles>", extra + "</w:styles>"))
    bound = packets.body(root).find(packets.w("p"))
    row = SimpleNamespace(style_id="Normal", style_name="Normal")
    if duplicate == "default":
        props = bound.find(packets.w("pPr"))
        if props is not None:
            ref = props.find(packets.w("pStyle"))
            if ref is not None:
                props.remove(ref)
    assert not packets.style_matches(root, bound, row, styles=packets._paragraph_styles(root))
    assert not packets.style_matches(root, bound, row)
