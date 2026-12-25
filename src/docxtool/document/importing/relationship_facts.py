"""Domain-neutral physical relationship attributes found in OOXML elements.

This only reads r:id/r:embed/r:link-style attributes and does not resolve
relationship targets, interpret URLs, or mutate the source package.
"""

from __future__ import annotations

from collections.abc import Iterator


_REL_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"


def _local_name(element) -> str:
    value = str(getattr(element, "tag", element))
    return value.rsplit("}", 1)[-1].rsplit(":", 1)[-1]


def _is_section_reference(node) -> bool:
    if _local_name(node) not in {"headerReference", "footerReference"}:
        return False
    return any(_local_name(parent) == "sectPr" for parent in node.iterancestors())


def iter_relationship_attributes(
    element, *, include_section_references: bool = True
) -> Iterator[tuple[object, str, str]]:
    """Return original XML node, qualified attribute name and opaque rel ID."""
    for node in element.iter():
        if not include_section_references and _is_section_reference(node):
            continue
        for name, value in node.attrib.items():
            if name.startswith("{" + _REL_NS + "}") and value:
                yield node, name, value


def relationship_ids(
    element, *, include_section_references: bool = True
) -> tuple[str, ...]:
    """Stable first-seen relationship identifiers without any target disclosure."""
    return tuple(dict.fromkeys(
        value for _, _, value in iter_relationship_attributes(
            element, include_section_references=include_section_references
        )
    ))


__all__ = ["iter_relationship_attributes", "relationship_ids"]
