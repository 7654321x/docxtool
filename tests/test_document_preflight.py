"""Unified pre-import preparation of DOCX/DOC/WPS and safe repair semantics."""

from __future__ import annotations

import hashlib
import shutil
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

import pytest
from docx import Document

from docxtool.application.formats import (
    ConverterRegistry, DocumentPreflightError, prepare_document,
)
from docxtool.document.engine import export_doc
from docxtool.document.importer import DocxImporter
from docxtool.document.style_config import PageSettings, StyleRule
from docxtool.security import validate_docx_integrity


def _rules():
    return [StyleRule.default_for_row(index) for index in range(24)]


def _with_null_link(source: Path, broken: Path, *, referenced: bool):
    rel = "word/_rels/document.xml.rels"
    relns = "http://schemas.openxmlformats.org/package/2006/relationships"
    with zipfile.ZipFile(source) as reader, zipfile.ZipFile(broken, "w") as writer:
        for item in reader.infolist():
            contents = reader.read(item)
            if item.filename == rel:
                root = ET.fromstring(contents)
                relationship = ET.SubElement(root, f"{{{relns}}}Relationship")
                relationship.set("Id", "rIdBad")
                relationship.set(
                    "Type",
                    "http://schemas.openxmlformats.org/officeDocument/2006/relationships/image",
                )
                relationship.set("Target", "../NULL")
                contents = ET.tostring(root, encoding="utf-8", xml_declaration=True)
            if item.filename == "word/document.xml" and referenced:
                root = ET.fromstring(contents)
                office = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}embed"
                ET.SubElement(root, "missing-image").set(office, "rIdBad")
                contents = ET.tostring(root, encoding="utf-8", xml_declaration=True)
            writer.writestr(item, contents)


def _with_null_picture(source: Path, broken: Path, *, visible: str = "", dangling: bool = False) -> None:
    """Use the current real corpus as source, injecting a controlled broken drawing."""
    from lxml import etree

    w = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    wp = "{http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing}"
    a = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
    pic = "{http://schemas.openxmlformats.org/drawingml/2006/picture}"
    r = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
    package = "{http://schemas.openxmlformats.org/package/2006/relationships}"
    with zipfile.ZipFile(source) as reader, zipfile.ZipFile(broken, "w") as writer:
        for item in reader.infolist():
            data = reader.read(item)
            if item.filename == "word/_rels/document.xml.rels" and not dangling:
                root = etree.fromstring(data)
                etree.SubElement(root, package + "Relationship", Id="rIdAuditNull",
                                 Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/image",
                                 Target="../NULL")
                data = etree.tostring(root, encoding="utf-8", xml_declaration=True)
            elif item.filename == "word/document.xml":
                root = etree.fromstring(data)
                paragraph = next(root.iter(w + "p"))
                run = etree.SubElement(paragraph, w + "r")
                drawing = etree.SubElement(run, w + "drawing")
                inline = etree.SubElement(drawing, wp + "inline")
                etree.SubElement(inline, wp + "extent", cx="0", cy="12700" if visible == "size" else "0")
                info = etree.SubElement(inline, wp + "docPr", id="99", name="EmptyPlaceholder")
                if visible == "alt_text":
                    info.set("descr", "Important chart")
                graphic = etree.SubElement(inline, a + "graphic")
                graphic_data = etree.SubElement(graphic, a + "graphicData",
                                               uri="http://schemas.openxmlformats.org/drawingml/2006/picture")
                picture = etree.SubElement(graphic_data, pic + "pic")
                nv = etree.SubElement(picture, pic + "nvPicPr")
                etree.SubElement(nv, pic + "cNvPr", id="0", name="EmptyPlaceholder")
                etree.SubElement(nv, pic + "cNvPicPr")
                blip_fill = etree.SubElement(picture, pic + "blipFill")
                etree.SubElement(blip_fill, a + "blip", {r + "embed": "rIdAuditNull"})
                shape = etree.SubElement(picture, pic + "spPr")
                etree.SubElement(shape, a + "ext", cx="0", cy="12700" if visible == "size" else "0")
                etree.SubElement(shape, a + "noFill")
                etree.SubElement(etree.SubElement(shape, a + "ln"), a + "noFill")
                data = etree.tostring(root, encoding="utf-8", xml_declaration=True)
            writer.writestr(item, data)


@pytest.mark.parametrize("visible", ["", "size", "alt_text"])
def test_only_provably_empty_dangling_picture_can_be_repaired(tmp_path, caplog, visible):
    import logging

    source, broken = tmp_path / "standalone.docx", tmp_path / "dangling.docx"
    document = Document()
    document.add_paragraph("原始文本不变。")
    document.save(source)
    _with_null_picture(source, broken, visible=visible, dangling=True)
    original = broken.read_bytes()
    if visible:
        with pytest.raises(DocumentPreflightError, match="DOCUMENT_REPAIR_REFERENCED_PART"):
            with prepare_document(broken):
                pytest.fail("visible/labelled drawing must not be removed")
    else:
        with caplog.at_level(logging.INFO, logger="docx_tool"):
            with prepare_document(broken) as prepared:
                assert prepared.actions == ("dangling-invisible-drawing",)
                assert validate_docx_integrity(prepared.working_docx_path).ok
                output = Document(prepared.working_docx_path)
                assert [p.text for p in output.paragraphs] == ["原始文本不变。"]
                assert not output._element.xpath(".//w:drawing")
        log = next(row for row in caplog.records
                   if getattr(row, "event", "") == "document.import.preflight.empty_placeholder")
        assert log.structure_node_count == 1
        assert str(broken) not in caplog.text and "rIdAuditNull" not in caplog.text
    assert broken.read_bytes() == original


@pytest.mark.parametrize("reference", ["settings", "unreferenced", "foreign_node"])
def test_external_template_is_detached_without_opening_target(tmp_path, monkeypatch, caplog, reference):
    import builtins
    import io
    import logging
    import os
    import socket
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    source, target = tmp_path / "with-template.docx", tmp_path / "template-never-open.dotx"
    target.write_bytes(b"test target not part of supplied document")
    doc = Document()
    doc.add_paragraph("保留原文。")
    rel_type = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/attachedTemplate"
    rid = doc.part._settings_part.relate_to(target.as_uri(), rel_type, is_external=True)
    if reference != "unreferenced":
        node = OxmlElement("w:attachedTemplate" if reference == "settings" else "w:other")
        node.set(qn("r:id"), rid)
        doc.settings._element.append(node)
    doc.save(source)
    previous = source.read_bytes()
    accesses = []

    def guard(function):
        def check(path, *args, **kwargs):
            if isinstance(path, (str, os.PathLike)) and os.fspath(path) in {str(target), target.as_uri()}:
                accesses.append("file")
                raise AssertionError("template must not be probed")
            return function(path, *args, **kwargs)
        return check

    def no_connect(*args, **kwargs):
        accesses.append("network")
        raise AssertionError("template must not be followed")

    with monkeypatch.context() as no_follow:
        no_follow.setattr(builtins, "open", guard(builtins.open))
        no_follow.setattr(io, "open", guard(io.open))
        no_follow.setattr(os, "stat", guard(os.stat))
        no_follow.setattr(socket.socket, "connect", no_connect)
        if reference == "foreign_node":
            with pytest.raises(DocumentPreflightError, match="DOCUMENT_REPAIR_UNSAFE_EXTERNAL_PART"):
                with prepare_document(source):
                    pytest.fail("non-template ID use must remain rejected")
        else:
            with caplog.at_level(logging.INFO, logger="docx_tool"):
                with prepare_document(source) as prepared:
                    assert prepared.actions == ("external-template-detached",)
                    copy = prepared.working_docx_path
                    assert validate_docx_integrity(copy).ok
                    assert Document(copy).paragraphs[0].text == "保留原文。"
                    with zipfile.ZipFile(source) as before, zipfile.ZipFile(copy) as after:
                        assert {name for name in before.namelist() if before.read(name) != after.read(name)} == (
                            {"word/_rels/settings.xml.rels", "word/settings.xml"} if reference == "settings"
                            else {"word/_rels/settings.xml.rels"}
                        )
            event = next(row for row in caplog.records
                         if getattr(row, "event", "") == "document.import.preflight.external_template")
            assert event.structure_node_count == 1 and str(target) not in caplog.text
    assert not accesses and source.read_bytes() == previous


def test_safe_unreferenced_repair_round_trips_and_cleans_temp(tmp_path):
    clean, broken = tmp_path / "clean.docx", tmp_path / "broken.docx"
    document = Document()
    document.add_paragraph("关于基层工作的报告")
    document.add_paragraph("现将有关情况报告如下，请研究办理。")
    document.save(clean)
    _with_null_link(clean, broken, referenced=False)
    before = hashlib.sha256(broken.read_bytes()).digest()

    with prepare_document(broken) as prepared:
        assert prepared.repaired and not prepared.converted
        assert prepared.working_docx_path != broken
        assert prepared.working_docx_path.exists()
        validate_docx_integrity(prepared.working_docx_path)
        working = prepared.working_docx_path
    assert not working.exists()
    assert hashlib.sha256(broken.read_bytes()).digest() == before

    data = DocxImporter().load(str(broken), _rules())
    assert data.source_document is not None
    output = tmp_path / "output.docx"
    export_doc(data, _rules(), PageSettings(), str(output))
    assert validate_docx_integrity(output).ok
    assert "有关情况" in "".join(p.text for p in Document(output).paragraphs)
    assert hashlib.sha256(broken.read_bytes()).digest() == before


def test_referenced_missing_image_never_silently_removed(tmp_path):
    source = tmp_path / "source.docx"
    broken = tmp_path / "broken.docx"
    Document().save(source)
    _with_null_link(source, broken, referenced=True)
    original = hashlib.sha256(broken.read_bytes()).hexdigest()
    with pytest.raises(DocumentPreflightError) as raised:
        with prepare_document(broken):
            pytest.fail("Unsafe repair was accepted")
    assert raised.value.code == "DOCUMENT_REPAIR_REFERENCED_PART"
    assert hashlib.sha256(broken.read_bytes()).hexdigest() == original
    with pytest.raises(Exception, match="DOCUMENT_REPAIR_REFERENCED_PART"):
        DocxImporter().load(str(broken), _rules())


def test_valid_preflight_preserves_downstream_exception(tmp_path):
    source = tmp_path / "valid.docx"
    Document().save(source)
    with pytest.raises(RuntimeError, match="RENDER_FAILED"):
        with prepare_document(source):
            raise RuntimeError("RENDER_FAILED")


def test_real_test2_01_invisible_broken_picture_is_repaired_without_text_loss(tmp_path):
    from lxml import etree

    path = Path("test_docx/test2/initial/01-local-fixture.docx")
    if not path.exists():
        pytest.skip("Local test2 corpus missing")
    original_sha = hashlib.sha256(path.read_bytes()).hexdigest()
    broken = tmp_path / "invisible-broken.docx"
    _with_null_picture(path, broken)
    with zipfile.ZipFile(path) as source_zip:
        original_xml = etree.fromstring(source_zip.read("word/document.xml"))
    text_tag = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}t"
    original_runs = [node.text or "" for node in original_xml.iter(text_tag)]

    with prepare_document(broken) as prepared:
        assert prepared.repaired is True
        assert prepared.original_path == broken.resolve()
        assert "null-relationship-repaired" in prepared.actions
        assert validate_docx_integrity(prepared.working_docx_path).ok
        with zipfile.ZipFile(prepared.working_docx_path) as archive:
            assert not any(name.startswith("word/media/") for name in archive.namelist())
            fixed = etree.fromstring(archive.read("word/document.xml"))
            fixed_runs = [node.text or "" for node in fixed.iter(text_tag)]
            assert len(list(fixed.iter(
                "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}drawing"
            ))) == 0
        assert fixed_runs == original_runs
        Document(prepared.working_docx_path)

    assert hashlib.sha256(path.read_bytes()).hexdigest() == original_sha
    # Exercise the real smart/structural round-trip, including the native
    # body-list context; default legacy rules are not the batch user's
    # numbering configuration.
    rules = StyleRule.from_config()
    features = {
        "processing": {"strategy": "structural"},
        "numbering": {"enabled": True, "mode": "safe"},
    }
    doc_data = DocxImporter().load(str(broken), rules, features=features)
    output = tmp_path / "test2-repaired-output.docx"
    export_doc(doc_data, rules, PageSettings.from_config(), str(output))
    assert validate_docx_integrity(output).ok
    # Real fixture regression: the rendered Docxtool Body style must not
    # suppress BODY evidence for a native-numbered mixed list at index 19.
    reopened = DocxImporter().load(str(output), rules, features=features)
    assert reopened.paragraphs[19].type_id == "body"
    assert reopened.paragraphs[20].type_id == "body"
    assert len(reopened.paragraphs) == len(doc_data.paragraphs)


@pytest.mark.parametrize("modify", ["size", "alt_text"])
def test_nonempty_broken_picture_remains_rejected(tmp_path, modify):
    original = Path("test_docx/test2/initial/01-local-fixture.docx")
    if not original.exists():
        pytest.skip("Local test2 corpus missing")
    broken = tmp_path / "visible-broken.docx"
    _with_null_picture(original, broken, visible=modify)
    with pytest.raises(DocumentPreflightError) as raised:
        with prepare_document(broken):
            pytest.fail("A potentially visible or described picture was removed")
    assert raised.value.code == "DOCUMENT_REPAIR_REFERENCED_PART"


def test_doc_wps_converter_requires_explicit_capability_and_scope(tmp_path):
    proper = tmp_path / "original.docx"
    d = Document()
    d.add_paragraph("转换能力隔离测试")
    d.save(proper)
    for extension in (".doc", ".wps"):
        legacy = tmp_path / ("legacy" + extension)
        shutil.copyfile(proper, legacy)
        with pytest.raises(DocumentPreflightError) as missing:
            with prepare_document(legacy, host="web"):
                pass
        assert missing.value.code == "DOCUMENT_CONVERTER_UNAVAILABLE"

        registry = ConverterRegistry()
        registry.register("wps", extension.lstrip("."), lambda src, dst: shutil.copyfile(src, dst) and dst)
        with prepare_document(legacy, host="wps", converters=registry) as prepared:
            assert prepared.converted and prepared.working_docx_path.exists()
            assert prepared.source_format == extension.lstrip(".")
            assert prepared.working_docx_path != legacy
            worked = prepared.working_docx_path
        assert not worked.exists()
        assert legacy.exists()


def test_normal_docx_preflight_does_not_modify_or_copy_source(tmp_path):
    source = tmp_path / "source.docx"
    Document().save(source)
    with prepare_document(source) as prepared:
        assert prepared.working_docx_path == source.resolve()
        assert not prepared.repaired
        assert not prepared.converted
        assert prepared.original_sha256 == prepared.working_sha256


def test_bad_zip_fails_closed(tmp_path):
    corrupt = tmp_path / "invalid.docx"
    corrupt.write_bytes(b"not-an-office-document")
    with pytest.raises(DocumentPreflightError) as raised:
        with prepare_document(corrupt):
            pytest.fail("Invalid DOCX accepted")
    assert raised.value.code == "DOCUMENT_DOCX_INVALID"


def test_orphan_xml_relationship_is_reported_as_referenced_part(tmp_path):
    valid = tmp_path / "valid.docx"
    broken = tmp_path / "orphan.docx"
    Document().save(valid)
    with zipfile.ZipFile(valid) as reader, zipfile.ZipFile(broken, "w") as writer:
        for item in reader.infolist():
            data = reader.read(item)
            if item.filename == "word/document.xml":
                root = ET.fromstring(data)
                office = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}embed"
                ET.SubElement(root, "orphan-image").set(office, "rIdNeverExisted")
                data = ET.tostring(root, encoding="utf-8", xml_declaration=True)
            writer.writestr(item, data)
    with pytest.raises(DocumentPreflightError) as error:
        with prepare_document(broken):
            pytest.fail("Orphaned XML relationship accepted")
    assert error.value.code == "DOCUMENT_REPAIR_REFERENCED_PART"
