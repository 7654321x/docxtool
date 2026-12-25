import assert from "node:assert/strict";
import test from "node:test";
import { readFile } from "node:fs/promises";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import vm from "node:vm";

const root = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const source = await readFile(join(root, "src", "frontend", "site", "assets", "template-store.js"), "utf8");

function createStoreContext(legacyTemplates = null, legacyOverlays = null) {
  const values = new Map();
  if (legacyTemplates !== null) values.set("docxtool_custom_templates_v2", JSON.stringify(legacyTemplates));
  if (legacyOverlays !== null) values.set("docxtool_web_paper_overlays_v1", JSON.stringify(legacyOverlays));
  const context = {
    JSON, Map, Set, Date, Error, Math, Promise,
    localStorage: { getItem(key) { return values.get(key) ?? null; }, setItem(key, value) { values.set(key, String(value)); } },
  };
  context.globalThis = context;
  vm.runInNewContext(source, context);
  return context;
}

test("template store isolates account namespaces and coalesces outbox operations", async () => {
  const context = createStoreContext();
  const store = context.DocxToolTemplateStore;
  await store.setNamespace("anonymous:device_a");
  await store.putTemplate({ id: "custom_a", name: "本地模板", config: { page: {} }, syncState: "pending_create" });
  await store.enqueueOutbox({ entityType: "template", entityId: "custom_a", operation: "create" });
  await store.enqueueOutbox({ entityType: "template", entityId: "custom_a", operation: "update", baseVersion: 0 });
  assert.equal((await store.listTemplates()).length, 1);
  assert.equal((await store.listOutbox()).length, 1);
  assert.equal((await store.listOutbox())[0].operation, "create");

  await store.enqueueOutbox({ entityType: "template", entityId: "custom_a", operation: "delete" });
  assert.equal((await store.listOutbox()).length, 0);

  await store.migrateNamespace("anonymous:device_a", "user:usr_a");
  await store.setNamespace("user:usr_a");
  assert.equal((await store.listTemplates())[0].accountNamespace, "user:usr_a");
  await store.putPaperOverlay("xizheng", { template_id: "xizheng", global_settings: { margin_top: "3.6cm" } });
  await store.setNamespace("user:usr_b");
  assert.equal((await store.listTemplates()).length, 0);
  assert.deepEqual(JSON.parse(JSON.stringify(await store.getPaperOverlays())), {});
  await store.setNamespace("user:usr_a");
  assert.deepEqual(JSON.parse(JSON.stringify(await store.getPaperOverlays())), {
    xizheng: { template_id: "xizheng", global_settings: { margin_top: "3.6cm" } },
  });
  await store.setNamespace("anonymous:device_a");
  assert.equal((await store.listTemplates()).length, 0);
  assert.deepEqual(JSON.parse(JSON.stringify(await store.getPaperOverlays())), {});
  await store.migrateNamespace("anonymous:device_a", "user:usr_b");
  await store.setNamespace("user:usr_b");
  assert.equal((await store.listTemplates()).length, 0);
  assert.deepEqual(JSON.parse(JSON.stringify(await store.getPaperOverlays())), {});
});

test("namespace migration moves pending create update delete outbox entries even when target rows exist", async () => {
  const context = createStoreContext();
  const store = context.DocxToolTemplateStore;
  await store.setNamespace("anonymous:pending-migration");

  await store.putTemplate({ id: "pending_create", name: "待创建", config: {} }, { syncState: "pending_create" });
  await store.enqueueOutbox({ entityType: "template", entityId: "pending_create", operation: "create", baseVersion: 0 });
  await store.putTemplate({ id: "pending_update", name: "待更新", config: { version: "local" }, version: 4 }, { syncState: "pending_update", baseVersion: 3 });
  await store.enqueueOutbox({ entityType: "template", entityId: "pending_update", operation: "update", baseVersion: 3 });
  await store.putTemplate({ id: "pending_delete", name: "待删除", config: {} }, { syncState: "synced", baseVersion: 1 });
  await store.deleteTemplate("pending_delete", { baseVersion: 1 });
  await store.putPaperOverlay("paper-existing", { template_id: "paper-existing", global_settings: { margin_top: "3.6cm" } });

  await store.setNamespace("user:usr_pending");
  await store.putTemplate({ id: "pending_update", name: "服务器版本", config: { version: "server" }, version: 8 }, { syncState: "synced" });
  await store.putPaperOverlay("paper-existing", { template_id: "paper-existing", global_settings: { margin_top: "3.7cm" }, version: 8 }, { syncState: "synced", version: 8, enqueue: false });
  await store.setNamespace("anonymous:pending-migration");

  const before = await store.listOutbox();
  assert.equal(before.length, 4);
  await store.migrateNamespace("anonymous:pending-migration", "user:usr_pending");
  await store.setNamespace("user:usr_pending");
  const migrated = await store.listOutbox();
  assert.deepEqual(
    JSON.parse(JSON.stringify(migrated.map(row => `${row.entityType}:${row.entityId}:${row.operation}`).sort())),
    [
      "template:pending_create:create",
      "template:pending_delete:delete",
    ],
  );
  assert.ok(migrated.every(row => row.accountNamespace === "user:usr_pending"));
  const conflictedTemplate = await store.getTemplate("pending_update");
  assert.equal(conflictedTemplate.name, "服务器版本");
  assert.equal(conflictedTemplate.syncState, "conflict");
  assert.equal(conflictedTemplate.accountNamespace, "user:usr_pending");
  assert.equal(conflictedTemplate.conflictCandidate.config.version, "local");
  const conflictedOverlay = (await store.listPaperOverlayRows({ includeDeleted: true }))[0];
  assert.equal(conflictedOverlay.syncState, "conflict");
  assert.equal(conflictedOverlay.accountNamespace, "user:usr_pending");
  assert.equal(conflictedOverlay.conflictCandidate.overlay.global_settings.margin_top, "3.6cm");
  assert.equal(conflictedOverlay.conflictServer.overlay.global_settings.margin_top, "3.7cm");

  await store.migrateNamespace("anonymous:pending-migration", "user:usr_pending");
  assert.equal((await store.listOutbox()).length, migrated.length);
  await store.setNamespace("anonymous:pending-migration");
  assert.equal((await store.listTemplates({ includeDeleted: true })).length, 0);
  assert.equal((await store.listPaperOverlayRows({ includeDeleted: true })).length, 0);
  assert.equal((await store.listOutbox()).length, 0);
});

test("namespace migration keeps pending create/update/delete mutations in the user namespace", async () => {
  const context = createStoreContext();
  const store = context.DocxToolTemplateStore;
  await store.setNamespace("anonymous:pending-all");
  await store.putTemplate({ id: "create", name: "创建", config: {} }, { syncState: "pending_create" });
  await store.enqueueOutbox({ entityType: "template", entityId: "create", operation: "create", baseVersion: 0 });
  await store.putTemplate({ id: "update", name: "更新", config: {}, version: 2 }, { syncState: "pending_update", baseVersion: 2 });
  await store.enqueueOutbox({ entityType: "template", entityId: "update", operation: "update", baseVersion: 2 });
  await store.putTemplate({ id: "delete", name: "删除", config: {}, version: 3 }, { syncState: "synced" });
  await store.deleteTemplate("delete", { baseVersion: 3 });

  await store.migrateNamespace("anonymous:pending-all", "user:usr_all");
  await store.setNamespace("user:usr_all");
  const outbox = await store.listOutbox();
  assert.deepEqual(
    JSON.parse(JSON.stringify(outbox.map(row => `${row.entityId}:${row.operation}`).sort())),
    ["create:create", "delete:delete", "update:update"],
  );
  assert.ok(outbox.every(row => row.accountNamespace === "user:usr_all"));
  assert.deepEqual(
    JSON.parse(JSON.stringify((await store.listTemplates({ includeDeleted: true })).map(row => row.accountNamespace))),
    ["user:usr_all", "user:usr_all", "user:usr_all"],
  );
});

test("template store retains the server version needed to resolve a conflict", async () => {
  const context = createStoreContext();
  const store = context.DocxToolTemplateStore;
  await store.setNamespace("user:usr_conflict_payload");
  await store.putTemplate({
    id: "custom_conflict",
    name: "本地模板",
    config: { local: true },
    version: 1,
    baseVersion: 1,
    syncState: "conflict",
    conflictServer: { id: "custom_conflict", name: "服务器模板", config: { server: true }, version: 2 },
  }, { syncState: "conflict", baseVersion: 1 });
  const saved = await store.getTemplate("custom_conflict");
  assert.deepEqual(JSON.parse(JSON.stringify(saved.conflictServer)), {
    id: "custom_conflict",
    name: "服务器模板",
    config: { server: true },
    version: 2,
  });
});

test("legacy localStorage values migrate once into anonymous IndexedDB state", async () => {
  const context = createStoreContext(
    [{ id: "custom_legacy", name: "旧模板", config: { styles: [] } }],
    { xizheng: { template_id: "xizheng", global_settings: {} } },
  );
  const store = context.DocxToolTemplateStore;
  await store.setNamespace("anonymous:device_legacy");
  assert.equal((await store.listTemplates()).some(row => row.id === "custom_legacy"), true);
  assert.deepEqual(JSON.parse(JSON.stringify(await store.getPaperOverlays())), {
    xizheng: { template_id: "xizheng", global_settings: {} },
  });
  const outbox = await store.listOutbox();
  assert.deepEqual(JSON.parse(JSON.stringify(outbox.map(item => `${item.entityType}:${item.operation}`).sort())), [
    "paper_overlay:update",
    "template:create",
  ]);
  assert.equal(await store.migrateLegacy(), false);
});

test("legacy migration keeps malformed source data available for a later retry", async () => {
  const context = createStoreContext();
  const store = context.DocxToolTemplateStore;
  context.localStorage.setItem("docxtool_custom_templates_v2", "not-json");
  await assert.rejects(() => store.setNamespace("anonymous:device_retry"));
  assert.equal(context.localStorage.getItem("docxtool_custom_templates_v2"), "not-json");
});

test("schema and primary keys encode namespace isolation without a runtime dependency", () => {
  for (const name of ["templates", "paperOverlays", "paperCatalog", "syncState", "outbox"]) assert.match(source, new RegExp(`createObjectStore\\(\\\"${name}\\\"`));
  assert.match(source, /makeKey\(accountNamespace, id\)/);
  assert.match(source, /new root\.BroadcastChannel\("docxtool-template-sync"\)/);
});
