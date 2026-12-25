"""Offline paired output observations. No host, no edits, no user text in the report."""
from __future__ import annotations

from collections import Counter
from difflib import SequenceMatcher
import re

from docx import Document
from docx.oxml import parse_xml
from docx.oxml.ns import qn
from docx.opc.constants import RELATIONSHIP_TYPE as RT

from docxtool.document.effective_format import ParagraphFormatContext, resolve_effective_run_format
from docxtool.document.engine.sections import OFFICIAL_GRID_FONT_SIZE_PT
from docxtool.document.engine.typography import fit_mixed_runs_to_grid
from docxtool.document.text.punctuation import normalize_punctuation_text
from docxtool.document.source_tape import utf16_length
from docxtool.document.verification.web_output import Styles, Unproven, _alignment, _line_spacing
from scripts.wps_paired_corpus_verify import paragraph_role, section_properties, structure

_EFFECTIVE_FIELDS = ("east_asia_font_name", "ascii_font_name", "font_size_pt", "bold")
FONT_FIELDS = (*_EFFECTIVE_FIELDS, "color", "character_spacing_pt")
PARAGRAPH_FIELDS = ("alignment", "indent", "line_spacing", "space_before", "space_after")
STATES = ("ERROR", "UNDETERMINED", "ALLOWED", "MATCH")


def _color(run, paragraph):
    """Never equate automatic, theme or missing color to explicit black."""
    candidates = [run._r.rPr]
    for style in (run.style, paragraph.style):
        seen = set()
        while style is not None and style.style_id not in seen:
            seen.add(style.style_id)
            candidates.append(style.element.find(qn("w:rPr")))
            style = style.base_style
    for rpr in candidates:
        if rpr is None:
            continue
        color = rpr.find(qn("w:color"))
        if color is not None:
            value = color.get(qn("w:val"), "")
            if len(color.attrib) == 1 and re.fullmatch("[0-9a-fA-F]{6}", value):
                return value.upper()
            return None
    return None


def _character_spacing(run, paragraph):
    """Resolve twips in cascade order. A broken style chain cannot prove zero."""
    def layers():
        yield run._r
        for style, reference in ((run.style, run._r.xpath("./w:rPr/w:rStyle/@w:val")),
                                 (paragraph.style, paragraph._p.xpath("./w:pPr/w:pStyle/@w:val"))):
            seen = set()
            while style is not None:
                if style.style_id in seen or (reference and reference != [style.style_id]):
                    raise ValueError
                seen.add(style.style_id)
                yield style.element
                reference = style.element.xpath("./w:basedOn/@w:val")
                style = style.base_style
            if reference:
                raise ValueError
        yield from paragraph.part.styles.element.xpath("./w:docDefaults/w:rPrDefault")

    try:
        for layer in layers():
            props = layer.findall(qn("w:rPr"))
            if len(props) > 1:
                return None
            nodes = props[0].findall(qn("w:spacing")) if props else []
            if nodes:
                value = nodes[0].get(qn("w:val"), "")
                return int(value) / 20 if len(nodes) == 1 and re.fullmatch(r"[+-]?[0-9]+", value) else None
    except (ValueError, KeyError, OverflowError):
        return None
    return 0.0


def _font_spans(p, *, start_utf16=0, stop_utf16=None):
    """Match by UTF-16 intervals across arbitrary run splits, including the last character."""
    permitted = {qn("w:pPr"), qn("w:r"), qn("w:bookmarkStart"), qn("w:bookmarkEnd")}
    if any(n.tag not in permitted or (n.tag in {qn("w:bookmarkStart"), qn("w:bookmarkEnd")}
                                      and (len(n) or n.text)) for n in p._p):
        return
    context = ParagraphFormatContext(p)
    end = 0
    for run in p.runs:
        if not run.text:
            continue
        end += utf16_length(run.text)
        if end <= start_utf16:
            continue
        fmt = resolve_effective_run_format(run, p, context)
        limit = min(end, stop_utf16) if stop_utf16 is not None else end
        yield limit - start_utf16, (fmt.east_asia_font_name, context.font_slot(run, "ascii")[0], fmt.font_size_pt, fmt.bold,
                                   _color(run, p), _character_spacing(run, p))
        if stop_utf16 is not None and end >= stop_utf16:
            break


def _retained_line_grid(original, web, wps, receipt):
    """Only a proven line-only source grid can explain absent Web advance correction."""
    if (receipt.get("preserved_section_layout_verified") is not True
            or receipt.get("structure_verified") is not True
            or not all(len(doc.sections) == 1 for doc in (original, web, wps))):
        return None
    source, target, live = (section_properties(doc, "docGrid")[0] for doc in (original, web, wps))
    if (source != live or len(live) != 1 or len(target) != 1
            or dict(live[0]).get(qn("w:type")) != "lines"
            or dict(target[0]).get(qn("w:type")) not in ("linesAndChars", "snapToChars")):
        return None
    space = dict(target[0]).get(qn("w:charSpace"), "")
    if re.fullmatch(r"-[0-9]{1,6}", space):
        return OFFICIAL_GRID_FONT_SIZE_PT + int(space) / 4096
    return None


def _verified_native_a4(original, web, wps, receipt):
    """Replay the Writer's exact retained-paper rule, including both grid pitches."""
    from apps.wps.control.native_format_plan import _retain_wps_a4

    counts = receipt.get("verified_grid_counts") or {}
    if (receipt.get("structure_verified") is not True or receipt.get("format_applied") is not True
            or not all(len(doc.sections) == 1 for doc in (original, web, wps))
            or not all(type(counts.get(k)) is int and counts[k] > 0 for k in ("chars", "lines"))):
        return False
    def single(doc, field):
        nodes = section_properties(doc, field)[0]
        return dict(nodes[0]) if len(nodes) == 1 else {}

    if (single(web, "pgSz") != {qn("w:w"): "11907", qn("w:h"): "16840"}
            or single(original, "pgSz") != single(wps, "pgSz")
            or single(wps, "pgSz") != {qn("w:w"): "11906", qn("w:h"): "16838"}):
        return False
    margins, grid, live = single(web, "pgMar"), single(web, "docGrid"), single(wps, "docGrid")
    if (margins != single(wps, "pgMar") or margins.get(qn("w:gutter"), "0") != "0"
            or grid.get(qn("w:type")) != "linesAndChars" or not grid.get(qn("w:linePitch"))):
        return False
    for name, key in (("charsPerLine", "chars"), ("linesPerPage", "lines")):
        if (grid.pop(qn("w:" + name), None) != str(counts[key])
                or live.pop(qn("w:" + name), str(counts[key])) != str(counts[key])):
            return False
    try:
        size = wps.styles["Normal"].font.size
        if size is None or size != web.styles["Normal"].font.size:
            return False
        fmt = dict(Orientation=0, PageWidth=11907 / 20, PageHeight=16840 / 20,
                   LeftMargin=int(margins[qn("w:left")]) / 20, RightMargin=int(margins[qn("w:right")]) / 20)
        plan = dict(chars=counts["chars"], char_space=int(grid[qn("w:charSpace")]))
        _retain_wps_a4(original, fmt, plan, size.pt)
    except (KeyError, ValueError, OverflowError):
        return False
    grid[qn("w:charSpace")] = str(plan["char_space"])
    return (fmt["PageWidth"], fmt["PageHeight"]) == (11906 / 20, 16838 / 20) and grid == live


def _split_grid_pitch(web, wps, receipt):
    """A split Web heading needs no adjustment, the original mixed WPS line does."""
    if (receipt.get("structure_verified") is not True or receipt.get("format_applied") is not True
            or (receipt.get("write_coverage") or {}).get("live_verified") is not True
            or len(web.sections) != 1 or len(wps.sections) != 1):
        return None
    grids = [section_properties(doc, "docGrid")[0] for doc in (web, wps)]
    if any(len(g) != 1 for g in grids):
        return None
    target, live = [dict(g[0]) for g in grids]
    counts = receipt.get("verified_grid_counts") or {}
    for name, key in (("charsPerLine", "chars"), ("linesPerPage", "lines")):
        count = counts.get(key)
        if type(count) is not int or count <= 0 or target.pop(qn("w:" + name), None) != str(count):
            return None
        if live.pop(qn("w:" + name), str(count)) != str(count):
            return None
    space = target.get(qn("w:charSpace"), "")
    if (target == live and target.get(qn("w:type")) == "linesAndChars"
            and re.fullmatch(r"-[0-9]{1,6}", space)):
        return OFFICIAL_GRID_FONT_SIZE_PT + int(space) / 4096
    return None


def _expected_grid_spacing(p, pitch, *, split=False):
    """Recompute the Web correction on a private copy without the observed spacing."""
    from copy import deepcopy
    from docx.text.paragraph import Paragraph

    if pitch is None or (not split and (p.style.style_id != "DCT-Heading2" or len(p.runs) < 2)):
        return {}
    clone = Paragraph(deepcopy(p._p), p._parent)
    for node in clone._p.xpath("./w:r/w:rPr/w:spacing"):
        node.getparent().remove(node)
    fit_mixed_runs_to_grid(clone, pitch, OFFICIAL_GRID_FONT_SIZE_PT)
    end, result = 0, {}
    for run in clone.runs:
        end += utf16_length(run.text)
        if run.text and run._r.xpath("./w:rPr/w:spacing"):
            result[end] = _character_spacing(run, clone)
    return result


def _values(layers, group, attrs):
    values = {}
    for layer in layers:
        el = layer.find(qn("w:" + group)) if layer is not None else None
        if el is not None:
            for name in attrs:
                v = el.get(qn("w:" + name))
                if v is not None:
                    values[name] = v
    # A zero in both units adds no indentation. A character or line measure
    # that disagrees with a length cannot be converted without layout data.
    for name in ("left", "right", "firstLine", "hanging", "before", "after"):
        unit = name + ("Lines" if group == "spacing" else "Chars")
        if values.get(unit) == "0" and values.get(name, "0") == "0":
            values.pop(unit)
            values[name] = "0"
        auto = name + "Autospacing"
        if values.get(auto) in ("false", "off", "0") and (name in values or unit in values):
            values.pop(auto)
    return tuple(sorted(values.items())) or None


def _different_units(field, x, y):
    if field not in {"indent", "space_before", "space_after"} or not x or not y:
        return False
    left, right = dict(x), dict(y)
    if left.keys() != right.keys():
        return True
    # WPS stores both character/line measures and a derived length. A
    # discrepancy confined to that fallback is not proof of a layout error.
    changed = {k for k in left if left[k] != right[k]}
    suffix = "Chars" if field == "indent" else "Lines"
    return bool(changed) and all(k + suffix in left and left[k + suffix] == right[k + suffix]
                                 for k in changed)


def _lost_plain_text(source, output, *, numbering=False):
    """Detect loss/reordering of plain letters, independent of punctuation and paragraph breaks."""
    def letters(doc):
        result = []
        for paragraph in doc.paragraphs:
            if any(n.tag not in {qn("w:pPr"), qn("w:r")} for n in paragraph._p):
                return None
            if any(n.tag not in {qn("w:rPr"), qn("w:t"), qn("w:br"), qn("w:tab"), qn("w:cr")}
                   for run in paragraph.runs for n in run._r):
                return None
            # Chinese ordinals are also alphabetic. With numbering enabled,
            # an ordinal-only delta needs a list mapping, not a loss verdict.
            result.extend(c for c in paragraph.text if c.isalpha() and not (numbering and c.isnumeric()))
        return result
    before, after = letters(source), letters(output)
    return (before is not None and after is not None and before != after
            and (bool(Counter(before) - Counter(after)) or Counter(before) == Counter(after)))


def _paragraph(styles, p):
    try:
        layers, _ = styles.paragraph_layers(p._p.pPr)
        return (_alignment(layers),
                _values(layers, "ind", ("left", "right", "firstLine", "hanging", "leftChars",
                                       "rightChars", "firstLineChars", "hangingChars", "start", "end")),
                _line_spacing(layers),
                _values(layers, "spacing", ("before", "beforeLines", "beforeAutospacing")),
                _values(layers, "spacing", ("after", "afterLines", "afterAutospacing")))
    except Unproven:
        return (None,) * len(PARAGRAPH_FIELDS)


def _stories(document, kind):
    parts = []
    for section in document.sections:
        refs = []
        for ref in section._sectPr.findall(qn("w:" + kind + "Reference")):
            part = document.part.related_parts[ref.get(qn("r:id"))]
            root = parse_xml(part.blob)
            refs.append((ref.get(qn("w:type")), "".join(n.text or "" for n in root.iter(qn("w:t"))),
                         tuple((n.text or "").strip() for n in root.iter(qn("w:instrText"))),
                         tuple(n.get(qn("w:instr")) for n in root.iter(qn("w:fldSimple")))))
        parts.append(tuple(sorted(refs)))
    return tuple(parts)


def _media(doc):
    # Embedded bytes stay in memory. No new source hashes or paths enter the report.
    return Counter(rel.target_part.blob for part in doc.part.package.parts for rel in part.rels.values()
                   if rel.reltype == RT.IMAGE and not rel.is_external)


def _tables(doc):
    return tuple(tuple(tuple("".join(t.text or "" for t in cell.iter(qn("w:t")))
                             for cell in row.findall(qn("w:tc"))) for row in table.findall(qn("w:tr")))
                 for table in doc.element.body.iter(qn("w:tbl")))


def _numbering(doc):
    # Number IDs are local to a package. Resolve each list before comparing its level.
    rels = [r for r in doc.part.rels.values() if r.reltype == RT.NUMBERING and not r.is_external]
    nums, levels = {}, {}
    if len(rels) == 1:
        root = parse_xml(rels[0].target_part.blob)
        for num in root.findall(qn("w:num")):
            target = num.find(qn("w:abstractNumId"))
            if target is not None and num.find(qn("w:lvlOverride")) is None:
                nums[num.get(qn("w:numId"))] = target.get(qn("w:val"))
        for abstract in root.findall(qn("w:abstractNum")):
            for level in abstract.findall(qn("w:lvl")):
                levels[abstract.get(qn("w:abstractNumId")), level.get(qn("w:ilvl"))] = tuple(
                    node.get(qn("w:val")) for node in level
                    if node.tag in {qn("w:numFmt"), qn("w:lvlText"), qn("w:start")})
    result = []
    for index, p in enumerate(doc.paragraphs):
        prop = p._p.find("./" + qn("w:pPr") + "/" + qn("w:numPr"))
        style, seen = p.style, set()
        while style is not None:
            if style.style_id in seen:
                return None
            seen.add(style.style_id)
            inherited = style.element.find("./" + qn("w:pPr") + "/" + qn("w:numPr"))
            if inherited is not None:
                # Style-bound lists may select a level through pStyle or an override.
                # They are not proof that a paragraph is unnumbered.
                return None
            style = style.base_style
        if prop is None:
            continue
        num = prop.find(qn("w:numId"))
        lvl = prop.find(qn("w:ilvl"))
        if num is None:
            return None
        key = nums.get(num.get(qn("w:val"))), lvl.get(qn("w:val")) if lvl is not None else "0"
        if key not in levels:
            return None
        result.append((index, key[1], levels[key]))
    return result


def compare_outputs(source, web, wps, receipt, *, profile=None):
    """Differences are between artifacts. No diagnosis of which engine was correct."""
    original, a, b = (Document(path) for path in (source, web, wps))
    counters, differences = {}, []
    preserved = receipt.get("preserved_section_layout_verified") is True

    def observe(field, x, y, *, allowed=False, uncertain=False, **where):
        if x is None or y is None:
            state = "UNDETERMINED"
        elif x == y:
            state = "MATCH"
        elif allowed:
            state = "ALLOWED"
        else:
            state = "UNDETERMINED" if uncertain else "ERROR"
        counters.setdefault(field, Counter())[state] += 1
        if state != "MATCH":
            differences.append({"field": field, "status": state, **where})

    coverage = receipt.get("write_coverage") or {}
    if coverage.get("live_verified") is True and receipt.get("format_applied") is True:
        observe("write_coverage", coverage.get("eligible_count"), coverage.get("verified_count"))
        for index in coverage.get("missing_source_indexes", ()):
            observe("write_coverage_gap", True, False, source_index=index)
    else:
        observe("write_coverage", None, None)
    pa, pb = a.paragraphs, b.paragraphs
    ta, tb = [p.text for p in pa], [p.text for p in pb]
    ts = [p.text for p in original.paragraphs]
    punctuation = (profile or {}).get("punctuation", {})
    normal = (punctuation.get("enabled") is True and punctuation.get("scope", {}).get("body") is True
              and tb == ts and ta == [normalize_punctuation_text(v, punctuation.get("mode", "safe")) for v in ts])
    numbering = (profile or {}).get("numbering", {}).get("enabled") is True
    lost = ((ta != ts and _lost_plain_text(original, a, numbering=numbering)) or
            (tb != ts and _lost_plain_text(original, b, numbering=numbering)))
    operations = SequenceMatcher(None, ta, tb, autojunk=False).get_opcodes()
    # Web emits two paragraphs for a level-one inline heading. Compare each
    # text range against the same original WPS paragraph, excluding its period.
    split = {}
    for op, i, j, u, v in operations:
        if (op == "replace" and j == i + 2 and v == u + 1 and tb == ts and ta[i] and ta[i+1]
                and pa[i].style.style_id == "DCT-Heading1" and pa[i+1].style.style_id == "DCT-Body"
                and paragraph_role(pb[u]) == "heading" and pb[u].style.name in {"Heading 1", "Docxtool Heading 1"}
                and tb[u] == ta[i] + "。" + ta[i+1] and "。" not in ta[i]):
            split[i] = utf16_length(ta[i])
    known_split = bool(split) and all(op == "equal" or i in split for op, i, *_ in operations)
    observe("text_order", ta, tb, allowed=normal or known_split, uncertain=not lost and (tb == ts or ta != ts))
    if ta == tb and ta != ts:
        observe("source_text_preservation", ts, tb, uncertain=not lost)
    sa, sb = Styles(a), Styles(b)
    pitch = _retained_line_grid(original, a, b, receipt)
    split_pitch = _split_grid_pitch(a, b, receipt) if split else None
    protected = coverage.get("protected_source_indexes", {})
    originals = original.paragraphs
    for op, i, j, u, v in operations:
        if op != "equal" and i not in split:
            observe("paragraph_mapping", ta[i:j], tb[u:v], allowed=normal, uncertain=True,
                    web_start=i, web_end=j, wps_start=u, wps_end=v)
            for k in (*PARAGRAPH_FIELDS, *FONT_FIELDS, "heading_role"):
                observe(k, None, None, web_start=i, wps_start=u)
            continue
        for ia in range(i, j):
            ib = u if i in split else u + ia - i
            p, q = pa[ia], pb[ib]
            where = {"web_index": ia, "wps_index": ib}
            start = 0
            if i in split:
                start = 0 if ia == i else split[i] + 1
                where["wps_start_utf16"] = start
                observe("paragraph_mapping", 2, 1, allowed=True, reason="inline_heading_body", **where)
                observe("heading_role", paragraph_role(p), paragraph_role(q), allowed=True, **where)
                for k in PARAGRAPH_FIELDS:
                    observe(k, None, None, reason="shared_physical_paragraph", **where)
            else:
                observe("paragraph_mapping", True, True)
                observe("heading_role", paragraph_role(p), paragraph_role(q), uncertain=True, **where)
                for k, x, y in zip(PARAGRAPH_FIELDS, _paragraph(sa, p), _paragraph(sb, q)):
                    observe(k, x, y, uncertain=_different_units(k, x, y), **where)
            if not ta[ia]:
                continue
            grid_spacing = _expected_grid_spacing(p, split_pitch if i in split else pitch, split=i in split)
            bookmark_preserved = False
            if (protected.get(str(ib)) == "preserve_bookmark_paragraph" and tb == ts
                    and receipt.get("structure_verified") is True and coverage.get("live_verified") is True):
                from apps.wps.control.native_format_plan import _bookmark_positions

                original_marks = _bookmark_positions(originals[ib])
                bookmark_preserved = (bool(original_marks) and original_marks == _bookmark_positions(q)
                                      and list(_font_spans(originals[ib])) == list(_font_spans(q)))
            left = iter(_font_spans(p))
            right = iter(_font_spans(q, start_utf16=start, stop_utf16=split[i] if i in split and ia == i else None))
            first, second, offset = next(left, None), next(right, None), 0
            encoded = ta[ia].encode("utf-16-le")
            while first and second:
                end = min(first[0], second[0])
                text = encoded[offset * 2:end * 2].decode("utf-16-le")
                for k, x, y in zip(FONT_FIELDS, first[1], second[1]):
                    # A declared but unused font slot is not proof of a visible glyph difference.
                    unused = ((k == "ascii_font_name" and not any(ch.isascii() and not ch.isspace() for ch in text))
                              or (k == "east_asia_font_name" and not re.search(r"[\u2e80-\u9fff\uf900-\ufaff\uff01-\uffef]", text)))
                    reason = None
                    if bookmark_preserved and x != y:
                        reason = "verified_original_bookmark_format"
                    elif (i in split and k == "character_spacing_pt" and x == 0 and y is not None and y < 0
                          and grid_spacing.get(first[0]) == y and first[1][2] == second[1][2]
                          and first[1][0] and first[1][0] == second[1][0]):
                        reason = "inline_heading_mixed_grid"
                    elif (i not in split and k == "character_spacing_pt" and y == 0 and x is not None and x < 0
                          and grid_spacing.get(first[0]) == x and first[1][2] == second[1][2]
                          and first[1][0] == second[1][0] and paragraph_role(q) == "heading"):
                        reason = "retained_line_grid"
                    observe(k, x, y, allowed=bool(reason), uncertain=unused, start_utf16=offset, end_utf16=end,
                            **({"reason": reason} if reason else {}), **where)
                offset = end
                if first[0] == end:
                    first = next(left, None)
                if second[0] == end:
                    second = next(right, None)
            if offset != utf16_length(ta[ia]):
                for k in FONT_FIELDS:
                    observe(k, None, None, **where)
    native_a4 = _verified_native_a4(original, a, b, receipt)
    for group in ("pgSz", "pgMar", "docGrid", "type"):
        left, right = section_properties(a, group), section_properties(b, group)
        retained = preserved and section_properties(original, group) == right
        if group == "docGrid" and left != right and receipt.get("structure_verified"):
            # WPS can omit CharsLine/LinesPage. Only the actual native readback can prove them.
            def pitches(values):
                return [[[(k, v) for k, v in grid if k not in (qn("w:charsPerLine"), qn("w:linesPerPage"))]
                         for grid in section] for section in values]
            counts = receipt.get("verified_grid_counts", {})
            serialized = dict(left[0][0]) if len(left) == 1 and len(left[0]) == 1 else {}
            retained |= (pitches(left) == pitches(right) and bool(counts)
                         and all(serialized.get(qn("w:" + name)) == (str(counts[key]) if key in counts else None)
                                 for key, name in (("chars", "charsPerLine"), ("lines", "linesPerPage")))
                         and all(not any(k in (qn("w:charsPerLine"), qn("w:linesPerPage")) for k, _ in grid)
                                 for section in right for grid in section))
        if native_a4 and group in ("pgSz", "docGrid"):
            observe(group, left, right, allowed=True, reason="verified_native_a4")
        else:
            observe(group, left, right, allowed=retained, uncertain=preserved or group == "docGrid")
    x, y = structure(a), structure(b)
    for key in ("sections", "drawings", "page_field_occurrences"):
        observe(key, x[key], y[key], uncertain=preserved or key != "sections")
    for kind in ("header", "footer"):
        left, right = _stories(a, kind), _stories(b, kind)
        observe(kind, left, right, allowed=preserved and right == _stories(original, kind), uncertain=True)
    observe("table_cells", _tables(a), _tables(b))
    observe("image_data", _media(a), _media(b))
    observe("numbering", _numbering(a), _numbering(b), uncertain=True)
    def attachments(doc):
        return [(i, p.text) for i, p in enumerate(doc.paragraphs)
                if "Attachment" in p.style.style_id or re.match(r"^附件(?:\s|[:：]|\d|$)", p.text.strip())]
    observe("attachment_anchors", attachments(a), attachments(b), uncertain=True)
    totals = sum(counters.values(), Counter())
    return {"status": next(s for s in STATES if totals[s]), "totals": dict(totals),
            "fields": {k: dict(v) for k, v in counters.items()}, "differences": differences}
