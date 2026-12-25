(function (root) {
  "use strict";
  const core = root.DocxToolPaperSettingsCore || root.WebPaperFormatSettings;
  let overlayCache = {};

  function clone(value) {
    try { return JSON.parse(JSON.stringify(value ?? {})); } catch (_) { return {}; }
  }
  function readOverlays() { return clone(overlayCache); }
  async function writeOverlays(overlays) {
    const nextCache = clone(overlays);
    const store = root.DocxToolTemplateStore;
    if (store) await store.savePaperOverlays(nextCache);
    overlayCache = nextCache;
    return readOverlays();
  }
  async function loadLocalOverlays() {
    const store = root.DocxToolTemplateStore;
    if (!store) return {};
    try { await store.setNamespace(root.DocxToolAccountNamespace || store.anonymousNamespace()); } catch (_) {
      if (typeof root.status === "function") root.status("旧论文设置迁移暂时失败，原数据仍保留，可稍后重试", "");
    }
    try { await store.migrateLegacy(); } catch (_) {
      if (typeof root.status === "function") root.status("旧论文设置迁移暂时失败，原数据仍保留，可稍后重试", "");
    }
    overlayCache = await store.getPaperOverlays();
    if (core?.configure) core.configure({ readOverlays, writeOverlays, loadMarkup });
    return readOverlays();
  }
  async function loadMarkup() {
    const host = root.document?.getElementById("paperSettingsView");
    if (!host) throw new Error("PAPER_FORMAT_SETTINGS_HOST_MISSING");
    if (host.dataset.paperSettingsLoaded === "true") return true;
    if (typeof host.textContent === "string" && !host.textContent.trim()) throw new Error("PAPER_FORMAT_SETTINGS_STATIC_MISSING");
    host.dataset.paperSettingsLoaded = "true";
    return true;
  }
  function configure(callbacks = {}) {
    return core?.configure?.({ readOverlays, writeOverlays, loadMarkup, ...callbacks });
  }
  const adapter = Object.freeze({
    host: "web", editor: core, configure, load: loadMarkup, loadMarkup, loadLocalOverlays,
    readOverlays, writeOverlays,
    open: id => core?.open?.(id), refresh: () => core?.refresh?.(),
    select: (id, opts) => core?.select?.(id, opts), setCatalog: (items, sel) => core?.setCatalog?.(items, sel),
    save: () => core?.save?.(), cancel: () => core?.cancel?.(), close: () => core?.close?.(), reset: () => core?.reset?.(),
    resolveConflict: (id, strategy) => root.resolvePaperOverlayConflict?.(id, strategy),
    currentConfig: () => core?.currentConfig?.(), submissionOverlay: id => core?.submissionOverlay?.(id),
  });
  root.DocxToolPaperSettingsWebAdapter = adapter;
  if (!root.WebPaperFormatSettings || root.WebPaperFormatSettings === core) root.WebPaperFormatSettings = adapter;
}(typeof globalThis !== "undefined" ? globalThis : (typeof window !== "undefined" ? window : this)));
