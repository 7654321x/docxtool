"""OOXML relationship repair helpers used while importing DOCX files."""

from __future__ import annotations

import logging
import os
import tempfile
import zipfile
from pathlib import Path

from lxml import etree

from docxtool.document.diagnostics.logging import logger, log_event
from docxtool.ooxml import parse_xml


class RepairUnsafeError(ValueError):
    """The damaged part is referenced and cannot be removed without loss."""

    def __init__(self, code: str = "DOCUMENT_REPAIR_REFERENCED_PART"):
        self.code = code
        super().__init__(code)


def _empty_drawing_placeholder(embedded_node, relationship_attribute: str):
    """Return a drawing only if it is a provably invisible orphan picture.

    A zero-height, single-image drawing has no visible area. Never apply
    this rule to a drawing with real size, other objects, text, or alt text.
    """
    w_ns = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    a_ns = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
    wp_ns = "{http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing}"
    pic_ns = "{http://schemas.openxmlformats.org/drawingml/2006/picture}"
    rel_ns = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
    if embedded_node.tag != a_ns + "blip" or relationship_attribute != rel_ns + "embed":
        return None
    drawing = next((item for item in embedded_node.iterancestors()
                    if item.tag == w_ns + "drawing"), None)
    if drawing is None or drawing.getparent() is None or drawing.getparent().tag != w_ns + "r":
        return None
    if len(drawing) != 1 or drawing[0].tag != wp_ns + "inline":
        return None
    if len(list(drawing.iter(a_ns + "blip"))) != 1:
        return None
    if len(list(drawing.iter(pic_ns + "pic"))) != 1:
        return None
    extent = list(drawing.iter(wp_ns + "extent"))
    shape_extent = list(drawing.iter(a_ns + "ext"))
    if (len(extent) != 1 or len(shape_extent) != 1
            or extent[0].get("cy") != "0" or shape_extent[0].get("cy") != "0"):
        return None
    if any(str(value).strip() for item in drawing.iter()
           if item.tag in {wp_ns + "docPr", pic_ns + "cNvPr"}
           for key, value in item.attrib.items() if key in {"descr", "title"}):
        return None
    if any(text.strip() for text in drawing.itertext()):
        return None
    # Nothing should be visibly filled or stroked if we discard this
    # zero-area placeholder: require the explicit no-fill flags.
    picture = next(drawing.iter(pic_ns + "pic"))
    prop = next(picture.iter(pic_ns + "spPr"), None)
    if (prop is None
            or not list(prop.iter(a_ns + "noFill"))
            or not list(prop.iter(a_ns + "ln"))):
        return None
    line = next(prop.iter(a_ns + "ln"))
    if not list(line.iter(a_ns + "noFill")):
        return None
    # Reject any other relationship reference, including hyperlinks and OLE.
    seen_reference = False
    for item in drawing.iter():
        for attr, value in item.attrib.items():
            if attr.startswith(rel_ns):
                if item is embedded_node and attr == relationship_attribute:
                    seen_reference = True
                else:
                    return None
    return drawing if seen_reference else None


def _assert_unreferenced_null_relationships(archive, rels_data: bytes) -> bytes | None:
    """Remove only empty zero-height *picture placeholders* from document XML.

    Valid image objects and other types of referenced missing parts still
    raise RepairUnsafeError. The source archive is never modified.
    """
    root = parse_xml(rels_data)
    broken_ids = {
        relation.get("Id")
        for relation in root
        if (relation.get("Target") or "").replace("\\", "/") == "../NULL"
    }
    if not broken_ids:
        return None
    document = parse_xml(archive.read("word/document.xml"))
    office_rel_ns = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
    removed = _remove_invisible_drawings(document, office_rel_ns, broken_ids)
    return etree.tostring(document, encoding="utf-8", xml_declaration=True) if removed else None


def _remove_invisible_drawings(document, office_rel_ns, broken_ids):
    # Prove all candidates before removing anything from the private staging
    # tree. A missing part is never a reason to delete a real picture.
    drawings = set()
    for element in document.iter():
        for attr, value in element.attrib.items():
            if attr.startswith(office_rel_ns) and value in broken_ids:
                drawing = _empty_drawing_placeholder(element, attr)
                if drawing is None or drawing.getparent() is None:
                    raise RepairUnsafeError()
                drawings.add(drawing)
    for drawing in drawings:
        drawing.getparent().remove(drawing)
    return len(drawings)


def _write_package_changes(archive, destination, changes):
    with zipfile.ZipFile(destination, "w", zipfile.ZIP_DEFLATED) as out:
        for item in archive.infolist():
            data = changes[item.filename] if item.filename in changes else archive.read(item)
            out.writestr(item, data)


def repair_dangling_invisible_drawings(source: str | Path, destination: str | Path) -> int:
    """Remove only proven invisible Main-story placeholders with an absent rId."""
    document_name = "word/document.xml"
    rel_name = "word/_rels/document.xml.rels"
    office_rel_ns = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
    with zipfile.ZipFile(source) as archive:
        if document_name not in archive.namelist():
            return 0
        document = parse_xml(archive.read(document_name))
        ids = {rel.get("Id") for rel in parse_xml(archive.read(rel_name))} if rel_name in archive.namelist() else set()
        missing = {value for element in document.iter() for attr, value in element.attrib.items()
                   if attr.startswith(office_rel_ns) and value not in ids}
        removed = _remove_invisible_drawings(document, office_rel_ns, missing)
        if removed:
            _write_package_changes(archive, destination, {
                document_name: etree.tostring(document, encoding="utf-8", xml_declaration=True),
            })
        return removed


def strip_external_attached_template(source: str | Path, destination: str | Path) -> int:
    """Detach inert external template metadata without ever following its target.

    The input package is unchanged. Never use a template target as a local
    path, alter text/style content, or detach an embedded real object.
    """
    settings_name = "word/settings.xml"
    rel_name = "word/_rels/settings.xml.rels"
    word = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    relation_ns = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    attr = "{" + relation_ns + "}id"
    template_type = relation_ns + "/attachedTemplate"
    with zipfile.ZipFile(source) as archive:
        if (settings_name not in archive.namelist()) or (rel_name not in archive.namelist()):
            return 0
        relationships = parse_xml(archive.read(rel_name))
        candidates = [r for r in relationships
                      if r.get("TargetMode") == "External" and r.get("Type") == template_type]
        if not candidates:
            return 0
        # CT_Settings permits one template; refuse multiple or ambiguous IDs.
        if len(candidates) != 1 or not (rid := candidates[0].get("Id")) or sum(
                r.get("Id") == rid for r in relationships) != 1:
            raise RepairUnsafeError("DOCUMENT_REPAIR_UNSAFE_EXTERNAL_PART")
        settings = parse_xml(archive.read(settings_name))
        if settings.tag != word + "settings":
            raise RepairUnsafeError("DOCUMENT_REPAIR_UNSAFE_EXTERNAL_PART")
        refs = [(node, key) for node in settings.iter() for key, value in node.attrib.items()
                if key.startswith("{" + relation_ns + "}") and value == rid]
        if len(refs) > 1 or any(
                node.getparent() is not settings or node.tag != word + "attachedTemplate"
                or key != attr or set(node.attrib) != {attr} or len(node) or (node.text or "").strip()
                or (node.tail or "").strip() for node, key in refs
        ):
            raise RepairUnsafeError("DOCUMENT_REPAIR_UNSAFE_EXTERNAL_PART")
        relationships.remove(candidates[0])
        changes = {rel_name: etree.tostring(relationships, encoding="utf-8", xml_declaration=True)}
        if refs:
            settings.remove(refs[0][0])
            changes[settings_name] = etree.tostring(settings, encoding="utf-8", xml_declaration=True)
        _write_package_changes(archive, destination, changes)
        return 1


def _remove_null_relationships(data: bytes) -> tuple[bytes, bool]:
    """删除 document.xml.rels 中指向 ../NULL 的关系。

    传入数据是 `word/_rels/document.xml.rels` 的 XML bytes。返回值是
    可能被改写后的 XML bytes，以及是否实际删除了关系。该函数只处理
    OOXML 关系节点，不读取或修改 DOCX 其他内容。
    """
    root = parse_xml(data)
    removed = False
    for relationship in list(root):
        target = (relationship.get("Target") or "").replace("\\", "/")
        if target == "../NULL":
            root.remove(relationship)
            removed = True
    if not removed:
        return data, False
    return etree.tostring(root, encoding="utf-8", xml_declaration=True), True


def sanitize_unsafe_external_hyperlinks(source: str | Path, destination: str | Path) -> bool:
    """Remove only disallowed hyperlink targets; retain user-visible text.

    Other external relationship kinds, referenced embedded objects and notes
    are not eligible for automatic sanitization.
    """
    from docxtool.security.external_relationships import (
        external_relationship_policy, HYPERLINK_RELATIONSHIP_TYPE,
    )

    rel_name = "word/_rels/document.xml.rels"
    doc_name = "word/document.xml"
    word_ns = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    office_ns = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"

    with zipfile.ZipFile(source) as archive:
        if rel_name not in archive.namelist() or doc_name not in archive.namelist():
            return False
        relationships = parse_xml(archive.read(rel_name))
        invalid = {}
        for relation in relationships:
            if relation.get("TargetMode") != "External":
                continue
            allowed, _, _ = external_relationship_policy(
                relation.get("Type", ""), relation.get("Target", "")
            )
            if not allowed:
                relation_id = relation.get("Id")
                if relation.get("Type") != HYPERLINK_RELATIONSHIP_TYPE or not relation_id:
                    raise RepairUnsafeError("DOCUMENT_REPAIR_UNSAFE_EXTERNAL_PART")
                invalid[relation_id] = relation
        if not invalid:
            return False

        document = parse_xml(archive.read(doc_name))
        for element in document.iter():
            for attr, value in list(element.attrib.items()):
                if value not in invalid:
                    continue
                if element.tag != word_ns + "hyperlink" or attr != office_ns + "id":
                    raise RepairUnsafeError("DOCUMENT_REPAIR_UNSAFE_EXTERNAL_PART")
                del element.attrib[attr]
        for relation in invalid.values():
            relationships.remove(relation)
        rel_bytes = etree.tostring(relationships, encoding="utf-8", xml_declaration=True)
        doc_bytes = etree.tostring(document, encoding="utf-8", xml_declaration=True)
        with zipfile.ZipFile(destination, "w", zipfile.ZIP_DEFLATED) as out:
            for item in archive.infolist():
                data = archive.read(item)
                if item.filename == rel_name:
                    data = rel_bytes
                elif item.filename == doc_name:
                    data = doc_bytes
                out.writestr(item, data)
    return True


def repair_broken_rels(filepath: str) -> str:
    """为导入阶段修复 DOCX 中损坏的关系引用。

    传入数据是原始 `.docx` 文件路径。若发现 `Target="../NULL"`，返回
    位于同目录的临时修复副本路径；若无需修复或修复失败，返回原路径。
    调用方负责在成功打开临时副本后删除该临时文件。
    """
    need_fix = False
    repaired_document_xml = None
    try:
        with zipfile.ZipFile(filepath, "r") as archive:
            rels_items = [
                item for item in archive.infolist()
                if item.filename.replace("\\", "/") == "word/_rels/document.xml.rels"
            ]
            if len(rels_items) == 1:
                rels_data = archive.read(rels_items[0])
                _, need_fix = _remove_null_relationships(rels_data)
                if need_fix:
                    repaired_document_xml = _assert_unreferenced_null_relationships(
                        archive, rels_data
                    )
    except RepairUnsafeError:
        raise
    except Exception as exc:
        log_event(
            logger,
            logging.WARNING,
            "document.import.relationship_repair.inspect.failed",
            "DOCX 损坏关系检查未能完成，继续交由完整性校验处理",
            module="document",
            component="relationships",
            fields={"stage": "relationship_repair_inspection"},
            error=exc,
        )
        return filepath

    if not need_fix:
        return filepath

    logger.info("[修复] 检测到损坏引用 Target=\"../NULL\"，自动修复…")
    tmp = tempfile.NamedTemporaryFile(
        delete=False,
        suffix=".docx",
        dir=os.path.dirname(os.path.abspath(filepath)),
    )
    tmp.close()

    try:
        with zipfile.ZipFile(filepath, "r") as input_archive:
            with zipfile.ZipFile(tmp.name, "w", zipfile.ZIP_DEFLATED) as output_archive:
                for item in input_archive.infolist():
                    data = input_archive.read(item)
                    if item.filename == "word/_rels/document.xml.rels":
                        data, _ = _remove_null_relationships(data)
                    elif item.filename == "word/document.xml" and repaired_document_xml is not None:
                        data = repaired_document_xml
                    output_archive.writestr(item, data)
        logger.info("[修复] 损坏关系已写入任务临时副本")
        return tmp.name
    except Exception as exc:
        try:
            os.unlink(tmp.name)
        except OSError as cleanup_error:
            log_event(
                logger,
                logging.WARNING,
                "document.import.relationship_repair.temp_cleanup.failed",
                "DOCX 关系修复临时文件清理失败",
                module="document",
                component="relationships",
                fields={"stage": "relationship_repair_temp_cleanup"},
                error=cleanup_error,
            )
        log_event(
            logger,
            logging.WARNING,
            "document.import.relationship_repair.write.failed",
            "DOCX 损坏关系修复副本写入失败，继续使用原文件",
            module="document",
            component="relationships",
            fields={"stage": "relationship_repair_write"},
            error=exc,
        )
        return filepath
