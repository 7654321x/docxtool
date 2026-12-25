"use strict";

function ribbonCallbacks() {
  if (!window.DocxToolRibbonCallbacks) throw new Error("WPS_RIBBON_CALLBACKS_NOT_READY");
  return window.DocxToolRibbonCallbacks;
}

function OnAddinLoad(ribbonUI) {
  return ribbonCallbacks().onAddinLoad(ribbonUI);
}

function OnAction(control) {
  return ribbonCallbacks().onAction(control);
}

function GetApplyLabel() {
  // WPS can ask for the label before asynchronous Host bootstrap completes.
  return window.DocxToolHostRuntime ? window.DocxToolHostRuntime.getApplyLabel() : "一键排版";
}

function GetCancelVisible() {
  return Boolean(window.DocxToolHostRuntime && window.DocxToolHostRuntime.getActionEnabled("cancel_apply"));
}

function GetOptionalToolsVisible() {
  return Boolean(window.DocxToolHostRuntime && window.DocxToolHostRuntime.getOptionalToolsLabel());
}

function GetOptionalToolsLabel() {
  return (window.DocxToolHostRuntime && window.DocxToolHostRuntime.getOptionalToolsLabel()) || "更多工具";
}

function GetActionEnabled(control) {
  return ribbonCallbacks().getActionEnabled(control);
}

function GetImage(control) {
  return ribbonCallbacks().getImage(control);
}

window.OnAddinLoad = OnAddinLoad;
window.OnAction = OnAction;
window.GetApplyLabel = GetApplyLabel;
window.GetCancelVisible = GetCancelVisible;
window.GetOptionalToolsVisible = GetOptionalToolsVisible;
window.GetOptionalToolsLabel = GetOptionalToolsLabel;
window.GetActionEnabled = GetActionEnabled;
window.GetImage = GetImage;

(function () {
  "use strict";

  var bootstrapId = "bootstrap-" + Date.now().toString(36) + "-" + Math.random().toString(36).slice(2, 9);
  var scriptVersion = "112";

  function bootstrapLog(level, event, message, details) {
    if (typeof window.DocxToolEarlyLog === "function") {
      window.DocxToolEarlyLog(level, "bootstrap", event, message, details || {});
      return;
    }
    var line = "【WPS 启动】" + message + " | [WPS][bootstrap] " + event;
    if (level === "ERROR") console.error(line, details || {});
    else console.log(line, details || {});
  }

  function scriptLoaded(label) {
    bootstrapLog("INFO", "bootstrap." + label + ".loaded", "WPS 启动子脚本已加载", { page_version: scriptVersion });
  }

  function scriptFailed(label) {
    bootstrapLog("ERROR", "bootstrap." + label + ".failed", "WPS 启动子脚本加载失败", {});
  }

  function loadScript(source, label) {
    bootstrapLog("INFO", "bootstrap." + label + ".load.start", "开始加载 WPS 启动子脚本", {});
    try {
      return new Promise(function (resolve, reject) {
        var script = document.createElement("script");
        // Host modules must not be reused from a previous WPS add-in release.
        script.src = source + (source.includes("?") ? "&" : "?") + "v=" + scriptVersion;
        script.onload = function () { scriptLoaded(label); resolve(); };
        script.onerror = function () { scriptFailed(label); reject(new Error("WPS_BOOTSTRAP_SCRIPT_LOAD_FAILED")); };
        document.head.appendChild(script);
      });
    } catch (error) {
      scriptFailed(label);
      throw error;
    }
  }

  window.DocxToolBootstrapId = bootstrapId;
  window.DocxToolBootstrapScriptLoaded = scriptLoaded;
  console.log("【WPS 启动】WPS 主启动脚本已加载 | [WPS][bootstrap] bootstrap.main.loaded", {
    bootstrap_id: bootstrapId,
    application_available: Boolean(window.Application),
    document_ready_state: document.readyState
  });
  (async function () {
    bootstrapLog("INFO", "bootstrap.runtime_config.load.start", "开始读取同源 WPS 运行配置", {});
    var response = await fetch("runtime/config", { cache: "no-store", credentials: "same-origin" });
    if (!response.ok) throw new Error("WPS_RUNTIME_CONFIG_LOAD_FAILED");
    window.DocxToolWpsConfig = Object.freeze(await response.json());
    bootstrapLog("INFO", "bootstrap.runtime_config.loaded", "同源 WPS 运行配置已读取", {});
    await loadScript("js/bootstrap-log.js", "bootstrap_log");
    bootstrapLog("INFO", "bootstrap.main.loaded", "WPS 主启动脚本已加载", {
      bootstrap_id: bootstrapId,
      application_available: Boolean(window.Application),
      document_ready_state: document.readyState,
      page_version: scriptVersion
    });
    await loadScript("js/user-error-messages.js", "user_error_messages");
    if (!window.DocxToolUserErrors) throw new Error("WPS_USER_ERROR_MESSAGES_UNAVAILABLE");
    await loadScript("host_runtime/roles.js", "host_roles");
    await loadScript("host_runtime/diagnostics.js", "host_diagnostics");
    await loadScript("host_runtime/quick_styles.js", "quick_styles");
    await loadScript("host_runtime/native_formatter.js", "native_formatter");
    await loadScript("host_runtime/native_formatter_loader.js", "native_formatter_loader");
    await loadScript("host_runtime/native_letterhead.js", "native_letterhead");
    await loadScript("host-runtime.js", "host_runtime");
    await loadScript("js/ribbon.js", "ribbon");
    await loadScript("js/bootstrap-complete.js", "complete");
  })().catch(function (error) {
    bootstrapLog("ERROR", "bootstrap.main.failed", "WPS 启动失败", { error_code: error.message || "WPS_BOOTSTRAP_FAILED" });
  });
})();
