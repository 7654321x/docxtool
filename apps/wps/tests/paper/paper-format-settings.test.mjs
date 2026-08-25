import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";
import vm from "node:vm";

const source = await readFile(new URL("../../paper/paper-format-settings.js", import.meta.url), "utf8");

function element(id) {
  return {
    id,
    value: "",
    textContent: "",
    placeholder: "",
    disabled: false,
    checked: false,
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

function makeHarness() {
  const ids = [
    "dialog_close", "paper_dialog_error", "paper_profile_select", "paper_profile_name",
    "paper_profile_new", "paper_profile_default", "paper_profile_delete", "paper_settings_save",
    "paper_settings_cancel", "paper_page_settings", "paper_style_rows", "paper_profile_lock",
    "paper_template_meta",
  ];
  const elements = new Map(ids.map((id) => [id, element(id)]));
  const calls = [];
  const storageValues = new Map();
  const system = {
    profile_id: "system:xizheng", name: "西政模板", is_system: true, template_id: "xizheng",
    version: "1.0", revision: 0, format_config: { template_id: "xizheng", name: "西政模板", version: "1.0", global_settings: {}, style_rules: {}, flow_rules: [], heading_rules: [] },
  };
  let custom = null;
  let active = system;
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
  name.value = "我的论文模板";
  await harness.context.window.DocxToolPaperSettingsDialog.saveProfile();
  const create = harness.calls.find((item) => item.path === "/v1/paper/profiles/create");
  assert.equal(create.body.name, "我的论文模板");
  assert.equal(harness.storageValues.get("docxtool_wps_paper_profile_id_v1"), "paper_custom");
  await harness.context.window.DocxToolPaperSettingsDialog.selectProfile("system:xizheng");
  assert.ok(harness.calls.some((item) => item.path === "/v1/paper/profiles/select" && item.body.profile_id === "system:xizheng"));
  assert.equal(harness.storageValues.get("docxtool_wps_paper_profile_id_v1"), "system:xizheng");
});
