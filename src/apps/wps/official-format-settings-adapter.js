/* WPS-owned Official settings host adapter. */
var globalObject = typeof globalThis !== "undefined" ? globalThis : (typeof window !== "undefined" ? window : this);
(globalObject.DocxToolOfficialSettingsWpsAdapter = {host: "wps"});
(function () {
  "use strict";

  const format = (typeof window !== "undefined" && window.DocxToolFormatConfig) || globalObject.DocxToolFormatConfig;
  const SYSTEM_PROFILE_ID = "system:default";
  const NEW_PROFILE_ID = "new:draft";
  const DEFAULT_CUSTOM_TEMPLATE_NAME = "自定义设置";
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
  let editorSnapshot = null;
  let rendering = false;
  let closing = false;
  let operationPending = false;
  let logSequence = 0;
  let initializeStage = "runtime_config";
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
      WPS_FORMAT_PROFILE_ACCOUNT_REQUIRED: "当前身份会话不可用，请重新启动 WPS一键排版工具后台程序；兼容账号模式请重新登录。",
      WPS_FORMAT_PROFILE_NAME_REQUIRED: "请输入模板名称。",
      WPS_FORMAT_PROFILE_NAME_TOO_LONG: "模板名称不能超过 80 个字符。",
      WPS_FORMAT_PROFILE_NAME_CONFLICT: "当前身份下已有同名模板，请更换名称。",
      WPS_FORMAT_PROFILE_NOT_FOUND: "模板不存在或当前身份无权访问，请重新选择。",
      WPS_FORMAT_PROFILE_SYSTEM_LOCKED: "系统默认模板不能删除。",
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
    }).then((response) => {
      if (!response.ok) console.warn("【公文格式设置】本地日志服务返回失败状态 | [WPS][format-settings] log.transport.failed", {http_status: response.status});
    }).catch((error) => {
      const errorType = error && typeof error.name === "string" && /^[A-Za-z_][A-Za-z0-9_]{0,79}$/.test(error.name) ? error.name : "Error";
      console.warn("【公文格式设置】日志传输未完成；未取得可用响应 | [WPS][format-settings] log.transport.failed", {error_type: errorType});
    });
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
    const { legacyPageAlignCount } = globalObject.DocxToolOfficialSettingsCore.apply(configValue, false) || {};
    if (legacyPageAlignCount) {
      const state = node("wpsTemplateState");
      state.hidden = false;
      state.textContent = `旧模板有 ${legacyPageAlignCount} 个段落样式误用了页码位置，已按原效果显示为左对齐。页码设置不变。`;
      log("WARNING", "wps.format_profile.alignment.normalized", "旧模板段落误用了页码位置，按原效果使用左对齐", {
        style_count: legacyPageAlignCount, stage: "profile_load"
      });
    }
  }

  function collect() {
    if (!globalObject.DocxToolOfficialSettingsCore?.collect) throw new Error("WPS_OFFICIAL_CORE_MISSING");
    return globalObject.DocxToolOfficialSettingsCore.collect();
  }

  function nextCustomTemplateName() {
    const names = new Set(profiles.map((profile) => String(profile.name || "").trim()).filter(Boolean));
    if (!names.has(DEFAULT_CUSTOM_TEMPLATE_NAME)) return DEFAULT_CUSTOM_TEMPLATE_NAME;
    let suffix = 2;
    while (names.has(`${DEFAULT_CUSTOM_TEMPLATE_NAME}${suffix}`)) suffix += 1;
    return `${DEFAULT_CUSTOM_TEMPLATE_NAME}${suffix}`;
  }

  function renderProfileOptions() {
    const options = profiles.map((profile) => {
      const option = document.createElement("option");
      option.value = profile.profile_id;
      option.textContent = profile.is_system ? "默认设置" : profile.name;
      return option;
    });
    if (isNewProfile) {
      const option = document.createElement("option");
      option.value = NEW_PROFILE_ID;
      option.textContent = String(node("settingPresetName").value || DEFAULT_CUSTOM_TEMPLATE_NAME).trim() || DEFAULT_CUSTOM_TEMPLATE_NAME;
      options.push(option);
    }
    node("templateSelect").replaceChildren(...options);
    node("templateSelect").value = isNewProfile ? NEW_PROFILE_ID : selectedProfileId;
  }

  function renderOperationControls() {
    const custom = !isNewProfile && selectedProfile && !selectedProfile.is_system;
    node("officialSettingsMount").setAttribute("aria-busy", String(operationPending));
    node("templateSelect").disabled = operationPending;
    node("wpsProfileDelete").disabled = operationPending || !custom;
    document.querySelector('[data-action="create-template"]').disabled = operationPending || isNewProfile;
    document.querySelector('[data-action="cancel-new-template"]').disabled = operationPending;
    document.querySelector('[data-action="reset"]').disabled = operationPending;
    document.querySelector('[data-action="save"]').disabled = operationPending;
    document.querySelectorAll('[data-action="cancel"]').forEach(button => { button.disabled = operationPending; });
  }

  async function runProfileOperation(work) {
    if (operationPending || closing) return;
    operationPending = true;
    renderOperationControls();
    try {
      return await work();
    } finally {
      operationPending = false;
      if (!closing) renderOperationControls();
    }
  }

  function renderTemplateControls() {
    const custom = !isNewProfile && selectedProfile && !selectedProfile.is_system;
    node("wpsTemplateNameField").hidden = !isNewProfile && !custom;
    node("wpsProfileDelete").hidden = false;
    document.querySelector('[data-action="cancel-new-template"]').hidden = !isNewProfile;
    renderOperationControls();
    const state = node("wpsTemplateState");
    state.hidden = !isNewProfile;
    state.textContent = isNewProfile
      ? `已添加“${String(node("settingPresetName").value || DEFAULT_CUSTOM_TEMPLATE_NAME).trim() || DEFAULT_CUSTOM_TEMPLATE_NAME}”草稿，可直接改名后保存，或取消新建。`
      : "";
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
    } finally {
      rendering = false;
    }
    // Record the actual rendered form, not the wire config: collecting may
    // canonicalize UI-only values. This lets Save detect edited style fields
    // even when a nested change event did not bubble up to editorRoot.
    editorSnapshot = JSON.stringify(collect());
    dirty = false;
    node("wpsDialogError").textContent = "";
  }

  function hasUnsavedEdits(current = null) {
    return dirty || editorSnapshot !== JSON.stringify(current || collect());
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

  async function switchProfileImpl() {
    const requestedId = node("templateSelect").value;
    const currentSelectValue = isNewProfile ? NEW_PROFILE_ID : selectedProfileId;
    if (requestedId === currentSelectValue) return;
    if (hasUnsavedEdits() && !window.confirm("当前模板有未保存修改，是否放弃修改并切换模板？")) {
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
    if (operationPending || closing) return;
    if (!initialized) throw new Error("WPS_FORMAT_DIALOG_NOT_READY");
    if (isNewProfile) { node("settingPresetName").focus(); return; }
    draftConfig = format.copyJson(collect());
    newProfileSourceId = selectedProfileId;
    selectedProfile = null;
    selectedProfileId = "";
    isNewProfile = true;
    rendering = true;
    try {
      node("settingPresetName").value = nextCustomTemplateName();
      node("settingPresetName").readOnly = false;
      renderProfileOptions();
      renderTemplateControls();
    } finally {
      rendering = false;
    }
    dirty = true;
    node("wpsDialogError").textContent = "";
    node("settingPresetName").focus();
    node("settingPresetName").select?.();
    log("INFO", "wps.format_profile.create.draft", "WPS 新格式模板草稿已创建", {
      profile_count: profiles.length,
      style_count: format.STYLE_NAMES.length
    });
  }

  async function cancelNewProfileImpl() {
    if (!isNewProfile) return;
    loadProfile(await fetchProfile(newProfileSourceId || SYSTEM_PROFILE_ID));
  }

  async function deleteProfileImpl() {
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
    if (closing || operationPending) return;
    log("INFO", "wps.format_settings.dialog.cancelled", "WPS 格式设置窗口已取消", {
      profile_id_short: (selectedProfileId || NEW_PROFILE_ID).slice(0, 16),
      profile_count: profiles.length,
      style_count: format.STYLE_NAMES.length
    });
    closeWindow();
  }

  async function restoreDefaultsImpl() {
    if (!initialized) throw new Error("WPS_FORMAT_DIALOG_NOT_READY");
    if (!isNewProfile && selectedProfile?.is_system) {
      if (!window.confirm("此操作会清除当前身份保存的系统模板自定义设置，并立即恢复内置默认值。确认继续？")) return;
      const response = await controlApi("/v1/format/profiles/system/reset", {});
      loadProfile(response.profile);
      node("wpsTemplateState").hidden = false;
      node("wpsTemplateState").textContent = "系统默认设置已恢复并保存。";
      return;
    }
    draftConfig = format.copyJson(defaultConfig);
    rendering = true;
    try { applyCore(draftConfig); }
    finally { rendering = false; }
    dirty = true;
    node("wpsDialogError").textContent = "";
  }

  async function saveSettingsImpl() {
    if (!initialized) throw new Error("WPS_FORMAT_DIALOG_NOT_READY");
    const next = collect();
    const edited = hasUnsavedEdits(next);
    let response;
    if (isNewProfile) {
      response = await controlApi("/v1/format/profiles/create", {
        name: node("settingPresetName").value,
        format_config: next
      });
    } else if (selectedProfile && selectedProfile.is_system) {
      response = edited
        ? await controlApi("/v1/format/profiles/update", {
            profile_id: SYSTEM_PROFILE_ID,
            name: selectedProfile.name || "系统默认",
            format_config: next
          })
        : await controlApi("/v1/format/profiles/select", { profile_id: SYSTEM_PROFILE_ID });
    } else if (edited) {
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
    const query = globalObject.location?.search;
    if (query) {
      const params = new URLSearchParams(query);
      const requestId = params.get("request_id") || "";
      if (requestId.startsWith("ribbon-") && params.get("document_path_hash")) {
        try {
          await controlApi("/v1/bridge/command", {
            request_id: requestId, command: "sync_quick_styles", source: "ribbon", pane_instance_id: "",
            host_generation: Number(params.get("host_generation")),
            host_context_id: params.get("host_context_id") || "",
            document_path_hash: params.get("document_path_hash") || "",
            format_config: selectedProfile.format_config
          });
        } catch (error) {
          node("wpsDialogError").textContent = "格式已保存，但 WPS 样式同步未能提交。请关闭窗口后重新打开格式设置并保存。";
          log("ERROR", "wps.format_profile.operation.failed", "格式已保存，样式同步请求失败", {
            error_code: stableErrorCode(error, "WPS_QUICK_STYLES_SYNC_FAILED"),
            error_type: error?.name || "Error"
          });
          return;
        }
      }
    }
    closeWindow();
  }

  const switchProfile = () => runProfileOperation(switchProfileImpl);
  const cancelNewProfile = () => runProfileOperation(cancelNewProfileImpl);
  const deleteProfile = () => runProfileOperation(deleteProfileImpl);
  function restoreDefaults() {
    if (operationPending || closing) return Promise.resolve();
    // Resetting a custom draft only changes local form state and completes immediately.
    return !isNewProfile && selectedProfile?.is_system
      ? runProfileOperation(restoreDefaultsImpl)
      : restoreDefaultsImpl();
  }
  const saveSettings = () => runProfileOperation(saveSettingsImpl);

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
      if (isNewProfile) {
        const option = Array.from(node("templateSelect").children || []).find((item) => item.value === NEW_PROFILE_ID);
        if (option) option.textContent = String(node("settingPresetName").value || DEFAULT_CUSTOM_TEMPLATE_NAME).trim() || DEFAULT_CUSTOM_TEMPLATE_NAME;
        renderTemplateControls();
      }
    }
  });
  const markEdited = (event) => {
    if (rendering || event.target === node("templateSelect") || event.target === node("settingPresetName")) return;
    dirty = true;
  };
  editorRoot.addEventListener("input", markEdited);
  editorRoot.addEventListener("change", markEdited);
  const saveButton = document.querySelector('[data-action="save"]');
  saveButton?.addEventListener("click", () => {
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
