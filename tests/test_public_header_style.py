"""Public website navigation must be consistent across all entry pages."""
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1] / "src/frontend/site"
PAGES = ("format.html", "download.html", "help.html")
LINKS = ("/", "/download", "/help")


def test_active_public_pages_share_the_same_unframed_navigation_markup():
    signatures = []
    for page in PAGES:
        html = (ROOT / page).read_text(encoding="utf-8")
        assert '<header id="site-header" class="site-header">' in html, page
        assert '<nav class="navlinks" aria-label="主导航">' in html, page
        assert '<nav class="nav-mobile" id="navMobile" aria-label="移动端导航">' in html, page
        assert 'aria-expanded="false"' in html, page
        header = html.split('<header id="site-header" class="site-header">', 1)[1].split("</header>", 1)[0]
        if page == "format.html":
            header = re.sub(
                r'<div class="format-brand-group">\s*(<a class="brand"[^>]*>.*?</a>)\s*'
                r'<h1 id="format-page-title">在线排版</h1>\s*</div>',
                r"\1",
                header,
                count=1,
                flags=re.DOTALL,
            )
        signatures.append(re.sub(r"\s+", " ", header).strip())
        for href in LINKS:
            assert header.count('href="' + href + '"') >= 2, (page, href)
    assert len(set(signatures)) == 1, "The shared header structure must match across pages"


def test_legacy_entry_routes_are_lightweight_redirects():
    index = (ROOT / "index.html").read_text(encoding="utf-8")
    changelog = (ROOT / "changelog.html").read_text(encoding="utf-8")
    assert "location.replace('/format'" in index
    assert "location.replace('/download#latest-updates')" in changelog
    assert "site-header" not in index
    assert "site-header" not in changelog


def test_unframed_style_has_one_common_header_owner_and_touch_sized_controls():
    css = (ROOT / "assets/site.css").read_text(encoding="utf-8")
    assert ".site-header>.container{min-height:88px;" in css
    assert "All public pages share the same unframed header" in css
    assert ".home-shell .site-header>.container" not in css
    assert ".format-shell .site-header>.container" not in css
    assert "backdrop-filter:blur(6px)" not in css
    assert "min-height:44px" in css
    assert ".nav-toggle{display:none;width:44px;height:44px;" in css
    # Only a narrow viewport may reveal the dropdown after clicking its toggle.
    mobile_rules = css.split("@media(max-width:860px){", 1)[1].split(
        "@media(max-width:720px){", 1
    )[0]
    assert ".nav-mobile.open{display:block}" in mobile_rules
    assert css.count(".nav-mobile.open{display:block}") == 1


def test_shared_navigation_keeps_link_states_and_accessibility():
    js = (ROOT / "assets/site.js").read_text(encoding="utf-8")
    assert 'aria-current="page"' in js
    assert 'toggle.setAttribute("aria-expanded", open ? "true" : "false")' in js
    assert 'toggle.setAttribute("aria-label", open ? "关闭菜单" : "打开菜单")' in js
    assert 'panel.classList.remove("open")' in js
    css = (ROOT / "assets/site.css").read_text(encoding="utf-8")
    assert ".navlinks a.active{background:var(--primary-bg);color:var(--primary);font-weight:600}" in css
    assert ".nav-mobile a.active{background:var(--primary-bg);color:var(--primary);font-weight:600}" in css
