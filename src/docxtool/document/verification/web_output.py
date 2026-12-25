"""Read back independent Web DOCX font-size and paragraph-layout obligations.

This adapter checks stored paragraph mode and units, not on-screen glyphs or
rendered line height. Expectations come from a trusted pre-render intent,
never from the DOCX being checked.
"""
from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from hashlib import sha256
from io import BytesIO
import json
import logging
from pathlib import Path
import re
import time
from typing import TYPE_CHECKING

from docx import Document
from docx.opc.constants import CONTENT_TYPE, RELATIONSHIP_TYPE
from docx.oxml.ns import qn

from docxtool.document.source_tape import utf16_length
from .interval_proof import Binding, Finding, Interval, Key, Owner, State, verify

if TYPE_CHECKING:
    from docxtool.document.official_service import OfficialFormatResult

SIZE = ("font_size", "noncomplex_halfpoints")
ALIGNMENT = ("alignment", "paragraph_justification")
LINE_SPACING = ("line_spacing", "rule_and_unit")
ALIGNMENTS = {"left", "center", "right", "both", "distribute"}
LINE_UNITS = {"exact": "twips", "atLeast": "twips", "auto": "line_240"}
W = lambda local: qn("w:" + local)  # noqa: E731
SPACING_ATTRIBUTES = {W(name) for name in (
    "line", "lineRule", "before", "after", "beforeLines", "afterLines", "beforeAutospacing", "afterAutospacing",
)}
CONTENT = re.compile(r"[\x20-\x7e\u3000-\u303f\u3400-\u4dbf\u4e00-\u9fff\uff01-\uff60]+\Z")
TOKEN = re.compile(r"[0-9a-f]{64}\Z")
MEASURE = re.compile(r"[1-9]\d{0,5}\Z", re.ASCII)
XML_SPACE = "{http://www.w3.org/XML/1998/namespace}space"
W_NS = W("p").split("}")[0] + "}"


class Unproven(Exception):
    pass


@dataclass(frozen=True)
class ParagraphLayout:
    alignment: str
    fixed_line_twips: int


@dataclass(frozen=True)
class PlannedParagraph:
    """Caller-owned, pre-render physical placement of a resolved body/title role."""

    physical_index: int
    exact_text: str
    role: str


@dataclass(frozen=True)
class ExpectedParagraph:
    # One-based docx section is not a physical paragraph coordinate.
    # Use zero-based document-body child position, including tables in count.
    physical_index: int
    exact_text: str
    sizes: tuple[tuple[int, int, int], ...] = ()
    layout: ParagraphLayout | None = None


@dataclass(frozen=True)
class WebIntent:
    binding: Binding
    body_child_tags: tuple[str, ...]
    paragraphs: tuple[ExpectedParagraph, ...]
    source_digest: str | None = None


@dataclass(frozen=True)
class WebObservation:
    # These values must come from the same trusted request in-process. The
    # export's digest independently binds the read bytes; it is not an intent.
    binding: Binding
    output_digest: str
    package_bytes: bytes
    source_digest: str | None = None


def _child(node, name):
    if node is None:
        return None
    matches = node.findall(W(name))
    if len(matches) > 1:
        raise Unproven
    return matches[0] if matches else None


def _val(node, name):
    item = _child(node, name)
    if item is None:
        return None
    value = item.get(W("val"))
    if not value or len(item) or set(item.attrib) != {W("val")} or (item.text or "").strip():
        raise Unproven
    return value


def _has(node, *names):
    return node is not None and any(node.find(W(k)) is not None for k in names)


def _no_unparsed_children(node):
    if node is not None and any(not isinstance(child.tag, str) or not child.tag.startswith(W_NS) for child in node):
        raise Unproven


def _size(node):
    _no_unparsed_children(node)
    if _has(node, "cs", "rtl", "rPrChange"):
        raise Unproven
    value = _val(node, "sz")
    if value is None:
        return None
    if not MEASURE.fullmatch(value):
        raise Unproven
    return int(value)


class Styles:
    def __init__(self, doc):
        links = [rel for rel in doc.part.rels.values() if rel.reltype == RELATIONSHIP_TYPE.STYLES]
        if len(links) != 1 or links[0].is_external:
            raise Unproven
        part = links[0].target_part
        if part.content_type != CONTENT_TYPE.WML_STYLES or part.partname != "/word/styles.xml":
            raise Unproven
        root = part.element
        if root.tag != W("styles"):
            raise Unproven
        _no_unparsed_children(root)
        defaults = _child(root, "docDefaults")
        _no_unparsed_children(defaults)
        self.rdefault = _child(_child(defaults, "rPrDefault"), "rPr")
        self.pdefault = _child(_child(defaults, "pPrDefault"), "pPr")
        self.by_id = {}
        self.default = {}
        for style in root.findall(W("style")):
            name, kind = style.get(W("styleId")), style.get(W("type"))
            if not name or name in self.by_id:
                raise Unproven
            self.by_id[name] = style
            if style.get(W("default")) in {"1", "true", "on"}:
                if kind in self.default:
                    raise Unproven
                self.default[kind] = name
        self.chain = lru_cache(maxsize=None)(self._chain)

    def _chain(self, style, kind):
        visited, layers = set(), []
        while style is not None:
            node = self.by_id.get(style)
            if node is None or node.get(W("type")) != kind or style in visited:
                raise Unproven
            _no_unparsed_children(node)
            visited.add(style)
            layers.append(node)
            style = _val(node, "basedOn")
        return tuple(reversed(layers))

    def paragraph_layers(self, ppr):
        name = _val(ppr, "pStyle") or self.default.get("paragraph")
        if not name:
            raise Unproven
        chain = self.chain(name, "paragraph")
        all_ppr = [self.pdefault, *(_child(s, "pPr") for s in chain), ppr]
        for prop in all_ppr:
            _no_unparsed_children(prop)
        if any(_has(p, "numPr", "sectPr", "bidi", "cnfStyle", "pPrChange") for p in all_ppr):
            raise Unproven
        return all_ppr, chain

    def paragraph_size(self, ppr_layers, chain):
        # A paragraph mark's rPr is not content-run rPr.
        if any(_has(_child(p, "rPr"), "sz", "cs", "rtl", "rPrChange") for p in ppr_layers):
            raise Unproven
        return self._layers(None, [self.rdefault, *(_child(s, "rPr") for s in chain)])

    @staticmethod
    def _layers(base, properties):
        for rpr in properties:
            candidate = _size(rpr)
            if candidate is not None:
                base = candidate
        return base

    def run(self, base, rpr):
        style = _val(rpr, "rStyle")
        if style is None:
            # A latent char default with known neutral size is ordinary;
            # do not guess precedence if this default contributes a size.
            style = self.default.get("character")
            default = self.chain(style, "character")
            if self._layers(None, (_child(s, "rPr") for s in default)) is not None:
                raise Unproven
        else:
            chain = self.chain(style, "character")
            base = self._layers(base, (_child(s, "rPr") for s in chain))
        return self._layers(base, [rpr])


def _runs(element):
    if any(part.tag not in {W("pPr"), W("r")} for part in element):
        raise Unproven
    for run in element.findall(W("r")):
        if any(part.tag not in {W("rPr"), W("t")} for part in run):
            raise Unproven
        parts = run.findall(W("t"))
        if any(len(t) or set(t.attrib) - {XML_SPACE} for t in parts):
            raise Unproven
        yield "".join(node.text or "" for node in parts), run


def _alignment(layers):
    for node in reversed(layers):
        value = _val(node, "jc")
        if value is not None:
            if value not in ALIGNMENTS:
                raise Unproven
            return value
    return None


def _line_spacing(layers):
    for node in reversed(layers):
        spacing = _child(node, "spacing")
        if spacing is None:
            continue
        if len(spacing) or (spacing.text or "").strip() or set(spacing.attrib) - SPACING_ATTRIBUTES:
            raise Unproven
        rule, length = spacing.get(W("lineRule")), spacing.get(W("line"))
        if rule is None and length is None:
            # A before/after-only element does not supply line spacing.
            continue
        if rule not in LINE_UNITS or length is None or not MEASURE.fullmatch(length):
            # A split/unsupported override is not assumed to inherit its missing half.
            raise Unproven
        return rule, LINE_UNITS[rule], int(length)
    return None


def _actual(doc, intent, wanted):
    body = list(doc._element.body)
    if tuple(node.tag for node in body) != intent.body_child_tags:
        return [], False
    try:
        styles = Styles(doc)
    except Unproven:
        return [], True
    actual = []
    for row in intent.paragraphs:
        at = 0
        try:
            para = body[row.physical_index]
            runs = list(_runs(para))
            if "".join(value for value, node in runs) != row.exact_text:
                continue
            layers, chain = styles.paragraph_layers(_child(para, "pPr"))
        except Unproven:
            continue

        keys = wanted[row.physical_index]
        for property_name, read in ((ALIGNMENT, _alignment), (LINE_SPACING, _line_spacing)):
            if property_name in keys:
                try:
                    value = read(layers)
                except Unproven:
                    value = None
                actual.append(Interval(keys[property_name], 0, utf16_length(row.exact_text),
                                       value, known=value is not None))
        if SIZE not in keys:
            continue
        try:
            base = styles.paragraph_size(layers, chain)
        except Unproven:
            continue
        for content, run in runs:
            end = at + utf16_length(content)
            if end == at:
                continue
            known = CONTENT.fullmatch(content) is not None
            try:
                size = styles.run(base, _child(run, "rPr")) if known else None
            except Unproven:
                size = None
            actual.append(Interval(keys[SIZE], at, end, size, known=size is not None))
            at = end
    return actual, True


def verify_web_output(intent, observation):
    """Materialize semantic observations from the actual Web output.

    Physical binding is against a trusted in-process export plan or an
    independent acceptance fixture. Every supplied expected interval must
    be nonempty, known, and confined to its exact plain-text paragraph.
    Output is a scoped receipt, never a whole-doc or WPS pass.
    """
    binding = intent.binding
    if (binding.renderer != "web-docxtool-v1" or not TOKEN.fullmatch(binding.profile_token)
            or not TOKEN.fullmatch(binding.plan_token) or not intent.paragraphs):
        raise ValueError("missing trusted Web intent")
    expected, boundaries, wanted = [], {}, {}
    for row in intent.paragraphs:
        slot = row.physical_index
        if (type(slot) is not int or not 0 <= slot < len(intent.body_child_tags)
                or slot in wanted or intent.body_child_tags[slot] != W("p")
                or (not row.sizes and row.layout is None)
                or not isinstance(row.exact_text, str) or not CONTENT.fullmatch(row.exact_text)):
            raise ValueError("invalid planned physical paragraph")
        owner = Owner("body", slot)
        keys = wanted[slot] = {}
        edges = [0]
        for char in row.exact_text:
            edges.append(edges[-1] + utf16_length(char))
        boundaries[owner] = frozenset(edges)
        if row.sizes:
            keys[SIZE] = Key(owner, *SIZE)
            for start, end, size in row.sizes:
                if type(size) is not int or size <= 0:
                    raise ValueError("missing explicit half-point obligation")
                expected.append(Interval(keys[SIZE], start, end, size))
        if row.layout is not None:
            layout = row.layout
            if (layout.alignment not in ALIGNMENTS or type(layout.fixed_line_twips) is not int
                    or not 0 < layout.fixed_line_twips <= 4000):
                raise ValueError("missing explicit paragraph-layout obligation")
            keys[ALIGNMENT] = Key(owner, *ALIGNMENT)
            keys[LINE_SPACING] = Key(owner, *LINE_SPACING)
            expected.extend((
                Interval(keys[ALIGNMENT], 0, edges[-1], layout.alignment),
                Interval(keys[LINE_SPACING], 0, edges[-1], ("exact", "twips", layout.fixed_line_twips)),
            ))
    if (binding != observation.binding or not TOKEN.fullmatch(observation.output_digest)
            or (intent.source_digest is not None and
                (not TOKEN.fullmatch(intent.source_digest) or intent.source_digest != observation.source_digest))
            or sha256(observation.package_bytes).hexdigest() != observation.output_digest):
        return tuple(Finding(item.key, item.start, item.end,
                             State.NEEDS_MORE_EVIDENCE, "unbound_output_package") for item in expected)
    doc = Document(BytesIO(observation.package_bytes))
    actual, shape = _actual(doc, intent, wanted)
    if not shape:
        return tuple(Finding(item.key, item.start, item.end,
                             State.NEEDS_MORE_EVIDENCE, "different_body_topology") for item in expected)
    return tuple(verify(expected, actual, expected_binding=binding, actual_binding=observation.binding,
                        boundaries=boundaries))



def verify_web_size(intent, observation):
    """Compatibility entry point for existing font-size-only acceptance callers."""
    return verify_web_output(intent, observation)


@dataclass(frozen=True)
class WebFormatVerification:
    """Output from the public formatter plus a scoped field receipt."""

    formatted: OfficialFormatResult
    findings: tuple[Finding, ...]


def _profile_json(format_config):
    return json.dumps(format_config, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(",", ":"))


def web_profile_fingerprint(format_config):
    """Bind a Web acceptance obligation to the exact request configuration."""
    return sha256(_profile_json(format_config).encode("utf-8")).hexdigest()


def plan_web_paragraph_layout(source, *, format_config, body_child_tags, paragraphs):
    """Freeze ordinary body/title obligations before rendering the fixture.

    The acceptance caller owns role and physical output coordinates. Only plain
    body/main title are admitted; recognition, gap rows and special layouts are
    not inferred from either docx. The exact request uses the existing profile
    decoders and configuration point-to-twip conversion.
    """
    from docxtool.document.configuration.models import PageSettings, StyleRule, line_spacing_to_twips
    from docxtool.document.configuration.validation import validate_format_config
    from docxtool.document.engine.paragraph_format import align_to_enum
    from docxtool.document.engine.render_provenance import package_digest
    from docxtool.document.engine.render_types import rule_index_for_type

    if (not isinstance(format_config, dict) or not isinstance(format_config.get("styles"), list)
            or not isinstance(format_config.get("page"), dict)):
        raise ValueError("missing parsed Web format configuration")
    validated = validate_format_config(format_config)
    if _profile_json(validated) != _profile_json(format_config):
        raise ValueError("expected a normalized Web format configuration")
    page = PageSettings.from_config_dict(validated)
    rules = StyleRule.from_config_dict(validated)
    tags = tuple(body_child_tags)
    expected = []
    seen = set()
    for row in paragraphs:
        index = row.physical_index
        if (row.role not in {"body", "title"} or type(index) is not int or not 0 <= index < len(tags)
                or tags[index] != W("p") or index in seen or not isinstance(row.exact_text, str)
                or not CONTENT.fullmatch(row.exact_text)):
            raise ValueError("unsupported planned plain Web paragraph")
        seen.add(index)
        rule_index = rule_index_for_type(row.role)
        rule = rules[rule_index]
        alignment = align_to_enum(rule.alignment)
        if alignment is None or alignment.xml_value not in ALIGNMENTS:
            raise ValueError("unsupported planned Web alignment")
        line = rule.line_spacing_pt
        if line is None:
            line_twips = line_spacing_to_twips("page.line_spacing_pt", page.line_spacing_value)
        else:
            line_twips = line_spacing_to_twips(f"styles[{rule_index}].line_spacing_pt", line)
        expected.append(ExpectedParagraph(index, row.exact_text,
                                          layout=ParagraphLayout(alignment.xml_value, line_twips)))
    if not expected:
        raise ValueError("missing planned plain Web paragraphs")
    source_digest = package_digest(source)
    profile = web_profile_fingerprint(format_config)
    token = sha256(_profile_json({
        "source": source_digest, "profile": profile, "body": tags,
        "paragraphs": [(r.physical_index, r.exact_text, r.layout.alignment, r.layout.fixed_line_twips)
                       for r in expected],
    }).encode("utf-8")).hexdigest()
    return WebIntent(Binding("web-docxtool-v1", profile, token), tags, tuple(expected), source_digest)


def format_and_verify_web_copy(source, output, *, format_config, intent: WebIntent,
                               processing_strategy="strict") -> WebFormatVerification:
    """Opt-in official Web export/reopen for an independently specified fixture.

    The caller supplies a new path in its isolated acceptance directory.
    Never add this check as a default over ordinary user exports, and never
    construct intended values by merely echoing the generated package.
    """
    from docxtool.document.diagnostics.logging import log_event
    from docxtool.document.engine.render_provenance import (
        RENDERED_PACKAGE_DIGEST, SOURCE_PACKAGE_DIGEST, capture_render_provenance, package_digest,
    )
    from docxtool.document.official_service import format_official_document

    path = Path(output)
    if path.exists() or path.is_symlink() or path.resolve() == Path(source).resolve():
        raise ValueError("Web verification output must be a new isolated copy")
    profile = _profile_json(format_config)
    token = sha256(profile.encode("utf-8")).hexdigest()
    if (intent.binding.renderer != "web-docxtool-v1" or intent.binding.profile_token != token
            or not TOKEN.fullmatch(intent.binding.plan_token) or not intent.paragraphs):
        raise ValueError("Web verification intent does not match this format configuration")

    if intent.source_digest is not None and intent.source_digest != package_digest(source):
        raise ValueError("Web verification intent does not match this source package")

    started = time.monotonic()
    with capture_render_provenance():
        result = format_official_document(source, path, format_config=json.loads(profile),
                                          processing_strategy=processing_strategy, style_profile="docxtool")
    received = WebObservation(intent.binding, result.export_stats.get(RENDERED_PACKAGE_DIGEST) or "",
                              path.read_bytes(), result.export_stats.get(SOURCE_PACKAGE_DIGEST))
    findings = verify_web_output(intent, received)
    counts = {state: sum(item.state is state for item in findings) for state in State}
    log_event(
        logging.getLogger("docx_tool.application.official"),
        logging.WARNING if counts[State.MISMATCH] or counts[State.NEEDS_MORE_EVIDENCE] else logging.INFO,
        "official.web_format_evidence.complete",
        "\u5df2\u6838\u5bf9\u7f51\u9875\u6392\u7248\u526f\u672c\u7684\u6307\u5b9a\u683c\u5f0f\u8303\u56f4",
        module="core", component="official",
        fields={
            "plan_digest_short": intent.binding.plan_token[:12],
            "duration_ms": int((time.monotonic() - started) * 1000),
            "matched_interval_count": counts[State.MATCH],
            "mismatched_interval_count": counts[State.MISMATCH],
            "unconfirmed_interval_count": counts[State.NEEDS_MORE_EVIDENCE],
        },
    )
    return WebFormatVerification(result, findings)
