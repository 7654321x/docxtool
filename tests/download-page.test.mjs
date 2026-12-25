import assert from "node:assert/strict";
import test from "node:test";
import { readFile } from "node:fs/promises";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import vm from "node:vm";

const root = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const html = await readFile(join(root, "src/frontend/site/download.html"), "utf8");

test("Windows and domestic Linux download buttons copy the same extraction password", async () => {
  const copied = [];
  const timers = [];
  let onReady;
  function makeButton() {
    return {
      textContent: "立即下载",
      listeners: {},
      addEventListener(type, callback) { this.listeners[type] = callback; },
    };
  }
  const windows = makeButton();
  const domestic = makeButton();
  const elements = {
    downloadBtn: windows,
    linuxDownloadBtn: domestic,
    dlVersion: { textContent: "" },
    dlDate: { textContent: "" },
    dlLinuxVersion: { textContent: "" },
    dlLinuxDate: { textContent: "" },
    latestChangelog: { innerHTML: "" },
  };
  const context = {
    document: {
      readyState: "loading",
      addEventListener(type, fn) { if (type === "DOMContentLoaded") onReady = fn; },
      getElementById(id) { return elements[id] || null; },
    },
    window: {
      DocxToolSite: {
        escapeHtml(value) { return String(value); },
        async loadReleaseData() {
          return {
            currentVersion: { version: "7.0.0", date: "2026-10-27" },
            versions: [{ version: "7.0.0", title: "下载", date: "2026-10-27", content: ["优化下载"] }],
          };
        },
      },
    },
    navigator: { clipboard: { async writeText(value) { copied.push(value); } } },
    setTimeout(fn, delay) { timers.push({ fn, delay }); return timers.length; },
    clearTimeout() {},
  };
  const script = html.match(/<script>\s*([\s\S]*?)\s*<\/script>/);
  assert.ok(script, "download page must keep the inline binder");
  vm.runInNewContext(script[1], context, { filename: "download.html" });
  onReady();

  for (const button of [windows, domestic]) {
    assert.equal(typeof button.listeners.click, "function");
    button.listeners.click();
    await Promise.resolve();
    assert.equal(button.textContent, "下载密码 1234 已复制");
  }
  assert.deepEqual(copied, ["1234", "1234"]);
  // loadDownloadInfo() runs asynchronously after DOMContentLoaded.
  await new Promise((resolve) => setImmediate(resolve));
  assert.equal(elements.dlVersion.textContent, "v7.0.0");
  assert.equal(elements.dlLinuxVersion.textContent, "v7.0.0");
  assert.equal(elements.dlDate.textContent, "2026-10-27");
  assert.equal(elements.dlLinuxDate.textContent, "2026-10-27");

  for (const timer of timers.filter((item) => item.delay === 3000)) timer.fn();
  assert.equal(windows.textContent, "立即下载");
  assert.equal(domestic.textContent, "立即下载");

  // If release data fails, neither card should show an outdated version.
  context.window.DocxToolSite.loadReleaseData = async () => null;
  onReady();
  await new Promise((resolve) => setImmediate(resolve));
  assert.equal(elements.dlVersion.textContent, "版本信息加载失败");
  assert.equal(elements.dlLinuxVersion.textContent, "版本信息加载失败");
  assert.equal(elements.dlDate.textContent, "—");
  assert.equal(elements.dlLinuxDate.textContent, "—");
});
