from __future__ import annotations

from pathlib import Path

from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
import pytest

from apps.paper import PaperAnalysis, PaperError, PaperNodeKind, PaperService
from apps.paper.core.models import DocumentData, ParagraphData
from apps.paper.engine.docx_reader import read_docx
from apps.paper.profile_store import PaperProfileStore
from apps.paper.templates import template_mapping
from apps.wps.control.paper_routes import dispatch_paper_get, dispatch_paper_post


def _host_snapshot(texts: list[str]) -> dict:
    return {
        "schema_version": "host-snapshot-v1",
        "integration_contract_version": "integration-contract-v1",
        "snapshot_id": "paper-bind-snapshot",
        "document_identity": "paper-bind-document",
        "document_revision": "paper-bind-revision",
        "host": {"kind": "wps", "platform": "windows"},
        "host_type": "wps",
        "text_contract_version": "host-text-v1",
        "offset_encoding": "utf16_code_unit",
        "paragraphs": [
            {
                "host_paragraph_id": f"main:{index:06d}",
                "host_paragraph_index": index,
                "story_id": "main",
                "story_type": "main",
                "story_paragraph_index": index,
                "section_index": 0,
                "is_in_table": False,
                "raw_text": text,
            }
            for index, text in enumerate(texts)
        ],
    }


@pytest.fixture
def paper_bridge(tmp_path, monkeypatch):
    """Real Control command queue and profile store; no live WPS, user data or network."""
    from types import SimpleNamespace
    from unittest.mock import Mock

    from apps.wps.control import server

    monkeypatch.setattr(server, "configure_wps_logging", lambda root: root / "logs")
    runtime = SimpleNamespace(
        profile_owner=lambda: "paper-user",
        prepare_local_format=lambda *args, **kwargs: {"allowed": True, **server.load_active_format_profile()},
        relay_document=lambda document, kind: document,
    )
    store = PaperProfileStore(tmp_path / "paper_profiles.db")
    service = Mock(wraps=PaperService())
    app = server.WpsControlApplication(
        tmp_path, "test-token", runtime, paper_service=service,
        format_profile_store=object(), paper_profile_store=store,
    )
    bridge = app.host_bridge
    generation = bridge.register_host("paper-host")["host_generation"]
    bridge.publish_state("paper-host", generation, {"host_ready": True, "status": "READY"})

    def send(command, **fields):
        app.dispatch_bridge("/v1/bridge/command", {
            "command": command, "pane_instance_id": "paper-pane", "host_generation": generation,
            "request_id": "paper-request", "paper_template_id": "xizheng", **fields,
        })
        return app.dispatch_bridge("/v1/bridge/host/wait", {
            "host_context_id": "paper-host", "host_generation": generation, "timeout_seconds": 1,
        })["command"]

    return app, store, service, send


@pytest.mark.parametrize("command", ["paper_preview", "paper_apply"])
@pytest.mark.parametrize("fields", [
    {},
    {"paper_profile_id": "", "paper_profile_revision": 0},
    {"paper_profile_id": "system:xizheng", "paper_profile_revision": 0},
    {"paper_profile_id": "paper_0123456789abcdef", "paper_profile_revision": 7},
])
def test_paper_bridge_keeps_selected_profile_and_legacy_template_commands(paper_bridge, command, fields):
    _, _, _, send = paper_bridge
    received = send(command, **fields)
    assert received["paper_template_id"] == "xizheng"
    assert received.get("paper_profile_id", "") == fields.get("paper_profile_id", "")
    assert received.get("paper_profile_revision", 0) == fields.get("paper_profile_revision", 0)
    if not fields:
        assert "paper_profile_id" not in received
        assert "paper_profile_revision" not in received


@pytest.mark.parametrize("fields,code", [
    ({"paper_profile_id": 123}, "PAPER_PROFILE_REQUIRED"),
    ({"paper_profile_id": " ", "paper_profile_revision": 0}, "PAPER_PROFILE_REQUIRED"),
    ({"paper_profile_revision": 7}, "PAPER_PROFILE_REQUIRED"),
    ({"paper_profile_id": "paper_1", "paper_profile_revision": False}, "PAPER_PROFILE_REVISION_INVALID"),
    ({"paper_profile_id": "paper_1", "paper_profile_revision": -1}, "PAPER_PROFILE_REVISION_INVALID"),
])
def test_invalid_paper_profile_does_not_consume_the_command_slot(paper_bridge, fields, code):
    from apps.wps.control.host_bridge import HostBridgeError

    app, _, _, send = paper_bridge
    with pytest.raises(HostBridgeError, match=code):
        send("paper_apply", **fields)
    assert not app._authorized_requests
    assert send("paper_apply", paper_profile_id="system:xizheng", paper_profile_revision=0)["command"] == "paper_apply"


@pytest.mark.parametrize("command,route", [
    ("paper_preview", "/v1/paper/analyze"),
    ("paper_apply", "/v1/paper/prepare"),
])
@pytest.mark.parametrize("changed", [False, True])
def test_paper_profile_from_bridge_controls_analysis_and_prepared_docx(
    tmp_path, paper_bridge, command, route, changed,
):
    app, store, service, send = paper_bridge
    source = tmp_path / "paper.docx"
    doc = Document()
    doc.add_paragraph("第一章 研究背景")
    doc.add_paragraph("正文内容。")
    doc.save(source)
    original = source.read_bytes()
    config = template_mapping("xizheng")
    config["style_rules"]["正文_段落"]["properties"]["line_spacing"] = 2.0
    saved = store.create("paper-user", "自定义行距", config)
    received = send(command, paper_profile_id=saved["profile_id"], paper_profile_revision=saved["revision"])
    body = {
        "source_path": str(source), "template_id": received["paper_template_id"],
        "paper_profile_id": received.get("paper_profile_id", ""),
        "paper_profile_revision": received.get("paper_profile_revision", 0),
    }
    request_id = received["request_id"]
    if changed:
        store.update("paper-user", saved["profile_id"], "已更新", config, saved["revision"])
        with pytest.raises(PaperError, match="PAPER_PROFILE_CHANGED"):
            app.dispatch(route, body, request_id)
        service.analyze.assert_not_called()
        service.format.assert_not_called()
        assert source.read_bytes() == original
        assert not app.transactions.journal_path.exists()
        return

    result = app.dispatch(route, body, request_id)
    assert result["paper_profile_id"] == saved["profile_id"]
    assert result["paper_profile_revision"] == saved["revision"]
    entry = service.format if command == "paper_apply" else service.analyze
    entry.assert_called_once()
    effective = entry.call_args.kwargs["config"]
    assert effective.style_rules["正文_段落"].properties["line_spacing"] == 2.0
    if command == "paper_apply":
        op = app.transactions.get(result["operation_id"], request_id)
        output = Document(op.temporary_path)
        body_paragraph = next(p for p in output.paragraphs if p.text == "正文内容。")
        assert body_paragraph.paragraph_format.line_spacing == 2.0
        app.transactions.rollback(result["operation_id"], request_id=request_id)
    assert source.read_bytes() == original


def test_paper_template_detail_route_returns_path_free_authoritative_config() -> None:
    result = dispatch_paper_get(
        "/v1/paper/template",
        {"template_id": "xizheng"},
    )

    assert result["template_id"] == "xizheng"
    assert "source_path" not in result
    assert result["global_settings"]["header"]["even_odd"] is True
    assert "参考文献_条目" in result["style_rules"]
    body_rule = next(rule for rule in result["flow_rules"] if rule["start_node"] == "一级标题")
    assert body_rule["alternate_start_nodes"] == ["引言_标题"]


def test_paper_template_detail_route_requires_a_template_id() -> None:
    with pytest.raises(PaperError, match="PAPER_TEMPLATE_REQUIRED"):
        dispatch_paper_get("/v1/paper/template", {})


def test_paper_profile_routes_copy_and_update_a_validated_template(tmp_path: Path) -> None:
    store = PaperProfileStore(tmp_path / "paper_profiles.db")
    dispatch_paper_post(
        PaperService(),
        "/v1/paper/profiles/initialize",
        {},
        profile_store=store,
        owner_id="paper-user",
    )
    result = dispatch_paper_post(
        PaperService(),
        "/v1/paper/profiles/create",
        {"name": "本地论文模板", "format_config": template_mapping("xizheng")},
        profile_store=store,
        owner_id="paper-user",
    )
    saved = result["saved_profile"]
    assert saved["revision"] == 1
    detail = dispatch_paper_get(
        "/v1/paper/profiles/detail",
        {"profile_id": saved["profile_id"]},
        profile_store=store,
        owner_id="paper-user",
    )
    assert detail["profile"]["format_config"]["template_id"] == "xizheng"

    selected = dispatch_paper_post(
        PaperService(),
        "/v1/paper/profiles/select",
        {"profile_id": saved["profile_id"]},
        profile_store=store,
        owner_id="paper-user",
    )
    assert selected["active_profile_id"] == saved["profile_id"]


def test_paper_analyze_rejects_stale_profile_revision(tmp_path: Path) -> None:
    source = tmp_path / "paper-source.docx"
    document = Document()
    document.add_paragraph("正文段落")
    document.save(source)
    store = PaperProfileStore(tmp_path / "paper_profiles.db")
    created = store.create("paper-user", "本地模板", template_mapping("xizheng"))

    with pytest.raises(PaperError, match="PAPER_PROFILE_CHANGED"):
        dispatch_paper_post(
            PaperService(),
            "/v1/paper/analyze",
            {
                "source_path": str(source),
                "template_id": "xizheng",
                "paper_profile_id": created["profile_id"],
                "paper_profile_revision": created["revision"] + 1,
            },
            profile_store=store,
            owner_id="paper-user",
        )


def test_paper_bind_route_rejects_stale_host_id_without_changing_public_errors(tmp_path, monkeypatch):
    from dataclasses import replace
    import apps.wps.control.paper_routes as routes

    path = tmp_path / "host-id.docx"
    doc = Document()
    doc.add_paragraph("唯一正文")
    doc.save(path)
    original = routes.bind_physical_paragraphs

    def tampered(*args, **kwargs):
        bindings = original(*args, **kwargs)
        return (replace(bindings[0], host_paragraph_id="other:stale"),)

    monkeypatch.setattr(routes, "bind_physical_paragraphs", tampered)
    with pytest.raises(PaperError, match="PAPER_BINDING_FAILED"):
        routes.dispatch_paper_post(
            PaperService(), "/v1/paper/bind",
            {"source_path": str(path), "host_snapshot": _host_snapshot(["唯一正文"])}
        )


def test_paper_bind_route_uses_host_neutral_physical_binding(tmp_path: Path) -> None:
    source = tmp_path / "paper-source.docx"
    document = Document()
    document.add_paragraph("源文档第一段")
    document.add_paragraph("源文档第二段")
    document.save(source)

    result = dispatch_paper_post(
        PaperService(),
        "/v1/paper/bind",
        {
            "source_path": str(source),
            "host_snapshot": _host_snapshot(
                ["当前文档前置段落", "源文档第一段", "源文档第二段"]
            ),
        },
    )

    bindings = result["physical_paragraphs"]
    assert result["source_paragraph_count"] == 2
    assert result["matched_count"] == 2
    assert result["unresolved_count"] == 0
    assert result["matched_count"] + result["unresolved_count"] == result["source_paragraph_count"]
    assert [item["source_physical_paragraph_index"] for item in bindings] == [0, 1]
    assert [item["host_paragraph_index"] for item in bindings] == [1, 2]
    assert all(item["status"] == "matched_unique" for item in bindings)


def test_paper_bind_route_uses_raw_text_before_heading_normalization(tmp_path: Path) -> None:
    source = tmp_path / "paper-numbered-source.docx"
    document = Document()
    document.add_paragraph("第一章 研究背景")
    document.save(source)

    result = dispatch_paper_post(
        PaperService(),
        "/v1/paper/bind",
        {
            "source_path": str(source),
            "host_snapshot": _host_snapshot(["第一章 研究背景"]),
        },
    )

    binding = result["physical_paragraphs"][0]
    assert binding["status"] == "matched_unique"
    assert binding["host_paragraph_index"] == 0


def test_paper_bind_route_counts_unmatched_physical_paragraph_as_unresolved(tmp_path: Path) -> None:
    source = tmp_path / "paper-unmatched-source.docx"
    document = Document()
    document.add_paragraph("A")
    document.save(source)

    result = dispatch_paper_post(
        PaperService(),
        "/v1/paper/bind",
        {
            "source_path": str(source),
            "host_snapshot": _host_snapshot(["B"]),
        },
    )

    assert result["matched_count"] == 0
    assert result["unresolved_count"] == 1
    assert result["matched_count"] + result["unresolved_count"] == result["source_paragraph_count"]
    assert result["physical_paragraphs"][0]["status"] == "unmatched"


def test_paper_bind_route_counts_ambiguous_physical_paragraph_as_unresolved(tmp_path: Path) -> None:
    source = tmp_path / "paper-ambiguous-source.docx"
    document = Document()
    document.add_paragraph("A")
    document.save(source)

    result = dispatch_paper_post(
        PaperService(),
        "/v1/paper/bind",
        {
            "source_path": str(source),
            "host_snapshot": _host_snapshot(["A", "A"]),
        },
    )

    assert result["matched_count"] == 0
    assert result["unresolved_count"] == 1
    assert result["matched_count"] + result["unresolved_count"] == result["source_paragraph_count"]
    binding = result["physical_paragraphs"][0]
    assert binding["status"] == "ambiguous"
    assert binding["candidate_host_paragraph_indexes"] == [0, 1]


def test_paper_bind_route_counts_canonical_match_as_matched_review(tmp_path: Path) -> None:
    source = tmp_path / "paper-review-source.docx"
    document = Document()
    document.add_paragraph("正文\u00a0内容")
    document.save(source)

    result = dispatch_paper_post(
        PaperService(),
        "/v1/paper/bind",
        {
            "source_path": str(source),
            "host_snapshot": _host_snapshot(["正文 内容"]),
        },
    )

    assert result["matched_count"] == 1
    assert result["unresolved_count"] == 0
    assert result["matched_count"] + result["unresolved_count"] == result["source_paragraph_count"]
    assert result["physical_paragraphs"][0]["status"] == "matched_review"


def test_paper_bind_route_uses_visible_text_for_leading_space_and_footnote_reference(
    tmp_path: Path,
) -> None:
    source = tmp_path / "paper-visible-text-source.docx"
    document = Document()
    document.add_paragraph()
    document.add_paragraph("摘要")
    leading_space = document.add_paragraph()
    leading_space.add_run(" 前导")
    leading_space.add_run().add_tab()
    leading_space.add_run("空格")
    leading_space.add_run().add_break()
    leading_space.add_run("段落")
    paragraph = document.add_paragraph()
    paragraph.add_run("含脚注引用")
    footnote_reference = OxmlElement("w:footnoteReference")
    footnote_reference.set(qn("w:id"), "1")
    paragraph.add_run()._r.append(footnote_reference)
    paragraph.add_run("的正文")
    document.save(source)

    reader_document = read_docx(source)
    assert reader_document.paragraphs[2].meta["raw_text"] == "前导\t空格\n段落"
    assert reader_document.paragraphs[3].meta["raw_text"] == "含脚注引用[1]的正文"
    assert reader_document.paragraphs[2].meta["binding_raw_text"] == " 前导\t空格\v段落"
    assert reader_document.paragraphs[3].meta["binding_raw_text"] == "含脚注引用的正文"

    result = dispatch_paper_post(
        PaperService(),
        "/v1/paper/bind",
        {
            "source_path": str(source),
            "host_snapshot": _host_snapshot([
                "",
                "摘要",
                " 前导\t空格\v段落",
                "含脚注引用的正文",
            ]),
        },
    )

    bindings = result["physical_paragraphs"]
    assert [item["source_physical_paragraph_index"] for item in bindings] == [0, 1, 2, 3]
    assert [item["host_paragraph_index"] for item in bindings] == [0, 1, 2, 3]
    assert [item["status"] for item in bindings] == ["matched_unique"] * 4
    assert [item["source_is_blank"] for item in bindings] == [True, False, False, False]


def test_paper_bind_route_requires_a_host_snapshot(tmp_path: Path) -> None:
    source = tmp_path / "paper-source.docx"
    Document().save(source)

    with pytest.raises(PaperError, match="PAPER_HOST_SNAPSHOT_REQUIRED"):
        dispatch_paper_post(
            PaperService(),
            "/v1/paper/bind",
            {"source_path": str(source)},
        )


def test_paper_bind_route_reports_invalid_docx_with_stable_error(tmp_path: Path) -> None:
    source = tmp_path / "invalid-paper.docx"
    source.write_bytes(b"not a docx")

    with pytest.raises(PaperError, match="PAPER_IMPORT_FAILED"):
        dispatch_paper_post(
            PaperService(),
            "/v1/paper/bind",
            {
                "source_path": str(source),
                "host_snapshot": _host_snapshot([]),
            },
        )


def test_paper_analyze_route_exposes_exact_type_id_alongside_coarse_kind() -> None:
    document = DocumentData(
        paragraphs=[
            ParagraphData(id=type_id, text=type_id, type_id=type_id)
            for type_id in (
                "introduction",
                "originality_statement",
                "authorization",
                "references_category",
                "appendix_subheading",
            )
        ]
    )
    nodes = tuple(PaperService._build_nodes(document))
    analysis = PaperAnalysis(
        template_id="xizheng",
        template_version="1.0",
        paragraph_count=len(nodes),
        nodes=nodes,
    )

    class StubPaperService:
        def analyze(self, *_args, **_kwargs):
            return analysis

    result = dispatch_paper_post(
        StubPaperService(),
        "/v1/paper/analyze",
        {"source_path": "C:/paper.docx", "template_id": "xizheng"},
    )

    assert [(node["kind"], node["type_id"]) for node in result["nodes"]] == [
        (PaperNodeKind.BODY.value, "introduction"),
        (PaperNodeKind.BODY.value, "originality_statement"),
        (PaperNodeKind.BODY.value, "authorization"),
        (PaperNodeKind.REFERENCES.value, "references_category"),
        (PaperNodeKind.APPENDIX.value, "appendix_subheading"),
    ]
    assert [node["confidence"] for node in result["nodes"]] == [1.0, 1.0, 1.0, 1.0, 1.0]
