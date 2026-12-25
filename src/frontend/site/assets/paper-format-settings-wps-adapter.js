(function (root) {
  "use strict";

  const core = root.DocxToolPaperSettingsCore;
  const app = root.Application;
  const keys = {
    profile: "docxtool_wps_paper_profile_id_v1",
    template: "docxtool_wps_paper_template_id_v1",
    revision: "docxtool_wps_paper_profile_revision_v1",
  };
  let runtime = null;
  let profiles = [];
  let current = null;
  let closing = false;

  const node = (id) => document.getElementById(id);
  const clone = (value) => JSON.parse(JSON.stringify(value));
  const stableCode = (error, fallback) => /^[A-Z][A-Z0-9_]+$/.test(String(error?.message || "")) ? error.message : fallback;

  function storage() {
    if (!app?.PluginStorage) throw new Error("WPS_PAPER_SETTINGS_STORAGE_UNAVAILABLE");
    return app.PluginStorage;
  }
  function saved(key) { try { return String(storage().getItem(key) || "").trim(); } catch (_) { return ""; } }
  function remember(profile) {
    storage().setItem(keys.profile, profile.profile_id);
    storage().setItem(keys.template, profile.template_id);
    storage().setItem(keys.revision, String(profile.revision));
  }
  async function request(path, method = "GET", body = null) {
    if (!runtime?.controlBaseUrl || !runtime?.sessionToken) throw new Error("WPS_RUNTIME_CONFIG_MISSING");
    const response = await fetch(runtime.controlBaseUrl + path, {
      method,
      cache: "no-store",
      headers: {"Content-Type": "application/json", Authorization: "Bearer " + runtime.sessionToken},
      body: body === null ? undefined : JSON.stringify(body),
    });
    const payload = await response.json();
    if (!response.ok || !payload?.ok) throw new Error(payload?.error?.code || "WPS_CONTROL_REQUEST_FAILED");
    return payload.data;
  }
  function log(level, event, message, details = {}) {
    const line = `[WPS][paper-settings] ${event} | ${message}`;
    (level === "ERROR" ? console.error : level === "WARNING" ? console.warn : console.log)(line, details);
    if (runtime?.controlBaseUrl && runtime?.sessionToken) void fetch(runtime.controlBaseUrl + "/v1/log", {
      method: "POST", keepalive: true,
      headers: {"Content-Type": "application/json", Authorization: "Bearer " + runtime.sessionToken},
      body: JSON.stringify({level, component: "paper_settings", event, message, details}),
    }).catch(() => {});
  }
  function profileElements(profile) {
    const name = node("paper_profile_name");
    if (name) { name.value = profile.is_system ? "" : profile.name || ""; name.placeholder = profile.is_system ? "保存时填写自定义模板名称" : "模板名称"; }
    const select = node("paper_profile_select"); if (select) select.value = profile.profile_id;
    const remove = node("paper_profile_delete"); if (remove) remove.disabled = profile.is_system || String(profile.profile_id).startsWith("draft:");
  }
  function catalog() {
    return profiles.filter((item) => item.format_config).map((item) => ({id: item.profile_id, name: item.name, version: item.version, details: clone(item.format_config)}));
  }
  function show(profile) {
    current = profile;
    profileElements(profile);
    core.setCatalog(catalog(), profile.profile_id);
    core.open(profile.profile_id);
    return profile;
  }
  async function detail(profileId) {
    const result = await request("/v1/paper/profiles/detail?profile_id=" + encodeURIComponent(profileId));
    if (!result?.profile?.format_config) throw new Error("PAPER_TEMPLATE_RESPONSE_INVALID");
    const index = profiles.findIndex((item) => item.profile_id === profileId);
    if (index >= 0) profiles[index] = result.profile; else profiles.push(result.profile);
    return result.profile;
  }
  async function loadProfiles(preferred = "") {
    const result = await request("/v1/paper/profiles");
    profiles = Array.isArray(result?.profiles) ? result.profiles.slice() : [];
    const id = preferred && profiles.some((item) => item.profile_id === preferred) ? preferred : result?.active_profile_id || profiles[0]?.profile_id;
    if (!id) throw new Error("PAPER_TEMPLATE_RESPONSE_INVALID");
    const select = node("paper_profile_select");
    if (select) {
      select.replaceChildren(...profiles.map((item) => { const option = document.createElement("option"); option.value = item.profile_id; option.textContent = item.name; return option; }));
    }
    return show(await detail(id));
  }
  async function selectProfile(profileId) { return show(await detail(profileId)); }
  async function activateProfile(profileId = current?.profile_id || "") {
    if (!profileId || profileId.startsWith("draft:")) throw new Error("PAPER_PROFILE_REQUIRED");
    const result = await request("/v1/paper/profiles/select", "POST", {profile_id: profileId});
    if (!result?.active_profile) throw new Error("PAPER_TEMPLATE_RESPONSE_INVALID");
    remember(result.active_profile);
    await loadProfiles(result.active_profile_id);
    return result.active_profile;
  }
  function collectConfig() {
    const value = core.currentConfig();
    if (!value) throw new Error("PAPER_PROFILE_CONFIG_INVALID");
    return clone(value);
  }
  async function saveProfile() {
    const config = collectConfig();
    const name = String(node("paper_profile_name")?.value || "").trim();
    if (!name) throw new Error("PAPER_PROFILE_NAME_REQUIRED");
    const create = current.is_system || String(current.profile_id).startsWith("draft:");
    const body = {name, format_config: config};
    if (!create) Object.assign(body, {profile_id: current.profile_id, revision: current.revision});
    const result = await request(create ? "/v1/paper/profiles/create" : "/v1/paper/profiles/update", "POST", body);
    if (!result?.saved_profile) throw new Error("PAPER_TEMPLATE_RESPONSE_INVALID");
    await loadProfiles(result.saved_profile.profile_id);
    return result.saved_profile;
  }
  async function saveAndApply() { const profile = await saveProfile(); return activateProfile(profile.profile_id); }
  async function newProfile() {
    if (!current) throw new Error("PAPER_TEMPLATE_RESPONSE_INVALID");
    const draft = {profile_id: "draft:" + current.template_id, name: "我的论文模板", is_system: false, template_id: current.template_id, version: current.version, revision: 0, format_config: collectConfig()};
    profiles.push(draft); show(draft);
    const input = node("paper_profile_name"); if (input) { input.value = draft.name; input.focus(); input.select(); }
    return draft;
  }
  async function deleteProfile() {
    if (!current || current.is_system || String(current.profile_id).startsWith("draft:")) throw new Error("PAPER_PROFILE_SYSTEM_LOCKED");
    const result = await request("/v1/paper/profiles/delete", "POST", {profile_id: current.profile_id});
    if (!result?.active_profile) throw new Error("PAPER_TEMPLATE_RESPONSE_INVALID");
    remember(result.active_profile); return loadProfiles(result.active_profile_id);
  }
  async function restoreDefault() {
    const profile = await detail("system:" + current.template_id);
    current = {...current, format_config: clone(profile.format_config)};
    const index = profiles.findIndex((item) => item.profile_id === current.profile_id); if (index >= 0) profiles[index] = current;
    show(current); core.reset(); return collectConfig();
  }
  function closeWindow() { closing = true; root.close(); }
  function showFailure(error) {
    if (closing) return;
    const code = stableCode(error, "PAPER_SETTINGS_FAILED");
    const target = node("paper_dialog_error"); if (target) target.textContent = "论文格式设置暂时无法完成，请关闭 WPS 后重新打开。";
    log("ERROR", "paper.settings.failed", "论文格式设置操作失败", {error_code: code, error_type: error?.name || "Error"});
  }
  async function initialize() {
    if (!core?.configure || !core?.setCatalog) throw new Error("PAPER_SETTINGS_CORE_MISSING");
    core.configure({readOverlays: () => ({}), writeOverlays: () => {}});
    const response = await fetch("../runtime/config", {cache: "no-store", credentials: "same-origin"});
    if (!response.ok) throw new Error("WPS_RUNTIME_CONFIG_LOAD_FAILED");
    runtime = Object.freeze(await response.json());
    await request("/v1/paper/profiles/initialize", "POST", {});
    await loadProfiles(saved(keys.profile));
  }

  const api = Object.freeze({host: "wps", initialize, closeWindow, loadProfile: selectProfile, saveProfile, saveAndApply, selectProfile, activateProfile, restoreDefault, newProfile, deleteProfile, collectConfig});
  root.DocxToolPaperSettingsWpsAdapter = api;
  root.DocxToolPaperSettingsDialog = api;
  if (root.window && root.window !== root) root.window.DocxToolPaperSettingsDialog = api;
  root.cancelPaperSettings = closeWindow;
  root.savePaperSettings = () => void saveProfile().catch(showFailure);
}(globalThis));
