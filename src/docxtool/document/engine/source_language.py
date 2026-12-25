"""Restore explicitly authored language only on source-bound characters."""

from __future__ import annotations
from collections import Counter
import unicodedata
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from .inline_effects import _split_text_run
from .numbering import detect_numbering_token
from docxtool.document.normalization.dates import _SIGN_DATE_RE, normalize_sign_date

_LANG = qn("w:lang")
_SLOTS = tuple(qn("w:" + key) for key in ("val", "eastAsia", "bidi"))
_EMPTY = (None, None, None)


def lang_tuple(run):
    rpr = run._r.rPr
    node = rpr.find(_LANG) if rpr is not None else None
    return tuple(node.get(key) for key in _SLOTS) if node is not None else _EMPTY


def capture_language_group(
    outputs, paragraph_sources, features, *, prefix="", literal_numbering=False, sign_date=False
):
    """Use physical source identity and verified UTF-16 source intervals."""
    fragments = []
    has_language = False
    for item in features:
        source = paragraph_sources.get(getattr(item, "source_physical_paragraph_index", None))
        if source is None:
            fragments.append(None)
            continue
        has_language |= bool(source._p.xpath(".//w:rPr/w:lang"))
        raw = source.text
        start = getattr(item, "source_start_utf16", None)
        end = getattr(item, "source_end_utf16", None)
        if (
            type(start) is not int
            or type(end) is not int
            or not 0 <= start <= end
            or getattr(item, "source_locator_status", None) != "confirmed"
            or raw != getattr(item, "source_physical_text", None)
            or "".join(run.text for run in source.runs) != raw
        ):
            fragments.append(None)
            continue
        data = raw.encode("utf-16-le")
        if end * 2 > len(data):
            fragments.append(None)
            continue
        try:
            first = len(data[: 2 * start].decode("utf-16-le"))
            fragment = data[2 * start : 2 * end].decode("utf-16-le")
        except UnicodeDecodeError:
            fragments.append(None)
            continue
        if fragment != getattr(item, "source_fragment_text", None):
            fragments.append(None)
            continue
        values = []
        for run in source.runs:
            values.extend([lang_tuple(run)] * len(run.text))
        fragments.append((fragment, values[first : first + len(fragment)]))
    return (
        (tuple(outputs), tuple(fragments), prefix, literal_numbering, sign_date)
        if has_language
        else None
    )


def _key(char):
    # One-to-one normalization only; never expand one glyph into several.
    if char in {"\u00a0", "\u3000"}:
        return " "
    if "\uff01" <= char <= "\uff5e":
        return chr(ord(char) - 0xFEE0)
    return char


def _separator(char):
    return char.isspace() or unicodedata.category(char).startswith("P") or char in "\u200b\ufeff"


def _subsequence(needle, haystack):
    """Leftmost/rightmost exact witnesses; disagreement is not a unique mapping."""

    def forward(a, b):
        result, cursor = [], 0
        for value in a:
            while cursor < len(b) and b[cursor] != value:
                cursor += 1
            if cursor == len(b):
                return None
            result.append(cursor)
            cursor += 1
        return result

    lo = forward(needle, haystack)
    if lo is None:
        return None
    rev = forward(needle[::-1], haystack[::-1])
    return lo, [len(haystack) - 1 - index for index in reversed(rev)]


def _map_small(source, target, source_offset, target_offset, result):
    a, b = list(map(_key, source)), list(map(_key, target))
    if a == b:
        result.update({target_offset + j: source_offset + j for j in range(len(a))})
        return
    deletion = _subsequence(b, a)
    if deletion is not None:
        for j, (lo, hi) in enumerate(zip(*deletion)):
            if lo == hi:
                result[target_offset + j] = source_offset + lo
        return
    insertion = _subsequence(a, b)
    if insertion is not None:
        for i, (lo, hi) in enumerate(zip(*insertion)):
            if lo == hi:
                result[target_offset + lo] = source_offset + i


def map_unchanged_characters(source, target):
    """No fuzzy matching. Exact unchanged lexical sequence anchors edited separators;
    changes elsewhere require an exact uniquely embedded subsequence witness.
    """
    result = {}
    if source == target:
        return dict(enumerate(range(len(source))))
    a = [i for i, char in enumerate(source) if not _separator(char)]
    b = [i for i, char in enumerate(target) if not _separator(char)]
    if [_key(source[i]) for i in a] == [_key(target[j]) for j in b]:
        last_a = last_b = -1
        for i, j in zip(a + [len(source)], b + [len(target)]):
            _map_small(
                source[last_a + 1 : i], target[last_b + 1 : j], last_a + 1, last_b + 1, result
            )
            if i < len(source):
                result[j] = i
            last_a, last_b = i, j
    else:
        _map_small(source, target, 0, 0, result)
    return result


def map_known_transform(source, target, *, literal_numbering=False, sign_date=False):
    """Use only the renderer's explicit normalization roles, never guess a source."""
    if literal_numbering:
        a, b = detect_numbering_token(source), detect_numbering_token(target)
        if a is not None and b is not None and a.raw != b.raw:
            i, j = len(source) - len(a.body), len(target) - len(b.body)
            result = {
                j + k: i + v for k, v in map_unchanged_characters(source[i:], target[j:]).items()
            }
            # Changed ordinal text is newly generated. Preserve only exact
            # unchanged punctuation in the verified number-marker envelope.
            a_sep = [k for k in range(i) if _separator(source[k])]
            b_sep = [k for k in range(j) if _separator(target[k])]
            matches = map_unchanged_characters(
                "".join(source[k] for k in a_sep), "".join(target[k] for k in b_sep)
            )
            result.update({b_sep[k]: a_sep[v] for k, v in matches.items()})
            if a.value == b.value:
                a_digits = [k for k in range(i) if not _separator(source[k])]
                b_digits = [k for k in range(j) if not _separator(target[k])]
                digits = map_unchanged_characters(
                    "".join(source[k] for k in a_digits), "".join(target[k] for k in b_digits)
                )
                result.update({b_digits[k]: a_digits[v] for k, v in digits.items()})
            return result
    if sign_date and normalize_sign_date(source) == target:
        a, b = _SIGN_DATE_RE.match(source), _SIGN_DATE_RE.match(target)
        if a is not None and b is not None:
            result = {}
            ai = bi = 0
            for group in (1, 2, 3):
                ast, aend = a.span(group)
                bst, bend = b.span(group)
                _map_small(source[ai:ast], target[bi:bst], ai, bi, result)
                # Preserve literal unchanged digits; a Chinese-to-Arabic
                # replacement is a new token, not a source character.
                _map_small(source[ast:aend], target[bst:bend], ast, bst, result)
                ai, bi = aend, bend
            _map_small(source[ai:], target[bi:], ai, bi, result)
            return result
    return map_unchanged_characters(source, target)


def _apply_language(paragraph, desired):
    before = paragraph.text
    if len(desired) != len(before):
        raise ValueError("SOURCE_LANGUAGE_TARGET_LENGTH_CHANGED")
    cursor = 0
    for run in list(paragraph.runs):
        end = cursor + len(run.text)
        if end == cursor:
            continue
        current = lang_tuple(run)
        local = [current if value is None else value for value in desired[cursor:end]]
        for offset in reversed([k for k in range(1, len(local)) if local[k] != local[k - 1]]):
            _split_text_run(run, offset)
            for t in run._r.findall(qn("w:t")):
                if t.text and (t.text[0].isspace() or t.text[-1].isspace()):
                    t.set(qn("xml:space"), "preserve")
        cursor = end
    cursor = 0
    for run in paragraph.runs:
        end = cursor + len(run.text)
        if end == cursor:
            continue
        explicit = [value for value in desired[cursor:end] if value is not None]
        if explicit:
            value = explicit[0]
            if any(other != value for other in explicit):
                raise ValueError("SOURCE_LANGUAGE_RANGE_SPLIT_FAILED")
            if lang_tuple(run) != value:
                rpr = run._r.get_or_add_rPr()
                old = rpr.find(_LANG)
                if old is not None:
                    rpr.remove(old)
                if value != _EMPTY:
                    node = OxmlElement("w:lang")
                    for key, slot in zip(_SLOTS, value):
                        if slot is not None:
                            node.set(key, slot)
                    rpr.insert_element_before(
                        node, "w:eastAsianLayout", "w:specVanish", "w:oMath", "w:rPrChange"
                    )
        cursor = end
    if paragraph.text != before:
        raise ValueError("SOURCE_LANGUAGE_TEXT_CHANGED")


def restore_language_groups(document, groups):
    """Final body pass after Western and all other visual formatting."""
    counters = Counter()
    live = {para._p for para in document.paragraphs}
    for outputs, fragments, prefix, literal_numbering, sign_date in groups:
        if any(fragment is None for fragment in fragments) or any(
            para._p not in live for para in outputs
        ):
            counters["unresolved_groups"] += 1
            continue
        source = "".join(fragment[0] for fragment in fragments)
        values = [value for fragment in fragments for value in fragment[1]]
        if not any(value != _EMPTY for value in values):
            continue
        target = "".join(para.text for para in outputs)
        offset = len(prefix) if prefix and target.startswith(prefix) else 0
        if prefix and not offset:
            counters["unresolved_groups"] += 1
            continue
        result = map_known_transform(
            source, target[offset:], literal_numbering=literal_numbering, sign_date=sign_date
        )
        mapped_source = set(result.values())
        counters["groups"] += 1
        counters["source_explicit_chars"] += sum(value != _EMPTY for value in values)
        counters["mapped_explicit_chars"] += sum(values[i] != _EMPTY for i in mapped_source)
        counters["unmapped_source_explicit_chars"] += sum(
            value != _EMPTY for i, value in enumerate(values) if i not in mapped_source
        )
        counters["unmapped_output_chars"] += len(target) - len(result)
        if len(result) != min(len(source), len(target) - offset):
            counters["partially_mapped_groups"] += 1
        desired = [None] * len(target)
        for dst, src in result.items():
            desired[dst + offset] = values[src]
        cursor = 0
        for para in outputs:
            end = cursor + len(para.text)
            _apply_language(para, desired[cursor:end])
            cursor = end
    return dict(counters)
