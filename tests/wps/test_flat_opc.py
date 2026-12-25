"""The WPS Control snapshot is lossless for supported parts and fail-closed otherwise."""

import base64
import io
import zipfile
from unittest.mock import patch

import pytest
from docx import Document
from lxml import etree

from apps.wps.control import flat_opc
from apps.wps.control.flat_opc import FlatOpcError, flat_opc_to_docx
from docxtool.security.docx_integrity import CONTENT_TYPES_NS, OFFICE_REL_NS, PACKAGE_REL_NS


PKG_NS = "http://schemas.microsoft.com/office/2006/xmlPackage"
W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
MC = "http://schemas.openxmlformats.org/markup-compatibility/2006"
W14 = "http://schemas.microsoft.com/office/word/2010/wordml"
PKG = "{%s}" % PKG_NS
CT_BASE = "application/vnd.openxmlformats-officedocument.wordprocessingml."
CT_REL = "application/vnd.openxmlformats-package.relationships+xml"


def _rels(rows):
    root = etree.Element("{%s}Relationships" % PACKAGE_REL_NS, nsmap={None: PACKAGE_REL_NS})
    for rel_id, kind, target, external in rows:
        rel = etree.SubElement(root, "{%s}Relationship" % PACKAGE_REL_NS,
                               Id=rel_id, Type=OFFICE_REL_NS + "/" + kind, Target=target)
        if external:
            rel.set("TargetMode", "External")
    return root


def _part(package, name, media, content):
    part = etree.SubElement(package, PKG + "part", {PKG + "name": "/" + name, PKG + "contentType": media})
    if isinstance(content, bytes):
        part.set(PKG + "compression", "store")
        etree.SubElement(part, PKG + "binaryData").text = base64.encodebytes(content).decode("ascii")
    else:
        node = etree.SubElement(part, PKG + "xmlData")
        node.append(content)
    return part


def _package(*, rich=False):
    package = etree.Element(PKG + "package", nsmap={"pkg": PKG_NS, "w14": W14})
    root_rels = _part(package, "_rels/.rels", CT_REL, _rels([("rMain", "officeDocument", "word/document.xml", False)]))
    root_rels.set(PKG + "padding", "512")
    body = etree.fromstring((f'<w:document xmlns:w="{W}" xmlns:r="{OFFICE_REL_NS}" xmlns:mc="{MC}" mc:Ignorable="w14">'
                             '<w:body><w:p><w:r><w:t>尚未保存的编辑</w:t></w:r></w:p></w:body></w:document>').encode())
    doc = _part(package, "word/document.xml", CT_BASE + "document.main+xml", body)
    if not rich:
        return package
    doc[0].insert(0, etree.ProcessingInstruction("preserved", "part metadata"))
    doc[0].append(etree.Comment("post-root comment"))
    p = body.find("{%s}body/{%s}p" % (W, W))
    frag = etree.fromstring((f'<w:p xmlns:w="{W}" xmlns:r="{OFFICE_REL_NS}" xmlns:v="urn:schemas-microsoft-com:vml">'
                            '<w:bookmarkStart w:id="1" w:name="Keep"/><w:commentRangeStart w:id="0"/>'
                            '<w:hyperlink r:id="link"><w:r><w:t>链接</w:t></w:r></w:hyperlink>'
                            '<w:fldSimple w:instr="PAGE"/><w:r><w:footnoteReference w:id="1"/></w:r>'
                            '<w:r><w:endnoteReference w:id="2"/></w:r><w:commentRangeEnd w:id="0"/>'
                            '<w:r><w:commentReference w:id="0"/></w:r><w:bookmarkEnd w:id="1"/>'
                            '<w:r><w:pict><v:shape><v:imagedata r:id="image"/></v:shape></w:pict></w:r></w:p>').encode())
    p.addnext(frag)
    frag.addnext(etree.fromstring((f'<w:tbl xmlns:w="{W}"><w:tblPr/><w:tblGrid/><w:tr><w:tc>'
                                  '<w:p><w:r><w:t>表格</w:t></w:r></w:p></w:tc></w:tr></w:tbl>').encode()))
    section = etree.SubElement(body[0], "{%s}sectPr" % W)
    for kind in ("header", "footer"):
        etree.SubElement(section, "{%s}%sReference" % (W, kind), {"{%s}id" % OFFICE_REL_NS: kind, "{%s}type" % W: "default"})
    rows = [("image", "image", "media/image1.png", False), ("link", "hyperlink", "https://example.invalid/a", True)]
    for kind, root_name, text in (("comments", "comments", "批注"), ("footnotes", "footnotes", "脚注"),
                                  ("endnotes", "endnotes", "尾注"), ("header", "hdr", "页眉"), ("footer", "ftr", "页脚")):
        rows.append((kind, kind, kind + ".xml", False))
        part_root = etree.Element("{%s}%s" % (W, root_name), nsmap={"w": W})
        content = part_root
        if kind in ("comments", "footnotes", "endnotes"):
            content = etree.SubElement(content, "{%s}%s" % (W, kind[:-1]), {"{%s}id" % W: {"comments": "0", "footnotes": "1", "endnotes": "2"}[kind]})
        etree.SubElement(etree.SubElement(etree.SubElement(content, "{%s}p" % W), "{%s}r" % W), "{%s}t" % W).text = text
        _part(package, "word/" + kind + ".xml", CT_BASE + kind + "+xml", part_root)
    _part(package, "word/_rels/document.xml.rels", CT_REL, _rels(rows))
    _part(package, "word/media/image1.png", "image/png", base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+/3V8AAAAASUVORK5CYII="))
    _part(package, "customXml/附加.xml", "application/xml", etree.fromstring(b"<extra/>"))
    return package


def _encode(package):
    return etree.tostring(package, encoding="UTF-8")


def flat_opc_fixture(document):
    """Render a test DOCX as an in-memory host-format package."""
    target = io.BytesIO()
    document.save(target)
    package = etree.Element(PKG + "package", nsmap={"pkg": PKG_NS})
    with zipfile.ZipFile(target) as archive:
        manifest = etree.fromstring(archive.read("[Content_Types].xml"))
        defaults = {n.get("Extension"): n.get("ContentType") for n in manifest.findall("{%s}Default" % CONTENT_TYPES_NS)}
        overrides = {n.get("PartName"): n.get("ContentType") for n in manifest.findall("{%s}Override" % CONTENT_TYPES_NS)}
        for name in archive.namelist():
            if name == "[Content_Types].xml":
                continue
            media = overrides.get("/" + name) or defaults[name.rsplit(".", 1)[1]]
            data = archive.read(name)
            _part(package, name, media, etree.fromstring(data) if media.endswith("xml") else data)
    return _encode(package), target


def test_real_docx_package_defaults_overrides_and_reader_round_trip():
    live = Document()
    live.add_heading("当前标题", level=1)
    live.add_paragraph("空格与制表符保持\t原样。")
    live.sections[0].header.paragraphs[0].text = "页眉"
    live.sections[0].footer.paragraphs[0].text = "页脚"
    encoded, target = flat_opc_fixture(live)
    with zipfile.ZipFile(target) as archive:
        result = flat_opc_to_docx(encoded)
        with zipfile.ZipFile(io.BytesIO(result)) as generated:
            assert set(generated.namelist()) == set(archive.namelist())
            for name in archive.namelist():
                if name == "[Content_Types].xml":
                    continue
                if name.endswith((".xml", ".rels")):
                    original = etree.fromstring(archive.read(name))
                    converted = etree.fromstring(generated.read(name))
                    assert etree.tostring(original, method="c14n", exclusive=True) == etree.tostring(converted, method="c14n", exclusive=True)
                else:
                    assert generated.read(name) == archive.read(name)
    loaded = Document(io.BytesIO(result))
    assert [p.text for p in loaded.paragraphs] == [p.text for p in live.paragraphs]
    assert loaded.sections[0].header.paragraphs[0].text == "页眉" and loaded.sections[0].footer.paragraphs[0].text == "页脚"


def test_snapshot_preserves_live_edits_xml_binary_and_relationships_without_touching_saved_source(tmp_path):
    old = Document()
    old.add_paragraph("旧磁盘内容")
    source = tmp_path / "source.docx"
    old.save(source)
    saved = source.read_bytes()
    snapshot = _package(rich=True)
    # The ActiveDocument supplies Unicode, sometimes with the original UTF-16 declaration.
    text = '<?xml version="1.0" encoding="UTF-16"?><?mso-application progid="Word.Document"?>' + _encode(snapshot).decode()
    with patch("socket.socket.connect", side_effect=AssertionError("No external targets may be opened")):
        rendered = flat_opc_to_docx(text)
        with zipfile.ZipFile(io.BytesIO(rendered)) as archive:
            manifest = etree.fromstring(archive.read("[Content_Types].xml"))
            types = {el.get("PartName"): el.get("ContentType") for el in manifest.findall("{%s}Override" % CONTENT_TYPES_NS)}
            assert types == {p.get(PKG + "name"): p.get(PKG + "contentType") for p in snapshot}
            assert set(archive.namelist()) == {n[1:] for n in types} | {"[Content_Types].xml"}
            for part in snapshot:
                name = part.get(PKG + "name")[1:]
                result = archive.read(name)
                if part[0].tag == PKG + "binaryData":
                    assert result == base64.b64decode(part[0].text)
                    assert archive.getinfo(name).compress_type == zipfile.ZIP_STORED
                else:
                    expected = next(i for i in part[0] if isinstance(i.tag, str))
                    parsed = etree.fromstring(result)
                    assert etree.tostring(parsed, method="c14n") == etree.tostring(expected, method="c14n")
                    if name == "word/document.xml":
                        assert parsed.nsmap[parsed.get("{%s}Ignorable" % MC)] == W14
                        assert parsed.getprevious().target == "preserved" and parsed.getnext().text == "post-root comment"
        doc = Document(io.BytesIO(rendered))
    assert doc.paragraphs[0].text == "尚未保存的编辑" and len(doc.tables) == 1
    assert source.read_bytes() == saved and Document(source).paragraphs[0].text == "旧磁盘内容"


def test_single_large_binary_part_succeeds_above_http_request_limit():
    package = _package()
    raw = b"\xfe" * (13 * 1024 * 1024)
    _part(package, "word/media/image1.png", "image/png", raw)
    data = _encode(package)
    assert len(data) > 16 * 1024 * 1024
    with zipfile.ZipFile(io.BytesIO(flat_opc_to_docx(data))) as archive:
        assert archive.read("word/media/image1.png") == raw


@pytest.mark.parametrize("name", ["/../outside.xml", "/word/../outside.xml", "/word//x", "/word/%2e%2e/x",
                                  "/word/a%2Fb.xml", "/%5BContent_Types%5D.xml", "/[Content_Types].xml",
                                  "word/no-leading-slash.xml", "/word/fragment#name", "/word/test%00.xml", "/word/a%XZ", "/word/D:recover",
                                  "/word", "/word/document.xml/extra", "/word/_rels/ordinary.xml"])
def test_ambiguous_or_unsafe_member_names_are_rejected(name):
    package = _package()
    _part(package, "dummy", "application/xml", etree.Element("x")).set(PKG + "name", name)
    with pytest.raises(FlatOpcError) as exc:
        flat_opc_to_docx(_encode(package))
    assert exc.value.code == "INVALID_PART_NAME" and name not in str(exc.value)


@pytest.mark.parametrize("case,code", [("duplicate", "DUPLICATE_PART"), ("wrong_type", "BROKEN_CONTENT_TYPES"),
                                      ("no_main", "MISSING_REQUIRED_PART"), ("no_type", "BROKEN_CONTENT_TYPES"),
                                      ("wrong_root", "BROKEN_XML"), ("wrong_relation", "BROKEN_RELS"),
                                      ("bad_target", "MISSING_REL_TARGET"), ("dangling_id", "UNRESOLVED_XML_REL_ID"),
                                      ("two_mains", "BROKEN_RELS"), ("unsafe_external", "UNSAFE_EXTERNAL_RELATIONSHIP"),
                                      ("missing_relation_type", "BROKEN_RELS"), ("binary_malformed", "INVALID_DOCX_INPUT"),
                                      ("extra_element", "INVALID_DOCX_INPUT"), ("extra_payload", "INVALID_DOCX_INPUT"),
                                      ("tail", "INVALID_DOCX_INPUT"), ("mislabeled", "BROKEN_CONTENT_TYPES")])
def test_rejects_bad_packages_with_stable_privacy_safe_error(case, code):
    package = _package()
    relpart, main = package[0], package[1]
    rel = relpart[0][0][0]
    if case == "duplicate":
        _part(package, "WORD/DOCUMENT.xml", CT_BASE + "document.main+xml", etree.Element("x"))
    elif case == "wrong_type":
        main.set(PKG + "contentType", "application/vnd.ms-word.document.macroEnabled.main+xml")
    elif case == "no_main":
        package.remove(main)
    elif case == "no_type":
        del relpart.attrib[PKG + "contentType"]
    elif case == "wrong_root":
        main[0][0].tag = "notDoc"
    elif case == "wrong_relation":
        rel.set("Type", OFFICE_REL_NS + "/image")
    elif case == "bad_target":
        _part(package, "word/_rels/document.xml.rels", CT_REL, _rels([("missing", "image", "media/secret.png", False)]))
    elif case == "dangling_id":
        etree.SubElement(main[0][0][0][0], "{%s}hyperlink" % W, {"{%s}id" % OFFICE_REL_NS: "secret"})
    elif case == "two_mains":
        rel.getparent().append(etree.fromstring(etree.tostring(rel)))
    elif case == "unsafe_external":
        _part(package, "word/_rels/document.xml.rels", CT_REL, _rels([("link", "hyperlink", "file:///secret", True)]))
    elif case == "missing_relation_type":
        del rel.attrib["Type"]
    elif case == "binary_malformed":
        _part(package, "word/media/secret.png", "image/png", b"")[0].text = "!!!"
    elif case == "extra_element":
        etree.SubElement(main[0], "another")
    elif case == "extra_payload":
        etree.SubElement(main, PKG + "binaryData")
    elif case == "tail":
        relpart.tail = "secret"
    elif case == "mislabeled":
        _part(package, "word/media/secret.png", "image/png", etree.Element("xmlInsteadOfImage"))
    with pytest.raises(FlatOpcError) as exc:
        flat_opc_to_docx(_encode(package))
    assert exc.value.code == code
    assert "secret" not in str(exc.value) and "尚未保存" not in str(exc.value)


@pytest.mark.parametrize("limit,value", [("_MAX_INPUT", 64), ("_MAX_TOTAL", 64), ("_MAX_XML", 16),
                                        ("_MAX_BINARY", 3), ("_MAX_PARTS", 2), ("_MAX_NODES", 5), ("_MAX_DEPTH", 4)])
def test_all_resource_limits_are_enforced(limit, value, monkeypatch):
    monkeypatch.setattr(flat_opc, limit, value)
    with pytest.raises(FlatOpcError) as exc:
        flat_opc_to_docx(_encode(_package(rich=True)))
    assert exc.value.code == "FILE_TOO_LARGE"


def test_forbids_dtd_in_envelope_and_in_encoded_xml_part():
    package = _package()
    with pytest.raises(FlatOpcError) as exc:
        flat_opc_to_docx(b'<!DOCTYPE package>' + _encode(package))
    assert exc.value.code == "UNSAFE_XML"
    _part(package, "word/supplement.vml", "application/vnd.openxmlformats-officedocument.vmlDrawing",
          '<!DOCTYPE x><x/>'.encode("utf-16"))
    with pytest.raises(FlatOpcError) as exc:
        flat_opc_to_docx(_encode(package))
    assert exc.value.code == "UNSAFE_XML"


def test_binarified_xml_is_kept_byte_for_byte_without_decoding_into_a_new_xml_part():
    package = _package()
    raw = '<?xml version="1.0" encoding="UTF-16"?><vml><!-- retained --></vml>'.encode("utf-16")
    _part(package, "word/drawings/legacy.vml", "application/vnd.openxmlformats-officedocument.vmlDrawing", raw)
    with zipfile.ZipFile(io.BytesIO(flat_opc_to_docx(_encode(package)))) as archive:
        assert archive.read("word/drawings/legacy.vml") == raw


def test_signed_document_is_rejected_not_silently_invalidated():
    package = _package()
    _part(package, "_xmlsignatures/sig1.xml", "application/vnd.openxmlformats-package.digital-signature-xmlsignature+xml", etree.Element("Signature"))
    with pytest.raises(FlatOpcError, match="数字签名"):
        flat_opc_to_docx(_encode(package))


@pytest.mark.parametrize("value", [None, "", "D:/not/a/file.docx", b'<pkg/>', b'<p', b'\x00not utf8'])
def test_non_snapshot_inputs_do_not_trigger_file_or_network_fallback(value):
    with pytest.raises(FlatOpcError):
        flat_opc_to_docx(value)
