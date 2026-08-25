import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";
import vm from "node:vm";

const source = await readFile(new URL("../../paper/paper-format-settings.js", import.meta.url), "utf8");
const html = await readFile(new URL("../../paper/paper-format-settings.html", import.meta.url), "utf8");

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
    "paper_settings_cancel", "paper_page_settings", "paper_profile_lock",
    "paper_template_meta", "paper_profile_activate", "paper_section_nav", "paper_editor_panel",
    "paper_editor_title", "paper_editor_note", "paper_editor_lock", "paper_node_picker",
    "paper_header_settings", "paper_node_properties",
  ];
  const elements = new Map(ids.map((id) => [id, element(id)]));
  const calls = [];
  const storageValues = new Map();
  const templateId = options.templateId || "xizheng";
  const system = {
    profile_id: "system:" + templateId, name: options.systemName || "西政模板", is_system: true, template_id: templateId,
    version: "1.0", revision: 0, format_config: options.formatConfig || { template_id: templateId, name: "西政模板", version: "1.0", global_settings: {}, style_rules: {}, flow_rules: [], heading_rules: [] },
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
    if (path === "/v1/log") return response({});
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
      active = custom;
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
    fetch,
    URL,
    JSON,
    Error,
    Object,
    Set,
    Date,
    String,
    Number,
    console: { log() {}, warn() {}, error() {} },
    window: { Application: { PluginStorage: { getItem(key) { return storageValues.get(key) || ""; }, setItem(key, value) { storageValues.set(key, String(value)); } } }, close() {} },
  };
  vm.runInNewContext(source, context, { filename: "paper-format-settings.js" });
  return { context, elements, calls, storageValues, async flush() { for (let i = 0; i < 100; i += 1) await Promise.resolve(); } };
}

test("paper settings can save a system draft as a custom profile and persist selection", async () => {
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
  assert.equal(harness.storageValues.get("docxtool_wps_paper_profile_id_v1"), "paper_custom");
  await harness.context.window.DocxToolPaperSettingsDialog.selectProfile("system:xizheng");
  assert.equal(harness.calls.some((item) => item.path === "/v1/paper/profiles/select" && item.body.profile_id === "system:xizheng"), false);
  assert.equal(harness.storageValues.get("docxtool_wps_paper_profile_id_v1"), "paper_custom");
  await harness.context.window.DocxToolPaperSettingsDialog.activateProfile("system:xizheng");
  assert.ok(harness.calls.some((item) => item.path === "/v1/paper/profiles/select" && item.body.profile_id === "system:xizheng"));
  assert.equal(harness.storageValues.get("docxtool_wps_paper_profile_id_v1"), "system:xizheng");
});

test("paper settings only renders real nodes and writes hanging indent to extra", async () => {
  const formatConfig = {
    template_id: "xizheng",
    name: "西政模板",
    version: "1.0",
    global_settings: {
      page_size: "A4",
      orientation: "纵向",
      margin_top: "2.5cm",
      margin_bottom: "2.5cm",
      margin_left: "3cm",
      margin_right: "3cm",
      header: { enabled: true, odd_text: "{title}", even_text: "{school}", font: "宋体", font_size: "小五", odd_alignment: "右对齐", even_alignment: "左对齐", first_page: false, even_odd: true },
    },
    style_rules: {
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
  const references = nav.children.find((button) => button.textContent === "参考文献");
  assert.ok(references);
  references.listeners.get("click")();

  const properties = harness.elements.get("paper_node_properties");
  const hanging = properties.children.find((field) => field.children[0]?.textContent === "悬挂缩进");
  assert.ok(hanging);
  const unitWrapper = hanging.children[1].children[0];
  const amount = unitWrapper.children[0];
  amount.value = "30";
  amount.listeners.get("input")();

  const collected = harness.context.window.DocxToolPaperSettingsDialog.collectConfig();
  assert.equal(collected.style_rules["参考文献_条目"].extra.hanging_indent, "30磅");
  assert.equal(Object.hasOwn(collected.style_rules["参考文献_条目"].properties, "hanging_indent"), false);
});

test("restore default selects the viewed template's system profile", async () => {
  const harness = makeHarness({ templateId: "science_general", systemName: "通用模板" });
  await harness.flush();
  await harness.context.window.DocxToolPaperSettingsDialog.restoreDefault();
  assert.ok(harness.calls.some((item) => item.path === "/v1/paper/profiles/select" && item.body.profile_id === "system:science_general"));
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
