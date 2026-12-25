"""Shared OOXML package ZIP deduplication and external-chart safety mechanics.

Both domains may call these functions. No Paper/Official layout or recognition
decisions are made here; the original document is never modified.
"""

from __future__ import annotations

import os
import tempfile
import zipfile
from pathlib import Path
from lxml import etree

from docxtool.ooxml import parse_xml
from docxtool.security.external_relationships import external_relationship_policy


def _copy_package_member(source: zipfile.ZipFile, target: zipfile.ZipFile, info: zipfile.ZipInfo) -> None:
    """Stream one ZIP member without retaining the uncompressed payload."""
    import copy
    import shutil

    # ZipFile.open(..., 'w') mutates ZipInfo (CRC and size). Copy it so the
    # source reader continues to use the original central directory metadata.
    with source.open(info, "r") as reader, target.open(copy.copy(info), "w") as writer:
        shutil.copyfileobj(reader, writer, length=1024 * 1024)


def _dedupe_zip_entries(path: Path) -> bool:
    with zipfile.ZipFile(path, "r") as source:
        infos = source.infolist()
        last_by_name = {info.filename: index for index, info in enumerate(infos)}
        if len(infos) == len(last_by_name):
            return False

        # The old behavior selected the last duplicate and preserved the
        # order of its last appearance, without retaining all member bytes.
        last_infos = [
            info for index, info in enumerate(infos)
            if last_by_name[info.filename] == index
        ]
        handle, tmp_name = tempfile.mkstemp(suffix=".docx", dir=path.parent)
        os.close(handle)
        try:
            with zipfile.ZipFile(tmp_name, "w") as target:
                target.comment = source.comment
                for info in last_infos:
                    _copy_package_member(source, target, info)
            # On Windows the source ZIP handle locks the target file. Close
            # it explicitly before replacing the finished output atomically.
            source.close()
            Path(tmp_name).replace(path)
            return True
        finally:
            Path(tmp_name).unlink(missing_ok=True)


def _sanitize_disallowed_chart_external_relationships(path: Path, *, on_sanitize=None) -> int:
    """Remove disallowed linked charts without materializing unrelated ZIP parts."""
    package_rel_ns = "http://schemas.openxmlformats.org/package/2006/relationships"
    relationship_tag = f"{{{package_rel_ns}}}Relationship"
    removed_count = 0

    with zipfile.ZipFile(path, "r") as source:
        infos = source.infolist()
        entries = {info.filename: info for info in infos}
        updates: dict[str, bytes] = {}

        for rels_name, info in entries.items():
            if not (
                rels_name.startswith("word/charts/_rels/")
                and rels_name.endswith(".xml.rels")
            ):
                continue
            rels_root = parse_xml(source.read(info))
            removed_ids: set[str] = set()
            for relationship in list(rels_root):
                if relationship.tag != relationship_tag:
                    continue
                if relationship.get("TargetMode") != "External":
                    continue
                allowed, _reason, _scheme = external_relationship_policy(
                    relationship.get("Type", ""), relationship.get("Target", "")
                )
                if allowed:
                    continue
                rel_id = relationship.get("Id", "")
                if rel_id:
                    removed_ids.add(rel_id)
                rels_root.remove(relationship)
                removed_count += 1
            if not removed_ids:
                continue

            updates[rels_name] = etree.tostring(
                rels_root, encoding="UTF-8", xml_declaration=True, standalone=True
            )
            chart_name = "word/charts/" + rels_name.rsplit("/", 1)[-1][:-5]
            chart_info = entries.get(chart_name)
            if chart_info is None:
                continue
            chart_root = parse_xml(source.read(chart_info))
            for element in tuple(chart_root.iter()):
                if not removed_ids.intersection(element.attrib.values()):
                    continue
                parent = element.getparent()
                if parent is not None:
                    parent.remove(element)
            updates[chart_name] = etree.tostring(
                chart_root, encoding="UTF-8", xml_declaration=True, standalone=True
            )

        if not removed_count:
            return 0

        handle, tmp_name = tempfile.mkstemp(suffix=".docx", dir=path.parent)
        os.close(handle)
        try:
            with zipfile.ZipFile(tmp_name, "w") as target:
                target.comment = source.comment
                for info in infos:
                    updated = updates.get(info.filename)
                    if updated is not None:
                        import copy
                        target.writestr(copy.copy(info), updated)
                    else:
                        _copy_package_member(source, target, info)
            # Closing the reader before rename is mandatory on Windows.
            source.close()
            Path(tmp_name).replace(path)
        finally:
            Path(tmp_name).unlink(missing_ok=True)

    if on_sanitize is not None:
        on_sanitize(
            "write_docx.external_chart_links.removed",
            removed_count=removed_count,
            result="OK",
        )
    return removed_count


dedupe_zip_entries = _dedupe_zip_entries
sanitize_disallowed_chart_external_relationships = _sanitize_disallowed_chart_external_relationships

def _copy_opc_part_tree(original, target_doc, copied_parts, used):
    """Copy an OPC part graph with relation IDs and external-link policy."""
    from docx.opc.packuri import PackURI
    from docx.opc.part import Part

    key = id(original)
    if key in copied_parts:
        return copied_parts[key]
    original_name = str(original.partname)
    name = original_name
    if name in used:
        stem, ext = original_name.rsplit(".", 1)
        for number in range(1, 10000):
            candidate = "{}{}.{}".format(stem, number, ext)
            if candidate not in used:
                name = candidate
                break
        else:
            raise ValueError("OPC_PART_NAME_UNAVAILABLE")
    used.add(name)
    clone = Part.load(
        PackURI(name), original.content_type, original.blob,
        target_doc.part.package,
    )
    copied_parts[key] = clone
    for relationship in original.rels.values():
        if relationship.is_external:
            allowed, _reason, _scheme = external_relationship_policy(
                relationship.reltype, relationship.target_ref
            )
            if not allowed:
                raise ValueError("OPC_EXTERNAL_RELATIONSHIP_UNSAFE")
            clone.load_rel(
                relationship.reltype, relationship.target_ref, relationship.rId,
                is_external=True,
            )
        else:
            clone.load_rel(
                relationship.reltype,
                _copy_opc_part_tree(relationship.target_part, target_doc, copied_parts, used),
                relationship.rId,
            )
    return clone


def preserve_source_note_parts(source_path, target_doc) -> tuple[str, ...]:
    """Preserve source footnote/endnote OPC parts in a rebuilt DOCX.

    This is package mechanics only. It never invents note text, changes note
    IDs or merges conflicting source/generated notes. A collision fails closed
    to avoid silently truncating either note collection.
    """
    from docx import Document as OpenDocument

    # Source may be the already-open, preflight-validated OPC document.
    # Reopening its original filepath can resurrect repaired corruption.
    source = source_path if hasattr(source_path, "part") else OpenDocument(str(source_path))
    suffixes = ("/footnotes", "/endnotes")
    source_rels = tuple(
        rel for rel in source.part.rels.values()
        if rel.reltype.endswith(suffixes) and not rel.is_external
    )
    if not source_rels:
        return ()
    existing = {
        rel.reltype: rel for rel in target_doc.part.rels.values()
        if rel.reltype.endswith(suffixes)
    }
    copy_cache = {}
    used = {str(part.partname) for part in target_doc.part.package.iter_parts()}

    preserved = []
    for relation in source_rels:
        old = existing.get(relation.reltype)
        if old is not None:
            if old.is_external or old.target_part.blob != relation.target_part.blob:
                raise ValueError("NOTE_PART_CONFLICT")
            preserved.append(relation.reltype.rsplit("/", 1)[-1])
            continue
        new_part = _copy_opc_part_tree(relation.target_part, target_doc, copy_cache, used)
        target_doc.part.relate_to(new_part, relation.reltype)
        preserved.append(relation.reltype.rsplit("/", 1)[-1])
    return tuple(preserved)


def preserve_source_section_headers(source_path, target_doc) -> tuple[int, ...]:
    """Preserve explicit source section header/footer parts if positions match.

    If generated layout has a different section count or already owns one of
    the same header/footer slots, fail closed instead of silently dropping
    source content or overwriting the template's header. This is a restricted
    positional mapping, NOT an inference from WPS page/Range coordinates.
    """
    from copy import deepcopy
    from docx import Document as OpenDocument
    from docx.oxml.ns import qn

    source = OpenDocument(str(source_path))
    source_sections = list(source.sections)
    target_sections = list(target_doc.sections)
    refs = [
        tuple(node for node in section._sectPr
              if node.tag in {qn("w:headerReference"), qn("w:footerReference")})
        for section in source_sections
    ]
    if not any(refs):
        return ()
    if len(refs) != len(target_sections):
        raise ValueError("SECTION_SOURCE_MAPPING_UNRESOLVED")
    used = {str(part.partname) for part in target_doc.part.package.iter_parts()}
    cache = {}
    preserved = []
    # Validate all mapping slots before modifying the destination document.
    for index, source_refs in enumerate(refs):
        existing = {
            (node.tag, node.get(qn("w:type"), "default")): node
            for node in target_sections[index]._sectPr
            if node.tag in {qn("w:headerReference"), qn("w:footerReference")}
        }
        for ref in source_refs:
            slot = (ref.tag, ref.get(qn("w:type"), "default"))
            rid = ref.get(qn("r:id"))
            if slot in existing and ref.tag != qn("w:footerReference"):
                raise ValueError("SECTION_HEADER_FOOTER_CONFLICT")
            if not rid or rid not in source.part.rels:
                raise ValueError("SECTION_REFERENCE_UNRESOLVED")
    for index, source_refs in enumerate(refs):
        target_xml = target_sections[index]._sectPr
        target_refs = {
            (node.tag, node.get(qn("w:type"), "default")): node
            for node in target_xml
            if node.tag in {qn("w:headerReference"), qn("w:footerReference")}
        }
        for source_ref in reversed(source_refs):
            rel = source.part.rels[source_ref.get(qn("r:id"))]
            if rel.is_external:
                raise ValueError("SECTION_REFERENCE_UNSAFE")
            slot = (source_ref.tag, source_ref.get(qn("w:type"), "default"))
            if slot in target_refs:
                # Paper's generated PAGE field owns its footer; append source
                # paragraphs without replacing that field or its relationship.
                old_ref = target_refs[slot]
                target_part = target_doc.part.rels[old_ref.get(qn("r:id"))].target_part
                source_part = rel.target_part
                for child in source_part.element:
                    copied_node = deepcopy(child)
                    for node in copied_node.iter():
                        for attr, value in list(node.attrib.items()):
                            if not attr.startswith(
                                "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
                            ):
                                continue
                            source_child_rel = source_part.rels.get(value)
                            if source_child_rel is None or source_child_rel.is_external:
                                raise ValueError("SECTION_REFERENCE_UNRESOLVED")
                            related_part = _copy_opc_part_tree(
                                source_child_rel.target_part, target_doc, cache, used
                            )
                            node.set(
                                attr, target_part.relate_to(related_part, source_child_rel.reltype)
                            )
                    target_part.element.append(copied_node)
            else:
                copied = _copy_opc_part_tree(rel.target_part, target_doc, cache, used)
                target_rid = target_doc.part.relate_to(copied, rel.reltype)
                ref = deepcopy(source_ref)
                ref.set(qn("r:id"), target_rid)
                target_xml.insert(0, ref)
            preserved.append(index)
        if source_sections[index].different_first_page_header_footer:
            target_sections[index].different_first_page_header_footer = True
    if source.settings.odd_and_even_pages_header_footer:
        target_doc.settings.odd_and_even_pages_header_footer = True
    return tuple(sorted(set(preserved)))


__all__ = [
    "dedupe_zip_entries",
    "sanitize_disallowed_chart_external_relationships",
    "preserve_source_note_parts",
    "preserve_source_section_headers",
]
