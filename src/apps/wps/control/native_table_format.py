"""Bind only opt-in, Engine-produced table formatting to physical WPS ranges.

Never copy the rendered table. Project checked properties onto a private copy
of the source, then let the normal style/structure fingerprint prove the rest.
"""
from __future__ import annotations

from copy import deepcopy
from hashlib import sha256

from docx.oxml import OxmlElement
from docx.oxml.ns import qn

from docxtool.document.source_tape import utf16_length

from .native_row_margins import strip_redundant_wps_row_margins

_SIDES = ("top", "left", "bottom", "right")
_WPS_AUTO_COLUMN_TWIPS = 4153  # Measured equal-column source, not a sizing default.
_ALIGNMENT = {"left": 0, "center": 1, "right": 2}
_TRUE = {"1", "true", "on"}
_FALSE = {"0", "false", "off"}
_LINE_BREAK_FIELDS = {"kinsoku": "far_east_line_break", "overflowPunct": "hanging_punctuation"}


class TableFormatError(ValueError):
    def __init__(self, table, field, paragraph=None):
        self.code = "WPS_NATIVE_PLAN_TABLE_PROPERTY_UNSUPPORTED"
        self.evidence = {
            "property_origin": "native_table", "property_name": field,
            "table_index": table["table_index"],
        }
        if paragraph:
            self.evidence.update({k: paragraph[k] for k in (
                "row_index", "cell_index", "paragraph_index", "host_paragraph_index",
            ) if k in paragraph})
        super().__init__(self.code)


def _node(parent, key):
    return parent.find(qn("w:" + key)) if parent is not None else None


def _flag(parent, key):
    node = _node(parent, key)
    return node is not None and node.get(qn("w:val"), "1") in _TRUE


def _flag_changed(before, after, key):
    left, right = _node(before, key), _node(after, key)
    return left is not right and (left is None or right is None or left.attrib != right.attrib)


def _measure(el, unit):
    if el is not None and el.get(qn("w:type")) == unit:
        raw = el.get(qn("w:w"), "")
        if raw.isascii() and raw.isdecimal() and len(raw) <= 8:
            return int(raw)
    return None


def _padding(tbl_pr):
    margin = _node(tbl_pr, "tblCellMar")
    return {side: _measure(_node(margin, side), "dxa") for side in _SIDES}


def _cells(table):
    for ri, row in enumerate(table.tr_lst):
        for ci, cell in enumerate(row.tc_lst):
            for pi, paragraph in enumerate(cell.p_lst):
                yield (ri, ci, pi), paragraph


def _plain(p):
    return all(child.tag in (qn("w:r"), qn("w:pPr")) for child in p) and all(
        child.tag in (qn("w:rPr"), qn("w:t"), qn("w:tab"), qn("w:br"), qn("w:cr"))
        for r in p.r_lst for child in r
    )


def _alignment(p):
    jc = _node(p.pPr, "jc")
    return jc.get(qn("w:val")) if jc is not None else None


def _paragraph_ops(table, left, right, anchors, config, table_line_break):
    for (pos, p), (other, q) in zip(_cells(left), _cells(right)):
        ri, ci, pi = pos
        op = {"row_index": ri, "cell_index": ci, "paragraph_index": pi}
        if pos != other:
            raise TableFormatError(table, "cell_binding", op)
        if config.get("smart_alignment") and _alignment(p) != _alignment(q):
            if _alignment(q) not in _ALIGNMENT:
                raise TableFormatError(table, "Alignment", op)
            op["alignment"] = _ALIGNMENT[_alignment(q)]
        if ri == 0 and config.get("header_bold") and any(
            _flag_changed(a.rPr, b.rPr, "b") for a, b in zip(p.r_lst, q.r_lst)
        ):
            if not q.r_lst or not all(_flag(r.rPr, "b") for r in q.r_lst):
                raise TableFormatError(table, "Bold", op)
            op["bold"] = True
        if table_line_break:
            for tag, key in _LINE_BREAK_FIELDS.items():
                source, target = _node(p.pPr, tag), _node(q.pPr, tag)
                if target is None or source is not None and source.attrib == target.attrib:
                    continue
                value = target.get(qn("w:val"), "1")
                if value not in _TRUE | _FALSE or not p.text.strip():
                    raise TableFormatError(table, tag, op)
                op[key] = value in _TRUE
        if not any(key in op for key in ("alignment", "bold", *_LINE_BREAK_FIELDS.values())):
            continue
        anchor = anchors.get(p)
        if not anchor or not _plain(p) or not _plain(q) or p.text != q.text or anchor["raw_text"] != p.text:
            raise TableFormatError(table, "cell_binding", op)
        if op.get("bold") and not p.text:
            raise TableFormatError(table, "Bold", op)
        op.update({k: anchor[k] for k in ("host_paragraph_index", "range_start", "range_end")})
        op.update(text_length_utf16=utf16_length(p.text), text_sha256=sha256(p.text.encode("utf-8")).hexdigest())
        yield op


def build_table_plan(src, out, host_snapshot, table_format, *, table_line_break=False, protected=None):
    """Call only for a whole-document render, after _host_rows proved the snapshot."""
    if not table_format or table_format.get("enabled") is not True:
        if not table_line_break:
            return []
        table_format = {}
    rows = (r for r in host_snapshot["paragraphs"] if r["is_in_table"] and not r.get("is_table_row_end"))
    physical = (p for tbl in src.tables for p in tbl._tbl.iter(qn("w:p"))
                if not any(a.tag == qn("w:p") for a in p.iterancestors()))
    anchors = dict(zip(physical, rows))
    result = []
    for idx, (before, after) in enumerate(zip(src.tables, out.tables)):
        left, right = before._tbl, after._tbl
        record = {"table_index": idx}
        if table_format.get("width_pct") is not None:
            width = _measure(_node(right.tblPr, "tblW"), "pct")
            if width is None or not 500 <= width <= 5000:
                raise TableFormatError(record, "PreferredWidth")
            if width != _measure(_node(left.tblPr, "tblW"), "pct"):
                record["width_pct"] = width / 50
        if table_format.get("cell_margin_cm") is not None:
            padding = _padding(right.tblPr)
            if any(v is None or v > 567 for v in padding.values()):
                raise TableFormatError(record, "Padding")
            if padding != _padding(left.tblPr):
                record["padding_pt"] = {side: value / 20 for side, value in padding.items()}
        if table_format.get("header_repeat") and left.tr_lst and right.tr_lst:
            if not _flag(right.tr_lst[0].trPr, "tblHeader"):
                raise TableFormatError(record, "HeadingFormat")
            if _flag_changed(left.tr_lst[0].trPr, right.tr_lst[0].trPr, "tblHeader"):
                record["header_repeat"] = True
        paragraphs = list(_paragraph_ops(record, left, right, anchors, table_format, table_line_break))
        if paragraphs:
            record["paragraphs"] = paragraphs
        if len(record) == 1:
            continue
        # Collection ordinals cannot identify a nested table or a merged cell
        # reliably. Table-level width/padding do not depend on cell indexing.
        nested = bool(left.xpath(".//w:tbl"))
        if nested or (paragraphs and left.xpath(".//w:gridSpan | .//w:vMerge | .//w:hMerge")):
            if protected is None:
                if nested:
                    raise TableFormatError(record, "nested_table")
                raise TableFormatError(record, "merged_cell", paragraphs[0])
            protected.append(record)
            continue
        result.append(record)
    return result


def _put(parent, target, key, attrs, table, paragraph=None):
    """Set exactly one proven leaf. Extra nodes/attributes remain fingerprinted."""
    children = target.findall(qn("w:" + key)) if target is not None else []
    if parent is None or len(children) != 1:
        raise TableFormatError(table, key, paragraph)
    expected = children[0]
    if isinstance(attrs, bool):
        if expected.get(qn("w:val"), "1") not in (_TRUE if attrs else _FALSE):
            raise TableFormatError(table, key, paragraph)
        attrs = {"val": expected.get(qn("w:val"))}
    prop = _node(parent, key)
    if prop is None:
        prop = OxmlElement("w:" + key)
        parent.insert(target.index(expected), prop)
    for name, value in attrs.items():
        attr = qn("w:" + name)
        if expected.get(attr) != value:
            raise TableFormatError(table, key, paragraph)
        if value is None:
            prop.attrib.pop(attr, None)
        else:
            prop.set(attr, value)
    return prop


def project_table(left, right, table):
    """Recreate the exact planned deltas, never the observed table contents."""
    clone = deepcopy(left)
    if "width_pct" in table:
        _put(clone.tblPr, right.tblPr, "tblW", {
            "type": "pct", "w": str(round(table["width_pct"] * 50)),
        }, table)
    if "padding_pt" in table:
        margins = _put(clone.tblPr, right.tblPr, "tblCellMar", {}, table)
        target = _node(right.tblPr, "tblCellMar")
        for side, pt in table["padding_pt"].items():
            _put(margins, target, side, {"type": "dxa", "w": str(round(pt * 20))}, table)
    if table.get("header_repeat"):
        if not clone.tr_lst or not right.tr_lst:
            raise TableFormatError(table, "HeadingFormat")
        _put(clone.tr_lst[0].get_or_add_trPr(), right.tr_lst[0].trPr, "tblHeader", True, table)
    if table.get("paragraphs"):
        before, after = dict(_cells(clone)), dict(_cells(right))
        for op in table["paragraphs"]:
            pos = (op["row_index"], op["cell_index"], op["paragraph_index"])
            p, q = before.get(pos), after.get(pos)
            if p is None or q is None or p.text != q.text or len(p.r_lst) != len(q.r_lst):
                raise TableFormatError(table, "cell_binding", op)
            for tag, key in _LINE_BREAK_FIELDS.items():
                if key in op:
                    _put(p.get_or_add_pPr(), q.pPr, tag, op[key], table, op)
            if "alignment" in op:
                _put(p.get_or_add_pPr(), q.pPr, "jc", {"val": ("left", "center", "right")[op["alignment"]]}, table, op)
            if op.get("bold"):
                for old, new in zip(p.r_lst, q.r_lst):
                    _put(old.get_or_add_rPr(), new.rPr, "b", True, table, op)
    return clone


def _content_width(doc, planned):
    if len(doc.sections) != 1:
        return None
    section = doc.sections[0]._sectPr
    columns = section.findall(qn("w:cols"))
    if len(columns) != 1 or columns[0].get(qn("w:num")) != "1" or len(columns[0]):
        return None
    result = {}
    for node, name, key in (("pgSz", "w", "PageWidth"), ("pgMar", "left", "LeftMargin"),
                            ("pgMar", "right", "RightMargin"), ("pgMar", "gutter", "Gutter")):
        matches = section.findall(qn("w:" + node))
        if len(matches) != 1:
            return None
        text = matches[0].get(qn("w:" + name), "")
        if not text.isascii() or not text.isdecimal() or len(text) > 8:
            return None
        result[key] = int(text)
        if planned is not None and (key not in planned or result[key] != round(planned[key] * 20)):
            return None
    if result["Gutter"]:
        return None
    return result["PageWidth"] - result["LeftMargin"] - result["RightMargin"]


def project_live_table(left, right, table, source, actual, sections):
    """Project only measured WPS layout effects; keep every tcW and other attribute."""
    # Compare each repeated row margin against its own table default *before*
    # changing the source's default. Real row overrides must remain in the proof.
    before, observed = deepcopy(left), deepcopy(right)
    strip_redundant_wps_row_margins(before)
    strip_redundant_wps_row_margins(observed)
    expected = project_table(before, observed, table)
    if "width_pct" not in table or "padding_pt" not in table or len(sections) != 1:
        return expected, observed
    # Only a single-column page with a simple full-width, equally split 2x2
    # auto table has been established by the captured Writer serializations.
    columns = expected.xpath("./w:tblGrid/w:gridCol")
    widths = [c.get(qn("w:w")) for c in columns]
    if widths == [c.get(qn("w:w")) for c in observed.xpath("./w:tblGrid/w:gridCol")]:
        return expected, observed
    layout = _node(left.tblPr, "tblLayout")
    original = _WPS_AUTO_COLUMN_TWIPS
    if (sections[0].get("section_index") != 0 or not sections[0].get("format")
            or len(left.tr_lst) != 2 or widths != [str(original)] * 2 or _content_width(source, None) != 2 * original
            or _measure(_node(left.tblPr, "tblW"), "auto") != 0
            or _measure(_node(left.tblPr, "tblInd"), "dxa") != 0
            or layout is None or layout.get(qn("w:type")) != "autofit"
            or left.xpath(".//w:tbl | .//w:gridSpan | .//w:vMerge | .//w:hMerge | .//w:tcMar | .//w:tblpPr"
                          " | .//w:gridBefore | .//w:gridAfter | .//w:tblCellSpacing")
            or before.xpath("./w:tr/w:tblPrEx")
            or any(len(row.tc_lst) != 2 or any(_measure(_node(c.tcPr, "tcW"), "dxa") != original
                                              for c in row.tc_lst) for row in left.tr_lst)):
        raise TableFormatError(table, "tblGrid")
    width = _content_width(actual, sections[0]["format"])
    if width is None or width <= 0:
        raise TableFormatError(table, "tblGrid")
    margins = _padding(expected.tblPr)
    # Width is in fiftieths of one percent. WPS rounds the total to the
    # nearest twip (half up) and gives the remaining twip to the last column.
    total = ((width + margins["left"] + margins["right"]) * round(table["width_pct"] * 50) + 2500) // 5000
    target = [str(total // 2), str(total - total // 2)]
    if target != [c.get(qn("w:w")) for c in observed.xpath("./w:tblGrid/w:gridCol")]:
        raise TableFormatError(table, "tblGrid")
    for column, twips in zip(columns, target):
        column.set(qn("w:w"), twips)
    return expected, observed
