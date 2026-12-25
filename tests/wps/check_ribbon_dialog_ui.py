"""Opt-in Chromium layout regression for WPS Ribbon dialogs (no live WPS or data writes)."""

import argparse
import json
from pathlib import Path
from urllib.parse import urlencode, urlsplit

from playwright.sync_api import sync_playwright


ROOT = Path(__file__).resolve().parents[2] / "src" / "apps" / "wps"
ORIGIN = "http://127.0.0.1:3889"


def mock_control(page, commands, failures):
    def handle(route):
        path = urlsplit(route.request.url).path
        if path == "/runtime/config":
            route.fulfill(json={"controlBaseUrl": ORIGIN, "sessionToken": "browser-test"})
        elif path == "/v1/format/profiles/active":
            route.fulfill(json={"ok": True, "data": {"active_profile": {"format_config": {"styles": [], "page": {}}}}})
        elif path == "/v1/bridge/command":
            commands.append(route.request.post_data_json)
            if failures:
                route.fulfill(status=409, json={"ok": False, "error_code": failures.pop(0)})
            else:
                route.fulfill(json={"ok": True, "data": {"command_sequence": len(commands)}})
        elif path in ("/ribbon-action.html", "/js/user-error-messages.js"):
            route.fulfill(path=str(ROOT / path.lstrip("/")))
        else:
            route.abort()

    page.route(ORIGIN + "/**", handle)


def visible_in_viewport(locator, width, height):
    rect = locator.bounding_box()
    assert rect is not None
    assert rect["x"] >= 0 and rect["y"] >= 0
    assert rect["x"] + rect["width"] <= width + 1
    assert rect["y"] + rect["height"] <= height + 1


def open_action(page, action, **details):
    if action == "add_letterhead" and "inspection" not in details:
        # Same successful empty-inspection payload as the actual Host dialog URL.
        details["inspection"] = json.dumps({"exists": False, "fields": None})
    query = urlencode({
        "action": action, "request_id": "ribbon-browser-regression",
        "host_context_id": "test-host", "host_generation": 1,
        "document_path_hash": "a" * 64, **details,
    })
    page.goto(ORIGIN + "/ribbon-action.html?" + query)


def check_actions(page, width, height, commands, failures):
    commands.clear()
    open_action(page, "apply")
    assert not commands
    assert not page.locator("#sample_letterhead").is_visible()
    assert page.locator("#page_wrap").is_visible()
    assert page.locator("#page_spec").is_disabled()
    assert page.locator("#animation_interval").count() == 0
    assert page.get_by_text("排版速度", exact=True).count() == 0
    whole = page.locator('label.scope-option').bounding_box()
    pages = page.locator("#page_wrap").bounding_box()
    page_label = page.locator("label.scope-choice").bounding_box()
    page_input = page.locator("#page_spec").bounding_box()
    assert whole["y"] + whole["height"] <= pages["y"]
    assert page_input["x"] >= page_label["x"] + page_label["width"] - 1
    assert page_input["width"] >= 100
    radio = page.locator('input[type="radio"]').first.bounding_box()
    assert 14 <= radio["width"] <= 18 and 14 <= radio["height"] <= 18
    page.locator('input[value="pre_format_pages"]').check()
    assert page.locator("#page_wrap").is_visible()
    assert page.locator("#page_spec").is_enabled()
    visible_in_viewport(page.locator("#confirm"), width, height)
    page.locator("#confirm").click()
    assert page.locator("#error").is_visible()
    page.locator("#page_spec").fill("3-5")
    page.locator("#confirm").click()
    page.wait_for_function("window.__closed === true")
    assert len(commands) == 1
    assert commands[0]["command"] == "apply"
    assert commands[0]["format_scope"] == {"mode": "pre_format_pages", "page_spec": "3-5"}
    assert commands[0]["host_context_id"] == "test-host"
    assert commands[0]["document_path_hash"] == "a" * 64
    assert "animation_interval_ms" not in commands[0]
    open_action(page, "apply")
    assert page.locator("#animation_interval").count() == 0
    page.locator('input[value="pre_format_pages"]').check()
    page.locator('input[value="whole"]').check()
    assert page.locator("#page_wrap").is_visible()
    assert page.locator("#page_spec").is_disabled()
    visible_in_viewport(page.locator("#cancel"), width, height)
    page.locator("#cancel").click()
    assert len(commands) == 1

    open_action(page, "add_letterhead")
    assert not page.locator("#replace_wrap").is_visible()
    page.locator("#mark_text").fill("Example")
    page.locator("#agency").fill("A")
    page.locator("#year").fill("2026")
    page.locator("#sequence").fill("1")
    visible_in_viewport(page.locator("#confirm"), width, height)
    page.locator("#confirm").click()
    page.wait_for_function("window.__closed === true")
    assert len(commands) == 2
    assert commands[1]["command"] == "add_letterhead"
    assert commands[1]["letterhead"]["document_number"] == "A〔2026〕1号"

    open_action(page, "add_letterhead")
    visible_in_viewport(page.locator("#sample_letterhead"), width, height)
    page.locator("#sample_letterhead").click()
    page.wait_for_function("window.__closed === true")
    assert len(commands) == 3
    sample = commands[-1]
    assert sample["command"] == "add_letterhead"
    assert sample["letterhead"] == {
        "mark_text": "示例机关文件",
        "document_number": "示例〔" + str(page.evaluate("new Date().getFullYear()")) + "〕1号",
        "signer": "", "separator_style": "straight", "replace_existing": False,
    }

    open_action(page, "add_letterhead", inspection=json.dumps({"exists": True, "replaceable": True, "fields": {}}))
    assert page.locator("#replace_wrap").is_visible()
    page.locator("#sample_letterhead").click()
    assert page.locator("#error").is_visible()
    assert len(commands) == 3
    page.locator("#replace_existing").check()
    page.locator("#sample_letterhead").click()
    page.wait_for_function("window.__closed === true")
    assert len(commands) == 4
    assert commands[-1]["letterhead"]["replace_existing"] is True

    open_action(page, "add_letterhead", inspection=json.dumps({"exists": True, "replaceable": False, "fields": None}))
    assert page.locator("#sample_letterhead").is_disabled()
    assert page.locator("#confirm").is_disabled()
    assert len(commands) == 4

    open_action(page, "add_letterhead")
    failures.append("WPS_COMMAND_BUSY")
    page.locator("#sample_letterhead").click()
    page.locator("#error").get_by_text("当前已有操作正在处理", exact=False).wait_for()
    assert page.locator("#sample_letterhead").is_enabled()
    assert not page.evaluate("window.__closed")
    page.locator("#cancel").click()
    assert len(commands) == 5

    open_action(page, "apply")
    failures.append("WPS_COMMAND_BUSY")
    page.locator("#confirm").click()
    page.locator("#error").get_by_text("当前已有操作正在处理", exact=False).wait_for()
    assert not page.evaluate("window.__closed")
    assert page.locator("#confirm").is_enabled()
    print(f"RIBBON_ACTIONS_PASS {width}x{height}")


def check_settings(page, width, height):
    page.goto("about:blank")
    css = (ROOT / "official-format-settings-ui.css").read_text(encoding="utf-8")
    markup = (ROOT / "official-format-settings-ui.html").read_text(encoding="utf-8")
    page.set_content(
        '<html><style>' + css + '</style><body data-host="wps">'
        '<main id="officialSettingsMount" class="official-settings-root">' + markup + '</main></body></html>'
    )
    visible_in_viewport(page.locator('[data-action="save"]'), width, height)
    visible_in_viewport(page.locator('[data-action="reset"]'), width, height)
    scroll = page.locator(".official-editor-scroll").bounding_box()
    assert scroll["height"] >= 70
    assert page.evaluate("document.documentElement.scrollWidth === document.documentElement.clientWidth")
    assert page.locator(".settings-toc a").first.bounding_box()["width"] < width
    if width <= 720:
        assert page.locator("#templateSelect").bounding_box()["height"] <= 40
    page.add_script_tag(path=ROOT / "official-format-settings-ui.js")
    page.evaluate("DocxToolOfficialSettingsCore.init()")
    page.locator("#pageNumberBold").check()
    page.locator('.settings-toc a[href="#settingFrontMatter"]').click()
    assert not page.locator("#letterheadEnabled").is_checked()
    page.locator("#letterheadMarkFont").fill("黑体")
    page.locator("#letterheadMarkSize").fill("38.5")
    page.locator("#letterheadMarkColor").select_option("C00000")
    page.locator("#letterheadSeparatorColor").select_option("B22222")
    page.locator("#letterheadNumberSize").fill("18.5")
    page.locator("#letterheadSignerSize").fill("15.5")
    page.locator('.settings-toc a[href="#settingTitles"]').click()
    page.locator('[data-official-style-group="paragraph"][data-official-style-section="settingTitles"]').click()
    page.locator("#style_body_spacingBefore").select_option("跟随全局")
    page.locator('[data-official-style-group="pagination"][data-official-style-section="settingTitles"]').click()
    page.locator("#style_body_pageBreakBefore").check()
    result = page.evaluate("DocxToolOfficialSettingsCore.collect()")
    assert result["page_number"]["bold"] is True
    assert result["letterhead"]["mark_font_name"] == "黑体"
    assert result["letterhead"]["mark_font_size_pt"] == 38.5
    assert result["letterhead"]["mark_color"] == "C00000"
    assert result["letterhead"]["separator_color"] == "B22222"
    assert result["letterhead"]["document_number_font_size_pt"] == 18.5
    assert result["letterhead"]["signer_font_size_pt"] == 15.5
    assert result["styles"][5]["spacing_before_follow_global"] is True
    assert result["styles"][5]["page_break_before"] is True
    assert page.evaluate("document.documentElement.scrollWidth === document.documentElement.clientWidth")
    print(f"FORMAT_SETTINGS_LAYOUT_PASS {width}x{height}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--channel", default="chrome", help="Installed Chromium browser channel")
    args = parser.parse_args()
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel=args.channel, headless=True)
        page = browser.new_page()
        page.add_init_script("window.__closed=false; window.close=()=>{window.__closed=true;};")
        commands = []
        failures = []
        mock_control(page, commands, failures)
        for width, height in ((320, 300), (450, 450), (560, 560)):
            page.set_viewport_size({"width": width, "height": height})
            check_actions(page, width, height, commands, failures)
        for width, height in ((320, 300), (390, 360), (450, 450), (600, 450), (800, 500), (1120, 720)):
            page.set_viewport_size({"width": width, "height": height})
            check_settings(page, width, height)
        browser.close()
    print("WPS_RIBBON_UI_BROWSER_PASS (not native WPS)")


if __name__ == "__main__":
    main()
