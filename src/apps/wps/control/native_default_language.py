"""Only the unmodified saved source may attest why WPS materialized a language on Normal.
All observed formatted values come from the current memory snapshot / real native getter.
"""

from hashlib import sha256
from io import BytesIO
from locale import windows_locale
from pathlib import Path
from zipfile import ZipFile, BadZipFile
from lxml import etree as E
from docx.oxml.ns import qn
from docxtool.document.configuration.models import PageSettings
from .native_format_plan import NativeFormatPlanError


def _q(x):
    return qn("w:" + x)


def _layers(styles):
    normal = [
        s
        for s in styles.findall(_q("style"))
        if s.get(_q("type")) == "paragraph" and s.get(_q("default")) in {"1", "true", "on"}
    ]
    if (
        len(normal) != 1
        or normal[0].get(_q("customStyle")) in {"1", "true", "on"}
        or normal[0].find(_q("basedOn")) is not None
    ):
        return None
    name = normal[0].find(_q("name"))
    if name is None or name.get(_q("val")) != "Normal":
        return None
    normal_langs = normal[0].findall(_q("rPr") + "/" + _q("lang"))
    defs = styles.findall("/".join(map(_q, ("docDefaults", "rPrDefault", "rPr", "lang"))))
    if len(normal_langs) > 1 or len(defs) > 1:
        return None
    return (normal_langs[0] if normal_langs else None, defs[0] if defs else None)


def _ea(n):
    return n.get(_q("eastAsia")) if n is not None else None


def decision(config, memory, saved, filename, disk_digest, selected):
    mode = PageSettings.from_config_dict(config).east_asia_language
    if selected:
        return "selection_preserves_shared_style", None
    if mode == "preserve":
        return "preserve_requested", None
    live = _layers(memory.styles.element)
    if live is None:
        return "unconfirmed_memory_default", None
    actual = _ea(live[0]) or _ea(live[1])
    if actual == mode:
        return "matched_live_default", None
    if saved is not True:
        return "unconfirmed_unsaved_origin", None
    if not filename or not disk_digest:
        return "unconfirmed_source_identity", None
    # Identity/path already authenticated by request. Read exactly the same bytes whose hash is frozen;
    # this is the provenance of an explicit/inherited setting, never the post-apply result.
    try:
        blob = Path(filename).read_bytes()
    except OSError:
        return "unconfirmed_source_unreadable", None
    if sha256(blob).hexdigest() != disk_digest:
        return "unconfirmed_source_revision", None
    try:
        with ZipFile(BytesIO(blob)) as z:
            elem = E.fromstring(
                z.read("word/styles.xml"), E.XMLParser(resolve_entities=False, no_network=True)
            )
            src = _layers(elem)
    except (BadZipFile, KeyError, E.XMLSyntaxError):
        return "unconfirmed_source_styles_part", None
    if src is None:
        return "unconfirmed_source_layers", None
    if _ea(src[0]) is not None:
        return "explicit_normal_preserved", None
    original = _ea(src[1])
    if not original or original != actual or _ea(live[0]) != original:
        return "unconfirmed_materialized_source", None

    def lcid(tag):
        hits = [k for k, v in windows_locale.items() if v.replace("_", "-").lower() == tag.lower()]
        return hits[0] if len(hits) == 1 else None

    start, end = lcid(original), lcid(mode)
    if start is None or end is None:
        return "unconfirmed_locale_mapping", None
    return "bound_default", dict(
        source_locale=original, target_locale=mode, source_lcid=start, target_lcid=end
    )


def _lang_map(doc):
    # Word can renumber styles on import, so bind by unique name and type, never styleId alone.
    out = {}
    for st in doc.styles.element.findall(_q("style")):
        n = st.find(_q("name"))
        vals = st.findall(_q("rPr") + "/" + _q("lang"))
        if not vals:
            continue
        if len(vals) != 1 or n is None:
            return None
        k = (st.get(_q("type")), n.get(_q("val")))
        if k in out:
            return None
        out[k] = dict(vals[0].attrib)
    return out


def verify_and_project(source, actual, contract):
    # The observed package is never rewritten. Preserve all per-style languages and the other two
    # language slots on Normal; change just the planned, bound East Asian scalar in verifier source.
    left = _layers(source.styles.element)
    right = _layers(actual.styles.element)
    if (
        left is None
        or right is None
        or _ea(left[0]) != contract["source_locale"]
        or _ea(right[0]) != contract["target_locale"]
    ):
        raise NativeFormatPlanError("WPS_NATIVE_PLAN_LANGUAGE_MISMATCH")
    left[0].set(_q("eastAsia"), contract["target_locale"])
    a, b = _lang_map(source), _lang_map(actual)
    if a is None or b is None or a != b:
        raise NativeFormatPlanError("WPS_NATIVE_PLAN_LANGUAGE_MISMATCH")


def _direct_body_slots(paragraph):
    """Coordinates use the complete run text/control stream; never flatten marks by first char."""
    text = []
    labels = {}
    position = 0
    for run in paragraph.iter(_q("r")):
        owner = next((a for a in run.iterancestors() if a.tag == _q("p")), None)
        if owner is not paragraph:
            continue
        langs = run.findall(_q("rPr") + "/" + _q("lang"))
        if len(langs) > 1:
            raise NativeFormatPlanError(
                "WPS_NATIVE_PLAN_LANGUAGE_MISMATCH", {"property_action": "ambiguous_run_language"}
            )
        slots = tuple(sorted(langs[0].attrib.items())) if langs else ()
        for nd in run:
            if nd.tag in {_q("t"), _q("delText"), _q("instrText")}:
                content = nd.text or ""
            elif nd.tag in {_q("br"), _q("cr"), _q("tab"), _q("noBreakHyphen"), _q("softHyphen")}:
                content = {
                    _q("tab"): "\t",
                    _q("cr"): "\v",
                    _q("br"): "\f" if nd.get(_q("type")) in {"page", "column"} else "\v",
                    _q("noBreakHyphen"): "\u2011",
                    _q("softHyphen"): "\xad",
                }[nd.tag]
            else:
                continue
            for ch in content:
                if slots:
                    labels[position] = slots
                position += len(ch.encode("utf-16-le")) // 2
            text.append(content)
    return "".join(text), labels


def verify_body_languages(source, actual, prefixes):
    sp = source._element.body
    ap = actual._element.body
    if next(sp.iter(_q("lang")), None) is None and next(ap.iter(_q("lang")), None) is None:
        return
    before = list(sp.iter(_q("p")))
    after = list(ap.iter(_q("p")))
    if len(before) != len(after):
        raise NativeFormatPlanError(
            "WPS_NATIVE_PLAN_LANGUAGE_MISMATCH", {"property_action": "bind_body_language"}
        )
    prefix = {p._p: prefixes[i] for i, p in enumerate(source.paragraphs) if i in prefixes}
    for i, (src, dst) in enumerate(zip(before, after)):
        if next(src.iter(_q("lang")), None) is None and next(dst.iter(_q("lang")), None) is None:
            continue
        old, sa = _direct_body_slots(src)
        new, ta = _direct_body_slots(dst)
        bound = prefix.get(src, "")
        if old != new or (bound and not old.startswith(bound)):
            raise NativeFormatPlanError(
                "WPS_NATIVE_PLAN_LANGUAGE_MISMATCH",
                {"property_action": "bind_body_language", "source_index": i},
            )
        floor = len(bound.encode("utf-16-le")) // 2
        for pos in sa.keys() | ta.keys():
            if pos >= floor and sa.get(pos) != ta.get(pos):
                raise NativeFormatPlanError(
                    "WPS_NATIVE_PLAN_LANGUAGE_MISMATCH",
                    {
                        "property_action": "verify_direct_language",
                        "source_index": i,
                        "start_utf16": pos,
                    },
                )
