"""Rehydrate the active WPS document's Flat OPC snapshot entirely in memory.

This boundary accepts document *contents*, never a path. It does not open WPS,
follow links, run a format conversion, or write to the source document.
"""

from __future__ import annotations

import base64
import binascii
import io
import posixpath
import re
import zipfile
from urllib.parse import unquote, urlsplit

from lxml import etree

from docxtool.ooxml import UnsafeXmlError, ensure_safe_xml
from docxtool.security.docx_integrity import (
    CONTENT_TYPES_NS, OFFICE_REL_NS, PACKAGE_REL_NS, DocxIntegrityError,
    validate_docx_integrity,
)

PKG = "{http://schemas.microsoft.com/office/2006/xmlPackage}"
_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_REL = "{%s}" % PACKAGE_REL_NS
_REL_TYPE = "application/vnd.openxmlformats-package.relationships+xml"
_MAIN_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"
_TYPES = "[Content_Types].xml"
_MIME = re.compile(r"[A-Za-z0-9!#$&^_.+\-]+/[A-Za-z0-9!#$&^_.+\-]+\Z")
_BAD_ESCAPE = re.compile(r"%(?![0-9a-fA-F]{2})|%(?:2[fFeE]|5[cC]|25)")
_MAX_INPUT = 64 * 1024 * 1024   # Loopback transport's complete UTF-8 snapshot, not one HTTP request.
_MAX_TOTAL = 64 * 1024 * 1024   # Also bound serialization of inherited namespaces in separate parts.
_MAX_XML = 20 * 1024 * 1024
_MAX_BINARY = 30 * 1024 * 1024
_MAX_PARTS = 1000               # Including the newly generated [Content_Types].xml.
_MAX_NODES = 350_000
_MAX_DEPTH = 128
_INTEGRITY_REASON = {
    "MISSING_REQUIRED_PART": "快照缺少 DOCX 必需的正文、根关系或内容类型部件。",
    "DANGLING_RELS": "快照的关系部件找不到对应的来源部件。",
    "DUPLICATE_REL_ID": "快照中同一来源的关系标识出现重复。",
    "MISSING_REL_TARGET": "快照中有内部关系指向不存在的部件。",
    "UNRESOLVED_XML_REL_ID": "快照正文或其他 XML 部件引用了未定义的关系。",
    "UNSAFE_EXTERNAL_RELATIONSHIP": "快照包含不允许访问的外部关系类型或协议。",
    "REL_TARGET_ESCAPE": "快照的内部关系不在允许的包路径范围内。",
}


class FlatOpcError(ValueError):
    """An existing machine-readable code plus an explanation safe for local logs."""

    def __init__(self, message: str, code: str = "INVALID_DOCX_INPUT") -> None:
        self.code = code
        self.message = message
        super().__init__(message)


def _too_large() -> FlatOpcError:
    return FlatOpcError("活动文档快照超过本机处理的大小或结构上限。", "FILE_TOO_LARGE")


def _source_bytes(snapshot: str | bytes) -> bytes:
    if not isinstance(snapshot, (str, bytes)) or not snapshot:
        raise FlatOpcError("没有可读取的活动文档快照。")
    if len(snapshot) > _MAX_INPUT:
        raise _too_large()
    try:
        # WordOpenXML is a Unicode BSTR. A retained UTF-16 declaration does not
        # describe its subsequent UTF-8 loopback encoding; pin that encoding in the parser.
        data = snapshot.encode("utf-8") if isinstance(snapshot, str) else snapshot
        if len(data) > _MAX_INPUT:
            raise _too_large()
        if b"\x00" in data:
            raise FlatOpcError("活动文档快照不是有效的 UTF-8 XML。")
        return ensure_safe_xml(data)
    except (UnicodeEncodeError, UnsafeXmlError):
        raise FlatOpcError("活动文档快照包含不可接受的 XML 声明或编码。", "UNSAFE_XML") from None


def _member_name(value: str) -> tuple[str, str]:
    if not value.startswith("/") or len(value) > 1024 or _BAD_ESCAPE.search(value):
        raise FlatOpcError("文档快照中的部件名称不符合 OPC 约定。", "INVALID_PART_NAME")
    name = value[1:]
    decoded = unquote(name, errors="strict")
    if (any(c in decoded for c in "\\:?#") or any(ord(c) < 32 or ord(c) == 127 for c in decoded)
            or any(not segment or segment.endswith(".") for segment in decoded.split("/"))
            or decoded.casefold() == _TYPES.casefold()):
        raise FlatOpcError("文档快照包含保留名称或不安全的部件路径。", "INVALID_PART_NAME")
    segments = name.split("/")
    if any(s.casefold() == "_rels" for s in segments) and not (
            len(segments) >= 2 and segments[-2] == "_rels" and name.endswith(".rels")
            and sum(s.casefold() == "_rels" for s in segments) == 1):
        raise FlatOpcError("快照的关系部件不在标准目录位置。", "INVALID_PART_NAME")
    return name, decoded.casefold()


def _only_element(parent):
    children = [item for item in parent if isinstance(item.tag, str)]
    if (len(children) != 1 or (parent.text or "").strip()
            or any((item.tail or "").strip() for item in parent)):
        raise FlatOpcError("文档快照部件必须包含且仅包含一项有效内容。")
    return children[0]


def _binary_payload(node) -> bytes:
    if len(node):
        raise FlatOpcError("文档快照中的二进制部件不是纯 Base64 数据。")
    try:
        encoded = (node.text or "").encode("ascii").translate(None, b" \r\n\t")
        if len(encoded) > 4 * ((_MAX_BINARY + 2) // 3):
            raise _too_large()
        data = base64.b64decode(encoded, validate=True)
    except (UnicodeEncodeError, binascii.Error):
        raise FlatOpcError("文档快照包含无法解码的二进制部件。") from None
    if len(data) > _MAX_BINARY:
        raise _too_large()
    return data


def _check_relationships(name, root) -> None:
    if root.tag != _REL + "Relationships":
        raise FlatOpcError("快照的关系部件根节点不正确。", "BROKEN_RELS")
    main_targets = []
    for rel in root:
        if not isinstance(rel.tag, str):  # XML comment or PI.
            continue
        target = rel.get("Target", "")
        kind = rel.get("Type", "")
        if (rel.tag != _REL + "Relationship" or not rel.get("Id") or not target
                or not urlsplit(kind).scheme or any(c.isspace() for c in kind)):
            raise FlatOpcError("快照的关系缺少有效标识、类型或目标。", "BROKEN_RELS")
        if rel.get("TargetMode", "Internal") != "External":
            path = urlsplit(target).path
            if (_BAD_ESCAPE.search(path) or "?" in target.split("#", 1)[0]
                    or posixpath.basename(path).casefold() == _TYPES.casefold()
                    or path.casefold().endswith(".rels")):
                raise FlatOpcError("快照包含无效的内部关系目标。", "BROKEN_RELS")
        if kind == OFFICE_REL_NS + "/officeDocument":
            if rel.get("TargetMode", "Internal") == "External":
                raise FlatOpcError("文档正文不能是外部关系。", "BROKEN_RELS")
            main_targets.append(posixpath.normpath(target))
    if name == "_rels/.rels" and main_targets != ["word/document.xml"]:
        raise FlatOpcError("快照未唯一指向 Word 正文部件。", "BROKEN_RELS")


def _payload(name, content_type, wrapper, budget) -> bytes:
    node = _only_element(wrapper)
    is_rel = name.endswith(".rels")
    main = name == "word/document.xml"
    if is_rel != (content_type == _REL_TYPE) or main and content_type != _MAIN_TYPE:
        raise FlatOpcError("正文或关系部件的内容类型与普通 DOCX 不匹配。", "BROKEN_CONTENT_TYPES")
    if (name.casefold().startswith("_xmlsignatures/") or
            content_type.casefold().startswith("application/vnd.openxmlformats-package.digital-signature-")):
        raise FlatOpcError("当前快照不能保证保留文档的数字签名，已停止原位排版。")
    xml_type = content_type.lower().endswith(("/xml", "+xml", ".vmldrawing"))
    if node.tag == PKG + "xmlData":
        if not xml_type:
            raise FlatOpcError("快照中 XML 内容与声明的部件类型不一致。", "BROKEN_CONTENT_TYPES")
        root = _only_element(node)
        # Serialize with the wrapper's in-scope namespaces. Dropping 'unused'
        # prefixes can invalidate QName-valued attributes such as mc:Ignorable.
        # Keep pre/post-root comments and processing instructions as well.
        data = b"".join(etree.tostring(item, encoding="UTF-8", with_tail=True) for item in node)
    elif node.tag == PKG + "binaryData":
        data = _binary_payload(node)
        # Flat OPC legitimately uses binaryData for some XML-related types
        # (e.g. VML or altChunk); validate XML safely, but keep its original bytes.
        if not (xml_type or name.lower().endswith((".vml", ".xml", ".rels"))):
            return data
        if len(data) > _MAX_XML:
            raise _too_large()
        root = None
        for event, element, depth in _xml_events(ensure_safe_xml(data), budget):
            if event == "end" and depth == 1:
                root = element
    else:
        raise FlatOpcError("文档快照部件缺少受支持的 XML 或二进制内容。")
    if len(data) > _MAX_XML:
        raise _too_large()
    if is_rel:
        _check_relationships(name, root)
    if main and (root.tag != _W + "document" or len(root.findall(_W + "body")) != 1):
        raise FlatOpcError("快照没有可由当前排版引擎读取的唯一 Word 正文。", "BROKEN_XML")
    return data


def _xml_events(data, budget, *, envelope=False):
    # libxml's default single-text quota rejects a valid >7 MiB image once it
    # is base64-encoded. Permit large text *only here*, supplying explicit
    # byte, part, node and depth budgets and draining the parser incrementally.
    parser = etree.XMLPullParser(
        events=("start", "end", "start-ns", "comment", "pi"),
        encoding="UTF-8" if envelope else None, huge_tree=envelope,
        resolve_entities=False, load_dtd=False, no_network=True, recover=False, collect_ids=False,
    )
    depth = 0
    for start in range(0, len(data), 64 * 1024):
        parser.feed(data[start:start + 64 * 1024])
        for event, node in parser.read_events():
            if event != "end":
                budget[0] += 1
            if event == "start":
                budget[0] += len(node.attrib)
                depth += 1
            if budget[0] > _MAX_NODES or depth > _MAX_DEPTH:
                raise _too_large()
            yield event, node, depth
            if event == "end":
                depth -= 1
    root = parser.close()
    if root.getroottree().docinfo.doctype:
        raise FlatOpcError("文档快照的 XML 部件含有不受支持的声明。", "UNSAFE_XML")


def _parts(data, budget):
    count = 0
    for event, node, depth in _xml_events(data, budget, envelope=True):
        if event == "start" and depth == 1 and node.tag != PKG + "package":
            raise FlatOpcError("活动文档没有返回完整 Flat OPC 包。")
        if event == "start" and depth == 2:
            count += 1
            if count >= _MAX_PARTS:
                raise _too_large()
            if node.tag != PKG + "part":
                raise FlatOpcError("快照包包含无法识别的非部件节点。")
        if event == "end" and depth == 2:
            yield node
            node.clear(keep_tail=True)
            while node.getprevious() is not None:
                if (node.getprevious().tail or "").strip():
                    raise FlatOpcError("文档快照包包含游离的非部件数据。")
                del node.getparent()[0]
        if event == "end" and depth == 1:
            if (node.text or "").strip() or any((n.tail or "").strip() for n in node):
                raise FlatOpcError("文档快照包包含游离的非部件数据。")


def flat_opc_to_docx(snapshot: str | bytes) -> bytes:
    """Return an integrity-checked, ordinary DOCX of the supplied live contents."""
    seen = set()
    parents = set()
    size = 0
    budget = [0]
    manifest = etree.Element("{%s}Types" % CONTENT_TYPES_NS, nsmap={None: CONTENT_TYPES_NS})
    output = io.BytesIO()
    try:
        with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for part in _parts(_source_bytes(snapshot), budget):
                name, key = _member_name(part.get(PKG + "name", ""))
                if key in seen:
                    raise FlatOpcError("快照包包含重复或大小写有歧义的部件。", "DUPLICATE_PART")
                segments = key.split("/")
                ancestors = {"/".join(segments[:i]) for i in range(1, len(segments))}
                if key in parents or not ancestors.isdisjoint(seen):
                    raise FlatOpcError("快照中同一路径同时用作部件和目录。", "INVALID_PART_NAME")
                seen.add(key)
                parents.update(ancestors)
                content_type = part.get(PKG + "contentType", "")
                if len(content_type) > 255 or not _MIME.fullmatch(content_type):
                    raise FlatOpcError("快照部件缺少有效的内容类型。", "BROKEN_CONTENT_TYPES")
                payload = _payload(name, content_type, part, budget)
                size += len(payload)
                if size > _MAX_TOTAL:
                    raise _too_large()
                compression = (zipfile.ZIP_STORED if part.get(PKG + "compression") == "store"
                               else zipfile.ZIP_DEFLATED)
                archive.writestr(zipfile.ZipInfo(name), payload, compress_type=compression)
                etree.SubElement(manifest, "{%s}Override" % CONTENT_TYPES_NS,
                                 PartName="/" + name, ContentType=content_type)
            types_xml = etree.tostring(manifest, encoding="UTF-8", xml_declaration=True)
            if size + len(types_xml) > _MAX_TOTAL:
                raise _too_large()
            archive.writestr(zipfile.ZipInfo(_TYPES), types_xml, compress_type=zipfile.ZIP_DEFLATED)
        result = output.getvalue()
        validate_docx_integrity(result)
        return result
    except FlatOpcError:
        raise
    except DocxIntegrityError as exc:
        # Validator details can contain user-provided part names or relationship IDs.
        raise FlatOpcError(_INTEGRITY_REASON.get(exc.code, "文档快照未通过 DOCX 部件与关系一致性检查。"), exc.code) from None
    except UnsafeXmlError:
        raise FlatOpcError("文档快照的 XML 部件含有不受支持的声明。", "UNSAFE_XML") from None
    except (etree.XMLSyntaxError, ValueError):
        raise FlatOpcError("文档快照的 XML、字符编码或关系 URI 无效。", "BROKEN_XML") from None
