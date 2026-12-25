"""Paper authoritative legacy pipeline must run once; V2 is explicit opt-in."""

from __future__ import annotations

from docx import Document

from apps.paper import PaperService
from apps.paper.recognition.pipeline import recognize_shadow as real_shadow


def _source(path):
    document = Document()
    document.add_paragraph("第一章 绪论")
    document.add_paragraph("研究目的与意义。")
    document.save(path)


def test_default_analyze_never_executes_v2_shadow(tmp_path, monkeypatch):
    source = tmp_path / "paper.docx"
    _source(source)
    def forbidden(*_args, **_kwargs):
        raise AssertionError("shadow must not run in production")

    monkeypatch.setattr("apps.paper.service.recognize_shadow", forbidden)
    result = PaperService().analyze(source, "science_general")
    assert result.paragraph_count == 2
    assert result.nodes[0].type_id == "heading1"


def test_explicit_shadow_opt_in_keeps_same_authoritative_types(tmp_path, monkeypatch):
    source = tmp_path / "paper.docx"
    _source(source)
    calls = []

    def recorded(document, config):
        calls.append(len(document.paragraphs))
        return real_shadow(document, config)

    monkeypatch.setattr("apps.paper.service.recognize_shadow", recorded)
    prod = PaperService().analyze(source, "science_general")
    diagnostic = PaperService(shadow_diagnostics=True).analyze(source, "science_general")
    assert calls == [2]
    assert [(x.type_id, x.label) for x in prod.nodes] == [
        (x.type_id, x.label) for x in diagnostic.nodes
    ]


def test_default_format_skips_shadow_and_preserves_document_text(tmp_path, monkeypatch):
    source = tmp_path / "paper.docx"
    target = tmp_path / "output.docx"
    _source(source)
    monkeypatch.setattr(
        "apps.paper.service.recognize_shadow",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("shadow ran")),
    )
    PaperService().format(source, target, "science_general")
    result = Document(target)
    assert any("研究目的与意义。" in p.text for p in result.paragraphs)
