from __future__ import annotations

import builtins
import logging
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from xml.etree import ElementTree as ET

import pytest
from docx import Document

from docxtool.document import importer as importer_module
from docxtool.document.importing import preflight, relationships
from docxtool.document.importer import DocxImporter
from docxtool.document.style_config import StyleRule
from docxtool.security import DocxIntegrityError


def _rules() -> list[StyleRule]:
    return [StyleRule.default_for_row(index) for index in range(10)]


def test_missing_python_docx_is_wrapped_without_shadowing_builtin_import_error(
    monkeypatch,
) -> None:
    original_import = builtins.__import__

    def blocked_import(name, *args, **kwargs):
        if name == "docx":
            raise builtins.ImportError("python-docx unavailable")
        return original_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", blocked_import)

    with pytest.raises(importer_module.ImportError) as raised:
        DocxImporter().load("missing.docx", _rules())

    assert "请安装 python-docx" in str(raised.value)
    assert isinstance(raised.value.__cause__, builtins.ImportError)


def test_importer_removes_namespaced_null_relationship(tmp_path: Path) -> None:
    source = tmp_path / "source.docx"
    broken = tmp_path / "broken.docx"
    document = Document()
    document.add_paragraph("一、测试标题")
    document.add_paragraph("这是用于验证损坏关系修复的脱敏正文。")
    document.save(source)

    rel_name = "word/_rels/document.xml.rels"
    namespace = "http://schemas.openxmlformats.org/package/2006/relationships"
    with zipfile.ZipFile(source) as input_archive, zipfile.ZipFile(
        broken, "w", zipfile.ZIP_DEFLATED
    ) as output_archive:
        for item in input_archive.infolist():
            data = input_archive.read(item.filename)
            if item.filename == rel_name:
                root = ET.fromstring(data)
                relationship = ET.SubElement(root, f"{{{namespace}}}Relationship")
                relationship.set("Id", "rIdBrokenNull")
                relationship.set(
                    "Type",
                    "http://schemas.openxmlformats.org/officeDocument/2006/relationships/image",
                )
                relationship.set("Target", "../NULL")
                data = ET.tostring(root, encoding="utf-8", xml_declaration=True)
                assert b"ns0:Relationship" in data
            output_archive.writestr(item, data)

    before = set(tmp_path.glob("*.docx"))
    imported = DocxImporter().load(str(broken), _rules())

    assert any("损坏关系修复" in paragraph.text for paragraph in imported.paragraphs)
    assert broken.exists()
    assert set(tmp_path.glob("*.docx")) == before

    with ThreadPoolExecutor(max_workers=4) as executor:
        results = list(executor.map(lambda _: DocxImporter().load(str(broken), _rules()), range(8)))
    assert all(result.paragraphs for result in results)
    assert set(tmp_path.glob("*.docx")) == before


def test_repaired_temporary_file_is_deleted_when_parse_fails(tmp_path: Path, monkeypatch) -> None:
    original = tmp_path / "original.docx"
    valid = tmp_path / "valid.docx"
    Document().save(valid)
    rel_name = "word/_rels/document.xml.rels"
    ns = "http://schemas.openxmlformats.org/package/2006/relationships"
    with zipfile.ZipFile(valid) as incoming, zipfile.ZipFile(original, "w") as outgoing:
        for item in incoming.infolist():
            contents = incoming.read(item)
            if item.filename == rel_name:
                root = ET.fromstring(contents)
                relation = ET.SubElement(root, f"{{{ns}}}Relationship")
                relation.set("Id", "rIdNull")
                relation.set(
                    "Type",
                    "http://schemas.openxmlformats.org/officeDocument/2006/relationships/image",
                )
                relation.set("Target", "../NULL")
                contents = ET.tostring(root, encoding="utf-8", xml_declaration=True)
            outgoing.writestr(item, contents)
    before = original.read_bytes()
    repaired = tmp_path / "temporary-repair.docx"
    repaired.write_bytes(b"not-a-docx")
    monkeypatch.setattr(importer_module, "_repair_broken_rels", lambda _path: str(repaired))

    with pytest.raises(importer_module.ImportError):
        DocxImporter().load(str(original), _rules())

    assert original.read_bytes() == before
    assert not repaired.exists()


def test_preflight_rejects_repair_callback_that_returns_the_original_source(tmp_path):
    original = tmp_path / "private-source.docx"
    original.write_bytes(b"original source")

    def validate(_path):
        raise DocxIntegrityError("MISSING_REL_TARGET", "missing relationship")

    with pytest.raises(preflight.DocumentPhysicalPreflightError, match="DOCUMENT_REPAIR_FAILED"):
        with preflight.prepare_docx(
            original,
            repair_broken_rels_func=lambda _staged: str(original),
            document_validate=validate,
        ):
            pytest.fail("the original source must never become a repair output")

    assert original.read_bytes() == b"original source"


def test_preflight_external_repair_cleanup_failure_logs_without_path(tmp_path, monkeypatch, caplog):
    original = tmp_path / "private-source.docx"
    repaired = tmp_path / "private-repaired.docx"
    original.write_bytes(b"source")
    repaired.write_bytes(b"repaired")

    def validate(path):
        if Path(path) == original:
            raise DocxIntegrityError("MISSING_REL_TARGET", "private relationship")

    real_unlink = Path.unlink

    def fail_external_repair(path, *args, **kwargs):
        if Path(path) == repaired:
            raise PermissionError("private repair path")
        return real_unlink(path, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", fail_external_repair)
    with caplog.at_level(logging.DEBUG, logger="docx_tool.document.import.preflight"):
        with preflight.prepare_docx(
            original,
            repair_broken_rels_func=lambda _staged: str(repaired),
            document_validate=validate,
        ) as prepared:
            assert prepared.path == repaired

    failure = next(
        record for record in caplog.records
        if getattr(record, "event", "") == "document.import.preflight.cleanup.failed"
    )
    assert failure.error_type == "PermissionError"
    assert failure.exception_chain == "PermissionError"
    assert str(original) not in caplog.text
    assert str(repaired) not in caplog.text
    assert "private repair path" not in caplog.text

    monkeypatch.setattr(Path, "unlink", real_unlink)
    repaired.unlink()


def test_relationship_repair_inspection_failure_logs_safe_diagnostic(tmp_path, monkeypatch, caplog):
    original = tmp_path / "private-original.docx"
    original.write_bytes(b"not-a-docx")

    def fail_open(*_args, **_kwargs):
        raise OSError("private archive path")

    monkeypatch.setattr(relationships.zipfile, "ZipFile", fail_open)
    with caplog.at_level(logging.DEBUG, logger="docx_tool"):
        result = relationships.repair_broken_rels(str(original))

    assert result == str(original)
    failure = next(
        record
        for record in caplog.records
        if getattr(record, "event", "") == "document.import.relationship_repair.inspect.failed"
    )
    assert failure.error_type == "OSError"
    assert failure.exception_chain == "OSError"
    assert str(original) not in caplog.text
    assert "private archive path" not in caplog.text
