"""Bind complete live WPS lists to the original DOCX. Never synthesize numbering."""
from __future__ import annotations

from collections import Counter
from copy import deepcopy
from dataclasses import dataclass
from unicodedata import category

from docx.opc.constants import CONTENT_TYPE as CT, RELATIONSHIP_TYPE as RT
from docx.oxml.ns import qn
from docx.text.paragraph import Paragraph
from lxml.etree import XMLParser, fromstring

from docxtool.document.source_tape import utf16_length

from .native_blank_cleanup import _protected_title_blank_blocks

_NUM = qn("w:numPr")
_TEXT = qn("w:t")
_PPR = qn("w:pPr")
_RUN = qn("w:r")
_RPR = qn("w:rPr")
_TAB = qn("w:tab")
_NUMBERED = {3, 4}
_SEPARATORS = {0: "\t", 1: " ", 2: ""}
_BLOCKED_PROPERTIES = {qn("w:" + n) for n in ("sectPr", "pPrChange", "framePr")}
_BLOCKED_RUN_PROPERTIES = {qn("w:" + n) for n in ("ins", "del", "rPrChange", "vanish", "webHidden", "specVanish")}


@dataclass(frozen=True)
class NumberedItem:
    source_index: int
    host_index: int
    start: int
    end: int
    list_type: int
    level: int
    label: str
    separator: str

    @property
    def prefix(self):
        return self.label + self.separator


@dataclass(frozen=True)
class ListProjection:
    groups: tuple[tuple[NumberedItem, ...], ...]
    held_source_indexes: tuple[int, ...]


def source_numbering(p):
    return p._p.pPr.findall(_NUM) if p._p.pPr is not None else ()


def inactive_numbering(ppr, *, style=False):
    """Only a plain zero override or an unbound style level is inert.

    Check every ancestor separately. A level alone must never mask an
    inherited list ID, a tracked change or a live Writer list witness.
    """
    nodes = ppr.findall(_NUM) if ppr is not None else ()
    if not nodes:
        return True
    if len(nodes) != 1 or nodes[0].attrib or nodes[0].text:
        return False
    values = {}
    for child in nodes[0]:
        if (child.tag not in (qn("w:numId"), qn("w:ilvl")) or child.tag in values
                or len(child) or child.text or set(child.attrib) != {qn("w:val")}):
            return False
        values[child.tag] = child.get(qn("w:val"))
    level = values.get(qn("w:ilvl"))
    if level is not None and level not in tuple("012345678"):
        return False
    if qn("w:numId") in values:
        return values[qn("w:numId")] == "0"
    return style and level is not None


def requires_list_protection(p):
    if not inactive_numbering(p._p.pPr):
        return True
    node, seen = p.style, set()
    while node is not None:
        if node.style_id in seen or not inactive_numbering(node.element.find(_PPR), style=True):
            return True
        seen.add(node.style_id)
        node = node.base_style
    return False


def has_source_numbering(p):
    # Use OOXML only to establish normal paragraph binding and to preserve
    # actionable list rows for hosts without this COM capability.
    seen = set()
    node = p.style
    if source_numbering(p):
        return True
    while node is not None and node.style_id not in seen:
        seen.add(node.style_id)
        if node._element.find(_PPR + "/" + _NUM) is not None:
            return True
        node = node.base_style
    return False


def _safe_text_numbered(p):
    nodes = source_numbering(p)
    if len(nodes) != 1 or {c.tag for c in nodes[0]} - {qn("w:numId"), qn("w:ilvl")}:
        return False
    ids = nodes[0].findall(qn("w:numId"))
    if (len(ids) != 1 or not (i := ids[0].get(qn("w:val"))) or not i.isascii()
            or not i.isdecimal() or len(i) > 10 or int(i) <= 0):
        return False
    levels = nodes[0].findall(qn("w:ilvl"))
    if len(levels) > 1 or (levels and levels[0].get(qn("w:val")) not in tuple("012345678")):
        return False
    for child in p._p:
        if child.tag == _PPR:
            if any(prop.tag in _BLOCKED_PROPERTIES or (
                    prop.tag == _RPR and any(v.tag in _BLOCKED_RUN_PROPERTIES for v in prop)) for prop in child):
                return False
        elif child.tag == _RUN:
            if any(run_child.tag not in {_TEXT, _RPR, _TAB} or (
                    run_child.tag == _RPR and any(v.tag in _BLOCKED_RUN_PROPERTIES for v in run_child))
                   for run_child in child):
                return False
        else:
            return False
    text = p.text
    return bool(text and not text[0].isspace() and "\t" not in text)


def _evidence(row, p, source_index, protected):
    # Ordinary rows have no live list witness. Their source numbering is
    # still checked independently in prepare() before this conversion probe.
    probe = row.get("numbering_witness")
    if not isinstance(probe, dict) or probe.get("protected"):
        return None
    text = p.text
    if (type(row.get("host_paragraph_index")) is not int or row["host_paragraph_index"] < 0
            or type(row.get("range_start")) is not int or type(row.get("range_end")) is not int
            or row["range_start"] < 0 or row["range_end"] - row["range_start"] != utf16_length(text) + 1
            or row.get("raw_text") != text or row.get("story_type") != "main"
            or row.get("is_in_table") is not False or row.get("_terminal_section_break")
            or p._p in protected or not _safe_text_numbered(p)):
        return None
    label, kind, level, tail, members = (probe.get(k) for k in (
        "label", "list_type", "level", "trailing", "member_starts",
    ))
    if (type(kind) is not int or kind not in _NUMBERED
            or type(level) is not int or not 1 <= level <= 9
            or type(tail) is not int or tail not in _SEPARATORS
            or not isinstance(label, str) or not 1 <= len(label) <= 64
            or label != label.strip() or not label or any(category(ch).startswith("C") for ch in label)
            or text.startswith(label)
            or not isinstance(members, list) or not members
            or any(type(start) is not int or start < 0 for start in members)
            or len(members) != len(set(members))):
        return None
    return NumberedItem(source_index, row["host_paragraph_index"], row["range_start"], row["range_end"],
                        kind, level, label, _SEPARATORS[tail]), tuple(members)


def prepare(document, rows, *, selected_host_indexes=None):
    """Freeze eligible groups and hold unsupported/unsafe numbered source rows.

    Rows must be source-bound in physical document order by _host_rows.
    An unknown current list member or active field/bookmark spanning even
    one candidate leaves that complete group unmodified.
    """
    paragraphs = document.paragraphs
    if len(paragraphs) != len(rows):
        raise ValueError("source row count does not match")
    selected = None if selected_host_indexes is None else set(selected_host_indexes)
    protected = _protected_title_blank_blocks(document._element.body)
    candidates = {}
    claims = {}
    for row in rows:
        probe = row.get("numbering_witness")
        own = row.get("range_start")
        members = probe.get("member_starts") if isinstance(probe, dict) else None
        if type(own) is not int or not isinstance(members, list):
            continue
        for point in members:
            if type(point) is int:
                claims.setdefault(point, set()).add(own)
    counts = Counter(row.get("range_start") for row in rows if type(row.get("range_start")) is int)
    held = set()
    for i, (row, p) in enumerate(zip(rows, paragraphs)):
        if requires_list_protection(p) or row.get("numbering_witness"):
            held.add(i)
        if selected is not None and row.get("host_paragraph_index") not in selected:
            continue
        evidence = _evidence(row, p, i, protected)
        if evidence and counts[evidence[0].start] == 1:
            item, members = evidence
            candidates[item.start] = item, members
    groups, seen = [], set()
    for item, starts in candidates.values():
        if item.start in seen or item.start not in starts or not all(start in candidates for start in starts):
            continue
        members = [candidates[start] for start in starts]
        membership = set(starts)
        if any(reported != starts or not claims.get(bound.start, set()) <= membership
               for bound, reported in members):
            continue
        group = tuple(bound for bound, _ in members)
        if any(a.end != b.start or a.host_index + 1 != b.host_index or a.source_index + 1 != b.source_index
               or paragraphs[a.source_index]._p.getnext() != paragraphs[b.source_index]._p
               for a, b in zip(group, group[1:])):
            continue
        groups.append(group)
        seen.update(starts)
        held.difference_update(bound.source_index for bound in group)
    return ListProjection(tuple(reversed(groups)), tuple(sorted(held)))


def without_numbering(source):
    """A detached formatting input. Keep the original snapshot and trace untouched."""
    clean = Paragraph(deepcopy(source._p), source._parent)
    clean._p.pPr.remove(clean._p.pPr.find(_NUM))
    return clean


def split_rendered_prefix(source, target, item):
    """Split only the proven leading marker, retaining every Engine run's formatting."""
    if has_source_numbering(target) or target.text not in (
        item.label + source.text, item.prefix + source.text
    ):
        return None
    if any(c.tag not in (_RUN, _PPR) for c in target._p) or any(
        c.tag not in (_TEXT, _RPR, _TAB) for run in target.runs for c in run._r
    ):
        return None
    suffix = Paragraph(deepcopy(target._p), target._parent)
    remaining = len(target.text) - len(source.text)
    prefix = []
    for run in suffix.runs:
        if not remaining:
            break
        text = run.text
        keep = min(remaining, len(text))
        if keep:
            prefix.append((text[:keep], run._r.rPr))
        if keep == len(text):
            suffix._p.remove(run._r)
        else:
            run.text = text[keep:]
        remaining -= keep
    if remaining or suffix.text != source.text or not prefix:
        return None
    if target.text == item.label + source.text and item.separator:
        text, props = prefix[-1]
        prefix[-1] = text + item.separator, props
    return suffix, prefix


def _explicitly_disabled_list(paragraph, level):
    """WPS may keep an explicit numId=0 override after native conversion."""
    if type(level) is not int or not 1 <= level <= 9:
        return False
    nodes = source_numbering(paragraph)
    if len(nodes) != 1:
        return False
    node = nodes[0]
    tags = [child.tag for child in node]
    num_id, ilvl, value = qn("w:numId"), qn("w:ilvl"), qn("w:val")
    if tags not in ([num_id], [ilvl, num_id]) or node.attrib or (node.text or "").strip():
        return False
    return all(not len(child) and not (child.text or "").strip() and not (child.tail or "").strip()
               and dict(child.attrib) == {value: "0" if child.tag == num_id else str(level - 1)} for child in node)


class NumberingCompactionError(ValueError):
    """A WPS numbering-definition mutation not attributable to the bound lists."""


@dataclass(frozen=True)
class NumberingCompaction:
    source_relation: object
    actual_relation: object
    removed_count: int


def verify_definition_compaction(source, actual, receipt, fingerprint):
    """Permit only pruned consumed instances and equivalent abstract-ID compaction.

    Concrete IDs and all retained reference sequences, levels, overrides,
    template IDs, fonts, suffixes and formatting must survive unchanged.
    This checks both independent package graphs before projecting source numPr.
    """
    num_id, abstract_id, value = qn("w:numId"), qn("w:abstractNumId"), qn("w:val")
    num_tag, abstract_tag = qn("w:num"), qn("w:abstractNum")

    def demand(condition, reason):
        if not condition:
            raise NumberingCompactionError(reason)

    def valid_id(identifier):
        return bool(identifier and identifier.isascii() and identifier.isdecimal()
                    and len(identifier) <= 10 and str(int(identifier)) == identifier)

    def parse(part):
        return fromstring(part.blob, parser=XMLParser(resolve_entities=False, no_network=True))

    def graph(doc):
        rels = [r for r in doc.part.rels.values() if r.reltype == RT.NUMBERING]
        demand(len(rels) == 1 and not rels[0].is_external, "numbering_relation_not_owned")
        rel, = rels
        part = rel.target_part
        demand(part.content_type == CT.WML_NUMBERING and not part.rels
               and [r for r in doc.part.package.iter_rels()
                    if not r.is_external and r.target_part is part] == [rel], "numbering_relation_not_owned")
        root = parse(part)
        demand(root.tag == qn("w:numbering") and root.getprevious() is None and root.getnext() is None
               and not (root.text or "").strip(), "numbering_root_not_supported")
        nums, abstracts = {}, {}
        for node in root:
            demand(node.tag in (num_tag, abstract_tag) and not (node.tail or "").strip(),
                   "numbering_node_not_supported")
            mapping, attr = (nums, num_id) if node.tag == num_tag else (abstracts, abstract_id)
            identifier = node.get(attr)
            demand(valid_id(identifier) and identifier not in mapping, "numbering_id_not_unique")
            mapping[identifier] = node
        return rel, root, nums, abstracts

    def references(doc, numbering, consumed, authorized_nodes):
        result = {}
        for part in doc.part.package.iter_parts():
            if part is numbering or not str(part.partname).endswith(".xml"):
                continue
            root = part.element if hasattr(part, "element") else parse(part)
            retained = []
            for node in root.iter(num_id):
                identifier = node.get(value)
                if identifier in consumed:
                    demand(node in authorized_nodes, "removed_instance_still_referenced")
                elif identifier != "0":
                    retained.append(identifier)
            if retained:
                result[str(part.partname)] = retained
        return result

    def abstract_ref(node, abstracts):
        refs = node.findall(abstract_id)
        demand(len(refs) == 1 and set(refs[0].attrib) == {value} and not len(refs[0])
               and not (refs[0].text or "").strip() and refs[0].get(value) in abstracts,
               "numbering_abstract_reference_invalid")
        return refs[0].get(value)

    before, before_root, old_nums, old_abstract = graph(source)
    after, after_root, new_nums, new_abstract = graph(actual)
    demand(before.target_ref == after.target_ref and before.target_part.partname == after.target_part.partname
           and before_root.attrib == after_root.attrib, "numbering_part_changed")
    authorized = set()
    for group in receipt["groups"]:
        for item in group:
            row = source.paragraphs[item["source_index"]]
            nodes = source_numbering(row)
            ids = nodes[0].findall(num_id) if len(nodes) == 1 else ()
            demand(len(ids) == 1 and ids[0].get(value) in old_nums, "source_numbering_unresolved")
            authorized.add(ids[0])
    removed = set(old_nums) - set(new_nums)
    demand(set(new_nums) <= set(old_nums) and bool(removed)
           and removed <= {node.get(value) for node in authorized}, "unowned_numbering_instance_changed")
    demand(references(source, before.target_part, removed, authorized)
           == references(actual, after.target_part, removed, set()), "retained_numbering_references_changed")
    mapped, reverse = {}, {}
    for identifier, target in new_nums.items():
        original = old_nums[identifier]
        a, b = abstract_ref(original, old_abstract), abstract_ref(target, new_abstract)
        demand(mapped.setdefault(a, b) == b and reverse.setdefault(b, a) == a,
               "numbering_abstract_binding_changed")
        p, q = deepcopy(original), deepcopy(target)
        q.find(abstract_id).set(value, a)
        demand(fingerprint(p, before.target_part) == fingerprint(q, after.target_part),
               "numbering_instance_properties_changed")
        q = deepcopy(new_abstract[b])
        q.set(abstract_id, a)
        demand(fingerprint(old_abstract[a], before.target_part) == fingerprint(q, after.target_part),
               "numbering_level_properties_changed")
    retired = {abstract_ref(old_nums[i], old_abstract) for i in removed} - set(mapped)
    demand(set(old_abstract) - set(mapped) == retired and set(new_abstract) == set(reverse),
           "unowned_abstract_definition_changed")
    return NumberingCompaction(before, after, len(removed))


class NumberingReceiptError(ValueError):
    def __init__(self, reason, *, source_index=None, output_index=None):
        super().__init__(reason)
        self.evidence = {
            "property_origin": "live_paragraph", "property_group": "numbering",
            "property_action": "verify_native_list_receipt", "failure_reason": reason,
        }
        if source_index is not None:
            self.evidence.update(source_index=source_index, output_index=output_index)


def project_numbering_receipt(source, actual, receipt, blanks):
    """Check the original members and exact surviving text before ordinary format checks.

    Only the verifier's private parse tree is projected. No transaction input is replaced.
    """
    from .native_blank_cleanup import remap_title_blank_source_indexes

    source_rows, actual_rows = source.paragraphs, actual.paragraphs
    prefixes = {}
    if len(source_rows) - len(blanks) != len(actual_rows):
        raise NumberingReceiptError("paragraph_count_changed")
    ident = qn("w14:paraId")
    removed = {source_rows[b.source_index]._p for b in blanks}
    if [p.get(ident) for p in source._element.body.iter(qn("w:p")) if p not in removed] != [
        p.get(ident) for p in actual._element.body.iter(qn("w:p"))
    ]:
        raise NumberingReceiptError("paragraph_identities_changed")
    for group in receipt.get("groups", ()):
        for entry in group:
            i = entry["source_index"]
            j, = remap_title_blank_source_indexes((i,), blanks)
            before, after = source_rows[i], actual_rows[j]
            prefix = entry["label"] + entry["separator"]
            reason = None
            if j in prefixes:
                reason = "duplicate_converted_member"
            elif not _safe_text_numbered(before):
                reason = "source_member_not_editable"
            elif after.text != prefix + before.text:
                reason = "converted_prefix_or_suffix_changed"
            elif has_source_numbering(after) and not _explicitly_disabled_list(after, entry.get("level")):
                reason = "numbering_not_cleared"
            if reason:
                raise NumberingReceiptError(reason, source_index=i, output_index=j)
            before._p.pPr.remove(before._p.pPr.find(_NUM))
            run = before.add_run(prefix)
            before._p.pPr.addnext(run._r)
            prefixes[j] = prefix
    return prefixes
