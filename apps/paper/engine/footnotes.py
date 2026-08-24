from __future__ import annotations

import re

from docx.oxml import OxmlElement
from docx.oxml.ns import qn

from ..core.models import StyleRule
from ..infra.logging_utils import log_event


FN_PATTERN = re.compile(r"\[(\d+)\]")
CITATION_PATTERN = re.compile(r"\[(?:\d+\s*(?:[-–—,，、]\s*\d+\s*)*)\]")


FONT_SIZE_PT = {
    "初号": 42,
    "小初": 36,
    "一号": 26,
    "小一": 24,
    "二号": 22,
    "小二": 18,
    "三号": 16,
    "小三": 15,
    "四号": 14,
    "小四": 12,
    "五号": 10.5,
    "小五": 9,
    "六号": 7.5,
    "小六": 6.5,
    "七号": 5.5,
    "八号": 5,
    "鍒濆彿": 42,
    "灏忓垵": 36,
    "涓€鍙?": 26,
    "灏忎竴": 24,
    "浜屽彿": 22,
    "灏忎簩": 18,
    "涓夊彿": 16,
    "灏忎笁": 15,
    "鍥涘彿": 14,
    "灏忓洓": 12,
    "浜斿彿": 10.5,
    "灏忎簲": 9,
    "鍏彿": 7.5,
    "灏忓叚": 6.5,
    "涓冨彿": 5.5,
    "鍏彿": 5,
}

PPR_ORDER = ("pStyle", "widowControl", "numPr", "tabs", "wordWrap", "autoSpaceDE", "autoSpaceDN", "spacing", "ind", "jc", "outlineLvl", "rPr")
RPR_ORDER = ("rStyle", "rFonts", "b", "i", "color", "spacing", "w", "kern", "position", "sz", "szCs", "highlight", "u", "vertAlign")
SETTINGS_ORDER = ("writeProtection", "view", "zoom", "proofState", "defaultTabStop", "characterSpacingControl", "updateFields", "footnotePr", "endnotePr", "compat", "rsids", "mathPr", "themeFontLang")
FOOTNOTES_ORDER = ("footnotePr", "footnote")


def _local_name(element_or_tag) -> str:
    tag = getattr(element_or_tag, "tag", element_or_tag)
    text = str(tag)
    if "}" in text:
        return text.rsplit("}", 1)[1]
    if ":" in text:
        return text.rsplit(":", 1)[1]
    return text


def _insert_ordered(parent, child, order: tuple[str, ...]) -> None:
    rank = {name: index for index, name in enumerate(order)}
    child_rank = rank.get(_local_name(child), len(order))
    for index, existing in enumerate(parent):
        if rank.get(_local_name(existing), len(order)) > child_rank:
            parent.insert(index, child)
            return
    parent.append(child)


def _set_unique_ordered(parent, tag: str, element, order: tuple[str, ...]) -> None:
    for existing in list(parent.findall(tag)):
        parent.remove(existing)
    _insert_ordered(parent, element, order)


def _number(value) -> float | None:
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    match = re.search(r"-?\d+(?:\.\d+)?", str(value))
    return float(match.group(0)) if match else None


def _font_size_half_points(value) -> str:
    text = str(value or "").strip()
    pt = FONT_SIZE_PT.get(text)
    if pt is None:
        pt = _number(value)
    if pt is None:
        pt = 9
    return str(int(round(pt * 2)))


def _font_size_points(value) -> float:
    text = str(value or "").strip()
    pt = FONT_SIZE_PT.get(text)
    if pt is None:
        pt = _number(value)
    return float(pt if pt is not None else 9)


def _indent_chars(value) -> float | None:
    if value is None:
        return None
    text = str(value).strip().lower()
    if any(unit in text for unit in ("cm", "厘米", "公分", "pt", "磅", "point")):
        return None
    return _number(value)


def _indent_twips(value, *, font_size) -> int:
    chars = _indent_chars(value)
    if chars is not None:
        return int(round(chars * _font_size_points(font_size) * 20))
    text = str(value or "").strip().lower()
    number = _number(value)
    if number is None:
        return 0
    if any(unit in text for unit in ("cm", "厘米", "公分")):
        return int(round(number * 567))
    if any(unit in text for unit in ("pt", "磅", "point")):
        return int(round(number * 20))
    return int(round(number * _font_size_points(font_size) * 20))


def _line_spacing_attrs(value) -> dict[str, str]:
    amount = _number(value)
    if amount is None:
        return {"line": "240", "lineRule": "exact"}
    if amount < 5:
        return {"line": str(int(round(amount * 240))), "lineRule": "auto"}
    return {"line": str(int(round(amount * 20))), "lineRule": "exact"}


def _line_space_lines(value) -> str:
    amount = _number(value)
    if amount is None:
        return "0"
    return str(max(0, int(round(amount * 100))))


def _footnote_style(style_rule: StyleRule | None) -> dict[str, object]:
    properties = style_rule.properties if style_rule else {}
    font_size = properties.get("font_size") or "小五"
    first_line_indent = properties.get("first_line_indent") if properties.get("first_line_indent") is not None else "2字符"
    return {
        "font": properties.get("font") or "宋体",
        "font_size": font_size,
        "line_spacing": properties.get("line_spacing") if properties.get("line_spacing") is not None else 12,
        "space_before": properties.get("space_before") if properties.get("space_before") is not None else 0,
        "space_after": properties.get("space_after") if properties.get("space_after") is not None else 0,
        "first_line_indent_chars": _indent_chars(first_line_indent),
        "first_line_indent_twips": _indent_twips(first_line_indent, font_size=font_size),
    }


class FootnoteManager:
    """Collect footnote references and build the Word footnotes part."""

    def __init__(self, style_rule: StyleRule | None = None) -> None:
        self._notes: list[tuple[int, str]] = []
        self._run_refs: list[tuple[object, int]] = []
        self._id_counter = 1
        self._used_ids: set[int] = set()
        self._style_rule = style_rule

    @property
    def has_notes(self) -> bool:
        return bool(self._notes)

    def add_footnote(self, run, text: str, fn_id: int | None = None) -> int:
        if fn_id is None or fn_id <= 0 or fn_id in self._used_ids:
            while self._id_counter in self._used_ids:
                self._id_counter += 1
            fn_id = self._id_counter
            self._id_counter += 1
        else:
            self._id_counter = max(self._id_counter, fn_id + 1)

        self._used_ids.add(fn_id)
        self._notes.append((fn_id, text))
        self._run_refs.append((run, fn_id))
        log_event("footnote.add", footnote_id=fn_id, text_preview=text[:80])
        return fn_id

    def apply_references(self) -> None:
        log_event("footnote.apply_references.start", reference_count=len(self._run_refs))
        for run, fn_id in self._run_refs:
            para_elem = run._element.getparent()
            insert_pos = para_elem.index(run._element) + 1
            para_elem.insert(insert_pos, _make_reference_run("["))
            para_elem.insert(insert_pos + 1, _make_reference_run(fn_id=fn_id))
            para_elem.insert(insert_pos + 2, _make_reference_run("]"))
        log_event("footnote.apply_references.done", reference_count=len(self._run_refs))

    def build_footnotes_part(self, docx) -> None:
        if not self._notes:
            log_event("footnote.build.skipped", reason="no_notes")
            return
        log_event("footnote.build.start", note_count=len(self._notes))

        from docx.opc.packuri import PackURI
        from docx.opc.part import Part
        from lxml import etree

        footnotes_part = None
        for rel in docx.part.rels.values():
            if "footnotes" in rel.reltype:
                footnotes_part = rel.target_part
                break

        if footnotes_part is None:
            xml_init = (
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<w:footnotes xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                '<w:footnote w:type="separator" w:id="-1">'
                '<w:p><w:pPr><w:spacing w:before="0" w:after="60"/></w:pPr>'
                '<w:r><w:separator/></w:r></w:p></w:footnote>'
                '<w:footnote w:type="continuationSeparator" w:id="0">'
                '<w:p><w:pPr><w:spacing w:before="0" w:after="60"/></w:pPr>'
                '<w:r><w:continuationSeparator/></w:r></w:p></w:footnote>'
                "</w:footnotes>"
            )
            footnotes_part = Part(
                PackURI("/word/footnotes.xml"),
                "application/vnd.openxmlformats-officedocument.wordprocessingml.footnotes+xml",
                xml_init.encode("utf-8"),
                docx.part.package,
            )
            docx.part.relate_to(
                footnotes_part,
                "http://schemas.openxmlformats.org/officeDocument/2006/relationships/footnotes",
            )

        root = etree.fromstring(footnotes_part.blob)
        for old in root.findall(qn("w:footnotePr")):
            root.remove(old)
        footnote_pr = etree.Element(qn("w:footnotePr"))
        num_fmt = etree.SubElement(footnote_pr, qn("w:numFmt"))
        num_fmt.set(qn("w:val"), "decimal")
        num_start = etree.SubElement(footnote_pr, qn("w:numStart"))
        num_start.set(qn("w:val"), "1")
        num_restart = etree.SubElement(footnote_pr, qn("w:numRestart"))
        num_restart.set(qn("w:val"), "eachPage")
        _set_unique_ordered(root, qn("w:footnotePr"), footnote_pr, FOOTNOTES_ORDER)

        _apply_settings_footnote_policy(docx)

        for fn_id, text in self._notes:
            _append_footnote(root, fn_id, text, self._style_rule)

        footnotes_part._blob = etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)
        log_event("footnote.build.done", note_count=len(self._notes))


def add_runs_with_footnotes(para, text: str, footnotes: dict[int, str], manager: FootnoteManager):
    log_event("add_runs_with_footnotes.start", text_preview=text[:80], known_footnotes=sorted(footnotes))
    runs = []
    pos = 0
    used_markers: set[int] = set()

    for match in CITATION_PATTERN.finditer(text):
        marker = match.group(0)
        footnote_match = FN_PATTERN.fullmatch(marker)
        fn_id = int(footnote_match.group(1)) if footnote_match else None
        if match.start() > pos:
            runs.append(para.add_run(text[pos:match.start()]))
        if fn_id is not None and fn_id in footnotes:
            anchor = para.add_run("")
            anchor.font.superscript = True
            runs.append(anchor)
            manager.add_footnote(anchor, footnotes.get(fn_id, ""), fn_id=fn_id)
            used_markers.add(fn_id)
        else:
            runs.append(_add_superscript_text_run(para, marker))
        pos = match.end()

    if pos < len(text):
        runs.append(para.add_run(text[pos:]))
    if not runs:
        runs.append(para.add_run(""))

    for fn_id in sorted(set(footnotes) - used_markers):
        manager.add_footnote(runs[-1], footnotes[fn_id], fn_id=fn_id)

    log_event("add_runs_with_footnotes.done", run_count=len(runs), used_markers=sorted(used_markers))
    return runs


def footnote_ids_in_text(text: str) -> list[int]:
    return [int(match.group(1)) for match in FN_PATTERN.finditer(text)]


def _add_superscript_text_run(para, text: str):
    run = para.add_run(text)
    run.font.superscript = True
    return run


def _make_reference_run(text: str | None = None, *, fn_id: int | None = None):
    run = OxmlElement("w:r")
    r_pr = OxmlElement("w:rPr")
    r_fonts = OxmlElement("w:rFonts")
    r_fonts.set(qn("w:ascii"), "Times New Roman")
    r_fonts.set(qn("w:hAnsi"), "Times New Roman")
    r_fonts.set(qn("w:eastAsia"), "Times New Roman")
    _insert_ordered(r_pr, r_fonts, RPR_ORDER)
    sz = OxmlElement("w:sz")
    sz.set(qn("w:val"), "24")
    _insert_ordered(r_pr, sz, RPR_ORDER)
    vert_align = OxmlElement("w:vertAlign")
    vert_align.set(qn("w:val"), "superscript")
    _insert_ordered(r_pr, vert_align, RPR_ORDER)
    run.append(r_pr)

    if fn_id is not None:
        ref = OxmlElement("w:footnoteReference")
        ref.set(qn("w:id"), str(fn_id))
        run.append(ref)
    elif text is not None:
        t_el = OxmlElement("w:t")
        t_el.set(qn("xml:space"), "preserve")
        t_el.text = text
        run.append(t_el)
    return run


def _apply_settings_footnote_policy(docx) -> None:
    settings = docx.settings
    settings_elem = settings._element
    for old in settings_elem.findall(qn("w:footnotePr")):
        settings_elem.remove(old)
    footnote_pr = OxmlElement("w:footnotePr")
    num_fmt = OxmlElement("w:numFmt")
    num_fmt.set(qn("w:val"), "decimal")
    footnote_pr.append(num_fmt)
    num_start = OxmlElement("w:numStart")
    num_start.set(qn("w:val"), "1")
    footnote_pr.append(num_start)
    num_restart = OxmlElement("w:numRestart")
    num_restart.set(qn("w:val"), "eachPage")
    footnote_pr.append(num_restart)
    _set_unique_ordered(settings_elem, qn("w:footnotePr"), footnote_pr, SETTINGS_ORDER)


def _append_footnote(root, fn_id: int, text: str, style_rule: StyleRule | None = None) -> None:
    from lxml import etree

    style = _footnote_style(style_rule)
    font = str(style["font"])
    size = _font_size_half_points(style["font_size"])

    fn = etree.Element(qn("w:footnote"))
    fn.set(qn("w:id"), str(fn_id))
    paragraph = etree.SubElement(fn, qn("w:p"))
    p_pr = etree.SubElement(paragraph, qn("w:pPr"))
    p_style = etree.Element(qn("w:pStyle"))
    p_style.set(qn("w:val"), "FootnoteText")
    _insert_ordered(p_pr, p_style, PPR_ORDER)
    widow_control = etree.Element(qn("w:widowControl"))
    widow_control.set(qn("w:val"), "0")
    _insert_ordered(p_pr, widow_control, PPR_ORDER)
    spacing = etree.Element(qn("w:spacing"))
    for key, value in _line_spacing_attrs(style["line_spacing"]).items():
        spacing.set(qn(f"w:{key}"), value)
    spacing.set(qn("w:beforeLines"), _line_space_lines(style["space_before"]))
    spacing.set(qn("w:afterLines"), _line_space_lines(style["space_after"]))
    _insert_ordered(p_pr, spacing, PPR_ORDER)
    indent = etree.Element(qn("w:ind"))
    first_line_chars = style.get("first_line_indent_chars")
    if first_line_chars is not None:
        indent.set(qn("w:firstLineChars"), str(int(round(float(first_line_chars) * 100))))
    indent.set(qn("w:firstLine"), str(style["first_line_indent_twips"]))
    _insert_ordered(p_pr, indent, PPR_ORDER)

    _append_text_run(paragraph, "[", east_asia="Times New Roman", size=size)

    ref_run = etree.SubElement(paragraph, qn("w:r"))
    r_pr = etree.SubElement(ref_run, qn("w:rPr"))
    _append_fonts(r_pr, east_asia="Times New Roman")
    sz = etree.Element(qn("w:sz"))
    sz.set(qn("w:val"), size)
    _insert_ordered(r_pr, sz, RPR_ORDER)
    etree.SubElement(ref_run, qn("w:footnoteRef"))
    _append_text_run(paragraph, "] ", east_asia="Times New Roman", size=size)
    _append_text_run(paragraph, text, east_asia=font, size=size)
    _insert_ordered(root, fn, FOOTNOTES_ORDER)


def _append_text_run(paragraph, text: str, *, east_asia: str, size: str) -> None:
    from lxml import etree

    run = etree.SubElement(paragraph, qn("w:r"))
    r_pr = etree.SubElement(run, qn("w:rPr"))
    _append_fonts(r_pr, east_asia=east_asia)
    sz = etree.Element(qn("w:sz"))
    sz.set(qn("w:val"), size)
    _insert_ordered(r_pr, sz, RPR_ORDER)
    t_el = etree.SubElement(run, qn("w:t"))
    t_el.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
    t_el.text = text


def _append_fonts(r_pr, *, east_asia: str) -> None:
    from lxml import etree

    fonts = etree.Element(qn("w:rFonts"))
    fonts.set(qn("w:ascii"), "Times New Roman")
    fonts.set(qn("w:hAnsi"), "Times New Roman")
    fonts.set(qn("w:eastAsia"), east_asia)
    _insert_ordered(r_pr, fonts, RPR_ORDER)
