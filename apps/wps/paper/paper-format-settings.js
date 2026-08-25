(function () {
  "use strict";

  const app = window.Application;
  const STORAGE_KEYS = {
    profile: "docxtool_wps_paper_profile_id_v1",
    template: "docxtool_wps_paper_template_id_v1",
    revision: "docxtool_wps_paper_profile_revision_v1",
  };
  const STYLE_GROUPS = [
    ["目录", [["目录总标题", "目录_总标题"], ["目录一级标题", "目录_一级标题"], ["目录二级标题", "目录_二级标题"], ["目录三级标题", "目录_三级标题"], ["目录四级标题", "目录_四级标题"]]],
    ["摘要", [["中文摘要标题", "中文摘要_标题"], ["中文摘要正文", "中文摘要_正文"], ["中文关键词", "中文摘要_关键词"], ["英文摘要标题", "英文摘要_标题"], ["英文摘要正文", "英文摘要_正文"], ["英文关键词", "英文摘要_关键词"]]],
    ["标题", [["论文题目", "论文题目"], ["一级标题", "一级标题"], ["二级标题", "二级标题"], ["三级标题", "三级标题"], ["四级标题", "四级标题"]]],
    ["正文", [["正文段落", "正文_段落"], ["引用段落", "引用段落"]]],
    ["结论 / 附录 / 后记", [["结论标题", "结论_标题"], ["结论正文", "结论_正文"], ["附录标题", "附录_标题"], ["附录子附录标题", "附录_子附录标题"], ["附录正文", "附录_内容"], ["致谢标题", "致谢_标题"], ["致谢正文", "致谢_正文"], ["后记标题", "后记_标题"], ["后记正文", "后记_正文"]]],
    ["参考文献", [["参考文献标题", "参考文献_标题"], ["参考文献条目", "参考文献_条目"], ["参考文献分类标题", "参考文献_分类标题"]]],
    ["图表与公式", [["图片标题", "图片_标题"], ["图片图注", "图片_图注"], ["表格标题", "表格_标题"], ["表格表头", "表格_表头"], ["表格内容", "表格_表内容"], ["表格表注", "表格_表注"], ["公式", "公式"], ["脚注", "脚注"], ["尾注", "尾注"]]],
  ];
  const PAGE_FIELDS = [
    ["page_size", "纸张规格"], ["orientation", "页面方向"], ["margin_top", "上边距"], ["margin_bottom", "下边距"],
    ["margin_left", "左边距"], ["margin_right", "右边距"], ["default_line_spacing", "默认行距"],
    ["default_space_before", "默认段前"], ["default_space_after", "默认段后"], ["western_font", "默认西文字体"],
    ["digit_font", "数字字体"], ["formula_font", "公式字体"], ["header_distance", "页眉距离"], ["footer_distance", "页脚距离"],
    ["page_number_font", "页码字体"], ["page_number_font_size", "页码字号"], ["page_number_alignment", "页码位置"],
  ];
  const HEADER_FIELDS = [["enabled", "启用页眉", "checkbox"], ["odd_text", "奇数页页眉", "text"], ["even_text", "偶数页页眉", "text"], ["font", "页眉字体", "text"], ["font_size", "页眉字号", "text"], ["odd_alignment", "奇数页对齐", "text"], ["even_alignment", "偶数页对齐", "text"], ["first_page", "首页页眉", "checkbox"], ["even_odd", "区分奇偶页", "checkbox"]];
  const RULE_FIELDS = [["font", "字体", "text"], ["font_size", "字号", "text"], ["bold", "加粗", "checkbox"], ["alignment", "对齐", "text"], ["first_line_indent", "首行缩进", "text"], ["line_spacing", "行距", "text"], ["space_before", "段前", "text"], ["space_after", "段后", "text"], ["numbering_format", "编号格式", "text"], ["outline_level", "大纲级别", "text"]];
  let runtimeConfig = null;
  let profiles = [];
  let currentProfile = null;
  let draftConfig = null;
  let closing = false;
  let logSequence = 0;

  const node = (id) => { const value = document.getElementById(id); if (!value) throw new Error("WPS_PAPER_SETTINGS_ELEMENT_MISSING"); return value; };
  const clone = (value) => JSON.parse(JSON.stringify(value));
  const text = (value, fallback = "") => { const result = String(value == null ? "" : value).trim(); return result || fallback; };

  function errorMessage(code) {
    return ({
      PAPER_PROFILE_ACCOUNT_REQUIRED: "账号状态无效，请关闭 WPS 后重新打开。",
      PAPER_PROFILE_DATABASE_FAILED: "本地论文模板存储异常，请关闭 WPS 后重新打开。",
      PAPER_PROFILE_CONFIG_INVALID: "论文模板配置无效，请恢复默认模板后重试。",
      PAPER_PROFILE_NAME_REQUIRED: "请输入模板名称。",
      PAPER_PROFILE_NAME_CONFLICT: "模板名称已存在，请换一个名称。",
      PAPER_PROFILE_SYSTEM_LOCKED: "系统模板只读，请先新建自定义模板。",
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
    const line = `[WPS][paper-settings] ${event} | ${message}`;
    if (level === "ERROR") console.error(line, safe); else if (level === "WARNING") console.warn(line, safe); else console.log(line, safe);
    if (runtimeConfig && runtimeConfig.controlBaseUrl && runtimeConfig.sessionToken && typeof fetch === "function") {
      void fetch(`${runtimeConfig.controlBaseUrl}/v1/log`, { method: "POST", headers: { "Content-Type": "application/json", "Authorization": `Bearer ${runtimeConfig.sessionToken}` }, body: JSON.stringify({ level, component: "paper_settings", event, message, details: safe }), keepalive: true }).catch(() => {});
    }
  }

  function stableErrorCode(error, fallback) { const message = error && typeof error.message === "string" ? error.message : ""; return /^[A-Z][A-Z0-9_]+$/.test(message) ? message : fallback; }
  function storage() { if (!app || !app.PluginStorage) throw new Error("WPS_PAPER_SETTINGS_STORAGE_UNAVAILABLE"); return app.PluginStorage; }
  function saved(key) { try { return String(storage().getItem(key) || "").trim(); } catch (_error) { return ""; } }
  function writeSaved(profile) { storage().setItem(STORAGE_KEYS.profile, profile.profile_id); storage().setItem(STORAGE_KEYS.template, profile.template_id); storage().setItem(STORAGE_KEYS.revision, String(profile.revision)); }

  async function request(path, method = "GET", body = null) {
    if (!runtimeConfig || !runtimeConfig.controlBaseUrl || !runtimeConfig.sessionToken) throw new Error("WPS_RUNTIME_CONFIG_MISSING");
    const response = await fetch(`${runtimeConfig.controlBaseUrl}${path}`, { method, cache: "no-store", headers: { "Content-Type": "application/json", "Authorization": `Bearer ${runtimeConfig.sessionToken}` }, body: body == null ? undefined : JSON.stringify(body) });
    let payload; try { payload = await response.json(); } catch (_error) { throw new Error("WPS_BRIDGE_RESPONSE_INVALID"); }
    if (!response.ok || !payload || payload.ok !== true) throw new Error(payload && payload.error_code || "WPS_BRIDGE_REQUEST_FAILED");
    return payload.data;
  }

  function setPath(root, path, value) { const parts = path.split("."); let target = root; parts.slice(0, -1).forEach((part) => { if (!target[part] || typeof target[part] !== "object") target[part] = {}; target = target[part]; }); target[parts[parts.length - 1]] = value; }
  function getPath(root, path) { return path.split(".").reduce((value, key) => value && value[key], root); }
  function inputValue(value, kind) { return kind === "checkbox" ? Boolean(value) : String(value == null ? "" : value); }

  function addField(container, label, path, value, kind = "text") {
    const wrapper = document.createElement("div"); wrapper.className = "paper-field";
    const labelNode = document.createElement("label"); labelNode.textContent = label;
    const input = document.createElement(kind === "select" ? "select" : "input"); input.dataset.path = path; input.type = kind === "checkbox" ? "checkbox" : "text"; input.value = inputValue(value, kind); input.checked = kind === "checkbox" && Boolean(value);
    if (kind !== "checkbox") input.addEventListener("input", () => setPath(draftConfig, path, input.value)); else input.addEventListener("change", () => setPath(draftConfig, path, input.checked));
    wrapper.append(labelNode, input); container.appendChild(wrapper);
  }

  function renderPage() {
    const settings = draftConfig.global_settings || {}; const container = node("paper_page_settings"); container.replaceChildren();
    PAGE_FIELDS.forEach(([key, label]) => addField(container, label, `global_settings.${key}`, settings[key]));
    HEADER_FIELDS.forEach(([key, label, kind]) => addField(container, label, `global_settings.header.${key}`, (settings.header || {})[key], kind));
  }

  function ensureRule(name, module) {
    const rules = draftConfig.style_rules || (draftConfig.style_rules = {});
    if (!rules[name]) rules[name] = { module, node: name, inherit: name === "正文_段落" ? null : "正文_段落", properties: {}, extra: {} };
    if (!rules[name].properties || typeof rules[name].properties !== "object") rules[name].properties = {};
    return rules[name];
  }

  function renderRules() {
    const body = node("paper_style_rows"); body.replaceChildren();
    STYLE_GROUPS.forEach(([module, items]) => items.forEach(([label, name]) => {
      const rule = ensureRule(name, module); const row = document.createElement("tr");
      const moduleCell = document.createElement("td"); moduleCell.className = "paper-rule-module"; moduleCell.textContent = module;
      const nameCell = document.createElement("td"); nameCell.className = "paper-rule-name"; nameCell.textContent = label; nameCell.title = name;
      row.append(moduleCell, nameCell);
      RULE_FIELDS.forEach(([key, _label, kind]) => {
        const cell = document.createElement("td"); const input = document.createElement("input"); input.type = kind === "checkbox" ? "checkbox" : "text"; input.dataset.style = name; input.dataset.property = key; const value = rule.properties[key]; input.checked = kind === "checkbox" && Boolean(value); input.value = inputValue(value, kind);
        input.addEventListener(kind === "checkbox" ? "change" : "input", () => { rule.properties[key] = kind === "checkbox" ? input.checked : input.value; });
        cell.appendChild(input); row.appendChild(cell);
      });
      body.appendChild(row);
    }));
  }

  function renderProfile(profile) {
    currentProfile = profile; draftConfig = clone(profile.format_config); renderPage(); renderRules();
    const isSystem = profile.is_system === true; node("paper_profile_name").value = isSystem ? "" : text(profile.name); node("paper_profile_name").disabled = false; node("paper_profile_name").placeholder = isSystem ? "保存时填写自定义模板名称" : "模板名称";
    node("paper_profile_lock").textContent = isSystem ? "系统模板只读，保存后创建自定义模板" : `自定义模板 · 修订 ${profile.revision}`;
    node("paper_template_meta").textContent = `${text(profile.name || profile.format_config.name)} · ${text(profile.version || profile.format_config.version)} · ${isSystem ? "内置模板" : "本地自定义模板"}`;
    node("paper_profile_delete").disabled = isSystem; node("paper_settings_save").textContent = isSystem ? "保存为自定义模板" : "保存模板";
    log("INFO", "paper.profile.loaded", "论文模板配置已加载", { profile_id: profile.profile_id, template_id: profile.template_id, revision: profile.revision, style_count: Object.keys(draftConfig.style_rules || {}).length });
  }

  function renderProfiles(response, preferredId = "") {
    profiles = Array.isArray(response.profiles) ? response.profiles : []; if (!profiles.length || !response.active_profile) throw new Error("PAPER_TEMPLATE_RESPONSE_INVALID");
    const select = node("paper_profile_select"); select.replaceChildren(); profiles.forEach((profile) => { const option = document.createElement("option"); option.value = profile.profile_id; option.textContent = `${profile.name}（${profile.template_id}）`; select.appendChild(option); });
    const preferred = preferredId && profiles.some((item) => item.profile_id === preferredId) ? preferredId : String(response.active_profile_id || profiles[0].profile_id); select.value = preferred;
    return loadProfile(preferred);
  }

  async function loadProfile(profileId) {
    const detail = await request(`/v1/paper/profiles/detail?profile_id=${encodeURIComponent(profileId)}`);
    if (!detail || !detail.profile || !detail.profile.format_config) throw new Error("PAPER_TEMPLATE_RESPONSE_INVALID");
    node("paper_profile_select").value = profileId; renderProfile(detail.profile); return detail.profile;
  }

  async function loadProfiles(preferredId = "") { const result = await request("/v1/paper/profiles"); return renderProfiles(result, preferredId || saved(STORAGE_KEYS.profile)); }

  async function selectProfile(profileId) {
    const result = await request("/v1/paper/profiles/select", "POST", { profile_id: profileId });
    if (!result || !result.active_profile) throw new Error("PAPER_TEMPLATE_RESPONSE_INVALID");
    writeSaved(result.active_profile);
    await loadProfiles(result.active_profile_id);
  }

  function collectConfig() {
    const result = clone(draftConfig); document.querySelectorAll("[data-path]").forEach((input) => setPath(result, input.dataset.path, input.type === "checkbox" ? input.checked : input.value));
    document.querySelectorAll("[data-style][data-property]").forEach((input) => { const rule = result.style_rules[input.dataset.style]; if (!rule.properties) rule.properties = {}; rule.properties[input.dataset.property] = input.type === "checkbox" ? input.checked : input.value; });
    return result;
  }

  async function saveProfile() {
    const config = collectConfig(); const name = String(node("paper_profile_name").value || "").trim(); if (!name) throw new Error("PAPER_PROFILE_NAME_REQUIRED");
    const isSystem = currentProfile.is_system === true; const path = isSystem ? "/v1/paper/profiles/create" : "/v1/paper/profiles/update"; const body = { name, format_config: config };
    if (!isSystem) { body.profile_id = currentProfile.profile_id; body.revision = currentProfile.revision; }
    const result = await request(path, "POST", body); const savedProfile = result.saved_profile; if (!savedProfile) throw new Error("PAPER_TEMPLATE_RESPONSE_INVALID"); writeSaved(savedProfile); await loadProfiles(savedProfile.profile_id); log("INFO", "paper.profile.saved", "论文自定义模板已保存", { profile_id: savedProfile.profile_id, template_id: savedProfile.template_id, revision: savedProfile.revision });
  }

  async function newProfile() {
    const source = currentProfile && currentProfile.format_config ? currentProfile.format_config : draftConfig; const names = new Set(profiles.map((item) => String(item.name || ""))); let name = "我的论文模板"; let suffix = 2; while (names.has(name)) name = `我的论文模板${suffix++}`; const result = await request("/v1/paper/profiles/create", "POST", { name, format_config: clone(source) }); const profile = result.saved_profile; if (!profile) throw new Error("PAPER_TEMPLATE_RESPONSE_INVALID"); writeSaved(profile); await loadProfiles(profile.profile_id); node("paper_profile_name").focus(); node("paper_profile_name").select();
  }

  async function deleteProfile() { if (!currentProfile || currentProfile.is_system) throw new Error("PAPER_PROFILE_SYSTEM_LOCKED"); if (typeof window.confirm === "function" && !window.confirm("确定删除当前自定义模板吗？")) return; const result = await request("/v1/paper/profiles/delete", "POST", { profile_id: currentProfile.profile_id }); if (!result || !result.active_profile) throw new Error("PAPER_TEMPLATE_RESPONSE_INVALID"); writeSaved(result.active_profile); await loadProfiles(result.active_profile_id); }
  async function restoreDefault() { await selectProfile("system:xizheng"); }
  function closeWindow() { closing = true; window.close(); }
  function showFailure(error) { if (closing) return; const code = stableErrorCode(error, "PAPER_SETTINGS_INITIALIZE_FAILED"); node("paper_dialog_error").textContent = errorMessage(code); log("ERROR", "paper.settings.failed", "论文模板设置操作失败", { error_code: code, error_type: error && error.name ? error.name : "Error" }); }

  async function initialize() { const startedAt = Date.now(); const response = await fetch("../runtime/config", { cache: "no-store", credentials: "same-origin" }); if (!response.ok) throw new Error("WPS_RUNTIME_CONFIG_LOAD_FAILED"); runtimeConfig = Object.freeze(await response.json()); await request("/v1/paper/profiles/initialize", "POST", {}); await loadProfiles(saved(STORAGE_KEYS.profile)); if (currentProfile) writeSaved(currentProfile); log("INFO", "paper.settings.opened", "论文格式设置窗口已初始化", { profile_count: profiles.length, profile_id: currentProfile.profile_id, duration_ms: Date.now() - startedAt }); }

  node("dialog_close").addEventListener("click", closeWindow); node("paper_settings_cancel").addEventListener("click", closeWindow); node("paper_profile_new").addEventListener("click", () => void newProfile().catch(showFailure)); node("paper_profile_default").addEventListener("click", () => void restoreDefault().catch(showFailure)); node("paper_profile_delete").addEventListener("click", () => void deleteProfile().catch(showFailure)); node("paper_settings_save").addEventListener("click", () => void saveProfile().catch(showFailure));
  node("paper_profile_select").addEventListener("change", () => void selectProfile(node("paper_profile_select").value).catch(showFailure));
  window.DocxToolPaperSettingsDialog = Object.freeze({ initialize, closeWindow, loadProfile, saveProfile, selectProfile }); void initialize().catch(showFailure);
}());
