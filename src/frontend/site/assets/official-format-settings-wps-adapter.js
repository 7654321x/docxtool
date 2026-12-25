var globalObject = typeof globalThis !== "undefined" ? globalThis : (typeof window !== "undefined" ? window : this);
(globalObject.DocxToolOfficialSettingsWpsAdapter = {host: "wps"});
(function () {
  "use strict";

  const format = (typeof window !== "undefined" && window.DocxToolFormatConfig) || globalObject.DocxToolFormatConfig;
  const SYSTEM_PROFILE_ID = "system:default";
  const NEW_PROFILE_ID = "new:draft";
  let runtimeConfig = null;
  let profiles = [];
  let selectedProfile = null;
  let selectedProfileId = "";
  let newProfileSourceId = "";
  let draftConfig = null;
  let defaultConfig = null;
  let initialized = false;
  let isNewProfile = false;
  let dirty = false;
  let rendering = false;
  let closing = false;
  let logSequence = 0;
  let initializeStage = "runtime_config";
  const originalDisabled = new WeakMap();
  const SAFE_DETAIL_FIELDS = new Set([
    "config_version", "style_count", "duration_ms", "revision", "error_code",
    "error_type", "profile_count", "profile_id_short", "is_system", "stage",
    "reference_name"
  ]);

  function node(id) {
    const value = document.getElementById(id);
    if (!value) throw new Error("WPS_FORMAT_DIALOG_ELEMENT_MISSING");
    return value;
  }

  function stableErrorCode(error, fallback) {
    const message = error && typeof error.message === "string" ? error.message : "";
    return /^WPS_[A-Z0-9_]+$/.test(message) ? message : fallback;
  }

  function profileErrorMessage(code) {
    return {
      WPS_FORMAT_PROFILE_ACCOUNT_REQUIRED: "当前账号不可用，请重新登录。",
      WPS_FORMAT_PROFILE_NAME_REQUIRED: "请输入模板名称。",
      WPS_FORMAT_PROFILE_NAME_TOO_LONG: "模板名称不能超过 80 个字符。",
      WPS_FORMAT_PROFILE_NAME_CONFLICT: "当前账号已存在同名模板。",
      WPS_FORMAT_PROFILE_NOT_FOUND: "模板不存在或不属于当前账号。",
      WPS_FORMAT_PROFILE_SYSTEM_LOCKED: "系统默认模板不能直接修改，请先添加模板。",
      WPS_FORMAT_PROFILE_CONFIG_INVALID: "模板内容无效，未保存任何修改。",
      WPS_FORMAT_PROFILE_DATABASE_FAILED: "本地模板数据库操作失败，请关闭 WPS 后重新打开。",
      WPS_FORMAT_PROFILE_MIGRATION_FAILED: "旧格式设置迁移失败，请关闭 WPS 后重新打开。"
    }[code] || "本地格式服务异常，请关闭 WPS 后重新打开。";
  }

  function log(level, event, message, details) {
    const safeDetails = {};
    Object.keys(details || {}).forEach((key) => {
      const value = details[key];
      if (SAFE_DETAIL_FIELDS.has(key) && (["string", "number", "boolean"].includes(typeof value) || value == null)) safeDetails[key] = value;
    });
    safeDetails.event_sequence = ++logSequence;
    const line = `【公文格式设置】${message} | [WPS][format-settings] ${event}`;
    if (level === "ERROR") console.error(line, safeDetails);
    else if (level === "WARNING" || level === "WARN") console.warn(line, safeDetails);
    else console.log(line, safeDetails);
    if (!runtimeConfig || !runtimeConfig.controlBaseUrl || !runtimeConfig.sessionToken || typeof fetch !== "function") return;
    void fetch(`${runtimeConfig.controlBaseUrl}/v1/log`, {
      method: "POST",
      headers: { "Content-Type": "application/json", "Authorization": `Bearer ${runtimeConfig.sessionToken}` },
      body: JSON.stringify({ level, component: "format_settings", event, message, details: safeDetails }),
      keepalive: true
    }).catch(() => {});
  }

  async function controlApi(path, body, method) {
    if (!runtimeConfig || !runtimeConfig.controlBaseUrl || !runtimeConfig.sessionToken) {
      throw new Error("WPS_RUNTIME_CONFIG_MISSING");
    }
    const requestMethod = method || "POST";
    const startedAt=Date.now();const controller=typeof AbortController==="function"?new AbortController():null;let timer;
    let response;
    try { response=await Promise.race([fetch(`${runtimeConfig.controlBaseUrl}${path}`, {
      method: requestMethod,
      cache: "no-store",
      headers: {
        "Content-Type": "application/json",
        "Authorization": `Bearer ${runtimeConfig.sessionToken}`
      },
      body: requestMethod === "GET" ? undefined : JSON.stringify(body || {}),signal:controller?.signal
    }),new Promise((_,reject)=>{timer=setTimeout(()=>{controller?.abort();reject(new Error("WPS_CONTROL_REQUEST_TIMEOUT"));},8000);})]); }
    catch(error){if(error?.message==="WPS_CONTROL_REQUEST_TIMEOUT"||error?.name==="AbortError"){log("ERROR","wps.control.request.timeout","WPS 格式设置控制请求超时",{method:requestMethod,duration_ms:Date.now()-startedAt,stage:"official_control"});throw new Error("WPS_CONTROL_REQUEST_TIMEOUT");}throw error;}
    finally{clearTimeout(timer);}
    let payload;
    try { payload = await response.json(); }
    catch (error) { throw new Error("WPS_BRIDGE_RESPONSE_INVALID"); }
    if (!response.ok || !payload.ok) throw new Error(payload.error_code || "WPS_BRIDGE_REQUEST_FAILED");
    return payload.data;
  }

  function applyCore(configValue) {
    if (!globalObject.DocxToolOfficialSettingsCore?.apply) throw new Error("WPS_OFFICIAL_CORE_MISSING");
    globalObject.DocxToolOfficialSettingsCore.apply(configValue, false);
  }

  function collect() {
    if (!globalObject.DocxToolOfficialSettingsCore?.collect) throw new Error("WPS_OFFICIAL_CORE_MISSING");
    return globalObject.DocxToolOfficialSettingsCore.collect();
  }

  function renderProfileOptions() {
    const options = profiles.map((profile) => {
      const option = document.createElement("option");
      option.value = profile.profile_id;
      option.textContent = profile.is_system ? `${profile.name}（系统）` : profile.name;
      return option;
    });
    if (isNewProfile) {
      const option = document.createElement("option");
      option.value = NEW_PROFILE_ID;
      option.textContent = "新模板（未保存）";
      options.push(option);
    }
    node("templateSelect").replaceChildren(...options);
    node("templateSelect").value = isNewProfile ? NEW_PROFILE_ID : selectedProfileId;
  }

  function renderTemplateControls() {
    const custom = !isNewProfile && selectedProfile && !selectedProfile.is_system;
    node("wpsTemplateNameField").hidden = !isNewProfile && !custom;
    node("wpsProfileDelete").hidden = !custom;
    node("wpsProfileDelete").disabled = !custom;
    for (const action of ["save-new-template", "cancel-new-template"]) {
      document.querySelector(`[data-action="${action}"]`).hidden = !isNewProfile;
    }
    document.querySelector('[data-action="create-template"]').disabled = isNewProfile;
    const state = node("wpsTemplateState");
    const system = !isNewProfile && selectedProfile?.is_system;
    state.hidden = !isNewProfile && !system;
    state.textContent = isNewProfile ? "正在新建模板：输入名称后保存，或取消新建。"
      : system ? "系统模板仅版头可编辑；其他设置请先添加模板。" : "";
  }

  function setSystemReadOnly() {
    const locked = !isNewProfile && !!selectedProfile?.is_system;
    for (const id of ["settingStyles", "settingGlobal", "settingFeatures"]) {
      node(id).querySelectorAll("input, select, textarea, button").forEach((control) => {
        if (locked) {
          if (!originalDisabled.has(control)) originalDisabled.set(control, control.disabled);
          control.disabled = true;
        } else if (originalDisabled.has(control)) {
          control.disabled = originalDisabled.get(control);
          originalDisabled.delete(control);
        }
      });
    }
  }

  function loadProfile(profile) {
    if (!profile || typeof profile !== "object" || !profile.profile_id) {
      throw new Error("WPS_FORMAT_PROFILE_RESPONSE_INVALID");
    }
    selectedProfile = profile;
    selectedProfileId = String(profile.profile_id);
    isNewProfile = false;
    newProfileSourceId = "";
    draftConfig = format.copyJson(format.validateFormatConfig(profile.format_config));
    if (profile.is_system) defaultConfig = format.copyJson(draftConfig);
    rendering = true;
    try {
      renderProfileOptions();
      node("settingPresetName").value = String(profile.name || "");
      node("settingPresetName").readOnly = profile.is_system === true;
      renderTemplateControls();
      applyCore(draftConfig);
      setSystemReadOnly();
    } finally {
      rendering = false;
    }
    dirty = false;
    node("wpsDialogError").textContent = "";
  }

  function applyProfileResponse(response) {
    if (!response || !Array.isArray(response.profiles) || !response.active_profile) {
      throw new Error("WPS_FORMAT_PROFILE_RESPONSE_INVALID");
    }
    profiles = response.profiles.slice();
    const system = profiles.find((profile) => profile.profile_id === SYSTEM_PROFILE_ID);
    if (!system || !system.format_config) throw new Error("WPS_FORMAT_DEFAULT_CONFIG_INVALID");
    defaultConfig = format.copyJson(format.validateFormatConfig(system.format_config));
    loadProfile(response.active_profile);
  }

  async function fetchProfile(profileId) {
    const result = await controlApi(
      `/v1/format/profiles/detail?profile_id=${encodeURIComponent(profileId)}`,
      null,
      "GET"
    );
    if (!result || !result.profile) throw new Error("WPS_FORMAT_PROFILE_RESPONSE_INVALID");
    return result.profile;
  }

  async function switchProfile() {
    const requestedId = node("templateSelect").value;
    const currentSelectValue = isNewProfile ? NEW_PROFILE_ID : selectedProfileId;
    if (requestedId === currentSelectValue) return;
    if (dirty && !window.confirm("当前模板有未保存修改，是否放弃修改并切换模板？")) {
      node("templateSelect").value = currentSelectValue;
      return;
    }
    loadProfile(await fetchProfile(requestedId));
    log("INFO", "wps.format_profile.selected", "WPS 格式模板已在设置窗口中选择", {
      profile_id_short: requestedId.slice(0, 16),
      is_system: requestedId === SYSTEM_PROFILE_ID,
      profile_count: profiles.length
    });
  }

  function addProfile() {
    if (!initialized) throw new Error("WPS_FORMAT_DIALOG_NOT_READY");
    if (isNewProfile) { node("settingPresetName").focus(); return; }
    draftConfig = format.copyJson(collect());
    newProfileSourceId = selectedProfileId;
    selectedProfile = null;
    selectedProfileId = "";
    isNewProfile = true;
    rendering = true;
    try {
      renderProfileOptions();
      node("settingPresetName").value = "";
      node("settingPresetName").readOnly = false;
      renderTemplateControls();
      setSystemReadOnly();
    } finally {
      rendering = false;
    }
    dirty = true;
    node("wpsDialogError").textContent = "";
    node("settingPresetName").focus();
    log("INFO", "wps.format_profile.create.draft", "WPS 新格式模板草稿已创建", {
      profile_count: profiles.length,
      style_count: format.STYLE_NAMES.length
    });
  }

  async function cancelNewProfile() {
    if (!isNewProfile) return;
    loadProfile(await fetchProfile(newProfileSourceId || SYSTEM_PROFILE_ID));
  }

  async function deleteProfile() {
    if (!initialized) throw new Error("WPS_FORMAT_DIALOG_NOT_READY");
    if (isNewProfile) {
      loadProfile(await fetchProfile(newProfileSourceId || SYSTEM_PROFILE_ID));
      return;
    }
    if (!selectedProfile || selectedProfile.is_system) {
      throw new Error("WPS_FORMAT_PROFILE_SYSTEM_LOCKED");
    }
    if (!window.confirm("确定删除当前格式模板吗？此操作不会删除文档。")) return;
    const deletedId = selectedProfileId;
    const response = await controlApi("/v1/format/profiles/delete", { profile_id: deletedId });
    applyProfileResponse(response);
    log("INFO", "wps.format_profile.deleted", "WPS 本地格式模板已删除", {
      profile_id_short: deletedId.slice(0, 16),
      profile_count: profiles.length
    });
  }

  function closeWindow() {
    closing = true;
    window.close();
  }

  function cancelSettings() {
    if (closing) return;
    log("INFO", "wps.format_settings.dialog.cancelled", "WPS 格式设置窗口已取消", {
      profile_id_short: (selectedProfileId || NEW_PROFILE_ID).slice(0, 16),
      profile_count: profiles.length,
      style_count: format.STYLE_NAMES.length
    });
    closeWindow();
  }

  async function restoreDefaults() {
    if (!initialized) throw new Error("WPS_FORMAT_DIALOG_NOT_READY");
    if (!isNewProfile && selectedProfile?.is_system) {
      if (!window.confirm("恢复默认将立即清除当前账号已保存的系统版头，并放弃窗口内未保存的修改。是否继续？")) return;
      node("wpsTemplateState").textContent = "正在恢复系统默认版头…";
      let response;
      try { response = await controlApi("/v1/format/profiles/system-letterhead/reset", {}); }
      catch (error) {
        node("wpsTemplateState").textContent = dirty ? "版头仍未保存，请重试。" : "系统版头未恢复，请重试。";
        throw error;
      }
      loadProfile(response.profile);
      node("wpsTemplateState").hidden = false;
      node("wpsTemplateState").textContent = "系统版头已恢复默认并保存。";
      return;
    }
    draftConfig = format.copyJson(defaultConfig);
    rendering = true;
    try { applyCore(draftConfig); setSystemReadOnly(); }
    finally { rendering = false; }
    dirty = true;
    node("wpsDialogError").textContent = "";
    if (!isNewProfile) {
      node("wpsTemplateState").hidden = false;
      node("wpsTemplateState").textContent = "已恢复默认设置，尚未保存。";
    }
  }

  async function saveSettings() {
    if (!initialized) throw new Error("WPS_FORMAT_DIALOG_NOT_READY");
    const next = collect();
    let response;
    if (isNewProfile) {
      response = await controlApi("/v1/format/profiles/create", {
        name: node("settingPresetName").value,
        format_config: next
      });
    } else if (selectedProfile && selectedProfile.is_system) {
      node("wpsTemplateState").textContent = dirty ? "正在保存系统版头…" : "正在选择系统模板…";
      try {
        response = dirty
          ? await controlApi("/v1/format/profiles/system-letterhead/save", { letterhead: next.letterhead })
          : await controlApi("/v1/format/profiles/select", { profile_id: SYSTEM_PROFILE_ID });
      } catch (error) {
        node("wpsTemplateState").textContent = dirty ? "版头仍未保存，请重试。" : "系统模板未切换，请重试。";
        throw error;
      }
    } else if (dirty) {
      response = await controlApi("/v1/format/profiles/update", {
        profile_id: selectedProfileId,
        name: node("settingPresetName").value,
        format_config: next
      });
    } else {
      response = await controlApi("/v1/format/profiles/select", {
        profile_id: selectedProfileId
      });
    }
    applyProfileResponse(response);
    log("INFO", "wps.format_settings.dialog.saved", "WPS 格式模板已保存并设为当前模板", {
      config_version: String(selectedProfile.config_version || ""),
      style_count: format.STYLE_NAMES.length,
      revision: Number(selectedProfile.revision || 0),
      profile_id_short: selectedProfileId.slice(0, 16),
      profile_count: profiles.length
    });
    closeWindow();
  }

  function showOperationFailure(error, fallback) {
    const code = stableErrorCode(error, fallback);
    node("wpsDialogError").textContent = profileErrorMessage(code);
    log("ERROR", "wps.format_profile.operation.failed", "WPS 格式模板操作失败", {
      error_code: code,
      error_type: error && error.name ? error.name : "Error",
      profile_id_short: (selectedProfileId || NEW_PROFILE_ID).slice(0, 16)
    });
  }

  function showFailure(error) {
    const code = stableErrorCode(error, "WPS_FORMAT_DIALOG_INITIALIZE_FAILED");
    const referenceMatch = error && error.name === "ReferenceError"
      ? String(error.message || "").match(/^([A-Za-z_$][A-Za-z0-9_$]*) is not defined$/)
      : null;
    node("wpsDialogError").textContent = "本地格式服务异常，请关闭 WPS 后重新打开。";
    ["wpsProfileDelete", "templateSelect"].forEach((id) => {
      node(id).disabled = true;
    });
    log("ERROR", "wps.format_settings.dialog.open.failed", "WPS 格式设置窗口初始化失败", {
      error_code: code,
      error_type: error && error.name ? error.name : "Error",
      stage: initializeStage,
      reference_name: referenceMatch ? referenceMatch[1] : null
    });
  }

  async function initialize() {
    const startedAt = Date.now();
    if (!format) throw new Error("WPS_FORMAT_CONFIG_MODULE_UNAVAILABLE");
    initializeStage = "runtime_config";
    console.info("【公文设置】开始读取 WPS 运行配置 | official.runtime_config.fetch.start");
    const controller=typeof AbortController==="function"?new AbortController():null;let timer;
    const response = await Promise.race([fetch("./runtime/config", { cache: "no-store", credentials: "same-origin",signal:controller?.signal }),new Promise((_,reject)=>{timer=setTimeout(()=>{controller?.abort();reject(new Error("WPS_RUNTIME_CONFIG_LOAD_TIMEOUT"));},8000);})]).finally(()=>clearTimeout(timer));
    if (!response.ok) throw new Error("WPS_RUNTIME_CONFIG_LOAD_FAILED");
    runtimeConfig = Object.freeze(await response.json());
    console.info("【公文设置】WPS 运行配置读取完成 | official.runtime_config.fetch.completed");
    if (!globalObject.DocxToolOfficialSettingsCore?.init) throw new Error("WPS_OFFICIAL_CORE_MISSING");
    initializeStage = "core_init";
    console.info("【公文设置】开始初始化格式设置核心 | official.core.init.start");globalObject.DocxToolOfficialSettingsCore.init();console.info("【公文设置】格式设置核心初始化完成 | official.core.init.completed");
    initializeStage = "profiles_fetch";
    console.info("【公文设置】开始读取可用格式模板 | official.profiles.fetch.start");
    const profileResponse = await controlApi("/v1/format/profiles", null, "GET");
    console.info("【公文设置】格式模板响应读取完成 | official.profiles.fetch.completed");
    initializeStage = "profile_apply";
    applyProfileResponse(profileResponse);
    initialized = true;
    log("INFO", "wps.format_settings.dialog.opened", "WPS 格式设置窗口已初始化", {
      config_version: String(selectedProfile.config_version || ""),
      style_count: format.STYLE_NAMES.length,
      revision: Number(selectedProfile.revision || 0),
      profile_count: profiles.length,
      profile_id_short: selectedProfileId.slice(0, 16),
      duration_ms: Date.now() - startedAt
    });
  }

  function bind() {
  const editorRoot = node("officialSettingsMount");
  if (editorRoot.dataset.wpsBound) return;
  editorRoot.dataset.wpsBound = "true";
  document.querySelectorAll('[data-action="cancel"]').forEach(button => button.addEventListener("click", cancelSettings));
  document.querySelector('[data-action="reset"]')?.addEventListener("click", () => {
    void restoreDefaults().catch((error) => showOperationFailure(error, "WPS_FORMAT_SETTINGS_RESTORE_FAILED"));
  });
  document.querySelector('[data-action="create-template"]')?.addEventListener("click", () => {
    try { addProfile(); } catch (error) { showOperationFailure(error, "WPS_FORMAT_PROFILE_CREATE_FAILED"); }
  });
  document.querySelector('[data-action="save-new-template"]')?.addEventListener("click", () => {
    void saveSettings().catch((error) => showOperationFailure(error, "WPS_FORMAT_PROFILE_SAVE_FAILED"));
  });
  document.querySelector('[data-action="cancel-new-template"]')?.addEventListener("click", () => {
    void cancelNewProfile().catch((error) => showOperationFailure(error, "WPS_FORMAT_PROFILE_SELECT_FAILED"));
  });
  node("wpsProfileDelete").addEventListener("click", () => {
    void deleteProfile().catch((error) => showOperationFailure(error, "WPS_FORMAT_PROFILE_DELETE_FAILED"));
  });
  node("templateSelect").addEventListener("change", () => {
    void switchProfile().catch((error) => showOperationFailure(error, "WPS_FORMAT_PROFILE_SELECT_FAILED"));
  });
  node("settingPresetName").addEventListener("input", () => {
    if (!rendering) {
      dirty = true;
      if (!isNewProfile) {
        node("wpsTemplateState").hidden = false;
        node("wpsTemplateState").textContent = "模板名称已修改，尚未保存。";
      }
    }
  });
  const markEdited = (event) => {
    if (rendering || event.target === node("templateSelect") || event.target === node("settingPresetName")) return;
    if (selectedProfile?.is_system && !isNewProfile && !event.target.closest("#settingLetterhead")) return;
    dirty = true;
    if (!isNewProfile) {
      node("wpsTemplateState").hidden = false;
      node("wpsTemplateState").textContent = selectedProfile?.is_system
        ? "版头已修改，尚未保存；其他设置请先添加模板。" : "设置已修改，尚未保存。";
    }
  };
  editorRoot.addEventListener("input", markEdited);
  editorRoot.addEventListener("change", markEdited);
  document.querySelector('[data-action="save-template"]')?.addEventListener("click", () => {
    void saveSettings().catch((error) => showOperationFailure(error, "WPS_FORMAT_PROFILE_SAVE_FAILED"));
  });
  document.querySelector('[data-action="save"]')?.addEventListener("click", () => {
    void saveSettings().catch((error) => showOperationFailure(error, "WPS_FORMAT_SETTINGS_SAVE_FAILED"));
  });

  }

  window.DocxToolFormatSettingsDialog = {
    initialize,
    restoreDefaults,
    saveSettings,
    cancelSettings,
    addProfile,
    deleteProfile,
    switchProfile,
    collect
  };
  globalObject.DocxToolOfficialSettingsWpsAdapter.initialize = async function () {
    bind();
    try{return await initialize();}catch(error){showFailure(error);throw error;}
  };
})();
