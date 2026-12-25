from pathlib import Path as P
import tempfile
import unittest
from hashlib import sha256
from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.enum.style import WD_STYLE_TYPE
from apps.wps.control.native_default_language import verify_body_languages, decision
from apps.wps.control.native_format_plan import NativeFormatPlanError
from docxtool.document.configuration.models import PageSettings, ConfigValidationError

from docxtool.document.engine.source_default_language import (
    preserve_source_language_defaults as setdefs,
    unconfirmed_nondefault_style_bindings as affected,
)


def addlang(node, fields):
    f = OxmlElement("w:lang")
    for k, v in fields.items():
        f.set(qn("w:" + k), v)
    node.append(f)
    return f


def fields(node):
    return (
        {k: node.get(qn("w:" + k)) for k in ("val", "eastAsia", "bidi")} if node is not None else {}
    )


def getnorm(d):
    return d.styles["Normal"]._element


class T(unittest.TestCase):
    def test_default_zh_preserves_explicit_NonTarget(self):
        s = Document()
        a = Document()
        norm = getnorm(s).get_or_add_rPr()
        v = {"eastAsia": "en-US", "val": "es-ES", "bidi": "fa-IR"}
        addlang(norm, v)
        r = a.add_paragraph().add_run("JP")
        explicit = addlang(r._r.get_or_add_rPr(), {"eastAsia": "ja-JP"})
        setdefs(s, a, "zh-CN", local_scope=False)
        self.assertEqual(fields(getnorm(a).find(qn("w:rPr") + "/" + qn("w:lang"))), v)
        self.assertEqual(explicit.get(qn("w:eastAsia")), "ja-JP")

    def test_default_slots_not_invented(self):
        s = Document()
        a = Document()
        s.styles.element.remove(s.styles.element.find(qn("w:docDefaults")))
        setdefs(s, a, "zh-CN", local_scope=False)
        dest = a.styles.element.xpath("w:docDefaults/w:rPrDefault/w:rPr/w:lang")[0]
        self.assertEqual(fields(dest), {"val": None, "eastAsia": "zh-CN", "bidi": None})

    def test_explicit_source_style_ja_no_global_write(self):
        s = Document()
        a = Document()
        s.styles.add_style("Japanese author role", WD_STYLE_TYPE.PARAGRAPH)
        n = addlang(
            s.styles["Japanese author role"]._element.get_or_add_rPr(), {"eastAsia": "ja-JP"}
        )
        p = s.add_paragraph("テスト", style="Japanese author role")
        s.add_paragraph("普通中文")
        a.add_paragraph("テスト")
        a.add_paragraph("普通中文")
        setdefs(s, a, "zh-CN", local_scope=False)
        self.assertEqual(
            affected(s),
            (
                {
                    "source_index": 0,
                    "style_type": "paragraph",
                    "style_id": p.style.style_id,
                    "status": "UNCONFIRMED_ROLE_LANGUAGE",
                },
            ),
        )
        self.assertEqual(n.get(qn("w:eastAsia")), "ja-JP")
        self.assertFalse(getnorm(a).xpath('w:rPr/w:lang[@w:eastAsia="ja-JP"]'))
        self.assertNotIn("Japanese author role", a.styles)

    def test_unused_and_empty_are_not_falsely_reported(self):
        s = Document()
        st = s.styles.add_style("Held", WD_STYLE_TYPE.PARAGRAPH)
        addlang(st._element.get_or_add_rPr(), {"eastAsia": "ko-KR"})
        s.add_paragraph("", style="Held")
        self.assertEqual(affected(s), ())



def X(k):
    return qn("w:" + k)


def make(parts):
    d = Document()
    p = d.add_paragraph()
    for text, slots in parts:
        run = p.add_run(text)
        if slots:
            marker = OxmlElement("w:lang")
            for k, v in slots.items():
                marker.set(X(k), v)
            run._r.get_or_add_rPr().append(marker)
    return d


def lang(v):
    return {"val": "en-GB", "eastAsia": v, "bidi": "fa-IR"}


class Test(unittest.TestCase):
    def test_sentence_can_split(self):
        verify_body_languages(
            make([("臺🇨🇳灣", lang("zh-TW"))]),
            make([("臺", lang("zh-TW")), ("🇨🇳灣", lang("zh-TW"))]),
            {},
        )

    def test_new_marker_not_ignored(self):
        with self.assertRaises(NativeFormatPlanError):
            verify_body_languages(make([("A", {})]), make([("A", lang("zh-TW"))]), {})

    def test_three_slots_independent(self):
        for k, v in lang("zh-TW").items():
            d = {**lang("zh-TW"), k: "fr-CA"}
            with self.subTest(k):
                with self.assertRaises(NativeFormatPlanError) as cm:
                    verify_body_languages(
                        make([("ab", lang("zh-TW"))]), make([("a", lang("zh-TW")), ("b", d)]), {}
                    )
                self.assertEqual(cm.exception.evidence["start_utf16"], 1)

    def test_cross_control(self):
        left = make([("Z\n🇨🇳", {}), ("X", lang("zh-TW"))])
        right = make([("Z\n🇨🇳", {}), ("X", {})])
        with self.assertRaises(NativeFormatPlanError) as cm:
            verify_body_languages(left, right, {})
        self.assertEqual(cm.exception.evidence["start_utf16"], 6)

    def test_prefix_exemption_only_bound(self):
        before = make([("1. ", {}), ("甲", lang("zh-TW"))])
        after = make([("1. ", lang("zh-CN")), ("甲", lang("zh-TW"))])
        verify_body_languages(before, after, {0: "1. "})
        with self.assertRaises(NativeFormatPlanError):
            verify_body_languages(before, after, {})
        with self.assertRaises(NativeFormatPlanError):
            verify_body_languages(
                before, make([("1. ", lang("zh-CN")), ("甲", lang("zh-CN"))]), {0: "1. "}
            )

    def test_foreign_style_not_applied(self):
        verify_body_languages(make([("x", {})]), make([("x", {})]), {})




class TestLanguageOrigin(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        s = Document()
        n = s.styles.element.xpath("w:docDefaults/w:rPrDefault/w:rPr/w:lang")[0]
        n.set(qn("w:eastAsia"), "en-US")
        self.raw = P(self.temp.name) / "source.docx"
        s.save(self.raw)
        self.host = Document(self.raw)
        normal = self.host.styles["Normal"]._element
        addlang(normal.get_or_add_rPr(), {"eastAsia": "en-US", "val": "it-IT"})
        self.digest = sha256(self.raw.read_bytes()).hexdigest()

    def test_declared_profile_enum(self):
        self.assertEqual(PageSettings.from_config_dict({}).east_asia_language, "zh-CN")
        with self.assertRaises(ConfigValidationError):
            PageSettings.from_config_dict({"page": {"east_asia_language": "force_everything"}})

    def test_opaque_unsaved_and_unknown_file(self):
        for saved, p, h, why in [
            (False, P("DOES_NOT_EXIST"), None, "unconfirmed_unsaved_origin"),
            (True, P("DOES_NOT_EXIST"), None, "unconfirmed_source_identity"),
            (True, self.raw, "incorrect", "unconfirmed_source_revision"),
        ]:
            self.assertEqual(decision({}, self.host, saved, p, h, False), (why, None))

    def test_native_implicit_is_only_explicitly_proved_source(self):
        name, c = decision({}, self.host, True, self.raw, self.digest, False)
        self.assertEqual(name, "bound_default")
        self.assertEqual((c["source_lcid"], c["target_lcid"]), (1033, 2052))
        s = Document(self.raw)
        addlang(s.styles["Normal"]._element.get_or_add_rPr(), {"eastAsia": "en-US"})
        s.save(self.raw)
        self.assertEqual(
            decision(
                {}, self.host, True, self.raw, sha256(self.raw.read_bytes()).hexdigest(), False
            ),
            ("explicit_normal_preserved", None),
        )

    def test_selection_and_preserve_mode_do_not_mutate(self):
        self.assertEqual(
            decision(
                {"page": {"east_asia_language": "preserve"}}, self.host, False, None, None, False
            ),
            ("preserve_requested", None),
        )
        self.assertEqual(
            decision({}, self.host, False, None, None, True),
            ("selection_preserves_shared_style", None),
        )

    def test_wrong_package_source_remains_unproven(self):
        self.raw.write_bytes(b"wrong")
        self.assertEqual(
            decision(
                {}, self.host, True, self.raw, sha256(self.raw.read_bytes()).hexdigest(), False
            ),
            ("unconfirmed_source_styles_part", None),
        )


if __name__ == "__main__":
    unittest.main()
