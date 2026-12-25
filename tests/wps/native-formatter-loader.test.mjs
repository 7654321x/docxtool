import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";
import vm from "node:vm";

const source = (name) => readFile(new URL("../../src/apps/wps/host_runtime/" + name, import.meta.url), "utf8");
const loader = await source("native_formatter_loader.js");
const nativeFormatter = await source("native_formatter.js");
const initialVersion = JSON.parse(await source("native_formatter_version.json")).version;
const changedVersion = String(Number(initialVersion) + 1);
const changedWriter = nativeFormatter.replace('version: "' + initialVersion + '"', 'version: "' + changedVersion + '"');

function harness(supportsAbort = true) {
  let version = initialVersion;
  let log = [];
  let releaseScript = nativeFormatter;
  const window = {};
  let timer;
  const ctx = vm.createContext({
    window, AbortController: supportsAbort ? AbortController : undefined,
    setTimeout(callback) { timer = callback; return 1; },
    clearTimeout() { timer = undefined; },
    async fetch(path, options) {
      log.push(path);
      assert.equal(options.cache, "no-store");
      assert.equal(options.credentials, "same-origin");
      assert.equal(options.redirect, "error");
      return { ok: version !== null, async json() { return { version }; } };
    },
    document: {
      createElement() { return { remove() {} }; },
      head: { appendChild(script) {
        log.push(script.src);
        if (releaseScript === null) { timer(); return; }
        if (releaseScript === false) { script.onerror(); return; }
        window.document = { currentScript: script };
        vm.runInContext(releaseScript, ctx);
        window.document = undefined;
        script.onload();
      } },
    },
  });
  vm.runInContext(nativeFormatter, ctx);
  const initial = window.DocxToolNativeFormatter;
  vm.runInContext(loader, ctx);
  return {
    initial, window, log, check: window.DocxToolResolveNativeFormatter,
    release(nextVersion, nextScript) { version = nextVersion; releaseScript = nextScript; },
  };
}

test("bootstrap and update pointer agree", async () => {
  const pointer = JSON.parse(await source("native_formatter_version.json"));
  assert.equal(harness().initial.version, pointer.version);
});

test("one running session loads the advertised formatter only on the next command", async () => {
  const h = harness();
  const old = await h.check();
  assert.equal(old.formatter, h.initial);
  assert.equal(old.status, "unchanged");
  h.release(changedVersion, changedWriter);
  const pending = h.check();
  assert.equal(h.check(), pending);
  const next = await pending;
  assert.equal(next.status, "updated");
  assert.equal(next.formatter.version, changedVersion);
  assert.equal(old.formatter.version, initialVersion);
  assert.equal(h.window.DocxToolNativeFormatter, h.initial);
  assert.equal((await h.check()).formatter, next.formatter);
  assert.equal(h.log.filter((url) => url.endsWith("formatter_version=" + changedVersion)).length, 1);
});

test("mismatched, incompatible, missing or stalled releases retain the last verified writer", async () => {
  const h = harness();
  for (const [version, script, expected] of [
    [changedVersion, nativeFormatter, "WPS_NATIVE_REFRESH_VERSION_MISMATCH"],
    [changedVersion, changedWriter.replace("apiVersion: 1", "apiVersion: 2"), "WPS_NATIVE_REFRESH_VERSION_MISMATCH"],
    ...["supportsAsyncBatches", "supportsStagedBatches", "supportsParagraphYield", "supportsDocumentBatch"].map(capability =>
      [changedVersion, changedWriter.replace(capability + ": true", capability + ": false"), "WPS_NATIVE_REFRESH_VERSION_MISMATCH"]),
    [changedVersion, false, "WPS_NATIVE_REFRESH_UPDATE_LOAD_FAILED"],
    [changedVersion, null, "WPS_NATIVE_REFRESH_UPDATE_TIMEOUT"],
    [null, nativeFormatter, "WPS_NATIVE_REFRESH_VERSION_UNAVAILABLE"],
    ["//example.com", nativeFormatter, "WPS_NATIVE_REFRESH_VERSION_INVALID"],
  ]) {
    h.release(version, script);
    const result = await h.check();
    assert.equal(result.status, "retained");
    assert.equal(result.formatter, h.initial);
    assert.equal(result.errorCode, expected);
  }
  assert.ok(h.log.every((path) => path.startsWith("./host_runtime/")));
});

test("older web engine still uses the loaded writer if it cannot check safely", async () => {
  const h = harness(false);
  const fallback = await h.check();
  assert.equal(fallback.formatter, h.initial);
  assert.equal(fallback.status, "retained");
  assert.equal(fallback.errorCode, "WPS_NATIVE_REFRESH_UPDATE_UNSUPPORTED");
  assert.equal(h.log.length, 0);
});
