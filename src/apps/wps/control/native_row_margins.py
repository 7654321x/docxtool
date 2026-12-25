"""WPS live table-row serialization equivalence; never modifies the open document."""


def strip_redundant_wps_row_margins(root):
    """On a comparison copy, eliminate only a complete, exactly inherited row margin.

    WPS may add/remove this one redundant direct row property on serializing an
    open document. Keep all incomplete/typed/attributed/other table properties;
    in particular, retain a witnessed row-border subtree exactly.
    """
    w = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    for table in root.iter(w + "tbl"):
        properties = table.findall(w + "tblPr")
        if len(properties) != 1:
            continue
        margins = properties[0].findall(w + "tblCellMar")
        if len(margins) != 1:
            continue
        margin = margins[0]
        if (margin.attrib or margin.text and margin.text.strip() or len(margin) != 4
                or [side.tag for side in margin] != [w + edge for edge in ("top", "left", "bottom", "right")]
                or any(len(side) or side.text and side.text.strip() or side.tail and side.tail.strip()
                       or list(side.attrib) != [w + "w", w + "type"]
                       or side.get(w + "type") != "dxa"
                       or not side.get(w + "w", "").isascii()
                       or not side.get(w + "w", "").isdecimal() for side in margin)):
            continue
        default = {side.tag: dict(side.attrib) for side in margin}
        for row in table.findall(w + "tr"):
            exceptions = row.findall(w + "tblPrEx")
            if len(exceptions) != 1:
                continue
            exc = exceptions[0]
            if exc.attrib or exc.text and exc.text.strip() or exc.tail and exc.tail.strip():
                continue
            children = [child.tag for child in exc]
            if children == [w + "tblCellMar"]:
                override = exc[0]
            elif children == [w + "tblBorders", w + "tblCellMar"] and not (exc[0].tail or "").strip():
                override = exc[1]
            else:
                continue
            if (override.attrib or override.text and override.text.strip() or override.tail and override.tail.strip()
                    or len(override) != 4 or [side.tag for side in override] != list(default)
                    or any(len(side) or side.text and side.text.strip() or side.tail and side.tail.strip()
                           or list(side.attrib.items()) != list(default[side.tag].items()) for side in override)):
                continue
            if len(exc) == 1:
                row.remove(exc)
            else:
                exc.remove(override)
