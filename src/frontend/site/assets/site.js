/* Shared navigation and data helpers. */
(function () {
  const FRONTEND_ASSET_VERSION='72dd5fa70ecafc75';
  function versionedAssetUrl(url){
    const separator=String(url).includes('?')?'&':'?';
    return `${url}${separator}v=${encodeURIComponent(FRONTEND_ASSET_VERSION)}`;
  }
  const NAV_ITEMS = [
    { href: "/", label: "在线排版", pattern: /^\/(?:index\.html|format(?:\.html)?)?\/?$/ },
    { href: "/download", label: "下载客户端", pattern: /^\/download(?:\.html)?\/?$/ },
    { href: "/help", label: "使用帮助", pattern: /^\/help(?:\.html)?\/?$/ },
  ];
  function activeItem() {
    const path = window.location.pathname;
    return NAV_ITEMS.find((item) => item.pattern.test(path)) || null;
  }

  function navLink(item, extraClass = "") {
    const active = activeItem() === item;
    return `<a href="${item.href}" class="${extraClass}${active ? " active" : ""}"${active ? ' aria-current="page"' : ""}>${item.label}</a>`;
  }

  function renderHeader() {
    const host = document.getElementById("site-header");
    if (!host) return;
    const current = activeItem();
    if (current) {
      host.querySelectorAll("a").forEach((link) => {
        const href = link.getAttribute("href");
        if (href === current.href) {
          link.classList.add("active");
          link.setAttribute("aria-current", "page");
        } else {
          link.classList.remove("active");
          link.removeAttribute("aria-current");
        }
      });
    }
    const toggle = host.querySelector(".nav-toggle");
    const panel = host.querySelector(".nav-mobile");
    if (!toggle || !panel) return;
    toggle.addEventListener("click", () => {
      const open = panel.classList.toggle("open");
      toggle.setAttribute("aria-expanded", open ? "true" : "false");
      toggle.setAttribute("aria-label", open ? "关闭菜单" : "打开菜单");
      toggle.textContent = open ? "✕" : "☰";
    });
    panel.addEventListener("click", (event) => {
      if (!event.target.closest("a")) return;
      panel.classList.remove("open");
      toggle.setAttribute("aria-expanded", "false");
      toggle.setAttribute("aria-label", "打开菜单");
      toggle.textContent = "☰";
    });
  }

  function escapeHtml(value) {
    return String(value ?? "").replace(/[&<>"']/g, (ch) => ({
      "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
    }[ch]));
  }

  async function fetchJSON(url) {
    const response = await fetch(url);
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    return response.json();
  }

  /* Canonical release data shared by the download and changelog pages. */
  async function loadReleaseData() {
    try {
      const data = await fetchJSON(versionedAssetUrl("/data/changelog.json"));
      const currentVersion = data && data.currentVersion;
      const versions = Array.isArray(data && data.versions) ? data.versions : null;
      if (!currentVersion || typeof currentVersion.version !== "string" || typeof currentVersion.date !== "string") return null;
      if (!versions || !versions.every((v) => v && typeof v.version === "string")) return null;
      return {
        currentVersion,
        versions: versions.map((entry) => {
          const content = Array.isArray(entry.content)
            ? entry.content.filter((item) => typeof item === "string" && item.trim())
            : [];
          return content.length ? Object.assign({}, entry, { content }) : null;
        }).filter(Boolean),
      };
    } catch (_) {
      return null;
    }
  }

  async function loadChangelog() {
    const releaseData = await loadReleaseData();
    return releaseData ? releaseData.versions : null;
  }

  async function recordPageVisit() {
    const current = activeItem();
    if (!current || window.top !== window.self) return;
    try {
      const response = await fetch("/api/page-visit", {
        method: "POST",
        credentials: "omit",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ path: current.href }),
        keepalive: true,
      });
      if (!response.ok) console.warn("网页访问记录失败", response.status);
    } catch (error) {
      console.warn("网页访问记录失败", error);
    }
  }

  function boot() {
    renderHeader();
    void recordPageVisit();
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", boot);
  else boot();

  window.DocxToolSite = { escapeHtml, fetchJSON, loadChangelog, loadReleaseData };
})();
