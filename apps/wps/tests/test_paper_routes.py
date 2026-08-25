from __future__ import annotations

from pathlib import Path

from docx import Document
import pytest

from apps.paper import PaperError, PaperService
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


def test_paper_template_detail_route_returns_path_free_authoritative_config() -> None:
    result = dispatch_paper_get(
        "/v1/paper/template",
        {"template_id": "xizheng"},
    )

    assert result["template_id"] == "xizheng"
    assert "source_path" not in result
    assert result["global_settings"]["header"]["even_odd"] is True
    assert "参考文献_条目" in result["style_rules"]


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
