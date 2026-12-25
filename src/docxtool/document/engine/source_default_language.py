"""Keep explicit input style and doc-default language separate from the formatter's language default."""

from docx.oxml import OxmlElement
from docx.oxml.ns import qn

_SLOTS = tuple(qn("w:" + k) for k in ("val", "eastAsia", "bidi"))
_EA = _SLOTS[1]
_LANG = qn("w:lang")


def _normal(styles):
    rows = [
        n
        for n in styles.findall(qn("w:style"))
        if n.get(qn("w:type")) == "paragraph" and n.get(qn("w:default")) in {"1", "true", "on"}
    ]
    return rows[0] if len(rows) == 1 else None


def _locate(parent, chain, *, create):
    for tag in chain:
        nested = parent.findall(qn("w:" + tag))
        if not nested and create:
            child = OxmlElement("w:" + tag)
            parent.append(child)
            nested = [child]
        if len(nested) != 1:
            return None
        parent = nested[0]
    return parent


def _sync(parent, chain, source, default=None):
    # Only the three language slots are owned, never a Font, Style, or paragraph identity.
    values = {k: source.get(k) for k in _SLOTS} if source is not None else dict.fromkeys(_SLOTS)
    if default is not None:
        values[_EA] = default
    dest = _locate(parent, chain, create=any(v is not None for v in values.values()))
    if dest is None:
        return
    for k, v in values.items():
        if v is not None:
            dest.set(k, v)
        elif k in dest.attrib:
            del dest.attrib[k]
    if not len(dest) and not dest.attrib:
        dest.getparent().remove(dest)


def preserve_source_language_defaults(source_document, target_document, mode, *, local_scope):
    """Use the actual source, not synthetic template defaults from Document()."""
    source = source_document.styles.element
    target = target_document.styles.element
    ns = _normal(source)
    nt = _normal(target)
    if ns is None or nt is None:
        return {"status": "unconfirmed_default_style_identity"}
    defchain = ("docDefaults", "rPrDefault", "rPr", "lang")
    normalchain = ("rPr", "lang")
    original = _locate(source, defchain, create=False)
    chosen = None if (local_scope or mode == "preserve") else mode
    _sync(target, defchain, original, chosen)
    # Retain only explicit original Normal language. The selected default applies beneath it.
    _sync(nt, normalchain, _locate(ns, normalchain, create=False))
    return {
        "status": "verified_source_layers",
        "source_normal_explicit": _locate(ns, normalchain, create=False) is not None,
        "selection_respects_source": bool(local_scope),
    }


def unconfirmed_nondefault_style_bindings(source):
    """No derivation or guessed remap: report used non-default explicit language not covered by
    the document-default and direct-character receipts. Ignore unused style declarations.
    Only top-level paragraphs rebuilt by the official formatter are in this scope.
    """
    styles = {n.get(qn("w:styleId")): n for n in source.styles.element.findall(qn("w:style"))}
    normal = _normal(source.styles.element)
    if not any(
        st is not normal and st.find(qn("w:rPr") + "/" + _LANG) is not None
        for st in styles.values()
    ):
        return ()
    cache = {}

    def language_style(id_, type_):
        key = (id_, type_)
        if key in cache:
            return cache[key]
        cur = id_
        seen = set()
        owner = None
        while cur and cur not in seen:
            seen.add(cur)
            node = styles.get(cur)
            if node is None or node is normal or node.get(qn("w:type")) != type_:
                break
            language = node.find(qn("w:rPr") + "/" + _LANG)
            if language is not None and any(language.get(k) is not None for k in _SLOTS):
                owner = cur
                break
            base = node.find(qn("w:basedOn"))
            cur = base.get(qn("w:val")) if base is not None else None
        cache[key] = owner
        return owner

    result = []

    def add(row, kind, sid):
        if sid and language_style(sid, kind):
            result.append(
                {
                    "source_index": row,
                    "style_type": kind,
                    "style_id": sid,
                    "status": "UNCONFIRMED_ROLE_LANGUAGE",
                }
            )

    for i, p in enumerate(source._element.body.findall(qn("w:p"))):
        if not any((t.text or "") for t in p.iter(qn("w:t"))):
            continue
        ref = p.find(qn("w:pPr") + "/" + qn("w:pStyle"))
        if ref is not None:
            add(i, "paragraph", ref.get(qn("w:val")))
        for run in p.iter(qn("w:r")):
            if not any(t.text for t in run.findall(qn("w:t"))):
                continue
            char = run.find(qn("w:rPr") + "/" + qn("w:rStyle"))
            if char is not None:
                add(i, "character", char.get(qn("w:val")))
    return tuple(result)
