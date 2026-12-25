import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class PagesProxyPackagingTest(unittest.TestCase):
    def test_frontend_release_matches_package_version(self):
        pages = ROOT / "src" / "frontend" / "site"
        project = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
        source = (ROOT / "src" / "docxtool" / "version.py").read_text(encoding="utf-8")
        version = re.search(r'^version\s*=\s*"([^"]+)"', project, re.MULTILINE).group(1)
        self.assertIn(f'_SOURCE_VERSION = "{version}"', source)
        changelog = json.loads((pages / "data" / "changelog.json").read_text(encoding="utf-8"))
        self.assertEqual(changelog["currentVersion"]["version"], version)
        download = (pages / "download.html").read_text(encoding="utf-8")
        # Site download clients may still be an older published artifact.
        # The current source version is authoritative in release metadata,
        # while the page renders that data dynamically at runtime.
        self.assertIn('id="dlVersion"', download)
        self.assertIn("loadReleaseData()", download)
        changelog_html = (pages / "changelog.html").read_text(encoding="utf-8")
        # The public history URL now forwards to the latest published update on /download;
        # the canonical changelog.json still retains all historical notes.
        self.assertIn("location.replace('/download#latest-updates')", changelog_html)
        self.assertIn('id="latestChangelog"', download)
        self.assertIn('loadReleaseData()', download)
        self.assertNotIn('data-version="', changelog_html)
        self.assertNotIn(f'>v{changelog["versions"][0]["version"]}<', changelog_html)

    def test_pages_directory_is_authoritative_frontend(self):
        frontend = ROOT / "src" / "frontend"
        pages = frontend / "site"

        self.assertTrue((pages / "index.html").exists(), "src/frontend/site/index.html should be the production page")
        self.assertTrue((pages / "_worker.js").exists(), "src/frontend/site/_worker.js should be the production Worker")
        self.assertFalse((frontend / "legacy").exists(), "legacy frontend should be removed from the published tree")

        production_entrypoints = [
            path.relative_to(frontend).as_posix()
            for path in frontend.rglob("*")
            if path.is_file() and path.name in {"index.html", "_worker.js"}
        ]
        self.assertEqual(
            sorted(production_entrypoints),
            [
                "site/_worker.js",
                "site/index.html",
            ],
        )

    def test_pages_worker_proxy_is_packaged(self):
        worker = ROOT / "src" / "frontend" / "site" / "_worker.js"

        self.assertTrue(worker.exists(), "src/frontend/site/_worker.js should proxy /api/* to the backend")
        text = worker.read_text(encoding="utf-8")
        self.assertIn("BACKEND_BASE_URL", text)
        self.assertIn("PROXY_SECRET", text)
        self.assertNotIn("CF_ACCESS_CLIENT_ID", text)
        self.assertNotIn("CF_ACCESS_CLIENT_SECRET", text)
        self.assertIn("shouldProxyPath", text)
        self.assertIn("isAdminProxyPath", text)
        self.assertIn("/api/upload", text)
        self.assertIn("/monitor", text)
        self.assertIn("/admin/login", text)
        self.assertIn("/wps-api/v1/auth/login", text)
        self.assertIn("/ban", text)
        self.assertIn("env.ASSETS.fetch(request)", text)
        self.assertIn('"X-Admin-Token"', text)
        self.assertIn('"CF-Connecting-IP"', text)
        self.assertIn('"X-Forwarded-For"', text)
        self.assertIn('"CF-Access-Client-Id"', text)
        self.assertIn('"CF-Access-Client-Secret"', text)
        self.assertNotIn('headers.set("CF-Access-Client-Id"', text)
        self.assertNotIn('headers.set("CF-Access-Client-Secret"', text)

    def test_pages_frontend_uses_same_origin_api(self):
        index_html = (ROOT / "src" / "frontend" / "site" / "index.html").read_text(encoding="utf-8")
        format_html = (ROOT / "src" / "frontend" / "site" / "format.html").read_text(encoding="utf-8")
        format_js = (ROOT / "src" / "frontend" / "site" / "assets" / "format.js").read_text(encoding="utf-8")

        self.assertNotIn("trycloudflare.com", index_html)
        self.assertNotIn("trycloudflare.com", format_html)
        self.assertNotIn("trycloudflare.com", format_js)
        self.assertIn("const API_PREFIX = '/api'", format_js, "online formatting API calls should live in the extracted format script")
        self.assertIn("location.replace('/format'", index_html)
        self.assertNotIn('/assets/landing.css', index_html)
        self.assertNotIn('/assets/home.css', index_html)
        self.assertNotIn('/assets/home.js', index_html)
        self.assertIn(
            '<script src="/assets/format.js?v=',
            format_html,
            "format.html should load the extracted formatting script",
        )
        self.assertNotIn('id="dropZone"', index_html, "homepage should not embed the upload component")

    def test_homepage_directly_enters_the_tool_without_marketing_or_image_dependencies(self):
        pages = ROOT / "src" / "frontend" / "site"
        index_html = (pages / "index.html").read_text(encoding="utf-8")
        format_html = (pages / "format.html").read_text(encoding="utf-8")
        assets = pages / "assets" / "images"

        self.assertIn("location.replace('/format'", index_html)
        self.assertIn('href="/format"', index_html)
        self.assertNotIn("<img", index_html)
        self.assertNotIn("<picture", index_html)
        self.assertNotIn("home-hero", index_html)
        self.assertNotIn("format-hero", format_html)
        self.assertIn('class="format-fullwidth-container"', format_html)
        self.assertIn('id="formatActionsHost"', format_html)
        self.assertNotIn("fetch(", index_html)
        self.assertNotIn("/api/", index_html)
        self.assertEqual(
            sorted(path.name for path in assets.iterdir()),
            ["ceramic-loop.webp", "wps-ribbon-open.png", "wps-taskpane-guide.png"],
        )
        for name in ("site.css", "landing.css", "format.css", "download.css", "changelog.css", "help.css"):
            self.assertNotIn("hero-bg", (pages / "assets" / name).read_text(encoding="utf-8"), name)

    def test_help_uses_current_text_only_ribbon_flow_without_legacy_screenshots(self):
        pages = ROOT / "src" / "frontend" / "site"
        help_html = (pages / "help.html").read_text(encoding="utf-8")
        help_css = (pages / "assets" / "help.css").read_text(encoding="utf-8")

        self.assertIn("在 WPS 顶部菜单栏找到", help_html)
        self.assertIn("无需打开侧边栏", help_html)
        self.assertIn("选择范围并一键排版", help_html)
        self.assertNotIn("wps-ribbon-open.png", help_html)
        self.assertNotIn("wps-taskpane-guide.png", help_html)
        self.assertNotIn("wps-tutorial-preview", help_css)
        self.assertIn("grid-template-columns:minmax(0,1fr)", help_css)

    def test_format_page_requires_explicit_start_action(self):
        pages = ROOT / "src" / "frontend" / "site"
        format_html = (pages / "format.html").read_text(encoding="utf-8")
        format_js = (pages / "assets" / "format.js").read_text(encoding="utf-8")
        upload_vue = (
            ROOT / "src" / "frontend" / "format-app" / "src" / "components" / "UploadPanel.vue"
        ).read_text(encoding="utf-8")

        self.assertIn('id="formatApp"', format_html)
        self.assertIn('<script src="/assets/format-vue.js?v=', format_html)
        self.assertIn('<link rel="stylesheet" href="/assets/format-vue.css?v=', format_html)
        self.assertNotIn('id="file"', format_html)
        self.assertNotIn('id="startFormatButton"', format_html)
        self.assertNotIn('id="settingsButton"', format_html)
        self.assertIn("function startFormatting()", format_js)
        self.assertIn("'select-file':file=>selectFile(file)", format_js)
        self.assertIn("'start-format':()=>startFormatting()", format_js)
        self.assertIn('type="file"', upload_vue)
        self.assertIn("send('open-settings')", upload_vue)
        self.assertIn("send('start-format')", upload_vue)
        self.assertNotIn('onchange="upload(this.files[0])"', format_html)
        self.assertIn('id="paperRuleTemplateSelect"', format_html)
        self.assertIn('data-action="paper-template-select"', format_html)
        self.assertIn("function syncPaperTemplateSelect(select)", format_js)
        self.assertIn("selectPaperTemplate(target.value)", format_js)
        self.assertIn('id="formatRuleNotice"', format_html)
        self.assertIn("document.getElementById('formatRuleNotice')", format_js)
        self.assertNotIn(
            "function status(text,cls){shellProgress=",
            format_js,
        )

        settings_start = format_html.index('<section class="format-settings-panel"')
        settings_end = format_html.index("</section>", settings_start)
        status_index = format_html.index('id="formatStatusApp"')
        self.assertGreater(status_index, settings_start)
        self.assertLess(status_index, settings_end)
        self.assertIn('id="formatActionsHost"', format_html)
        self.assertIn('id="settingsModal" role="dialog"', format_html)
        self.assertNotIn('id="recognitionSummary"', format_html)
        self.assertNotIn('toggle-recognition-review', format_html)

    def test_format_vue_bundle_is_browser_safe(self):
        pages = ROOT / "src" / "frontend" / "site"
        bundle = (pages / "assets" / "format-vue.js").read_text(encoding="utf-8")
        vite_config = (
            ROOT / "src" / "frontend" / "format-app" / "vite.config.js"
        ).read_text(encoding="utf-8")

        self.assertIn("'process.env.NODE_ENV': JSON.stringify('production')", vite_config)
        self.assertNotIn("process.env", bundle)
        self.assertNotRegex(bundle, r"\bprocess\.")
        self.assertIn("DocxToolFormatShell", bundle)

    def test_official_format_settings_module_is_packaged(self):
        pages = ROOT / "src" / "frontend" / "site"
        format_html = (pages / "format.html").read_text(encoding="utf-8")
        assets = pages / "assets"

        for filename in (
            "official-format-settings.html",
            "official-format-settings.css",
            "official-format-settings.js",
        ):
            self.assertTrue((assets / filename).is_file(), f"{filename} should be packaged")
        self.assertIn('data-official-settings-static="true"', format_html)
        self.assertIn('DOCXTOOL_EMBED_OFFICIAL_SETTINGS_START', format_html)
        self.assertIn('data-paper-settings-static="true"', format_html)
        self.assertIn('DOCXTOOL_EMBED_PAPER_SETTINGS_START', format_html)
        self.assertNotIn('<link rel="stylesheet" href="/assets/official-format-settings.css?v=', format_html)
        self.assertNotIn('<link rel="stylesheet" href="/assets/paper-format-settings.css?v=', format_html)
        self.assertNotIn('data-official-format-settings-src=', format_html)
        self.assertNotIn('data-paper-format-settings-src=', format_html)
        self.assertNotIn('<script src="/assets/official-format-settings.js"', format_html)
        self.assertNotIn('<script src="/assets/official-format-settings-core.js?v=', format_html)
        self.assertNotIn('<script src="/assets/official-format-settings-web-adapter.js?v=', format_html)
        self.assertNotIn('<link rel="stylesheet" href="/assets/paper-format-settings.css">', format_html)
        self.assertNotIn('<script src="/assets/paper-format-settings.js"', format_html)
        self.assertNotIn('<script src="/assets/paper-format-settings-core.js?v=', format_html)
        self.assertNotIn('<script src="/assets/paper-format-settings-web-adapter.js?v=', format_html)
        format_js = (assets / "format.js").read_text(encoding="utf-8")
        self.assertIn("loadSettingsScript", format_js)
        self.assertIn("loadSettingsScriptChain", format_js)
        self.assertIn("warmSettingsResources", format_js)
        self.assertIn("ensureOfficialSettingsReady", format_js)
        self.assertIn("ensurePaperSettingsReady", format_js)
        self.assertIn("ensureSettingsStylesReady", format_js)
        self.assertNotIn("loadSettingsMarkupOnce", format_js)

    def test_format_types_are_data_driven(self):
        format_types = json.loads(
            (ROOT / "src" / "frontend" / "site" / "data" / "format-types.json").read_text(encoding="utf-8")
        )
        types = format_types.get("types")
        self.assertIsInstance(types, list)
        self.assertEqual({item.get("id") for item in types}, {"official", "paper"})
        format_html = (ROOT / "src" / "frontend" / "site" / "format.html").read_text(encoding="utf-8")
        format_js = (ROOT / "src" / "frontend" / "site" / "assets" / "format.js").read_text(encoding="utf-8")
        self.assertIn('id="formatTypesData" type="application/json"', format_html)
        self.assertIn("DOCXTOOL_EMBED_FORMAT_TYPES_START", format_html)
        self.assertIn("loadEmbeddedFormatTypes", format_js)
        self.assertNotIn("FORMAT_TYPES_URL", format_js)

    def test_paper_templates_are_loaded_from_the_web_api(self):
        format_js = (ROOT / "src" / "frontend" / "site" / "assets" / "format.js").read_text(encoding="utf-8")

        self.assertIn("/api/paper/templates", format_js)
        self.assertIn("loadPaperTemplates", format_js)
        self.assertIn("X-Format-Mode", format_js)
        self.assertIn("X-Paper-Template-Id", format_js)
        self.assertNotIn("西南政法大学", format_js)
        self.assertNotIn("通用理工论文", format_js)

    def test_download_page_exposes_two_password_protected_client_downloads(self):
        index_html = (ROOT / "src" / "frontend" / "site" / "index.html").read_text(encoding="utf-8")
        download_html = (ROOT / "src" / "frontend" / "site" / "download.html").read_text(encoding="utf-8")
        site_js = (ROOT / "src" / "frontend" / "site" / "assets" / "site.js").read_text(encoding="utf-8")

        self.assertIn("location.replace('/format'", index_html)
        self.assertIn('>下载客户端</a>', download_html)
        self.assertEqual(
            index_html.count('href="/downloads/DocxToolWps.exe"'),
            0,
            "homepage should route client downloads to /download",
        )
        self.assertNotIn('const DOWNLOAD_HREF = "/download"', site_js, "shared navigation should not render the removed header download CTA")
        self.assertNotIn('>下载客户端</a>', site_js)
        self.assertEqual(download_html.count('href="/downloads/DocxToolWps.exe"'), 0)
        self.assertIn('href="https://wwbuj.lanzouw.com/b00jfiv2cj"', download_html)
        self.assertIn('href="https://wwbuj.lanzouw.com/b00jfnyrni"', download_html)
        self.assertEqual(download_html.count('>立即下载</a>'), 2)
        self.assertEqual(download_html.count('target="_blank"'), 2)
        self.assertEqual(download_html.count('rel="noopener noreferrer"'), 2)
        self.assertEqual(download_html.count('class="download-access-code">提取码 <strong>1234</strong>'), 2)
        self.assertIn("document.getElementById('linuxDownloadBtn')", download_html)
        self.assertIn("navigator.clipboard.writeText('1234')", download_html)
        self.assertNotIn(">复制</button>", download_html)
        self.assertNotIn("47.8 MB", download_html)
        self.assertNotIn("platform-download-sub", download_html)
        self.assertNotIn("platform-download-code", download_html)
        self.assertNotIn("8888", download_html)

    def test_download_page_describes_client_platform_support(self):
        download_html = (ROOT / "src" / "frontend" / "site" / "download.html").read_text(encoding="utf-8")

        self.assertIn('id="download-client"', download_html)
        self.assertIn("支持 Windows 7 / 8.1 / 10 / 11", download_html)

        cards = {}
        for platform in ("Windows", "Linux", "macOS"):
            match = re.search(
                rf'<article class="platform-card(?: platform-card-featured)?" data-platform="{platform}">(.*?)</article>',
                download_html,
                re.DOTALL,
            )
            self.assertIsNotNone(match, f"{platform} card should be present")
            cards[platform] = match.group(1)

        self.assertLess(download_html.index('data-platform="Windows"'), download_html.index('data-platform="Linux"'))
        self.assertLess(download_html.index('data-platform="Linux"'), download_html.index('data-platform="macOS"'))
        self.assertIn("国产系统下载", cards["Linux"])
        self.assertIn("统信 UOS", cards["Linux"])
        self.assertIn("银河麒麟", cards["Linux"])
        self.assertIn("请核对兼容性", cards["Linux"])
        self.assertIn('href="https://wwbuj.lanzouw.com/b00jfnyrni"', cards["Linux"])
        self.assertIn('id="linuxDownloadBtn"', cards["Linux"])
        for platform in ("Windows", "Linux"):
            self.assertIn('class="platform-meta"', cards[platform])
            self.assertIn("当前版本", cards[platform])
            self.assertIn("更新时间", cards[platform])
            self.assertRegex(
                cards[platform],
                r'(?s)<div class="platform-download-group">\s*'
                r'<p class="download-access-code">提取码 <strong>1234</strong></p>\s*'
                r'<a [^>]+>立即下载</a>',
            )
            self.assertNotIn("开发中", cards[platform])
            self.assertIn('rel="noopener noreferrer"', cards[platform])
        self.assertIn('id="dlVersion"', cards["Windows"])
        self.assertIn('id="dlDate"', cards["Windows"])
        self.assertIn('id="dlLinuxVersion"', cards["Linux"])
        self.assertIn('id="dlLinuxDate"', cards["Linux"])
        self.assertIn("linuxVersionEl.textContent", download_html)
        self.assertIn("linuxDateEl.textContent", download_html)
        self.assertIn("兼容性适配中", cards["macOS"])
        self.assertNotIn("开发中", cards["macOS"])
        self.assertNotIn("<a ", cards["macOS"])

    def test_changelog_is_data_driven(self):
        pages = ROOT / "src" / "frontend" / "site"
        data = json.loads((pages / "data" / "changelog.json").read_text(encoding="utf-8"))

        current_version = data.get("currentVersion")
        self.assertIsInstance(current_version, dict)
        self.assertIsInstance(current_version.get("version"), str)
        self.assertIsInstance(current_version.get("date"), str)
        versions = data.get("versions")
        self.assertIsInstance(versions, list)
        self.assertTrue(versions, "changelog.json should contain released versions")
        for entry in versions:
            self.assertIsInstance(entry.get("version"), str)
            self.assertIsInstance(entry.get("date"), str)
            self.assertIsInstance(entry.get("content"), list)
            self.assertTrue(
                any(isinstance(item, str) and item.strip() for item in entry["content"]),
                f"version {entry['version']} must have user-visible update notes",
            )
        self.assertNotIn("5.9.6", [entry["version"] for entry in versions])

        site_js = (pages / "assets" / "site.js").read_text(encoding="utf-8")
        self.assertIn("/data/changelog.json", site_js, "changelog data URL should stay in the shared loader")
        self.assertEqual(
            site_js.count('versionedAssetUrl("/data/changelog.json")'),
            1,
            "changelog data URL should have one canonical fetch definition",
        )
        download_html = (pages / "download.html").read_text(encoding="utf-8")
        changelog_html = (pages / "changelog.html").read_text(encoding="utf-8")
        self.assertEqual(
            download_html.count("/api/version"),
            1,
            "only the architecture comment may mention /api/version; the page must not call the backend update-check API",
        )
        self.assertIn("loadReleaseData", download_html, "download page should reuse shared release metadata")
        self.assertNotIn("本版本暂无更新说明。", changelog_html)
        self.assertNotIn('data-version="5.9.6"', changelog_html)

    def test_changelog_current_version_matches_package_version(self):
        data = json.loads((ROOT / "src" / "frontend" / "site" / "data" / "changelog.json").read_text(encoding="utf-8"))

        self.assertTrue(data["versions"], "changelog.json should contain released versions")
        self.assertEqual(
            data["currentVersion"]["version"],
            re.search(
                r'^version\s*=\s*"([^"]+)"',
                (ROOT / "pyproject.toml").read_text(encoding="utf-8"),
                re.MULTILINE,
            ).group(1),
            "changelog current-version metadata must match the source release version",
        )
        self.assertTrue(
            any(item.strip() for item in data["versions"][0]["content"]),
            "latest changelog entry must contain user-visible update notes",
        )

    def test_pages_header_hides_auth_actions_and_download_has_no_arrow(self):
        html = (ROOT / "src" / "frontend" / "site" / "format.html").read_text(encoding="utf-8")

        self.assertNotIn('id="authButton"', html)
        self.assertNotIn('id="logoutButton"', html)
        self.assertIn('>下载客户端</a>', html)
        self.assertNotIn('>↓ 下载客户端</a>', html)
        self.assertNotIn('→', html)
        self.assertNotIn('id="site-footer"', html)

    def test_wps_client_exe_stays_outside_pages_source_tree(self):
        exe = (
            ROOT
            / "resources"
            / "frontend"
            / "pages"
            / "downloads"
            / "DocxToolWps.exe"
        )

        self.assertFalse(
            exe.exists(),
            "WPS client EXE must stay outside the Git/Pages source tree",
        )


    def test_ci_builds_python_package(self):
        workflow = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")

        self.assertIn("python scripts/run_test_suites.py --suite full", workflow)
        self.assertIn("python -m ruff check src tests scripts", workflow)
        node_job = workflow.split("\n  node-tests:\n", 1)[1].split("\n  windows-wps-release:\n", 1)[0]
        frontend_step = node_job.split("- name: Run frontend Node regression tests", 1)[1]
        self.assertRegex(frontend_step, r"(?m)^\s+node --test \\\s*$")
        self.assertIn("tests/worker-routing.test.mjs", frontend_step)
        self.assertIn("python -m pip install --require-hashes -r requirements-dev.lock", workflow)
        self.assertIn("python -m build", workflow)


if __name__ == "__main__":
    unittest.main()
