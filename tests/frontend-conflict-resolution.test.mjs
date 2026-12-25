import assert from "node:assert/strict";
import test from "node:test";
import { readFile } from "node:fs/promises";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import vm from "node:vm";

const root = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const officialCore = await readFile(join(root, "src/frontend/site/assets/official-format-settings-core.js"), "utf8");
const officialAdapter = await readFile(join(root, "src/frontend/site/assets/official-format-settings-web-adapter.js"), "utf8");
const formatScript = await readFile(join(root, "src/frontend/site/assets/format.js"), "utf8");

function element(id) {
  const classes = new Set();
  return {
    id,
    dataset: {},
    hidden: false,
    disabled: false,
    value: "",
    textContent: "",
    innerHTML: "",
    style: {},
    classList: {
      add(...names) { names.forEach(name => classes.add(name)); },
      remove(...names) { names.forEach(name => classes.delete(name)); },
      toggle(name, force) {
        const shouldAdd = force === undefined ? !classes.has(name) : Boolean(force);
        if (shouldAdd) classes.add(name); else classes.delete(name);
        return shouldAdd;
      },
      contains(name) { return classes.has(name); },
    },
    addEventListener() {},
    setAttribute() {},
    removeAttribute() {},
    querySelector() { return null; },
    querySelectorAll() { return []; },
    focus() {},
    click() {},
  };
}

function officialContext() {
  const elements = new Map();
  const storeRows = new Map();
  const outbox = new Map();
  const requests = [];
  const statuses = [];
  const failures = { storageUnavailable: false, putTemplate: 0, enqueueOutbox: 0, deleteTemplate: 0 };
  let cursor = "0";
  const document = {
    body: element("body"),
    addEventListener() {},
    getElementById(id) {
      if (!elements.has(id)) elements.set(id, element(id));
      return elements.get(id);
    },
    querySelectorAll() { return []; },
  };
  const deleteDialog = document.getElementById("templateDeleteDialog");
  let onDeleteClose;
  Object.assign(deleteDialog, {
    open: false,
    returnValue: "",
    showModal() { this.open = true; },
    addEventListener(type, listener) {
      assert.equal(type, "close");
      onDeleteClose = listener;
    },
    close(value) {
      assert.equal(this.open, true);
      this.open = false;
      if (value !== undefined) this.returnValue = value;
      onDeleteClose();
    },
  });
  const store = {
    async open() { return failures.storageUnavailable ? null : {}; },
    namespace: () => "user:usr_conflict",
    anonymousNamespace: () => "user:usr_conflict",
    async getTemplate(id) { return structuredClone(storeRows.get(id) || null); },
    async putTemplate(row) {
      if (failures.putTemplate > 0) { failures.putTemplate -= 1; throw new Error("IndexedDB put failed"); }
      storeRows.set(row.id, structuredClone(row)); return structuredClone(row);
    },
    async deleteTemplate(id, options = {}) {
      if (failures.deleteTemplate > 0) { failures.deleteTemplate -= 1; throw new Error("IndexedDB delete failed"); }
      const row = structuredClone(storeRows.get(id));
      if (!row) return null;
      row.deletedAt = "deleted";
      row.syncState = options.syncState || "pending_delete";
      row.baseVersion = Number(options.baseVersion ?? row.version ?? 0);
      storeRows.set(id, row);
      outbox.set(`delete_${id}`, { operationId: `delete_${id}`, entityType: "template", entityId: id, operation: "delete", baseVersion: row.baseVersion });
      return structuredClone(row);
    },
    async removeTemplateLocal(id) { return storeRows.delete(id); },
    async listOutbox() { return [...outbox.values()].map(row => structuredClone(row)); },
    async removeOutbox(id) { outbox.delete(id); },
    async enqueueOutbox(operation) {
      if (failures.enqueueOutbox > 0) { failures.enqueueOutbox -= 1; throw new Error("IndexedDB outbox failed"); }
      const row = { operationId: operation.operationId || `op_${operation.entityId}`, accountNamespace: this.namespace(), createdAt: "1", ...operation };
      outbox.set(row.operationId, structuredClone(row)); return row;
    },
    async markOutboxAttempt() {},
    async getSyncState() { return { cursor }; },
    async putSyncState(state) { cursor = String(state.cursor || cursor); },
    async listTemplates() { return [...storeRows.values()].map(row => structuredClone(row)); },
  };
  const context = {
    JSON, Map, Set, Date, Math, Promise, Error, Blob, TextEncoder, TextDecoder,
    document,
    crypto: { randomUUID: () => "11111111-1111-4111-8111-111111111111" },
    DocxToolTemplateStore: store,
    DocxToolAccountNamespace: "user:usr_conflict",
    fetch: async (url, options = {}) => {
      requests.push({ path: String(url), options });
      if (String(url).includes("/auth/me")) return { ok: true, json: async () => ({ data: { authenticated: true, user: { id: "usr_conflict" }, csrf_token: "csrf", account_namespace: "user:usr_conflict" } }) };
      if (String(url).includes("/presets/sync")) return { ok: true, json: async () => ({ cursor: "2", full_sync: false, changes: [] }) };
      return { ok: true, json: async () => ({ name: "本地副本", config_json: { local: true }, version: 1, updated_at: "server" }) };
    },
  };
  context.globalThis = context;
  context.window = context;
  const modal = document.getElementById("settingsModal");
  modal.classList.add("open");
  document.getElementById("webTemplateOperationError").hidden = true;
  vm.runInNewContext(officialCore, context);
  vm.runInNewContext(officialAdapter, context);
  vm.runInNewContext(formatScript.replace("bootstrap();", ""), context);
  vm.runInNewContext("globalThis.__applyServerTemplate = applyServerTemplate;", context);
  return { context, storeRows, outbox, requests, statuses, failures, modal, deleteDialog };
}

test("Official conflict keeps local changes as an explicit copy and syncs it", async () => {
  const harness = officialContext();
  const local = {
    id: "custom_conflict",
    name: "本地模板",
    type: "custom",
    template_type: "custom",
    config: { account: true },
    version: 1,
    baseVersion: 1,
    syncState: "conflict",
    conflictServer: { id: "custom_conflict", name: "服务器模板", config_json: { server: true }, version: 2, updated_at: "server" },
    conflictCandidate: { id: "custom_conflict", name: "匿名修改", config: { local: true }, version: 1, baseVersion: 0, syncState: "pending_update" },
  };
  harness.storeRows.set(local.id, local);
  const adapter = harness.context.DocxToolOfficialSettingsWebAdapter;

  assert.equal(await adapter.resolveTemplateConflict(local.id, "copy"), true);
  const copy = [...harness.storeRows.values()].find(row => row.id !== local.id && row.syncState === "pending_create");
  assert.ok(copy);
  assert.deepEqual(copy.config, local.conflictCandidate.config);
  assert.equal(harness.storeRows.get(local.id).config.server, true);
  assert.equal(harness.outbox.size, 1);

  await adapter.loadRemoteTemplates();
  assert.equal(harness.outbox.size, 0);
  assert.equal(harness.storeRows.get(copy.id).syncState, "synced");
  assert.equal(harness.storeRows.get(copy.id).version, 1);
  assert.ok(harness.requests.some(request => request.path.endsWith("/presets?scope=personal")));
});

test("Official editor ignores cached and incoming public presets without hiding same-name personal presets", async () => {
  const harness = officialContext();
  const { context, storeRows } = harness;
  const personal = { id: "custom_personal", name: "自定义设置", visibility: "private", syncState: "synced", config: {} };
  const cachedPublic = { id: "legacy_public", name: "自定义设置2", visibility: "public", syncState: "synced", config: {} };
  storeRows.set(personal.id, personal);
  storeRows.set(cachedPublic.id, cachedPublic);
  const adapter = context.DocxToolOfficialSettingsWebAdapter;
  await adapter.loadLocalTemplates();
  for (const selectId of ["templateSelect", "homeTemplateSelect"]) {
    const markup = context.document.getElementById(selectId).innerHTML;
    assert.match(markup, /value="official_document"/);
    assert.match(markup, /value="custom_personal">自定义设置</);
    assert.doesNotMatch(markup, /legacy_public|自定义设置2/);
  }
  context.fetch = async url => {
    assert.match(String(url), /\/presets\/sync\?scope=personal&cursor=/);
    return { ok: true, json: async () => ({ full_sync: true, cursor: "9", changes: [
      { ...personal, version: 1, operation: "upsert" },
      { id: "new_public", name: "自定义设置", visibility: "public", operation: "upsert" },
      { id: "official_document", name: "党政机关公文格式", is_system: true, visibility: "public", operation: "upsert" },
    ] }) };
  };
  assert.equal(await adapter.loadRemoteTemplates(), true);
  assert.equal(storeRows.has("new_public"), false);
  assert.deepEqual(storeRows.get(cachedPublic.id), cachedPublic);
  assert.equal(storeRows.get(personal.id).version, 1);
  assert.doesNotMatch(context.document.getElementById("homeTemplateSelect").innerHTML, /legacy_public|new_public/);
});

test("Official migration conflict keeps the candidate visible in the canonical action region", async () => {
  const harness = officialContext();
  harness.storeRows.set("custom_migrated", {
    id: "custom_migrated",
    name: "账号版本",
    config: { account: true },
    version: 4,
    syncState: "conflict",
    conflictServer: { id: "custom_migrated", name: "账号版本", config: { account: true }, version: 4 },
    conflictCandidate: { id: "custom_migrated", name: "匿名版本", config: { anonymous: true }, version: 2 },
  });
  const adapter = harness.context.DocxToolOfficialSettingsWebAdapter;
  await adapter.loadLocalTemplates();
  await adapter.selectTemplate("custom_migrated");
  const actions = harness.context.document.getElementById("templateConflictActions");
  assert.equal(actions.hidden, false);
  assert.equal(actions.dataset.templateId, "custom_migrated");
});

test("Official matching server sync preserves a migration candidate until explicit resolution", async () => {
  const harness = officialContext();
  harness.storeRows.set("custom_migrated", {
    id: "custom_migrated",
    name: "账号版本",
    config: { account: true },
    version: 4,
    syncState: "conflict",
    conflictServer: { id: "custom_migrated", config: { account: true }, version: 4 },
    conflictCandidate: { id: "custom_migrated", name: "匿名版本", config: { anonymous: true }, version: 2 },
  });
  const namespace = "user:usr_conflict";
  assert.equal(await harness.context.__applyServerTemplate({
    operation: "upsert",
    id: "custom_migrated",
    name: "账号版本",
    config_json: { account: true },
    version: 4,
    updated_at: "server",
  }, namespace), true);
  const conflicted = harness.storeRows.get("custom_migrated");
  assert.equal(conflicted.syncState, "conflict");
  assert.deepEqual(conflicted.conflictCandidate.config, { anonymous: true });
  assert.equal(conflicted.conflictServer.config.account, true);

  const adapter = harness.context.DocxToolOfficialSettingsWebAdapter;
  await adapter.loadLocalTemplates();
  await adapter.selectTemplate("custom_migrated");
  assert.equal(harness.context.document.getElementById("templateConflictActions").hidden, false);
  assert.equal(await adapter.resolveTemplateConflict("custom_migrated", "server"), true);
  const resolved = harness.storeRows.get("custom_migrated");
  assert.equal(resolved.syncState, "synced");
  assert.equal(resolved.conflictCandidate, null);
});

test("Official Web custom templates expose rename and delete lifecycle controls", async () => {
  const harness = officialContext();
  harness.storeRows.set("custom_lifecycle", {
    id: "custom_lifecycle",
    name: "旧名称",
    type: "custom",
    template_type: "custom",
    config: { local: true },
    version: 1,
    syncState: "synced",
  });
  const adapter = harness.context.DocxToolOfficialSettingsWebAdapter;
  await adapter.loadLocalTemplates();
  await adapter.selectTemplate("official_document");
  const deleteButton = harness.context.document.getElementById("wpsProfileDelete");
  assert.equal(deleteButton.hidden, false);
  assert.equal(deleteButton.disabled, true);
  await adapter.selectTemplate("custom_lifecycle");
  assert.equal(deleteButton.hidden, false);
  assert.equal(deleteButton.disabled, false);
  assert.equal(harness.context.document.getElementById("wpsTemplateNameField").hidden, false);
  assert.equal(harness.context.document.getElementById("settingPresetName").readOnly, false);
  harness.context.document.getElementById("settingPresetName").value = "新名称";
  harness.context.document.getElementById("marginTop").value = "5.1cm";
  await adapter.saveSettings();
  assert.equal(harness.storeRows.get("custom_lifecycle").name, "新名称");
  assert.equal(harness.storeRows.get("custom_lifecycle").config.page.margin_top_cm, 5.1);
  const beforeDelete = structuredClone(harness.storeRows.get("custom_lifecycle"));
  const cancelledDelete = adapter.deleteCurrentTemplate();
  assert.equal(harness.context.document.getElementById("templateDeleteName").textContent, "新名称");
  assert.deepEqual(harness.storeRows.get("custom_lifecycle"), beforeDelete);
  harness.deleteDialog.close("cancel");
  assert.equal(await cancelledDelete, false);
  assert.deepEqual(harness.storeRows.get("custom_lifecycle"), beforeDelete);
  assert.equal(harness.outbox.has("delete_custom_lifecycle"), false);

  const confirmedDelete = adapter.deleteCurrentTemplate();
  harness.deleteDialog.close("delete");
  assert.equal(await confirmedDelete, true);
  assert.equal(harness.context.document.getElementById("templateSelect").value, "official_document");
  assert.equal(deleteButton.hidden, false);
  assert.equal(deleteButton.disabled, true);
  assert.equal(harness.context.document.getElementById("wpsTemplateNameField").hidden, true);
  assert.equal(harness.outbox.get("delete_custom_lifecycle").operation, "delete");
  assert.equal(harness.storeRows.get("custom_lifecycle").syncState, "pending_delete");
  await adapter.selectTemplate("official_document");
  assert.equal(harness.context.document.getElementById("wpsTemplateNameField").hidden, true);
  assert.equal(harness.context.document.getElementById("settingPresetName").readOnly, true);
  assert.equal(deleteButton.hidden, false);
  assert.equal(deleteButton.disabled, true);
  await adapter.deleteCurrentTemplate();
  assert.equal([...harness.outbox.values()].some((row) => row.entityId === "official_document"), false);
});

test("Official Web template add keeps the current selection on local write failure and retries", async () => {
  const harness = officialContext();
  const adapter = harness.context.DocxToolOfficialSettingsWebAdapter;
  await adapter.loadLocalTemplates();
  harness.context.DocxToolOfficialSettingsCore.init();
  const error = harness.context.document.getElementById("webTemplateOperationError");
  const templateSelect = harness.context.document.getElementById("templateSelect");
  const originalSelection = templateSelect.value;
  harness.context.document.getElementById("marginTop").value = "5.1cm";
  harness.failures.putTemplate = 1;

  assert.equal(await adapter.createTemplateFromCurrent(), false);
  assert.equal(error.hidden, false);
  assert.match(error.textContent, /当前设置仍保留.*重试/);
  assert.equal(templateSelect.value, originalSelection);
  assert.equal(harness.storeRows.size, 0);
  assert.equal(harness.failures.putTemplate, 0);
  assert.equal(harness.modal.classList.contains("open"), true);
  assert.equal(harness.context.document.getElementById("marginTop").value, "5.1cm");

  const created = await adapter.createTemplateFromCurrent();
  assert.ok(created.id);
  assert.equal(error.hidden, true);
  assert.equal(templateSelect.value, created.id);
  assert.equal(harness.modal.classList.contains("open"), true);
});

test("Official Web template add reports outbox failure while keeping the local template retryable", async () => {
  const harness = officialContext();
  const adapter = harness.context.DocxToolOfficialSettingsWebAdapter;
  await adapter.loadLocalTemplates();
  harness.context.DocxToolOfficialSettingsCore.init();
  const error = harness.context.document.getElementById("webTemplateOperationError");
  harness.failures.enqueueOutbox = 1;

  assert.equal(await adapter.createTemplateFromCurrent(), false);
  const selectedId = harness.context.document.getElementById("templateSelect").value;
  assert.notEqual(selectedId, "official_document");
  assert.equal(harness.storeRows.has(selectedId), true);
  assert.equal(harness.failures.enqueueOutbox, 0);
  assert.match(error.textContent, /已保存在本机.*保存设置.*重试/);
  assert.match(harness.context.document.getElementById("templateSelect").innerHTML, /自定义设置/);
  assert.equal(harness.modal.classList.contains("open"), true);

  assert.equal(await adapter.saveSettings(), true);
  assert.equal(error.hidden, true);
  assert.equal(harness.storeRows.get(selectedId).name, "自定义设置");
  assert.equal(harness.modal.classList.contains("open"), false);
});

async function selectWebCustomTemplate(harness, id = "custom_retry") {
  harness.storeRows.set(id, {
    id,
    name: "旧名称",
    type: "custom",
    template_type: "custom",
    config: { local: true },
    version: 1,
    syncState: "synced",
  });
  const adapter = harness.context.DocxToolOfficialSettingsWebAdapter;
  await adapter.loadLocalTemplates();
  await adapter.selectTemplate(id);
  return adapter;
}

test("Official Web rejects a fixed line spacing ending in 2 before writing a template", async () => {
  const harness = officialContext();
  const adapter = await selectWebCustomTemplate(harness);
  const operationError = harness.context.document.getElementById("webTemplateOperationError");
  const spacing = element("style_title_lineSpacingPt");
  spacing.dataset = { styleIndex: "0", styleField: "lineSpacingPt" };
  spacing.value = "25.52";
  harness.context.updateStyleState({ currentTarget: spacing });

  assert.equal(await adapter.saveSettings(), false);
  assert.match(operationError.textContent, /主标题.*小数第二位只能是 0 或 5/);
  assert.equal(operationError.hidden, false);
  assert.equal(harness.modal.classList.contains("open"), true);
  assert.equal(harness.storeRows.get("custom_retry").config.local, true);
  assert.equal(harness.outbox.size, 0);
  assert.equal(await adapter.createTemplateFromCurrent(), false);
  assert.match(operationError.textContent, /主标题.*小数第二位只能是 0 或 5/);
  assert.deepEqual([...harness.storeRows.keys()], ["custom_retry"]);

  spacing.value = "25.55";
  harness.context.updateStyleState({ currentTarget: spacing });
  assert.equal(await adapter.saveSettings(), true);
  assert.equal(operationError.hidden, true);
  assert.equal(harness.storeRows.get("custom_retry").config.styles[0].line_spacing_pt, 25.55);
});

test("Official Web save keeps name and settings draft after local write failure", async () => {
  const harness = officialContext();
  const adapter = await selectWebCustomTemplate(harness);
  const error = harness.context.document.getElementById("webTemplateOperationError");
  const nameInput = harness.context.document.getElementById("settingPresetName");
  const marginInput = harness.context.document.getElementById("marginTop");
  nameInput.value = "新名称";
  marginInput.value = "5.1cm";
  harness.failures.putTemplate = 1;

  assert.equal(await adapter.saveSettings(), false);
  assert.equal(error.hidden, false);
  assert.match(error.textContent, /草稿仍保留.*重试/);
  assert.doesNotMatch(error.textContent, /存储空间/);
  assert.equal(nameInput.value, "新名称");
  assert.equal(marginInput.value, "5.1cm");
  assert.equal(harness.context.document.getElementById("templateSelect").value, "custom_retry");
  assert.equal(harness.storeRows.get("custom_retry").name, "旧名称");
  assert.equal(harness.modal.classList.contains("open"), true);

  assert.equal(await adapter.saveSettings(), true);
  assert.equal(harness.storeRows.get("custom_retry").name, "新名称");
  assert.equal(harness.storeRows.get("custom_retry").config.page.margin_top_cm, 5.1);
  assert.equal(harness.modal.classList.contains("open"), false);
});

test("Official Web background sync preserves a name being edited until save", async () => {
  const harness = officialContext();
  const adapter = await selectWebCustomTemplate(harness);
  const name = harness.context.document.getElementById("settingPresetName");
  name.value = "同步期间拟定的新名称";

  assert.equal(await adapter.loadRemoteTemplates(), true);
  assert.equal(name.value, "同步期间拟定的新名称");
  assert.equal(harness.storeRows.get("custom_retry").name, "旧名称");

  assert.equal(await adapter.saveSettings(), true);
  assert.equal(harness.storeRows.get("custom_retry").name, "同步期间拟定的新名称");
});

test("Official Web save reflects locally saved draft and retries after outbox failure", async () => {
  const harness = officialContext();
  const adapter = await selectWebCustomTemplate(harness);
  const error = harness.context.document.getElementById("webTemplateOperationError");
  harness.context.document.getElementById("settingPresetName").value = "新名称";
  harness.context.document.getElementById("marginTop").value = "5.1cm";
  harness.failures.enqueueOutbox = 1;

  assert.equal(await adapter.saveSettings(), false);
  assert.equal(error.hidden, false);
  assert.match(error.textContent, /已保存在本机.*再次点击.*重试/);
  assert.equal(harness.storeRows.get("custom_retry").name, "新名称");
  assert.match(harness.context.document.getElementById("templateSelect").innerHTML, /新名称/);
  assert.equal(harness.context.document.getElementById("templateSelect").value, "custom_retry");
  assert.equal(harness.context.document.getElementById("settingPresetName").value, "新名称");
  assert.equal(harness.modal.classList.contains("open"), true);

  assert.equal(await adapter.saveSettings(), true);
  assert.equal(error.hidden, true);
  assert.equal(harness.modal.classList.contains("open"), false);
});

test("Official Web delete reports storage failures in the open dialog and can retry", async () => {
  const harness = officialContext();
  const adapter = await selectWebCustomTemplate(harness);
  const error = harness.context.document.getElementById("webTemplateOperationError");
  harness.failures.deleteTemplate = 1;

  const failedDelete = adapter.deleteCurrentTemplate();
  harness.deleteDialog.close("delete");
  assert.equal(await failedDelete, false);
  assert.equal(error.hidden, false);
  assert.match(error.textContent, /删除未完成.*重试/);
  assert.equal(harness.context.document.getElementById("templateSelect").value, "custom_retry");
  assert.equal(harness.storeRows.get("custom_retry").deletedAt, undefined);
  assert.equal(harness.modal.classList.contains("open"), true);

  const dismissedDelete = adapter.deleteCurrentTemplate();
  harness.deleteDialog.close();
  assert.equal(await dismissedDelete, false);
  assert.equal(harness.storeRows.get("custom_retry").deletedAt, undefined);

  const retriedDelete = adapter.deleteCurrentTemplate();
  harness.deleteDialog.close("delete");
  assert.equal(await retriedDelete, true);
  assert.equal(error.hidden, true);
  assert.equal(harness.context.document.getElementById("templateSelect").value, "official_document");
});

test("Official Web system default saves a namespace-local override without a server outbox mutation", async () => {
  const harness = officialContext();
  const adapter = harness.context.DocxToolOfficialSettingsWebAdapter;
  await adapter.initialize();
  harness.context.document.getElementById("marginTop").value = "5.1cm";

  assert.equal(await adapter.saveSettings(), true);
  const saved = harness.storeRows.get("official_document");
  assert.ok(saved);
  assert.equal(saved.systemOverride, true);
  assert.equal(saved.config.page.margin_top_cm, 5.1);
  assert.equal(saved.syncState, "local_system_override");
  assert.equal([...harness.outbox.values()].some((row) => row.entityId === "official_document"), false);
});

test("Official Web system save preserves the draft when persistent storage is unavailable", async () => {
  const harness = officialContext();
  const adapter = harness.context.DocxToolOfficialSettingsWebAdapter;
  await adapter.initialize();
  const margin = harness.context.document.getElementById("marginTop");
  const error = harness.context.document.getElementById("webTemplateOperationError");
  margin.value = "5.1cm";
  harness.failures.storageUnavailable = true;

  assert.equal(await adapter.saveSettings(), false);
  assert.equal(error.hidden, false);
  assert.match(error.textContent, /本地存储不可用/);
  assert.equal(harness.modal.classList.contains("open"), true);
  assert.equal(margin.value, "5.1cm");
  assert.equal(harness.storeRows.has("official_document"), false);

  harness.failures.storageUnavailable = false;
  assert.equal(await adapter.saveSettings(), true);
  assert.equal(harness.storeRows.get("official_document").config.page.margin_top_cm, 5.1);
  assert.equal(harness.modal.classList.contains("open"), false);
});

test("Official Web custom reset restores default content without changing template ownership or persisting", async () => {
  const harness = officialContext();
  harness.storeRows.set("custom_reset", {
    id: "custom_reset",
    name: "我的模板",
    type: "custom",
    template_type: "custom",
    config: {
      styles: [],
      page: { margin_top_cm: 5.1 },
      numbering: { enabled: false, mode: "off" },
      future_contract: { keep_until_saved: true },
    },
    version: 1,
    syncState: "synced",
  });
  const adapter = harness.context.DocxToolOfficialSettingsWebAdapter;
  await adapter.initialize();
  await adapter.selectTemplate("custom_reset");
  const before = structuredClone(harness.storeRows.get("custom_reset"));

  assert.equal(await adapter.resetCurrentTemplate(), true);
  assert.equal(harness.context.document.getElementById("templateSelect").value, "custom_reset");
  assert.equal(harness.context.document.getElementById("settingPresetName").value, "我的模板");
  assert.equal(harness.context.document.getElementById("settingPresetName").readOnly, false);
  assert.equal(harness.context.document.getElementById("marginTop").value, "3.7cm");
  assert.deepEqual(harness.storeRows.get("custom_reset"), before);
});

test("Official Web system reset removes the local override and restores canonical defaults without an outbox", async () => {
  const harness = officialContext();
  harness.storeRows.set("official_document", {
    id: "official_document",
    name: "党政机关公文格式",
    type: "system",
    template_type: "system",
    is_system: true,
    is_default: true,
    systemOverride: true,
    config: {
      styles: [],
      page: { margin_top_cm: 5.1 },
      numbering: { enabled: false, mode: "off" },
    },
    syncState: "local_system_override",
  });
  const adapter = harness.context.DocxToolOfficialSettingsWebAdapter;
  await adapter.initialize();
  assert.equal(harness.context.document.getElementById("marginTop").value, "5.1cm");

  assert.equal(await adapter.resetCurrentTemplate(), true);
  const restored = harness.storeRows.get("official_document");
  assert.ok(restored);
  assert.equal(restored.systemOverride, false);
  assert.equal(restored.config.page.margin_top_cm, 3.7);
  assert.equal(harness.context.document.getElementById("templateSelect").value, "official_document");
  assert.equal([...harness.outbox.values()].some((row) => row.entityId === "official_document"), false);
});

test("Official Web reopen discards an unsaved custom draft and reloads the persisted template", async () => {
  const harness = officialContext();
  harness.storeRows.set("custom_reopen", {
    id: "custom_reopen",
    name: "已保存模板",
    type: "custom",
    template_type: "custom",
    config: { styles: [], page: { margin_top_cm: 4.2 } },
    version: 1,
    syncState: "synced",
  });
  const adapter = harness.context.DocxToolOfficialSettingsWebAdapter;
  await adapter.initialize();
  await adapter.selectTemplate("custom_reopen");
  harness.context.document.getElementById("marginTop").value = "5.1cm";
  harness.context.document.getElementById("settingPresetName").value = "未保存名称";

  assert.equal(adapter.open(), true);
  assert.equal(harness.context.document.getElementById("marginTop").value, "4.2cm");
  assert.equal(harness.context.document.getElementById("settingPresetName").value, "已保存模板");
  assert.equal(harness.storeRows.get("custom_reopen").name, "已保存模板");
});

test("Official Web server sync does not overwrite a namespace-local system override", async () => {
  const harness = officialContext();
  harness.storeRows.set("official_document", {
    id: "official_document",
    name: "党政机关公文格式",
    type: "system",
    template_type: "system",
    is_system: true,
    is_default: true,
    systemOverride: true,
    config: { page: { margin_top_cm: 5.1 } },
    syncState: "local_system_override",
  });

  assert.equal(await harness.context.__applyServerTemplate({
    operation: "upsert",
    id: "official_document",
    name: "党政机关公文格式",
    is_system: true,
    is_default: true,
    config_json: { page: { margin_top_cm: 4.2 } },
    version: 7,
    updated_at: "server",
  }, "user:usr_conflict"), true);
  assert.equal(harness.storeRows.get("official_document").config.page.margin_top_cm, 5.1);
  assert.equal(harness.storeRows.get("official_document").systemOverride, true);
});

function paperContext({ forceConflict = false, syncChange = null } = {}) {
  const rows = new Map();
  const outbox = new Map();
  const requests = [];
  const elements = new Map();
  const actionButtons = new Map();
  let conflictConsumed = false;
  let paperCursor = "0";
  const paperActions = element("paperConflictActions");
  paperActions.hidden = true;
  for (const action of ["restore-paper-server", "rebase-paper-local"]) {
    const button = element(`paper-${action}`);
    button.listeners = new Map();
    button.addEventListener = (name, callback) => button.listeners.set(name, callback);
    button.click = () => button.listeners.get("click")?.();
    actionButtons.set(action, button);
  }
  paperActions.querySelector = selector => {
    const match = String(selector).match(/data-action="([^"]+)"/);
    return match ? actionButtons.get(match[1]) || null : null;
  };
  elements.set(paperActions.id, paperActions);
  const document = {
    addEventListener() {},
    querySelectorAll() { return []; },
    getElementById(id) {
      if (!elements.has(id)) elements.set(id, element(id));
      return elements.get(id);
    },
    createElement: id => element(id),
  };
  const store = {
    namespace: () => "user:usr_paper_conflict",
    anonymousNamespace: () => "anonymous:paper-conflict",
    async listPaperOverlayRows() { return [...rows.values()].map(row => structuredClone(row)); },
    async putPaperOverlay(id, overlay, options = {}) {
      const current = rows.get(id) || {};
      const next = { ...current, templateId: id, overlay: structuredClone(overlay), ...options };
      rows.set(id, structuredClone(next));
      if (options.enqueue !== false) outbox.set("op_paper", { operationId: "op_paper", entityType: "paper_overlay", entityId: id, operation: options.deletedAt ? "delete" : "update", baseVersion: options.baseVersion || 0 });
      return structuredClone(next);
    },
    async listOutbox() { return [...outbox.values()].map(row => structuredClone(row)); },
    async removeOutbox(id) { outbox.delete(id); },
    async markOutboxAttempt() {},
    async getSyncState() { return { paperCursor }; },
    async putSyncState(state) { paperCursor = String(state.paperCursor || paperCursor); },
  };
  const context = {
    JSON, Map, Set, Date, Math, Promise, Error,
    document,
    DocxToolTemplateStore: store,
    DocxToolAccountNamespace: "user:usr_paper_conflict",
    WebPaperFormatSettings: { async configure() {} },
    fetch: async (url, options) => {
      requests.push({ url, options });
      if (String(url).includes("/paper/overlays/sync")) return {
        ok: true,
        json: async () => ({ cursor: "2", full_sync: false, changes: syncChange ? [syncChange] : [] }),
      };
      if (forceConflict && !conflictConsumed && options?.method === "PUT") {
        conflictConsumed = true;
        return {
          ok: false,
          status: 409,
          statusText: "Conflict",
          json: async () => ({ error: { code: "PAPER_OVERLAY_VERSION_CONFLICT", current: { template_id: "xizheng", overlay: { template_id: "xizheng", global_settings: { margin_top: "3.7cm" } }, version: 2, updated_at: "server" } } }),
        };
      }
      const body = options?.body ? JSON.parse(options.body) : {};
      const version = Number(body.base_version || 0) + 1;
      return { ok: true, json: async () => ({ version, updated_at: "synced" }) };
    },
    console,
    requestAnimationFrame(callback) { callback(); },
  };
  context.globalThis = context;
  context.window = context;
  vm.runInNewContext(formatScript.replace("bootstrap();", ""), context);
  context.DocxToolAccountNamespace = "user:usr_paper_conflict";
  vm.runInNewContext("globalThis.__flushPaperOverlayOutbox = flushPaperOverlayOutbox; globalThis.__configurePaperFormatSettings = configurePaperFormatSettings; globalThis.__syncPaperOverlays = syncPaperOverlays;", context);
  return { context, rows, outbox, requests, paperActions, actionButtons };
}

test("Paper conflict explicitly rebases local overlay and reaches synced", async () => {
  const harness = paperContext();
  harness.rows.set("xizheng", {
    templateId: "xizheng",
    overlay: { template_id: "xizheng", global_settings: { margin_top: "3.8cm" } },
    version: 1,
    baseVersion: 0,
    updatedAt: "local",
    syncState: "conflict",
    conflictServer: { template_id: "xizheng", overlay: { template_id: "xizheng", global_settings: { margin_top: "3.7cm" } }, version: 2, updated_at: "server" },
  });
  harness.outbox.set("stale-op", { operationId: "stale-op", entityType: "paper_overlay", entityId: "xizheng", operation: "update", baseVersion: 1 });

  assert.equal(await harness.context.resolvePaperOverlayConflict("xizheng", "rebase"), true);
  assert.equal(harness.outbox.size, 0);
  assert.equal(harness.rows.get("xizheng").syncState, "synced");
  assert.equal(harness.rows.get("xizheng").version, 3);
  const mutation = harness.requests.find(request => request.options?.method === "PUT");
  assert.ok(mutation);
  const body = JSON.parse(mutation.options.body);
  assert.equal(body.base_version, 2);
  assert.equal(body.overlay.global_settings.margin_top, "3.8cm");
});

test("Paper server 409 renders actions and a clicked rebase returns to synced", async () => {
  const harness = paperContext({ forceConflict: true });
  harness.rows.set("xizheng", {
    templateId: "xizheng",
    overlay: { template_id: "xizheng", global_settings: { margin_top: "3.8cm" } },
    version: 1,
    baseVersion: 1,
    updatedAt: "local",
    syncState: "pending_update",
  });
  harness.outbox.set("op_paper", { operationId: "op_paper", entityType: "paper_overlay", entityId: "xizheng", operation: "update", baseVersion: 1 });
  await harness.context.__configurePaperFormatSettings();
  await harness.context.__flushPaperOverlayOutbox("user:usr_paper_conflict");
  await new Promise(resolve => setTimeout(resolve, 0));
  assert.equal(harness.paperActions.hidden, false);
  assert.equal(harness.paperActions.dataset.templateId, "xizheng");
  await harness.actionButtons.get("rebase-paper-local").click();
  await new Promise(resolve => setTimeout(resolve, 10));
  assert.equal(harness.outbox.size, 0);
  assert.equal(harness.rows.get("xizheng").syncState, "synced");
  assert.equal(harness.rows.get("xizheng").version, 3);
  assert.ok(harness.requests.some(request => request.options?.method === "PUT"));
});

test("Paper matching server sync preserves a migration candidate until explicit resolution", async () => {
  const harness = paperContext({
    syncChange: {
      operation: "upsert",
      template_id: "xizheng",
      overlay: { template_id: "xizheng", global_settings: { margin_top: "3.8cm" } },
      version: 3,
      updated_at: "server",
    },
  });
  harness.rows.set("xizheng", {
    templateId: "xizheng",
    overlay: { template_id: "xizheng", global_settings: { margin_top: "3.8cm" } },
    version: 3,
    baseVersion: 2,
    updatedAt: "account",
    syncState: "conflict",
    conflictServer: { template_id: "xizheng", overlay: { template_id: "xizheng", global_settings: { margin_top: "3.8cm" } }, version: 3, updated_at: "account" },
    conflictCandidate: { templateId: "xizheng", overlay: { template_id: "xizheng", global_settings: { margin_top: "3.9cm" } }, version: 2, updatedAt: "anonymous" },
  });
  await harness.context.__configurePaperFormatSettings();
  assert.equal(await harness.context.__syncPaperOverlays(), true);
  await new Promise(resolve => setTimeout(resolve, 0));
  const conflicted = harness.rows.get("xizheng");
  assert.equal(conflicted.syncState, "conflict");
  assert.equal(conflicted.conflictCandidate.overlay.global_settings.margin_top, "3.9cm");
  assert.equal(conflicted.conflictServer.overlay.global_settings.margin_top, "3.8cm");
  assert.equal(harness.paperActions.hidden, false);

  await harness.actionButtons.get("restore-paper-server").click();
  await new Promise(resolve => setTimeout(resolve, 10));
  const resolved = harness.rows.get("xizheng");
  assert.equal(resolved.syncState, "synced");
  assert.equal(resolved.conflictCandidate, null);
  assert.equal(harness.paperActions.hidden, true);
});

test("Paper delete stores the tombstone version and recreate uses it once", async () => {
  const harness = paperContext();
  harness.rows.set("xizheng", {
    templateId: "xizheng",
    overlay: { template_id: "xizheng", global_settings: { margin_top: "3.8cm" } },
    version: 2,
    baseVersion: 2,
    updatedAt: "local",
    syncState: "pending_delete",
    deletedAt: "local-delete",
  });
  harness.outbox.set("delete-op", { operationId: "delete-op", entityType: "paper_overlay", entityId: "xizheng", operation: "delete", baseVersion: 2 });
  await harness.context.__flushPaperOverlayOutbox("user:usr_paper_conflict");
  const tombstone = harness.rows.get("xizheng");
  assert.equal(tombstone.version, 3);
  assert.equal(tombstone.updatedAt, "synced");
  assert.equal(tombstone.baseVersion, 3);
  assert.equal(tombstone.deletedAt, "synced");

  await harness.context.DocxToolTemplateStore.putPaperOverlay(
    "xizheng",
    { template_id: "xizheng", global_settings: { margin_top: "3.9cm" } },
    { syncState: "pending_update", version: tombstone.version, baseVersion: tombstone.version, updatedAt: tombstone.updatedAt, deletedAt: "" },
  );
  await harness.context.__flushPaperOverlayOutbox("user:usr_paper_conflict");
  const recreate = harness.rows.get("xizheng");
  assert.equal(harness.outbox.size, 0);
  assert.equal(recreate.syncState, "synced");
  assert.equal(recreate.version, 4);
  const recreateRequest = harness.requests.find(request => request.options?.method === "PUT");
  assert.ok(recreateRequest);
  assert.equal(JSON.parse(recreateRequest.options.body).base_version, 3);
});
