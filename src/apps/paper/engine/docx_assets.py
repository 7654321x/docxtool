from __future__ import annotations

from copy import deepcopy

from docxtool.document.importing.relationship_facts import iter_relationship_attributes


def has_relationship_references(element) -> bool:
    return bool(_relationship_attributes(element, include_section_references=False))


def strip_comment_markers(element) -> int:
    """Remove comment anchors that cannot be preserved by a rebuilt package."""
    marker_names = {"commentRangeStart", "commentRangeEnd", "commentReference"}
    markers = [
        (parent, child)
        for parent in element.iter()
        for child in list(parent)
        if _local_name(child) in marker_names
    ]
    for parent, child in markers:
        parent.remove(child)
    return len(markers)


def copy_element_with_relationships(element, *, source_part, target_part, strip_section_breaks: bool = False):
    copied = deepcopy(element)
    if strip_section_breaks:
        _strip_paragraph_section_properties(copied)
    if source_part is None:
        return copied

    for node, attr_name, old_rid in _relationship_attributes(copied):
        rel = source_part.rels.get(old_rid)
        if rel is None:
            continue
        is_external = bool(getattr(rel, "is_external", False))
        target = rel.target_ref if is_external else rel.target_part
        new_rid = target_part.relate_to(target, rel.reltype, is_external=is_external)
        node.set(attr_name, new_rid)
    return copied


def _relationship_attributes(element, *, include_section_references: bool = True) -> list[tuple[object, str, str]]:
    """Compatibility facade for shared OOXML relationship extraction."""
    return list(iter_relationship_attributes(
        element, include_section_references=include_section_references
    ))


def _local_name(element_or_tag) -> str:
    tag = getattr(element_or_tag, "tag", element_or_tag)
    text = str(tag)
    if "}" in text:
        return text.rsplit("}", 1)[1]
    if ":" in text:
        return text.rsplit(":", 1)[1]
    return text


def _strip_paragraph_section_properties(element) -> None:
    for p_pr in list(element.iter()):
        if _local_name(p_pr) != "pPr":
            continue
        for child in list(p_pr):
            if _local_name(child) == "sectPr":
                p_pr.remove(child)
