import assert from "node:assert/strict";
import test from "node:test";
import { readFile } from "node:fs/promises";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import vm from "node:vm";

const root = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const html = await readFile(join(root, "src/frontend/site/format.html"), "utf8");
const formatScript = await readFile(join(root, "src/frontend/site/assets/format.js"), "utf8");
const assetVersion = formatScript.match(/const FRONTEND_ASSET_VERSION='([0-9a-f]{16})'/)?.[1];
assert.ok(assetVersion);

test("format page keeps settings resources off the critical static script path", () => {
  const scripts = [...html.matchAll(/<script src="([^"]+)" defer><\/script>/g)].map(match => match[1]);
  const names = scripts.map(src => src.split("?")[0]);
  assert.deepEqual(names, [
    "/assets/site.js",
    "/assets/template-store.js",
    "/assets/format-vue.js",
    "/assets/format.js",
  ]);
  assert.ok(scripts.every(src => src.endsWith(`?v=${assetVersion}`)));
  for (const asset of [
    "official-format-settings-core.js",
    "official-format-settings-web-adapter.js",
    "paper-format-settings-core.js",
    "paper-format-settings-web-adapter.js",
  ]) {
    assert.doesNotMatch(html, new RegExp(`<script src="/assets/${asset.replaceAll(".", "\\.")}`));
  }
  assert.match(formatScript, /OFFICIAL_SETTINGS_SCRIPT_URLS/);
  assert.match(formatScript, /PAPER_SETTINGS_SCRIPT_URLS/);
  assert.match(formatScript, /function loadSettingsScriptChain\(urls\)/);
  assert.match(formatScript, /function warmSettingsResources\(\)/);
  assert.match(formatScript, /requestIdleCallback/);
});

function makeShellContext({ initialize } = {}) {
  const elements = new Map();
  let document;
  const makeElement = id => {
    if (elements.has(id)) return elements.get(id);
    const classes = new Set();
    const element = {
      id,
      dataset: {},
      hidden: false,
      disabled: false,
      textContent: id === "settingsButton" ? "格式设置" : "",
      innerHTML: "",
      style: {},
      classList: {
        add(...names) { names.forEach(name => classes.add(name)); },
        remove(...names) { names.forEach(name => classes.delete(name)); },
        contains(name) { return classes.has(name); },
        toggle(name, force) { const value = force === undefined ? !classes.has(name) : Boolean(force); if (value) classes.add(name); else classes.delete(name); return value; },
      },
      setAttribute(name, value) { this.dataset[name] = String(value); },
      removeAttribute(name) { delete this.dataset[name]; },
      addEventListener() {},
      focus() { document.activeElement = this; },
      querySelector() { return null; },
      querySelectorAll() { return []; },
    };
    elements.set(id, element);
    return element;
  };
  document = {
    activeElement: null,
    body: { style: {} },
    addEventListener() {},
    querySelector() { return null; },
    querySelectorAll() { return []; },
    createElement: tag => makeElement(`created-${tag}`),
    getElementById: id => makeElement(id),
  };
  const modal = makeElement("settingsModal");
  const close = makeElement("settingsClose");
  const first = makeElement("settingsFirstControl");
  modal.querySelector = selector => selector === ".settings-head .close" ? close : selector.startsWith("button:") ? first : null;
  const context = {
    document,
    Promise,
    Error,
    setTimeout,
    clearTimeout,
    requestAnimationFrame(callback) { callback(); },
    console,
    loadOfficialFormatSettingsMarkup: async () => {},
    DocxToolOfficialSettingsWebAdapter: { initialize: initialize || (async () => {}) },
  };
  context.globalThis = context;
  context.window = context;
  return { context, document, elements };
}

test("upload reuses the persistent browser device ID and omits volatile memory identity", () => {
  const { context } = makeShellContext();
  context.DocxToolTemplateStore = { anonymousNamespace: () => "anonymous:device_1234567890" };
  vm.runInNewContext(
    formatScript.replace("bootstrap();", "globalThis.__getWebDeviceIdForTest = getWebDeviceId;"),
    context,
  );
  assert.equal(context.__getWebDeviceIdForTest(), "device_1234567890");
  context.DocxToolTemplateStore.anonymousNamespace = () => "anonymous:memory";
  assert.equal(context.__getWebDeviceIdForTest(), "");
  assert.match(formatScript, /headers\['X-DocxTool-Web-Device-ID'\]=webDeviceId/);
});

test("openSettings paints the shell before delayed editor initialization and exposes retry", async () => {
  let attempts = 0;
  const { context, document, elements } = makeShellContext({
    initialize: async () => {
      attempts += 1;
      if (attempts === 1) throw new Error("EDITOR_INIT_FAILED");
      elements.get("officialSettingsView").innerHTML = "real editor";
    },
  });
  vm.runInNewContext(formatScript.replace("bootstrap();", ""), context);

  const firstOpen = context.openSettings();
  assert.equal(elements.get("settingsModal").classList.contains("open"), true);
  assert.equal(elements.get("settingsLoadingView").hidden, false);
  assert.equal(elements.get("officialSettingsView").hidden, true);
  assert.equal(await firstOpen, false);
  assert.equal(elements.get("settingsErrorView").hidden, false);
  assert.match(elements.get("settingsErrorMessage").textContent, /加载失败/);

  const retry = context.retrySettingsLoad();
  assert.equal(elements.get("settingsLoadingView").hidden, false);
  assert.equal(await retry, true);
  assert.equal(elements.get("settingsLoadingView").hidden, true);
  assert.equal(elements.get("settingsErrorView").hidden, true);
  assert.equal(elements.get("officialSettingsView").hidden, false);
  assert.equal(elements.get("officialSettingsView").innerHTML, "real editor");
  assert.equal(document.activeElement, elements.get("settingsFirstControl"));
});

test("settings readiness reuses an already available editor without duplicate script requests", async () => {
  let createdScripts = 0;
  const { context } = makeShellContext({ initialize: async () => {} });
  context.document.createElement = tag => {
    if (tag === "script") createdScripts += 1;
    return { tag, addEventListener() {}, remove() {} };
  };
  context.document.head = { appendChild() { createdScripts += 1; } };
  vm.runInNewContext(formatScript.replace("bootstrap();", ""), context);
  await context.ensureOfficialSettingsReady();
  assert.equal(createdScripts, 0);
  await context.ensureOfficialSettingsReady();
  assert.equal(createdScripts, 0);
});

test("idle preload fetches only the selected editor resources", async () => {
  const { context } = makeShellContext();
  const urls = [];
  let runIdle;
  context.navigator = { connection: { effectiveType: "4g", saveData: false } };
  context.requestIdleCallback = callback => { runIdle = callback; };
  context.document.createElement = tag => ({ tag, dataset: {}, remove() {} });
  context.document.head = {
    appendChild(node) {
      urls.push(node.href || node.src);
      queueMicrotask(() => node.onload?.());
    },
  };
  vm.runInNewContext(formatScript.replace("bootstrap();", ""), context);
  context.warmSettingsResources();
  assert.equal(urls.length, 0, "idle preloading must not block the initial view");
  runIdle();
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(urls.length, 1);
  assert.match(urls[0], /official-format-settings\.css/);
  assert.ok(urls.every(url => !url.includes("paper-format-settings")));
});

test("metered or 2g connections skip idle editor preloading", () => {
  for (const connection of [
    { saveData: true, effectiveType: "4g" },
    { saveData: false, effectiveType: "slow-2g" },
    { saveData: false, effectiveType: "2g" },
  ]) {
    const { context } = makeShellContext();
    let scheduled = false;
    context.navigator = { connection };
    context.requestIdleCallback = () => { scheduled = true; };
    vm.runInNewContext(formatScript.replace("bootstrap();", ""), context);
    context.warmSettingsResources();
    assert.equal(scheduled, false);
  }
});
