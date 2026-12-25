(function () {
  "use strict";

  const app = window.Application;
  const config = window.DocxToolWpsConfig || {};
  const modeModule = window.DocxToolTaskpaneModes;
  if (!modeModule || typeof modeModule.normalizeModeVisibility !== "function") {
    throw new Error("WPS_TASKPANE_MODE_MODULE_UNAVAILABLE");
  }
  const MODE_ORDER = modeModule.MODE_ORDER;
  const normalizeModeVisibility = modeModule.normalizeModeVisibility;
  const modeVisibility = normalizeModeVisibility(config.modeVisibility);
  // Optional tools never expose the old official-format sidebar. The URL
  // can narrow the configured modes, but cannot enable a disabled feature.
  if ((modeVisibility.paper || modeVisibility.reader) &&
      new URL(window.location.href).searchParams.get("tools") === "1") modeVisibility.format = false;
  const userErrors = window.DocxToolUserErrors;
  if (!userErrors || typeof userErrors.messageForCode !== "function") {
    throw new Error("WPS_USER_ERROR_MESSAGES_UNAVAILABLE");
  }
  const TASKPANE_KEY = "docxtool_wps_taskpane_id_v1";
  const TASKPANE_VERSION_KEY = "docxtool_wps_taskpane_version_v1";
  const PAPER_TEMPLATE_KEY = "docxtool_wps_paper_template_id_v1";
  const PAPER_PROFILE_KEY = "docxtool_wps_paper_profile_id_v1";
  const PAPER_PROFILE_REVISION_KEY = "docxtool_wps_paper_profile_revision_v1";
  const paneInstanceId = `pane-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 9)}`;
  let lastStatus = "";
  let currentState = {};
  let hostGeneration = 0;
  let stateRevision = 0;
  let pendingRequestId = "";
  let preparingRequest = false;
  let pendingRequestedAt = 0;
  let pendingClaimed = false;
  let pendingAckTimedOut = false;
  let logSequence = 0;
  let logTransportFailureReported = false;
  let logTransportUnavailableReported = false;
  let stateWaitStopped = false;
  let stateWaitInFlight = false;
  let lastHeaderLayoutProblem = "";
  let layoutSettled = false;
  let panelReadySubmitted = false;
  let panelReadyCompleted = false;
  let panelReadyRequestId = "";
  let machineApplyAvailable = false;
  let lastMachineStatusKey = "";
  let activeMode = "format";
  let paperTemplates = [];
  let paperTemplatesLoaded = false;
  let paperTemplatesLoading = null;
  let currentPaperTemplateId = "";
  let currentPaperProfileId = "";
  let currentPaperProfileRevision = 0;
  let defaultFormatConfig = null;
  let currentFormatConfig = null;
  let formatConfigVersion = "";
  let formatConfigRevision = -1;
  let formatProfilesInitialized = false;
  let currentFormatProfileId = "";
  const formatContract = window.DocxToolFormatConfig;
  const layoutDiagnosticsStartedAt = Date.now();
  const lifecycleEventCounts = Object.create(null);
  const REQUEST_ACK_TIMEOUT_MS = 5000;
  const PANEL_READY_TERMINAL_TIMEOUT_MS = 30000;
  const LAYOUT_EVENT_LIMIT = 4;
  const LAYOUT_PROBE_DELAYS_MS = [100, 500, 1000];
  const SAFE_DETAIL_FIELDS = new Set([
    "active_element_id", "active_element_tag", "actual_delay_ms", "apply_available", "at_end", "book_count", "body_client_height", "body_client_width",
    "block_count", "body_scroll_height", "body_scroll_top", "body_scroll_width", "command", "content_bottom",
    "chapter_end_offset", "chapter_index", "content_client_height", "content_client_width", "content_end_offset", "content_height", "content_scroll_height",
    "content_scroll_top", "content_top", "current_status", "device_pixel_ratio", "document_client_height",
    "document_client_width", "document_has_focus", "document_ready_state",
    "direction", "document_scroll_height", "document_scroll_width", "end_offset", "error_code", "error_type", "event_sequence", "header_bottom",
    "header_clipped_top", "header_display", "header_height", "header_offset_top", "header_position",
    "header_top", "header_visibility", "host_ready", "inner_height", "inner_width", "layout_event_count",
    "outer_height", "outer_width", "page_persisted", "page_x_offset", "page_y_offset",
    "pane_instance_id", "paragraph_count", "pending_present", "previous_status", "readback_present", "reason", "reader_client_height",
    "request_id", "request_status", "result_sync_error_code", "result_sync_status", "stage", "cause_event", "root_scroll_top", "bridge_ready",
    "command_sequence", "generation_changed", "host_generation",
    "reader_scroll_height", "reader_scroll_top", "rendered_paragraph_count", "requested_start_offset", "scheduled_delay_ms", "start_offset", "state_revision", "state_wait_in_flight", "state_wait_stopped", "target_in_current_window", "target_offset", "text_chars", "timer_drift_ms", "navigation_mode", "overlap_px", "page_distance_px", "progress_offset", "progress_percent", "scroll_top_before", "scroll_top_after", "line_height_px", "speed", "previous_window_end_offset",
    "top_element_id", "top_element_tag", "trigger", "visibility_state", "visual_viewport_height",
    "visual_viewport_offset_top", "visual_viewport_page_top", "visual_viewport_width", "wait_timed_out",
    "frame_element_present", "header_offset_height", "header_opacity", "header_overflow",
    "header_transform", "header_z_index", "physical_header_height", "physical_inner_height",
    "network_available", "pending_result_count", "physical_inner_width", "screen_avail_height", "screen_avail_left", "screen_avail_top",
    "screen_avail_width", "screen_height", "screen_width", "window_screen_left",
    "window_screen_top", "window_screen_x", "window_screen_y", "window_top_is_self", "book_id_short", "config_version", "style_count",
    "revision", "dialog_width", "dialog_height", "modal", "is_child_window", "need_raise", "duration_ms",
    "profile_count", "profile_id_short", "legacy_imported", "format_profiles_initialized", "method", "route", "notification_count",
    "pending_notification_count", "acknowledged_count", "template_id", "template_version", "template_count"
  ]);

  function node(id) {
    const value = document.getElementById(id);
    if (!value) throw new Error("TASKPANE_ELEMENT_MISSING");
    return value;
  }

  const taskpaneApplyVisible = !node("apply").hidden;

  function enabledModes() {
    return MODE_ORDER.filter((mode) => modeVisibility[mode] === true);
  }

  function applyModeVisibility() {
    const availableModes = enabledModes();
    if (!availableModes.includes(activeMode)) activeMode = availableModes[0];
    document.body.dataset.activeMode = activeMode;
    const tabs = node("content").querySelector(".mode-tabs");
    if (tabs && tabs.style) {
      tabs.hidden = availableModes.length <= 1;
      tabs.style.gridTemplateColumns = `repeat(${availableModes.length}, minmax(0, 1fr))`;
    }
    MODE_ORDER.forEach((mode) => {
      const enabled = modeVisibility[mode] === true;
      const tab = node(`${mode}_mode_tab`);
      const panel = node(`${mode}_mode`);
      tab.hidden = !enabled;
      tab.setAttribute("aria-hidden", enabled ? "false" : "true");
      tab.setAttribute("aria-selected", enabled && mode === activeMode ? "true" : "false");
      tab.setAttribute("tabindex", enabled && mode === activeMode ? "0" : "-1");
      tab.classList.toggle("primary", enabled && mode === activeMode);
      panel.hidden = !enabled || mode !== activeMode;
    });
  }

  function storage() {
    if (!app || !app.PluginStorage) throw new Error("WPS_PLUGIN_STORAGE_UNAVAILABLE");
    return app.PluginStorage;
  }

  function viewportDetails(stage) {
    return {
      stage,
      root_scroll_top: Number(document.documentElement.scrollTop || 0),
      body_scroll_top: Number(document.body.scrollTop || 0),
      content_scroll_top: Number(node("content").scrollTop || 0)
    };
  }

  function rounded(value) {
    const numeric = Number(value);
    return Number.isFinite(numeric) ? Math.round(numeric) : 0;
  }

  function layoutDetails(stage, trigger, extras) {
    const root = document.documentElement;
    const body = document.body;
    const header = node("taskpane_header");
    const content = node("content");
    const headerRect = header.getBoundingClientRect();
    const contentRect = content.getBoundingClientRect();
    const visualViewport = window.visualViewport;
    const screenInfo = window.screen || {};
    const visualTop = visualViewport ? rounded(visualViewport.offsetTop) : 0;
    const activeElement = document.activeElement;
    const topElement = document.elementFromPoint(8, 8);
    const headerStyle = window.getComputedStyle(header);
    return Object.assign({
      stage,
      trigger,
      root_scroll_top: rounded(root.scrollTop),
      body_scroll_top: rounded(body.scrollTop),
      content_scroll_top: rounded(content.scrollTop),
      inner_width: rounded(window.innerWidth),
      inner_height: rounded(window.innerHeight),
      outer_width: rounded(window.outerWidth),
      outer_height: rounded(window.outerHeight),
      window_screen_x: rounded(window.screenX),
      window_screen_y: rounded(window.screenY),
      window_screen_left: rounded(window.screenLeft),
      window_screen_top: rounded(window.screenTop),
      screen_width: rounded(screenInfo.width),
      screen_height: rounded(screenInfo.height),
      screen_avail_width: rounded(screenInfo.availWidth),
      screen_avail_height: rounded(screenInfo.availHeight),
      screen_avail_left: rounded(screenInfo.availLeft),
      screen_avail_top: rounded(screenInfo.availTop),
      window_top_is_self: !window.top || window.top === window,
      frame_element_present: Boolean(window.frameElement),
      page_x_offset: rounded(window.pageXOffset),
      page_y_offset: rounded(window.pageYOffset),
      device_pixel_ratio: Number(window.devicePixelRatio || 1),
      physical_inner_width: rounded(window.innerWidth * Number(window.devicePixelRatio || 1)),
      physical_inner_height: rounded(window.innerHeight * Number(window.devicePixelRatio || 1)),
      visual_viewport_width: visualViewport ? rounded(visualViewport.width) : 0,
      visual_viewport_height: visualViewport ? rounded(visualViewport.height) : 0,
      visual_viewport_offset_top: visualTop,
      visual_viewport_page_top: visualViewport ? rounded(visualViewport.pageTop) : 0,
      document_client_width: rounded(root.clientWidth),
      document_client_height: rounded(root.clientHeight),
      document_scroll_width: rounded(root.scrollWidth),
      document_scroll_height: rounded(root.scrollHeight),
      body_client_width: rounded(body.clientWidth),
      body_client_height: rounded(body.clientHeight),
      body_scroll_width: rounded(body.scrollWidth),
      body_scroll_height: rounded(body.scrollHeight),
      header_top: rounded(headerRect.top),
      header_bottom: rounded(headerRect.bottom),
      header_height: rounded(headerRect.height),
      header_offset_top: rounded(header.offsetTop),
      header_offset_height: rounded(header.offsetHeight),
      header_clipped_top: headerRect.height <= 0 || headerRect.top < visualTop || headerRect.bottom <= visualTop,
      header_display: String(headerStyle.display || ""),
      header_position: String(headerStyle.position || ""),
      header_visibility: String(headerStyle.visibility || ""),
      header_opacity: String(headerStyle.opacity || ""),
      header_overflow: String(headerStyle.overflow || ""),
      header_transform: String(headerStyle.transform || ""),
      header_z_index: String(headerStyle.zIndex || ""),
      physical_header_height: rounded(headerRect.height * Number(window.devicePixelRatio || 1)),
      content_top: rounded(contentRect.top),
      content_bottom: rounded(contentRect.bottom),
      content_height: rounded(contentRect.height),
      content_client_width: rounded(content.clientWidth),
      content_client_height: rounded(content.clientHeight),
      content_scroll_height: rounded(content.scrollHeight),
      document_ready_state: String(document.readyState || ""),
      visibility_state: String(document.visibilityState || ""),
      document_has_focus: Boolean(document.hasFocus()),
      active_element_id: activeElement && activeElement.id ? String(activeElement.id) : "",
      active_element_tag: activeElement && activeElement.tagName ? String(activeElement.tagName) : "",
      top_element_id: topElement && topElement.id ? String(topElement.id) : "",
      top_element_tag: topElement && topElement.tagName ? String(topElement.tagName) : "",
      state_wait_in_flight: stateWaitInFlight,
      state_wait_stopped: stateWaitStopped
    }, extras || {});
  }

  function logHeaderLayoutProblem(details) {
    const currentProblem = details.header_height <= 0
      ? "zero_height"
      : details.header_clipped_top
        ? "clipped_top"
        : "";
    if (currentProblem === lastHeaderLayoutProblem) return;
    if (!currentProblem) {
      if (lastHeaderLayoutProblem) {
        log("INFO", "taskpane.layout.header_recovered", "任务窗格顶部区域恢复到可视范围", Object.assign({}, details, {
          previous_status: lastHeaderLayoutProblem
        }));
      }
      lastHeaderLayoutProblem = "";
      return;
    }
    lastHeaderLayoutProblem = currentProblem;
    if (currentProblem === "zero_height") {
      log("WARNING", "taskpane.layout.header_zero_height", "任务窗格顶部区域高度为零", Object.assign({}, details, {
        error_code: "WPS_TASKPANE_HEADER_ZERO_HEIGHT"
      }));
      return;
    }
    log("WARNING", "taskpane.layout.header_clipped", "任务窗格顶部区域位于宿主可视范围之外", Object.assign({}, details, {
      error_code: "WPS_TASKPANE_HEADER_CLIPPED"
    }));
  }

  function logLayoutEvent(event, message, stage, trigger, extras) {
    const details = layoutDetails(stage, trigger, extras);
    log("INFO", event, message, details);
    logHeaderLayoutProblem(details);
  }

  function logLifecycleEvent(name, event) {
    const count = (lifecycleEventCounts[name] || 0) + 1;
    lifecycleEventCounts[name] = count;
    if (count > LAYOUT_EVENT_LIMIT) return;
    logLayoutEvent(`taskpane.lifecycle.${name}`, `任务窗格生命周期事件：${name}`, name, "lifecycle", {
      layout_event_count: count,
      page_persisted: Boolean(event && event.persisted)
    });
  }

  function installLayoutDiagnostics() {
    logLayoutEvent("taskpane.layout.snapshot", "任务窗格初始布局快照已采集", "initial", "initialize");
    if (document.readyState === "loading") {
      document.addEventListener("DOMContentLoaded", (event) => logLifecycleEvent("dom_content_loaded", event), { once: true });
    }
    ["focus", "blur", "resize", "pageshow", "pagehide", "scroll"].forEach((name) => {
      window.addEventListener(name, (event) => logLifecycleEvent(name, event));
    });
    document.addEventListener("visibilitychange", (event) => logLifecycleEvent("visibility_change", event));
    node("content").addEventListener("scroll", (event) => logLifecycleEvent("content_scroll", event));
    LAYOUT_PROBE_DELAYS_MS.forEach((delay) => {
      setTimeout(() => {
        const actualDelay = Date.now() - layoutDiagnosticsStartedAt;
        logLayoutEvent("taskpane.event_loop.probe", "任务窗格事件循环探针已执行", `settled_${delay}ms`, "timer", {
          scheduled_delay_ms: delay,
          actual_delay_ms: actualDelay,
          timer_drift_ms: Math.max(0, actualDelay - delay)
        });
      }, delay);
    });
  }

  function resetViewport(stage) {
    const before = viewportDetails(stage);
    log("INFO", "taskpane.viewport.reset.start", "开始重置任务窗格滚动位置", before);
    try {
      window.scrollTo(0, 0);
      document.documentElement.scrollTop = 0;
      document.body.scrollTop = 0;
      node("content").scrollTop = 0;
    } catch (error) {
      log("ERROR", "taskpane.viewport.reset.failed", "任务窗格初始滚动位置重置失败", {
        ...before,
        error_code: "WPS_TASKPANE_VIEWPORT_RESET_FAILED",
        error_type: error && error.name ? error.name : "Error"
      });
      throw new Error("WPS_TASKPANE_VIEWPORT_RESET_FAILED");
    }
    log("INFO", "taskpane.viewport.reset.completed", "任务窗格滚动位置已重置", viewportDetails(stage));
  }

  function scheduleSettledViewportReset() {
    const resetAfterLoad = (event) => {
      logLifecycleEvent("load", event);
      setTimeout(() => {
        resetViewport("load_settled");
        logLayoutEvent("taskpane.layout.snapshot", "任务窗格加载稳定后的布局快照已采集", "load_settled", "load_timer");
        layoutSettled = true;
        void maybeSubmitPanelReady();
      }, 0);
    };
    try {
      if (document.readyState === "complete") resetAfterLoad();
      else window.addEventListener("load", resetAfterLoad, { once: true });
    } catch (error) {
      log("ERROR", "taskpane.viewport.schedule.failed", "任务窗格加载后滚动重置调度失败", {
        error_code: "WPS_TASKPANE_VIEWPORT_SCHEDULE_FAILED",
        error_type: error && error.name ? error.name : "Error"
      });
      throw new Error("WPS_TASKPANE_VIEWPORT_SCHEDULE_FAILED");
    }
  }

  function log(level, event, message, details) {
    const safeDetails = {};
    Object.keys(details || {}).forEach((key) => {
      const value = details[key];
      if (SAFE_DETAIL_FIELDS.has(key) && (["string", "number", "boolean"].includes(typeof value) || value == null)) {
        safeDetails[key] = value;
      }
    });
    safeDetails.event_sequence = ++logSequence;
    const line = `【任务窗格】${message} | [WPS][taskpane] ${event}`;
    if (level === "ERROR") console.error(line, safeDetails);
    else if (level === "WARN" || level === "WARNING") console.warn(line, safeDetails);
    else console.log(line, safeDetails);
    if (!config.controlBaseUrl || !config.sessionToken || typeof fetch !== "function") {
      if (!logTransportUnavailableReported) {
        logTransportUnavailableReported = true;
        console.error("【任务窗格】日志传输配置缺失，当前日志无法传给本地服务 | [WPS][taskpane] log.transport.unavailable", {
          control_url_present: Boolean(config.controlBaseUrl),
          token_present: Boolean(config.sessionToken),
          error_code: "WPS_LOG_TRANSPORT_UNAVAILABLE"
        });
      }
      return;
    }
    const headers = { "Content-Type": "application/json", "Authorization": `Bearer ${config.sessionToken}` };
    if (safeDetails.request_id) headers["X-DocxTool-Request-Id"] = safeDetails.request_id;
    void fetch(`${config.controlBaseUrl}/v1/log`, {
      method: "POST",
      headers,
      body: JSON.stringify({ level, component: "taskpane", event, message, details: safeDetails })
    }).then((response) => {
      if (!response.ok) throw new Error("WPS_LOG_HTTP_FAILED");
      logTransportFailureReported = false;
    }).catch((error) => {
      if (logTransportFailureReported) return;
      logTransportFailureReported = true;
      console.error("【任务窗格】向本地日志服务发送失败；请检查同请求的传输状态 | [WPS][taskpane] log.transport.failed", {
        error_code: stableErrorCode(error, "WPS_LOG_TRANSPORT_FAILED")
      });
    });
  }

  function contextDetails(state) {
    return {
      host_ready: Boolean(state && state.host_ready === true),
      document_name: state && state.document_name ? String(state.document_name) : ""
    };
  }

  function stableErrorCode(error, fallback) {
    const value = error && error.message ? String(error.message) : "";
    return /^[A-Z][A-Z0-9_]{2,100}$/.test(value) ? value : fallback;
  }

  function controlTimeoutMs(path, body) {
    if (path !== "/v1/bridge/state/wait") return 8000;
    const requestedSeconds = Number(body && body.timeout_seconds);
    const serverSeconds = Number.isFinite(requestedSeconds) && requestedSeconds > 0
      ? requestedSeconds
      : 25;
    return Math.max(8000, (serverSeconds + 3) * 1000);
  }

  async function bridgeApi(path, body, requestId, method) {
    if (!config.controlBaseUrl || !config.sessionToken) throw new Error("WPS_CONTROL_NOT_CONFIGURED");
    const requestMethod = method || "POST";
    const startedAt = Date.now();
    const timeoutMs = controlTimeoutMs(path, body);
    const controller = typeof AbortController === "function" ? new AbortController() : null;
    let timeoutId = null;
    let response;
    try {
      response = controller ? await Promise.race([
        fetch(`${config.controlBaseUrl}${path}`, {
          method: requestMethod, cache: "no-store", signal: controller?.signal,
          headers: {"Content-Type":"application/json","Authorization":`Bearer ${config.sessionToken}`,"X-DocxTool-Request-Id":requestId||""},
          body: requestMethod === "GET" ? undefined : JSON.stringify(body || {})
        }),
        new Promise((_, reject) => { timeoutId=setTimeout(() => { controller?.abort(); reject(new Error("WPS_CONTROL_REQUEST_TIMEOUT")); }, timeoutMs); })
      ]) : await fetch(`${config.controlBaseUrl}${path}`, {method:requestMethod,cache:"no-store",headers:{"Content-Type":"application/json","Authorization":`Bearer ${config.sessionToken}`,"X-DocxTool-Request-Id":requestId||""},body:requestMethod==="GET"?undefined:JSON.stringify(body||{})});
    } catch (error) {
      if (error?.message === "WPS_CONTROL_REQUEST_TIMEOUT" || error?.name === "AbortError") {
        log("ERROR","wps.control.request.timeout","WPS 本地控制请求超时",{method:requestMethod,route:path,duration_ms:Date.now()-startedAt,stage:"control_request"});
        throw new Error("WPS_CONTROL_REQUEST_TIMEOUT");
      }
      throw error;
    } finally { if(timeoutId!==null&&typeof clearTimeout==="function")clearTimeout(timeoutId); }
    let payload;
    try {
      payload = await response.json();
    } catch (error) {
      throw new Error("WPS_BRIDGE_RESPONSE_INVALID");
    }
    if (!response.ok || !payload.ok) throw new Error(payload.error_code || "WPS_BRIDGE_REQUEST_FAILED");
    return payload.data;
  }

  function copyJson(value) {
    if (!formatContract) throw new Error("WPS_FORMAT_CONFIG_MODULE_UNAVAILABLE");
    return formatContract.copyJson(value);
  }

  function applyActiveFormatProfile(result) {
    if (!result || !result.active_profile || typeof result.active_profile !== "object") {
      throw new Error("WPS_FORMAT_PROFILE_RESPONSE_INVALID");
    }
    const profile = result.active_profile;
    currentFormatConfig = copyJson(formatContract.validateFormatConfig(profile.format_config));
    currentFormatProfileId = String(profile.profile_id || "");
    formatConfigVersion = String(profile.config_version || formatConfigVersion || "");
    formatConfigRevision = Number(profile.revision || 0);
    if (!currentFormatProfileId || !formatConfigVersion || !Number.isInteger(formatConfigRevision)) {
      throw new Error("WPS_FORMAT_PROFILE_RESPONSE_INVALID");
    }
    const profiles = Array.isArray(result.profiles) ? result.profiles : [];
    const system = profiles.find((item) => item && item.profile_id === "system:default");
    if (system && system.format_config) {
      defaultFormatConfig = copyJson(formatContract.validateFormatConfig(system.format_config));
    }
    log("INFO", "wps.format_profile.active.refreshed", "WPS 当前格式模板已刷新", {
      config_version: formatConfigVersion,
      style_count: formatContract.STYLE_NAMES.length,
      revision: formatConfigRevision,
      profile_count: profiles.length,
      profile_id_short: currentFormatProfileId.slice(0, 16)
    });
  }

  function formatSettingsDialogSize() {
    const screenInfo = window.screen || {};
    const availableWidth = Number(screenInfo.availWidth) || 1366;
    const availableHeight = Number(screenInfo.availHeight) || 768;
    const largeScreen = availableWidth >= 2200;
    const widthGutter = availableWidth <= 720 ? 24 : 64;
    const heightGutter = availableHeight <= 720 ? 24 : 80;
    return {
      width: Math.min(largeScreen ? 1120 : 1080, Math.max(320, Math.floor(availableWidth - widthGutter))),
      height: Math.min(largeScreen ? 760 : 720, Math.max(420, Math.floor(availableHeight - heightGutter)))
    };
  }

  function formatSettingsDialogUrl() {
    return new URL("format-settings.html?v=20", window.location.href).href;
  }

  function paperFormatSettingsDialogSize() {
    return formatSettingsDialogSize();
  }

  function paperFormatSettingsDialogUrl(templateId) {
    const url = new URL("paper/paper-format-settings.html?v=13", window.location.href);
    url.searchParams.set("template_id", templateId);
    return url.href;
  }

  function readSavedPaperTemplateId() {
    try {
      const value = storage().getItem(PAPER_TEMPLATE_KEY);
      return typeof value === "string" ? value.trim() : "";
    } catch (_error) {
      return "";
    }
  }

  function savePaperTemplateId(templateId) {
    try {
      storage().setItem(PAPER_TEMPLATE_KEY, templateId);
    } catch (error) {
      log("WARNING", "paper.template.selection.persist.failed", "论文模板选择未能保存到本机", {
        error_code: stableErrorCode(error, "WPS_PAPER_TEMPLATE_STORAGE_FAILED"),
        error_type: error && error.name ? error.name : "Error",
      });
    }
  }

  function readSavedPaperProfile() {
    try {
      const profileId = String(storage().getItem(PAPER_PROFILE_KEY) || "").trim();
      const revision = Number(storage().getItem(PAPER_PROFILE_REVISION_KEY) || 0);
      return { profileId, revision: Number.isInteger(revision) && revision >= 0 ? revision : 0 };
    } catch (_error) {
      return { profileId: "", revision: 0 };
    }
  }

  function savePaperProfile(profileId, revision) {
    try {
      storage().setItem(PAPER_PROFILE_KEY, profileId);
      storage().setItem(PAPER_PROFILE_REVISION_KEY, String(revision));
    } catch (error) {
      log("WARNING", "paper.profile.selection.persist.failed", "论文模板配置选择未能保存到本机", {
        error_code: stableErrorCode(error, "WPS_PAPER_PROFILE_STORAGE_FAILED"),
        error_type: error && error.name ? error.name : "Error",
      });
    }
  }

  function clearLegacyFormatStorage() {
    const store = storage();
    store.setItem(formatContract.CURRENT_KEY, "");
    store.setItem(formatContract.DRAFT_KEY, "");
    store.setItem(formatContract.REVISION_KEY, "");
  }

  async function ensureFormatProfiles() {
    if (!formatContract) throw new Error("WPS_FORMAT_CONFIG_MODULE_UNAVAILABLE");
    if (formatProfilesInitialized) { log("DEBUG","wps.format_profile.initialize.cached","WPS 本地格式模板已初始化",{revision:formatConfigRevision}); return; }
    const startedAt=Date.now();
    log("INFO","wps.format_profile.initialize.start","开始初始化 WPS 本地格式模板",{revision:formatConfigRevision});
    const legacy = formatContract.readCurrent(storage());
    let result;
    try { result=await bridgeApi("/v1/format/profiles/initialize",{legacy_format_config:legacy?legacy.format_config:null}); }
    catch(error){const timeout=error?.message==="WPS_CONTROL_REQUEST_TIMEOUT";log("ERROR",timeout?"wps.format_profile.initialize.timeout":"wps.format_profile.initialize.failed","WPS 本地格式模板初始化失败",{duration_ms:Date.now()-startedAt,error_code:stableErrorCode(error,"WPS_FORMAT_PROFILE_INITIALIZE_FAILED"),error_type:error?.name||"Error"});throw error;}
    applyActiveFormatProfile(result);
    clearLegacyFormatStorage();
    formatProfilesInitialized = true;
    log("INFO", "wps.format_profile.initialize.completed", "WPS 本地格式模板已初始化", {
      config_version: formatConfigVersion,
      revision: formatConfigRevision,
      profile_count: Array.isArray(result.profiles) ? result.profiles.length : 0,
      profile_id_short: currentFormatProfileId.slice(0, 16),
      legacy_imported: result.legacy_imported === true,
      duration_ms: Date.now()-startedAt
    });
  }

  async function refreshActiveFormatProfile() {
    await ensureFormatProfiles();
    const result = await bridgeApi("/v1/format/profiles/active", null, "", "GET");
    applyActiveFormatProfile(result);
  }

  function reportQuickStyleSyncFailure(error) {
    const code = stableErrorCode(error, "WPS_QUICK_STYLES_SYNC_FAILED");
    node("message").textContent = "当前文档的 WPS 正文与标题快捷样式尚未同步。";
    node("error").textContent = displayError(code);
    log("ERROR", "quick_styles.sync.submit.failed", "WPS 内置快捷样式同步请求失败", { error_code: code });
  }

  async function openFormatSettings() {
    const startedAt = Date.now();
    log("INFO","wps.format_settings.open.begin","开始处理 WPS 格式设置打开请求",{format_profiles_initialized:formatProfilesInitialized,config_version:formatConfigVersion,revision:formatConfigRevision});
    log("INFO","wps.format_settings.profile_init.start","开始准备 WPS 格式模板",{revision:formatConfigRevision});
    await ensureFormatProfiles();
    log("INFO","wps.format_settings.profile_init.completed","WPS 格式模板准备完成",{duration_ms:Date.now()-startedAt,revision:formatConfigRevision});
    if (!app || typeof app.ShowDialog !== "function") throw new Error("WPS_FORMAT_SETTINGS_SHOW_DIALOG_UNAVAILABLE");
    const size = formatSettingsDialogSize();
    log("INFO", "wps.format_settings.show_dialog.start", "开始显示 WPS 格式设置窗口", {
      config_version: formatConfigVersion,
      style_count: formatContract.STYLE_NAMES.length,
      revision: formatConfigRevision,
      dialog_width: size.width,
      dialog_height: size.height,
      modal: true,
      is_child_window: true,
      need_raise: true
    });
    app.ShowDialog(
      formatSettingsDialogUrl(),
      "格式设置",
      size.width,
      size.height,
      true,
      false,
      true,
      "",
      10000,
      true,
      false,
      true
    );
    // The command owns the single active-profile refresh; do not fetch it
    // separately here and create a race with the manual sync button.
    // Re-apply even when the profile is unchanged: the current document may
    // still contain old built-in style definitions, or may be a new document.
    try {
      await request("sync_quick_styles");
    } catch (error) {
      reportQuickStyleSyncFailure(error);
    }
    log("INFO", "wps.format_settings.dialog.returned", "WPS 格式设置窗口已返回任务窗格", {
      config_version: formatConfigVersion,
      style_count: formatContract.STYLE_NAMES.length,
      revision: formatConfigRevision,
      dialog_width: size.width,
      dialog_height: size.height,
      modal: true,
      is_child_window: true,
      need_raise: true,
      duration_ms: Date.now() - startedAt
    });
  }

  async function openPaperFormatSettings() {
    const startedAt = Date.now();
    const templateId = await ensurePaperTemplates();
    if (!app || typeof app.ShowDialog !== "function") throw new Error("WPS_PAPER_SETTINGS_SHOW_DIALOG_UNAVAILABLE");
    const size = paperFormatSettingsDialogSize();
    log("INFO", "paper.settings.dialog.open.start", "开始打开论文格式设置窗口", {
      template_id: templateId,
      dialog_width: size.width,
      dialog_height: size.height,
      modal: true,
      is_child_window: true,
      need_raise: true,
    });
    try { app.ShowDialog(
      paperFormatSettingsDialogUrl(templateId),
      "论文格式设置",
      size.width,
      size.height,
      true,
      false,
      true,
      "",
      10000,
      true,
      false,
      true,
    ); } catch(error){log("ERROR","wps.format_settings.show_dialog.failed","WPS 格式设置窗口显示失败",{error_code:stableErrorCode(error,"WPS_FORMAT_SETTINGS_SHOW_DIALOG_FAILED"),error_type:error?.name||"Error",duration_ms:Date.now()-startedAt});throw error;}
    log("INFO","wps.format_settings.show_dialog.returned","WPS 格式设置窗口已关闭并返回",{duration_ms:Date.now()-startedAt});
    const savedTemplateId = readSavedPaperTemplateId();
    if (savedTemplateId && paperTemplates.some((item) => item.template_id === savedTemplateId)) {
      currentPaperTemplateId = savedTemplateId;
      node("paper_template").value = savedTemplateId;
    }
    log("INFO", "paper.settings.dialog.opened", "论文格式设置窗口已打开", {
      template_id: currentPaperTemplateId,
      dialog_width: size.width,
      dialog_height: size.height,
      modal: true,
      is_child_window: true,
      need_raise: true,
      duration_ms: Date.now() - startedAt,
    });
  }

  function renderMachineStatus(machine) {
    if (!machine || typeof machine !== "object" || typeof machine.machine_code !== "string" || !machine.machine_code
        || !["recorded", "pending"].includes(machine.registration_status)
        || machine.local_apply_available !== true) {
      throw new Error("WPS_MACHINE_STATUS_INVALID");
    }
    machineApplyAvailable = true;
    const statusKey = [machine.machine_code, machine.registration_status].join(":");
    if (statusKey === lastMachineStatusKey) return;
    lastMachineStatusKey = statusKey;
    if (currentState.host_ready === true && panelReadyCompleted && !pendingRequestId) {
      if (taskpaneApplyVisible) node("apply").disabled = false;
      node("paper_apply").disabled = false;
    }
    if (machine.registration_status === "pending") {
      node("message").textContent = "设备登记暂未完成，请检查服务器连接。";
      node("error").textContent = "";
    }
    log("INFO", "taskpane.machine.changed", "任务窗格机器状态已更新", {
      registration_status: machine.registration_status,
      apply_available: true
    });
  }

  function setBusinessButtonsDisabled(disabled) {
    ["preview", "sync_quick_styles", "format_settings", "add_letterhead", "clear_preview", "paper_preview", "paper_apply", "paper_clear_preview", "paper_refresh_templates", "paper_format_settings"].forEach((id) => { node(id).disabled = Boolean(disabled); });
    node("apply").disabled = !taskpaneApplyVisible || Boolean(disabled) || !machineApplyAvailable;
    if (!disabled && !machineApplyAvailable) node("paper_apply").disabled = true;
  }

  function readerApi() {
    if (!window.DocxToolReader) throw new Error("WPS_READER_UI_UNAVAILABLE");
    return window.DocxToolReader;
  }

  function paperClient() {
    if (!window.DocxToolPaperClient) throw new Error("WPS_PAPER_UI_UNAVAILABLE");
    return window.DocxToolPaperClient;
  }

  function paperUI() {
    if (!window.DocxToolPaperUI) throw new Error("WPS_PAPER_UI_UNAVAILABLE");
    return window.DocxToolPaperUI;
  }

  async function refreshPaperTemplates() {
    if (paperTemplatesLoading) return paperTemplatesLoading;
    paperTemplatesLoading = (async () => {
      const result = await bridgeApi("/v1/paper/templates", null, "", "GET");
      paperTemplates = paperClient().normalizeTemplates(result && result.templates);
      const defaultTemplateId = paperClient().defaultTemplateId(
        result && result.default_template_id,
        paperTemplates,
      );
      const select = node("paper_template");
      const previous = currentPaperTemplateId || readSavedPaperTemplateId();
      select.replaceChildren();
      paperTemplates.forEach((template) => {
        const option = document.createElement("option");
        option.value = template.template_id;
        option.textContent = `${template.name}（${template.version}）`;
        select.appendChild(option);
      });
      currentPaperTemplateId = paperTemplates.some((item) => item.template_id === previous)
        ? previous
        : defaultTemplateId;
      select.value = currentPaperTemplateId;
      savePaperTemplateId(currentPaperTemplateId);
      paperTemplatesLoaded = true;
      // An asynchronous template-list refresh must not replace the result of a
      // completed Paper operation with an unrelated loading message.
      const paperResultCompleted = currentState.status === "PASS"
        && /^paper_(?:apply|preview|clear_preview).*completed$/.test(String(currentState.stage || ""));
      if (!paperResultCompleted) {
        node("paper_message").textContent = `已加载 ${paperTemplates.length} 个论文模板。`;
      }
      log("INFO", "paper.templates.loaded", "论文模板列表已加载", {
        template_count: paperTemplates.length,
        template_id: currentPaperTemplateId
      });
    })().catch((error) => {
      paperTemplatesLoaded = false;
      node("paper_message").textContent = "论文模板暂时无法加载。";
      node("paper_error").textContent = displayError(stableErrorCode(error, "PAPER_TEMPLATE_LOAD_FAILED"));
      log("ERROR", "paper.templates.load.failed", "论文模板加载失败", {
        error_code: stableErrorCode(error, "PAPER_TEMPLATE_LOAD_FAILED"),
        error_type: error && error.name ? error.name : "Error"
      });
      throw error;
    }).finally(() => {
      paperTemplatesLoading = null;
    });
    return paperTemplatesLoading;
  }

  async function ensurePaperTemplates() {
    if (!paperTemplatesLoaded) await refreshPaperTemplates();
    const selected = node("paper_template").value;
    currentPaperTemplateId = paperClient().validateTemplateId(selected || currentPaperTemplateId);
    savePaperTemplateId(currentPaperTemplateId);
    const savedProfile = readSavedPaperProfile();
    currentPaperProfileId = savedProfile.profileId || `system:${currentPaperTemplateId}`;
    currentPaperProfileRevision = savedProfile.profileId ? savedProfile.revision : 0;
    savePaperProfile(currentPaperProfileId, currentPaperProfileRevision);
    return currentPaperTemplateId;
  }

  function getHostRecoveryCode(state) {
    if (!state) return "";
    const pastUnknown = state.last_request?.request_status === "UNKNOWN" ? state.last_request : null;
    const notice = Object.prototype.hasOwnProperty.call(state, "host_recovery_notice")
      ? state.host_recovery_notice : pastUnknown;
    return notice ? (notice.error_code || state.error_code || "WPS_HOST_OUTCOME_UNKNOWN") : "";
  }

  function renderPaperState(state) {
    const summary = state && state.paper_analysis;
    const summaryWithCount = summary
      ? Object.assign({}, summary, { preview_comment_count: Number(state.paper_preview_comment_count || 0) })
      : null;
    paperUI().renderSummary(node("paper_summary"), summaryWithCount);
    paperUI().renderRows(node("paper_rows"), state && state.paper_rows);
    const recoveryCode = getHostRecoveryCode(state);
    if (!state || state.host_ready !== true) {
      node("paper_message").textContent = recoveryCode ? "" : "WPS 主服务尚未就绪，请关闭 WPS 后重新打开。";
      node("paper_error").textContent = displayError(
        recoveryCode || state?.error_code || "WPS_HOST_NOT_READY"
      );
      return;
    }
    const active = state.active_request || state.last_request || {};
    const paperActive = String(active.command || "").startsWith("paper_") || String(state.stage || "").startsWith("paper_");
    if (paperActive || activeMode === "paper" || recoveryCode) {
      node("paper_message").textContent = recoveryCode ? "" : (state.message || "就绪");
      node("paper_error").textContent = displayError(recoveryCode || state.error_code || "");
    }
    const warningCodes = [];
    if (summary && Array.isArray(summary.warning_codes)) warningCodes.push(...summary.warning_codes);
    if (Array.isArray(state.compatibility_warnings)) warningCodes.push(...state.compatibility_warnings);
    const uniqueWarnings = [...new Set(warningCodes.map(formatWarning).filter(Boolean))];
    node("paper_warnings").textContent = uniqueWarnings.length ? `提示：${uniqueWarnings.join("；")}` : "";
  }

  async function activateMode(mode) {
    if (mode === "reader") await readerApi().activate();
    if (mode === "paper") await ensurePaperTemplates();
  }

  async function switchMode(mode) {
    if (!MODE_ORDER.includes(mode)) throw new Error("WPS_MODE_INVALID");
    if (modeVisibility[mode] !== true) throw new Error("WPS_MODE_DISABLED");
    if (mode === activeMode) return;
    const previousMode = activeMode;
    if (activeMode === "reader") readerApi().deactivate();
    activeMode = mode;
    applyModeVisibility();
    MODE_ORDER.forEach((item) => {
      node(`${item}_mode_tab`).classList.toggle("primary", item === mode);
    });
    try {
      await activateMode(mode);
    } catch (error) {
      activeMode = previousMode;
      applyModeVisibility();
      renderPaperState(currentState);
      throw error;
    }
    renderPaperState(currentState);
    log("INFO", "taskpane.mode.changed", "任务窗格功能模式已切换", { stage: mode });
  }

  function requestedFormatScope(commandName) {
    if (commandName !== "apply" || node("format_scope_mode").value === "whole") {
      return null;
    }
    const pageSpec = node("format_page_spec").value.trim();
    if (!pageSpec) throw new Error("WPS_FORMAT_PAGE_SPEC_INVALID");
    return { mode: "pre_format_pages", page_spec: pageSpec };
  }

  async function request(commandName, requestedId, commandPayload) {
    const state = currentState;
    if (pendingRequestId || preparingRequest) {
      node("message").textContent = "命令正在处理中。";
      node("error").textContent = displayError("WPS_COMMAND_BUSY");
      log("WARNING", "taskpane.request.blocked.busy", "任务窗格请求被忙碌状态阻止", Object.assign(contextDetails(state), {
        command: commandName, reason: preparingRequest ? "preparing_request" : "pending_request", request_status: "BLOCKED",
        pending_present: true,
        error_code: "WPS_COMMAND_BUSY"
      }));
      return;
    }
    if (state.host_ready !== true || !hostGeneration) {
      node("message").textContent = "WPS 主服务尚未就绪，请关闭 WPS 后重新打开。";
      node("error").textContent = displayError("WPS_HOST_NOT_READY");
      log("WARNING", "taskpane.request.blocked.host_not_ready", "任务窗格请求因 Host 未就绪被阻止", Object.assign(contextDetails(state), {
        command: commandName, reason: "host_not_ready", request_status: "BLOCKED",
        pending_present: false, host_generation: hostGeneration,
        error_code: "WPS_HOST_NOT_READY"
      }));
      return;
    }
    const formatScope = requestedFormatScope(commandName);
    // Acquire the UI command slot *before* asynchronous profile/template reads.
    // Otherwise rapid clicks can prepare and submit duplicate HostBridge jobs.
    preparingRequest = true;
    setBusinessButtonsDisabled(true);
    let formatConfig = null;
    let paperTemplateId = "";
    try {
      if (commandName === "preview" || commandName === "apply" || commandName === "sync_quick_styles") {
        await refreshActiveFormatProfile();
        formatConfig = copyJson(currentFormatConfig);
      }
      if (commandName === "paper_preview" || commandName === "paper_apply") {
        paperTemplateId = await ensurePaperTemplates();
      }
    } catch (error) {
      log("ERROR", "taskpane.request.prepare.failed", "任务窗格请求准备失败", {
        command: commandName, error_code: stableErrorCode(error, "WPS_REQUEST_PREPARE_FAILED")
      });
      throw error;
    } finally {
      preparingRequest = false;
      setBusinessButtonsDisabled(Boolean(pendingRequestId) || currentState.host_ready !== true || !panelReadyCompleted);
    }
    const requestId = requestedId || `pane-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 9)}`;
    log("INFO", "taskpane.request.prepare", "开始准备任务窗格请求", {
      request_id: requestId, command: commandName, pane_instance_id: paneInstanceId
    });
    logLayoutEvent(
      "taskpane.command.layout.snapshot",
      "任务窗格命令准备时布局快照已采集",
      "request_prepare",
      "command",
      {
        request_id: requestId,
        command: commandName,
        pane_instance_id: paneInstanceId,
        host_generation: hostGeneration,
        current_status: state.status || ""
      }
    );
    pendingRequestId = requestId;
    pendingRequestedAt = Date.now();
    pendingClaimed = false;
    pendingAckTimedOut = false;
    setBusinessButtonsDisabled(true);
    node(commandName.startsWith("paper_") ? "paper_message" : "message").textContent = "命令已发送，等待 WPS 主上下文处理…";
    const requestBody = {
      request_id: requestId,
      command: commandName,
      pane_instance_id: paneInstanceId,
      host_generation: hostGeneration,
      format_scope: formatScope,
      format_config: formatConfig,
      letterhead: commandName === "add_letterhead" ? commandPayload : null,
    };
    if (commandName === "paper_preview" || commandName === "paper_apply") {
      requestBody.paper_template_id = paperTemplateId;
      requestBody.paper_profile_id = currentPaperProfileId;
      requestBody.paper_profile_revision = currentPaperProfileRevision;
    }
    log("INFO", "taskpane.bridge.command.submit.start", "开始向通信桥提交命令", {
      request_id: requestId, command: commandName, pane_instance_id: paneInstanceId,
      host_generation: hostGeneration
    });
    try {
      const result = await bridgeApi("/v1/bridge/command", requestBody, requestId);
      log("INFO", "taskpane.bridge.command.submit.completed", "任务窗格命令已提交", {
        request_id: requestId, command: commandName,
        command_sequence: result.command_sequence, host_generation: hostGeneration,
        state_revision: result.state_revision
      });
    } catch (error) {
      const errorCode = stableErrorCode(error, "WPS_BRIDGE_COMMAND_SUBMIT_FAILED");
      pendingRequestId = "";
      pendingRequestedAt = 0;
      pendingClaimed = false;
      pendingAckTimedOut = false;
      setBusinessButtonsDisabled(state.host_ready !== true || !panelReadyCompleted);
      log("ERROR", "taskpane.bridge.command.submit.failed", "任务窗格命令提交失败", {
        request_id: requestId, command: commandName, host_generation: hostGeneration,
        error_code: errorCode,
        error_type: error && error.name ? error.name : "Error"
      });
      throw new Error(errorCode);
    }
    return requestId;
  }

  let letterheadPreviousFocus = null;

  function openLetterheadForm(requestId) {
    letterheadPreviousFocus = document.activeElement;
    node("letterhead_form_error").textContent = "";
    node("letterhead_modal").hidden = false;
    node("content").setAttribute("aria-hidden", "true");
    node("letterhead_mark").focus();
    void request("inspect_letterhead", requestId).then(() => {
      node("letterhead_modal").hidden = false;
      node("letterhead_mark").focus();
    }).catch((error) => {
      const code = stableErrorCode(error, "WPS_LETTERHEAD_INSPECT_FAILED");
      node("letterhead_form_error").textContent = displayError(code);
    });
  }

  function closeLetterheadForm() {
    node("letterhead_modal").hidden = true;
    node("content").removeAttribute("aria-hidden");
    node("letterhead_form_error").textContent = "";
    if (letterheadPreviousFocus && typeof letterheadPreviousFocus.focus === "function") {
      letterheadPreviousFocus.focus();
    }
  }

  function letterheadPayload(replaceExisting) {
    const markText = node("letterhead_mark").value.trim();
    if (!markText) throw new Error("WPS_LETTERHEAD_MARK_REQUIRED");
    const agencyCode = node("letterhead_number_agency").value.trim();
    const year = node("letterhead_number_year").value.trim();
    const sequence = node("letterhead_number_sequence").value.trim();
    for (const [part, value] of [["agency", agencyCode], ["year", year], ["sequence", sequence]]) {
      if (!value) {
        node("letterhead_number_" + part).focus();
        throw new Error("WPS_LETTERHEAD_NUMBER_" + part.toUpperCase() + "_REQUIRED");
      }
    }
    const documentNumber = `${agencyCode}〔${year}〕${sequence}号`;
    if (!/^[^\s，。；：:（）()《》“”〔〕]{1,40}〔\d{4}〕\d{1,6}号$/.test(documentNumber)) {
      throw new Error("WPS_LETTERHEAD_DOCUMENT_NUMBER_INVALID");
    }
    return {
      mark_text: markText,
      document_number: documentNumber,
      signer: node("letterhead_signer").value.trim(),
      separator_style: node("letterhead_separator").value,
      replace_existing: Boolean(replaceExisting)
    };
  }

  async function submitLetterhead(replaceExisting) {
    const payload = letterheadPayload(replaceExisting);
    const inspection = currentState.letterhead_inspection || {};
    if (!replaceExisting && inspection.exists === true) {
      if (inspection.replaceable !== true) {
        const error = new Error("WPS_LETTERHEAD_EXISTING_AMBIGUOUS");
        node("letterhead_form_error").textContent = displayError(error.message);
        throw error;
      }
      if (!window.confirm("当前文档已存在版头，是否使用当前填写内容替换？")) {
        node("letterhead_form_error").textContent = "已取消替换，文档未修改。";
        return;
      }
      return submitLetterhead(true);
    }
    try {
      await request("add_letterhead", undefined, payload);
      node("letterhead_modal").hidden = true;
    } catch (error) {
      const code = stableErrorCode(error, "WPS_LETTERHEAD_ADD_FAILED");
      if (code === "WPS_LETTERHEAD_ALREADY_EXISTS" && !replaceExisting) {
        const confirmed = window.confirm("当前文档已存在版头，是否使用当前填写内容替换？");
        if (confirmed) return submitLetterhead(true);
        node("letterhead_form_error").textContent = "已取消替换，文档未修改。";
        return;
      }
      node("letterhead_form_error").textContent = displayError(code);
      throw error;
    }
  }

  async function maybeSubmitPanelReady() {
    if (panelReadySubmitted || !layoutSettled || currentState.host_ready !== true || !hostGeneration) return;
    panelReadySubmitted = true;
    panelReadyRequestId = `panel-ready-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 9)}`;
    setBusinessButtonsDisabled(true);
    log("INFO", "taskpane.panel_ready.submit.start", "任务窗格已稳定加载，开始请求 WPS 工作区重算", {
      request_id: panelReadyRequestId, command: "panel_ready",
      pane_instance_id: paneInstanceId, host_generation: hostGeneration,
      stage: "load_settled"
    });
    logLayoutEvent(
      "taskpane.panel_ready.layout.snapshot",
      "WPS 工作区重算请求前布局快照已采集",
      "panel_ready_before",
      "panel_ready",
      {
        request_id: panelReadyRequestId,
        command: "panel_ready",
        pane_instance_id: paneInstanceId,
        host_generation: hostGeneration
      }
    );
    try {
      await request("panel_ready", panelReadyRequestId);
      log("INFO", "taskpane.panel_ready.submit.completed", "WPS 工作区重算请求已提交", {
        request_id: panelReadyRequestId, command: "panel_ready",
        pane_instance_id: paneInstanceId, host_generation: hostGeneration
      });
    } catch (error) {
      const errorCode = stableErrorCode(error, "WPS_PANEL_READY_SUBMIT_FAILED");
      setBusinessButtonsDisabled(true);
      node("message").textContent = "WPS 工作区初始化失败，请关闭 WPS 后重新打开。";
      node("error").textContent = displayError(errorCode);
      log("ERROR", "taskpane.panel_ready.submit.failed", "WPS 工作区重算请求提交失败", {
        request_id: panelReadyRequestId, command: "panel_ready",
        pane_instance_id: paneInstanceId, host_generation: hostGeneration,
        error_code: errorCode,
        error_type: error && error.name ? error.name : "Error"
      });
    }
  }

  function closePanel() {
    log("INFO", "taskpane.close.start", "开始关闭任务窗格", { pane_instance_id: paneInstanceId });
    if (modeVisibility.reader && window.DocxToolReader) window.DocxToolReader.pauseAndSave();
    try {
      const saved = storage().getItem(TASKPANE_KEY);
      if (!saved || !app || typeof app.GetTaskPane !== "function") return;
      const pane = app.GetTaskPane(Number(saved));
      if (pane) pane.Visible = false;
      log("INFO", "taskpane.close.completed", "任务窗格已隐藏", { pane_instance_id: paneInstanceId });
    } catch (error) {
      log("WARN", "taskpane.close.failed", "任务窗格隐藏失败", { pane_instance_id: paneInstanceId, error_code: stableErrorCode(error, "WPS_TASKPANE_CLOSE_FAILED") });
    }
  }

  function formatWarning(value) {
    if (typeof value === "string") {
      return value.startsWith("PAPER_") ? userErrors.messageForCode(value) : value;
    }
    if (!value || typeof value !== "object") return String(value || "");
    return Object.entries(value).map(([key, item]) => `${key}=${String(item)}`).join("；");
  }

  function displayStatus(value) {
    const statuses = {
      CONNECTING: "连接中",
      NOT_READY: "未就绪",
      READY: "就绪",
      CLAIMED: "已领取",
      RUNNING: "处理中",
      PASS: "成功",
      FAIL: "失败",
      ERROR: "错误"
    };
    return statuses[String(value || "").toUpperCase()] || "未知状态";
  }

  function setStatus(value) {
    const status = node("status");
    status.textContent = displayStatus(value);
    status.dataset.status = value;
  }

  function displayError(code) {
    return userErrors.messageForCode(code, { identityMode: "machine" });
  }

  function displayDocumentMode(value) {
    const modes = {
      UNKNOWN: "未知",
      NORMAL: "普通公文",
      REPORT: "报告",
      NOTICE: "通知",
      PLAN: "方案",
      MEETING_MINUTES: "会议纪要"
    };
    return modes[String(value || "").toUpperCase()] || "未知";
  }

  function escapeHtml(value) {
    return String(value)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function localIcon(name) {
    return `<svg class="icon small" aria-hidden="true"><use href="./images/taskpane-icons.svg#${name}"></use></svg>`;
  }

  function renderRecognitionRows(rows) {
    const groups = new Map();
    rows.forEach((item) => {
      const role = item.role_name || "未知";
      const group = groups.get(role) || { role, count: 0, confirmed: 0, review: 0, unresolved: 0 };
      group.count += 1;
      if (item.binding_status === "review" || item.review_level === "review" || item.review_level === "critical_review") group.review += 1;
      else if (item.binding_status === "confirmed") group.confirmed += 1;
      else group.unresolved += 1;
      groups.set(role, group);
    });
    if (!groups.size) {
      const empty = document.createElement("div");
      empty.className = "recognition-empty";
      empty.textContent = "完成预览后显示识别结果。";
      return [empty];
    }
    return [...groups.values()].map((group) => {
      const row = document.createElement("div");
      row.className = "row recognition-row";
      const allConfirmed = group.confirmed === group.count && !group.review && !group.unresolved;
      const statusText = allConfirmed ? "已确认" : [
        group.confirmed ? `已确认 ${group.confirmed} 项` : "",
        group.review ? `待复核 ${group.review} 项` : "",
        group.unresolved ? `未定位 ${group.unresolved} 项` : "",
      ].filter(Boolean).join("，") || "待确认";
      const text = `${group.role} ${group.count} 项 ${statusText}`;
      row.textContent = text;
      row.innerHTML = `<div class="recognition-row-main"><span class="recognition-role">${escapeHtml(group.role)}</span><span class="recognition-row-meta">${allConfirmed ? localIcon("check") : localIcon("warning")}<span class="recognition-pill">${group.count}</span>${!allConfirmed ? `<span class="recognition-review">${escapeHtml(statusText)}</span>` : ""}</span></div>`;
      return row;
    });
  }

  function prepareTaskpaneRecovery(errorCode) {
    try {
      storage().setItem(TASKPANE_KEY, "");
      storage().setItem(TASKPANE_VERSION_KEY, "");
      log("INFO", "taskpane.bridge.state.wait.recovery_prepared", "任务窗格失效标识已清除，下次将重建状态面板", {
        pane_instance_id: paneInstanceId, error_code: errorCode
      });
    } catch (storageError) {
      log("ERROR", "taskpane.bridge.state.wait.recovery_failed", "任务窗格失效标识清除失败", {
        pane_instance_id: paneInstanceId,
        error_code: stableErrorCode(storageError, "WPS_TASKPANE_RECOVERY_STORAGE_FAILED"),
        error_type: storageError && storageError.name ? storageError.name : "Error"
      });
    }
  }

  function stopPanelReadyTerminalWait() {
    const requestId = pendingRequestId;
    const errorCode = "WPS_PANEL_READY_TERMINAL_TIMEOUT";
    stateWaitStopped = true;
    pendingRequestId = "";
    pendingRequestedAt = 0;
    pendingClaimed = false;
    pendingAckTimedOut = false;
    setBusinessButtonsDisabled(true);
    setStatus("ERROR");
    node("message").textContent = "WPS 工作区初始化超时，请关闭 WPS 后重新打开。";
    node("error").textContent = displayError(errorCode);
    log("ERROR", "taskpane.panel_ready.terminal_timeout", "任务窗格工作区重算终态等待超时", {
      request_id: requestId, command: "panel_ready", pane_instance_id: paneInstanceId,
      host_generation: hostGeneration, error_code: errorCode
    });
    prepareTaskpaneRecovery(errorCode);
    log("ERROR", "taskpane.bridge.state.wait.stopped", "任务窗格状态长请求已停止", {
      pane_instance_id: paneInstanceId, host_generation: hostGeneration,
      state_revision: stateRevision,
      cause_event: "taskpane.panel_ready.terminal_timeout",
      error_code: errorCode
    });
  }

  function updatePendingRequest(state) {
    if (!pendingRequestId) return false;
    const active = [state.active_request, state.last_request].find((item) => item && item.request_id === pendingRequestId) || {};
    if (active.request_id === pendingRequestId && ["CLAIMED", "RUNNING"].includes(active.request_status) && !pendingClaimed) {
      pendingClaimed = true;
      pendingAckTimedOut = false;
      log("INFO", "taskpane.request.claimed", "任务窗格请求已被 Host 领取", { request_id: pendingRequestId, request_status: active.request_status });
      logLayoutEvent(
        "taskpane.command.layout.snapshot",
        "Host 领取命令时任务窗格布局快照已采集",
        "request_claimed",
        "state_change",
        {
          request_id: pendingRequestId,
          command: active.command || "",
          request_status: active.request_status,
          pane_instance_id: paneInstanceId
        }
      );
    }
    if (active.request_id === pendingRequestId && ["PASS", "FAIL", "UNKNOWN"].includes(active.request_status)) {
      const completedRequestId = pendingRequestId;
      const panelReadyRequest = active.command === "panel_ready" && completedRequestId === panelReadyRequestId;
      if (panelReadyRequest) {
        panelReadyCompleted = active.request_status === "PASS";
        const panelReadyEvent = panelReadyCompleted
          ? "taskpane.panel_ready.completed"
          : active.request_status === "UNKNOWN"
            ? "taskpane.panel_ready.outcome_unknown"
            : "taskpane.panel_ready.failed";
        log(
          panelReadyCompleted ? "INFO" : "WARNING",
          panelReadyEvent,
          panelReadyCompleted ? "任务窗格工作区重算已完成" : "任务窗格工作区重算结果无法确认",
          {
            request_id: completedRequestId,
            command: "panel_ready",
            pane_instance_id: paneInstanceId,
            host_generation: hostGeneration,
            request_status: active.request_status,
            error_code: active.error_code || ""
          }
        );
        logLayoutEvent(
          "taskpane.panel_ready.layout.snapshot",
          "WPS 工作区重算完成后的布局快照已采集",
          "panel_ready_after",
          "panel_ready",
          {
            request_id: completedRequestId,
            command: "panel_ready",
            pane_instance_id: paneInstanceId,
            host_generation: hostGeneration,
            request_status: active.request_status
          }
        );
      }
      log(
        active.request_status === "UNKNOWN" ? "WARNING" : "INFO",
        active.request_status === "UNKNOWN" ? "taskpane.request.outcome_unknown" : "taskpane.request.completed",
        active.request_status === "UNKNOWN" ? "任务窗格请求结果无法确认" : "任务窗格请求已完成",
        { request_id: pendingRequestId, request_status: active.request_status, error_code: active.error_code || "" },
      );
      if (active.command === "inspect_letterhead" && active.request_status === "PASS") {
        const inspection = state.letterhead_inspection || {};
        const fields = inspection.fields;
        if (fields && typeof fields === "object") {
          node("letterhead_mark").value = fields.mark_text || "";
          const number = fields.document_number || "";
          const parts = /^(.*)〔([^〕]*)〕(.*)号$/.exec(number);
          node("letterhead_number_agency").value = parts ? parts[1] : "";
          node("letterhead_number_year").value = parts ? parts[2] : "";
          node("letterhead_number_sequence").value = parts ? parts[3] : "";
          if (number && !parts) {
            node("letterhead_form_error").textContent = "当前发文字号无法拆分，请分别填写机关代字、年份和顺序号。";
          }
          node("letterhead_signer").value = fields.signer || "";
          node("letterhead_separator").value = fields.separator_style || "straight";
        }
      }
      if (active.command === "inspect_letterhead" && ["FAIL", "UNKNOWN"].includes(active.request_status)) {
        const code = active.error_code || (active.request_status === "UNKNOWN"
          ? "WPS_HOST_OUTCOME_UNKNOWN" : "WPS_LETTERHEAD_INSPECT_FAILED");
        node("letterhead_form_error").textContent = displayError(code);
      }
      if (active.command === "add_letterhead") {
        if (active.request_status !== "PASS") {
          const code = active.error_code || (active.request_status === "UNKNOWN"
            ? "WPS_HOST_OUTCOME_UNKNOWN" : "WPS_LETTERHEAD_ADD_FAILED");
          node("letterhead_modal").hidden = false;
          node("letterhead_form_error").textContent = displayError(code);
        } else {
          node("letterhead_modal").hidden = true;
          node("letterhead_form_error").textContent = "";
        }
      }
      if (active.request_status === "UNKNOWN" && active.command !== "add_letterhead") {
        node("error").textContent = displayError(active.error_code || "WPS_HOST_OUTCOME_UNKNOWN");
      }
      logLayoutEvent(
        "taskpane.command.layout.snapshot",
        "命令完成时任务窗格布局快照已采集",
        "request_completed",
        "state_change",
        {
          request_id: pendingRequestId,
          command: active.command || "",
          request_status: active.request_status,
          pane_instance_id: paneInstanceId
        }
      );
      pendingRequestId = "";
      pendingRequestedAt = 0;
      pendingClaimed = false;
      pendingAckTimedOut = false;
      setBusinessButtonsDisabled(!panelReadyCompleted);
      if (active.command === "inspect_letterhead") {
        node("letterhead_modal").hidden = false;
        node("letterhead_mark").focus();
      }
      return false;
    }
    const elapsed = pendingRequestedAt ? Date.now() - pendingRequestedAt : 0;
    if (
      pendingRequestId === panelReadyRequestId
      && elapsed >= PANEL_READY_TERMINAL_TIMEOUT_MS
    ) {
      stopPanelReadyTerminalWait();
      return true;
    }
    if (!pendingClaimed && !pendingAckTimedOut && elapsed >= REQUEST_ACK_TIMEOUT_MS) {
      node("error").textContent = displayError("WPS_REQUEST_ACK_TIMEOUT");
      log("WARNING", "taskpane.request.timeout", "任务窗格请求领取超时", { request_id: pendingRequestId, error_code: "WPS_REQUEST_ACK_TIMEOUT" });
      pendingAckTimedOut = true;
      if (pendingRequestId !== panelReadyRequestId) {
        pendingRequestId = "";
        pendingRequestedAt = 0;
        pendingClaimed = false;
        pendingAckTimedOut = false;
        setBusinessButtonsDisabled(!panelReadyCompleted);
      }
    }
    return false;
  }

  function render(state) {
    if (updatePendingRequest(state)) return;
    renderPaperState(state);
    const recoveryCode = getHostRecoveryCode(state);
    if (state.host_ready !== true) {
      setStatus("NOT_READY");
      node("message").textContent = recoveryCode ? "" : "WPS 主服务尚未就绪，请关闭 WPS 后重新打开。";
      node("error").textContent = displayError(recoveryCode || state.error_code || "");
      node("summary").textContent = "尚未识别。";
      node("warnings").textContent = "";
      node("rows").replaceChildren();
      setBusinessButtonsDisabled(true);
      log("WARNING", "taskpane.host.not_ready", "任务窗格检测到 Host 尚未就绪", Object.assign(contextDetails(state), {
        reason: "host_not_ready", error_code: "WPS_HOST_NOT_READY"
      }));
      return;
    }
    setBusinessButtonsDisabled(Boolean(pendingRequestId) || preparingRequest || !panelReadyCompleted);
    const currentStatus = state.status || "READY";
    if (currentStatus !== lastStatus) {
      log("INFO", "taskpane.state.changed", "任务窗格状态已变化", {
        pane_instance_id: paneInstanceId, previous_status: lastStatus, current_status: currentStatus,
        stage: state.stage || ""
      });
      const activeRequest = state.active_request || state.last_request || {};
      logLayoutEvent(
        "taskpane.state.layout.snapshot",
        "任务窗格状态变化时布局快照已采集",
        state.stage || "state_changed",
        "state_change",
        {
          pane_instance_id: paneInstanceId,
          previous_status: lastStatus,
          current_status: currentStatus,
          request_id: activeRequest.request_id || "",
          command: activeRequest.command || "",
          request_status: activeRequest.request_status || ""
        }
      );
      lastStatus = currentStatus;
    }
    setStatus(currentStatus);
    const waitingForLatePanelReady = pendingRequestId === panelReadyRequestId && pendingAckTimedOut;
    node("message").textContent = recoveryCode
      ? ""
      : waitingForLatePanelReady
        ? "WPS 尚未领取工作区重算请求，继续等待最终状态…"
        : state.message || "就绪";
    node("error").textContent = displayError(
      recoveryCode || (waitingForLatePanelReady ? "WPS_REQUEST_ACK_TIMEOUT" : state.error_code || "")
    );
    const warnings = Array.isArray(state.compatibility_warnings) ? state.compatibility_warnings.map(formatWarning) : [];
    if (state.quick_styles_auto_sync?.status === "FAIL") {
      warnings.unshift("WPS 正文及标题样式同步未完成；可点击「同步WPS样式」重新尝试");
    } else if (state.quick_styles_auto_sync?.status === "PARTIAL") {
      warnings.unshift("WPS 内置样式格式已更新，但部分快捷栏显示属性未能修改；请检查当前 WPS 版本");
    }
    node("warnings").textContent = warnings.length ? `提示：${warnings.join("；")}` : "";
    const recognition = state.recognition;
    if (!recognition) {
      node("summary").textContent = "尚未识别。";
      node("rows").replaceChildren(...renderRecognitionRows([]));
      return;
    }
    node("summary").textContent = `文档模式 ${displayDocumentMode(recognition.document_mode)}；识别 ${recognition.block_count || 0} 项；批注 ${state.preview_comment_count || 0}；确认 ${state.preview_confirmed_count || 0}；复核 ${state.preview_review_count || 0}；未定位 ${recognition.unresolved_count || 0}`;
    const rows = Array.isArray(state.recognition_rows) ? state.recognition_rows : [];
    node("rows").replaceChildren(...renderRecognitionRows(rows));
  }

  function stopStateWait(error) {
    if (stateWaitStopped) return;
    stateWaitStopped = true;
    const errorCode = stableErrorCode(error, "WPS_BRIDGE_STATE_WAIT_FAILED");
    setBusinessButtonsDisabled(true);
    setStatus("ERROR");
    node("message").textContent = "本地服务异常，请关闭 WPS 后重新打开。";
    node("error").textContent = displayError(errorCode);
    prepareTaskpaneRecovery(errorCode);
    log("ERROR", "taskpane.bridge.state.wait.failed", "任务窗格状态长请求失败", {
      pane_instance_id: paneInstanceId, host_generation: hostGeneration,
      state_revision: stateRevision,
      error_code: errorCode,
      error_type: error && error.name ? error.name : "Error"
    });
    log("ERROR", "taskpane.bridge.state.wait.stopped", "任务窗格状态长请求已停止", {
      pane_instance_id: paneInstanceId, host_generation: hostGeneration,
      state_revision: stateRevision,
      cause_event: "taskpane.bridge.state.wait.failed",
      error_code: errorCode
    });
  }

  function handleHostGenerationChange(result) {
    if (!result.generation_changed) return;
    log("WARNING", "taskpane.bridge.host_generation.changed", "WPS Host 通信上下文已更换", {
      pane_instance_id: paneInstanceId, host_generation: result.host_generation,
      state_revision: result.state_revision, generation_changed: true,
      error_code: "WPS_HOST_CONTEXT_REPLACED"
    });
    panelReadySubmitted = false;
    panelReadyCompleted = false;
    panelReadyRequestId = "";
    setBusinessButtonsDisabled(true);
    if (pendingRequestId) {
      const displaced = result.state && result.state.last_request;
      const outcomeUnknown = displaced && displaced.request_id === pendingRequestId &&
        displaced.request_status === "UNKNOWN";
      log(
        "WARNING",
        outcomeUnknown ? "taskpane.request.outcome_unknown" : "taskpane.request.failed.host_replaced",
        outcomeUnknown ? "Host 已恢复，但上一次请求结果无法确认" : "任务窗格请求因 Host 更换而终止",
        {
          request_id: pendingRequestId, host_generation: result.host_generation,
          error_code: outcomeUnknown ? (displaced.error_code || "WPS_HOST_OUTCOME_UNKNOWN") : "WPS_HOST_CONTEXT_REPLACED"
        },
      );
      pendingRequestId = "";
      pendingRequestedAt = 0;
      pendingClaimed = false;
      pendingAckTimedOut = false;
      node("error").textContent = displayError(
        outcomeUnknown ? (displaced.error_code || "WPS_HOST_OUTCOME_UNKNOWN") : "WPS_HOST_CONTEXT_REPLACED"
      );
    }
  }

  async function waitForStateChanges() {
    let loadedLogged = false;
    log("INFO", "taskpane.bridge.state.wait.started", "任务窗格状态长请求已启动", {
      pane_instance_id: paneInstanceId, host_generation: hostGeneration,
      state_revision: stateRevision, bridge_ready: false
    });
    while (!stateWaitStopped) {
      let result;
      try {
        stateWaitInFlight = true;
        result = await bridgeApi("/v1/bridge/state/wait", {
          after_revision: stateRevision,
          host_generation: hostGeneration,
          timeout_seconds: pendingRequestId && (
            !pendingClaimed || pendingRequestId === panelReadyRequestId
          ) ? 5 : 25
        }, pendingRequestId);
      } catch (error) {
        stateWaitInFlight = false;
        stopStateWait(error);
        return;
      }
      stateWaitInFlight = false;
      if (stateWaitStopped) return;
      try {
        renderMachineStatus(result.machine);
      } catch (error) {
        const errorCode = stableErrorCode(error, "WPS_MACHINE_STATUS_INVALID");
        log("ERROR", "taskpane.machine.state.invalid", "任务窗格收到的机器状态无效", {
          pane_instance_id: paneInstanceId,
          host_generation: hostGeneration,
          state_revision: stateRevision,
          error_code: errorCode,
          error_type: error && error.name ? error.name : "Error"
        });
        stopStateWait(error);
        return;
      }
      if (result.timed_out) {
        render(currentState);
        continue;
      }
      handleHostGenerationChange(result);
      hostGeneration = result.host_generation;
      stateRevision = result.state_revision;
      currentState = result.state || {};
      log("INFO", "taskpane.bridge.state.received", "任务窗格已收到 Host 状态", {
        pane_instance_id: paneInstanceId, host_generation: hostGeneration,
        state_revision: stateRevision, current_status: currentState.status || "",
        stage: currentState.stage || "", generation_changed: Boolean(result.generation_changed)
      });
      render(currentState);
      if (!loadedLogged) {
        loadedLogged = true;
        log("INFO", "taskpane.loaded", "WPS一键排版工具任务窗格已加载", Object.assign(contextDetails(currentState), {
          pane_instance_id: paneInstanceId, pending_present: false,
          host_generation: hostGeneration, state_revision: stateRevision,
          bridge_ready: currentState.host_ready === true
        }));
      }
      void maybeSubmitPanelReady();
    }
  }

  function runOfficialAction(id, requestId) {
    logLayoutEvent(
      "taskpane.action.clicked",
      "任务窗格业务按钮已点击",
      "button_click",
      "user_action",
      {
        command: id,
        pane_instance_id: paneInstanceId,
        host_generation: hostGeneration,
        current_status: currentState.status || "",
        pending_present: Boolean(pendingRequestId)
      }
    );
    void request(id, requestId).catch((error) => {
      const code = stableErrorCode(error, "WPS_TASKPANE_REQUEST_FAILED");
      node("message").textContent = id === "sync_quick_styles"
        ? "WPS 内置正文与标题样式同步请求失败。"
        : code === "WPS_FORMAT_PAGE_SPEC_INVALID"
          ? "请输入有效页码范围。"
          : "命令发送失败。";
      node("error").textContent = displayError(code);
      log("ERROR", "taskpane.request.failed", "任务窗格命令发送失败", {
        command: id, error_code: code,
        error_type: error && error.name ? error.name : "Error"
      });
    });
  }
  if (!taskpaneApplyVisible) {
    log("INFO", "taskpane.apply.ribbon_only", "公文正式排版从 WPS 功能区进入，侧栏不提交此命令", {
      command: "apply", stage: "entry_visibility"
    });
  }
  const officialActions = ["preview", "clear_preview", "sync_quick_styles"];
  if (taskpaneApplyVisible) officialActions.push("apply");
  officialActions.forEach((id) => {
    node(id).addEventListener("click", () => runOfficialAction(id));
  });
  ["paper_preview", "paper_apply", "paper_clear_preview"].forEach((id) => node(id).addEventListener("click", () => {
    const command = id === "paper_preview"
      ? "paper_preview"
      : id === "paper_apply"
        ? "paper_apply"
        : "paper_clear_preview";
    log("INFO", "taskpane.action.clicked", "论文功能按钮已点击", {
      command, pane_instance_id: paneInstanceId, host_generation: hostGeneration,
      current_status: currentState.status || "", pending_present: Boolean(pendingRequestId)
    });
    void request(command).catch((error) => {
      const code = stableErrorCode(error, "PAPER_COMMAND_FAILED");
      node("paper_message").textContent = "论文操作未完成。";
      node("paper_error").textContent = displayError(code);
      log("ERROR", "paper.command.failed", "论文功能命令发送失败", {
        command, error_code: code, error_type: error && error.name ? error.name : "Error"
      });
    });
  }));
  node("paper_refresh_templates").addEventListener("click", () => {
    paperTemplatesLoaded = false;
    void refreshPaperTemplates().catch(() => {});
  });
  node("paper_template").addEventListener("change", () => {
    try {
      currentPaperTemplateId = paperClient().validateTemplateId(node("paper_template").value);
      savePaperTemplateId(currentPaperTemplateId);
      currentPaperProfileId = `system:${currentPaperTemplateId}`;
      currentPaperProfileRevision = 0;
      savePaperProfile(currentPaperProfileId, currentPaperProfileRevision);
    } catch (error) {
      node("paper_error").textContent = displayError(stableErrorCode(error, "PAPER_TEMPLATE_INVALID"));
    }
  });
  node("paper_format_settings").addEventListener("click", () => {
    void openPaperFormatSettings().catch((error) => {
      const code = stableErrorCode(error, "WPS_PAPER_SETTINGS_OPEN_FAILED");
      node("paper_error").textContent = displayError(code);
      log("ERROR", "paper.settings.dialog.open.failed", "论文格式设置打开失败", {
        error_code: code,
        error_type: error && error.name ? error.name : "Error",
      });
    });
  });
  node("add_letterhead").addEventListener("click", () => openLetterheadForm());
  node("format_settings").addEventListener("click", () => {
    log("INFO","wps.format_settings.click.received","已收到 WPS 格式设置点击",{format_profiles_initialized:formatProfilesInitialized,config_version:formatConfigVersion,revision:formatConfigRevision});
    void openFormatSettings().catch((error) => {
      const code = stableErrorCode(error, "WPS_FORMAT_SETTINGS_OPEN_FAILED");
      node("message").textContent = "格式设置暂时无法打开。";
      node("error").textContent = displayError(code);
      log("ERROR", "wps.format_settings.dialog.open.failed", "WPS 格式设置打开失败", { error_code: code, error_type: error && error.name ? error.name : "Error" });
    });
  });
  node("letterhead_cancel").addEventListener("click", closeLetterheadForm);
  node("letterhead_modal").addEventListener("keydown", (e) => {
    if (e.key === "Escape") {
      e.preventDefault();
      closeLetterheadForm();
      return;
    }
    if (e.key === "Tab") {
      const focusables = node("letterhead_modal").querySelectorAll("input, select, button");
      if (!focusables.length) return;
      const first = focusables[0];
      const last = focusables[focusables.length - 1];
      if (e.shiftKey && document.activeElement === first) {
        e.preventDefault();
        last.focus();
      } else if (!e.shiftKey && document.activeElement === last) {
        e.preventDefault();
        first.focus();
      }
    }
  });
  node("content").querySelector(".mode-tabs")?.addEventListener("keydown", (e) => {
    if (e.key !== "ArrowLeft" && e.key !== "ArrowRight") return;
    e.preventDefault();
    const modeTabs = enabledModes();
    const currentIndex = modeTabs.indexOf(activeMode);
    const direction = e.key === "ArrowRight" ? 1 : -1;
    const nextIndex = (currentIndex + direction + modeTabs.length) % modeTabs.length;
    const nextMode = modeTabs[nextIndex];
    node(`${nextMode}_mode_tab`).focus();
    void switchMode(nextMode).catch((error) => {
      node("error").textContent = displayError(stableErrorCode(error, "WPS_MODE_SWITCH_FAILED"));
    });
  });
  node("letterhead_confirm").addEventListener("click", () => {
    node("letterhead_form_error").textContent = "";
    void submitLetterhead(false).catch((error) => {
      const code = stableErrorCode(error, "WPS_LETTERHEAD_ADD_FAILED");
      if (!node("letterhead_form_error").textContent) {
        node("letterhead_form_error").textContent = displayError(code);
      }
      log("ERROR", "taskpane.letterhead.submit.failed", "任务窗格版头请求失败", {
        command: "add_letterhead",
        error_code: code,
        error_type: error && error.name ? error.name : "Error"
      });
    });
  });
  const scopeValues = ["whole", "pre_format_pages"];
  const scopeOptions = [node("format_scope_whole"), node("format_scope_pages")];
  const scopeTrigger = node("format_scope_trigger");
  const scopeMenu = node("format_scope_menu");
  function closeScopeMenu(restoreFocus) {
    scopeMenu.hidden = true;
    scopeTrigger.setAttribute("aria-expanded", "false");
    if (restoreFocus) scopeTrigger.focus();
  }
  function openScopeMenu() {
    scopeMenu.hidden = false;
    scopeTrigger.setAttribute("aria-expanded", "true");
    scopeMenu.scrollIntoView({ block: "nearest" });
    scopeOptions[Math.max(0, scopeValues.indexOf(node("format_scope_mode").value))].focus();
  }

  function bindLegacyFormatScope() {
    scopeTrigger.addEventListener("click", () => {
      if (scopeMenu.hidden) openScopeMenu();
      else closeScopeMenu(true);
    });
    scopeTrigger.addEventListener("keydown", (event) => {
      if (event.key === "ArrowDown" || event.key === "ArrowUp") {
        event.preventDefault();
        openScopeMenu();
      } else if (event.key === "Escape") closeScopeMenu(false);
    });
    scopeOptions.forEach((option, index) => {
      option.addEventListener("click", () => {
        closeScopeMenu(true);
        const select = node("format_scope_mode");
        if (select.value !== scopeValues[index]) {
          select.value = scopeValues[index];
          select.dispatchEvent(new Event("change", { bubbles: true }));
        }
      });
      option.addEventListener("keydown", (event) => {
        if (event.key === "ArrowDown" || event.key === "ArrowUp" || event.key === "Home" || event.key === "End") {
          event.preventDefault();
          const next = event.key === "Home" ? 0 : event.key === "End" ? 1 : (index + 1) % 2;
          scopeOptions[next].focus();
        } else if (event.key === "Escape") {
          event.preventDefault();
          closeScopeMenu(true);
        } else if (event.key === "Tab") closeScopeMenu(true);
      });
    });
    ["click", "focusin"].forEach((name) => document.addEventListener(name, (event) => {
      if (!scopeMenu.hidden && !node("format_scope_picker").contains(event.target)) closeScopeMenu(false);
    }));
    node("format_scope_mode").addEventListener("change", () => {
      const selected = scopeValues.indexOf(node("format_scope_mode").value);
      scopeOptions.forEach((option, index) => option.setAttribute("aria-selected", String(index === selected)));
      node("format_scope_text").textContent = selected === 1 ? "指定页码" : "全文";
      const pageInput = node("format_page_spec");
      pageInput.disabled = node("format_scope_mode").value !== "pre_format_pages";
      node("format_page_scope").hidden = pageInput.disabled;
      if (!pageInput.disabled) pageInput.focus();
    });
  }
  if (taskpaneApplyVisible) bindLegacyFormatScope();
  node("format_mode_tab").addEventListener("click", () => void switchMode("format").catch((error) => {
    node("error").textContent = displayError(stableErrorCode(error, "WPS_READER_MODE_SWITCH_FAILED"));
  }));
  node("paper_mode_tab").addEventListener("click", () => void switchMode("paper").catch((error) => {
    const code = stableErrorCode(error, "PAPER_MODE_SWITCH_FAILED");
    node("paper_error").textContent = displayError(code);
  }));
  node("reader_mode_tab").addEventListener("click", () => void switchMode("reader").catch((error) => {
    node("error").textContent = displayError(stableErrorCode(error, "WPS_READER_MODE_SWITCH_FAILED"));
  }));
  node("close_panel").addEventListener("click", closePanel);

  try {
    applyModeVisibility();
    resetViewport("initial");
    installLayoutDiagnostics();
    scheduleSettledViewportReset();
    window.DocxToolTaskpaneLog = log;
    if (modeVisibility.reader) readerApi().initialize();
    if (activeMode !== "format") {
      const initialMode = activeMode;
      void activateMode(initialMode).catch((error) => {
        const code = stableErrorCode(error, initialMode === "paper" ? "PAPER_TEMPLATE_LOAD_FAILED" : "WPS_READER_MODE_SWITCH_FAILED");
        node(`${initialMode}_error`).textContent = displayError(code);
        log("ERROR", "taskpane.mode.initial.failed", "初始功能加载失败", { stage: initialMode, error_code: code });
      });
    }
    setBusinessButtonsDisabled(true);
    setStatus("CONNECTING");
    node("message").textContent = "正在连接 WPS Host…";
    window.addEventListener("beforeunload", (event) => {
      logLifecycleEvent("beforeunload", event);
      if (modeVisibility.reader) readerApi().pauseAndSave();
      stateWaitStopped = true;
    }, { once: true });
    window.addEventListener("unload", (event) => logLifecycleEvent("unload", event), { once: true });
    if (modeVisibility.format) void ensureFormatProfiles().catch((error) => {
      log("WARNING", "wps.format_profile.initialize.failed", "WPS 本地格式模板初始化失败，将在打开设置时重试", {
        error_code: stableErrorCode(error, "WPS_FORMAT_PROFILE_INITIALIZE_FAILED"),
        error_type: error && error.name ? error.name : "Error"
      });
    });
    void waitForStateChanges();
  } catch (error) {
    stateWaitStopped = true;
    setBusinessButtonsDisabled(true);
    const errorCode = stableErrorCode(error, "WPS_TASKPANE_LOAD_FAILED");
    setStatus("ERROR");
    node("message").textContent = "本地服务异常，请关闭 WPS 后重新打开。";
    node("error").textContent = displayError(errorCode);
    log("ERROR", "taskpane.load.failed", "任务窗格初始化失败", {
      pane_instance_id: paneInstanceId,
      error_code: errorCode,
      error_type: error && error.name ? error.name : "Error"
    });
  }
})();
