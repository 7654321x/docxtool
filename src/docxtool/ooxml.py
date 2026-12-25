"""Shared low-level OOXML ordering and safe XML parsing mechanics."""

from __future__ import annotations

from lxml import etree


_UNSAFE_XML_MARKERS = (b"<!doctype", b"<!entity")


class UnsafeXmlError(ValueError):
    """Raised when an OOXML part contains a DTD or entity declaration."""


def local_name(element_or_tag) -> str:
    tag = getattr(element_or_tag, "tag", element_or_tag)
    text = str(tag)
    if "}" in text:
        return text.rsplit("}", 1)[1]
    if ":" in text:
        return text.rsplit(":", 1)[1]
    return text


def insert_ordered(parent, child, order: tuple[str, ...]) -> None:
    rank = {name: index for index, name in enumerate(order)}
    child_rank = rank.get(local_name(child), len(order))
    for index, existing in enumerate(parent):
        if rank.get(local_name(existing), len(order)) > child_rank:
            parent.insert(index, child)
            return
    parent.append(child)


def replace_first_append(parent, tag: str, element) -> None:
    """Keep Official's historical replace-first-and-append XML semantics.

    Unlike set_unique_ordered this deliberately removes only the first
    matching child and does not sort or remove other duplicates. This is
    a compatibility primitive, not an OOXML canonical ordering policy.
    """
    existing = parent.find(tag)
    if existing is not None:
        parent.remove(existing)
    parent.append(element)


def set_unique_ordered(parent, tag: str, element, order: tuple[str, ...]) -> None:
    for existing in list(parent.findall(tag)):
        parent.remove(existing)
    insert_ordered(parent, element, order)


def sort_known_children(parent, order: tuple[str, ...]) -> None:
    children = list(parent)
    if len(children) < 2:
        return
    rank = {name: index for index, name in enumerate(order)}
    ordered = [
        child
        for _, child in sorted(
            enumerate(children),
            key=lambda item: (rank.get(local_name(item[1]), len(order)), item[0]),
        )
    ]
    if ordered != children:
        for child in children:
            parent.remove(child)
        for child in ordered:
            parent.append(child)


def ensure_safe_xml(data: bytes | bytearray | memoryview | str) -> bytes:
    """Return XML bytes after rejecting DTD/entity declarations anywhere in the part."""

    payload = data.encode("utf-8") if isinstance(data, str) else bytes(data)
    lowered = payload.lower()
    if any(marker in lowered for marker in _UNSAFE_XML_MARKERS):
        raise UnsafeXmlError("DTD and entity declarations are not allowed in OOXML parts")
    return payload


def parse_xml(
    data: bytes | bytearray | memoryview | str,
    *,
    remove_blank_text: bool = False,
):
    """Parse one OOXML/XML part with DTD, entity expansion, and network access disabled."""

    payload = ensure_safe_xml(data)
    parser = etree.XMLParser(
        resolve_entities=False,
        load_dtd=False,
        no_network=True,
        recover=False,
        remove_blank_text=remove_blank_text,
    )
    return etree.fromstring(payload, parser=parser)


__all__ = [
    "UnsafeXmlError",
    "ensure_safe_xml",
    "insert_ordered",
    "local_name",
    "parse_xml",
    "replace_first_append",
    "set_unique_ordered",
    "sort_known_children",
]
