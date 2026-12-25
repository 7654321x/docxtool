/* Local-first storage for Web templates and Paper overlays.
 *
 * The store deliberately has no dependency on the page or on fetch().  The
 * adapters own UI mapping and sync owns the server contract; this file only
 * owns namespace isolation, durable local state, migrations and the outbox.
 */
(function (root) {
  "use strict";

  const DB_NAME = "docxtool";
  const DB_VERSION = 1;
  const LEGACY_TEMPLATE_KEY = "docxtool_custom_templates_v2";
  const LEGACY_PAPER_KEY = "docxtool_web_paper_overlays_v1";
  const NAMESPACE_KEY = "docxtool_anonymous_namespace_v1";
  const MEMORY = {
    templates: new Map(),
    paperOverlays: new Map(),
    paperCatalog: new Map(),
    syncState: new Map(),
    outbox: new Map(),
  };

  let databasePromise = null;
  let currentNamespace = "";
  let broadcastChannel = null;
  const listeners = new Set();

  function now() { return new Date().toISOString(); }
  function clone(value) {
    if (value === undefined || value === null) return value;
    if (typeof structuredClone === "function") {
      try { return structuredClone(value); } catch (_) { /* JSON fallback */ }
    }
    try { return JSON.parse(JSON.stringify(value)); } catch (_) { return value; }
  }
  function makeKey(namespace, id) { return `${namespace}:${id}`; }
  function randomId(prefix) {
    const uuid = root.crypto?.randomUUID?.();
    if (uuid) return `${prefix}${uuid.replaceAll("-", "")}`;
    return `${prefix}${Date.now().toString(36)}${Math.random().toString(36).slice(2, 12)}`;
  }
  function anonymousNamespace() {
    try {
      let value = root.localStorage?.getItem(NAMESPACE_KEY) || "";
      if (!/^anonymous:[A-Za-z0-9_-]{8,}$/.test(value)) {
        value = `anonymous:${randomId("device_")}`;
        root.localStorage?.setItem(NAMESPACE_KEY, value);
      }
      return value;
    } catch (_) {
      return "anonymous:memory";
    }
  }
  function namespace() { return currentNamespace || anonymousNamespace(); }

  function notify(change) {
    const message = { ...change, namespace: namespace() };
    listeners.forEach(listener => {
      try { listener(clone(message)); } catch (_) { /* observers are isolated */ }
    });
    if (broadcastChannel) {
      try { broadcastChannel.postMessage(message); } catch (_) { /* optional API */ }
    }
  }

  function configureChannel() {
    if (broadcastChannel || typeof root.BroadcastChannel !== "function") return;
    try {
      broadcastChannel = new root.BroadcastChannel("docxtool-template-sync");
      broadcastChannel.addEventListener("message", event => {
        const message = event?.data;
        if (!message || message.namespace !== namespace()) return;
        listeners.forEach(listener => {
          try { listener(clone({ ...message, external: true })); } catch (_) { /* observer */ }
        });
      });
    } catch (_) { broadcastChannel = null; }
  }

  function makeMemoryApi(name) {
    return MEMORY[name];
  }

  function openDatabase() {
    if (databasePromise) return databasePromise;
    if (!root.indexedDB?.open) {
      databasePromise = Promise.resolve(null);
      return databasePromise;
    }
    databasePromise = new Promise((resolve, reject) => {
      const request = root.indexedDB.open(DB_NAME, DB_VERSION);
      request.onupgradeneeded = () => {
        const db = request.result;
        const templates = db.objectStoreNames.contains("templates")
          ? request.transaction.objectStore("templates")
          : db.createObjectStore("templates", { keyPath: "key" });
        if (!templates.indexNames.contains("accountNamespace")) templates.createIndex("accountNamespace", "accountNamespace");
        if (!templates.indexNames.contains("syncState")) templates.createIndex("syncState", "syncState");
        if (!templates.indexNames.contains("updatedAt")) templates.createIndex("updatedAt", "updatedAt");
        const overlays = db.objectStoreNames.contains("paperOverlays")
          ? request.transaction.objectStore("paperOverlays")
          : db.createObjectStore("paperOverlays", { keyPath: "key" });
        if (!overlays.indexNames.contains("accountNamespace")) overlays.createIndex("accountNamespace", "accountNamespace");
        const catalogs = db.objectStoreNames.contains("paperCatalog")
          ? request.transaction.objectStore("paperCatalog")
          : db.createObjectStore("paperCatalog", { keyPath: "key" });
        const syncState = db.objectStoreNames.contains("syncState")
          ? request.transaction.objectStore("syncState")
          : db.createObjectStore("syncState", { keyPath: "key" });
        if (!syncState.indexNames.contains("accountNamespace")) syncState.createIndex("accountNamespace", "accountNamespace");
        const outbox = db.objectStoreNames.contains("outbox")
          ? request.transaction.objectStore("outbox")
          : db.createObjectStore("outbox", { keyPath: "operationId" });
        if (!outbox.indexNames.contains("accountNamespace")) outbox.createIndex("accountNamespace", "accountNamespace");
        if (!outbox.indexNames.contains("createdAt")) outbox.createIndex("createdAt", "createdAt");
      };
      request.onsuccess = () => resolve(request.result);
      request.onerror = () => {
        databasePromise = Promise.resolve(null);
        resolve(null);
      };
      request.onblocked = () => { /* a later read will use the same request */ };
    });
    return databasePromise;
  }

  function transaction(storeNames, mode, operation) {
    return openDatabase().then(db => {
      if (!db) return operation(null);
      return new Promise((resolve, reject) => {
        const tx = db.transaction(storeNames, mode);
        let result;
        try { result = operation(tx); } catch (error) { reject(error); return; }
        tx.oncomplete = () => resolve(result);
        tx.onerror = () => reject(tx.error || new Error("IndexedDB transaction failed"));
        tx.onabort = () => reject(tx.error || new Error("IndexedDB transaction aborted"));
      });
    });
  }

  function requestResult(request) {
    return new Promise((resolve, reject) => {
      request.onsuccess = () => resolve(request.result);
      request.onerror = () => reject(request.error || new Error("IndexedDB request failed"));
    });
  }

  function get(storeName, key) {
    return transaction([storeName], "readonly", tx => {
      if (!tx) return clone(makeMemoryApi(storeName).get(key));
      return requestResult(tx.objectStore(storeName).get(key));
    });
  }
  function put(storeName, value) {
    return transaction([storeName], "readwrite", tx => {
      if (!tx) { makeMemoryApi(storeName).set(value.key || value.operationId, clone(value)); return value; }
      return tx.objectStore(storeName).put(value);
    });
  }
  function remove(storeName, key) {
    return transaction([storeName], "readwrite", tx => {
      if (!tx) { makeMemoryApi(storeName).delete(key); return; }
      tx.objectStore(storeName).delete(key);
    });
  }
  function list(storeName, indexName, indexValue) {
    return transaction([storeName], "readonly", tx => {
      if (!tx) {
        return [...makeMemoryApi(storeName).values()].filter(item => !indexName || item[indexName] === indexValue).map(clone);
      }
      const source = indexName ? tx.objectStore(storeName).index(indexName) : tx.objectStore(storeName);
      const request = indexName ? source.getAll(indexValue) : source.getAll();
      return requestResult(request);
    });
  }

  function normalizeTemplate(template, accountNamespace = namespace()) {
    const source = template || {};
    const id = String(source.id || source.template_id || "").trim();
    if (!id) throw new Error("TEMPLATE_ID_REQUIRED");
    const updatedAt = String(source.updatedAt || source.updated_at || source.updated || "").trim();
    return {
      ...clone(source),
      key: source.key || makeKey(accountNamespace, id),
      id,
      accountNamespace,
      name: String(source.name || id).trim() || id,
      description: String(source.description || ""),
      config: clone(source.config ?? source.config_json ?? {}),
      type: String(source.type || source.template_type || (source.isSystem || source.is_system ? "system" : "custom")),
      isSystem: Boolean(source.isSystem ?? source.is_system),
      isDefault: Boolean(source.isDefault ?? source.is_default),
      version: Number.isFinite(Number(source.version)) ? Number(source.version) : 0,
      updatedAt,
      updated_at: updatedAt,
      visibility: source.visibility === "public" ? "public" : "private",
      source: String(source.source || (source.isSystem || source.is_system ? "builtin" : source.remote ? "database" : "custom")),
      syncState: String(source.syncState || source.sync_state || (Boolean(source.isSystem ?? source.is_system) ? "synced" : "local")),
      deletedAt: String(source.deletedAt || source.deleted_at || ""),
      createdAt: String(source.createdAt || source.created_at || updatedAt || now()),
      baseVersion: Number.isFinite(Number(source.baseVersion ?? source.base_version)) ? Number(source.baseVersion ?? source.base_version) : 0,
      conflictServer: clone(source.conflictServer ?? source.conflict_server ?? null),
      conflictCandidate: clone(source.conflictCandidate ?? source.conflict_candidate ?? null),
    };
  }
  function normalizeOverlay(templateId, overlay, accountNamespace = namespace()) {
    const id = String(templateId || "").trim();
    if (!id) throw new Error("PAPER_TEMPLATE_ID_REQUIRED");
    const payload = clone(overlay || {}) || {};
    ["key", "id", "templateId", "accountNamespace", "version", "updatedAt", "updated_at", "syncState", "sync_state", "deletedAt", "deleted_at", "baseVersion", "conflictServer", "conflictCandidate"].forEach(key => delete payload[key]);
    return {
      ...payload,
      key: makeKey(accountNamespace, id),
      id,
      templateId: id,
      accountNamespace,
      overlay: payload,
      version: Number.isFinite(Number(overlay?.version)) ? Number(overlay.version) : 0,
      updatedAt: String(overlay?.updatedAt || overlay?.updated_at || ""),
      syncState: String(overlay?.syncState || overlay?.sync_state || "local"),
      deletedAt: String(overlay?.deletedAt || overlay?.deleted_at || ""),
      baseVersion: Number.isFinite(Number(overlay?.baseVersion)) ? Number(overlay.baseVersion) : 0,
      conflictServer: clone(overlay?.conflictServer ?? overlay?.conflict_server ?? null),
      conflictCandidate: clone(overlay?.conflictCandidate ?? overlay?.conflict_candidate ?? null),
    };
  }

  async function setNamespace(value) {
    const next = String(value || "").trim() || anonymousNamespace();
    const changed = currentNamespace !== next;
    currentNamespace = next;
    configureChannel();
    await openDatabase();
    if (changed) await migrateLegacy();
    return currentNamespace;
  }

  async function listTemplates(options = {}) {
    const rows = await list("templates", "accountNamespace", namespace());
    return rows.filter(row => options.includeDeleted || !row.deletedAt).sort((a, b) => String(a.name).localeCompare(String(b.name), "zh-CN"));
  }
  async function getTemplate(id) { return get("templates", makeKey(namespace(), String(id || ""))); }
  async function putTemplate(template, options = {}) {
    const row = normalizeTemplate(template);
    if (options.syncState) row.syncState = options.syncState;
    if (options.baseVersion !== undefined) row.baseVersion = Number(options.baseVersion) || 0;
    await put("templates", row);
    notify({ type: "change", entityType: "template", entityId: row.id, operation: row.deletedAt ? "delete" : "upsert" });
    return clone(row);
  }
  async function deleteTemplate(id, options = {}) {
    const existing = await getTemplate(id);
    if (!existing) return null;
    const row = { ...existing, deletedAt: now(), syncState: options.syncState || "pending_delete", baseVersion: Number(options.baseVersion ?? existing.version ?? 0) || 0 };
    await put("templates", row);
    await enqueueOutbox({ entityType: "template", entityId: row.id, operation: "delete", baseVersion: row.baseVersion });
    return clone(row);
  }
  async function removeTemplateLocal(id) {
    const templateId = String(id || "").trim();
    if (!templateId) return false;
    const key = makeKey(namespace(), templateId);
    const existing = await get("templates", key);
    if (!existing) return false;
    await remove("templates", key);
    notify({ type: "change", entityType: "template", entityId: templateId, operation: "local_remove" });
    return true;
  }
  async function replaceTemplateRows(rows) {
    for (const row of rows || []) await put("templates", normalizeTemplate(row));
    return listTemplates({ includeDeleted: true });
  }

  async function listPaperOverlays(options = {}) {
    const rows = await list("paperOverlays", "accountNamespace", namespace());
    return rows.filter(row => options.includeDeleted || !row.deletedAt).reduce((result, row) => {
      result[row.templateId || row.id] = clone(row.overlay || {});
      return result;
    }, {});
  }
  async function listPaperOverlayRows(options = {}) {
    const rows = await list("paperOverlays", "accountNamespace", namespace());
    return rows.filter(row => options.includeDeleted || !row.deletedAt).map(clone);
  }
  async function getPaperOverlays() { return listPaperOverlays(); }
  async function savePaperOverlays(overlays, options = {}) {
    const current = await list("paperOverlays", "accountNamespace", namespace());
    const incoming = overlays || {};
    for (const row of current) {
      if (Object.prototype.hasOwnProperty.call(incoming, row.templateId)) continue;
      if (!row.deletedAt) {
        const tombstone = { ...row, deletedAt: now(), syncState: options.syncState || "pending_delete", baseVersion: row.version || 0 };
        await put("paperOverlays", tombstone);
        await enqueueOutbox({ entityType: "paper_overlay", entityId: row.templateId, operation: "delete", baseVersion: tombstone.baseVersion });
      }
    }
    for (const [templateId, value] of Object.entries(incoming)) {
      const previous = current.find(row => row.templateId === templateId);
      if (previous && !previous.deletedAt && JSON.stringify(previous.overlay || {}) === JSON.stringify(value || {})) continue;
      const overlay = normalizeOverlay(templateId, value);
      overlay.syncState = options.syncState || "pending_update";
      overlay.baseVersion = Number(options.baseVersion ?? previous?.version ?? 0) || 0;
      await put("paperOverlays", overlay);
      await enqueueOutbox({ entityType: "paper_overlay", entityId: templateId, operation: "update", baseVersion: overlay.baseVersion });
    }
    notify({ type: "change", entityType: "paper_overlay", entityId: "*", operation: "upsert" });
    return listPaperOverlays();
  }
  async function putPaperOverlay(templateId, overlay, options = {}) {
    const current = await get("paperOverlays", makeKey(namespace(), String(templateId || "")));
    const payload = overlay?.overlay && typeof overlay.overlay === "object" ? overlay.overlay : overlay;
    const row = normalizeOverlay(templateId, payload);
    row.version = Number(options.version ?? overlay?.version ?? row.version ?? 0) || 0;
    row.updatedAt = String(options.updatedAt ?? overlay?.updatedAt ?? overlay?.updated_at ?? row.updatedAt ?? "");
    row.deletedAt = String(options.deletedAt ?? overlay?.deletedAt ?? overlay?.deleted_at ?? "");
    row.syncState = options.syncState || "pending_update";
    row.baseVersion = Number(options.baseVersion ?? overlay?.baseVersion ?? current?.version ?? 0) || 0;
    row.conflictServer = clone(options.conflictServer ?? null);
    row.conflictCandidate = clone(options.conflictCandidate ?? null);
    await put("paperOverlays", row);
    if (options.enqueue !== false) await enqueueOutbox({ entityType: "paper_overlay", entityId: row.templateId, operation: row.deletedAt ? "delete" : "update", baseVersion: row.baseVersion });
    notify({ type: "change", entityType: "paper_overlay", entityId: row.templateId, operation: "upsert" });
    return clone(row);
  }
  async function putPaperCatalog(catalog) {
    const row = { key: "public", ...clone(catalog || {}), savedAt: now() };
    await put("paperCatalog", row);
    return clone(row);
  }
  async function getPaperCatalog() { return get("paperCatalog", "public"); }

  async function getSyncState() {
    return (await get("syncState", namespace())) || { key: namespace(), accountNamespace: namespace(), cursor: "0", paperCursor: "0", lastSyncAt: "" };
  }
  async function putSyncState(state) {
    const row = { ...(await getSyncState()), ...clone(state), key: namespace(), accountNamespace: namespace() };
    await put("syncState", row);
    return clone(row);
  }
  async function listOutbox() {
    return (await list("outbox", "accountNamespace", namespace())).sort((a, b) => String(a.createdAt).localeCompare(String(b.createdAt)));
  }
  async function enqueueOutbox(operation) {
    const entityType = String(operation.entityType || "");
    const entityId = String(operation.entityId || "");
    const operationName = String(operation.operation || "update");
    if (!entityType || !entityId) throw new Error("OUTBOX_ENTITY_REQUIRED");
    const existing = (await listOutbox()).find(item => item.entityType === entityType && item.entityId === entityId);
    if (existing?.operation === "create" && operationName === "delete") {
      await removeOutbox(existing.operationId);
      return null;
    }
    const effectiveOperation = existing?.operation === "create" && operationName !== "delete"
      ? "create"
      : operationName;
    const row = {
      ...(existing || {}),
      operationId: existing?.operationId || randomId("op_"),
      accountNamespace: namespace(), entityType, entityId,
      operation: effectiveOperation,
      payload: clone(operation.payload ?? existing?.payload ?? null),
      baseVersion: effectiveOperation === "create"
        ? 0
        : Number(existing?.baseVersion ?? operation.baseVersion ?? 0) || 0,
      createdAt: existing?.createdAt || now(), updatedAt: now(),
      retryCount: Number(existing?.retryCount ?? existing?.attempts ?? 0) || 0,
      attempts: Number(existing?.attempts ?? existing?.retryCount ?? 0) || 0,
    };
    await put("outbox", row);
    return clone(row);
  }
  async function removeOutbox(operationId) { return remove("outbox", operationId); }
  async function markOutboxAttempt(operationId) {
    const row = await get("outbox", operationId);
    if (!row) return null;
    row.retryCount = Number(row.retryCount ?? row.attempts ?? 0) + 1;
    row.attempts = row.retryCount;
    row.updatedAt = now();
    await put("outbox", row); return row;
  }

  async function migrateLegacy() {
    if (!namespace().startsWith("anonymous:")) return false;
    const markerKey = `migration:${namespace()}`;
    const state = await get("syncState", markerKey);
    if (state?.legacyMigrated) return false;
    let templates = null; let overlays = null;
    try {
      const rawTemplates = root.localStorage?.getItem(LEGACY_TEMPLATE_KEY);
      templates = rawTemplates ? JSON.parse(rawTemplates) : [];
      if (!Array.isArray(templates)) templates = [];
      const rawOverlays = root.localStorage?.getItem(LEGACY_PAPER_KEY);
      overlays = rawOverlays ? JSON.parse(rawOverlays) : {};
      if (!overlays || typeof overlays !== "object" || Array.isArray(overlays)) overlays = {};
      for (const template of templates) {
        const row = normalizeTemplate(template);
        if (!row.id || row.id === "official_document") continue;
        const existing = await get("templates", row.key);
        if (!existing) {
          await put("templates", { ...row, syncState: "pending_create", baseVersion: 0 });
          await enqueueOutbox({ entityType: "template", entityId: row.id, operation: "create", baseVersion: 0, payload: row.config });
        }
      }
      for (const [templateId, overlay] of Object.entries(overlays)) {
        const existing = await get("paperOverlays", makeKey(namespace(), templateId));
        if (!existing) {
          const row = normalizeOverlay(templateId, { ...overlay, syncState: "pending_update" });
          await put("paperOverlays", row);
          await enqueueOutbox({ entityType: "paper_overlay", entityId: templateId, operation: "update", baseVersion: row.version, payload: row.overlay });
        }
      }
      await put("syncState", { key: markerKey, accountNamespace: namespace(), legacyMigrated: true, migratedAt: now() });
      return templates.length > 0 || Object.keys(overlays).length > 0;
    } catch (error) {
      // Keep the legacy values untouched so a later retry can recover them.
      throw error;
    }
  }

  async function migrateNamespace(fromNamespace, toNamespace) {
    const from = String(fromNamespace || "").trim();
    const to = String(toNamespace || "").trim();
    if (!from || !to || from === to) return false;
    const markerKey = `migration:${from}:${to}`;
    const marker = await get("syncState", markerKey);
    if (marker?.namespaceMigrated) {
      if (from.startsWith("anonymous:")) {
        const [templates, overlays, outbox] = await Promise.all([
          list("templates", "accountNamespace", from),
          list("paperOverlays", "accountNamespace", from),
          list("outbox", "accountNamespace", from),
        ]);
        for (const row of templates) await remove("templates", row.key);
        for (const row of overlays) await remove("paperOverlays", row.key);
        for (const row of outbox) await remove("outbox", row.operationId);
      }
      currentNamespace = to;
      return false;
    }
    const [templates, overlays, outbox] = await Promise.all([
      list("templates", "accountNamespace", from),
      list("paperOverlays", "accountNamespace", from),
      list("outbox", "accountNamespace", from),
    ]);
    const oldNamespace = currentNamespace; currentNamespace = to;
    try {
      const dirtyStates = new Set(["pending_create", "pending_update", "pending_delete", "conflict", "local"]);
      const operationFor = (entityType, entityId) => outbox.find(item => item.entityType === entityType && item.entityId === entityId) || null;
      const hasMutation = (row, operation) => Boolean(row && !row.isSystem && !row.is_system && (operation || dirtyStates.has(String(row.syncState || "")) || row.syncState !== "synced"));
      const templateCollisions = new Set();
      const overlayCollisions = new Set();
      const templateCandidate = (row, operation, targetKey) => ({
        ...(clone(row) || {}),
        key: targetKey,
        accountNamespace: to,
        syncState: row?.syncState || (operation?.operation === "delete" ? "pending_delete" : "pending_update"),
        baseVersion: Number(row?.baseVersion ?? row?.base_version ?? operation?.baseVersion ?? 0) || 0,
        conflictServer: null,
        conflictCandidate: null,
      });
      const overlayCandidate = (row, operation, targetKey, templateId) => ({
        ...(clone(row) || {}),
        key: targetKey,
        accountNamespace: to,
        id: templateId,
        templateId,
        syncState: row?.syncState || (operation?.operation === "delete" ? "pending_delete" : "pending_update"),
        baseVersion: Number(row?.baseVersion ?? row?.base_version ?? operation?.baseVersion ?? row?.version ?? 0) || 0,
        conflictServer: null,
        conflictCandidate: null,
      });
      const fallbackTemplateCandidate = (operation, id, targetKey) => templateCandidate({
        id,
        key: targetKey,
        name: id,
        config: clone(operation?.payload || {}),
        syncState: operation?.operation === "delete" ? "pending_delete" : "pending_update",
        baseVersion: operation?.baseVersion || 0,
      }, operation, targetKey);
      const fallbackOverlayCandidate = (operation, id, targetKey) => overlayCandidate({
        templateId: id,
        overlay: clone(operation?.payload || { template_id: id }),
        syncState: operation?.operation === "delete" ? "pending_delete" : "pending_update",
        baseVersion: operation?.baseVersion || 0,
      }, operation, targetKey, id);
      const canonicalOverlay = (row, templateId) => ({
        template_id: templateId,
        overlay: clone(row?.overlay || {}),
        version: Number(row?.version || 0),
        updated_at: String(row?.updatedAt || row?.updated_at || ""),
        deleted: Boolean(row?.deletedAt),
      });
      for (const row of templates) {
        const targetKey = makeKey(to, row.id);
        const existing = await get("templates", targetKey);
        if (!existing) {
          await put("templates", { ...clone(row), key: targetKey, accountNamespace: to });
        } else if (hasMutation(row, operationFor("template", row.id))) {
          templateCollisions.add(row.id);
          if (!existing.conflictCandidate) {
            const operation = operationFor("template", row.id);
            await put("templates", {
              ...clone(existing),
              syncState: "conflict",
              conflictServer: clone(existing.conflictServer || existing),
              conflictCandidate: templateCandidate(row, operation, targetKey),
            });
          }
        }
      }
      for (const row of overlays) {
        const templateId = row.templateId || row.id;
        const targetKey = makeKey(to, templateId);
        const existing = await get("paperOverlays", targetKey);
        if (!existing) {
          await put("paperOverlays", { ...clone(row), key: targetKey, accountNamespace: to });
        } else if (hasMutation(row, operationFor("paper_overlay", templateId))) {
          overlayCollisions.add(templateId);
          if (!existing.conflictCandidate) {
            const operation = operationFor("paper_overlay", templateId);
            await put("paperOverlays", {
              ...clone(existing),
              syncState: "conflict",
              conflictServer: clone(existing.conflictServer || canonicalOverlay(existing, templateId)),
              conflictCandidate: overlayCandidate(row, operation, targetKey, templateId),
            });
          }
        }
      }
      for (const row of outbox) {
        if (!row.operationId) continue;
        let collision = row.entityType === "template"
          ? templateCollisions.has(row.entityId)
          : row.entityType === "paper_overlay" && overlayCollisions.has(row.entityId);
        if (!collision && row.entityType === "template") {
          const target = await get("templates", makeKey(to, row.entityId));
          if (target && !templates.some(item => item.id === row.entityId)) {
            collision = true;
            if (!target.conflictCandidate) {
              await put("templates", {
                ...clone(target),
                syncState: "conflict",
                conflictServer: clone(target.conflictServer || target),
                conflictCandidate: fallbackTemplateCandidate(row, row.entityId, makeKey(to, row.entityId)),
              });
            }
          }
        }
        if (!collision && row.entityType === "paper_overlay") {
          const target = await get("paperOverlays", makeKey(to, row.entityId));
          if (target && !overlays.some(item => (item.templateId || item.id) === row.entityId)) {
            collision = true;
            if (!target.conflictCandidate) {
              await put("paperOverlays", {
                ...clone(target),
                syncState: "conflict",
                conflictServer: clone(target.conflictServer || canonicalOverlay(target, row.entityId)),
                conflictCandidate: fallbackOverlayCandidate(row, row.entityId, makeKey(to, row.entityId)),
              });
            }
          }
        }
        // Colliding rows are represented by conflictCandidate above; never send
        // the anonymous mutation directly against the account's canonical row.
        if (collision) continue;
        const operationId = `migration:${from}:${to}:${row.operationId}`;
        const copy = { ...clone(row), operationId, accountNamespace: to };
        const target = await get("outbox", operationId);
        if (!target) await put("outbox", copy);
      }
      if (from.startsWith("anonymous:")) {
        for (const row of templates) await remove("templates", row.key);
        for (const row of overlays) await remove("paperOverlays", row.key);
        for (const row of outbox) await remove("outbox", row.operationId);
      }
      await put("syncState", { key: markerKey, accountNamespace: to, namespaceMigrated: true, migratedAt: now() });
    } catch (error) {
      currentNamespace = oldNamespace;
      throw error;
    }
    notify({ type: "namespace-migrated", entityType: "namespace", entityId: to });
    return true;
  }

  function onChange(listener) { if (typeof listener === "function") listeners.add(listener); return () => listeners.delete(listener); }
  async function clearMemoryForTests() {
    Object.values(MEMORY).forEach(map => map.clear());
    currentNamespace = "";
  }

  root.DocxToolTemplateStore = Object.freeze({
    DB_NAME, DB_VERSION, LEGACY_TEMPLATE_KEY, LEGACY_PAPER_KEY,
    anonymousNamespace, namespace, open: openDatabase, setNamespace,
    listTemplates, getTemplate, putTemplate, deleteTemplate, removeTemplateLocal, replaceTemplateRows,
    getPaperOverlays, listPaperOverlayRows, savePaperOverlays, putPaperOverlay, getPaperCatalog, putPaperCatalog,
    getSyncState, putSyncState, listOutbox, enqueueOutbox, removeOutbox, markOutboxAttempt,
    migrateLegacy, migrateNamespace, onChange, clearMemoryForTests,
  });
}(typeof globalThis !== "undefined" ? globalThis : window));
