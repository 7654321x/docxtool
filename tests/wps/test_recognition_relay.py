"""WPS recognition relay preserves documents and fails closed."""
import json
import base64
import gzip
from io import BytesIO
from dataclasses import dataclass
import zipfile

import pytest
from docx import Document

from apps.paper.service import PaperService
from tests.wps.support.historical_replacement import prepare_historical_replacement
from apps.wps.control.document_transaction import DocumentTransactionManager
from apps.wps.recognition_relay import relay_recognition
from apps.wps.public_api import PublicApiError
from docxtool.application.official_document import (
    format_recognized_official_document,
    recognize_official_document,
)


class Echo:
    def __init__(self):
        self.payload = None

    def relay_recognition(self, payload):
        self.payload = json.loads(json.dumps(payload, ensure_ascii=False))
        return self.payload


def source_document(tmp_path):
    source = tmp_path / "source.docx"
    document = Document()
    document.add_paragraph("示例标题")
    document.add_paragraph("一、示例正文")
    document.add_table(rows=1, cols=1).cell(0, 0).text = "示例表格"
    document.sections[0].header.paragraphs[0].text = "示例页眉"
    document.add_picture(BytesIO(base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+a7FkAAAAASUVORK5CYII="
    )))
    document.save(source)
    return source


def assert_packages_equal(first, second):
    with zipfile.ZipFile(first) as a, zipfile.ZipFile(second) as b:
        assert set(a.namelist()) == set(b.namelist())
        assert all(a.read(name) == b.read(name) for name in a.namelist())


@pytest.mark.parametrize("kind", ["official", "paper"])
def test_result_roundtrip_preserves_real_output(tmp_path, kind):
    source = source_document(tmp_path)
    original, relayed = tmp_path / "before.docx", tmp_path / "after.docx"
    api = Echo()
    if kind == "official":
        before = recognize_official_document(source)
        format_recognized_official_document(before, original)
        after = recognize_official_document(source)
        relay_recognition(after.document, kind, api)
        format_recognized_official_document(after, relayed)
    else:
        service = PaperService()
        service.format(source, original, "science_general")
        service.format(source, relayed, "science_general",
                       recognition_relay=lambda doc, mode: relay_recognition(doc, mode, api))
    assert api.payload["kind"] == kind
    content = gzip.decompress(base64.b64decode(api.payload["result"]["content"])).decode("utf-8")
    assert "示例正文" in content
    assert json.dumps(str(source), ensure_ascii=False) not in content
    assert_packages_equal(original, relayed)


@pytest.mark.parametrize("kind", ["official", "paper"])
def test_failed_relay_preserves_source_and_leaves_no_temporary_file(tmp_path, kind):
    source = source_document(tmp_path)
    before = source.read_bytes()

    def unavailable(_document, _kind):
        raise RuntimeError("WPS_PUBLIC_SERVER_UNAVAILABLE")

    manager = DocumentTransactionManager(tmp_path / "logs", recognition_relay=unavailable)
    with pytest.raises(RuntimeError, match="WPS_PUBLIC_SERVER_UNAVAILABLE"):
        if kind == "official":
            prepare_historical_replacement(manager, str(source))
        else:
            manager.prepare_paper(str(source), "science_general")
    assert source.read_bytes() == before
    assert sorted(path.name for path in tmp_path.glob("*.docx")) == ["source.docx"]


def test_changed_response_is_rejected():
    class Changed:
        def relay_recognition(self, payload):
            result = json.loads(json.dumps(payload))
            result["kind"] = "paper"
            return result

    with pytest.raises(RuntimeError, match="WPS_RELAY_RESPONSE_INVALID"):
        relay_recognition({"paragraph": "sample"}, "official", Changed())


@pytest.mark.parametrize("mutate", [
    lambda payload: payload.update(extra=True),
    lambda payload: payload["result"].update(encoding="plain"),
    lambda payload: payload["result"].update(content="altered"),
    lambda payload: payload.update(result=None),
    lambda payload: payload.update(schema_version="unknown"),
])
def test_relay_rejects_mutated_echo_even_if_request_is_changed(mutate):
    class Changed:
        def relay_recognition(self, payload):
            mutate(payload)
            return payload

    model = {"paragraph": "sample"}
    with pytest.raises(RuntimeError, match="WPS_RELAY_RESPONSE_INVALID"):
        relay_recognition(model, "official", Changed())
    assert model == {"paragraph": "sample"}


@pytest.mark.parametrize("status,expected", [
    (413, "WPS_RELAY_TOO_LARGE"), (429, "WPS_RELAY_RATE_LIMITED"),
])
def test_service_limits_have_actionable_errors(status, expected):
    class Refused:
        def relay_recognition(self, _payload):
            raise PublicApiError("WPS_PUBLIC_RESPONSE_INVALID", "refused", status)

    with pytest.raises(RuntimeError, match=expected):
        relay_recognition({"paragraph": "sample"}, "official", Refused())


def test_roundtrip_preserves_shared_containers_and_cycles():
    @dataclass
    class Model:
        first: list
        second: list
        metadata: dict

    items = ["示例正文"]
    metadata = {}
    metadata["self"] = metadata
    model = Model(items, items, metadata)
    result = relay_recognition(model, "official", Echo())
    assert result.first is items
    assert result.second is items
    assert result.metadata is metadata
    assert result.metadata["self"] is metadata


@pytest.mark.parametrize("kind", ["official", "paper"])
def test_format_can_be_retried_after_server_returns(tmp_path, kind):
    source = source_document(tmp_path)
    calls = []
    api = Echo()

    def relay(document, mode):
        calls.append(mode)
        if len(calls) == 1:
            raise TimeoutError("synthetic timeout")
        return relay_recognition(document, mode, api)

    manager = DocumentTransactionManager(tmp_path / "logs", recognition_relay=relay)
    prepare = (lambda: prepare_historical_replacement(manager, str(source))) if kind == "official" else (
        lambda: manager.prepare_paper(str(source), "science_general")
    )
    with pytest.raises(TimeoutError):
        prepare()
    operation = prepare()
    assert calls == [kind, kind]
    assert operation.state == "prepared"
    assert operation.temporary_path.is_file()
