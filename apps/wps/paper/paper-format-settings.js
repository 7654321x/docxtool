(function () {
  "use strict";

  const app = window.Application;
  const STORAGE_KEYS = {
    profile: "docxtool_wps_paper_profile_id_v1",
    template: "docxtool_wps_paper_template_id_v1",
    revision: "docxtool_wps_paper_profile_revision_v1",
  };
  const ALIGNMENTS = ["左对齐", "居中", "右对齐", "两端对齐"];
  const FONT_OPTIONS = Object.freeze([
    "宋体", "黑体", "仿宋", "楷体", "Times New Roman", "Cambria Math", "Arial", "Calibri",
  ]);
  const FONT_SIZE_OPTIONS = Object.freeze([
    "初号", "小初", "一号", "小一", "二号", "小二", "三号", "小三",
    "四号", "小四", "五号", "小五", "六号", "小六", "七号", "八号",
  ]);
  const OUTLINE_LEVEL_OPTIONS = Object.freeze([
    { value: "", label: "无（正文）" },
    { value: 0, label: "1级" }, { value: 1, label: "2级" }, { value: 2, label: "3级" },
    { value: 3, label: "4级" }, { value: 4, label: "5级" }, { value: 5, label: "6级" },
    { value: 6, label: "7级" }, { value: 7, label: "8级" }, { value: 8, label: "9级" },
  ]);
  const SECTION_DEFS = [
    { id: "page", label: "页面设置", kind: "page", note: "纸张、页边距、全局字体，以及页眉、页脚和页码设置。" },
    { id: "cover", label: "封面", modules: ["封面"] },
    { id: "abstract", label: "摘要", modules: ["摘要"] },
    { id: "toc", label: "目录", modules: ["目录"] },
    { id: "body", label: "正文与标题", modules: ["正文", "标题", "结论"] },
    { id: "references", label: "参考文献", modules: ["参考文献"] },
    { id: "appendix", label: "附录", modules: ["附录"] },
    { id: "thanks", label: "致谢 / 后记", modules: ["致谢", "后记"] },
    { id: "objects", label: "图表与公式", modules: ["图表", "公式"] },
    { id: "notes", label: "脚注 / 尾注", modules: ["注释"] },
  ];
  const PAGE_FIELDS = [
    { key: "page_size", label: "纸张规格", kind: "select", options: ["A4"] },
    { key: "orientation", label: "页面方向", kind: "select", options: ["纵向", "横向"] },
    { key: "margin_top", label: "上边距", kind: "physical_length" },
    { key: "margin_bottom", label: "下边距", kind: "physical_length" },
    { key: "margin_left", label: "左边距", kind: "physical_length" },
    { key: "margin_right", label: "右边距", kind: "physical_length" },
    { key: "western_font", label: "西文字体", kind: "font" },
    { key: "digit_font", label: "数字字体", kind: "font" },
    { key: "formula_font", label: "公式字体", kind: "font" },
  ];
  const HEADER_FIELDS = [
    { path: "header.enabled", label: "启用页眉", kind: "checkbox" },
    { path: "header.odd_text", label: "奇数页页眉", kind: "text", wide: true },
    { path: "header.even_text", label: "偶数页页眉", kind: "text", wide: true },
    { path: "header.font", label: "页眉字体", kind: "font" },
    { path: "header.font_size", label: "页眉字号", kind: "font_size" },
    { path: "header.odd_alignment", label: "奇数页对齐", kind: "alignment" },
    { path: "header.even_alignment", label: "偶数页对齐", kind: "alignment" },
    { path: "header.first_page", label: "首页页眉", kind: "checkbox" },
    { path: "header.even_odd", label: "区分奇偶页", kind: "checkbox" },
    { path: "header_distance", label: "页眉距离", kind: "physical_length" },
    { path: "footer_distance", label: "页脚距离", kind: "physical_length" },
    { path: "page_number_font", label: "页码字体", kind: "font" },
    { path: "page_number_font_size", label: "页码字号", kind: "font_size" },
    { path: "page_number_alignment", label: "页码位置", kind: "alignment" },
  ];
  const PROPERTY_DEFS = [
    { key: "font", label: "字体", kind: "font" },
    { key: "font_size", label: "字号", kind: "font_size" },
    { key: "bold", label: "加粗", kind: "checkbox" },
    { key: "alignment", label: "对齐", kind: "alignment" },
    { key: "first_line_indent", label: "首行缩进", kind: "paragraph_indent" },
    { key: "left_indent", label: "左缩进", kind: "paragraph_indent" },
    { key: "hanging_indent", label: "悬挂缩进", kind: "paragraph_indent", location: "extra" },
    { key: "line_spacing", label: "行距", kind: "line_spacing" },
    { key: "space_before", label: "段前", kind: "paragraph_spacing" },
    { key: "space_after", label: "段后", kind: "paragraph_spacing" },
    { key: "blank_before", label: "上方留白", kind: "blank_spacing" },
    { key: "blank_after", label: "下方留白", kind: "blank_spacing" },
    { key: "numbering_format", label: "编号格式", kind: "text" },
    { key: "numbering_type", label: "编号类型", kind: "select", options: ["中文", "阿拉伯"] },
    { key: "outline_level", label: "大纲级别", kind: "outline" },
    { key: "leader", label: "制表符前导符", kind: "select", options: ["点线", "空格"] },
  ];

  let runtimeConfig = null;
  let profiles = [];
  let currentProfile = null;
  let draftConfig = null;
  let selectedSectionId = "page";
  let closing = false;
  let logSequence = 0;

  const node = (id) => {
    const value = document.getElementById(id);
    if (!value) throw new Error("WPS_PAPER_SETTINGS_ELEMENT_MISSING");
    return value;
  };
  const optionalNode = (id) => document.getElementById(id);
  const own = (value, key) => Object.prototype.hasOwnProperty.call(value, key);
  const clone = (value) => JSON.parse(JSON.stringify(value));
  const text = (value, fallback = "") => {
    const result = String(value == null ? "" : value).trim();
    return result || fallback;
  };

  function errorMessage(code) {
    return ({
      PAPER_PROFILE_ACCOUNT_REQUIRED: "账号状态无效，请关闭 WPS 后重新打开。",
      PAPER_PROFILE_DATABASE_FAILED: "本地论文模板存储异常，请关闭 WPS 后重新打开。",
      PAPER_PROFILE_CONFIG_INVALID: "论文模板配置无效，请检查格式值或恢复当前模板默认设置。",
      PAPER_PROFILE_NAME_REQUIRED: "请输入模板名称。",
      PAPER_PROFILE_NAME_CONFLICT: "模板名称已存在，请换一个名称。",
      PAPER_PROFILE_SYSTEM_LOCKED: "系统模板只读，请保存为自定义模板。",
      PAPER_PROFILE_REVISION_CONFLICT: "模板已在其他窗口修改，请重新加载后再保存。",
      PAPER_PROFILE_CHANGED: "模板已发生变化，请重新加载后再预览或排版。",
      PAPER_TEMPLATE_NOT_FOUND: "未找到可用论文模板，请关闭 WPS 后重新打开。",
      PAPER_TEMPLATE_RESPONSE_INVALID: "论文模板响应异常，请关闭 WPS 后重新打开。",
      WPS_RUNTIME_CONFIG_LOAD_FAILED: "本地服务异常，请关闭 WPS 后重新打开。",
    })[code] || "论文格式设置暂时无法完成，请关闭 WPS 后重新打开。";
  }

  function log(level, event, message, details) {
    const safe = {};
    ["profile_count", "profile_id", "template_id", "revision", "style_count", "duration_ms", "error_code", "error_type"].forEach((key) => {
      if (details && ["string", "number", "boolean"].includes(typeof details[key])) safe[key] = details[key];
    });
    safe.event_sequence = ++logSequence;
    const line = "[WPS][paper-settings] " + event + " | " + message;
    if (level === "ERROR") console.error(line, safe);
    else if (level === "WARNING") console.warn(line, safe);
    else console.log(line, safe);
    if (runtimeConfig && runtimeConfig.controlBaseUrl && runtimeConfig.sessionToken && typeof fetch === "function") {
      void fetch(runtimeConfig.controlBaseUrl + "/v1/log", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "Authorization": "Bearer " + runtimeConfig.sessionToken,
        },
        body: JSON.stringify({
          level,
          component: "paper_settings",
          event,
          message,
          details: safe,
        }),
        keepalive: true,
      }).catch(() => {});
    }
  }

  function stableErrorCode(error, fallback) {
    const message = error && typeof error.message === "string" ? error.message : "";
    return /^[A-Z][A-Z0-9_]+$/.test(message) ? message : fallback;
  }

  function storage() {
    if (!app || !app.PluginStorage) throw new Error("WPS_PAPER_SETTINGS_STORAGE_UNAVAILABLE");
    return app.PluginStorage;
  }

  function saved(key) {
    try {
      return String(storage().getItem(key) || "").trim();
    } catch (_error) {
      return "";
    }
  }

  function writeSaved(profile) {
    storage().setItem(STORAGE_KEYS.profile, profile.profile_id);
    storage().setItem(STORAGE_KEYS.template, profile.template_id);
    storage().setItem(STORAGE_KEYS.revision, String(profile.revision));
  }

  async function request(path, method = "GET", body = null) {
    if (!runtimeConfig || !runtimeConfig.controlBaseUrl || !runtimeConfig.sessionToken) {
      throw new Error("WPS_RUNTIME_CONFIG_MISSING");
    }
    const response = await fetch(runtimeConfig.controlBaseUrl + path, {
      method,
      cache: "no-store",
      headers: {
        "Content-Type": "application/json",
        "Authorization": "Bearer " + runtimeConfig.sessionToken,
      },
      body: body == null ? undefined : JSON.stringify(body),
    });
    let payload;
    try {
      payload = await response.json();
    } catch (_error) {
      throw new Error("WPS_BRIDGE_RESPONSE_INVALID");
    }
    if (!response.ok || !payload || payload.ok !== true) {
      throw new Error(payload && payload.error_code || "WPS_BRIDGE_REQUEST_FAILED");
    }
    return payload.data;
  }

  function existingPath(root, path) {
    const parts = path.split(".");
    let target = root;
    for (const part of parts) {
      if (!target || typeof target !== "object" || !own(target, part)) return { exists: false, value: undefined };
      target = target[part];
    }
    return { exists: true, value: target };
  }

  function setExistingPath(root, path, value) {
    const parts = path.split(".");
    let target = root;
    for (const part of parts.slice(0, -1)) {
      if (!target || typeof target !== "object" || !own(target, part)) throw new Error("PAPER_PROFILE_CONFIG_INVALID");
      target = target[part];
    }
    const key = parts[parts.length - 1];
    if (!target || typeof target !== "object" || !own(target, key)) throw new Error("PAPER_PROFILE_CONFIG_INVALID");
    target[key] = value;
  }

  function option(value, label = value) {
    const item = document.createElement("option");
    item.value = String(value);
    item.textContent = String(label);
    return item;
  }

  function unitParts(value, kind) {
    if (typeof value === "number") return { amount: String(value), unit: kind === "line_spacing" ? "倍" : "磅" };
    const raw = String(value == null ? "" : value).trim();
    const match = raw.match(/^(-?(?:\d+\.?\d*|\.\d+))\s*(字符|字元|磅|pt|point|cm|厘米|公分|行|line|倍)?$/i);
    if (!match) return { amount: raw, unit: kind === "line_spacing" ? "倍" : kind === "physical_length" || kind === "blank_spacing" ? "cm" : "磅" };
    let unit = match[2] || (kind === "line_spacing" ? "倍" : kind === "physical_length" || kind === "blank_spacing" ? "cm" : "磅");
    if (["pt", "point"].includes(unit.toLowerCase())) unit = "磅";
    if (["厘米", "公分"].includes(unit)) unit = "cm";
    if (unit === "字元") unit = "字符";
    if (unit.toLowerCase() === "line") unit = "行";
    return { amount: match[1], unit };
  }

  function unitValue(amount, unit, kind) {
    const value = String(amount || "").trim();
    if (!value) return "";
    if (kind === "line_spacing" && unit === "倍") return value;
    return value + unit;
  }

  function makeSelect(options, current, onChange, includeEmpty) {
    const select = document.createElement("select");
    if (includeEmpty) select.appendChild(option("", "无"));
    options.forEach((entry) => {
      const value = entry && typeof entry === "object" ? entry.value : entry;
      const label = entry && typeof entry === "object" ? entry.label : entry;
      select.appendChild(option(value, label));
    });
    select.value = current == null ? "" : String(current);
    select.addEventListener("change", () => onChange(select.value));
    return select;
  }

  function optionsWithCurrent(options, current) {
    const value = String(current == null ? "" : current).trim();
    return value && !options.includes(value) ? [...options, value] : options;
  }

  function makeUnitControl(kind, current, onChange) {
    const wrapper = document.createElement("div");
    wrapper.className = "paper-unit-value";
    const parts = unitParts(current, kind);
    const input = document.createElement("input");
    input.type = "number";
    input.step = "0.1";
    input.min = "0";
    input.value = parts.amount;
    const units = {
      physical_length: ["cm", "磅"],
      paragraph_indent: ["字符", "磅", "cm"],
      paragraph_spacing: ["行", "磅"],
      blank_spacing: ["cm", "行"],
      line_spacing: ["倍", "磅"],
    }[kind];
    const select = makeSelect(units, parts.unit, () => onChange(unitValue(input.value, select.value, kind)));
    input.addEventListener("input", () => onChange(unitValue(input.value, select.value, kind)));
    wrapper.append(input, select);
    return wrapper;
  }

  function makeControl(definition, current, onChange) {
    if (definition.kind === "checkbox") {
      const input = document.createElement("input");
      input.type = "checkbox";
      input.checked = current === true;
      input.addEventListener("change", () => onChange(input.checked));
      return input;
    }
    if (definition.kind === "font") return makeSelect(optionsWithCurrent(FONT_OPTIONS, current), current, onChange, false);
    if (definition.kind === "font_size") return makeSelect(optionsWithCurrent(FONT_SIZE_OPTIONS, current), current, onChange, false);
    if (definition.kind === "alignment") return makeSelect(ALIGNMENTS, current, onChange, false);
    if (definition.kind === "outline") {
      return makeSelect(OUTLINE_LEVEL_OPTIONS, current, (value) => onChange(value === "" ? null : Number(value)), false);
    }
    if (definition.kind === "select") return makeSelect(definition.options || [], current, onChange, false);
    if (["physical_length", "paragraph_indent", "paragraph_spacing", "blank_spacing", "line_spacing"].includes(definition.kind)) return makeUnitControl(definition.kind, current, onChange);
    const input = document.createElement("input");
    input.type = "text";
    input.value = String(current == null ? "" : current);
    input.addEventListener("input", () => onChange(input.value));
    return input;
  }

  function propertyField(definition, current, onChange) {
    const wrapper = document.createElement("div");
    wrapper.className = "paper-property";
    const label = document.createElement("label");
    label.className = "paper-property-label";
    label.textContent = definition.label;
    const control = document.createElement("div");
    control.className = "paper-property-control";
    control.appendChild(makeControl(definition, current, onChange));
    wrapper.append(label, control);
    return wrapper;
  }

  function emptyMessage(message) {
    const item = document.createElement("div");
    item.className = "paper-empty";
    item.textContent = message;
    return item;
  }

  function showOnly(target) {
    ["paper_page_settings", "paper_style_table"].forEach((id) => {
      const value = optionalNode(id);
      if (value && value.style) value.style.display = value === target ? "" : "none";
    });
  }

  function renderGlobalField(container, definition, path) {
    const resolved = existingPath(draftConfig.global_settings, path);
    if (!resolved.exists) return null;
    const field = propertyField(definition, resolved.value, (value) => {
      setExistingPath(draftConfig.global_settings, path, value);
    });
    if (definition.wide) field.className += " paper-field--wide";
    container.appendChild(field);
    return field;
  }

  function renderSettingsGroup(container, group) {
    const card = document.createElement("section");
    card.className = "paper-settings-group " + group.className;
    card.dataset.group = group.id;
    const heading = document.createElement("div");
    heading.className = "paper-settings-group-heading";
    const title = document.createElement("h4");
    title.textContent = group.title;
    const note = document.createElement("p");
    note.textContent = group.note;
    heading.append(title, note);
    const fields = document.createElement("div");
    fields.className = "paper-settings-grid";
    group.fields.forEach((definition) => renderGlobalField(fields, definition, definition.path || definition.key));
    if (!fields.children.length) return false;
    card.append(heading, fields);
    container.appendChild(card);
    return true;
  }

  function renderPageSettings() {
    const container = optionalNode("paper_page_settings");
    if (!container) return;
    container.replaceChildren();
    const pageFields = PAGE_FIELDS.slice(0, 6);
    const fontFields = PAGE_FIELDS.slice(6);
    const headerFields = HEADER_FIELDS.slice(0, 10);
    const footerFields = HEADER_FIELDS.slice(10);
    [
      {
        id: "layout",
        title: "页面版式",
        note: "纸张方向与页边距。",
        className: "paper-settings-group--layout",
        fields: pageFields,
      },
      {
        id: "fonts",
        title: "全局字体",
        note: "西文、数字和公式的默认字体。",
        className: "paper-settings-group--fonts",
        fields: fontFields,
      },
      {
        id: "header",
        title: "页眉设置",
        note: "页眉内容、显示范围与排版方式。",
        className: "paper-settings-group--header",
        fields: headerFields,
      },
      {
        id: "footer",
        title: "页脚与页码",
        note: "页脚距离和页码样式。",
        className: "paper-settings-group--footer",
        fields: footerFields,
      },
    ].forEach((group) => renderSettingsGroup(container, group));
    if (!container.children.length) container.appendChild(emptyMessage("当前模板未定义页面设置。"));
    showOnly(container);
  }

  function styleNodesFor(section) {
    const rules = draftConfig && draftConfig.style_rules;
    if (!rules || typeof rules !== "object") return [];
    return Object.entries(rules)
      .filter((entry) => entry[1] && section.modules.includes(String(entry[1].module || "")))
      .map((entry) => entry[0]);
  }

  function effectiveStyleRule(name, seen = new Set()) {
    const rule = draftConfig && draftConfig.style_rules && draftConfig.style_rules[name];
    if (!rule || typeof rule !== "object" || seen.has(name)) return { properties: {}, extra: {} };
    const nextSeen = new Set(seen);
    nextSeen.add(name);
    const parent = rule.inherit ? effectiveStyleRule(String(rule.inherit), nextSeen) : { properties: {}, extra: {} };
    return {
      properties: { ...parent.properties, ...(rule.properties && typeof rule.properties === "object" ? rule.properties : {}) },
      extra: { ...parent.extra, ...(rule.extra && typeof rule.extra === "object" ? rule.extra : {}) },
    };
  }

  function tableCell() {
    return document.createElement("td");
  }

  function styleDefinitionsFor(names) {
    const standard = ["font", "font_size", "bold", "alignment", "first_line_indent", "line_spacing", "space_before", "space_after", "numbering_format", "outline_level"];
    const present = new Set();
    names.forEach((name) => {
      const effective = effectiveStyleRule(name);
      PROPERTY_DEFS.forEach((definition) => {
        const source = definition.location === "extra" ? effective.extra : effective.properties;
        if (own(source, definition.key)) present.add(definition.key);
      });
    });
    return PROPERTY_DEFS.filter((definition) => standard.includes(definition.key) || present.has(definition.key));
  }

  function writeStyleOverride(rule, definition, value) {
    const location = definition.location === "extra" ? "extra" : "properties";
    if (!rule[location] || typeof rule[location] !== "object") rule[location] = {};
    rule[location][definition.key] = value;
  }

  function renderStyleSection(section) {
    const container = optionalNode("paper_style_table");
    if (!container) return;
    container.replaceChildren();
    const names = styleNodesFor(section);
    if (!names.length) {
      container.appendChild(emptyMessage("当前模板未定义此分类的格式节点。"));
      showOnly(container);
      return;
    }
    const definitions = styleDefinitionsFor(names);
    const scroll = document.createElement("div");
    scroll.className = "paper-style-table-scroll";
    const table = document.createElement("table");
    table.className = "paper-style-table";
    const head = document.createElement("thead");
    const headRow = document.createElement("tr");
    const nodeHead = document.createElement("th");
    nodeHead.className = "paper-style-column-node";
    nodeHead.textContent = "格式类型";
    headRow.appendChild(nodeHead);
    definitions.forEach((definition) => {
      const cell = document.createElement("th");
      cell.className = "paper-style-column-" + definition.key;
      cell.textContent = definition.label;
      headRow.appendChild(cell);
    });
    head.appendChild(headRow);
    const body = document.createElement("tbody");
    names.forEach((name) => {
      const rule = draftConfig.style_rules[name];
      const effective = effectiveStyleRule(name);
      const row = document.createElement("tr");
      const nameCell = tableCell();
      nameCell.className = "paper-style-node paper-style-column-node";
      nameCell.textContent = name;
      row.appendChild(nameCell);
      definitions.forEach((definition) => {
        const cell = tableCell();
        cell.className = "paper-style-column-" + definition.key;
        const source = definition.location === "extra" ? effective.extra : effective.properties;
        const current = own(source, definition.key) ? source[definition.key] : "";
        const control = makeControl(definition, current, (value) => writeStyleOverride(rule, definition, value));
        if (typeof control.setAttribute === "function") control.setAttribute("aria-label", name + definition.label);
        cell.appendChild(control);
        row.appendChild(cell);
      });
      body.appendChild(row);
    });
    table.append(head, body);
    scroll.appendChild(table);
    container.appendChild(scroll);
    showOnly(container);
  }

  function renderEditor() {
    if (!draftConfig) return;
    const section = SECTION_DEFS.find((item) => item.id === selectedSectionId) || SECTION_DEFS[0];
    selectedSectionId = section.id;
    const title = optionalNode("paper_editor_title");
    const note = optionalNode("paper_editor_note");
    if (title) title.textContent = section.label;
    if (note) note.textContent = section.note || "当前模板实际存在的格式节点会同时列出；显示继承后的有效格式，修改时只写入该节点覆盖。";
    if (section.kind === "page") renderPageSettings();
    else renderStyleSection(section);
  }

  function renderNavigation() {
    const nav = optionalNode("paper_section_nav");
    if (!nav) return;
    nav.replaceChildren();
    SECTION_DEFS.forEach((section) => {
      const button = document.createElement("button");
      button.type = "button";
      button.textContent = section.label;
      button.className = section.id === selectedSectionId ? "is-active" : "";
      button.addEventListener("click", () => {
        selectedSectionId = section.id;
        renderNavigation();
        renderEditor();
      });
      nav.appendChild(button);
    });
  }

  function renderProfile(profile) {
    currentProfile = profile;
    draftConfig = clone(profile.format_config);
    selectedSectionId = "page";
    const isSystem = profile.is_system === true;
    const isDraft = String(profile.profile_id || "").startsWith("draft:");
    const name = node("paper_profile_name");
    name.value = isSystem ? "" : text(profile.name);
    name.disabled = false;
    name.placeholder = isSystem ? "保存时填写自定义模板名称" : "模板名称";
    node("paper_profile_lock").textContent = isSystem
      ? "系统模板只读，保存后创建自定义模板"
      : isDraft ? "新建模板草稿，保存后创建自定义模板" : "自定义模板 · 修订 " + profile.revision;
    node("paper_template_meta").textContent = text(profile.name || profile.format_config.name) + " · " + text(profile.version || profile.format_config.version) + " · " + (isSystem ? "内置模板" : isDraft ? "未保存草稿" : "本地自定义模板");
    node("paper_profile_delete").disabled = isSystem || isDraft;
    node("paper_settings_save").textContent = isSystem || isDraft ? "保存为自定义模板" : "保存模板";
    node("paper_settings_save_apply").textContent = isSystem || isDraft ? "保存并应用自定义模板" : "保存并应用";
    const editorLock = optionalNode("paper_editor_lock");
    if (editorLock) editorLock.textContent = isSystem ? "编辑后另存为自定义模板" : isDraft ? "编辑新建模板草稿" : "编辑当前自定义模板";
    renderNavigation();
    renderEditor();
    log("INFO", "paper.profile.loaded", "论文模板配置已加载", {
      profile_id: profile.profile_id,
      template_id: profile.template_id,
      revision: profile.revision,
      style_count: Object.keys(draftConfig.style_rules || {}).length,
    });
  }

  async function loadProfile(profileId) {
    const detail = await request("/v1/paper/profiles/detail?profile_id=" + encodeURIComponent(profileId));
    if (!detail || !detail.profile || !detail.profile.format_config) throw new Error("PAPER_TEMPLATE_RESPONSE_INVALID");
    node("paper_profile_select").value = profileId;
    renderProfile(detail.profile);
    return detail.profile;
  }

  function renderProfiles(response, preferredId = "") {
    profiles = Array.isArray(response.profiles) ? response.profiles : [];
    if (!profiles.length || !response.active_profile) throw new Error("PAPER_TEMPLATE_RESPONSE_INVALID");
    const select = node("paper_profile_select");
    select.replaceChildren();
    profiles.forEach((profile) => select.appendChild(option(profile.profile_id, profile.name + "（" + profile.template_id + "）")));
    const preferred = preferredId && profiles.some((item) => item.profile_id === preferredId)
      ? preferredId
      : String(response.active_profile_id || profiles[0].profile_id);
    select.value = preferred;
    return loadProfile(preferred);
  }

  async function loadProfiles(preferredId = "") {
    const result = await request("/v1/paper/profiles");
    return renderProfiles(result, preferredId || saved(STORAGE_KEYS.profile));
  }

  async function selectProfile(profileId) {
    return loadProfile(profileId);
  }

  async function activateProfile(profileId = "") {
    const value = profileId || (currentProfile && currentProfile.profile_id);
    if (!value || value.startsWith("draft:")) throw new Error("PAPER_PROFILE_REQUIRED");
    const result = await request("/v1/paper/profiles/select", "POST", { profile_id: value });
    if (!result || !result.active_profile) throw new Error("PAPER_TEMPLATE_RESPONSE_INVALID");
    writeSaved(result.active_profile);
    await loadProfiles(result.active_profile_id);
    return result.active_profile;
  }

  function collectConfig() {
    if (!draftConfig) throw new Error("PAPER_PROFILE_CONFIG_INVALID");
    return clone(draftConfig);
  }

  async function saveProfile() {
    const config = collectConfig();
    const name = String(node("paper_profile_name").value || "").trim();
    if (!name) throw new Error("PAPER_PROFILE_NAME_REQUIRED");
    const create = currentProfile.is_system === true || String(currentProfile.profile_id || "").startsWith("draft:");
    const path = create ? "/v1/paper/profiles/create" : "/v1/paper/profiles/update";
    const body = { name, format_config: config };
    if (!create) {
      body.profile_id = currentProfile.profile_id;
      body.revision = currentProfile.revision;
    }
    const result = await request(path, "POST", body);
    const savedProfile = result.saved_profile;
    if (!savedProfile) throw new Error("PAPER_TEMPLATE_RESPONSE_INVALID");
    await loadProfiles(savedProfile.profile_id);
    log("INFO", "paper.profile.saved", "论文自定义模板已保存", {
      profile_id: savedProfile.profile_id,
      template_id: savedProfile.template_id,
      revision: savedProfile.revision,
    });
    return savedProfile;
  }

  async function saveAndApply() {
    const savedProfile = await saveProfile();
    return activateProfile(savedProfile.profile_id);
  }

  async function newProfile() {
    if (!currentProfile || !currentProfile.format_config) throw new Error("PAPER_TEMPLATE_RESPONSE_INVALID");
    const names = new Set(profiles.map((item) => String(item.name || "")));
    let name = "我的论文模板";
    let suffix = 2;
    while (names.has(name)) name = "我的论文模板" + suffix++;
    const draft = {
      profile_id: "draft:" + currentProfile.template_id,
      name,
      is_system: false,
      template_id: currentProfile.template_id,
      version: currentProfile.version,
      revision: 0,
      format_config: clone(currentProfile.format_config),
    };
    renderProfile(draft);
    node("paper_profile_name").value = name;
    node("paper_profile_name").focus();
    node("paper_profile_name").select();
    return draft;
  }

  async function deleteProfile() {
    if (!currentProfile || currentProfile.is_system || String(currentProfile.profile_id || "").startsWith("draft:")) throw new Error("PAPER_PROFILE_SYSTEM_LOCKED");
    if (typeof window.confirm === "function" && !window.confirm("确定删除当前自定义模板吗？")) return null;
    const result = await request("/v1/paper/profiles/delete", "POST", { profile_id: currentProfile.profile_id });
    if (!result || !result.active_profile) throw new Error("PAPER_TEMPLATE_RESPONSE_INVALID");
    writeSaved(result.active_profile);
    await loadProfiles(result.active_profile_id);
    return result;
  }

  async function restoreDefault() {
    if (!currentProfile || !currentProfile.template_id) throw new Error("PAPER_TEMPLATE_RESPONSE_INVALID");
    const detail = await request("/v1/paper/profiles/detail?profile_id=" + encodeURIComponent("system:" + currentProfile.template_id));
    if (!detail || !detail.profile || !detail.profile.format_config) throw new Error("PAPER_TEMPLATE_RESPONSE_INVALID");
    draftConfig = clone(detail.profile.format_config);
    renderNavigation();
    renderEditor();
    log("INFO", "paper.profile.restored", "论文模板草稿已恢复系统默认格式", {
      profile_id: currentProfile.profile_id,
      template_id: currentProfile.template_id,
    });
    return draftConfig;
  }

  function closeWindow() {
    closing = true;
    window.close();
  }

  function showFailure(error) {
    if (closing) return;
    const code = stableErrorCode(error, "PAPER_SETTINGS_INITIALIZE_FAILED");
    node("paper_dialog_error").textContent = errorMessage(code);
    log("ERROR", "paper.settings.failed", "论文模板设置操作失败", {
      error_code: code,
      error_type: error && error.name ? error.name : "Error",
    });
  }

  async function initialize() {
    const startedAt = Date.now();
    const response = await fetch("../runtime/config", { cache: "no-store", credentials: "same-origin" });
    if (!response.ok) throw new Error("WPS_RUNTIME_CONFIG_LOAD_FAILED");
    runtimeConfig = Object.freeze(await response.json());
    await request("/v1/paper/profiles/initialize", "POST", {});
    await loadProfiles(saved(STORAGE_KEYS.profile));
    log("INFO", "paper.settings.opened", "论文格式设置窗口已初始化", {
      profile_count: profiles.length,
      profile_id: currentProfile.profile_id,
      duration_ms: Date.now() - startedAt,
    });
  }

  node("dialog_close").addEventListener("click", closeWindow);
  node("paper_settings_cancel").addEventListener("click", closeWindow);
  node("paper_profile_new").addEventListener("click", () => void newProfile().catch(showFailure));
  node("paper_profile_default").addEventListener("click", () => void restoreDefault().catch(showFailure));
  node("paper_profile_delete").addEventListener("click", () => void deleteProfile().catch(showFailure));
  node("paper_settings_save").addEventListener("click", () => void saveProfile().catch(showFailure));
  node("paper_settings_save_apply").addEventListener("click", () => void saveAndApply().catch(showFailure));
  node("paper_profile_select").addEventListener("change", () => void selectProfile(node("paper_profile_select").value).catch(showFailure));
  const activateButton = optionalNode("paper_profile_activate");
  if (activateButton) activateButton.addEventListener("click", () => void activateProfile().catch(showFailure));

  window.DocxToolPaperSettingsDialog = Object.freeze({
    initialize,
    closeWindow,
    loadProfile,
    saveProfile,
    saveAndApply,
    selectProfile,
    activateProfile,
    restoreDefault,
    newProfile,
    collectConfig,
  });
  void initialize().catch(showFailure);
}());
