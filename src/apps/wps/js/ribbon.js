(function () {
"use strict";

function onAddinLoad(ribbonUI) {
  var startedAt = Date.now();
  window.DocxToolEarlyLog("INFO", "ribbon", "ribbon.addin.load.enter", "WPS Ribbon 加载回调已进入", {
    ribbon_ui_available: Boolean(ribbonUI),
    application_available: Boolean(window.Application),
    host_runtime_present: Boolean(window.DocxToolHostRuntime)
  });
  var stage = "validate_application";
  try {
    if (!window.Application) throw new Error("WPS_APPLICATION_UNAVAILABLE");
    stage = "lookup_host_runtime";
    if (!window.DocxToolHostRuntime) throw new Error("LOCAL_APPLICATION_RUNTIME_NOT_READY");
    stage = "store_ribbon_ui";
    window.DocxToolHostRuntime.setRibbonUI(ribbonUI);
    stage = "host_start";
    window.DocxToolEarlyLog("INFO", "ribbon", "ribbon.addin.host_start.call", "开始调用 Host Runtime", {});
    window.DocxToolHostRuntime.start();
    window.DocxToolEarlyLog("INFO", "ribbon", "ribbon.addin.host_start.returned", "Host Runtime 调用已返回", {});
    window.DocxToolEarlyLog("INFO", "ribbon", "ribbon.addin.load.completed", "WPS Ribbon 加载完成", {
      duration_ms: Date.now() - startedAt
    });
    return true;
  } catch (error) {
    window.DocxToolEarlyLog("ERROR", "ribbon", "ribbon.addin.load.failed", "WPS Ribbon 加载失败", {
      stage: stage,
      error_type: error && error.name ? error.name : "Error",
      error_code: error && error.message ? error.message : "WPS_RIBBON_LOAD_FAILED"
    });
    throw error;
  }
}

function onAction(control) {
  var id = control && (control.Id || control.id) ? String(control.Id || control.id) : "";
  window.DocxToolHostRuntime.handleRibbonAction(id);
  return true;
}

function getActionEnabled(control) {
  var id = control && (control.Id || control.id) ? String(control.Id || control.id) : "";
  return window.DocxToolHostRuntime.getActionEnabled(id);
}

function getImage(control) {
  var id = control && (control.Id || control.id) ? String(control.Id || control.id) : "";
  switch (id) {
    case "cancel_apply": return "images/ribbon-cancel.svg";
    case "apply": return "images/ribbon-apply.svg";
    case "format_settings": return "images/ribbon-settings.svg";
    case "preview": return "images/ribbon-preview.svg";
    case "clear_preview": return "images/ribbon-clear-preview.svg";
    case "add_letterhead": return "images/ribbon-letterhead.svg";
    case "optional_tools":
    case "panel": return "images/taskpane.svg";
    default: return "";
  }
}

window.DocxToolRibbonCallbacks = Object.freeze({ onAddinLoad, onAction, getActionEnabled, getImage });
window.DocxToolEarlyLog("INFO", "ribbon", "ribbon.script.loaded", "Ribbon 回调实现已加载", {
  callbacks_registered: true
});
})();
