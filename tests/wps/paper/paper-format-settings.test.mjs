import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";
import vm from "node:vm";
import { makeTaskpaneHarness } from "../support/wps-runtime-harness.mjs";

const source = await readFile(new URL("../../../src/apps/wps/paper/paper-format-settings-adapter.js", import.meta.url), "utf8");
const entry = await readFile(new URL("../../../src/apps/wps/paper/paper-format-settings-entry.js", import.meta.url), "utf8");
const html = await readFile(new URL("../../../src/apps/wps/paper/paper-format-settings.html", import.meta.url), "utf8");

function element(id) {
  return {
    id,
    tagName: String(id).toUpperCase(),
    value: "",
    textContent: "",
    placeholder: "",
    disabled: false,
    checked: false,
    style: {},
    className: "",
    dataset: {},
    children: [],
    listeners: new Map(),
    addEventListener(name, callback) { this.listeners.set(name, callback); },
    appendChild(child) { this.children.push(child); return child; },
    append(...children) { this.children.push(...children); },
    replaceChildren(...children) { this.children = children; },
    focus() { this.focused = true; },
    select() { this.selected = true; },
  };
}

function clone(value) {
  return JSON.parse(JSON.stringify(value));
}

function makeHarness(options = {}) {
  const ids = [
    "dialog_close", "paper_dialog_error", "paper_profile_select", "paper_profile_name",
    "paper_profile_new", "paper_profile_default", "paper_profile_delete", "paper_settings_save",
    "paper_settings_save_apply",
    "paper_settings_cancel", "paper_page_settings", "paper_profile_lock",
    "paper_template_meta", "paper_profile_activate", "paper_section_nav", "paper_editor_panel",
    "paper_editor_title", "paper_editor_note", "paper_editor_lock",
    "paper_style_table",
  ];
  const elements = new Map(ids.map((id) => [id, element(id)]));
  const calls = [];
  const consoleErrors = [];
  const consoleWarnings = [];
  const failLog = options.failLog;
  const storageValues = new Map();
  const Application = options.Application || {
    PluginStorage: {
      getItem(key) { return storageValues.get(key) || ""; },
      setItem(key, value) { storageValues.set(key, String(value)); },
    },
  };
  const templateId = options.templateId || "xizheng";
  const system = {
    profile_id: "system:" + templateId, name: options.systemName || "文科类通用格式", is_system: true, template_id: templateId,
    version: "1.0", revision: 0, format_config: options.formatConfig || { template_id: templateId, name: "文科类通用格式", version: "1.0", global_settings: {}, style_rules: {}, flow_rules: [], heading_rules: [] },
  };
  let custom = options.custom ? clone(options.custom) : null;
  let active = options.active === "custom" && custom ? custom : system;
  const profiles = () => [system, ...(custom ? [{ ...custom, format_config: undefined }] : [])];
  const response = (data) => ({ ok: true, status: 200, json: async () => ({ ok: true, data }) });
  async function fetch(url, options = {}) {
    const raw = String(url);
    if (raw === "../runtime/config") return { ok: true, json: async () => ({ controlBaseUrl: "http://127.0.0.1:9527", sessionToken: "test" }) };
    const parsed = new URL(raw);
    const path = parsed.pathname;
    const body = options.body ? JSON.parse(options.body) : {};
    if (path === "/v1/log") {
      if (failLog === "transport") throw new TypeError("private-token-url");
      if (failLog === "http") return { ok: false, status: 503 };
      return response({});
    }
    calls.push({ path, body });
    if (path === "/v1/paper/profiles/initialize" || path === "/v1/paper/profiles") {
      return response({ profiles: profiles().map((item) => ({ ...item, format_config: undefined })), active_profile_id: active.profile_id, active_profile: clone(active) });
    }
    if (path === "/v1/paper/profiles/detail") {
      const profile = parsed.searchParams.get("profile_id") === system.profile_id ? system : custom;
      return response({ profile: clone(profile) });
    }
    if (path === "/v1/paper/profiles/create") {
      custom = { profile_id: "paper_custom", name: body.name, is_system: false, template_id: "xizheng", version: "1.0", revision: 1, format_config: clone(body.format_config) };
      return response({ saved_profile: clone(custom), profiles: profiles(), active_profile_id: active.profile_id, active_profile: clone(active) });
    }
    if (path === "/v1/paper/profiles/update") {
      if (body.revision !== custom.revision) {
        return { ok: false, status: 400, json: async () => ({ ok: false, error_code: "PAPER_PROFILE_REVISION_CONFLICT" }) };
      }
      custom = { ...custom, name: body.name, revision: custom.revision + 1, format_config: clone(body.format_config) };
      if (active.profile_id === custom.profile_id) active = custom;
      return response({ saved_profile: clone(custom), profiles: profiles(), active_profile_id: active.profile_id, active_profile: clone(active) });
    }
    if (path === "/v1/paper/profiles/select") {
      active = body.profile_id === system.profile_id ? system : custom;
      return response({ profiles: profiles(), active_profile_id: active.profile_id, active_profile: clone(active) });
    }
    throw new Error(`UNEXPECTED_ROUTE:${path}`);
  }
  const document = {
    getElementById(id) { return elements.get(id) || null; },
    querySelectorAll() { return []; },
    createElement(tag) { return element(tag); },
  };
  const context = {
    document,
    fetch: options.fetch || fetch,
    URL,
    JSON,
    Error,
    Object,
    Set,
    Date,
    String,
    Number,
    console: { log() {}, warn(...args) { consoleWarnings.push(args); }, error(...args) { consoleErrors.push(args); } },
    Application,
    close() {},
    DocxToolPaperSettingsCore: {
      render() {
        const config = this.active || this.currentConfig();
        elements.get("paper_editor_note").textContent = "页眉、页脚和页码设置";
        elements.get("paper_page_settings").children = ["layout", "fonts", "header", "footer"].map((group) => ({dataset:{group}}));
        const nav = elements.get("paper_section_nav");
        nav.children = ["页面设置", "正文与标题"].map((label) => ({textContent: label, listeners: new Map([["click", () => {
          const table = elements.get("paper_style_table");
          const rules = config.style_rules || {};
          const names = Object.keys(rules).filter((name) => rules[name].module !== "参考文献");
          const headers = ["样式", "字体", "字号", "大纲级别"];
          const head = {children: headers.map((textContent) => ({textContent}))};
          const body = {children: names.map((name) => {
            const rule = rules[name];
            const parent = rule.inherit ? rules[rule.inherit] : null;
            const properties = {...(parent?.properties || {}), ...(rule.properties || {})};
            const size = {tagName:"SELECT", value: properties.font_size || "", listeners: new Map()};
            const outline = {tagName:"SELECT", value: String(properties.outline_level || ""), listeners: new Map()};
            size.listeners.set("change", () => { (rule.properties ||= {}).font_size = size.value; });
            outline.listeners.set("change", () => { (rule.properties ||= {}).outline_level = Number(outline.value); });
            return {children: [
              {textContent: name},
              {children: [{tagName:"SELECT", value: properties.font || "", listeners: new Map()}]},
              {children: [size]},
              {children: [outline]},
            ]};
          })};
          table.children = [{children: [{children: [{children: [head]}, body]}]}];
        }]])}));
      },
      configure() {},
      setCatalog(items, selected) { this.items = items; this.selected = selected; this.active = clone(items.find((item) => item.id === selected)?.details || system.format_config); this.render(); },
      open(selected) { this.selected = selected; this.active = clone(this.items?.find((item) => item.id === selected)?.details || this.active); this.render(); },
      select(selected) { this.selected = selected; this.active = clone(this.items?.find((item) => item.id === selected)?.details || this.active); this.render(); },
      currentConfig() {
        return clone(this.active || system.format_config);
      },
      reset() { this.render(); return this.currentConfig(); },
    },
    window: { Application, close() {} },
  };
  context.globalThis = context;
  vm.runInNewContext(source, context, { filename: "paper-format-settings.js" });
  vm.runInNewContext(entry, context, { filename: "paper-format-settings-entry.js" });
  return { context, elements, calls, consoleErrors, consoleWarnings, storageValues, async flush() { for (let i = 0; i < 100; i += 1) await Promise.resolve(); } };
}

test("paper settings reports log delivery failures without replacing the business error", async () => {
  for (const [failLog, field, expected] of [["transport", "error_type", "TypeError"], ["http", "http_status", 503]]) {
    const harness = makeHarness({ failLog });
    await harness.flush();
    harness.context.window.DocxToolPaperSettingsDialog.showFailure(new Error("PAPER_PROFILE_NAME_REQUIRED"));
    await harness.flush();
    const line = harness.consoleWarnings.find(args => args[0].includes("log.transport.failed"));
    assert.ok(line);
    assert.equal(line[1][field], expected);
    assert.doesNotMatch(JSON.stringify(line), /private-token-url/);
    assert.equal(harness.elements.get("paper_dialog_error").textContent, "请输入模板名称。");
  }
});

test("paper settings shows actionable validation errors in the dialog", async () => {
  const harness = makeHarness();
  await harness.flush();
  harness.elements.get("paper_profile_name").value = "";
  await assert.rejects(harness.context.window.DocxToolPaperSettingsDialog.saveProfile(), /PAPER_PROFILE_NAME_REQUIRED/);
  harness.context.window.DocxToolPaperSettingsDialog.showFailure(new Error("PAPER_PROFILE_NAME_REQUIRED"));
  assert.equal(harness.elements.get("paper_dialog_error").textContent, "请输入模板名称。");
  assert.equal(harness.consoleErrors.at(-1)[0], "【论文格式设置】论文格式设置操作失败 | [WPS][paper-settings] paper.settings.failed");
  assert.equal(harness.consoleErrors.at(-1)[1].error_code, "PAPER_PROFILE_NAME_REQUIRED");
  harness.context.window.DocxToolPaperSettingsDialog.showFailure(new Error("PAPER_PROFILE_NAME_CONFLICT"));
  assert.match(harness.elements.get("paper_dialog_error").textContent, /同名模板/);
  harness.context.window.DocxToolPaperSettingsDialog.showFailure(new Error("PAPER_PROFILE_REVISION_CONFLICT"));
  assert.match(harness.elements.get("paper_dialog_error").textContent, /其他窗口/);
  const sourceText = entry;
  for (const id of ["selectProfile", "newProfile", "deleteProfile", "activateProfile", "saveProfile", "saveAndApply", "restoreDefault"]) {
    assert.match(sourceText, new RegExp("dialog\\." + id + "\\([^)]*\\)\\.catch\\(dialog\\.showFailure\\)"));
  }
  assert.match(sourceText, /设为当前模板/);
  assert.match(sourceText, /保存并设为当前模板/);
  assert.match(sourceText, /恢复默认值（需保存）/);
});


test("paper settings separates browsing, saving, applying, and active-template state", async () => {
  const harness = makeHarness();
  await harness.flush();
  const name = harness.elements.get("paper_profile_name");
  assert.equal(name.disabled, false);
  assert.match(name.placeholder, /自定义模板/);
  await harness.context.window.DocxToolPaperSettingsDialog.newProfile();
  assert.equal(harness.calls.filter((item) => item.path === "/v1/paper/profiles/create").length, 0);
  name.value = "我的论文模板";
  await harness.context.window.DocxToolPaperSettingsDialog.saveProfile();
  const create = harness.calls.find((item) => item.path === "/v1/paper/profiles/create");
  assert.equal(create.body.name, "我的论文模板");
  assert.equal(harness.calls.some((item) => item.path === "/v1/paper/profiles/select"), false);
  assert.equal(harness.storageValues.has("docxtool_wps_paper_profile_id_v1"), false);
  await harness.context.window.DocxToolPaperSettingsDialog.selectProfile("system:xizheng");
  assert.equal(harness.calls.some((item) => item.path === "/v1/paper/profiles/select" && item.body.profile_id === "system:xizheng"), false);
  assert.equal(harness.storageValues.has("docxtool_wps_paper_profile_id_v1"), false);
  await harness.context.window.DocxToolPaperSettingsDialog.activateProfile("system:xizheng");
  assert.ok(harness.calls.some((item) => item.path === "/v1/paper/profiles/select" && item.body.profile_id === "system:xizheng"));
  assert.equal(harness.storageValues.get("docxtool_wps_paper_profile_id_v1"), "system:xizheng");
  await harness.context.window.DocxToolPaperSettingsDialog.selectProfile("paper_custom");
  await harness.context.window.DocxToolPaperSettingsDialog.saveAndApply();
  assert.ok(harness.calls.some((item) => item.path === "/v1/paper/profiles/update"));
  assert.ok(harness.calls.some((item) => item.path === "/v1/paper/profiles/select" && item.body.profile_id === "paper_custom"));
  assert.equal(harness.storageValues.get("docxtool_wps_paper_profile_id_v1"), "paper_custom");
});

const profileKey = "docxtool_wps_paper_profile_id_v1";
const revisionKey = "docxtool_wps_paper_profile_revision_v1";

async function activeSettings(options) {
  const harness = makeHarness(options);
  await harness.flush();
  const dialog = harness.context.window.DocxToolPaperSettingsDialog;
  harness.elements.get("paper_profile_name").value = "当前论文模板";
  await dialog.saveAndApply();
  return { harness, dialog };
}

test("saving the active paper profile refreshes only its revision for a reopened dialog and TaskPane", async () => {
  const pane = makeTaskpaneHarness({ host_ready: true, status: "READY", updated_at: "1" });
  await pane.flushAsync();
  const { harness, dialog } = await activeSettings({ Application: { PluginStorage: pane.storage } });
  assert.equal(pane.storage.getItem(revisionKey), "1");
  const writes = pane.storage.setCalls.length;
  harness.elements.get("paper_profile_name").value = "更新后的论文模板";
  const saved = await dialog.saveProfile();
  assert.equal(saved.revision, 2);
  assert.deepEqual(pane.storage.setCalls.slice(writes), [revisionKey]);
  assert.equal(harness.calls.filter(({ path }) => path.endsWith("/select")).length, 1);
  dialog.closeWindow();
  const reopened = makeHarness(harness.context);
  await reopened.flush();
  assert.equal(reopened.elements.get("paper_profile_name").value, saved.name);
  assert.equal(reopened.context.Application.PluginStorage.getItem(revisionKey), "2");
  pane.click("paper_mode_tab");
  await pane.flushAsync();
  pane.click("paper_preview");
  await pane.flushAsync();
  const request = pane.commandRequests.find(({ command }) => command === "paper_preview");
  assert.equal(request.paper_profile_id, saved.profile_id);
  assert.equal(request.paper_profile_revision, saved.revision);
});

test("saving a non-active profile does not activate it or replace the active revision", async () => {
  const { harness, dialog } = await activeSettings();
  await dialog.activateProfile("system:xizheng");
  await dialog.selectProfile("paper_custom");
  const before = new Map(harness.storageValues);
  const saved = await dialog.saveProfile();
  assert.equal(saved.revision, 2);
  assert.deepEqual(harness.storageValues, before);
  assert.equal(harness.calls.filter(({ path }) => path.endsWith("/select")).length, 2);
});

test("a delayed save cannot overwrite another window's new selection or newer revision", async () => {
  for (const [id, revision] of [["system:xizheng", "0"], ["paper_custom", "3"]]) {
    const { harness, dialog } = await activeSettings();
    const pending = dialog.saveProfile();
    harness.storageValues.set(profileKey, id);
    harness.storageValues.set(revisionKey, revision);
    assert.equal((await pending).revision, 2);
    assert.equal(harness.storageValues.get(profileKey), id);
    assert.equal(harness.storageValues.get(revisionKey), revision);
  }
});

test("an outdated dialog cannot advance or roll back the active revision on a save conflict", async () => {
  const { harness, dialog } = await activeSettings();
  const other = makeHarness(harness.context);
  await other.flush();
  const saved = await dialog.saveProfile();
  await assert.rejects(other.context.window.DocxToolPaperSettingsDialog.saveProfile(), /PAPER_PROFILE_REVISION_CONFLICT/);
  assert.equal(harness.storageValues.get(profileKey), saved.profile_id);
  assert.equal(harness.storageValues.get(revisionKey), String(saved.revision));
});

test("a revision storage failure reports that the profile is already saved and allows reselecting it", async () => {
  const { harness, dialog } = await activeSettings();
  const storage = harness.context.Application.PluginStorage;
  const setItem = storage.setItem;
  storage.setItem = () => { throw new Error("STORAGE_SET_FAILED"); };
  const saved = await dialog.saveProfile();
  assert.equal(saved.revision, 2);
  assert.match(harness.elements.get("paper_dialog_error").textContent, /已保存.*重新设为当前模板/);
  assert.match(harness.consoleWarnings.at(-1)[0], /paper\.profile\.selection\.persist\.failed/);
  storage.setItem = setItem;
  await dialog.activateProfile();
  assert.equal(harness.storageValues.get(revisionKey), "2");
  assert.equal(harness.elements.get("paper_dialog_error").textContent, "");
  assert.equal(harness.calls.filter(({ path }) => path.endsWith("/update")).length, 1);
});

test("paper settings lists real nodes, shows inherited values, and writes per-node overrides", async () => {
  const formatConfig = {
    template_id: "xizheng",
    name: "文科类通用格式",
    version: "1.0",
    global_settings: {
      page_size: "A4",
      orientation: "纵向",
      margin_top: "2.5cm",
      margin_bottom: "2.5cm",
      margin_left: "3cm",
      margin_right: "3cm",
      western_font: "Times New Roman",
      digit_font: "Times New Roman",
      formula_font: "Cambria Math",
      header_distance: "1.5cm",
      footer_distance: "1.5cm",
      page_number_font: "Times New Roman",
      page_number_font_size: "五号",
      page_number_alignment: "居中",
      header: { enabled: true, odd_text: "{title}", even_text: "{school}", font: "宋体", font_size: "小五", odd_alignment: "右对齐", even_alignment: "左对齐", first_page: false, even_odd: true },
    },
    style_rules: {
      "正文_段落": {
        module: "正文",
        properties: { font: "宋体", font_size: "小四", bold: false, alignment: "两端对齐", first_line_indent: "2字符", line_spacing: 1.5, space_before: "0磅", space_after: "0磅" },
      },
      "引用段落": { module: "正文", inherit: "正文_段落" },
      "参考文献_条目": {
        module: "参考文献",
        properties: { font_size: "五号" },
        extra: { hanging_indent: "22.1磅" },
      },
    },
    flow_rules: [],
    heading_rules: [],
  };
  const harness = makeHarness({ formatConfig });
  await harness.flush();

  assert.doesNotMatch(source, /default_line_spacing|default_space_before|default_space_after/);
  assert.doesNotMatch(source, /ensureRule|目录_四级标题/);
  assert.doesNotMatch(html, /default_line_spacing|default_space_before|default_space_after|目录_四级标题/);

  const nav = harness.elements.get("paper_section_nav");
  assert.equal(nav.children.some((button) => button.textContent === "页眉页脚"), false);
  assert.match(harness.elements.get("paper_editor_note").textContent, /页眉、页脚和页码/);
  assert.deepEqual(
    harness.elements.get("paper_page_settings").children.map((group) => group.dataset.group),
    ["layout", "fonts", "header", "footer"],
  );
  const body = nav.children.find((button) => button.textContent === "正文与标题");
  assert.ok(body);
  body.listeners.get("click")();

  const table = harness.elements.get("paper_style_table").children[0].children[0];
  const head = table.children[0].children[0];
  const bodyRows = table.children[1].children;
  assert.deepEqual(bodyRows.map((row) => row.children[0].textContent), ["正文_段落", "引用段落"]);
  const fontIndex = head.children.findIndex((cell) => cell.textContent === "字体");
  const fontSizeIndex = head.children.findIndex((cell) => cell.textContent === "字号");
  const quotation = bodyRows.find((row) => row.children[0].textContent === "引用段落");
  const font = quotation.children[fontIndex].children[0];
  const fontSize = quotation.children[fontSizeIndex].children[0];
  assert.equal(font.tagName, "SELECT");
  assert.equal(fontSize.tagName, "SELECT");
  assert.equal(fontSize.value, "小四");
  fontSize.value = "五号";
  fontSize.listeners.get("change")();

  const collected = harness.context.window.DocxToolPaperSettingsDialog.collectConfig();
  assert.equal(collected.style_rules["引用段落"].properties.font_size, "五号");
  assert.equal(Object.hasOwn(collected.style_rules["引用段落"], "extra"), false);
});

test("paper settings uses one-based outline levels and preserves selected values", async () => {
  const formatConfig = {
    template_id: "xizheng",
    name: "文科类通用格式",
    version: "1.0",
    global_settings: {},
    style_rules: {
      "一级标题": { module: "标题", properties: { outline_level: 1 } },
      "二级标题": { module: "标题", properties: { outline_level: 2 } },
      "四级标题": { module: "标题", properties: { outline_level: 4 } },
    },
    flow_rules: [],
    heading_rules: [],
  };
  const harness = makeHarness({ formatConfig });
  await harness.flush();
  harness.elements.get("paper_section_nav").children.find((button) => button.textContent === "正文与标题").listeners.get("click")();

  const table = harness.elements.get("paper_style_table").children[0].children[0];
  const head = table.children[0].children[0];
  const outlineIndex = head.children.findIndex((cell) => cell.textContent === "大纲级别");
  const rows = table.children[1].children;
  assert.deepEqual(rows.map((row) => row.children[outlineIndex].children[0].value), ["1", "2", "4"]);

  const levelOne = rows[0].children[outlineIndex].children[0];
  levelOne.value = "9";
  levelOne.listeners.get("change")();
  const collected = harness.context.window.DocxToolPaperSettingsDialog.collectConfig();
  assert.equal(collected.style_rules["一级标题"].properties.outline_level, 9);
});

test("restore default resets only the viewed draft to its system-template baseline", async () => {
  const harness = makeHarness({ templateId: "science_general", systemName: "通用模板" });
  await harness.flush();
  await harness.context.window.DocxToolPaperSettingsDialog.restoreDefault();
  assert.ok(harness.calls.some((item) => item.path === "/v1/paper/profiles/detail"));
  assert.equal(harness.calls.some((item) => item.path === "/v1/paper/profiles/select"), false);
  assert.equal(harness.elements.get("paper_profile_select").value, "system:science_general");
});

test("cancel closes without persisting a browsed or edited draft", async () => {
  const harness = makeHarness();
  await harness.flush();
  await harness.context.window.DocxToolPaperSettingsDialog.newProfile();
  harness.elements.get("paper_profile_name").value = "未保存模板";
  const callCount = harness.calls.length;

  harness.context.window.DocxToolPaperSettingsDialog.closeWindow();

  assert.equal(
    harness.calls.slice(callCount).some((item) =>
      ["/v1/paper/profiles/create", "/v1/paper/profiles/update", "/v1/paper/profiles/select"].includes(item.path)
    ),
    false,
  );
});
