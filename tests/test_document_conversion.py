"""Input conversion boundary: no implicit converter and no original overwrite."""

from __future__ import annotations

from pathlib import Path

from docx import Document
import pytest

from docxtool.application.conversion import (ConverterRegistry, DocumentConversionError, normalize_to_docx)


def _sample_docx(path: Path):
    document = Document()
    document.add_paragraph("保留用户原始正文")
    document.save(path)


def test_existing_docx_is_validated_and_not_rewritten(tmp_path):
    source = tmp_path / "input.docx"
    _sample_docx(source)
    before = source.read_bytes()

    result = normalize_to_docx(source)

    assert not result.converted
    assert result.docx_path == source
    assert result.source_sha256 == result.docx_sha256
    assert source.read_bytes() == before


def test_legacy_format_requires_an_explicit_host_converter(tmp_path):
    source = tmp_path / "old.wps"
    source.write_bytes(b"Host-owned source bytes")
    with pytest.raises(DocumentConversionError, match="DOCUMENT_CONVERTER_UNAVAILABLE"):
        normalize_to_docx(source, destination=tmp_path / "old.docx")
    assert source.read_bytes() == b"Host-owned source bytes"


def test_valid_converted_output_preserves_source(tmp_path):
    source = tmp_path / "old.doc"
    source.write_bytes(b"source bytes")
    target = tmp_path / "temporary.docx"

    def host_converter(original, output):
        assert original == source
        _sample_docx(output)
        return output

    result = normalize_to_docx(source, destination=target, converter=host_converter)
    assert result.converted
    assert result.docx_path == target
    assert result.source_sha256 != result.docx_sha256
    assert source.read_bytes() == b"source bytes"


def test_partial_and_invalid_outputs_are_removed_not_reported_as_success(tmp_path):
    source = tmp_path / "old.doc"
    source.write_bytes(b"original")
    target = tmp_path / "temporary.docx"

    def bad_converter(original, output):
        output.write_bytes(b"broken DOCX")
        return output

    with pytest.raises(DocumentConversionError, match="DOCUMENT_CONVERSION_FAILED"):
        normalize_to_docx(source, destination=target, converter=bad_converter)
    assert not target.exists()
    assert source.read_bytes() == b"original"


def test_source_mutation_fails_and_removes_converted_output(tmp_path):
    source = tmp_path / "old.wps"
    source.write_bytes(b"original")
    target = tmp_path / "temporary.docx"

    def altering_converter(original, output):
        _sample_docx(output)
        original.write_bytes(b"changed!")

    with pytest.raises(DocumentConversionError, match="DOCUMENT_SOURCE_CHANGED"):
        normalize_to_docx(source, destination=target, converter=altering_converter)
    assert not target.exists()


def test_converter_registry_does_not_make_legacy_formats_implicitly_available(tmp_path):
    registry = ConverterRegistry()
    source = tmp_path / "old.wps"
    source.write_bytes(b"old original")
    target = tmp_path / "new.docx"
    assert not registry.available("web", "wps")
    with pytest.raises(DocumentConversionError, match="DOCUMENT_CONVERTER_UNAVAILABLE"):
        registry.normalize(source, host="web", destination=target)
    assert not target.exists()

    def converter(original, output):
        assert original.read_bytes() == b"old original"
        _sample_docx(output)
        return output

    registry.register("wps", "wps", converter)
    assert registry.available("wps", "wps")
    assert not registry.available("web", "wps")
    with pytest.raises(DocumentConversionError, match="DOCUMENT_CAPABILITY_DUPLICATE"):
        registry.register("wps", "wps", converter)
    with pytest.raises(DocumentConversionError, match="DOCUMENT_CONVERTER_UNAVAILABLE"):
        registry.normalize(source, host="web", destination=target)
    result = registry.normalize(source, host="wps", destination=target)
    assert result.converted and result.docx_path.is_file()
    assert source.read_bytes() == b"old original"


def test_converter_registry_rejects_unknown_host_or_extension():
    registry = ConverterRegistry()
    with pytest.raises(DocumentConversionError, match="DOCUMENT_CAPABILITY_INVALID"):
        registry.register("shell", "wps", lambda *_: None)
    with pytest.raises(DocumentConversionError, match="DOCUMENT_CAPABILITY_INVALID"):
        registry.register("web", "pdf", lambda *_: None)


def test_existing_destination_and_unsupported_formats_fail_closed(tmp_path):
    source = tmp_path / "old.wps"
    source.write_bytes(b"original")
    target = tmp_path / "target.docx"
    _sample_docx(target)
    before = target.read_bytes()
    invoked = []

    with pytest.raises(DocumentConversionError, match="DOCUMENT_CONVERSION_TARGET_INVALID"):
        normalize_to_docx(source, destination=target, converter=lambda *_: invoked.append(True))
    assert not invoked and target.read_bytes() == before

    pdf = tmp_path / "document.pdf"
    pdf.write_bytes(b"%PDF-1.4")
    with pytest.raises(DocumentConversionError, match="DOCUMENT_FORMAT_UNSUPPORTED"):
        normalize_to_docx(pdf)

def test_converter_race_preserves_competing_target(tmp_path):
    source = tmp_path / "old.wps"
    source.write_bytes(b"original")
    destination = tmp_path / "output.docx"
    competing = b"created by a different owner"

    def competing_converter(original, staging):
        assert staging != destination
        assert staging.parent != destination.parent
        _sample_docx(staging)
        destination.write_bytes(competing)
        return staging

    with pytest.raises(DocumentConversionError, match="DOCUMENT_CONVERSION_TARGET_INVALID"):
        normalize_to_docx(source, destination=destination, converter=competing_converter)
    assert destination.read_bytes() == competing
    assert source.read_bytes() == b"original"
    assert not list(tmp_path.glob(".docxtool-convert-*"))


def test_converter_cannot_publish_symlink_or_source_hardlink(tmp_path):
    source = tmp_path / "old.doc"
    source.write_bytes(b"original")
    destination = tmp_path / "result.docx"

    def linked_converter(original, staging):
        import os
        os.link(str(original), str(staging))
        return staging

    with pytest.raises(DocumentConversionError, match="DOCUMENT_CONVERSION_TARGET_INVALID"):
        normalize_to_docx(source, destination=destination, converter=linked_converter)
    assert not destination.exists()
    assert source.read_bytes() == b"original"


def test_converter_validation_failure_does_not_delete_foreign_output(tmp_path):
    source = tmp_path / "old.doc"
    source.write_bytes(b"original")
    destination = tmp_path / "result.docx"

    def invalid_converter(original, staging):
        staging.write_bytes(b"bad docx")
        destination.write_bytes(b"unrelated file")
        return staging

    with pytest.raises(DocumentConversionError, match="DOCUMENT_CONVERSION_FAILED"):
        normalize_to_docx(source, destination=destination, converter=invalid_converter)
    assert destination.read_bytes() == b"unrelated file"
    assert source.read_bytes() == b"original"


def test_converter_does_not_invoke_on_dangling_target_symlink(tmp_path):
    source = tmp_path / "old.doc"
    source.write_bytes(b"original")
    destination = tmp_path / "result.docx"
    try:
        destination.symlink_to(tmp_path / "missing.docx")
    except (OSError, NotImplementedError):
        pytest.skip("symlink creation unsupported in this runtime")
    calls = []
    with pytest.raises(DocumentConversionError, match="DOCUMENT_CONVERSION_TARGET_INVALID"):
        normalize_to_docx(source, destination=destination, converter=lambda *_: calls.append(True))
    assert calls == []
    assert destination.is_symlink()
