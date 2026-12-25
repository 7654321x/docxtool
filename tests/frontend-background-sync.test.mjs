import assert from "node:assert/strict";
import test from "node:test";
import { readFile } from "node:fs/promises";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import vm from "node:vm";

const root = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const formatScript = await readFile(join(root, "src/frontend/site/assets/format.js"), "utf8");

function createElement(id) {
  return {
    id,
    dataset: {},
    style: {},
    classList: { add() {}, remove() {}, toggle() {}, contains() { return false; } },
    addEventListener() {},
    querySelector() { return null; },
    querySelectorAll() { return []; },
    closest() { return null; },
    focus() {},
    click() {},
  };
}

function makeHarness({ failPaperSync = false, failClientConfig = false, failPaperCatalog = false } = {}) {
  const elements = new Map();
  const windowListeners = new Map();
  const documentListeners = new Map();
  const rows = new Map();
  const syncStates = { cursor: "0", paperCursor: "0" };
  const requests = [];
  const warnings = [];
  let intervalCallback = null;
  let syncCalls = 0;
  let releaseRemote;
  let remoteReady = false;
  const remoteGate = new Promise(resolve => { releaseRemote = resolve; });

  const document = {
    visibilityState: "hidden",
    body: { style: {} },
    addEventListener(name, callback) { documentListeners.set(name, callback); },
    getElementById(id) {
      if (!elements.has(id)) elements.set(id, createElement(id));
      return elements.get(id);
    },
    querySelectorAll() { return []; },
  };
  const window = {
    addEventListener(name, callback) { windowListeners.set(name, callback); },
    setInterval(callback, delay) { assert.equal(delay, 5 * 60 * 1000); intervalCallback = callback; return 1; },
  };
  const store = {
    namespace: () => "user:sync",
    async getSyncState() { return { ...syncStates }; },
    async putSyncState(state) { Object.assign(syncStates, state); },
    async listPaperOverlayRows() { return [...rows.values()].map(row => structuredClone(row)); },
    async putPaperOverlay(id, overlay, options = {}) {
      rows.set(id, { templateId: id, overlay: structuredClone(overlay), ...options, syncState: options.syncState || "synced" });
    },
    async listOutbox() { return []; },
  };
  const context = {
    JSON, Map, Set, Date, Math, Promise, Error, structuredClone,
    document, window,
    DocxToolTemplateStore: store,
    DocxToolAccountNamespace: "user:sync",
    DocxToolOfficialSettingsWebAdapter: {
      async loadRemoteTemplates() {
        syncCalls += 1;
        if (!remoteReady) await remoteGate;
        return true;
      },
    },
    console: { warn(...args) { warnings.push(args); }, error() {}, log() {} },
    fetch: async (url) => {
      const path = String(url);
      requests.push(path);
      if (failClientConfig && path.endsWith('/client-config')) return { ok: false, status: 503 };
      if (failPaperCatalog && path.endsWith('/paper/templates')) return { ok: false, status: 502 };
      if (failPaperSync && path.includes('/paper/overlays/sync')) throw new TypeError('private document path and token');
      return {
        ok: true,
        status: 200,
        json: async () => ({
          cursor: String(Number(syncStates.paperCursor) + 1),
          full_sync: false,
          changes: [{
            operation: "upsert",
            template_id: "xizheng",
            overlay: { template_id: "xizheng", global_settings: { margin_top: "3.7cm" } },
            version: 4,
            updated_at: "device-b",
          }],
        }),
      };
    },
    setTimeout,
    clearTimeout,
    requestIdleCallback() { return 1; },
    requestAnimationFrame(callback) { callback(); },
  };
  context.globalThis = context;
  vm.runInNewContext(formatScript.replace("bootstrap();", "bootstrapCritical();"), context);
  context.DocxToolAccountNamespace = "user:sync";
  return {
    context,
    windowListeners,
    documentListeners,
    get intervalCallback() { return intervalCallback; },
    requests,
    rows,
    warnings,
    get syncCalls() { return syncCalls; },
    releaseRemote() { remoteReady = true; releaseRemote(); },
  };
}

test("client configuration and paper catalog failures emit safe browser diagnostics", async () => {
  const harness = makeHarness({ failClientConfig: true, failPaperCatalog: true });
  await harness.context.loadClientConfig();
  await harness.context.refreshPaperTemplateCatalog();

  assert.equal(harness.warnings.length, 2);
  assert.equal(harness.warnings[0][1].event, "web.client_config.load.failed");
  assert.equal(harness.warnings[0][1].http_status, 503);
  assert.equal(harness.warnings[1][1].event, "web.paper.template_catalog.refresh.failed");
  assert.equal(harness.warnings[1][1].http_status, 502);
  assert.doesNotMatch(JSON.stringify(harness.warnings), /private document path|token/);
});

test("paper overlay background sync failure emits a safe browser diagnostic", async () => {
  const harness = makeHarness({ failPaperSync: true });
  harness.windowListeners.get("online")();
  await new Promise(resolve => setTimeout(resolve, 450));

  assert.equal(harness.warnings.length, 1);
  assert.equal(harness.warnings[0][1].event, "web.paper.overlay.sync.failed");
  assert.match(harness.warnings[0][1].error_type, /^[A-Za-z][A-Za-z0-9]{0,39}$/);
  assert.doesNotMatch(JSON.stringify(harness.warnings), /private document path|token/);
});

test("focus and visibility sync are debounced and fresh cursors are not re-fetched", async () => {
  const harness = makeHarness();
  assert.equal(harness.context.DocxToolAccountNamespace, "user:sync");
  assert.equal(harness.context.DocxToolTemplateStore.namespace(), "user:sync");
  assert.equal(harness.intervalCallback !== null, true);
  const focus = harness.windowListeners.get("focus");
  const online = harness.windowListeners.get("online");
  const visible = harness.documentListeners.get("visibilitychange");
  assert.equal(typeof focus, "function");
  assert.equal(typeof online, "function");
  assert.equal(typeof visible, "function");

  focus();
  harness.context.document.visibilityState = "visible";
  visible();
  harness.intervalCallback();
  await new Promise(resolve => setTimeout(resolve, 450));
  assert.equal(harness.syncCalls, 1);
  assert.equal(harness.requests.length, 1);
  assert.ok(harness.rows.get("xizheng"));

  harness.releaseRemote();
  await new Promise(resolve => setTimeout(resolve, 20));
  assert.equal(harness.rows.get("xizheng").overlay.global_settings.margin_top, "3.7cm");
  assert.equal(harness.context.DocxToolTemplateStore.namespace(), "user:sync");
  assert.equal(harness.requests.length, 1);

  focus();
  await new Promise(resolve => setTimeout(resolve, 450));
  assert.equal(harness.syncCalls, 1);
  assert.equal(harness.requests.length, 1);

  online();
  await new Promise(resolve => setTimeout(resolve, 450));
  assert.equal(harness.syncCalls, 2);
  assert.equal(harness.requests.length, 2);
});
