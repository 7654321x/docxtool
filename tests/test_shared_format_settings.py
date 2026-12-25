from pathlib import Path

from scripts.build_wps_frontend_assets import (
    ASSETS as SHARED_ASSETS,
    LEGACY_SHARED_REFERENCES,
    WPS_UI_ASSETS,
    validate_wps_ui_ownership,
)


ROOT = Path(__file__).resolve().parents[1]
WEB_ASSETS = ROOT / "src" / "frontend" / "site" / "assets"
WPS = ROOT / "src" / "apps" / "wps"


def test_wps_format_settings_ui_is_host_owned() -> None:
    assert SHARED_ASSETS == ()
    for relative in WPS_UI_ASSETS:
        assert (WPS / relative).is_file(), relative
    validate_wps_ui_ownership()


def test_wps_pages_do_not_load_web_or_legacy_shared_ui_assets() -> None:
    official = (WPS / "format-settings.html").read_text(encoding="utf-8")
    paper = (WPS / "paper" / "paper-format-settings.html").read_text(encoding="utf-8")

    for source in (official, paper):
        assert "/shared/" not in source
        assert "../shared/" not in source

    assert "official-format-settings-ui.css" in official
    assert official.index("official-format-settings-ui.js") < official.index("official-format-settings-adapter.js")
    assert "paper-format-settings-ui.css" in paper
    assert paper.index("paper-format-settings-ui.js") < paper.index("paper-format-settings-adapter.js")


def test_web_and_wps_have_independent_presentation_owners() -> None:
    web_official = WEB_ASSETS / "official-format-settings.html"
    web_paper = WEB_ASSETS / "paper-format-settings.html"
    wps_official = WPS / "official-format-settings-ui.html"
    wps_paper = WPS / "paper" / "paper-format-settings-ui.html"

    assert web_official.is_file() and web_paper.is_file()
    assert wps_official.is_file() and wps_paper.is_file()
    assert web_official != wps_official
    assert web_paper != wps_paper

    build_script = (ROOT / "scripts" / "build_wps_frontend_assets.py").read_text(encoding="utf-8")
    assert "shutil.copyfile" not in build_script
    assert "WPS_UI_ASSETS" in build_script

    for relative in ("DocxToolWps.spec", "main.py"):
        source = (WPS / relative).read_text(encoding="utf-8")
        for legacy in LEGACY_SHARED_REFERENCES:
            assert legacy not in source, f"{relative} must not package legacy shared UI: {legacy}"


def test_host_adapters_keep_data_and_lifecycle_out_of_ui_renderers() -> None:
    web_official_adapter = (WEB_ASSETS / "official-format-settings-web-adapter.js").read_text(encoding="utf-8")
    web_paper_adapter = (WEB_ASSETS / "paper-format-settings-web-adapter.js").read_text(encoding="utf-8")
    wps_official_adapter = (WPS / "official-format-settings-adapter.js").read_text(encoding="utf-8")
    wps_paper_adapter = (WPS / "paper" / "paper-format-settings-adapter.js").read_text(encoding="utf-8")

    assert 'host: "web"' in web_official_adapter
    assert 'host: "web"' in web_paper_adapter
    assert 'host: "wps"' in wps_official_adapter
    assert 'host: "wps"' in wps_paper_adapter

    for adapter in (wps_official_adapter, wps_paper_adapter):
        assert "renderStyleRows" not in adapter
        assert "styleMatrix(" not in adapter
        assert "renderSection(" not in adapter


def test_wps_ui_controllers_are_no_longer_web_build_outputs() -> None:
    official_ui = (WPS / "official-format-settings-ui.js").read_text(encoding="utf-8")
    paper_ui = (WPS / "paper" / "paper-format-settings-ui.js").read_text(encoding="utf-8")
    assert "renderStyleMatrix" in official_ui
    assert "styleMatrix" in paper_ui

    official_host = (WPS / "format-settings.js").read_text(encoding="utf-8")
    paper_host = (WPS / "paper" / "paper-format-settings-entry.js").read_text(encoding="utf-8")
    assert "./official-format-settings-ui.html" in official_host
    assert "./paper-format-settings-ui.html" in paper_host

def test_web_and_wps_keep_the_same_configuration_contract_vocabulary() -> None:
    web_official = (WEB_ASSETS / "official-format-settings-core.js").read_text(encoding="utf-8")
    wps_official = (WPS / "official-format-settings-ui.js").read_text(encoding="utf-8")
    for token in (
        "styles",
        "page_number",
        "numbering",
        "punctuation",
        "letterhead",
        "table_format",
        "cleanup",
        "signature_block",
        "output_suffix",
    ):
        assert token in web_official
        assert token in wps_official

    web_paper = (WEB_ASSETS / "paper-format-settings-core.js").read_text(encoding="utf-8")
    wps_paper = (WPS / "paper" / "paper-format-settings-ui.js").read_text(encoding="utf-8")
    for token in ("template_id", "global_settings", "style_rules", "buildOverlay", "currentConfig"):
        assert token in web_paper
        assert token in wps_paper
