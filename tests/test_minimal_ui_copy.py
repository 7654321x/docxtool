"""UI copy audit: remove only redundant explanations, preserve actionable labels.

No browser runtime is needed to validate static copy/accessibility contracts.
"""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "src" / "frontend" / "site"
WPS = ROOT / "src" / "apps" / "wps"


def read(root: Path, relative: str) -> str:
    return (root / relative).read_text(encoding="utf-8")


def test_download_keeps_access_code_and_real_buttons_without_repeat_instructions() -> None:
    html = read(WEB, "download.html")
    assert html.count('class="download-access-code"') == 2
    assert html.count("提取码 <strong>1234</strong>") == 2
    assert 'id="downloadBtn"' in html
    assert 'id="linuxDownloadBtn"' in html
    assert "download-hint-grid" not in html
    assert "① 点击立即下载" not in html
    assert 'id="latestUpdateTitle">最近更新' in html
    assert "版本动态" not in html
    assert "开发中" not in html and html.count("兼容性适配中") == 1
    assert "最新版本" not in html
    assert html.count("当前版本") == 2


def test_help_navigation_is_self_explanatory_and_faq_information_remains() -> None:
    html = read(WEB, "help.html")
    for anchor in ("web-guide", "wps-guide", "faq", "contact"):
        assert f'href="#{anchor}"' in html and f'id="{anchor}"' in html
    for text in ("网页版使用教程", "WPS 插件教程", "常见问题", "联系我们"):
        assert text in html
    assert "下面的答案覆盖了大多数首次使用场景" not in html
    assert "获取进一步的使用指引" not in html
    assert "排查使用过程中的常见疑问" not in html
    assert "请勿处理涉密文件" in html
    assert 'id="contactEmail"' in html
    assert 'id="copyContactEmail"' in html
    assert 'class="q"' not in html


def test_official_settings_only_show_one_numbered_menu_and_keep_safety_constraints() -> None:
    for root, relative in (
        (WEB, "assets/official-format-settings.html"),
        (WPS, "official-format-settings-ui.html"),
    ):
        html = read(root, relative)
        assert '<nav class="settings-toc"' in html
        assert 'id="officialSectionTitle"' in html
        assert 'id="officialSectionNumber"' not in html
        assert 'id="officialSectionDescription"' not in html
        assert 'class="sidebar-title"' not in html
        assert 'class="dialog-subtitle"' not in html
        assert 'for="templateSelect"' in html
        assert 'id="letterheadEnabled"' in html
        assert 'id="letterheadStatus"' in html
        assert 'id="wpsDialogError"' in html
        if root == WEB:
            assert "关闭时不新增或重建版头" in html
        else:
            # WPS one-click never inserts a letterhead; this switch only
            # pre-fills the independent Ribbon letterhead action.
            assert "未启用模板预填" in html
            assert "一键排版不插入或替换版头" in html
        assert "不改写单元格文字" in html
        assert 'data-action="reset">恢复默认' in html
        assert 'data-action="save">保存设置' in html


def test_paper_settings_have_current_section_and_status_without_duplicate_header_labels() -> None:
    for root, relative in (
        (WEB, "assets/paper-format-settings.html"),
        (WPS, "paper/paper-format-settings-ui.html"),
    ):
        html = read(root, relative)
        assert 'id="paperSettingsToc"' in html
        assert 'id="paperSectionTitle"' in html
        assert 'id="paperSectionContent"' in html
        assert 'id="paperSectionNumber"' not in html
        assert 'id="paperSectionDescription"' not in html
        assert 'class="paper-editor-sidebar">\n    <nav' in html
        assert 'for="paperTemplateSelect"' in html
        assert 'id="paperSettingsState" role="status"' in html
        assert 'id="paperSettingsSaveHint"' in html
        assert 'id="paperResetButton"' in html
        assert "保存设置" in html


def test_embedded_website_settings_match_canonical_fragments() -> None:
    html = read(WEB, "format.html")
    for identifier in ("paper", "official"):
        name = f"{identifier}-format-settings.html"
        fragment = read(WEB, "assets/" + name).strip()
        start = f"<!-- DOCXTOOL_EMBED_{identifier.upper()}_SETTINGS_START -->"
        end = f"<!-- DOCXTOOL_EMBED_{identifier.upper()}_SETTINGS_END -->"
        actual = html.split(start, 1)[1].split(end, 1)[0].strip()
        assert actual == fragment


def test_editor_and_wps_taskpane_keep_accessibility_and_safe_prompts() -> None:
    component = read(ROOT, "src/frontend/format-app/src/components/UploadPanel.vue")
    html = read(WEB, "format.html")
    wps = read(WPS, "taskpane.html")
    assert "粘贴文字或上传 Word，按模板排版并导出 DOCX。" not in component
    assert "请勿提交涉密内容" in component
    assert "请勿上传涉密文件" in component
    assert 'aria-describedby="formatTextHint"' in component
    assert 'class="visually-hidden">当前模板</label>' in html
    assert 'aria-label="公文排版模板"' in html
    assert 'id="format_scope_label"' in wps
    assert 'id="reader_book_select" aria-label="当前书籍"' in wps
    assert 'id="message" class="meta" aria-live="polite"' in wps
    assert "排版工作台</h2>" not in wps
    assert "让每一份文档井然有序" not in wps
    assert "添加后将直接更新当前文档" in wps


def test_frontend_assets_use_one_rendered_version_after_embed() -> None:
    from scripts.build_frontend_package import (
        _embed_format_types_data, _embed_settings_markup, _read_source,
        _render_files, _source_version,
    )

    original = _read_source(WEB)
    embedded = _embed_format_types_data(_embed_settings_markup(original.copy()))
    version = _source_version(embedded)
    rendered = _render_files(embedded, version)
    assert all((WEB / path).read_bytes() == value for path, value in rendered.items())
    assert re.fullmatch(r"[a-f0-9]{16}", version)
