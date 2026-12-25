"""Large-package regressions for OOXML ZIP streaming rewrites."""
from __future__ import annotations

import hashlib
import os
import warnings
import zipfile
from pathlib import Path

from docxtool.ooxml_package import (
    dedupe_zip_entries,
    sanitize_disallowed_chart_external_relationships,
)


def test_zip_dedupe_streams_large_parts_and_keeps_last_duplicate(tmp_path: Path, monkeypatch):
    package = tmp_path / "duplicate.docx"
    blob = os.urandom(2 * 1024 * 1024)
    with zipfile.ZipFile(package, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.comment = b"docxtool package"
        archive.writestr("word/media/large.bin", blob)
        archive.writestr("word/document.xml", b"old")
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", UserWarning)
            archive.writestr("word/document.xml", b"new")
    original_read = zipfile.ZipFile.read

    def deny_bulk_read(self, *args, **kwargs):
        raise AssertionError("whole-package ZIP member read is forbidden")

    monkeypatch.setattr(zipfile.ZipFile, "read", deny_bulk_read)
    assert dedupe_zip_entries(package)
    monkeypatch.setattr(zipfile.ZipFile, "read", original_read)
    with zipfile.ZipFile(package) as archive:
        assert archive.namelist() == ["word/media/large.bin", "word/document.xml"]
        assert archive.read("word/document.xml") == b"new"
        assert hashlib.sha256(archive.read("word/media/large.bin")).digest() == hashlib.sha256(blob).digest()
        assert archive.comment == b"docxtool package"
    assert not list(tmp_path.glob("*.tmp"))
    assert not dedupe_zip_entries(package)


def test_chart_link_sanitizer_reads_only_modified_xml_parts(tmp_path: Path, monkeypatch):
    package = tmp_path / "chart.docx"
    blob = os.urandom(2 * 1024 * 1024)
    rels = b'''<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
    <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/oleObject"
      Target="file:///outside.xlsx" TargetMode="External"/>
    </Relationships>'''
    chart = b'''<c:chartSpace xmlns:c="http://schemas.openxmlformats.org/drawingml/2006/chart"
    xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">
    <c:chart/><c:externalData r:id="rId1"/></c:chartSpace>'''
    with zipfile.ZipFile(package, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("word/media/big.bin", blob)
        archive.writestr("word/charts/chart1.xml", chart)
        archive.writestr("word/charts/_rels/chart1.xml.rels", rels)
    original_read = zipfile.ZipFile.read
    accessed = []

    def bounded_read(self, name, *args, **kwargs):
        key = name.filename if isinstance(name, zipfile.ZipInfo) else name
        accessed.append(key)
        assert str(key).startswith("word/charts/"), "unrelated ZIP part was eagerly decompressed"
        return original_read(self, name, *args, **kwargs)

    monkeypatch.setattr(zipfile.ZipFile, "read", bounded_read)
    assert sanitize_disallowed_chart_external_relationships(package) == 1
    monkeypatch.setattr(zipfile.ZipFile, "read", original_read)
    assert "word/media/big.bin" not in accessed
    with zipfile.ZipFile(package) as archive:
        assert archive.read("word/media/big.bin") == blob
        assert b"externalData" not in archive.read("word/charts/chart1.xml")
        assert b"rId1" not in archive.read("word/charts/_rels/chart1.xml.rels")
    assert sanitize_disallowed_chart_external_relationships(package) == 0
