import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";
import vm from "node:vm";

const root = new URL("../../src/apps/wps/", import.meta.url);
const configSource = await readFile(new URL("format-config.js", root), "utf8");
const htmlSource = await readFile(new URL("format-settings.html", root), "utf8");
const dialogSource = await readFile(new URL("official-format-settings-adapter.js", root), "utf8");
const bootstrapSource = await readFile(new URL("format-settings.js", root), "utf8");
const canonicalHtml = await readFile(new URL("official-format-settings-ui.html", root), "utf8");
const canonicalCss = await readFile(new URL("official-format-settings-ui.css", root), "utf8");
const coreSource = await readFile(new URL("official-format-settings-ui.js", root), "utf8");
const webCoreSource = await readFile(new URL("../../frontend/site/assets/official-format-settings-core.js", root), "utf8");
const webCanonicalHtml = await readFile(new URL("../../frontend/site/assets/official-format-settings.html", root), "utf8");
const webHtml = await readFile(new URL("../../frontend/site/format.html", root), "utf8");

function makeStorage() {
  const values = new Map();
  return {
    getItem(key) { return values.get(key) ?? ""; },
    setItem(key, value) { values.set(key, String(value)); },
  };
}

function validConfig() {
  return {
    styles: [
      { name: "主标题" }, { name: "一级标题" }, { name: "二级标题" },
      { name: "三级标题" }, { name: "四级标题" }, { name: "正文" },
    ],
    page: {},
  };
}

function dialogConfig() {
  return {
    styles: [
      { name: "主标题", font: "方正小标宋简体", size: "二号", bold: false, pattern: "", indent: 0, align: "居中" },
      { name: "一级标题", font: "黑体", size: "三号", bold: false, pattern: "{a}、", indent: 2, align: "左对齐" },
      { name: "二级标题", font: "楷体_GB2312", size: "三号", bold: true, pattern: "（{b}）", indent: 2, align: "左对齐" },
      { name: "三级标题", font: "仿宋_GB2312", size: "三号", bold: true, pattern: "{c}.", indent: 2, align: "左对齐" },
      { name: "四级标题", font: "仿宋_GB2312", size: "三号", bold: false, pattern: "（{d}）", indent: 2, align: "左对齐" },
      { name: "正文", font: "仿宋_GB2312", size: "三号", bold: false, pattern: "", indent: 2, align: "两端对齐" },
      { name: "数字", font: "Times New Roman", bold: false },
      { name: "字母", font: "Times New Roman", bold: false },
      { name: "页码设置", font: "宋体", size: "四号", pattern: "— 1 —", align: "奇右|偶左" },
    ],
    page: {
      width_cm: 21, height_cm: 29.7, margin_top_cm: 3.7, margin_bottom_cm: 3.5,
      margin_left_cm: 2.8, margin_right_cm: 2.6, line_spacing_pt: 28,
      lines_per_page: 22, chars_per_line: 28, grid_alignment: "文字对齐字符网络",
      space_before_line: 0, space_after_line: 0,
    },
    page_number: {
      enabled: true, font_name: "宋体", font_size_pt: 14,
      style: "dash", position: "outside",
    },
  };
}

function decodeHtml(value) {
  return String(value || "")
    .replaceAll("&quot;", '"').replaceAll("&#39;", "'")
    .replaceAll("&lt;", "<").replaceAll("&gt;", ">").replaceAll("&amp;", "&");
}

function makeElement(id, tagName = "div") {
  let innerHtml = "";
  const classes = new Set();
  const element = {
    id,
    tagName: tagName.toUpperCase(),
    value: "",
    textContent: "",
    disabled: false,
    readOnly: false,
    checked: false,
    hidden: false,
    children: [],
    dataset: {},
    listeners: new Map(),
    classList: {
      add(...names) { names.forEach((name) => classes.add(name)); },
      remove(...names) { names.forEach((name) => classes.delete(name)); },
      contains(name) { return classes.has(name); },
      toggle(name, force) {
        const enabled = force === undefined ? !classes.has(name) : Boolean(force);
        if (enabled) classes.add(name); else classes.delete(name);
        return enabled;
      },
    },
    addEventListener(name, callback) { this.listeners.set(name, callback); },
    dispatch(name) { this.listeners.get(name)?.({ target: this }); },
    appendChild(child) { child.parentElement = this; this.children.push(child); return child; },
    replaceChildren(...children) {
      this.children = [];
      children.forEach((child) => this.appendChild(child));
    },
    setAttribute(name, value) { this[name] = String(value); },
    getAttribute(name) { return this[name] ?? null; },
    removeAttribute(name) { delete this[name]; },
    focus() { this.focused = true; },
    closest(selector) {
      let current = this;
      while (current) {
        if (selector === ".style-card-row" && current.classList?.contains("style-card-row")) return current;
        current = current.parentElement;
      }
      return null;
    },
    querySelector(selector) { return this.querySelectorAll(selector)[0] || null; },
    querySelectorAll(selector) {
      const field = String(selector).match(/^\[data-field="([^"]+)"\]$/);
      const index = String(selector).match(/^\[data-index="([^"]+)"\]$/);
      const className = String(selector).match(/^\.([A-Za-z0-9_-]+)$/);
      const matches = (item) => Boolean(item && (
        (field && item.dataset?.field === field[1])
        || (index && item.dataset?.index === index[1])
        || (className && item.classList?.contains(className[1]))
      ));
      const found = [];
      const visit = (items) => {
        for (const item of items || []) {
          if (matches(item)) found.push(item);
          visit(item.children);
        }
      };
      visit(this.children);
      return found;
    },
  };
  Object.defineProperty(element, "innerHTML", {
    get() { return innerHtml; },
    set(value) {
      innerHtml = String(value);
      if (element.tagName === "SELECT") {
        const options = [...innerHtml.matchAll(/<option(?:\s+value="([^"]*)")?([^>]*)>([\s\S]*?)<\/option>/g)]
          .map((match) => {
            const option = makeElement("option", "option");
            option.value = decodeHtml(match[1] ?? match[3].replace(/<[^>]+>/g, ""));
            option.textContent = decodeHtml(match[3].replace(/<[^>]+>/g, ""));
            option.selected = /\bselected\b/.test(match[2]);
            return option;
          });
        element.replaceChildren(...options);
        const selected = options.find((option) => option.selected);
        if (selected) element.value = selected.value;
      }
      if (element.id === "styleMatrixBody") {
        const starts = [...innerHtml.matchAll(/<div class="style-card-row" data-key="([^"]+)">/g)];
        const defaults = [
          ["主标题", "方正小标宋简体", "二号", false, "无样式", "0字符", "居中"],
          ["一级标题", "黑体", "三号", false, "一、", "2字符", "左对齐"],
          ["二级标题", "楷体_GB2312", "三号", true, "（一）", "2字符", "左对齐"],
          ["三级标题", "仿宋_GB2312", "三号", true, "1.", "2字符", "左对齐"],
          ["四级标题", "仿宋_GB2312", "三号", false, "(1)", "2字符", "左对齐"],
          ["正文", "仿宋_GB2312", "三号", false, "无样式", "2字符", "两端对齐"],
        ];
        const rows = starts.map((match, index) => {
          const end = starts[index + 1]?.index ?? innerHtml.length;
          const chunk = innerHtml.slice(match.index, end);
          const row = makeElement(`style-row-${index}`);
          row.dataset.key = decodeHtml(match[1]);
          row.dataset.index = String(index);
          row.classList.add("style-card-row");
          const title = makeElement(`style-title-${index}`);
          title.classList.add("style-card-title");
          title.textContent = decodeHtml(chunk.match(/class="style-card-title">([^<]*)</)?.[1] || defaults[index][0]);
          row.appendChild(title);
          const values = { font: defaults[index][1], size: defaults[index][2], pattern: defaults[index][4], indent: defaults[index][5], align: defaults[index][6] };
          for (const [field, fieldValue] of Object.entries(values)) {
            const input = makeElement(`${field}-${index}`, field === "pattern" ? "input" : "select");
            input.dataset.field = field;
            input.value = fieldValue;
            row.appendChild(input);
          }
          const bold = makeElement(`bold-${index}`, "input");
          bold.dataset.field = "bold";
          bold.checked = /data-field="bold"\s+checked/.test(chunk);
          row.appendChild(bold);
          const numberType = makeElement(`number-type-${index}`, "output");
          numberType.dataset.field = "numberType";
          numberType.textContent = decodeHtml(chunk.match(/<output[^>]*data-field="numberType"[^>]*>([^<]*)<\/output>/)?.[1] || "");
          row.appendChild(numberType);
          return row;
        });
        element.replaceChildren(...rows);
      }
      if (typeof element.onMarkup === "function") element.onMarkup(innerHtml);
    },
  });
  return element;
}

function makeDialogHarness({ activeCustom = false, profileConfig = dialogConfig(), confirmResult = true, coreOnly = false, webCore = false, failRoute = "", failCode = "WPS_FORMAT_PROFILE_NAME_CONFLICT", ribbonQuery = "", failLog = "" } = {}) {
  const elements = new Map();
  const actions = new Map();
  const actionNodes = new Map();
  const consoleLines = [];
  const mount = makeElement("officialSettingsMount", "main");
  elements.set(mount.id, mount);
  function registerMarkup(markup) {
    for (const match of markup.matchAll(/<([a-z0-9]+)[^>]*\sid="([^"]+)"([^>]*)>/gi)) {
      const [, tagName, id, attributes] = match;
      if (elements.has(id)) continue;
      const item = makeElement(id, tagName);
      item.checked = /\schecked(?:\s|>|$)/.test(attributes);
      item.disabled = /\sdisabled(?:\s|>|$)/.test(attributes);
      item.hidden = /\shidden(?:\s|>|$)/.test(attributes);
      item.value = decodeHtml(attributes.match(/\svalue="([^"]*)"/)?.[1] || "");
      item.onMarkup = registerMarkup;
      elements.set(id, item);
    }
    for (const match of markup.matchAll(/<([a-z0-9]+)[^>]*\sdata-action="([^"]+)"[^>]*>/gi)) {
      const action = match[2];
      const id = match[0].match(/\bid="([^"]+)"/)?.[1];
      const item = (id && elements.get(id)) || makeElement(`action_${action}`, match[1]);
      item.hidden = /\shidden(?:\s|>)/.test(match[0]);
      item.disabled = /\sdisabled(?:\s|>)/.test(match[0]);
      if (!actions.has(action)) actions.set(action, item);
      if (!actionNodes.has(action)) actionNodes.set(action, []);
      actionNodes.get(action).push(item);
    }
    for (const [sectionId, fieldIds] of Object.entries({
      settingGlobal: ["marginTop", "pageSize", "numberFont", "letterFont", "superscriptFont"],
      settingFeatures: ["punctuationEnabled", "pageNumberEnabled"],
    })) {
      const section = elements.get(sectionId);
      if (section) {
        section.querySelectorAll = (selector) =>
          selector === "input, select, textarea, button" ? fieldIds.map((id) => elements.get(id)).filter(Boolean) : [];
      }
    }
    for (const sectionId of ["settingTitles", "settingFrontMatter", "settingSpecial", "settingAttachments", "settingSignatures"]) {
      const hostId = `style-host-${sectionId}`;
      if (!elements.has(hostId)) {
        const host = makeElement(hostId);
        host.dataset.styleSection = sectionId;
        host.onMarkup = registerMarkup;
        elements.set(hostId, host);
      }
    }
  }
  mount.onMarkup = registerMarkup;
  const calls = [];
  let closed = false;
  const clone = (value) => JSON.parse(JSON.stringify(value));
  const builtinSystemConfig = activeCustom ? dialogConfig() : clone(profileConfig);
  const system = {
    profile_id: "system:default", name: "系统默认", is_system: true,
    revision: 0, config_version: "config-1", format_config: clone(builtinSystemConfig),
  };
  let custom = {
    profile_id: "fmt_existing", name: "已有模板", is_system: false,
    revision: 1, config_version: "config-1", format_config: activeCustom ? clone(profileConfig) : dialogConfig(),
  };
  let active = activeCustom ? custom : system;
  function responseData() {
    return {
      profiles: [clone(system), ...(custom ? [{ ...clone(custom), format_config: undefined }] : [])],
      active_profile_id: active.profile_id,
      active_profile: clone(active),
    };
  }
  function response(payload, ok = true) {
    return { ok, status: ok ? 200 : 400, json: async () => payload };
  }
  async function fetch(url, options = {}) {
    const rawUrl = String(url);
    if (rawUrl === "./official-format-settings-ui.html") {
      return { ok: true, status: 200, text: async () => canonicalHtml };
    }
    if (rawUrl === "./runtime/config") {
      return response({ controlBaseUrl: "http://127.0.0.1:9527", sessionToken: "token" });
    }
    const parsed = new URL(rawUrl);
    const path = parsed.pathname;
    const body = options.body ? JSON.parse(options.body) : {};
    if (path === "/v1/log") {
      if (failLog === "transport") throw new TypeError("private-token-url");
      if (failLog === "http") return { ok: false, status: 503 };
      return response({ ok: true });
    }
    calls.push({ path, body, method: options.method || "GET", cache: options.cache });
    if (path === failRoute) return response({ ok: false, error_code: failCode }, false);
    if (path === "/v1/bridge/command") return response({ ok: true, data: { request_id: body.request_id } });
    if (path === "/v1/format/profiles") return response({ ok: true, data: responseData() });
    if (path === "/v1/format/profiles/detail") {
      const id = parsed.searchParams.get("profile_id");
      const profile = id === "system:default" ? system : custom;
      return response({ ok: true, data: { profile: clone(profile) } });
    }
    if (path === "/v1/format/profiles/create") {
      custom = {
        profile_id: "fmt_created", name: body.name, is_system: false,
        revision: 1, config_version: "config-1", format_config: clone(body.format_config),
      };
      active = custom;
      return response({ ok: true, data: responseData() });
    }
    if (path === "/v1/format/profiles/update") {
      if (body.profile_id === "system:default") {
        system.format_config = clone(body.format_config);
        system.revision += 1;
        active = system;
      } else {
        custom = { ...custom, name: body.name, revision: custom.revision + 1, format_config: clone(body.format_config) };
        active = custom;
      }
      return response({ ok: true, data: responseData() });
    }
    if (path === "/v1/format/profiles/delete") {
      custom = null;
      active = system;
      return response({ ok: true, data: responseData() });
    }
    if (path === "/v1/format/profiles/select") {
      active = body.profile_id === "system:default" ? system : custom;
      return response({ ok: true, data: responseData() });
    }
    if (path === "/v1/format/profiles/system-letterhead/save") {
      system.format_config.letterhead = clone(body.letterhead);
      active = system;
      return response({ ok: true, data: responseData() });
    }
    if (path === "/v1/format/profiles/system-letterhead/reset") {
      system.format_config.letterhead = clone(builtinSystemConfig.letterhead);
      return response({ ok: true, data: { profile: clone(system) } });
    }
    if (path === "/v1/format/profiles/system/reset") {
      system.format_config = clone(builtinSystemConfig);
      system.revision = 0;
      active = system;
      return response({ ok: true, data: { profile: clone(system) } });
    }
    throw new Error(`UNEXPECTED_FORMAT_ROUTE:${path}`);
  }
  const document = {
    getElementById(id) { return elements.get(id) || null; },
    createElement(tagName) { return makeElement(tagName); },
    querySelector(selector) {
      const match = String(selector).match(/\[data-action="([^"]+)"\]/);
      if (match) return actions.get(match[1]) || null;
      const styleHost = String(selector).match(/^\[data-style-section="([^"]+)"\]$/);
      if (styleHost) return elements.get(`style-host-${styleHost[1]}`) || null;
      if (selector === ".settings-workspace") return elements.get("officialSettingsMount") || null;
      if (selector === ".official-editor-scroll") return elements.get("officialEditorScroll") || null;
      return null;
    },
    querySelectorAll(selector) {
      if (selector === '[data-action="cancel"]') return actionNodes.get("cancel") || [];
      if (selector === '[data-official-section]') {
        return ["settingGlobal", "settingFrontMatter", "settingTitles", "settingSpecial", "settingAttachments", "settingSignatures", "settingFeatures"]
          .map((id) => elements.get(id)).filter(Boolean);
      }
      return [];
    },
  };
  let localStorageReads = 0;
  const context = {
    document,
    fetch,
    URL,
    URLSearchParams,
    location: { search: ribbonQuery },
    JSON,
    Error,
    Object,
    Number,
    String,
    Set,
    Array,
    TextEncoder,
    btoa(value) { return Buffer.from(value, "binary").toString("base64"); },
    structuredClone,
    AbortController,
    setTimeout,
    clearTimeout,
    console: { log() {}, info() {}, warn(...args) { consoleLines.push(args); }, error(...args) { consoleLines.push(args); } },
    confirm() { return confirmResult; },
    close() { closed = true; },
  };
  Object.defineProperty(context, "localStorage", {
    get() { localStorageReads += 1; throw new Error("LOCAL_STORAGE_MUST_NOT_BE_USED"); },
  });
  context.window = context;
  if (coreOnly) registerMarkup(webCore ? webCanonicalHtml : canonicalHtml);
  else vm.runInNewContext(configSource, context, { filename: "format-config.js" });
  vm.runInNewContext(webCore ? webCoreSource : coreSource, context, { filename: "official-format-settings-core.js" });
  if (!coreOnly) {
    vm.runInNewContext(dialogSource, context, { filename: "official-format-settings-wps-adapter.js" });
    vm.runInNewContext(bootstrapSource, context, { filename: "format-settings.js" });
  }
  return {
    calls,
    context,
    elements,
    actions,
    actionNodes,
    get localStorageReads() { return localStorageReads; },
    consoleLines,
    get closed() { return closed; },
    async flush(turns = 20) {
      if (!this.started) {
        this.started = true;
        mount.innerHTML = canonicalHtml;
        await context.DocxToolOfficialSettingsWpsAdapter.initialize();
      }
      for (let index = 0; index < turns; index += 1) await Promise.resolve();
    },
  };
}

test("official settings reports log delivery failures without blocking initialization", async () => {
  for (const [failLog, field, expected] of [["transport", "error_type", "TypeError"], ["http", "http_status", 503]]) {
    const harness = makeDialogHarness({ failLog });
    await harness.flush();
    const line = harness.consoleLines.find(args => args[0].includes("log.transport.failed"));
    assert.ok(line);
    assert.equal(line[1][field], expected);
    assert.doesNotMatch(JSON.stringify(line), /private-token-url/);
    assert.equal(harness.elements.get("wpsDialogError").textContent, "");
  }
});

test("WPS table dimensions use the same responsive two-column layout", () => {
  const tableRow = canonicalHtml.match(/<div class="table-dimensions-grid">([\s\S]*?)<\/div>\s*<\/div>\s*<\/section>/);
  assert.ok(tableRow, "table width and cell margin should be adjacent in one row");
  assert.match(tableRow[1], /<label for="tableWidthPct">表格宽度<\/label>/);
  assert.match(tableRow[1], /<label for="tableCellMarginCm">单元格内边距<\/label>/);
  assert.match(canonicalCss, /\.official-settings-root \.table-dimensions-grid\s*\{[^}]*grid-template-columns:repeat\(2,minmax\(0,1fr\)\)/s);
  assert.match(canonicalCss, /@media\s*\(max-width:620px\)\s*\{[^}]*body\[data-host="wps"\] \.official-settings-root \.table-dimensions-grid\s*\{[^}]*grid-template-columns:minmax\(0,1fr\)/s);
});

test("format settings WPS page loads WPS-owned presentation assets", () => {
  assert.match(htmlSource, /officialSettingsMount/);
  assert.match(htmlSource, /official-format-settings-ui\.css\?v=24/);
  assert.match(htmlSource, /official-format-settings-adapter\.js\?v=16/);
  assert.match(htmlSource, /official-format-settings-ui\.js\?v=23/);
  assert.match(htmlSource, /format-settings\.js\?v=10/);
  assert.doesNotMatch(htmlSource, /shared\/official-format-settings/);
  assert.match(htmlSource, /officialSettingsMount" class="official-settings-root"/);
  assert.match(webHtml, /officialSettingsView" class="official-settings-root"/);
  assert.match(canonicalHtml, /data-action="create-template">＋ 添加模板<\/button>/);
  assert.doesNotMatch(canonicalHtml, /data-action="save-(?:new-)?template"/);
  assert.match(canonicalHtml, /id="wpsProfileDelete"[^>]*data-action="delete-template"[^>]*disabled/);
  assert.doesNotMatch(canonicalHtml.match(/<button id="wpsProfileDelete"[^>]*>/)?.[0] || "", /\shidden(?:\s|>)/);
  assert.match(canonicalHtml, /data-action="cancel-new-template"/);
  assert.doesNotMatch(dialogSource, /data-action="save-(?:new-)?template"/);
  assert.doesNotMatch(coreSource, /id:\'custom\',name:\'自定义设置\'/);
  assert.match(dialogSource, /DEFAULT_CUSTOM_TEMPLATE_NAME = "自定义设置"/);
  assert.match(dialogSource, /function nextCustomTemplateName\(\)/);
  assert.match(dialogSource, /suffix \+= 1/);
  assert.match(canonicalCss, /\.official-settings-root \.switch-card/);
  assert.match(canonicalCss, /\.official-settings-root \.official-editor-content/);
  assert.match(canonicalCss, /\.official-settings-root \.official-editor-scroll/);
  assert.match(canonicalCss, /\.official-settings-root \.settings-toc\s*\{[^}]*overflow-x:\s*hidden\s*!important/s);
  assert.match(canonicalCss, /\.official-settings-root \.settings-toc a\s*\{[^}]*box-sizing:\s*border-box\s*!important/s);
  for (const [id, number, label] of [
    ["settingGlobal", "01", "页面与全局"],
    ["settingFrontMatter", "02", "文首信息"],
    ["settingTitles", "03", "标题与正文"],
    ["settingSpecial", "04", "特殊段落"],
    ["settingAttachments", "05", "附件"],
    ["settingSignatures", "06", "落款"],
    ["settingFeatures", "07", "功能开关"],
  ]) {
    assert.match(canonicalHtml, new RegExp(`href="#${id}"><span>${number}<\\/span>${label}`));
  }
  assert.match(canonicalHtml, /id="settingLetterhead"/);
  assert.doesNotMatch(canonicalHtml, /id="settingLetterhead"[^>]*data-official-section/);
  const frontMatterStart = canonicalHtml.indexOf('id="settingFrontMatter"');
  const titlesStart = canonicalHtml.indexOf('id="settingTitles"');
  const letterheadStart = canonicalHtml.indexOf('id="settingLetterhead"');
  const frontMatterEnd = canonicalHtml.indexOf("</section>", frontMatterStart);
  assert.ok(frontMatterStart < titlesStart);
  assert.ok(frontMatterStart < letterheadStart && letterheadStart < frontMatterEnd);
  assert.doesNotMatch(canonicalHtml, /id="officialSectionDescription"/);
  assert.match(canonicalHtml, /<h3 id="officialSectionTitle">页面与全局<\/h3>/);
  assert.doesNotMatch(canonicalHtml, /纸张、页边距、公文网格和段落间距。|统一页码字体、字号、样式与位置。|设置数字、英文字母和正文上标的字体与字号。/);
  assert.doesNotMatch(coreSource, /function styleDescription\(/);
  assert.match(coreSource, /description\.hidden=!meta\.description/);
  assert.match(canonicalHtml, /id="gridAlign"><option value="文字对齐字符网络">指定行和字符网格<\/option>/);
  assert.match(canonicalHtml, /<label for="lineSpacing">网格行距（磅）<\/label>/);
  assert.match(canonicalHtml, /class="line-spacing-input-row"><input id="lineSpacing"[^>]*><\/div>/);
  assert.match(canonicalCss, /\.line-spacing-input-row input\{\s*width:100%/);
  assert.match(canonicalCss, /body\[data-host="wps"\] \.official-settings-root \[hidden\]\s*,[\s\S]*?display:\s*none\s*!important/);
  assert.doesNotMatch(canonicalCss, /#officialSettingsView/);
  assert.equal([...canonicalHtml.matchAll(/id="wpsDialogError"/g)].length, 1);
  assert.match(canonicalHtml, /id="signatureCenterUnderDate"/);
  assert.doesNotMatch(dialogSource, /createElement\("p"\).*wpsDialogError|lifecycle\.innerHTML/);
});

test("Official Core initializes all 24 canonical style rows without Web globals", () => {
  const harness = makeDialogHarness({ coreOnly: true });
  const core = harness.context.DocxToolOfficialSettingsCore;

  assert.doesNotThrow(() => core.init());
  for (const id of ["marginTop", "numberFont", "pageSize", "superscriptFont"]) {
    assert.ok(harness.elements.get(id).children.length > 0, `${id} must contain options`);
  }
  assert.equal(harness.elements.get("lineSpacing").value, "28");
  const defaults = core.collect();
  assert.equal(defaults.styles.length, 24);
  assert.equal(defaults.styles[10].name, "主送对象");
  assert.match(coreSource, /key:'recipient',name:'主送对象'/);
  assert.match(webCoreSource, /key:'recipient',name:'主送对象'/);
  const legacyConfig = structuredClone(defaults);
  legacyConfig.styles[10].name = "称呼";
  core.apply(legacyConfig, false);
  assert.equal(core.collect().styles[10].name, "主送对象");
  assert.deepEqual(
    [defaults.styles[5].left_indent, defaults.styles[5].right_indent, defaults.styles[5].spacing_before, defaults.styles[5].spacing_after],
    [0, 0, 0, 0],
  );
  assert.equal(defaults.styles[17].left_indent, 2);
  assert.equal(defaults.styles[17].spacing_before, 1);
  assert.equal(defaults.styles[17].spacing_after, 0);
  assert.equal(defaults.styles[18].spacing_before, 0);
  assert.equal(defaults.styles[18].spacing_after, 0);
  assert.equal(Object.hasOwn(defaults.styles[17], "indent"), false);
  assert.equal(Object.hasOwn(defaults.styles[18], "indent"), false);
  assert.equal(Object.hasOwn(defaults.styles[22], "right_indent"), false);
  assert.equal(defaults.styles[23].right_indent, 4);
  assert.equal(harness.elements.get("letterheadEnabled").checked, false);
  assert.equal(harness.elements.get("letterheadFields").hidden, true);
  assert.equal(defaults.signature_block.mode, "with_seal");

  core.apply({ ...dialogConfig(), signature_block: { mode: "without_seal" } }, false);
  const applied = core.collect();
  assert.equal(applied.styles.length, 24);
  assert.equal(applied.styles[23].name, "落款日期");
  assert.equal(applied.signature_block.mode, "without_seal");
  core.reset();
  assert.equal(core.collect().signature_block.mode, "with_seal");
  assert.equal(harness.localStorageReads, 0);
});


test("Letterhead preflight distinguishes disabled, source recognition, incomplete and ready", () => {
  assert.match(canonicalHtml, /版头由顶部“添加版头”单独应用，一键排版不插入或替换版头/);
  assert.match(canonicalHtml, /当前文档未检测到版头时，用本模板预填单机关版头/);
  assert.doesNotMatch(canonicalHtml, /自动读取并重建|补齐已识别版头/);
  const harness = makeDialogHarness({ coreOnly: true });
  harness.context.DocxToolOfficialSettingsCore.init();
  const get = (id) => harness.elements.get(id);
  assert.equal(get("letterheadStatus").dataset.state, "off");
  get("letterheadEnabled").checked = true;
  harness.context.renderLetterhead();
  assert.equal(get("letterheadStatus").dataset.state, "auto");
  assert.match(get("letterheadStatus").textContent, /自动识别模式/);
  assert.equal(get("letterheadNumberPreview").value, "");
  assert.match(get("previewLetterheadMark").textContent, /源文档/);
  harness.context.updateLetterheadAgency("agency-1", "name", "测试机关");
  assert.equal(get("letterheadStatus").dataset.state, "review");
  assert.match(get("letterheadStatus").textContent, /机关代字/);
  get("letterheadAgencyCode").value = "测发";
  get("letterheadYear").value = "2026";
  get("letterheadSequence").value = "1";
  harness.context.renderLetterheadPreview();
  assert.equal(get("letterheadStatus").dataset.state, "ready");
  assert.match(get("letterheadNumberPreview").value, /测发〔2026〕1号/);
  get("letterheadSequence").value = "1000000";
  harness.context.renderLetterheadPreview();
  assert.equal(get("letterheadStatus").dataset.state, "review");
  assert.match(get("letterheadStatus").textContent, /999999/);
  get("letterheadSequence").value = "1";
  get("letterheadDirection").value = "upward";
  harness.context.renderLetterhead();
  assert.match(get("letterheadStatus").textContent, /签发人/);
  harness.context.updateLetterheadSigner("signer-1", "name", "测试签发人");
  assert.equal(get("letterheadStatus").dataset.state, "ready");
  assert.match(get("previewSigners").textContent, /测试签发人/);
  assert.equal(harness.context.DocxToolOfficialSettingsCore.collect().letterhead.document_number.sequence, 1);
  get("letterheadEnabled").checked = false;
  harness.context.renderLetterhead();
  assert.equal(get("letterheadStatus").dataset.state, "off");
});

test("Decimal line spacing input preserves legacy float config and rejects silent fallback", () => {
  const harness = makeDialogHarness({ coreOnly: true });
  const core = harness.context.DocxToolOfficialSettingsCore;
  core.init();
  const field = harness.elements.get("lineSpacing");
  assert.equal(field.value, "28");
  assert.equal(core.collect().page.line_spacing_pt, 28);
  assert.doesNotMatch(canonicalHtml, /lineSpacingPreset|line-spacing-presets|lineSpacingHint/);
  assert.doesNotMatch(coreSource, /LINE_SPACING_PRESETS|lineSpacingPreset|lineSpacingHint/);
  assert.doesNotMatch(canonicalCss, /line-spacing-presets|line-spacing-hint/);
  for (const option of ["26", "28", "28.05", "28.10", "28.15", "28.5", "28.8", "29.6", "30"]) {
    field.value = option;
    field.dispatch("input");
    assert.equal(core.collect().page.line_spacing_pt, Number(option));
  }
  core.apply({ ...dialogConfig(), page: { ...dialogConfig().page, line_spacing_pt: 28.8 } }, false);
  assert.equal(field.value, "28.8");
  assert.equal(core.collect().page.line_spacing_pt, 28.8);
  const legacy = dialogConfig();
  delete legacy.page.line_spacing_pt;
  legacy.page.line_spacing = "28.5磅";
  core.apply(legacy, false);
  assert.equal(field.value, "28.5");
  assert.equal(core.collect().page.line_spacing_pt, 28.5);
  field.value = "29.6";
  field.dispatch("input");
  for (const invalid of ["", "28.03", "28.08", "28.055", "28.88", "0", "201", "NaN"]) {
    field.value = invalid;
    field.dispatch("input");
    assert.equal(field["aria-invalid"], "true");
    assert.throws(() => core.collect(), /固定行距/);
  }
  field.value = "28.5";
  field.dispatch("input");
  assert.equal(field["aria-invalid"], "false");
  assert.equal(core.collect().page.line_spacing_pt, 28.5);
});

test("Web core and WPS core both round-trip manually entered decimal spacing", () => {
  for (const webCore of [false, true]) {
    const harness = makeDialogHarness({ coreOnly: true, webCore });
    const core = harness.context.DocxToolOfficialSettingsCore;
    core.init();
    core.apply({ ...dialogConfig(), page: { ...dialogConfig().page, line_spacing_pt: 29.6 } }, false);
    assert.equal(harness.elements.get("lineSpacing").value, "29.6");
    assert.equal(core.collect().page.line_spacing_pt, 29.6);
    harness.elements.get("lineSpacing").value = "28.5";
    harness.elements.get("lineSpacing").dispatch("input");
    assert.equal(core.collect().page.line_spacing_pt, 28.5);
    harness.elements.get("lineSpacing").value = "28.8";
    harness.elements.get("lineSpacing").dispatch("input");
    assert.equal(core.collect().page.line_spacing_pt, 28.8);
  }
});

test("Web and WPS preserve independent style line spacing and reject invalid values", () => {
  for (const webCore of [false, true]) {
    const harness = makeDialogHarness({ coreOnly: true, webCore });
    const core = harness.context.DocxToolOfficialSettingsCore;
    core.init();
    const input = dialogConfig();
    input.styles[0].line_spacing_pt = 36.55;
    input.styles[5].line_spacing_pt = 24.05;
    core.apply(input, false);
    const result = core.collect();
    assert.equal(result.styles[0].line_spacing_pt, 36.55);
    assert.equal(result.styles[5].line_spacing_pt, 24.05);
    assert.equal(result.styles[1].line_spacing_pt, null);
    const spacing = makeElement("style_body_lineSpacingPt", "input");
    spacing.dataset = { styleIndex: "5", styleField: "lineSpacingPt" };
    spacing.value = "28.03";
    harness.context.updateStyleState({ currentTarget: spacing });
    assert.equal(spacing.getAttribute("aria-invalid"), "true");
    assert.throws(() => core.collect(), /固定行距/);
  }
});

test("WPS separates paragraph alignment from mirrored page positions and explains legacy values", async () => {
  for (const align of ["奇右偶左", "奇右|偶左"]) {
    const profileConfig = dialogConfig();
    profileConfig.styles[5].align = align;
    profileConfig.styles[8] = { name: "页码设置", align };
    profileConfig.page_number = { enabled: true, position: "outside" };
    const harness = makeDialogHarness({ profileConfig, activeCustom: true });
    await harness.flush();
    const { context, elements, calls } = harness;
    const editor = context.DocxToolOfficialSettingsCore;
    const notice = elements.get("wpsTemplateState");
    assert.equal(notice.hidden, false);
    assert.match(notice.textContent, /1 个段落样式.+左对齐/);
    for (const row of [0, 1, 5, 10, 16, 20, 23]) {
      const control = context.styleFieldControl(row, "align");
      assert.doesNotMatch(control, /奇右/);
      assert.equal(control.match(/<option /g).length, 4);
    }
    const config = editor.collect();
    assert.equal(config.styles[5].align, "左对齐");
    assert.equal(config.styles[8].align, align);
    assert.equal(config.page_number.position, "outside");
    await context.DocxToolFormatSettingsDialog.saveSettings();
    assert.equal(calls.some(item => item.path === "/v1/format/profiles/update"), false);
  }
});

test("Ribbon saves the glossary label font separately and carries pagination into the sync request", async () => {
  const ribbonQuery = "?request_id=ribbon-glossary&host_generation=3&host_context_id=host-original&document_path_hash=" + "b".repeat(64);
  const harness = makeDialogHarness({ ribbonQuery, activeCustom: true });
  await harness.flush();
  const { context, elements, calls } = harness;
  const editor = context.DocxToolOfficialSettingsCore;
  assert.equal(editor.collect().styles[16].glossary_label_font, "黑体");
  assert.match(context.styleRowMarkup(5, ["pageBreakBefore"]), /正文分页仅在一键排版时应用/);
  assert.doesNotMatch(context.styleRowMarkup(1, ["pageBreakBefore"]), /正文分页/);
  assert.match(elements.get("style-host-settingSpecial").innerHTML, /词条字体.+data-style-field="glossaryLabelFont"/);
  context.updateStyleState({ currentTarget: { dataset: { styleIndex: "16", styleField: "font" }, value: "仿宋" } });
  context.updateStyleState({ currentTarget: { dataset: { styleIndex: "16", styleField: "glossaryLabelFont" }, value: "宋体" } });
  context.updateStyleState({ currentTarget: { dataset: { styleIndex: "5", styleField: "pageBreakBefore" }, checked: true } });
  await context.DocxToolFormatSettingsDialog.saveSettings();
  const saved = calls.find(item => item.path === "/v1/format/profiles/update").body.format_config;
  const command = calls.find(item => item.path === "/v1/bridge/command");
  assert.deepEqual(command.body.format_config, saved);
  assert.equal(saved.styles[5].page_break_before, true);
  assert.equal(saved.styles[16].glossary_label_font, "宋体");
  assert.equal(saved.styles[16].font, "仿宋");
  assert.equal(saved.styles.filter(row => "glossary_label_font" in row).length, 1);
  const loaded = makeDialogHarness({ profileConfig: saved, activeCustom: true });
  await loaded.flush();
  assert.match(loaded.context.styleFieldControl(16, "glossaryLabelFont"), /value="宋体" selected/);
  assert.equal(loaded.context.DocxToolOfficialSettingsCore.collect().styles[5].page_break_before, true);
});

test("Ribbon settings submits style sync only after profile save and keeps original document identity", async () => {
  const query = "?request_id=ribbon-settings-test&host_generation=3&host_context_id=host-original&document_path_hash=" + "a".repeat(64);
  const harness = makeDialogHarness({ ribbonQuery: query });
  await harness.flush();
  assert.equal(harness.calls.filter(item => item.path === "/v1/bridge/command").length, 0);
  await harness.context.DocxToolFormatSettingsDialog.saveSettings();
  const command = harness.calls.find(item => item.path === "/v1/bridge/command");
  assert.ok(command);
  assert.equal(command.body.command, "sync_quick_styles");
  assert.equal(command.body.host_context_id, "host-original");
  assert.equal(command.body.host_generation, 3);
  assert.equal(command.body.document_path_hash, "a".repeat(64));
  assert.ok(command.body.format_config.styles.length > 0);
  assert.ok(harness.calls.findIndex(item => item.path === "/v1/format/profiles/select") < harness.calls.indexOf(command));
  assert.equal(harness.closed, true);
  const cancelled = makeDialogHarness({ ribbonQuery: query });
  await cancelled.flush();
  cancelled.context.DocxToolFormatSettingsDialog.cancelSettings();
  assert.equal(cancelled.calls.filter(item => item.path === "/v1/bridge/command").length, 0);
});

test("WPS settings serializes pending save against cancel, switching and duplicate save", async () => {
  const harness = makeDialogHarness();
  await harness.flush();
  const dialog = harness.context.DocxToolFormatSettingsDialog;
  const pending = dialog.saveSettings();
  dialog.cancelSettings();
  assert.equal(harness.closed, false, "cancel must not close a window while save is pending");
  assert.equal(harness.actions.get("save").disabled, true);
  assert.equal(harness.elements.get("templateSelect").disabled, true);
  harness.elements.get("templateSelect").value = "fmt_existing";
  await dialog.switchProfile();
  await dialog.saveSettings();
  await pending;
  assert.equal(harness.calls.filter(item => item.path === "/v1/format/profiles/select").length, 1);
  assert.equal(harness.calls.filter(item => item.path === "/v1/format/profiles/detail").length, 0);
  assert.equal(harness.closed, true);
});

test("WPS settings unlocks after failed save and allows cancellation", async () => {
  const harness = makeDialogHarness({ failRoute: "/v1/format/profiles/select" });
  await harness.flush();
  const dialog = harness.context.DocxToolFormatSettingsDialog;
  await assert.rejects(dialog.saveSettings(), /WPS_FORMAT_PROFILE_NAME_CONFLICT/);
  assert.equal(harness.actions.get("save").disabled, false);
  assert.equal(harness.elements.get("templateSelect").disabled, false);
  assert.equal(harness.elements.get("wpsProfileDelete").disabled, true);
  dialog.cancelSettings();
  assert.equal(harness.closed, true);
});

test("WPS profile save and reload round-trip a fractional line spacing", async () => {
  const harness = makeDialogHarness();
  await harness.flush();
  const field = harness.elements.get("lineSpacing");
  field.value = "29.6";
  field.dispatch("input");
  assert.equal(field.value, "29.6");
  harness.context.updateStyleState({ currentTarget: { dataset: {styleIndex:"5",styleField:"lineSpacingPt"}, value:"28.05" } });
  await harness.context.DocxToolFormatSettingsDialog.saveSettings();
  const saved = harness.calls.find(item=>item.path==="/v1/format/profiles/update");
  assert.equal(saved?.body?.format_config?.page?.line_spacing_pt,29.6);
  assert.equal(saved?.body?.format_config?.styles?.[5]?.line_spacing_pt,28.05);
  harness.context.DocxToolOfficialSettingsCore.apply(saved.body.format_config,false);
  assert.equal(field.value,"29.6");
  assert.equal(harness.context.DocxToolOfficialSettingsCore.collect().styles[5].line_spacing_pt,28.05);
});

test("Web and WPS Official expose WPS-named header/footer margins with defaults and roundtrip", () => {
  for (const [markup, webCore] of [[canonicalHtml, false], [webCanonicalHtml, true]]) {
    assert.match(markup, /<label for="headerTopCm">页眉上边距（厘米）<\/label>/);
    assert.match(markup, /<label for="footerBottomCm">页脚下边距（厘米）<\/label>/);
    const pageLayout = markup.indexOf("<h4>页面版式</h4>");
    const footerGroup = markup.indexOf("<h4>页眉页脚位置</h4>");
    const pageNumber = markup.indexOf("<h4>页码设置</h4>");
    assert.ok(pageLayout < footerGroup && footerGroup < pageNumber);
    const harness = makeDialogHarness({ coreOnly: true, webCore });
    const core = harness.context.DocxToolOfficialSettingsCore;
    core.init();
    const header = harness.elements.get("headerTopCm");
    const footer = harness.elements.get("footerBottomCm");
    assert.equal(header.value, "1.50");
    assert.equal(footer.value, "2.50");
    assert.equal(core.collect().page.header_top_cm, 1.5);
    assert.equal(core.collect().page.footer_bottom_cm, 2.5);
    core.apply({ ...dialogConfig(), page: { ...dialogConfig().page, header_top_cm: 1.75, footer_bottom_cm: 2.3 } }, false);
    assert.equal(header.value, "1.75");
    assert.equal(footer.value, "2.30");
    assert.equal(core.collect().page.header_top_cm, 1.75);
    assert.equal(core.collect().page.footer_bottom_cm, 2.3);
    footer.value = "2.88";
    footer.dispatch("input");
    assert.equal(core.collect().page.footer_bottom_cm, 2.88);
    for (const invalid of ["", "-1", "50.01", "2.888", "NaN"]) {
      header.value = invalid;
      header.dispatch("input");
      assert.equal(header["aria-invalid"], "true");
      assert.throws(() => core.collect(), /页眉上边距/);
    }
  }
});

test("WPS profile persists the new page header/footer distances", async () => {
  const harness = makeDialogHarness();
  await harness.flush();
  harness.elements.get("headerTopCm").value = "1.80";
  harness.elements.get("footerBottomCm").value = "2.40";
  await harness.context.DocxToolFormatSettingsDialog.saveSettings();
  const saved = harness.calls.find(item => item.path === "/v1/format/profiles/update");
  assert.equal(saved?.body?.format_config?.page?.header_top_cm, 1.8);
  assert.equal(saved?.body?.format_config?.page?.footer_bottom_cm, 2.4);
  harness.context.DocxToolOfficialSettingsCore.apply(saved.body.format_config, false);
  assert.equal(harness.elements.get("headerTopCm").value, "1.80");
  assert.equal(harness.elements.get("footerBottomCm").value, "2.40");
});

test("WPS saves canonical fields for edited legacy profiles and ignores stale aliases after reload", async () => {
  for (const legacyOnly of [false, true]) {
    const config = dialogConfig();
    Object.assign(config.page, {line_spacing:"28.5磅", margin_top:"3.2cm", grid_align:"只指定行网格", space_after:"1行"});
    config.features = {special_bold:true, punctuation_enabled:false};
    config.global = {number:{font:"Arial", size:"五号"}, letter:{font:"Calibri", size:"小五"}};
    Object.assign(config.styles[5], {first_line_indent:"1.5字符", rightIndent:"3字符", spacingBefore:"1行"});
    if (legacyOnly) {
      for (const key of ["line_spacing_pt", "margin_top_cm", "grid_alignment", "space_after_line"]) delete config.page[key];
      delete config.styles[5].indent;
      config.styles.length = 6;
    } else {
      config.page.grid_alignment = false;
      config.features.numbered_bold_enabled = false;
      config.punctuation = {enabled:true, mode:"safe"};
      Object.assign(config.styles[5], {indent:0, right_indent:0, spacing_before:0});
      config.styles[6].size = 13;
    }
    const harness = makeDialogHarness({profileConfig:config, activeCustom:true});
    await harness.flush();
    const get = id => harness.elements.get(id);
    assert.equal(get("lineSpacing").value, legacyOnly ? "28.5" : "28");
    assert.equal(get("gridAlign").value, legacyOnly ? "只指定行网格" : "无网格");
    assert.equal(get("numberFont").value, legacyOnly ? "Arial" : "Times New Roman");
    assert.equal(get("specialBold").checked, legacyOnly);
    assert.equal(get("punctuationEnabled").checked, !legacyOnly);
    get("lineSpacing").value = "24";
    get("letterSize").value = "";
    get("numberFont").value = "宋体";
    await harness.context.DocxToolFormatSettingsDialog.saveSettings();
    const saved = harness.calls.find(item => item.path === "/v1/format/profiles/update").body.format_config;
    assert.equal(saved.page.line_spacing, "28.5磅");
    assert.equal(saved.page.line_spacing_pt, 24);
    assert.equal(saved.page.margin_top_cm, legacyOnly ? 3.2 : 3.7);
    assert.equal(saved.page.space_after_line, legacyOnly ? 1 : 0);
    assert.equal(saved.page.grid_alignment, legacyOnly ? "只指定行网格" : false);
    assert.equal(saved.features.numbered_bold_enabled, legacyOnly);
    assert.equal(saved.features.special_bold, true);
    assert.equal(saved.global.number.font, "Arial");
    assert.equal(saved.styles[5].indent, legacyOnly ? 1.5 : 0);
    assert.equal(saved.styles[5].spacing_before, legacyOnly ? 1 : 0);
    assert.equal(saved.styles[5].right_indent, legacyOnly ? 3 : 0);
    assert.equal(saved.styles[6].size, legacyOnly ? "五号" : 13);
    assert.equal(Object.hasOwn(saved.styles[7], "size"), false);
    assert.equal(get("lineSpacing").value, "24");
    assert.equal(get("letterSize").value, "");
    assert.equal(get("numberFont").value, "宋体");
  }
});

test("WPS grid selector uses accurate captions without changing the four stored keys", () => {
  const options = canonicalHtml.match(/<select id="gridAlign">(.+?)<\/select>/)[1];
  const pairs = [...options.matchAll(/<option value="([^"]+)">([^<]+)<\/option>/g)].map(match => match.slice(1));
  assert.deepEqual(pairs, [
    ["文字对齐字符网络", "指定行和字符网格"], ["只指定行网格", "只指定行网格"],
    ["只指定字符网格", "文字对齐字符网格"], ["无网格", "无网格"],
  ]);
  const {context} = makeDialogHarness({coreOnly:true});
  const core = context.DocxToolOfficialSettingsCore;
  core.init();
  for (const [key] of pairs) {
    const cfg = dialogConfig();
    cfg.page.grid_alignment = key;
    core.apply(cfg, false);
    assert.equal(core.collect().page.grid_alignment, key);
  }
});

test("WPS profile save, quick-style command and reload keep auto layout distinct from explicit values", async () => {
  const fields = [[17, "indent", "indent", "0"], [18, "indent", "indent", "1.5字符"], [22, "rightIndent", "right_indent", "0字符"]];
  const query = "?request_id=ribbon-settings-test&host_generation=3&host_context_id=host-original&document_path_hash=" + "a".repeat(64);
  for (const activeCustom of [false, true]) {
    const config = dialogConfig();
    while (config.styles.length < 24) config.styles.push({});
    config.styles[17] = {left_indent:2, spacing_before:activeCustom ? 1 : 0, page_break_before:false};
    if (activeCustom) {
      config.styles[17].indent = 0;
      config.styles[18].indent = 1.5;
      config.styles[22].right_indent = 0;
    }
    const harness = makeDialogHarness({profileConfig:config, activeCustom, ribbonQuery:query});
    await harness.flush();
    const {context} = harness;
    for (const [index, field, , value] of fields) {
      const control = context.styleFieldControl(index, field);
      assert.ok(control.includes('value="' + (activeCustom ? value : "自动") + '" selected'));
    }
    assert.doesNotMatch(context.styleFieldControl(23, "rightIndent"), /自动/);
    harness.elements.get("lineSpacing").value = "27.5";
    await context.DocxToolFormatSettingsDialog.saveSettings();
    const update = harness.calls.find(item => item.path === "/v1/format/profiles/update");
    const command = harness.calls.find(item => item.path === "/v1/bridge/command");
    const saved = update.body.format_config;
    assert.deepEqual(command.body.format_config, saved);
    const reloaded = makeDialogHarness({profileConfig:saved, activeCustom});
    await reloaded.flush();
    const core = reloaded.context.DocxToolOfficialSettingsCore;
    const restored = core.collect();
    assert.equal(restored.styles[17].spacing_before, activeCustom ? 1 : 0);
    assert.equal(restored.styles[17].page_break_before, false);
    for (const [index, field, key, value] of fields) {
      for (const {styles} of [saved, restored]) {
        assert.equal(Object.hasOwn(styles[index], key), activeCustom);
        assert.equal(styles[index][key], config.styles[index][key]);
      }
      reloaded.context.updateStyleState({currentTarget:{
        dataset:{styleIndex:String(index), styleField:field}, value:activeCustom ? "自动" : value,
      }});
    }
    const edited = core.collect();
    for (const [index, , key, value] of fields) {
      assert.equal(Object.hasOwn(edited.styles[index], key), !activeCustom);
      if (!activeCustom) assert.equal(edited.styles[index][key], parseFloat(value));
    }
  }
});

test("WPS retains imported values outside select presets and non-UI data on unrelated edits", () => {
  const {elements, context} = makeDialogHarness({coreOnly:true});
  const core = context.DocxToolOfficialSettingsCore;
  core.init();
  // Match native SELECT.value for values absent from the preset list.
  for (const id of ["tableCellMarginCm", "tableWidthPct", "numberFont", "numberSize", "pageSize",
                    "paperSize", "marginTop", "marginBottom", "linesPerPage", "charsPerLine", "spaceBefore"]) {
    const el = elements.get(id);
    let selected = "";
    Object.defineProperty(el, "value", {
      get: () => selected,
      set(value) { selected = el.children.some(option => option.value === String(value)) ? String(value) : ""; },
    });
  }
  const cfg = dialogConfig();
  Object.assign(cfg.page, {
    width_cm:18, height_cm:26, margin_top_cm:0, margin_bottom_cm:1.25, lines_per_page:17,
    chars_per_line:43, space_before_line:1.25, header_top_cm:0, footer_bottom_cm:0,
  });
  Object.assign(cfg.styles[6], {font:"特殊字体", size:"13pt"});
  Object.assign(cfg.styles[5], {indent:-1.25, bold:false, spacing_before:0, line_spacing_pt:22.25});
  Object.assign(cfg.page_number, {enabled:false, bold:false, font_size_pt:13.5, font_name:"测试页码字体"});
  cfg.cleanup = {enabled:true, mode:"safe"};
  cfg.table_format = {enabled:true, width_pct:66, cell_margin_cm:0, smart_alignment:false};
  cfg.punctuation = {enabled:false, mode:"off"};
  cfg.features = {numbered_bold_enabled:false, punctuation_enabled:false};
  core.apply(cfg, false);
  assert.match(context.styleFieldControl(5, "indent"), /value="-1.25字符" selected/);
  elements.get("numberingEnabled").checked = false;
  const saved = core.collect();
  assert.equal(saved.numbering.enabled, false);
  for (const key of ["page", "page_number", "table_format", "cleanup", "punctuation", "features"]) {
    for (const [field, value] of Object.entries(cfg[key])) assert.equal(saved[key][field], value, key + "." + field);
  }
  for (const index of [5, 6, 8]) {
    for (const [field, value] of Object.entries(cfg.styles[index])) assert.equal(saved.styles[index][field], value, field);
  }
});

test("WPS page layout keeps margins first and page parameters together", () => {
  const markup=canonicalHtml.split('class="official-form-grid official-form-grid-4 page-layout-grid">')[1];
  assert.ok(markup);
  const actual=[...markup.matchAll(/^\s*<div class="field[^"]*"><label for="([^"]+)"/gm)].slice(0,11).map(x=>x[1]);
  assert.deepEqual(actual,["marginTop","marginBottom","marginLeft","marginRight","paperSize","lineSpacing","linesPerPage","charsPerLine","gridAlign","spaceBefore","spaceAfter"]);
  assert.match(canonicalCss,/#settingGlobal \.official-form-grid-4\.page-layout-grid\{\s*grid-template-columns:repeat\(4,minmax\(0,1fr\)\)/);
  assert.match(canonicalCss,/#settingGlobal \.page-layout-grid \.line-spacing-field\{\s*grid-column:auto/);
  assert.match(canonicalCss,/#settingGlobal \.page-layout-grid \.page-grid-wide\{\s*grid-column:span 2/);
});

test("Official WPS style groups expose font, paragraph spacing and numbering without truncating rows", () => {
  assert.match(coreSource, /settingTitles:\[0,1,2,3,4,5,14\]/);
  assert.match(canonicalHtml, /id="lineSpacing" type="number" min="1" max="200" step="0\.05"/);
  assert.match(webCanonicalHtml, /id="lineSpacing" type="number" min="1" max="200" step="0\.05"/);
  assert.match(coreSource, /step="0\.05"/);
  assert.match(coreSource, /settingFrontMatter:\[10,11,12,13\]/);
  assert.match(coreSource, /settingAttachments:\[17,18,19,20,21\]/);
  assert.match(coreSource, /font:\{title:'字体与对齐',fields:\['font','size','bold','align','lineSpacingPt'\]\}/);
  assert.match(coreSource, /paragraph:\{title:'段落与间距',fields:\['indent','leftIndent','rightIndent','spacingBefore','spacingAfter'\]\}/);
  assert.doesNotMatch(coreSource, /title:'行距设置'/);
  assert.match(coreSource, /settingTitles:'font'/);
  assert.match(coreSource, /leftIndent:'文本之前'/);
  assert.match(coreSource, /rightIndent:'文本之后'/);
  assert.match(coreSource, /spacingBefore:'段前'/);
  assert.match(coreSource, /spacingAfter:'段后'/);
  assert.match(canonicalCss, /style-group-font/);
  assert.match(canonicalCss, /style-group-paragraph/);
  assert.match(canonicalCss, /style-group-numbering/);
  assert.match(canonicalCss, /@media \(max-width:620px\)/);

  const harness = makeDialogHarness({ coreOnly: true });
  const core = harness.context.DocxToolOfficialSettingsCore;
  core.init();
  const cfg = dialogConfig();
  cfg.styles[5] = {
    ...cfg.styles[5],
    left_indent: 1.5,
    right_indent: 1,
    spacing_before: 0.5,
    spacing_after: 1,
  };
  core.apply(cfg, false);
  const collected = core.collect();
  assert.equal(collected.styles.length, 24);
  assert.equal(collected.styles[5].left_indent, 1.5);
  assert.equal(collected.styles[5].right_indent, 1);
  assert.equal(collected.styles[5].spacing_before, 0.5);
  assert.equal(collected.styles[5].spacing_after, 1);
  assert.equal(collected.styles[12].name, "作者行");
  assert.equal(Object.hasOwn(collected.styles[0], "numberType"), false);
});

test("Web and WPS preserve separate punctuation, Chinese kinsoku and table switches", () => {
  for (const webCore of [false, true]) {
    const harness = makeDialogHarness({ coreOnly: true, webCore });
    const core = harness.context.DocxToolOfficialSettingsCore;
    core.init();
    core.apply({
      ...dialogConfig(),
      punctuation: { enabled: false, mode: "safe" },
      chinese_line_break: { enabled: true, scope: {
        body: true, tables: false, headers: false, footers: false,
      } },
      table_format: {
        enabled: true, smart_alignment: true, header_repeat: true,
        header_bold: true, width_pct: 90, cell_margin_cm: 0.1,
      },
    }, false);
    assert.equal(harness.elements.get("punctuationEnabled").checked, false);
    assert.equal(harness.elements.get("chineseLineBreakEnabled").checked, true);
    assert.equal(harness.elements.get("tableFormatEnabled").checked, true);
    assert.equal(harness.elements.get("tableHeaderRepeat").checked, true);
    assert.equal(harness.elements.get("tableHeaderBold").checked, true);
    assert.equal(harness.elements.get("tableSmartAlignment").checked, true);
    const collected = core.collect();
    assert.equal(collected.punctuation.enabled, false);
    assert.equal(collected.chinese_line_break.enabled, true);
    assert.equal(collected.table_format.enabled, true);
    assert.equal(collected.table_format.width_pct, 90);
    assert.equal(collected.table_format.cell_margin_cm, 0.1);
    assert.equal(collected.table_format.header_repeat, true);
    assert.equal(collected.table_format.header_bold, true);
    assert.equal(collected.table_format.smart_alignment, true);
  }
});

test("system defaults enable all five visible switches and explicit feature choices are retained", () => {
  const harness = makeDialogHarness({ coreOnly: true });
  const core = harness.context.DocxToolOfficialSettingsCore;
  core.init();
  core.apply(dialogConfig(), false);
  const switchIds = ["punctuationEnabled", "pageNumberEnabled", "specialBold", "punctuationSafeEnabled", "numberingEnabled"];
  for (const id of switchIds) assert.equal(harness.elements.get(id).checked, true, id);

  core.apply({
    ...dialogConfig(),
    punctuation: { enabled: false, mode: "safe" },
    page_number: { ...dialogConfig().page_number, enabled: false },
    numbering: { enabled: false, mode: "off" },
    features: { numbered_bold_enabled: false },
  }, false);
  const expectedStates = {
    punctuationEnabled: false,
    pageNumberEnabled: false,
    specialBold: false,
    punctuationSafeEnabled: true,
    numberingEnabled: false,
  };
  for (const id of switchIds) {
    assert.equal(harness.elements.get(id).checked, expectedStates[id], id);
  }
  const collected = core.collect();
  assert.equal(collected.punctuation.enabled, false);
  assert.equal(collected.punctuation.mode, "safe");
  assert.equal(collected.numbering.enabled, false);
  assert.equal(collected.numbering.mode, "off");
});

test("Official Core preserves non-UI canonical fields while patching visible settings", () => {
  const harness = makeDialogHarness({ coreOnly: true });
  const core = harness.context.DocxToolOfficialSettingsCore;
  core.init();
  const config = {
    ...dialogConfig(),
    future_contract: { keep: true },
    classification: { enabled: false, minimum_auto_format_confidence: 0.42, future_flag: "keep" },
    punctuation: {
      enabled: true,
      mode: "safe",
      scope: { body: false, tables: true, headers: true, footers: true },
      future_flag: "keep",
    },
    numbering: { enabled: false, mode: "off", future_flag: "keep" },
    page_number: {
      ...dialogConfig().page_number,
      enabled: false,
      bold: true,
      first_page: false,
      section_numbering: "restart",
      offset_from_text_mm: 13,
      future_flag: "keep",
    },
    table_format: { enabled: false, smart_alignment: true, future_flag: "keep" },
    cleanup: { enabled: false, mode: "off", future_flag: "keep" },
    signature_block: { mode: "without_seal", future_flag: "keep" },
    letterhead: {
      enabled: false,
      document_direction: "downward",
      issuance_mode: "joint",
      mark_display_mode: "agency_only",
      joint_mark_scope: "sponsor_only",
      agencies: [
        { id: "agency-1", name: "甲机关", short_name: "甲", role: "sponsor", order: 1 },
        { id: "agency-2", name: "乙机关", short_name: "乙", role: "joint", order: 2 },
      ],
      document_number: { agency_code: "甲发", year: 2026, sequence: 8, future_flag: "keep" },
      signers: [],
      separator_style: "star",
      auto_recognize: true,
      existing_policy: "preserve_external",
      replace_managed: false,
      layout_version: 1,
      future_flag: "keep",
    },
  };
  config.styles[0] = { ...config.styles[0], future_style: "keep" };

  core.apply(config, false);
  harness.elements.get("marginTop").value = "4.2cm";
  const collected = core.collect();

  const plain = (value) => JSON.parse(JSON.stringify(value));
  assert.equal(collected.page.margin_top_cm, 4.2);
  assert.deepEqual(plain(collected.future_contract), { keep: true });
  assert.deepEqual(plain(collected.classification), config.classification);
  assert.deepEqual(plain(collected.punctuation.scope), config.punctuation.scope);
  assert.equal(collected.punctuation.future_flag, "keep");
  assert.equal(collected.numbering.enabled, false);
  assert.equal(collected.numbering.mode, "off");
  assert.equal(collected.numbering.future_flag, "keep");
  assert.equal(collected.page_number.bold, true);
  assert.equal(collected.page_number.first_page, false);
  assert.equal(collected.page_number.section_numbering, "restart");
  assert.equal(collected.page_number.offset_from_text_mm, 13);
  assert.equal(collected.page_number.future_flag, "keep");
  assert.equal(collected.table_format.smart_alignment, true);
  assert.equal(collected.cleanup.mode, "off");
  assert.equal(collected.signature_block.future_flag, "keep");
  assert.equal(collected.styles[0].future_style, "keep");
  assert.equal(collected.letterhead.issuance_mode, "joint");
  assert.equal(collected.letterhead.agencies.length, 2);
  assert.equal(collected.letterhead.replace_managed, false);
  assert.equal(collected.letterhead.auto_recognize, true);
  assert.equal(collected.letterhead.future_flag, "keep");
  assert.equal(collected.letterhead.document_number.future_flag, "keep");
});

test("Official TOC switches all seven WPS sections and updates the section header", () => {
  const harness = makeDialogHarness({ coreOnly: true });
  const ids = ["settingGlobal", "settingFrontMatter", "settingTitles", "settingSpecial", "settingAttachments", "settingSignatures", "settingFeatures"];
  const links = ids.map((id) => {
    const link = makeElement(`toc-${id}`, "a");
    link.href = `#${id}`;
    return link;
  });
  harness.context.document.querySelectorAll = (selector) => {
    if (selector === ".settings-toc a") return links;
    if (selector === "[data-official-section]") return ids.map((id) => harness.elements.get(id));
    return [];
  };
  const scroll = makeElement("officialEditorScroll");
  scroll.scrollTop = 120;
  harness.context.document.querySelector = (selector) => {
    if (selector === ".official-editor-scroll") return scroll;
    const styleHost = String(selector).match(/^\[data-style-section="([^"]+)"\]$/);
    return styleHost ? harness.elements.get(`style-host-${styleHost[1]}`) : null;
  };
  harness.context.DocxToolOfficialSettingsCore.init();
  assert.equal(links[0].classList.contains("is-active"), true);
  assert.equal(harness.elements.get("settingGlobal").hidden, false);
  assert.equal(harness.elements.get("settingFeatures").hidden, true);

  let prevented = false;
  links[4].listeners.get("click")({ preventDefault() { prevented = true; } });
  assert.equal(prevented, true);
  assert.equal(links[4].classList.contains("is-active"), true);
  assert.equal(harness.elements.get("settingAttachments").hidden, false);
  assert.equal(harness.elements.get("settingGlobal").hidden, true);
  assert.equal(harness.elements.has("officialSectionNumber"), false);
  assert.equal(harness.elements.get("officialSectionTitle").textContent, "附件");
  assert.equal(scroll.scrollTop, 0);
});

test("Official WPS bootstrap mounts seven-menu canonical markup before profile initialization", async () => {
  const harness = makeDialogHarness();
  await harness.flush(50);

  assert.ok(harness.calls.some((item) => item.path === "/v1/format/profiles"));
  assert.equal(harness.elements.get("templateSelect").value, "system:default");
  assert.ok(harness.elements.get("templateSelect").children.length > 0);
  assert.equal(harness.context.DocxToolOfficialSettingsCore.collect().styles.length, 24);
  for (const id of ["marginTop", "numberFont", "pageSize", "superscriptFont"]) {
    assert.ok(harness.elements.get(id).children.length > 0, `${id} must contain options`);
  }
  assert.equal(harness.elements.get("lineSpacing").value, "28");
  assert.equal(harness.elements.get("wpsDialogError").textContent, "", JSON.stringify(harness.consoleLines));
  assert.equal(harness.calls.some((item) => item.path.includes("/presets")), false);
  assert.equal(harness.localStorageReads, 0);
});

test("Official runtime uses canonical markup and bounded child failures", async () => {
  for (const id of ["templateSelect","settingPresetName","marginTop","lineSpacing","numberFont","pageSize","superscriptFont"]) assert.match(canonicalHtml,new RegExp(`id="${id}"`));
  for (const section of ["settingTitles","settingFrontMatter","settingSpecial","settingAttachments","settingSignatures"]) {
    assert.match(canonicalHtml,new RegExp(`data-style-section="${section}"`));
  }
  assert.match(coreSource,/function initSettings\(/);
  assert.match(dialogSource,/WPS_RUNTIME_CONFIG_LOAD_TIMEOUT/);
  assert.match(dialogSource,/WPS_CONTROL_REQUEST_TIMEOUT/);
  assert.match(bootstrapSource,/WPS_OFFICIAL_MARKUP_LOAD_TIMEOUT/);
  assert.doesNotMatch(dialogSource,/format_profile_select|format_style_rows|\.dialog-content/);
  assert.doesNotMatch(dialogSource,/Compatibility bootstrap|Array\.from\(\{ length: 6 \}/);
  assert.match(dialogSource,/WPS_OFFICIAL_CORE_MISSING/);
  assert.match(dialogSource,/reference_name/);

  const mount=makeElement("officialSettingsMount");const timers=[];let closed=false;const failures=[];
  const context={Date,Error,Promise,AbortController,fetch:()=>new Promise(()=>{}),setTimeout(callback){timers.push(callback);return timers.length;},clearTimeout(){},console:{info(){},error(...args){failures.push(args);}},document:{getElementById:id=>id==="officialSettingsMount"?mount:null,createElement:tag=>makeElement(tag)},close(){closed=true;}};
  context.window=context;
  vm.runInNewContext(bootstrapSource,context,{filename:"format-settings-bootstrap.js"});
  timers.shift()();
  for(let i=0;i<8;i+=1)await Promise.resolve();
  assert.equal(failures[0][1].error_code,"WPS_OFFICIAL_MARKUP_LOAD_TIMEOUT");
  assert.match(mount.children[0].textContent,/暂时无法完成/);
  mount.children[1].listeners.get("click")();
  assert.equal(closed,true);
});
test("format config current, draft and revision storage use validated envelopes", () => {
  const context = { window: {}, JSON, Error, Object, Number, String, Set };
  vm.runInNewContext(configSource, context);
  const format = context.window.DocxToolFormatConfig;
  const store = makeStorage();
  const config = validConfig();
  format.writeDraft(store, "config-1", config, config);
  format.writeCurrent(store, "config-1", config);
  format.writeRevision(store, 3);
  assert.equal(format.readDraft(store).config_version, "config-1");
  assert.equal(format.readCurrent(store).format_config.styles.length, 6);
  assert.equal(format.readRevision(store), 3);
  store.setItem(format.CURRENT_KEY, "{}");
  assert.throws(() => format.readCurrent(store), /WPS_FORMAT_STORAGE_ENVELOPE_INVALID/);
});
test("format dialog source manages account-scoped SQLite profiles through local routes", () => {
  for (const route of ["profiles/create", "profiles/update", "profiles/delete", "profiles/select"]) {
    assert.match(dialogSource, new RegExp(route));
  }
  assert.match(dialogSource, /templateSelect/);
  assert.match(dialogSource, /settingPresetName/);
  assert.doesNotMatch(dialogSource, /writeCurrent\(store/);
  assert.doesNotMatch(dialogSource, /writeRevision\(store/);
  assert.match(dialogSource, /window\.close\(\)/);
  assert.match(dialogSource, /dialog\.saved/);
  assert.match(dialogSource, /dialog\.cancelled/);
});

test("format dialog adds a named template and saves the full current config", async () => {
  const harness = makeDialogHarness();
  await harness.flush();

  harness.context.DocxToolFormatSettingsDialog.addProfile();
  assert.equal(harness.elements.get("settingPresetName").value, "自定义设置");
  assert.equal(harness.elements.get("settingPresetName").focused, true);
  harness.elements.get("settingPresetName").value = "机关专用模板";
  await harness.context.DocxToolFormatSettingsDialog.saveSettings();

  const created = harness.calls.find((item) => item.path === "/v1/format/profiles/create");
  assert.equal(created.body.name, "机关专用模板");
  assert.equal(created.body.format_config.page.lines_per_page, 22);
  assert.equal(created.body.format_config.page.grid_alignment, "文字对齐字符网络");
  assert.equal(harness.closed, true);
});

test("WPS new-template controls are visible, cancel restores the selected profile", async () => {
  const harness = makeDialogHarness();
  await harness.flush();
  harness.actions.get("create-template").dispatch("click");

  assert.equal(harness.elements.get("wpsTemplateNameField").hidden, false);
  assert.equal(harness.elements.get("settingPresetName").focused, true);
  const draftOption = harness.elements.get("templateSelect").children.find((option) => option.value === "new:draft");
  assert.equal(draftOption.textContent, "自定义设置");
  assert.match(harness.elements.get("wpsTemplateState").textContent, /已添加“自定义设置”草稿/);
  assert.equal(harness.actions.has("save-new-template"), false);
  assert.equal(harness.actions.get("cancel-new-template").hidden, false);
  assert.equal(harness.elements.get("wpsProfileDelete").hidden, false);
  assert.equal(harness.elements.get("wpsProfileDelete").disabled, true);
  harness.actions.get("cancel-new-template").dispatch("click");
  await harness.flush();

  assert.equal(harness.elements.get("templateSelect").value, "system:default");
  assert.equal(harness.elements.get("wpsTemplateNameField").hidden, true);
  assert.equal(harness.actions.has("save-new-template"), false);
  assert.equal(harness.elements.get("wpsProfileDelete").hidden, false);
  assert.equal(harness.elements.get("wpsProfileDelete").disabled, true);
  assert.equal(harness.closed, false);
});

test("WPS system template is editable and saves the full config locally", async () => {
  const harness = makeDialogHarness();
  await harness.flush();
  const systemOption = harness.elements.get("templateSelect").children.find((option) => option.value === "system:default");
  assert.equal(systemOption.textContent, "默认设置");
  assert.equal(harness.elements.get("wpsProfileDelete").hidden, false);
  assert.equal(harness.elements.get("wpsProfileDelete").disabled, true);
  assert.doesNotMatch(canonicalHtml, /class="official-editor-save-hint"/);
  assert.match(canonicalHtml, /data-action="reset">恢复默认<\/button>/);
  assert.equal(harness.elements.get("wpsTemplateState").hidden, true);
  assert.equal(harness.elements.get("marginTop").disabled, false);
  assert.equal(harness.elements.get("punctuationEnabled").disabled, false);
  assert.equal(harness.elements.get("letterheadEnabled").disabled, false);

  harness.elements.get("punctuationEnabled").checked = false;
  harness.context.updateLetterheadAgency("agency-1", "name", "甲机关");
  harness.elements.get("letterheadAgencyCode").value = "甲";
  harness.elements.get("letterheadYear").value = "2026";
  harness.elements.get("letterheadSequence").value = "1";
  harness.elements.get("letterheadEnabled").checked = true;
  harness.elements.get("officialSettingsMount").listeners.get("change")({
    target: harness.elements.get("punctuationEnabled"),
  });
  assert.equal(harness.elements.get("wpsTemplateState").hidden, true);
  await harness.context.DocxToolFormatSettingsDialog.saveSettings();

  const saved = harness.calls.find((call) => call.path === "/v1/format/profiles/update");
  assert.equal(saved.body.profile_id, "system:default");
  assert.equal(saved.body.name, "系统默认");
  assert.equal(saved.body.format_config.punctuation.enabled, false);
  assert.equal(saved.body.format_config.letterhead.agencies[0].name, "甲机关");
  assert.equal(harness.calls.some((call) => call.path === "/v1/format/profiles/create"), false);
  assert.equal(harness.closed, true);
});

test("WPS system reset restores all built-in defaults immediately and preserves the draft on failure", async () => {
  const cancelled = makeDialogHarness({ confirmResult: false });
  await cancelled.flush();
  cancelled.actions.get("reset").dispatch("click");
  await cancelled.flush();
  assert.equal(cancelled.calls.some((call) => call.path.endsWith("system/reset")), false);

  const restored = makeDialogHarness();
  await restored.flush();
  restored.elements.get("punctuationEnabled").checked = false;
  restored.context.updateLetterheadAgency("agency-1", "name", "待放弃机关");
  restored.actions.get("reset").dispatch("click");
  await restored.flush();
  assert.equal(restored.calls.filter((call) => call.path.endsWith("system/reset")).length, 1);
  assert.equal(restored.context.DocxToolOfficialSettingsCore.collect().letterhead.agencies[0].name, "");
  assert.equal(restored.context.DocxToolOfficialSettingsCore.collect().punctuation.enabled, true);
  assert.match(restored.elements.get("wpsTemplateState").textContent, /系统默认设置已恢复并保存/);
  assert.equal(restored.closed, false);

  const failure = makeDialogHarness({ failRoute: "/v1/format/profiles/system/reset", failCode: "WPS_FORMAT_PROFILE_DATABASE_FAILED" });
  await failure.flush();
  failure.context.updateLetterheadAgency("agency-1", "name", "不能丢失");
  failure.actions.get("reset").dispatch("click");
  await failure.flush();
  assert.equal(failure.context.DocxToolOfficialSettingsCore.collect().letterhead.agencies[0].name, "不能丢失");
  assert.match(failure.elements.get("wpsDialogError").textContent, /本地模板数据库操作失败/);
  assert.equal(failure.closed, false);
});

test("WPS system save failure keeps the full draft and custom templates remain editable", async () => {
  const failure = makeDialogHarness({ failRoute: "/v1/format/profiles/update", failCode: "WPS_FORMAT_PROFILE_DATABASE_FAILED" });
  await failure.flush();
  failure.elements.get("punctuationEnabled").checked = false;
  failure.context.updateLetterheadAgency("agency-1", "name", "保留草稿");
  failure.elements.get("officialSettingsMount").listeners.get("change")({ target: failure.elements.get("punctuationEnabled") });
  failure.actions.get("save").dispatch("click");
  await failure.flush();
  const draft = failure.context.DocxToolOfficialSettingsCore.collect();
  assert.equal(draft.letterhead.agencies[0].name, "保留草稿");
  assert.equal(draft.punctuation.enabled, false);
  assert.match(failure.elements.get("wpsDialogError").textContent, /本地模板数据库操作失败/);
  assert.equal(failure.closed, false);

  const custom = makeDialogHarness({ activeCustom: true });
  await custom.flush();
  assert.equal(custom.elements.get("marginTop").disabled, false);
  assert.equal(custom.elements.get("punctuationEnabled").disabled, false);
});

test("WPS saves a named draft with footer Save Settings and shows one error on failure", async () => {
  const success = makeDialogHarness();
  await success.flush();
  success.actions.get("create-template").dispatch("click");
  success.elements.get("settingPresetName").value = "机关专用模板";
  success.actions.get("save").dispatch("click");
  await success.flush();
  assert.equal(success.calls.find((call) => call.path === "/v1/format/profiles/create").body.name, "机关专用模板");
  assert.equal(success.closed, true);

  const failure = makeDialogHarness({ failRoute: "/v1/format/profiles/create" });
  await failure.flush();
  failure.actions.get("create-template").dispatch("click");
  failure.elements.get("settingPresetName").value = "重名模板";
  failure.actions.get("save").dispatch("click");
  await failure.flush();
  assert.match(failure.elements.get("wpsDialogError").textContent, /同名模板/);
  assert.match(failure.elements.get("wpsTemplateState").textContent, /已添加“自定义设置”草稿/);
  assert.equal(failure.elements.get("settingPresetName").value, "重名模板");
  assert.equal(failure.closed, false);
});

test("format dialog reads current templates without using a stale browser cache", async () => {
  const harness = makeDialogHarness();
  await harness.flush();

  const profilesRead = harness.calls.find((item) => item.path === "/v1/format/profiles");
  assert.equal(profilesRead.cache, "no-store");
});

test("system default keeps the heading 3 bold setting enabled", async () => {
  const harness = makeDialogHarness();
  await harness.flush();

  const collected = harness.context.DocxToolOfficialSettingsCore.collect();
  assert.equal(collected.styles[3].name, "三级标题");
  assert.equal(collected.styles[3].bold, true);
});

test("format dialog deletes only a custom template and falls back to system default", async () => {
  const harness = makeDialogHarness({ activeCustom: true });
  await harness.flush();
  assert.equal(harness.elements.get("wpsTemplateNameField").hidden, false);
  assert.equal(harness.elements.get("wpsProfileDelete").hidden, false);
  assert.equal(harness.elements.get("wpsProfileDelete").disabled, false);
  harness.elements.get("wpsProfileDelete").dispatch("click");
  await harness.flush();

  const deleted = harness.calls.find((item) => item.path === "/v1/format/profiles/delete");
  assert.equal(deleted.body.profile_id, "fmt_existing");
  assert.equal(harness.elements.get("templateSelect").value, "system:default");
  assert.equal(harness.elements.get("wpsProfileDelete").hidden, false);
  assert.equal(harness.elements.get("wpsProfileDelete").disabled, true);
});

test("WPS custom template name can be edited and delete errors stay in the single error area", async () => {
  const editor = makeDialogHarness({ activeCustom: true });
  await editor.flush();
  const input = editor.elements.get("settingPresetName");
  assert.equal(input.readOnly, false);
  input.value = "机关修订模板";
  input.dispatch("input");
  assert.equal(editor.elements.get("wpsTemplateState").hidden, true);
  editor.actions.get("save").dispatch("click");
  await editor.flush();
  assert.equal(editor.calls.find((call) => call.path === "/v1/format/profiles/update").body.name, "机关修订模板");
  assert.equal(editor.closed, true);

  const failure = makeDialogHarness({ activeCustom: true, failRoute: "/v1/format/profiles/delete", failCode: "WPS_FORMAT_PROFILE_DATABASE_FAILED" });
  await failure.flush();
  failure.elements.get("wpsProfileDelete").dispatch("click");
  await failure.flush();
  assert.match(failure.elements.get("wpsDialogError").textContent, /本地模板数据库操作失败/);
  assert.equal(failure.elements.get("wpsProfileDelete").hidden, false);
  assert.equal(failure.closed, false);
});

test("WPS custom reset changes the draft without an unsaved status line and Cancel closes the dialog", async () => {
  const harness = makeDialogHarness({ activeCustom: true });
  await harness.flush();
  harness.elements.get("punctuationEnabled").checked = false;
  harness.actions.get("reset").dispatch("click");
  assert.equal(harness.context.DocxToolOfficialSettingsCore.collect().punctuation.enabled, true);
  assert.equal(harness.elements.get("wpsTemplateState").hidden, true);
  assert.equal(harness.closed, false);
  assert.ok(harness.actionNodes.get("cancel").length >= 2);
  harness.actionNodes.get("cancel")[1].dispatch("click");
  assert.equal(harness.closed, true);
});

test("WPS format dialog saves modified font, size and bold into the active profile", async () => {
  const harness = makeDialogHarness({ activeCustom: true });
  await harness.flush();
  const edit = (index, field, value) => {
    const control = {
      dataset: { styleIndex: String(index), styleField: field },
      value: field === "bold" ? "" : value,
      checked: field === "bold" ? Boolean(value) : false,
    };
    harness.context.updateStyleState({ currentTarget: control });
    harness.elements.get("officialSettingsMount").listeners.get("change")({ target: control });
  };
  edit(1, "font", "楷体_GB2312");
  edit(1, "size", "小二");
  edit(1, "bold", true);
  edit(5, "font", "宋体");
  edit(5, "size", "小四");
  edit(5, "bold", true);
  const collected = harness.context.DocxToolOfficialSettingsCore.collect();
  assert.deepEqual(
    [collected.styles[1].font, collected.styles[1].size, collected.styles[1].bold],
    ["楷体_GB2312", "小二", true],
  );
  assert.deepEqual(
    [collected.styles[5].font, collected.styles[5].size, collected.styles[5].bold],
    ["宋体", "小四", true],
  );
  await harness.context.DocxToolFormatSettingsDialog.saveSettings();
  const saved = harness.calls.find((call) => call.path === "/v1/format/profiles/update");
  assert.equal(saved.body.profile_id, "fmt_existing");
  assert.deepEqual(
    [saved.body.format_config.styles[5].font, saved.body.format_config.styles[5].size, saved.body.format_config.styles[5].bold],
    ["宋体", "小四", true],
  );
  assert.equal(harness.closed, true);
});

test("WPS saves typography even when an editor change does not bubble to the dirty listener", async () => {
  const harness = makeDialogHarness({ activeCustom: true });
  await harness.flush();
  // This exercises the existing per-style control handler, but not the
  // editorRoot change listener (which used to be the only save decision).
  harness.context.updateStyleState({
    currentTarget: { dataset: { styleIndex: "5", styleField: "font" }, value: "宋体" },
  });
  harness.context.updateStyleState({
    currentTarget: { dataset: { styleIndex: "5", styleField: "size" }, value: "小四" },
  });
  harness.context.updateStyleState({
    currentTarget: { dataset: { styleIndex: "5", styleField: "bold" }, checked: true },
  });
  await harness.context.DocxToolFormatSettingsDialog.saveSettings();
  const saved = harness.calls.find((call) => call.path === "/v1/format/profiles/update");
  assert.ok(saved, "Saving changed style controls must update the profile, not merely select it");
  assert.equal(saved.body.format_config.styles[5].font, "宋体");
  assert.equal(saved.body.format_config.styles[5].size, "小四");
  assert.equal(saved.body.format_config.styles[5].bold, true);
});


test("WPS added format settings save and reload explicit controls and inherited paragraph spacing", () => {
  const first = makeDialogHarness({coreOnly:true});
  const firstCore = first.context.DocxToolOfficialSettingsCore;
  firstCore.init();
  firstCore.apply(dialogConfig(), false);
  const update = (field, value, checked) => first.context.updateStyleState({
    currentTarget: { dataset: { styleIndex:"5", styleField:field }, value, checked }
  });
  update("spacingBefore","跟随全局");
  update("spacingAfter","0行");
  update("pageBreakBefore","",true);
  first.elements.get("pageNumberBold").checked = true;
  first.elements.get("signatureCenterUnderDate").checked = false;
  first.elements.get("keyValueFollowBody").checked = true;
  first.elements.get("letterheadMarkFont").value = "测试书体";
  first.elements.get("letterheadMarkSize").value = "38.5";
  first.elements.get("letterheadMarkColor").value = "C00000";
  first.elements.get("letterheadSeparatorColor").value = "B22222";
  first.elements.get("letterheadNumberFont").value = "黑体";
  first.elements.get("letterheadNumberSize").value = "18.5";
  first.elements.get("letterheadSignerFont").value = "宋体";
  first.elements.get("letterheadSignerSize").value = "15.5";
  const draft = firstCore.collect();
  assert.equal(draft.styles[5].spacing_before_follow_global,true);
  assert.equal(Object.hasOwn(draft.styles[5],"spacing_before"),false);
  assert.equal(draft.styles[5].spacing_after,0);
  assert.equal(draft.styles[5].page_break_before,true);
  assert.equal(draft.page_number.bold,true);
  assert.notEqual(draft.signature_block.mode,"with_seal");
  assert.equal(draft.features.key_value_follow_body,true);
  assert.deepEqual([draft.letterhead.mark_font_name,draft.letterhead.mark_font_size_pt,draft.letterhead.mark_color],["测试书体",38.5,"C00000"]);
  const second = makeDialogHarness({coreOnly:true});
  const secondCore = second.context.DocxToolOfficialSettingsCore;
  secondCore.init();
  secondCore.apply(JSON.parse(JSON.stringify(draft)),false);
  const reloaded = secondCore.collect();
  assert.equal(second.elements.get("pageNumberBold").checked,true);
  assert.equal(second.elements.get("signatureCenterUnderDate").checked,false);
  assert.equal(second.elements.get("keyValueFollowBody").checked,true);
  assert.match(second.context.styleFieldControl(5,"spacingBefore"),/value="跟随全局" selected/);
  assert.match(second.context.styleFieldControl(5,"pageBreakBefore"),/checked/);
  assert.equal(reloaded.letterhead.mark_font_size_pt,38.5);
  assert.equal(reloaded.letterhead.separator_color,"B22222");
  assert.equal(reloaded.letterhead.document_number_font_name,"黑体");
  assert.equal(reloaded.letterhead.document_number_font_size_pt,18.5);
  assert.equal(reloaded.letterhead.signer_font_name,"宋体");
  assert.equal(reloaded.letterhead.signer_font_size_pt,15.5);
});
test("Web and WPS East Asian language modes round trip and reset without changing other settings",()=>{
  for(const webCore of [false,true]){
    const h=makeDialogHarness({coreOnly:true,webCore}),a=h.context.DocxToolOfficialSettingsCore;a.init();
    const el=h.elements.get("eastAsiaLanguage");assert.ok(el);
    a.apply({...dialogConfig(),page:{...dialogConfig().page,east_asia_language:"preserve"}},false);
    assert.equal(el.value,"preserve");assert.equal(a.collect().page.east_asia_language,"preserve");
    a.apply(dialogConfig(),false);assert.equal(el.value,"zh-CN");assert.equal(a.collect().page.east_asia_language,"zh-CN");
  }
});
