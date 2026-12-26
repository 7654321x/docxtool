(function () {
  "use strict";

  const globalObject = window;
  const app = globalObject.Application;
  const config = globalObject.DocxToolWpsConfig || {};
  const userErrors = globalObject.DocxToolUserErrors;
  if (!userErrors || typeof userErrors.messageForCode !== "function") {
    throw new Error("WPS_USER_ERROR_MESSAGES_UNAVAILABLE");
  }
  const TASKPANE_KEY = "docxtool_wps_taskpane_id_v1";
  const TASKPANE_VERSION_KEY = "docxtool_wps_taskpane_version_v1";
  const TASKPANE_PAGE_VERSION = "79";
  const RIBBON_ACTIONS = new Set(["apply", "format_settings", "preview", "clear_preview", "add_letterhead"]);
  const RIBBON_DIALOG_PAGE_VERSION = "13";
  const TASKPANE_DEFAULT_WIDTH = 422;
  const PREVIEW_KEY_PREFIX = "docxtool_wps_preview_v2:";
  const PAPER_PREVIEW_KEY_PREFIX = "docxtool_wps_paper_preview_v1:";
  // Save or Save As can change FullName while the document object stays the same.
  // Do not transfer ownership to another object that reuses the original name.
  const previewSessions = { official: new WeakMap(), paper: new WeakMap() };
  const PREVIEW_BATCH_SIZE = 5;
  const TASKPANE_HOST_PROBE_DELAYS_MS = [0, 100, 500, 1000];
  const SAVE_WAIT_ATTEMPTS = 30;
  const REOPEN_WAIT_ATTEMPTS = 30;
  const DOCX_SAVE_FORMAT = 12;
  const PANEL_READY_LAYOUT_SETTLE_MS = 150;
  let busy = false;
  let lastRequestId = "";
  let started = false;
  let bridgeRunning = false;
  let bridgeReady = false;
  let hostGeneration = 0;
  let hostState = {};
  let formatRequestMetrics = null;
  let statePublishChain = Promise.resolve();
  let statePublishError = "";
  let statePublishRetryable = false;
  let ribbonUI = null;
  let ribbonDispatching = false;
  let activeRibbonFormat = null; // Owned by this Host and request, never shared with another document or plugin.
  let taskpaneInstance = null;
  let taskpaneWidthPendingId = "";
  let logSequence = 0;
  let logTransportFailureReported = false;
  let logTransportUnavailableReported = false;
  const diagnosticModule = globalObject.DocxToolHostDiagnostics;
  if (!diagnosticModule || typeof diagnosticModule.safeDetails !== "function") {
    throw new Error("WPS_HOST_DIAGNOSTICS_MODULE_UNAVAILABLE");
  }
  const safeDetails = diagnosticModule.safeDetails;

  const roleModule = globalObject.DocxToolHostRoles;
  if (!roleModule || typeof roleModule.displayRole !== "function") {
    throw new Error("WPS_HOST_ROLE_MODULE_UNAVAILABLE");
  }
  const displayRole = roleModule.displayRole;
  const quickStyles = globalObject.DocxToolQuickStyles;
  if (!quickStyles || typeof quickStyles.update !== "function") {
    throw new Error("WPS_QUICK_STYLES_MODULE_UNAVAILABLE");
  }

  function storage() {
    if (!app || !app.PluginStorage) throw new Error("WPS_PLUGIN_STORAGE_UNAVAILABLE");
    return app.PluginStorage;
  }

  function readState() {
    return hostState;
  }

  function writeState(patch, publicationContext) {
    if (statePublishError) {
      const error = new Error(statePublishError);
      error.retryable = statePublishRetryable;
      throw error;
    }
    const state = Object.assign({}, hostState, patch, { updated_at: new Date().toISOString() });
    let serialized;
    try {
      serialized = JSON.stringify(state);
    } catch (error) {
      log("ERROR", "host.state.serialize_failed", "Host 状态序列化失败", {
        error_type: error && error.name ? error.name : "Error",
        error_code: "WPS_STATE_SERIALIZE_FAILED"
      });
      throw new Error("WPS_STATE_SERIALIZE_FAILED");
    }
    hostState = JSON.parse(serialized);
    if (bridgeReady) queueStatePublication(hostState, publicationContext);
    return state;
  }

  function randomId() {
    if (globalObject.crypto && typeof globalObject.crypto.randomUUID === "function") return globalObject.crypto.randomUUID();
    return `${Date.now().toString(36)}-${Math.random().toString(36).slice(2)}`;
  }

  const bootstrapId = String(globalObject.DocxToolBootstrapId || "");
  const hostInstanceIdShort = `host-${randomId().replace(/-/g, "").slice(0, 12)}`;
  let hostContextId = `host-context-${randomId()}`;
  let bridgeReconnectAttempt = 0;

  function sleep(milliseconds) {
    return new Promise((resolve) => setTimeout(resolve, milliseconds));
  }

  function taskpaneExpectedDockPosition() {
    const value = app && app.Enum ? Number(app.Enum.msoCTPDockPositionRight) : NaN;
    return Number.isFinite(value) ? value : -1;
  }

  function taskpaneDetails(pane, branch) {
    const width = pane && "Width" in pane ? Number(pane.Width) : NaN;
    const dockPosition = pane && "DockPosition" in pane ? Number(pane.DockPosition) : NaN;
    return {
      pane_branch: branch,
      pane_id: pane && pane.ID != null ? String(pane.ID) : "",
      pane_visible: Boolean(pane && pane.Visible === true),
      pane_width: Number.isFinite(width) ? width : -1,
      pane_dock_position: Number.isFinite(dockPosition) ? dockPosition : -1,
      pane_expected_dock_position: taskpaneExpectedDockPosition()
    };
  }

  function applyTaskpaneDefaultWidth(pane, branch, requestContext, finalAttempt = false) {
    if (!(pane && "Width" in pane)) return true;
    let failureStage = "width_write";
    const before = taskpaneDetails(pane, branch);
    try {
      log("INFO", "taskpane.width.write.start", "开始设置任务窗格目标宽度", {
        ...contextDetails(requestContext), ...before,
        pane_width_before: before.pane_width,
        pane_width_requested: TASKPANE_DEFAULT_WIDTH
      });
      pane.Width = TASKPANE_DEFAULT_WIDTH;
      failureStage = "width_readback";
      const after = taskpaneDetails(pane, branch);
      if (after.pane_width !== TASKPANE_DEFAULT_WIDTH) {
        throw new Error("WPS_TASKPANE_WIDTH_READBACK_FAILED");
      }
      taskpaneWidthPendingId = "";
      log("INFO", "taskpane.width.completed", "任务窗格显示后目标宽度已确认", {
        ...contextDetails(requestContext), ...after,
        pane_width_before: before.pane_width,
        pane_width_requested: TASKPANE_DEFAULT_WIDTH,
        pane_width_after: after.pane_width,
        pane_width_effective: true
      });
      return true;
    } catch (error) {
      const after = taskpaneDetails(pane, branch);
      const cause = stableErrorCode(error, "WPS_TASKPANE_WIDTH_SETTER_FAILED");
      const usable = pane.Visible === true
        && after.pane_dock_position === taskpaneExpectedDockPosition();
      const details = {
        ...contextDetails(requestContext), ...after,
        error_code: "WPS_TASKPANE_WIDTH_FAILED",
        reason: cause,
        stage: failureStage,
        error_type: error && error.name ? error.name : "Error",
        pane_width_before: before.pane_width,
        pane_width_requested: TASKPANE_DEFAULT_WIDTH,
        pane_width_after: after.pane_width,
        pane_width_effective: false
      };
      if (!usable) {
        log("ERROR", "taskpane.width.failed", "任务窗格不可用，宽度设置失败", details);
        throw new Error("WPS_TASKPANE_WIDTH_FAILED");
      }
      // WPS may reject Width immediately after Visible=true while laying out.
      // Keep the already usable pane registered; retry after panel_ready settles.
      taskpaneWidthPendingId = finalAttempt ? "" : String(pane.ID);
      log(finalAttempt ? "ERROR" : "INFO",
        finalAttempt ? "taskpane.width.failed" : "taskpane.width.retry.pending",
        finalAttempt ? "WPS 工作区稳定后仍无法调整窗格宽度" : "WPS 窗格宽度暂未生效，等待工作区稳定后重试",
        details);
      return false;
    }
  }

  function taskpaneHostDetails(pane, branch, checkpoint, requestContext, extras) {
    const document = app && app.ActiveDocument;
    const currentDocumentName = activeDocumentName();
    const expectedDocumentName = requestContext && requestContext.document_name
      ? String(requestContext.document_name)
      : "";
    const details = Object.assign({}, contextDetails(requestContext), taskpaneDetails(pane, branch), {
      checkpoint,
      active_document_present: Boolean(document),
      active_window_present: Boolean(document && document.ActiveWindow),
      document_matches_expected: !expectedDocumentName || currentDocumentName === expectedDocumentName
    }, extras || {});
    if (currentDocumentName) details.document_name = currentDocumentName;
    return details;
  }

  function logStoredTaskpaneSnapshot(event, message, checkpoint, requestContext, extras) {
    try {
      const storedPaneId = readTaskpaneId(requestContext);
      const pane = storedPaneId && app && typeof app.GetTaskPane === "function"
        ? app.GetTaskPane(Number(storedPaneId))
        : null;
      log("INFO", event, message, taskpaneHostDetails(
        pane,
        "stored",
        checkpoint,
        requestContext,
        Object.assign({
          pane_found: Boolean(pane),
          stored_pane_id_present: Boolean(storedPaneId)
        }, extras || {})
      ));
    } catch (error) {
      log("WARNING", `${event}.failed`, "任务窗格宿主状态快照采集失败", {
        ...contextDetails(requestContext), checkpoint,
        error_code: "WPS_TASKPANE_HOST_SNAPSHOT_FAILED",
        error_type: error && error.name ? error.name : "Error"
      });
    }
  }

  function scheduleTaskpaneHostSnapshots(pane, branch, requestContext) {
    const paneId = pane && pane.ID != null ? Number(pane.ID) : NaN;
    TASKPANE_HOST_PROBE_DELAYS_MS.forEach((delay) => {
      setTimeout(() => {
        try {
          const observedPane = Number.isFinite(paneId) && app && typeof app.GetTaskPane === "function"
            ? app.GetTaskPane(paneId)
            : null;
          log("INFO", "taskpane.host_state.snapshot", "任务窗格宿主属性延时快照已采集", taskpaneHostDetails(
            observedPane,
            branch,
            `after_open_${delay}ms`,
            requestContext,
            {
              observed_delay_ms: delay,
              pane_found: Boolean(observedPane),
              pane_reference_matches: Boolean(observedPane && observedPane === pane)
            }
          ));
        } catch (error) {
          log("WARNING", "taskpane.host_state.snapshot.failed", "任务窗格宿主属性延时快照采集失败", {
            ...contextDetails(requestContext), checkpoint: `after_open_${delay}ms`,
            observed_delay_ms: delay,
            error_code: "WPS_TASKPANE_HOST_SNAPSHOT_FAILED",
            error_type: error && error.name ? error.name : "Error"
          });
        }
      }, delay);
    });
  }

  function logUnexpectedTaskpaneDock(pane, branch, requestContext) {
    const details = taskpaneDetails(pane, branch);
    if (details.pane_expected_dock_position < 0 || details.pane_dock_position < 0
        || details.pane_expected_dock_position === details.pane_dock_position) return;
    log("WARNING", "taskpane.dock_position.unexpected", "任务窗格实际停靠位置与 WPS 右侧停靠枚举不一致", {
      ...contextDetails(requestContext), ...details,
      error_code: "WPS_TASKPANE_DOCK_POSITION_UNEXPECTED"
    });
  }

  function activateDocumentAfterTaskpaneOpen(requestContext, branch) {
    const document = app && app.ActiveDocument;
    if (!document) {
      log("INFO", "taskpane.document_focus.skipped", "当前没有活动文档，任务窗格保持网页焦点", {
        ...contextDetails(requestContext), pane_branch: branch, reason: "no_active_document"
      });
      return;
    }
    const startedAt = Date.now();
    log("INFO", "taskpane.document_focus.start", "开始将焦点交还当前文档窗口", {
      ...contextDetails(requestContext), pane_branch: branch,
      active_document_present: true,
      active_window_present: Boolean(document.ActiveWindow)
    });
    if (typeof document.Activate !== "function") {
      log("ERROR", "taskpane.document_activate.unsupported", "WPS 当前文档不支持 Activate", {
        ...contextDetails(requestContext), pane_branch: branch,
        error_code: "WPS_DOCUMENT_ACTIVATE_UNSUPPORTED"
      });
      throw new Error("WPS_DOCUMENT_ACTIVATE_UNSUPPORTED");
    }
    log("INFO", "taskpane.document_activate.start", "开始激活当前 WPS 文档", {
      ...contextDetails(requestContext), pane_branch: branch,
      active_document_present: true
    });
    try {
      document.Activate();
    } catch (error) {
      log("ERROR", "taskpane.document_activate.failed", "WPS 当前文档激活失败", {
        ...contextDetails(requestContext), pane_branch: branch,
        error_code: "WPS_DOCUMENT_ACTIVATE_FAILED",
        error_type: error && error.name ? error.name : "Error"
      });
      throw new Error("WPS_DOCUMENT_ACTIVATE_FAILED");
    }
    log("INFO", "taskpane.document_activate.completed", "当前 WPS 文档已激活", {
      ...contextDetails(requestContext), pane_branch: branch,
      active_document_present: Boolean(app && app.ActiveDocument)
    });
    const activeWindow = document.ActiveWindow;
    if (!activeWindow || typeof activeWindow.Activate !== "function") {
      log("ERROR", "taskpane.document_window_activate.unsupported", "WPS 当前文档窗口不支持 Activate", {
        ...contextDetails(requestContext), pane_branch: branch,
        error_code: "WPS_DOCUMENT_WINDOW_ACTIVATE_UNSUPPORTED"
      });
      throw new Error("WPS_DOCUMENT_WINDOW_ACTIVATE_UNSUPPORTED");
    }
    log("INFO", "taskpane.document_window_activate.start", "开始激活当前 WPS 文档窗口", {
      ...contextDetails(requestContext), pane_branch: branch,
      active_window_present: true
    });
    try {
      activeWindow.Activate();
    } catch (error) {
      log("ERROR", "taskpane.document_window_activate.failed", "WPS 当前文档窗口激活失败", {
        ...contextDetails(requestContext), pane_branch: branch,
        error_code: "WPS_DOCUMENT_WINDOW_ACTIVATE_FAILED",
        error_type: error && error.name ? error.name : "Error"
      });
      throw new Error("WPS_DOCUMENT_WINDOW_ACTIVATE_FAILED");
    }
    log("INFO", "taskpane.document_window_activate.completed", "当前 WPS 文档窗口已激活", {
      ...contextDetails(requestContext), pane_branch: branch,
      active_window_present: Boolean(document.ActiveWindow)
    });
    log("INFO", "taskpane.document_focus.completed", "焦点已交还当前文档窗口", {
      ...contextDetails(requestContext), pane_branch: branch,
      duration_ms: Date.now() - startedAt
    });
  }

  // Used only for user-triggered native style synchronization. Startup and
  // panel_ready must not block on document style reads or writes.
  function nativeStyleDocumentIdentity(document) {
    if (!document) return { value: "", readable: false, reason: "no_document" };
    try {
      const fullName = document.FullName;
      const value = typeof fullName === "string" ? normalizePath(fullName.trim()) : "";
      return { value, readable: true, reason: value ? "" : "document_identity_empty" };
    } catch (_) {
      return { value: "", readable: false, reason: "document_identity_read_failed" };
    }
  }

  function nativeStyleLifecycle(expected) {
    const generation = hostGeneration;
    const owner = globalObject.DocxToolHostRuntime;
    function cancel(reason) {
      const error = new Error("WPS_QUICK_STYLES_CANCELLED");
      error.reason = reason;
      return error;
    }
    function checkCurrent() {
      let reason = "";
      if (globalObject.DocxToolHostRuntime !== owner || hostGeneration !== generation ||
          (generation > 0 && (!bridgeRunning || !bridgeReady))) {
        reason = "host_invalidated";
      } else {
        let current;
        try { current = app && app.ActiveDocument; } catch (_) { reason = "active_document_read_failed"; }
        const actual = nativeStyleDocumentIdentity(current);
        reason = reason || expected.reason || actual.reason;
        if (!reason && actual.value !== expected.value) reason = "document_changed";
      }
      if (reason) throw cancel(reason);
    }
    return {
      checkCurrent,
      async validateHost() {
        checkCurrent();
        if (generation > 0) {
          // Reuse the existing nonblocking state snapshot contract. A different
          // Host may have registered in another JS context while we yielded.
          let snapshot;
          try {
            snapshot = await bridgeApi("/v1/bridge/state/wait", {
              after_revision: 0, host_generation: generation, timeout_seconds: 0,
            }, null);
          } catch (cause) {
            bridgeRunning = false;
            bridgeReady = false;
            const error = cancel("host_invalidated");
            error.cause = cause;
            throw error;
          }
          if (snapshot.host_generation !== generation) {
            bridgeRunning = false;
            bridgeReady = false;
            throw cancel("host_invalidated");
          }
        }
        checkCurrent();
      }
    };
  }

  async function runPanelReady(requestContext) {
    const startedAt = Date.now();
    log("INFO", "panel_ready.start", "任务窗格加载完成，开始确认工作区布局", {
      ...contextDetails(requestContext), pane_branch: "panel_ready"
    });
    logStoredTaskpaneSnapshot(
      "panel_ready.host_snapshot.before",
      "工作区确认前窗格状态已采集",
      "before_panel_ready_lifecycle",
      requestContext,
      { command: "panel_ready" }
    );

    // The pane was already docked and shown by openTaskpane(). Creating a
    // temporary document to force a workspace repaint changes the active
    // document/focus and can block WPS. panel_ready must touch panes only.
    const pendingId = taskpaneWidthPendingId;
    const pane = taskpaneInstance;
    const expectedGeneration = hostGeneration;
    const expectedPaneId = pane ? String(pane.ID) : "";
    function assertCurrentPane() {
      if (hostGeneration !== expectedGeneration || !hostGeneration ||
          !pane || taskpaneInstance !== pane ||
          String(pane.ID) !== expectedPaneId ||
          readTaskpaneId(requestContext) !== expectedPaneId) {
        throw new Error("WPS_PANEL_READY_PANE_STALE");
      }
      if (pane.Visible !== true) throw new Error("WPS_PANEL_READY_PANE_NOT_VISIBLE");
      const expectedDock = taskpaneExpectedDockPosition();
      if (expectedDock < 0 || Number(pane.DockPosition) !== expectedDock) {
        throw new Error("WPS_PANEL_READY_DOCK_INVALID");
      }
    }
    assertCurrentPane();
    if (pendingId && pane && String(pane.ID) === pendingId && pane.Visible === true) {
      log("INFO", "panel_ready.layout_settle.start", "原生窗格宽度待重试，等待布局稳定", {
        ...contextDetails(requestContext), stage: "layout_settle",
        interval_ms: PANEL_READY_LAYOUT_SETTLE_MS
      });
      const settleStartedAt = Date.now();
      await sleep(PANEL_READY_LAYOUT_SETTLE_MS);
      log("INFO", "panel_ready.layout_settle.completed", "窗格宽度重试等待结束", {
        ...contextDetails(requestContext), stage: "layout_settle",
        duration_ms: Date.now() - settleStartedAt
      });
      // While yielded, another pane/Host might have replaced this one.
      if (taskpaneWidthPendingId === pendingId && taskpaneInstance === pane && pane.Visible === true) {
        applyTaskpaneDefaultWidth(pane, "panel_ready", requestContext, true);
      } else if (taskpaneWidthPendingId === pendingId) {
        taskpaneWidthPendingId = "";
      }
    } else {
      // A ready pane needs no artificial delay; stale retries must not affect
      // a newer pane, and panel_ready must also work without an open document.
      if (pendingId) taskpaneWidthPendingId = "";
      log("INFO", "panel_ready.layout_settle.skipped", "原生窗格宽度无需重试", {
        ...contextDetails(requestContext), reason: pendingId ? "stale_pane" : "no_width_retry"
      });
    }
    // Yielded layout retries may outlive this pane or Host generation.
    assertCurrentPane();
    logStoredTaskpaneSnapshot(
      "panel_ready.host_snapshot.after",
      "工作区确认后窗格状态已采集",
      "after_panel_ready_lifecycle",
      requestContext,
      { command: "panel_ready" }
    );
    log("INFO", "panel_ready.completed", "任务窗格工作区就绪确认完成", {
      ...contextDetails(requestContext), duration_ms: Date.now() - startedAt
    });
  }

  function stableErrorCode(error, fallback) {
    const value = error && error.message ? String(error.message) : "";
    return /^[A-Z][A-Z0-9_]{2,100}$/.test(value) ? value : fallback;
  }

  function commandFailureMessage(errorCode) {
    return userErrors.messageForCode(errorCode);
  }

  function log(level, event, message, details, entries) {
    const safe = safeDetails(details);
    if (bootstrapId) safe.bootstrap_id = bootstrapId;
    safe.host_instance_id_short = hostInstanceIdShort;
    safe.event_sequence = ++logSequence;
    const line = `【WPS 宿主】${message} | [WPS][host] ${event}`;
    if (level === "ERROR") console.error(line, safe);
    else if (level === "WARN" || level === "WARNING") console.warn(line, safe);
    else console.log(line, safe);
    if (!config.controlBaseUrl || !config.sessionToken || typeof fetch !== "function") {
      if (!logTransportUnavailableReported) {
        logTransportUnavailableReported = true;
        console.error("【WPS 宿主】日志传输所需的控制地址或会话配置缺失 | [WPS][host] log.transport.unavailable", {
          control_url_present: Boolean(config.controlBaseUrl),
          token_present: Boolean(config.sessionToken),
          error_code: "WPS_LOG_TRANSPORT_UNAVAILABLE"
        });
      }
      return;
    }
    const entry = { level, component: "host", event, message, details: safe };
    if (entries) entries.push(entry);
    else postHostLog(entry, safe.request_id);
  }

  function postHostLog(body, id) {
    const headers = { "Content-Type": "application/json", "Authorization": `Bearer ${config.sessionToken}` };
    if (id) headers["X-DocxTool-Request-Id"] = id;
    void fetch(`${config.controlBaseUrl}/v1/log`, {
      method: "POST",
      headers,
      body: JSON.stringify(body)
    }).then((response) => {
      if (!response.ok) throw new Error("WPS_LOG_HTTP_FAILED");
      logTransportFailureReported = false;
    }).catch((error) => {
      if (logTransportFailureReported) return;
      logTransportFailureReported = true;
      console.error("【WPS 宿主】日志发送到本地控制服务失败；请检查响应及异常类型 | [WPS][host] log.transport.failed", {
        error_code: stableErrorCode(error, "WPS_LOG_TRANSPORT_FAILED")
      });
    });
  }

  function requestId(requestContext) {
    return requestContext && requestContext.request_id ? requestContext.request_id : "";
  }

  function contextDetails(requestContext) {
    const documentName = requestContext && requestContext.document_name
      ? String(requestContext.document_name)
      : activeDocumentName();
    const details = { request_id: requestId(requestContext) };
    if (documentName) details.document_name = documentName;
    return details;
  }

  async function bridgeApi(path, body, requestContext, signal) {
    if (!config.controlBaseUrl || !config.sessionToken) throw new Error("WPS_CONTROL_NOT_CONFIGURED");
    let response;
    try {
      response = await fetch(`${config.controlBaseUrl}${path}`, {
        method: "POST",
        signal,
        headers: {
          "Content-Type": "application/json",
          "Authorization": `Bearer ${config.sessionToken}`,
          "X-DocxTool-Request-Id": requestId(requestContext)
        },
        body: JSON.stringify(body || {})
      });
    } catch (cause) {
      if (signal?.aborted) throw cause;
      const error = new Error("WPS_BRIDGE_REQUEST_FAILED");
      error.name = cause && cause.name ? cause.name : "Error";
      error.retryable = true;
      log("WARNING", "host.bridge.request.failed", "Host 通信请求传输失败", {
        error_code: error.message, error_type: error.name
      });
      throw error;
    }
    let payload;
    try {
      payload = await response.json();
    } catch (cause) {
      if (signal?.aborted) throw cause;
      const error = new Error("WPS_BRIDGE_RESPONSE_INVALID");
      error.retryable = Boolean(cause && ["TypeError", "AbortError"].includes(cause.name)) ||
        response.status === 408 || response.status === 425 ||
        response.status === 429 || response.status >= 500;
      log("WARNING", "host.bridge.response.invalid", "Host 通信响应无法解析", {
        status: response.status, error_code: error.message,
        error_type: cause && cause.name ? cause.name : "Error"
      });
      throw error;
    }
    if (!response.ok || !payload.ok) {
      const error = new Error(payload.error_code || "WPS_BRIDGE_REQUEST_FAILED");
      error.status = response.status;
      error.retryable = !response.ok && (
        response.status === 408 || response.status === 425 ||
        response.status === 429 || response.status >= 500
      );
      throw error;
    }
    return payload.data;
  }

  function stateRequestContext(state) {
    const active = state && state.active_request;
    if (!active || !active.request_id) return { request_id: "" };
    return { request_id: active.request_id };
  }

  function queueStatePublication(state, publicationContext) {
    const snapshot = JSON.parse(JSON.stringify(state));
    const context = publicationContext ? { request_id: requestId(publicationContext) } : stateRequestContext(snapshot);
    statePublishChain = statePublishChain.then(async () => {
      if (statePublishError) {
        const error = new Error(statePublishError);
        error.retryable = statePublishRetryable;
        throw error;
      }
      try {
        const result = await bridgeApi("/v1/bridge/state", {
          host_context_id: hostContextId,
          host_generation: hostGeneration,
          // Local bridge metadata only. Never persist a window handle in
          // task state, diagnostics or a remotely reported format result.
          ...(publicationContext?.formatWindow ? { format_window: publicationContext.formatWindow } : {}),
          ...(publicationContext?.formatRepaint ? { format_repaint: publicationContext.formatRepaint } : {}),
          state: snapshot
        }, context);
        log("INFO", "host.bridge.state.published", "Host 状态已发布到通信桥", {
          ...context, host_generation: result.host_generation,
          state_revision: result.state_revision, current_status: snapshot.status || "",
          stage: snapshot.stage || ""
        });
      } catch (error) {
        const errorCode = stableErrorCode(error, "WPS_BRIDGE_STATE_PUBLISH_FAILED");
        statePublishError = errorCode;
        statePublishRetryable = Boolean(error && error.retryable);
        bridgeReady = false;
        bridgeRunning = false;
        log("ERROR", "host.bridge.state.publish_failed", "Host 状态发布失败", {
          ...context, host_generation: hostGeneration,
          current_status: snapshot.status || "", stage: snapshot.stage || "",
          error_code: errorCode,
          error_type: error && error.name ? error.name : "Error"
        });
        const publicationError = new Error(errorCode);
        publicationError.retryable = statePublishRetryable;
        throw publicationError;
      }
    });
    void statePublishChain.catch(() => {});
  }

  async function flushStatePublication() {
    await statePublishChain;
    if (statePublishError) {
      const error = new Error(statePublishError);
      error.retryable = statePublishRetryable;
      throw error;
    }
  }

  async function api(requestPath, body, method, requestContext) {
    const path = requestPath.split("?", 1)[0];
    if (!config.controlBaseUrl || !config.sessionToken) throw new Error("WPS_CONTROL_NOT_CONFIGURED");
    const requestMethod = method || "POST";
    const startedAt = Date.now();
    log("INFO", "api.request.start", "Control API 请求开始", Object.assign(contextDetails(requestContext), { method: requestMethod, path }));
    try {
      const response = await fetch(`${config.controlBaseUrl}${requestPath}`, {
        method: requestMethod,
        ...(requestMethod === "GET" ? { cache: "no-store" } : {}),
        headers: {
          "Content-Type": "application/json",
          "Authorization": `Bearer ${config.sessionToken}`,
          "X-DocxTool-Request-Id": requestId(requestContext)
        },
        body: requestMethod === "GET" ? undefined : JSON.stringify(body || {})
      });
      const payload = await response.json();
      if (!response.ok || !payload.ok) throw new Error(payload.error_code || "WPS_CONTROL_REQUEST_FAILED");
      log("INFO", "api.request.completed", "Control API 请求完成", {
        ...contextDetails(requestContext), method: requestMethod, path, http_status: response.status,
        response_ok: true, duration_ms: Date.now() - startedAt
      });
      return payload.data;
    } catch (error) {
      const errorCode = stableErrorCode(error, "WPS_CONTROL_REQUEST_FAILED");
      log("ERROR", "api.request.failed", "Control API 请求失败", {
        ...contextDetails(requestContext), method: requestMethod, path,
        error_code: errorCode,
        error_type: error && error.name ? error.name : "Error",
        duration_ms: Date.now() - startedAt
      });
      throw new Error(errorCode);
    }
  }

  async function activeRibbonFormatConfig(requestContext) {
    const result = await api("/v1/format/profiles/active", null, "GET", requestContext);
    const profile = result && result.active_profile;
    if (!profile || typeof profile !== "object" || !profile.format_config || typeof profile.format_config !== "object") {
      log("ERROR", "ribbon.format_profile.invalid", "Ribbon 操作读取到的格式模板无效", {
        ...contextDetails(requestContext), error_code: "WPS_FORMAT_PROFILE_RESPONSE_INVALID"
      });
      throw new Error("WPS_FORMAT_PROFILE_RESPONSE_INVALID");
    }
    return JSON.parse(JSON.stringify(profile.format_config));
  }

  async function enqueueRibbonCommand(commandName, requestContext, options = {}) {
    const body = {
      request_id: requestContext.request_id,
      command: commandName,
      source: "ribbon",
      pane_instance_id: "",
      host_generation: hostGeneration,
      document_path_hash: requestContext.document_path_hash || ""
    };
    if (["preview", "apply", "sync_quick_styles"].includes(commandName)) {
      body.format_config = options.format_config || await activeRibbonFormatConfig(requestContext);
    }
    if (options.host_context_id) body.host_context_id = options.host_context_id;
    if (commandName === "apply" && options.format_scope) body.format_scope = options.format_scope;
    if (commandName === "add_letterhead") body.letterhead = options.letterhead || null;
    log("INFO", "ribbon.command.submit.start", "开始提交 Ribbon 直达命令", {
      ...contextDetails(requestContext), command: commandName,
      host_generation: hostGeneration, document_hash_present: Boolean(body.document_path_hash)
    });
    const result = await bridgeApi("/v1/bridge/command", body, requestContext);
    setRibbonStatus(commandName === "clear_preview" ? "正在清除预览…" : "正在执行请求…", requestContext);
    log("INFO", "ribbon.command.submit.completed", "Ribbon 直达命令已提交", {
      ...contextDetails(requestContext), command: commandName,
      command_sequence: result.command_sequence, host_generation: hostGeneration
    });
    return result;
  }

  function activeDocument() {
    const document = app && app.ActiveDocument;
    if (!document) throw new Error("WPS_ACTIVE_DOCUMENT_MISSING");
    return document;
  }

  function activeDocumentName() {
    // Optional diagnostic context must not turn a closed/unreadable document
    // into a failure of an otherwise safely skipped synchronization.
    try {
      const document = app && app.ActiveDocument;
      return document && document.Name ? String(document.Name).replace(/[\r\n]/g, " ").slice(0, 120) : "";
    } catch (_) { return ""; }
  }

  function forceStatusBarVisible(command, requestContext) {
    try {
      if (!app || !("DisplayStatusBar" in app)) {
        throw new Error("WPS_STATUS_BAR_UNSUPPORTED");
      }
      if (app.DisplayStatusBar !== true) {
        app.DisplayStatusBar = true;
      }
      if (app.DisplayStatusBar !== true) {
        throw new Error("WPS_STATUS_BAR_READBACK_FAILED");
      }
      log("INFO", "host.ui_state.status_bar.enabled", "WPS 状态栏已强制开启", {
        ...contextDetails(requestContext), command,
        status_bar_visible: true
      });
      return true;
    } catch (error) {
      log("ERROR", "host.ui_state.status_bar.enable_failed", "WPS 状态栏强制开启失败", {
        ...contextDetails(requestContext), command,
        error_code: stableErrorCode(error, "WPS_STATUS_BAR_ENABLE_FAILED"),
        error_type: error && error.name ? error.name : "Error"
      });
      return false;
    }
  }

  function setRibbonStatus(message, requestContext, diagnostic = true) {
    if (!requestContext || requestContext.source !== "ribbon") return false;
    const text = String(message || "").replace(/[\r\n]/g, " ").slice(0, 240);
    try {
      if (!app || !("StatusBar" in app)) {
        if (diagnostic) log("WARNING", "host.ui_state.status_bar.message_unsupported", "WPS 状态栏不支持执行反馈", {
          ...contextDetails(requestContext),
          error_code: "WPS_STATUS_BAR_MESSAGE_UNSUPPORTED"
        });
        return false;
      }
      app.StatusBar = text;
      if (diagnostic) log("INFO", "host.ui_state.status_bar.message", "已更新 WPS 状态栏执行反馈", {
        ...contextDetails(requestContext), status_bar_message_present: Boolean(text)
      });
      return true;
    } catch (error) {
      if (diagnostic) log("WARNING", "host.ui_state.status_bar.message_failed", "WPS 状态栏执行反馈更新失败", {
        ...contextDetails(requestContext),
        error_code: "WPS_STATUS_BAR_MESSAGE_FAILED",
        error_type: error && error.name ? error.name : "Error"
      });
      return false;
    }
  }

  function normalizePath(value) {
    return String(value || "").replace(/\//g, "\\").toLowerCase();
  }

  function savedDocumentPath() {
    const path = String(activeDocument().FullName || "");
    if (!path) throw new Error("WPS_DOCUMENT_PATH_MISSING");
    return path;
  }

  function savedDocxPath() {
    const path = savedDocumentPath();
    if (!path.toLowerCase().endsWith(".docx")) throw new Error("WPS_DOCUMENT_NOT_DOCX");
    return path;
  }

  function previewDocumentKey(document = activeDocument()) {
    // A new WPS document can have a window name but no filesystem path.
    const key = String(document.FullName || document.Name || "");
    if (!key) throw new Error("WPS_ACTIVE_DOCUMENT_MISSING");
    return key;
  }

  function readOnlyCommandDocumentPath(requestContext, command) {
    const document = activeDocument();
    if (document.Saved !== true) {
      log("WARNING", "document.readonly_preflight.unsaved", "只读操作检测到未保存修改，已停止自动保存", {
        ...contextDetails(requestContext), command,
        error_code: "WPS_READONLY_REQUIRES_SAVED_DOCUMENT"
      });
      throw new Error("WPS_READONLY_REQUIRES_SAVED_DOCUMENT");
    }
    return savedDocumentPath();
  }

  async function saveActiveDocument(requestContext, purpose, requireDocx = true) {
    const document = activeDocument();
    if (typeof document.Save !== "function") {
      log("ERROR", "document.save.unsupported", "当前 WPS 文档不支持保存", {
        ...contextDetails(requestContext), stage: purpose,
        error_code: "WPS_DOCUMENT_SAVE_UNSUPPORTED"
      });
      throw new Error("WPS_DOCUMENT_SAVE_UNSUPPORTED");
    }
    log("INFO", "document.save.invoke.start", "开始调用 WPS Document.Save", {
      ...contextDetails(requestContext), stage: purpose
    });
    try {
      document.Save();
    } catch (error) {
      log("ERROR", "document.save.invoke.failed", "WPS Document.Save 调用失败", {
        ...contextDetails(requestContext), stage: purpose,
        error_code: "WPS_DOCUMENT_SAVE_CALL_FAILED",
        error_type: error && error.name ? error.name : "Error"
      });
      throw new Error("WPS_DOCUMENT_SAVE_CALL_FAILED");
    }
    log("INFO", "document.save.invoke.completed", "WPS Document.Save 调用已返回", {
      ...contextDetails(requestContext), stage: purpose
    });
    log("INFO", "document.save.wait.start", "开始等待 WPS 确认文档已保存", {
      ...contextDetails(requestContext), stage: purpose
    });
    for (let attempt = 0; attempt < SAVE_WAIT_ATTEMPTS; attempt += 1) {
      if (document.Saved === true) {
        let path;
        try {
          path = requireDocx ? savedDocxPath() : savedDocumentPath();
        } catch (error) {
          const code = stableErrorCode(error, "WPS_DOCUMENT_PATH_INVALID");
          log("ERROR", "document.path.invalid", "已保存文档的路径无效", {
            ...contextDetails(requestContext), stage: purpose, error_code: code
          });
          throw new Error(code);
        }
        log("INFO", "document.save.wait.completed", "WPS 已确认文档保存完成", {
          ...contextDetails(requestContext), stage: purpose, wait_attempts: attempt + 1
        });
        return path;
      }
      await sleep(100);
    }
    log("ERROR", "document.save.wait.timeout", "等待 WPS 保存确认超时", {
      ...contextDetails(requestContext), stage: purpose,
      wait_attempts: SAVE_WAIT_ATTEMPTS, error_code: "WPS_DOCUMENT_SAVE_TIMEOUT"
    });
    throw new Error("WPS_DOCUMENT_SAVE_TIMEOUT");
  }

  async function waitForActiveDocument(expectedPath, requestContext, purpose) {
    const expected = normalizePath(expectedPath);
    log("INFO", "document.path.wait.start", "开始等待 WPS 激活目标文档", {
      ...contextDetails(requestContext), stage: purpose
    });
    for (let attempt = 0; attempt < REOPEN_WAIT_ATTEMPTS; attempt += 1) {
      const current = app && app.ActiveDocument ? normalizePath(app.ActiveDocument.FullName) : "";
      if (current === expected) {
        log("INFO", "document.path.wait.completed", "WPS 已激活目标文档", {
          ...contextDetails(requestContext), stage: purpose, wait_attempts: attempt + 1
        });
        return;
      }
      await sleep(100);
    }
    log("ERROR", "document.path.wait.timeout", "等待 WPS 激活目标文档超时", {
      ...contextDetails(requestContext), stage: purpose,
      wait_attempts: REOPEN_WAIT_ATTEMPTS, error_code: "WPS_DOCUMENT_REOPEN_TIMEOUT"
    });
    throw new Error("WPS_DOCUMENT_REOPEN_TIMEOUT");
  }

  function sourceIsActive(sourcePath) {
    return Boolean(app && app.ActiveDocument && normalizePath(app.ActiveDocument.FullName) === normalizePath(sourcePath));
  }

  async function sha256(value) {
    if (!globalObject.crypto || !globalObject.crypto.subtle) throw new Error("WEB_CRYPTO_UNAVAILABLE");
    const digest = await globalObject.crypto.subtle.digest("SHA-256", new TextEncoder().encode(String(value)));
    return Array.from(new Uint8Array(digest), (item) => item.toString(16).padStart(2, "0")).join("");
  }

  function stripWpsTerminator(value) {
    let text = String(value || "");
    if (text.endsWith("\r\f")) text = text.slice(0, -2);
    if (text.endsWith("\x07")) text = text.slice(0, -1);
    if (text.endsWith("\r")) text = text.slice(0, -1);
    return text;
  }

  function characterOrdinalAtUtf16Offset(value, offset) {
    let position = 0;
    let ordinal = 0;
    for (const character of value) {
      if (position === offset) return ordinal;
      position += character.length;
      ordinal += 1;
    }
    if (position === offset) return ordinal;
    throw new Error("HOST_RANGE_UTF16_BOUNDARY_INVALID");
  }

  function mapWpsCharacterBoundaries(characters, startUtf16, endUtf16) {
    let count;
    try {
      count = Number(characters.Count);
    } catch (_) {
      throw new Error("PREVIEW_RANGE_CHARACTER_LOOKUP_FAILED");
    }
    if (!Number.isInteger(count) || count < 1) {
      return { first: null, last: null, firstOrdinal: null, endOrdinal: null };
    }
    let position = 0;
    let first = null;
    let last = null;
    let firstOrdinal = null;
    let endOrdinal = null;
    for (let ordinal = 0; ordinal < count && position < endUtf16; ordinal += 1) {
      let current;
      let text;
      try {
        current = characters.Item(ordinal + 1);
        if (!current) break;
        text = stripWpsTerminator(current.Text);
      } catch (_) {
        throw new Error("PREVIEW_RANGE_CHARACTER_LOOKUP_FAILED");
      }
      const nextPosition = position + text.length;
      if (!first && position === startUtf16 && nextPosition > position) {
        first = current;
        firstOrdinal = ordinal;
      }
      if (nextPosition === endUtf16 && nextPosition > position) {
        last = current;
        endOrdinal = ordinal + 1;
      }
      if (
        nextPosition > endUtf16
        || (position < startUtf16 && nextPosition > startUtf16)
      ) {
        throw new Error("HOST_RANGE_UTF16_BOUNDARY_INVALID");
      }
      position = nextPosition;
      if (first && last) break;
    }
    return { first, last, firstOrdinal, endOrdinal };
  }

  async function currentDocumentPathHash(requireDocx = true, command) {
    const path = ["preview", "clear_preview", "inspect_letterhead", "add_letterhead"].includes(command) ? previewDocumentKey()
      : requireDocx ? savedDocxPath() : savedDocumentPath();
    return sha256(normalizePath(path));
  }

  function bindPreviewDocument(path, requestContext) {
    const expected = normalizePath(path);
    const generation = hostGeneration;
    return (stage) => {
      if (generation === hostGeneration && expected &&
          normalizePath(app?.ActiveDocument?.FullName || app?.ActiveDocument?.Name) === expected) return;
      log("WARNING", "preview.document_binding.changed", "预览目标已切换，停止本次操作", {
        ...contextDetails(requestContext), stage, error_code: "PREVIEW_DOCUMENT_CHANGED"
      });
      throw new Error("PREVIEW_DOCUMENT_CHANGED");
    };
  }

  function previewStorageKey(documentPathHash, domain = "official") {
    return domain === "paper"
      ? `${PAPER_PREVIEW_KEY_PREFIX}${documentPathHash}`
      : `${PREVIEW_KEY_PREFIX}${documentPathHash}`;
  }

  function previewAuthorIdentities(session) {
    const candidates = session && session.authors
      ? [session.authors.confirmed, session.authors.review]
      : [session];
    return candidates.filter((identity) => identity
      && typeof identity.author === "string"
      && identity.author.length > 0
      && typeof identity.initial === "string"
      && identity.initial.length > 0);
  }

  async function buildHostSnapshot(requestContext, requireDocx = true, captureNumbering, physicalRows = null, partialRows = null) {
    const document = activeDocument();
    const paragraphsCollection = document.Paragraphs;
    if (!paragraphsCollection || typeof paragraphsCollection.Item !== "function") {
      log("ERROR", "host_snapshot.paragraphs.unsupported", "WPS 段落集合不可用", {
        ...contextDetails(requestContext), error_code: "WPS_HOST_PARAGRAPHS_UNSUPPORTED"
      });
      throw new Error("WPS_HOST_PARAGRAPHS_UNSUPPORTED");
    }
    const count = physicalRows ? 0 : Number(paragraphsCollection.Count || 0);
    const documentHasTables = !physicalRows && Boolean(document.Tables && Number(document.Tables.Count || 0) > 0);
    const paragraphs = physicalRows || [];
    const numberingSession = { memberships: new Map(), unavailable: false };
    // Optional native identity, independent of main:<ordinal>. Never request
    // WordOpenXML for each Range; older hosts retain exact binding only.
    let canReadParaId = typeof captureNumbering === "function";
    for (let index = 0; index < count; index += 1) {
      const proved = partialRows?.[index];
      if (proved) {
        // Preserve the original optional native-ID getter contract.
        if (canReadParaId) paragraphs.push(proved);
        else { const { native_para_id, ...row } = proved; paragraphs.push(row); }
        continue;
      }
      let paragraph;
      try {
        paragraph = paragraphsCollection.Item(index + 1);
      } catch (error) {
        log("ERROR", "host_snapshot.paragraph.read_failed", "WPS 段落读取失败", {
          ...contextDetails(requestContext), host_paragraph_index: index,
          error_code: "WPS_HOST_PARAGRAPH_READ_FAILED",
          error_type: error && error.name ? error.name : "Error"
        });
        throw new Error("WPS_HOST_PARAGRAPH_READ_FAILED");
      }
      const range = paragraph && paragraph.Range;
      if (!range) {
        log("ERROR", "host_snapshot.paragraph.range_missing", "WPS 段落 Range 不可用", {
          ...contextDetails(requestContext), host_paragraph_index: index,
          error_code: "WPS_HOST_PARAGRAPH_RANGE_UNAVAILABLE"
        });
        throw new Error("WPS_HOST_PARAGRAPH_RANGE_UNAVAILABLE");
      }
      let isInTable = false;
      try {
        const tables = range.Tables;
        const tableCount = tables ? tables.Count : undefined;
        if (typeof tableCount !== "undefined") {
          isInTable = Number(tableCount || 0) > 0;
        } else if (documentHasTables) {
          log("ERROR", "host_snapshot.table_membership.unsupported", "WPS 段落表格归属不可用", {
            ...contextDetails(requestContext), host_paragraph_index: index,
            error_code: "WPS_HOST_TABLE_MEMBERSHIP_UNSUPPORTED"
          });
          throw new Error("WPS_HOST_TABLE_MEMBERSHIP_UNSUPPORTED");
        }
      } catch (error) {
        if (stableErrorCode(error, "") === "WPS_HOST_TABLE_MEMBERSHIP_UNSUPPORTED") throw error;
        log("ERROR", "host_snapshot.table_membership.read_failed", "WPS 段落表格归属读取失败", {
          ...contextDetails(requestContext), host_paragraph_index: index,
          error_code: "WPS_HOST_TABLE_MEMBERSHIP_READ_FAILED",
          error_type: error && error.name ? error.name : "Error"
        });
        throw new Error("WPS_HOST_TABLE_MEMBERSHIP_READ_FAILED");
      }
      let rawText, hostText;
      try {
        hostText = range.Text;
        rawText = stripWpsTerminator(hostText);
      } catch (error) {
        log("ERROR", "host_snapshot.paragraph.text_failed", "WPS 段落文字读取失败", {
          ...contextDetails(requestContext), host_paragraph_index: index,
          error_code: "WPS_HOST_PARAGRAPH_TEXT_READ_FAILED",
          error_type: error && error.name ? error.name : "Error"
        });
        throw new Error("WPS_HOST_PARAGRAPH_TEXT_READ_FAILED");
      }
      const start = Number(range.Start), end = Number(range.End);
      let isTableRowEnd = false;
      if (isInTable && hostText === "\r\u0007" && end - start === 1 && typeof document.Range === "function") {
        try {
          const collapsed = document.Range(start, start);
          const flag = collapsed && collapsed.IsEndOfRowMark;
          isTableRowEnd = flag === true || flag === -1 || flag === 1;
        } catch (_error) {
          // On unsupported hosts exact native binding must reject the extra range.
        }
      }
      const pictureOffsets = [];
      if (!isInTable && rawText.includes("/")) {
        try {
          const shapes = range.InlineShapes;
          for (let i = 1; shapes && i <= Number(shapes.Count || 0); i += 1) {
            const shape = shapes.Item(i);
            const span = shape && shape.Range;
            if (span && Number(shape.Type) === 3 && start <= span.Start && span.End <= end &&
                span.End - span.Start === 1 && span.Text === "/") pictureOffsets.push(span.Start - start);
          }
        } catch (_error) {
          // Missing shape evidence must not bypass exact text matching.
          pictureOffsets.length = 0;
        }
      }
      // The writer verifies all original list memberships, including table
      // ranges. Discover unsupported getters before granting conversion.
      const observedNumbering = captureNumbering?.(range, numberingSession);
      const witness = !isInTable && observedNumbering;
      let paragraphId;
      if (canReadParaId && !isInTable) {
        try {
          const value = paragraph.ParaID;
          if (Number.isInteger(value) && value > 0 && value <= 0x7fffffff) paragraphId = value;
          if (value === undefined) canReadParaId = false;
        } catch (_error) {
          canReadParaId = false;
        }
      }
      paragraphs.push({
        ...(paragraphId ? { native_para_id: paragraphId } : {}),
        ...(witness ? { numbering_witness: witness } : {}),
        host_paragraph_id: `main:${String(index).padStart(6, "0")}`,
        host_paragraph_index: index,
        story_id: "main",
        story_type: "main",
        story_paragraph_index: index,
        section_index: null,
        is_in_table: isInTable,
        range_start: start, range_end: end,
        raw_text: rawText,
        ...(isTableRowEnd ? { is_table_row_end: true } : {}),
        ...(pictureOffsets.length ? { inline_picture_offsets: pictureOffsets.sort((a, b) => a - b) } : {})
      });
    }
    if (numberingSession.unavailable) {
      let preserved = 0;
      for (const row of paragraphs) {
        if (!row.numbering_witness) continue;
        row.numbering_witness = { ...row.numbering_witness, protected: true };
        preserved++;
      }
      if (preserved) log("WARNING", "format.native.numbering.capture_unavailable",
        "部分原生编号信息无法读取，本次保留编号，继续可安全执行的排版", {
          ...contextDetails(requestContext), paragraph_count: preserved, stage: "host_snapshot"
        });
    }
    let documentIdentity;
    try {
      documentIdentity = await currentDocumentPathHash(requireDocx, requestContext?.command);
    } catch (error) {
      const errorCode = stableErrorCode(error, "WPS_HOST_IDENTITY_FAILED");
      log("ERROR", "host_snapshot.identity.failed", "WPS 文档 identity 生成失败", {
        ...contextDetails(requestContext), error_code: errorCode,
        error_type: error && error.name ? error.name : "Error"
      });
      throw new Error(errorCode);
    }
    let revision;
    try {
      revision = await sha256(paragraphs.map((item) => item.raw_text).join("\u241e"));
    } catch (error) {
      const errorCode = stableErrorCode(error, "WPS_HOST_REVISION_FAILED");
      log("ERROR", "host_snapshot.revision.failed", "WPS 文档 revision 生成失败", {
        ...contextDetails(requestContext), error_code: errorCode,
        error_type: error && error.name ? error.name : "Error"
      });
      throw new Error(errorCode);
    }
    return {
      schema_version: "host-snapshot-v1",
      integration_contract_version: "integration-contract-v1",
      snapshot_id: `wps-${randomId()}`,
      document_identity: documentIdentity,
      document_revision: revision,
      host: { kind: "wps", platform: "windows" },
      host_type: "wps",
      text_contract_version: "host-text-v1",
      offset_encoding: "utf16_code_unit",
      paragraphs
    };
  }

  function paperNoteReferenceSpans(range, rawText, collectionName) {
    let collection;
    try {
      collection = range && range[collectionName];
    } catch (_) {
      return { referenceCount: 0, spans: [], invalidCount: 0 };
    }
    if (!collection) return { referenceCount: 0, spans: [], invalidCount: 0 };
    let count;
    try {
      count = Number(collection.Count || 0);
    } catch (_) {
      return { referenceCount: 0, spans: [], invalidCount: 1 };
    }
    if (!Number.isInteger(count) || count < 0) {
      return { referenceCount: 0, spans: [], invalidCount: 1 };
    }
    if (count === 0) return { referenceCount: 0, spans: [], invalidCount: 0 };
    if (typeof collection.Item !== "function") {
      return { referenceCount: count, spans: [], invalidCount: count };
    }
    const paragraphStart = Number(range.Start);
    if (!Number.isInteger(paragraphStart)) {
      return { referenceCount: count, spans: [], invalidCount: count };
    }
    const spans = [];
    let invalidCount = 0;
    for (let index = 1; index <= count; index += 1) {
      try {
        const note = collection.Item(index);
        const reference = note && note.Reference;
        const absoluteStart = Number(reference && reference.Start);
        const absoluteEnd = Number(reference && reference.End);
        const start = absoluteStart - paragraphStart;
        const end = absoluteEnd - paragraphStart;
        const referenceText = reference && typeof reference.Text === "string"
          ? reference.Text : null;
        if (!Number.isInteger(absoluteStart) || !Number.isInteger(absoluteEnd)
            || !Number.isInteger(start) || !Number.isInteger(end)
            || start < 0 || end <= start || end > rawText.length
            || referenceText === null || rawText.slice(start, end) !== referenceText) {
          invalidCount += 1;
          continue;
        }
        spans.push({ start, end });
      } catch (_) {
        invalidCount += 1;
      }
    }
    return { referenceCount: count, spans, invalidCount };
  }

  function paperBindingTextForRange(range, rawText) {
    const footnotes = paperNoteReferenceSpans(range, rawText, "Footnotes");
    const endnotes = paperNoteReferenceSpans(range, rawText, "Endnotes");
    const spans = footnotes.spans.concat(endnotes.spans).sort((left, right) => (
      left.start - right.start || left.end - right.end
    ));
    let overlaps = false;
    for (let index = 1; index < spans.length; index += 1) {
      if (spans[index].start < spans[index - 1].end) {
        overlaps = true;
        break;
      }
    }
    const invalidCount = footnotes.invalidCount + endnotes.invalidCount + (overlaps ? spans.length : 0);
    let normalizedText = rawText;
    if (!overlaps) {
      for (let index = spans.length - 1; index >= 0; index -= 1) {
        normalizedText = normalizedText.slice(0, spans[index].start)
          + normalizedText.slice(spans[index].end);
      }
    }
    return {
      normalizedText,
      footnoteReferenceCount: footnotes.referenceCount,
      endnoteReferenceCount: endnotes.referenceCount,
      referenceSpanCount: overlaps ? 0 : spans.length,
      invalidCount,
    };
  }

  async function buildPaperBindingSnapshot(hostSnapshot, requestContext) {
    const document = activeDocument();
    const paragraphsCollection = document && document.Paragraphs;
    if (!paragraphsCollection || typeof paragraphsCollection.Item !== "function") {
      throw new Error("WPS_HOST_PARAGRAPHS_UNSUPPORTED");
    }
    const paragraphs = [];
    const noteParagraphIndexes = [];
    let footnoteReferenceCount = 0;
    let endnoteReferenceCount = 0;
    for (const hostParagraph of hostSnapshot.paragraphs || []) {
      const hostParagraphIndex = hostParagraph.host_paragraph_index;
      let range;
      try {
        const paragraph = paragraphsCollection.Item(hostParagraphIndex + 1);
        range = paragraph && paragraph.Range;
      } catch (_) {
        range = null;
      }
      if (!range) throw new Error("WPS_HOST_PARAGRAPH_RANGE_UNAVAILABLE");
      let currentRawText;
      try {
        currentRawText = stripWpsTerminator(range.Text);
      } catch (_) {
        throw new Error("WPS_HOST_PARAGRAPH_TEXT_READ_FAILED");
      }
      if (currentRawText !== hostParagraph.raw_text) {
        throw new Error("PAPER_BIND_HOST_PARAGRAPH_CHANGED");
      }
      const comparison = paperBindingTextForRange(range, currentRawText);
      const paragraphReferenceCount = comparison.footnoteReferenceCount
        + comparison.endnoteReferenceCount;
      footnoteReferenceCount += comparison.footnoteReferenceCount;
      endnoteReferenceCount += comparison.endnoteReferenceCount;
      if (paragraphReferenceCount > 0) noteParagraphIndexes.push(hostParagraphIndex);
      if (comparison.invalidCount > 0) {
        log("WARNING", "paper.binding.note_reference.unresolved", "论文注释引用范围无法安全归一化", {
          ...contextDetails(requestContext),
          host_paragraph_index: hostParagraphIndex,
          raw_utf16_length: currentRawText.length,
          normalized_utf16_length: comparison.normalizedText.length,
          footnote_reference_count: comparison.footnoteReferenceCount,
          endnote_reference_count: comparison.endnoteReferenceCount,
          reference_span_count: comparison.referenceSpanCount,
          warning_code: "PAPER_BIND_NOTE_REFERENCE_RANGE_INVALID",
        });
      }
      paragraphs.push(Object.assign({}, hostParagraph, {
        raw_text: comparison.normalizedText,
      }));
    }
    const documentRevision = await sha256(paragraphs.map((item) => item.raw_text).join("\u241e"));
    const diagnostics = {
      noteParagraphIndexes,
      note_reference_paragraph_count: noteParagraphIndexes.length,
      footnote_reference_count: footnoteReferenceCount,
      endnote_reference_count: endnoteReferenceCount,
    };
    log("INFO", "paper.binding.note_reference.completed", "论文注释引用绑定文本已完成结构化归一化", {
      ...contextDetails(requestContext),
      note_reference_paragraph_count: diagnostics.note_reference_paragraph_count,
      footnote_reference_count: diagnostics.footnote_reference_count,
      endnote_reference_count: diagnostics.endnote_reference_count,
    });
    return {
      snapshot: Object.assign({}, hostSnapshot, {
        snapshot_id: `wps-paper-binding-${randomId()}`,
        document_revision: documentRevision,
        paragraphs,
      }),
      diagnostics,
    };
  }

  function completePaperNoteBindingDiagnostics(diagnostics, paperBinding) {
    const noteParagraphIndexes = new Set(diagnostics.noteParagraphIndexes || []);
    const boundNoteParagraphIndexes = new Set();
    const bindings = paperBinding && Array.isArray(paperBinding.physical_paragraphs)
      ? paperBinding.physical_paragraphs : [];
    for (const binding of bindings) {
      const status = binding && String(binding.status || "");
      const hostParagraphIndex = binding && binding.host_paragraph_index;
      if ((status === "matched_unique" || status === "matched_review")
          && Number.isInteger(hostParagraphIndex) && noteParagraphIndexes.has(hostParagraphIndex)) {
        boundNoteParagraphIndexes.add(hostParagraphIndex);
      }
    }
    const boundCount = boundNoteParagraphIndexes.size;
    return {
      note_reference_paragraph_count: noteParagraphIndexes.size,
      note_reference_bound_count: boundCount,
      note_reference_unresolved_count: noteParagraphIndexes.size - boundCount,
      footnote_reference_count: diagnostics.footnote_reference_count,
      endnote_reference_count: diagnostics.endnote_reference_count,
    };
  }

  function parsePageSpec(value) {
    const text = String(value || "").trim();
    if (!text || !/^\d+(?:-\d+)?(?:,\d+(?:-\d+)?)*$/.test(text)) {
      throw new Error("WPS_FORMAT_PAGE_SPEC_INVALID");
    }
    const pages = new Set();
    text.split(",").forEach((part) => {
      const bounds = part.split("-").map(Number);
      const start = bounds[0];
      const end = bounds.length === 2 ? bounds[1] : start;
      if (!Number.isInteger(start) || !Number.isInteger(end) || start < 1 || end < start) {
        throw new Error("WPS_FORMAT_PAGE_SPEC_INVALID");
      }
      for (let page = start; page <= end; page += 1) pages.add(page);
    });
    return Array.from(pages).sort((left, right) => left - right);
  }

  async function resolvePreFormatPageScope(formatScope, requestContext, captureNumbering) {
    if (!formatScope) return null;
    if (formatScope.mode !== "pre_format_pages") throw new Error("WPS_FORMAT_SCOPE_INVALID");
    const document = activeDocument();
    const enumeration = app && app.Enum;
    if (!enumeration || typeof document.GoTo !== "function" || typeof document.ComputeStatistics !== "function"
        || !document.Paragraphs || typeof document.Paragraphs.Item !== "function") {
      throw new Error("WPS_FORMAT_PAGE_API_UNAVAILABLE");
    }
    const goToPage = Number(enumeration.wdGoToPage);
    const goToAbsolute = Number(enumeration.wdGoToAbsolute);
    const statisticPages = Number(enumeration.wdStatisticPages);
    if (![goToPage, goToAbsolute, statisticPages].every(Number.isFinite)) {
      throw new Error("WPS_FORMAT_PAGE_API_UNAVAILABLE");
    }
    const pages = parsePageSpec(formatScope.page_spec);
    const pageCount = Number(document.ComputeStatistics(statisticPages, false));
    if (!Number.isInteger(pageCount) || pageCount < 1) throw new Error("WPS_FORMAT_PAGE_API_UNAVAILABLE");
    if (pages.some((page) => page > pageCount)) throw new Error("WPS_FORMAT_PAGE_OUT_OF_RANGE");
    const paragraphCount = Number(document.Paragraphs.Count || 0);
    let documentEnd = 0;
    // Interior pages end at the next GoTo boundary. Only the last page needs
    // this pre-GoTo native scan; keep the independent host snapshot below.
    if (pages.includes(pageCount)) {
      for (let index = 0; index < paragraphCount; index += 1) {
        documentEnd = Math.max(documentEnd, Number(document.Paragraphs.Item(index + 1).Range.End || 0));
      }
    }
    const intervals = pages.map((page) => {
      const start = Number(document.GoTo(goToPage, goToAbsolute, page).Start);
      const end = page < pageCount
        ? Number(document.GoTo(goToPage, goToAbsolute, page + 1).Start)
        : documentEnd;
      if (!Number.isInteger(start) || !Number.isInteger(end) || end <= start) {
        throw new Error("WPS_FORMAT_PAGE_API_UNAVAILABLE");
      }
      return [start, end];
    });
    const selectedHostParagraphIndexes = [];
    for (let index = 0; index < paragraphCount; index += 1) {
      const range = document.Paragraphs.Item(index + 1).Range;
      const start = Number(range.Start);
      const end = Number(range.End);
      if (!Number.isInteger(start) || !Number.isInteger(end)) {
        throw new Error("WPS_FORMAT_PAGE_API_UNAVAILABLE");
      }
      if (intervals.some(([pageStart, pageEnd]) => end > pageStart && start < pageEnd)) {
        selectedHostParagraphIndexes.push(index);
      }
    }
    if (!selectedHostParagraphIndexes.length) throw new Error("WPS_FORMAT_PAGE_OUT_OF_RANGE");
    const hostSnapshot = await buildHostSnapshot(requestContext, false, captureNumbering);
    log("INFO", "format.scope.resolved", "排版前页码内容范围已固定", {
      ...contextDetails(requestContext), scope_mode: "pre_format_pages",
      selected_count: selectedHostParagraphIndexes.length, page_count: pages.length
    });
    return {
      host_snapshot: hostSnapshot,
      selected_host_paragraph_indexes: selectedHostParagraphIndexes
    };
  }

  function collectionCount(collection) {
    return collection && typeof collection.Count !== "undefined"
      ? Number(collection.Count || 0)
      : 0;
  }

  async function legacyConversionSnapshot(requestContext) {
    const document = activeDocument();
    const snapshot = await buildHostSnapshot(requestContext, false);
    return {
      revision: snapshot.document_revision,
      paragraph_count: snapshot.paragraphs.length,
      table_count: collectionCount(document.Tables),
      inline_shape_count: collectionCount(document.InlineShapes),
      shape_count: collectionCount(document.Shapes),
      section_count: collectionCount(document.Sections)
    };
  }

  function verifyLegacyConversion(before, after, requestContext) {
    const keys = [
      "revision", "paragraph_count", "table_count", "inline_shape_count",
      "shape_count", "section_count"
    ];
    const mismatches = keys.filter((key) => before[key] !== after[key]);
    if (mismatches.length) {
      log("ERROR", "document.upgrade.verify.failed", "旧格式转换后的文档内容不守恒", {
        ...contextDetails(requestContext), mismatch_count: mismatches.length,
        error_code: "WPS_LEGACY_CONVERSION_CONTENT_MISMATCH"
      });
      throw new Error("WPS_LEGACY_CONVERSION_CONTENT_MISMATCH");
    }
    log("INFO", "document.upgrade.verify.completed", "旧格式转换后的文档内容校验通过", {
      ...contextDetails(requestContext), paragraph_count: after.paragraph_count,
      table_count: after.table_count, inline_shape_count: after.inline_shape_count,
      shape_count: after.shape_count, section_count: after.section_count
    });
  }

  async function previewRange(document, item) {
    const actionMatchesStatus = (
      item.binding_status === "confirmed" && item.recommended_action === "verify_host_range"
    ) || (
      item.binding_status === "review" && item.recommended_action === "preview_only"
    );
    if (!item.preview_eligible || !actionMatchesStatus) throw new Error("PREVIEW_BINDING_UNCONFIRMED");
    if (!Number.isInteger(item.host_paragraph_index)) throw new Error("PREVIEW_HOST_PARAGRAPH_UNRESOLVED");
    if (!Number.isInteger(item.host_raw_start_utf16) || !Number.isInteger(item.host_raw_end_utf16) || item.host_raw_end_utf16 <= item.host_raw_start_utf16) throw new Error("PREVIEW_RANGE_INVALID");
    let paragraph;
    try {
      paragraph = document.Paragraphs && document.Paragraphs.Item ? document.Paragraphs.Item(item.host_paragraph_index + 1) : null;
    } catch (_) {
      throw new Error("PREVIEW_PARAGRAPH_LOOKUP_FAILED");
    }
    const paragraphRange = paragraph && paragraph.Range;
    if (!paragraphRange) throw new Error("PREVIEW_PARAGRAPH_NOT_FOUND");
    let raw;
    try {
      raw = stripWpsTerminator(paragraphRange.Text);
    } catch (_) {
      throw new Error("PREVIEW_PARAGRAPH_TEXT_READ_FAILED");
    }
    if (!item.host_paragraph_raw_sha256 || await sha256(raw) !== item.host_paragraph_raw_sha256) throw new Error("PREVIEW_PARAGRAPH_CHANGED");
    if (item.host_raw_end_utf16 > raw.length) throw new Error("PREVIEW_RANGE_INVALID");
    const fragment = raw.slice(item.host_raw_start_utf16, item.host_raw_end_utf16);
    if (!item.raw_fragment_sha256 || await sha256(fragment) !== item.raw_fragment_sha256) throw new Error("PREVIEW_RANGE_HASH_MISMATCH");
    const characters = paragraphRange.Characters;
    if (!characters || typeof characters.Item !== "function") throw new Error("PREVIEW_CHARACTERS_UNSUPPORTED");
    let firstOrdinal = characterOrdinalAtUtf16Offset(raw, item.host_raw_start_utf16);
    let endOrdinal = characterOrdinalAtUtf16Offset(raw, item.host_raw_end_utf16);
    const mapped = mapWpsCharacterBoundaries(
      characters,
      item.host_raw_start_utf16,
      item.host_raw_end_utf16
    );
    const first = mapped.first;
    const last = mapped.last;
    if (Number.isInteger(mapped.firstOrdinal)) firstOrdinal = mapped.firstOrdinal;
    if (Number.isInteger(mapped.endOrdinal)) endOrdinal = mapped.endOrdinal;
    const firstBoundaryPresent = Boolean(first);
    const lastBoundaryPresent = Boolean(last);
    const setRangeAvailable = Boolean(first && typeof first.SetRange === "function");
    if (!firstBoundaryPresent || !lastBoundaryPresent || !setRangeAvailable) {
      let charactersCount = null;
      try {
        const count = Number(characters.Count);
        if (Number.isFinite(count)) charactersCount = count;
      } catch (_) {
        charactersCount = null;
      }
      const error = new Error("PREVIEW_RANGE_BOUNDARY_INVALID");
      error.previewBoundaryDetails = {
        host_paragraph_index: item.host_paragraph_index,
        start_utf16: item.host_raw_start_utf16,
        end_utf16: item.host_raw_end_utf16,
        raw_length: raw.length,
        characters_count: charactersCount,
        first_ordinal: firstOrdinal,
        end_ordinal: endOrdinal,
        first_boundary_present: firstBoundaryPresent,
        last_boundary_present: lastBoundaryPresent,
        set_range_available: setRangeAvailable
      };
      throw error;
    }
    try {
      first.SetRange(Number(first.Start), Number(last.End));
    } catch (_) {
      throw new Error("PREVIEW_RANGE_SET_FAILED");
    }
    let readback;
    try {
      readback = stripWpsTerminator(first.Text);
    } catch (_) {
      throw new Error("PREVIEW_RANGE_READBACK_FAILED");
    }
    if (await sha256(readback) !== item.raw_fragment_sha256) throw new Error("PREVIEW_RANGE_READBACK_MISMATCH");
    return first;
  }

  function previewRangeFailureEvent(errorCode) {
    return {
      PREVIEW_BINDING_UNCONFIRMED: "preview.range.binding_unconfirmed",
      PREVIEW_HOST_PARAGRAPH_UNRESOLVED: "preview.range.paragraph_unresolved",
      PREVIEW_RANGE_INVALID: "preview.range.offset_invalid",
      PREVIEW_PARAGRAPH_LOOKUP_FAILED: "preview.range.paragraph_lookup_failed",
      PREVIEW_PARAGRAPH_NOT_FOUND: "preview.range.paragraph_missing",
      PREVIEW_PARAGRAPH_TEXT_READ_FAILED: "preview.range.paragraph_text_failed",
      PREVIEW_PARAGRAPH_CHANGED: "preview.range.paragraph_changed",
      PREVIEW_RANGE_HASH_MISMATCH: "preview.range.fragment_mismatch",
      PREVIEW_CHARACTERS_UNSUPPORTED: "preview.range.characters_unsupported",
      HOST_RANGE_UTF16_BOUNDARY_INVALID: "preview.range.utf16_boundary_invalid",
      PREVIEW_RANGE_CHARACTER_LOOKUP_FAILED: "preview.range.character_lookup_failed",
      PREVIEW_RANGE_BOUNDARY_INVALID: "preview.range.boundary_invalid",
      PREVIEW_RANGE_SET_FAILED: "preview.range.set_failed",
      PREVIEW_RANGE_READBACK_FAILED: "preview.range.readback_failed",
      PREVIEW_RANGE_READBACK_MISMATCH: "preview.range.readback_mismatch"
    }[errorCode] || "preview.range.validation_failed";
  }

  function rememberPreview(document, domain, key, raw, session) {
    // A clear can be undone, including after another preview replaced it.
    // Keep only exact tool identities, never comment text or Range proxies.
    const live = previewSessions[domain];
    const owners = live.get(document)?.owners || new Map();
    const suffix = typeof session?.session_id === "string" ? session.session_id.slice(-8) : "";
    const pattern = domain === "paper"
      ? /^(WPS一键排版工具|DocxTool)论文(?:复核)?·([a-z0-9]{8})$/i
      : /^(WPS一键排版工具|DocxTool)(?:复核)?·([a-z0-9]{8})$/i;
    const identities = previewAuthorIdentities(session);
    if (!identities.length || identities.some(({ author, initial }) => {
      const match = pattern.exec(author);
      if (!match) return true;
      return match[1] === "DocxTool" ? initial !== "DCT" : initial !== "WPS" || suffix !== match[2];
    })) throw new Error("WPS_PREVIEW_SESSION_JSON_INVALID");
    for (const { author, initial } of identities) owners.set(author, initial);
    const record = { key, raw, owners, pathBacked: /[\\/]/.test(previewDocumentKey(document)) };
    live.set(document, record);
    return record;
  }

  function previewCommentCount(comments, requestContext) {
    try {
      const count = comments.Count;
      if (Number.isSafeInteger(count) && count >= 0) return count;
      throw new Error("WPS_PREVIEW_COMMENT_COUNT_INVALID");
    } catch (error) {
      log("ERROR", "preview.comments.count.failed", "无法核实 WPS 批注数量", {
        ...contextDetails(requestContext), collection_read_failure_count: 1, complete: false,
        error_code: "WPS_PREVIEW_COMMENT_READ_FAILED", error_type: error?.name || "Error"
      });
      return null;
    }
  }

  function deletePreviewComment(comment, comments, requestContext) {
    const before = previewCommentCount(comments, requestContext);
    if (!before) throw new Error("WPS_PREVIEW_COMMENT_READ_FAILED");
    try {
      comment.Delete();
    } catch (error) {
      const changed = previewCommentCount(comments, requestContext) !== before;
      throw new Error(changed ? "WPS_PREVIEW_COMMENT_DELETE_UNCONFIRMED" : "WPS_PREVIEW_COMMENT_DELETE_FAILED",
        { cause: error });
    }
    const after = previewCommentCount(comments, requestContext);
    if (after === before) throw new Error("WPS_PREVIEW_COMMENT_DELETE_FAILED");
    if (after !== before - 1) throw new Error("WPS_PREVIEW_COMMENT_DELETE_UNCONFIRMED");
  }

  async function clearPreviewComments(options) {
    const silent = Boolean(options && options.silent);
    const requestContext = options && options.requestContext;
    const domain = options && options.domain === "paper" ? "paper" : "official";
    const path = domain === "paper" ? savedDocxPath() : previewDocumentKey();
    const document = activeDocument();
    const assertDocument = options?.assertDocument || bindPreviewDocument(path, requestContext);
    const currentHash = await sha256(normalizePath(path));
    assertDocument("clear_preview");
    const currentKey = previewStorageKey(currentHash, domain);
    const liveSession = previewSessions[domain].get(document);
    const key = liveSession?.key || currentKey;
    let stored;
    try {
      stored = storage().getItem(key);
    } catch (error) {
      log("ERROR", "preview.session.read_failed", "预览批注会话读取失败", {
        ...contextDetails(requestContext), error_code: "WPS_PREVIEW_SESSION_READ_FAILED",
        error_type: error && error.name ? error.name : "Error"
      });
      throw new Error("WPS_PREVIEW_SESSION_READ_FAILED");
    }
    // A new untitled document can have the same name as an unrelated old draft.
    if (!liveSession && (!stored || !/[\\/]/.test(path))) return 0;
    if (key !== currentKey) {
      log("INFO", "preview.session.document_rebound", "文档路径变更后沿用同一文档的预览会话", {
        ...contextDetails(requestContext), stage: "clear_preview"
      });
    }
    let session = liveSession;
    if (!session) {
      try {
        session = rememberPreview(document, domain, key, stored, JSON.parse(stored));
      } catch (error) {
        log("WARNING", "preview.session.parse_failed", "无法核实预览会话，未删除任何批注", {
          ...contextDetails(requestContext), error_code: "WPS_PREVIEW_SESSION_JSON_INVALID",
          error_type: error?.name || "Error"
        });
        throw new Error("WPS_PREVIEW_SESSION_JSON_INVALID");
      }
    }
    const comments = document.Comments;
    if (!comments || typeof comments.Item !== "function") {
      log("ERROR", "preview.comments.collection_unsupported", "WPS Comments 集合不可用", {
        ...contextDetails(requestContext), error_code: "WPS_PREVIEW_COMMENTS_UNSUPPORTED"
      });
      throw new Error("WPS_PREVIEW_COMMENTS_UNSUPPORTED");
    }
    // Preflight all reads before the first mutation. Delete in reverse document order.
    const count = previewCommentCount(comments, requestContext);
    if (count === null) throw new Error("WPS_PREVIEW_COMMENT_READ_FAILED");
    const targets = [];
    for (let index = count; index >= 1; index -= 1) {
      try {
        const comment = comments.Item(index);
        const author = comment.Author;
        if (typeof author !== "string") throw new Error("WPS_PREVIEW_COMMENT_READ_FAILED");
        if (!session.owners.has(author)) continue;
        const initial = comment.Initial;
        if (typeof initial !== "string") throw new Error("WPS_PREVIEW_COMMENT_READ_FAILED");
        if (session.owners.get(author) !== initial) continue;
        if (typeof comment.Delete !== "function") throw new Error("WPS_PREVIEW_COMMENT_DELETE_UNSUPPORTED");
        targets.push({ comment, index });
      } catch (error) {
        const unsupported = error?.message === "WPS_PREVIEW_COMMENT_DELETE_UNSUPPORTED";
        const code = unsupported ? error.message : "WPS_PREVIEW_COMMENT_READ_FAILED";
        log("ERROR", unsupported ? "preview.comment.delete_unsupported" : "preview.comment.read_failed",
          "批注读取或删除能力不足，尚未开始清除", {
            ...contextDetails(requestContext), block_index: index, collection_read_failure_count: unsupported ? 0 : 1,
            complete: false, error_code: code, error_type: error?.name || "Error"
          });
        throw new Error(code);
      }
    }
    let deleted = 0;
    for (const { comment, index } of targets) {
      assertDocument("preview_comment_delete");
      try {
        deletePreviewComment(comment, comments, requestContext);
        deleted += 1;
      } catch (error) {
        const code = stableErrorCode(error, "WPS_PREVIEW_COMMENT_DELETE_FAILED");
        log("ERROR", "preview.comment.delete_failed", "未能完整清除预览批注，保留本次会话", {
          ...contextDetails(requestContext), block_index: index, complete: false, deleted_count: deleted,
          state: code.endsWith("_UNCONFIRMED") ? "unknown" : deleted ? "partial" : "failed",
          error_code: code, error_type: error?.cause?.name || error?.name || "Error"
        });
        throw new Error(code);
      }
    }
    // Undo may restore a cleared preview. Retain its exact identities for
    // this document only. A Save As must keep the original file's entry too.
    if (stored === session.raw && (key === currentKey || !session.pathBacked)) {
      try {
        storage().setItem(key, "");
      } catch (error) {
        log("WARNING", "preview.session.clear_failed", "预览已清除，旧会话回收失败", {
          ...contextDetails(requestContext), error_code: "WPS_PREVIEW_SESSION_CLEAR_FAILED",
          error_type: error?.name || "Error"
        });
      }
    }
    if (!silent || deleted) log("INFO", "preview.comments.cleared", "预览批注已清除", {
      ...contextDetails(requestContext), deleted_count: deleted
    });
    return deleted;
  }

  async function validatePreviewRanges(result, requestContext) {
    const startedAt = Date.now();
    const validated = [];
    let skipped = 0;
    log("INFO", "preview.range_selection.start", "开始筛选可预览范围", {
      ...contextDetails(requestContext)
    });
    for (const item of result.items || []) {
      if (!item.preview_eligible) {
        skipped += 1;
        continue;
      }
      validated.push(item);
    }
    log("INFO", "preview.range_selection.completed", "可预览范围筛选完成", {
      ...contextDetails(requestContext), validated_count: validated.length,
      skipped_count: skipped, failed_count: 0,
      confirmed_count: validated.filter((item) => item.binding_status === "confirmed").length,
      review_count: validated.filter((item) => item.binding_status === "review").length,
      duration_ms: Date.now() - startedAt
    });
    return validated;
  }

  async function applyPreviewComments(items, documentIdentity, requestContext, options) {
    const startedAt = Date.now();
    const domain = options && options.domain === "paper" ? "paper" : "official";
    const eventPrefix = domain === "paper" ? "paper.preview.comments" : "preview.comments";
    log("INFO", `${eventPrefix}.start`, domain === "paper" ? "开始写入论文预览批注" : "开始写入预览批注", contextDetails(requestContext));
    const assertDocument = options.assertDocument;
    assertDocument("preview_comments_before_clear");
    const document = activeDocument();
    await clearPreviewComments({ silent: true, requestContext, domain, assertDocument });
    assertDocument("preview_comments_after_clear");
    const comments = document.Comments;
    if (!comments || typeof comments.Add !== "function") {
      log("ERROR", "preview.comments.add_unsupported", "WPS Comments.Add 不可用", {
        ...contextDetails(requestContext), error_code: "WPS_PREVIEW_COMMENT_ADD_UNSUPPORTED"
      });
      throw new Error("WPS_PREVIEW_COMMENT_ADD_UNSUPPORTED");
    }
    const sessionId = randomId();
    const authors = domain === "paper"
      ? {
        confirmed: { author: `WPS一键排版工具论文·${sessionId.slice(-8)}`, initial: "WPS" },
        review: { author: `WPS一键排版工具论文复核·${sessionId.slice(-8)}`, initial: "WPS" }
      }
      : {
        confirmed: { author: `WPS一键排版工具·${sessionId.slice(-8)}`, initial: "WPS" },
        review: { author: `WPS一键排版工具复核·${sessionId.slice(-8)}`, initial: "WPS" }
      };
    const key = previewStorageKey(documentIdentity, domain);
    const session = { schema_version: 2, session_id: sessionId, authors };
    const raw = JSON.stringify(session);
    const created = [];
    let applied = 0;
    let confirmedApplied = 0;
    let reviewApplied = 0;
    try {
      for (const item of items) {
        assertDocument("preview_range");
        let range;
        try {
          range = await previewRange(document, item);
        } catch (error) {
          const errorCode = stableErrorCode(error, "WPS_PREVIEW_RANGE_VALIDATION_FAILED");
          const boundaryDetails = error && error.previewBoundaryDetails && typeof error.previewBoundaryDetails === "object"
            ? error.previewBoundaryDetails
            : {};
          log("ERROR", previewRangeFailureEvent(errorCode), "预览范围校验失败", Object.assign(contextDetails(requestContext), {
            ...boundaryDetails,
            block_index: item.block_index, error_code: errorCode,
            error_type: error && error.name ? error.name : "Error"
          }));
          log("ERROR", "preview.range.revalidate.failed", "预览范围最终校验失败", Object.assign(contextDetails(requestContext), {
            block_index: item.block_index,
            error_code: errorCode,
            error_type: error && error.name ? error.name : "Error"
          }));
          throw new Error(errorCode);
        }
        log("DEBUG", "preview.range.revalidate.completed", "预览范围最终校验完成", {
          ...contextDetails(requestContext), block_index: item.block_index,
          host_paragraph_index: item.host_paragraph_index,
          start_utf16: item.host_raw_start_utf16, end_utf16: item.host_raw_end_utf16
        });
        const role = displayRole(item);
        const confidence = Math.round(Number(item.confidence || 0) * 100);
        const requiresReview = item.binding_status === "review"
          || item.review_level === "review"
          || item.review_level === "critical_review";
        const identity = requiresReview ? authors.review : authors.confirmed;
        const review = requiresReview ? "；建议人工复核" : "";
        assertDocument("preview_comment_write");
        const before = previewCommentCount(comments, requestContext);
        if (before === null) throw new Error("WPS_PREVIEW_COMMENT_READ_FAILED");
        let comment;
        try {
          comment = comments.Add(
            range,
            domain === "paper"
              ? `论文格式：${role}；置信度 ${confidence}%${review}。`
              : `识别格式：${role}；置信度 ${confidence}%${review}。`
          );
        } catch (error) {
          const code = previewCommentCount(comments, requestContext) === before
            ? "WPS_PREVIEW_COMMENT_CREATE_CALL_FAILED" : "WPS_PREVIEW_COMMENT_CREATE_UNCONFIRMED";
          log("ERROR", "preview.comment.create_call.failed", "WPS Comments.Add 调用失败", {
            ...contextDetails(requestContext), block_index: item.block_index, complete: false,
            error_code: code, error_type: error?.name || "Error"
          });
          throw new Error(code);
        }
        const after = previewCommentCount(comments, requestContext);
        if (!comment || after !== before + 1) {
          // Never infer that the last comment or one with matching text is ours.
          const code = after === before ? "WPS_PREVIEW_COMMENT_CREATE_EMPTY" : "WPS_PREVIEW_COMMENT_CREATE_UNCONFIRMED";
          log("ERROR", "preview.comment.create_result.empty", "未能确认新增批注及其归属", {
            ...contextDetails(requestContext), block_index: item.block_index, complete: false,
            error_code: code
          });
          throw new Error(code);
        }
        const entry = { comment, identity, tagged: false };
        created.push(entry);
        try {
          comment.Author = identity.author;
          comment.Initial = identity.initial;
          if (comment.Author !== identity.author || comment.Initial !== identity.initial) {
            throw new Error("WPS_PREVIEW_COMMENT_METADATA_FAILED");
          }
          entry.tagged = true;
          if (created.length === 1) rememberPreview(document, domain, key, raw, session);
        } catch (error) {
          log("ERROR", "preview.comment.metadata.failed", "预览批注标识写入失败", {
            ...contextDetails(requestContext), block_index: item.block_index,
            error_code: "WPS_PREVIEW_COMMENT_METADATA_FAILED",
            error_type: error && error.name ? error.name : "Error"
          });
          throw new Error("WPS_PREVIEW_COMMENT_METADATA_FAILED");
        }
        applied += 1;
        if (requiresReview) reviewApplied += 1;
        else confirmedApplied += 1;
        log("DEBUG", "preview.comment.created", "预览批注已创建", {
          ...contextDetails(requestContext), block_index: item.block_index,
          host_paragraph_index: item.host_paragraph_index, type_id: item.type_id
        });
        if (applied % PREVIEW_BATCH_SIZE === 0) {
          log("INFO", "preview.comments.batch", "预览批注批次已写入", {
            ...contextDetails(requestContext), batch_index: applied / PREVIEW_BATCH_SIZE, applied_total: applied
          });
          await sleep(0);
        }
      }
      assertDocument("preview_session_write");
      try {
        if (created.length) {
          storage().setItem(key, raw);
          if (storage().getItem(key) !== raw) throw new Error("WPS_PREVIEW_SESSION_WRITE_FAILED");
        }
      } catch (error) {
        log("ERROR", "preview.session.write_failed", "预览批注会话写入失败", {
          ...contextDetails(requestContext), error_code: "WPS_PREVIEW_SESSION_WRITE_FAILED",
          error_type: error && error.name ? error.name : "Error"
        });
        throw new Error("WPS_PREVIEW_SESSION_WRITE_FAILED");
      }
    } catch (error) {
      const errorCode = stableErrorCode(error, "WPS_PREVIEW_COMMENTS_FAILED");
      let cleanupFailed = 0;
      log("WARNING", "preview.comments.rollback.start", "开始回滚本次已创建的预览批注", {
        ...contextDetails(requestContext), applied_count: created.length,
        primary_error_code: errorCode
      });
      for (let index = created.length - 1; index >= 0; index -= 1) {
        try {
          assertDocument("preview_comment_cleanup");
          const { comment, identity, tagged } = created[index];
          // An earlier comment can be edited while a later Range is validated.
          if (tagged && (comment.Author !== identity.author || comment.Initial !== identity.initial)) {
            throw new Error("WPS_PREVIEW_COMMENT_OWNERSHIP_CHANGED");
          }
          deletePreviewComment(comment, comments, requestContext);
        } catch (cleanupError) {
          cleanupFailed += 1;
          log("WARNING", "preview.comment_cleanup.item.failed", "预览批注清理失败", {
            ...contextDetails(requestContext), block_index: index,
            error_type: cleanupError && cleanupError.name ? cleanupError.name : "Error",
            error_code: stableErrorCode(cleanupError, "WPS_PREVIEW_COMMENT_CLEANUP_FAILED")
          });
        }
      }
      const uncertain = cleanupFailed > 0 || errorCode === "WPS_PREVIEW_COMMENT_CREATE_UNCONFIRMED";
      if (uncertain) {
        log("ERROR", "preview.comments.rollback.failed", "未能确认预览批注已完整回滚", {
          ...contextDetails(requestContext), failed_count: cleanupFailed,
          deleted_count: created.length - cleanupFailed, primary_error_code: errorCode,
          complete: false, state: "unknown", error_code: "WPS_PREVIEW_COMMENT_ROLLBACK_INCOMPLETE"
        });
      } else {
        log("WARNING", "preview.comments.rollback.completed", "本次预览批注已全部回滚", {
          ...contextDetails(requestContext), deleted_count: created.length
        });
      }
      const failure = new Error(errorCode);
      failure.previewUnknown = uncertain;
      throw failure;
    }
    log("INFO", `${eventPrefix}.completed`, domain === "paper" ? "论文预览批注写入完成" : "预览批注写入完成", {
      ...contextDetails(requestContext), applied_count: applied,
      preview_confirmed_count: confirmedApplied, preview_review_count: reviewApplied,
      duration_ms: Date.now() - startedAt
    });
    return applied;
  }

  function getOptionalToolsLabel() {
    const { paper, reader } = config.modeVisibility || {};
    if (paper === true) return reader === true ? "论文与阅读" : "论文排版";
    return reader === true ? "阅读器" : "";
  }

  function taskpaneVersion() {
    // Do not reuse a pane built with a different combination of optional tools.
    const { paper, reader } = config.modeVisibility || {};
    return TASKPANE_PAGE_VERSION + (paper === true ? "p" : "") + (reader === true ? "r" : "");
  }

  function taskpaneUrl() {
    const url = new URL("taskpane.html", globalObject.location.href);
    url.searchParams.set("v", TASKPANE_PAGE_VERSION);
    if (getOptionalToolsLabel()) url.searchParams.set("tools", "1");
    return url.href;
  }

  function ribbonDialogContext(url, requestContext) {
    url.searchParams.set("request_id", requestContext.request_id);
    url.searchParams.set("host_generation", String(hostGeneration));
    url.searchParams.set("host_context_id", hostContextId);
    if (requestContext.document_path_hash) url.searchParams.set("document_path_hash", requestContext.document_path_hash);
    return url;
  }

  function formatSettingsDialogUrl(requestContext) {
    const url = new URL("format-settings.html", globalObject.location.href);
    url.searchParams.set("v", "20");
    return ribbonDialogContext(url, requestContext).href;
  }

  function ribbonDialogSize(action) {
    // The invisible Ribbon WebView can report its own tiny screen instead of
    // the real desktop work area. Do not size a native window from that value.
    return action === "apply" ? { width: 480, height: 422 } : { width: 600, height: 640 };
  }

  function formatSettingsDialogSize() {
    return { width: 1080, height: 720 };
  }

  function ribbonDialogUrl(action, requestContext, details = {}) {
    const url = new URL("ribbon-action.html", globalObject.location.href);
    url.searchParams.set("v", RIBBON_DIALOG_PAGE_VERSION);
    url.searchParams.set("action", action);
    ribbonDialogContext(url, requestContext);
    if (details.inspection) {
      url.searchParams.set("inspection", JSON.stringify(details.inspection));
    }
    return url.href;
  }

  function showRibbonDialog(action, requestContext, details = {}) {
    if (!app || typeof app.ShowDialog !== "function") throw new Error("WPS_RIBBON_DIALOG_UNSUPPORTED");
    const size = ribbonDialogSize(action);
    log("INFO", "ribbon.dialog.show.start", "开始显示 Ribbon 中央功能窗口", {
      ...contextDetails(requestContext), action,
      dialog_width: size.width, dialog_height: size.height, modal: true
    });
    // ShowDialog returns creation success, never the user's response.
    const opened = app.ShowDialog(
      ribbonDialogUrl(action, requestContext, details),
      action === "apply" ? "一键排版" : "添加版头",
      size.width, size.height, true, false, 2, "", 10000, true, false, true
    );
    if (opened === false) throw new Error("WPS_RIBBON_DIALOG_UNSUPPORTED");
    log("INFO", "ribbon.dialog.show.completed", "Ribbon 中央功能窗口已打开，等待页面确认后提交", {
      ...contextDetails(requestContext), action, dialog_width: size.width, dialog_height: size.height
    });
  }

  async function reconcileDocumentContext(requestContext, requireDocx = true) {
    const documentIdentity = await currentDocumentPathHash(requireDocx, requestContext?.command);
    const documentName = activeDocumentName();
    const state = readState();
    if (state.document_identity && state.document_identity !== documentIdentity) {
      writeState({
        status: "READY", stage: "document_changed", message: "已切换文档，请重新识别。",
        document_identity: documentIdentity, document_name: documentName, recognition: null, recognition_rows: [],
        preview_comment_count: 0, preview_confirmed_count: 0, preview_review_count: 0,
        compatibility_warnings: [], format_result: null, error_code: ""
      });
      log("INFO", "document.context.changed", "当前 WPS 文档已切换", {
        ...contextDetails(requestContext), reason: "active_document_changed"
      });
    } else if (state.document_identity !== documentIdentity || state.document_name !== documentName) {
      writeState({ document_identity: documentIdentity, document_name: documentName });
    }
    return documentIdentity;
  }

  function readTaskpaneId(requestContext) {
    try {
      return storage().getItem(TASKPANE_KEY);
    } catch (error) {
      log("ERROR", "taskpane.storage_id.read_failed", "任务窗格 ID 读取失败", {
        ...contextDetails(requestContext), error_code: "WPS_TASKPANE_ID_READ_FAILED",
        error_type: error && error.name ? error.name : "Error"
      });
      throw new Error("WPS_TASKPANE_ID_READ_FAILED");
    }
  }

  function writeTaskpaneId(value, requestContext) {
    try {
      storage().setItem(TASKPANE_KEY, value);
    } catch (error) {
      log("ERROR", "taskpane.storage_id.write_failed", "任务窗格 ID 写入失败", {
        ...contextDetails(requestContext), error_code: "WPS_TASKPANE_ID_WRITE_FAILED",
        error_type: error && error.name ? error.name : "Error"
      });
      throw new Error("WPS_TASKPANE_ID_WRITE_FAILED");
    }
  }

  function readTaskpaneVersion(requestContext) {
    try {
      return storage().getItem(TASKPANE_VERSION_KEY);
    } catch (error) {
      log("ERROR", "taskpane.storage_version.read_failed", "任务窗格页面版本读取失败", {
        ...contextDetails(requestContext), error_code: "WPS_TASKPANE_VERSION_READ_FAILED",
        error_type: error && error.name ? error.name : "Error"
      });
      throw new Error("WPS_TASKPANE_VERSION_READ_FAILED");
    }
  }

  function writeTaskpaneVersion(value, requestContext) {
    try {
      storage().setItem(TASKPANE_VERSION_KEY, value);
    } catch (error) {
      log("ERROR", "taskpane.storage_version.write_failed", "任务窗格页面版本写入失败", {
        ...contextDetails(requestContext), error_code: "WPS_TASKPANE_VERSION_WRITE_FAILED",
        error_type: error && error.name ? error.name : "Error"
      });
      throw new Error("WPS_TASKPANE_VERSION_WRITE_FAILED");
    }
  }

  function openTaskpane(requestContext) {
    const openStartedAt = Date.now();
    requestContext = Object.assign({}, requestContext || {}, {
      document_name: requestContext && requestContext.document_name
        ? String(requestContext.document_name)
        : activeDocumentName()
    });
    log("INFO", "taskpane.open.enter", "任务窗格打开流程已进入", {
      ...contextDetails(requestContext), page_version: TASKPANE_PAGE_VERSION
    });
    if (!app || typeof app.CreateTaskPane !== "function") {
      log("ERROR", "taskpane.create.unsupported", "WPS 不支持创建任务窗格", {
        ...contextDetails(requestContext), error_code: "WPS_TASKPANE_CREATE_UNSUPPORTED"
      });
      throw new Error("WPS_TASKPANE_CREATE_UNSUPPORTED");
    }
    void reconcileDocumentContext(requestContext, false).catch((error) => log("WARNING", "document.context.refresh.failed", "任务窗格刷新文档上下文失败", { ...contextDetails(requestContext), error_code: stableErrorCode(error, "WPS_DOCUMENT_CONTEXT_UNAVAILABLE") }));
    if (taskpaneInstance) {
      try {
        const before = taskpaneDetails(taskpaneInstance, "memory_reused");
        taskpaneInstance.Visible = true;
        applyTaskpaneDefaultWidth(taskpaneInstance, "memory_reused", requestContext);
        const after = taskpaneDetails(taskpaneInstance, "memory_reused");
        if (after.pane_visible !== true) throw new Error("WPS_TASKPANE_NOT_VISIBLE");
        activateDocumentAfterTaskpaneOpen(requestContext, "memory_reused");
        log("INFO", "taskpane.memory_reuse.completed", "已复用当前 Host 进程中的任务窗格", {
          ...contextDetails(requestContext), ...after,
          pane_visible_before: before.pane_visible,
          pane_visible_after: after.pane_visible,
        });
        log("INFO", "taskpane.reuse.completed", "已有任务窗格复用完成", {
          ...contextDetails(requestContext), ...after, pane_branch: "memory_reused"
        });
        scheduleTaskpaneHostSnapshots(taskpaneInstance, "memory_reused", requestContext);
        return taskpaneInstance;
      } catch (error) {
        log("WARNING", "taskpane.memory_reuse.failed", "当前 Host 进程任务窗格已不可用，继续检查持久标识", {
          ...contextDetails(requestContext), error_code: stableErrorCode(error, "WPS_TASKPANE_MEMORY_REUSE_FAILED"),
          error_type: error && error.name ? error.name : "Error"
        });
        taskpaneInstance = null;
      }
    }
    let current = readTaskpaneId(requestContext);
    const currentPageVersion = current ? readTaskpaneVersion(requestContext) : "";
    log("INFO", "taskpane.storage_state.resolved", "任务窗格本地标识和页面版本已读取", {
      ...contextDetails(requestContext), pane_instance_id_present: Boolean(current),
      page_version: currentPageVersion || ""
    });
    if (current && currentPageVersion !== taskpaneVersion()) {
      log("INFO", "taskpane.page_version.mismatch", "已有任务窗格页面版本已过期，准备重建", {
        ...contextDetails(requestContext), reason: "page_version_mismatch"
      });
      if (typeof app.GetTaskPane === "function") {
        try {
          const stalePane = app.GetTaskPane(Number(current));
          if (stalePane) {
            stalePane.Visible = false;
            if (stalePane.Visible !== false) throw new Error("WPS_STALE_TASKPANE_NOT_HIDDEN");
          }
        } catch (error) {
          log("ERROR", "taskpane.stale.hide_failed", "旧任务窗格隐藏失败", {
            ...contextDetails(requestContext), reason: "page_version_mismatch",
            error_code: "WPS_STALE_TASKPANE_HIDE_FAILED",
            error_type: error && error.name ? error.name : "Error"
          });
          throw new Error("WPS_STALE_TASKPANE_HIDE_FAILED");
        }
      }
      writeTaskpaneId("", requestContext);
      writeTaskpaneVersion("", requestContext);
      current = "";
    }
    if (current && typeof app.GetTaskPane === "function") {
      const reuseStartedAt = Date.now();
      let reusablePane = null;
      log("INFO", "taskpane.reuse.start", "开始复用任务窗格", {
        ...contextDetails(requestContext), page_version: currentPageVersion
      });
      try {
        const pane = app.GetTaskPane(Number(current));
        log("INFO", "taskpane.reuse.lookup.completed", "已有任务窗格查询完成", {
          ...contextDetails(requestContext), pane_found: Boolean(pane),
          ...taskpaneDetails(pane, "reused")
        });
        if (pane) {
          const before = taskpaneDetails(pane, "reused");
          log("INFO", "taskpane.reuse.show.start", "开始显示已有任务窗格", {
            ...contextDetails(requestContext), ...before,
            pane_visible_before: before.pane_visible,
            pane_visible_requested: true
          });
          pane.Visible = true;
          applyTaskpaneDefaultWidth(pane, "reused", requestContext);
          const after = taskpaneDetails(pane, "reused");
          log("INFO", "taskpane.reuse.show.completed", "已有任务窗格显示属性已写入", {
            ...contextDetails(requestContext), ...after,
            pane_visible_before: before.pane_visible,
            pane_visible_requested: true,
            pane_visible_after: after.pane_visible,
            pane_visible_effective: after.pane_visible === true
          });
          if (pane.Visible === true) reusablePane = pane;
        }
        if (!reusablePane) {
          log("WARNING", "taskpane.reuse.failed", "已有任务窗格不可见，准备重建", { ...contextDetails(requestContext), error_code: "TASKPANE_NOT_VISIBLE" });
        }
      } catch (error) {
        log("WARNING", "taskpane.reuse.failed", "已有任务窗格不可用，准备重建", { ...contextDetails(requestContext), error_code: stableErrorCode(error, "WPS_TASKPANE_REUSE_FAILED") });
      }
      if (reusablePane) {
        taskpaneInstance = reusablePane;
        logUnexpectedTaskpaneDock(reusablePane, "reused", requestContext);
        try {
          activateDocumentAfterTaskpaneOpen(requestContext, "reused");
        } catch (error) {
          log("WARNING", "taskpane.document_focus.non_blocking", "文档焦点恢复失败，任务窗格继续可用", {
            ...contextDetails(requestContext), error_code: stableErrorCode(error, "WPS_FOCUS_RESTORE_FAILED")
          });
        }
        log("INFO", "taskpane.reuse.completed", "任务窗格复用完成", {
          ...contextDetails(requestContext), ...taskpaneDetails(reusablePane, "reused"),
          duration_ms: Date.now() - reuseStartedAt
        });
        scheduleTaskpaneHostSnapshots(reusablePane, "reused", requestContext);
        return reusablePane;
      }
      writeTaskpaneId("", requestContext);
    }
    log("INFO", "taskpane.rebuild.start", "开始重建任务窗格", contextDetails(requestContext));
    try {
      let pane;
      try {
        const createStartedAt = Date.now();
        pane = app.CreateTaskPane(taskpaneUrl());
        log("INFO", "taskpane.create.completed", "WPS CreateTaskPane 调用完成", {
          ...contextDetails(requestContext), ...taskpaneDetails(pane, "created"),
          page_version: TASKPANE_PAGE_VERSION, duration_ms: Date.now() - createStartedAt
        });
      } catch (error) {
        log("ERROR", "taskpane.create_call.failed", "WPS CreateTaskPane 调用失败", {
          ...contextDetails(requestContext), error_code: "WPS_TASKPANE_CREATE_FAILED",
          error_type: error && error.name ? error.name : "Error"
        });
        throw new Error("WPS_TASKPANE_CREATE_FAILED");
      }
      const expectedDockPosition = taskpaneExpectedDockPosition();
      if (expectedDockPosition < 0 || !("DockPosition" in pane)) {
        log("ERROR", "taskpane.dock_position.unsupported", "WPS 任务窗格不支持右侧停靠属性", {
          ...contextDetails(requestContext), ...taskpaneDetails(pane, "created"),
          error_code: "WPS_TASKPANE_DOCK_POSITION_UNSUPPORTED"
        });
        throw new Error("WPS_TASKPANE_DOCK_POSITION_UNSUPPORTED");
      }
      try {
        const before = taskpaneDetails(pane, "created");
        log("INFO", "taskpane.dock_position.write.start", "开始设置任务窗格右侧停靠位置", {
          ...contextDetails(requestContext), ...before,
          pane_dock_position_before: before.pane_dock_position,
          pane_dock_position_requested: expectedDockPosition
        });
        pane.DockPosition = expectedDockPosition;
        const after = taskpaneDetails(pane, "created");
        if (after.pane_dock_position !== expectedDockPosition) {
          throw new Error("WPS_TASKPANE_DOCK_POSITION_READBACK_FAILED");
        }
        log("INFO", "taskpane.dock_position.completed", "任务窗格右侧停靠位置已在显示前确认", {
          ...contextDetails(requestContext), ...after,
          pane_dock_position_before: before.pane_dock_position,
          pane_dock_position_requested: expectedDockPosition,
          pane_dock_position_after: after.pane_dock_position,
          pane_dock_position_effective: after.pane_dock_position === expectedDockPosition
        });
      } catch (error) {
        log("ERROR", "taskpane.dock_position.failed", "WPS 任务窗格右侧停靠设置失败", {
          ...contextDetails(requestContext), error_code: "WPS_TASKPANE_DOCK_POSITION_FAILED",
          error_type: error && error.name ? error.name : "Error"
        });
        throw new Error("WPS_TASKPANE_DOCK_POSITION_FAILED");
      }
      try {
        const before = taskpaneDetails(pane, "created");
        log("INFO", "taskpane.show.start", "开始显示任务窗格", {
          ...contextDetails(requestContext), ...before,
          pane_visible_before: before.pane_visible,
          pane_visible_requested: true
        });
        pane.Visible = true;
        const after = taskpaneDetails(pane, "created");
        if (after.pane_visible !== true) throw new Error("WPS_TASKPANE_NOT_VISIBLE");
        log("INFO", "taskpane.show.completed", "任务窗格可见状态已确认", {
          ...contextDetails(requestContext), ...after,
          pane_visible_before: before.pane_visible,
          pane_visible_requested: true,
          pane_visible_after: after.pane_visible,
          pane_visible_effective: after.pane_visible === true
        });
      } catch (error) {
        log("ERROR", "taskpane.show.failed", "WPS 任务窗格显示失败", {
          ...contextDetails(requestContext), error_code: "WPS_TASKPANE_SHOW_FAILED",
          error_type: error && error.name ? error.name : "Error"
        });
        throw new Error("WPS_TASKPANE_SHOW_FAILED");
      }
      applyTaskpaneDefaultWidth(pane, "created", requestContext);
      logUnexpectedTaskpaneDock(pane, "created", requestContext);
      try {
        activateDocumentAfterTaskpaneOpen(requestContext, "created");
      } catch (error) {
        log("WARNING", "taskpane.document_focus.non_blocking", "文档焦点恢复失败，任务窗格继续可用", {
          ...contextDetails(requestContext), error_code: stableErrorCode(error, "WPS_FOCUS_RESTORE_FAILED")
        });
      }
      writeTaskpaneVersion(taskpaneVersion(), requestContext);
      writeTaskpaneId(String(pane.ID), requestContext);
      taskpaneInstance = pane;
      const rebuiltDetails = taskpaneDetails(pane, "created");
      log("INFO", "taskpane.rebuild.completed", "任务窗格已创建并可见", {
        ...contextDetails(requestContext), ...rebuiltDetails,
        pane_width_effective: rebuiltDetails.pane_width === TASKPANE_DEFAULT_WIDTH,
        page_version: TASKPANE_PAGE_VERSION, duration_ms: Date.now() - openStartedAt
      });
      scheduleTaskpaneHostSnapshots(pane, "created", requestContext);
      return pane;
    } catch (error) {
      const errorCode = stableErrorCode(error, "WPS_TASKPANE_SHOW_FAILED");
      log("ERROR", "taskpane.rebuild.failed", "任务窗格重建失败", {
        ...contextDetails(requestContext), error_code: errorCode
      });
      throw new Error(errorCode);
    }
  }

  function previewDocumentXml() {
    try { return nativeDocumentXml(activeDocument()); }
    catch (error) {
      // A COM getter may throw instead of returning an empty package.
      if (error.message === "WPS_NATIVE_SNAPSHOT_TOO_LARGE") throw error;
      throw new Error("WPS_NATIVE_SNAPSHOT_UNAVAILABLE", { cause: error });
    }
  }

  async function runPreview(requestContext, documentContext) {
    const totalStartedAt = Date.now();
    log("INFO", "preview.start", "预览排版开始", contextDetails(requestContext));
    let stage = "document_path_wait";
    try {
    const sourcePath = documentContext.path;
    const assertDocument = bindPreviewDocument(sourcePath, requestContext);
    assertDocument("preview_start");
    const pathWaitStartedAt = Date.now();
    log("INFO", "preview.document_path.wait.start", "开始确认当前文档路径", {
      ...contextDetails(requestContext)
    });
    if (!documentContext.livePreview) await waitForActiveDocument(sourcePath, requestContext, "preview_path_confirm");
    assertDocument("preview_path_confirm");
    log("INFO", "preview.document_path.wait.completed", "当前文档路径已确认", {
      ...contextDetails(requestContext), duration_ms: Date.now() - pathWaitStartedAt
    });
    writeState({ status: "RUNNING", stage: "recognition", message: "正在识别当前文档…", error_code: "" });
    let liveXml = null;
    let input = { source_path: sourcePath };
    if (documentContext.livePreview || (activeDocument().Saved !== true && !documentContext.upgraded)) {
      stage = "snapshot";
      const snapshotStartedAt = Date.now();
      log("INFO", "preview.snapshot.start", "开始读取当前文档的实时预览快照", contextDetails(requestContext));
      setRibbonStatus("正在预览当前文档…", requestContext);
      const headers = { host_generation: hostGeneration, host_context_id: hostContextId };
      liveXml = previewDocumentXml();
      const ref = {
        document_identity: documentContext.identity,
        document_revision: await sha256(liveXml)
      };
      assertDocument(stage);
      const send = (action, data) => api("/v1/recognize/" + action, { ...headers, ...data }, undefined, requestContext);
      const upload = await uploadDocumentSnapshot("snapshot", liveXml, ref, send, () => assertDocument(stage));
      assertDocument(stage);
      input = { ...headers, ...upload };
      log("INFO", "preview.snapshot.completed", "已将当前文档快照传给本机预览识别", {
        ...contextDetails(requestContext), chunk_count: upload.chunk_count, duration_ms: Date.now() - snapshotStartedAt
      });
    }
    stage = "recognition";
    const recognitionStartedAt = Date.now();
    log("INFO", "preview.recognition.start", "开始请求文档识别", contextDetails(requestContext));
    const recognition = await api(
      "/v1/recognize",
      {
        ...input,
        format_config: requestContext.format_config || undefined,
      },
      undefined,
      requestContext,
    );
    log("INFO", "preview.recognition.completed", "文档识别完成", {
      ...contextDetails(requestContext), plan_id_short: String(recognition.plan_id || "").slice(0, 12),
      block_count: recognition.block_count, review_count: recognition.review_count || 0,
      unresolved_count: recognition.unresolved_count || 0, duration_ms: Date.now() - recognitionStartedAt
    });
    writeState({ status: "RUNNING", stage: "host_binding", message: "识别完成，正在验证当前 WPS 文档位置…" });
    stage = "host_snapshot";
    const snapshotStartedAt = Date.now();
    log("INFO", "preview.host_snapshot.start", "开始采集 WPS 文档快照", contextDetails(requestContext));
    assertDocument(stage);
    const hostSnapshot = await buildHostSnapshot(requestContext);
    assertDocument(stage);
    log("INFO", "preview.host_snapshot.completed", "WPS 文档快照采集完成", {
      ...contextDetails(requestContext), paragraph_count: hostSnapshot.paragraphs.length,
      table_paragraph_count: hostSnapshot.paragraphs.filter((item) => item.is_in_table).length,
      duration_ms: Date.now() - snapshotStartedAt
    });
    stage = "binding";
    const bindingStartedAt = Date.now();
    log("INFO", "preview.binding.start", "开始验证识别位置", contextDetails(requestContext));
    const result = await api("/v1/recognize/bind", { plan_id: recognition.plan_id, host_snapshot: hostSnapshot }, undefined, requestContext);
    log("INFO", "preview.binding.completed", "识别位置验证完成", {
      ...contextDetails(requestContext), confirmed_count: result.confirmed_count,
      review_count: result.binding_review_count, unresolved_count: result.unresolved_count,
      preview_eligible_count: result.preview_eligible_count,
      duration_ms: Date.now() - bindingStartedAt
    });
    stage = "range_validation";
    const validatedRanges = await validatePreviewRanges(result, requestContext);
    assertDocument("preview_before_comments");
    // Check before removing the previous preview. Comment changes themselves
    // affect WordOpenXML, so checking after removal would reject our own work.
    if (liveXml !== null) {
      const current = previewDocumentXml();
      if (liveXml !== current && !globalObject.DocxToolNativeFormatter?.sameSnapshot?.(liveXml, current)) {
        throw new Error("PREVIEW_PARAGRAPH_CHANGED");
      }
      liveXml = null;
    } else if (!documentContext.upgraded && activeDocument().Saved !== true) {
      throw new Error("PREVIEW_PARAGRAPH_CHANGED");
    }
    writeState({ status: "RUNNING", stage: "preview_comments", message: "宿主位置验证完成，正在写入预览批注…" });
    stage = "comments";
    const applied = await applyPreviewComments(validatedRanges, hostSnapshot.document_identity, requestContext, {
      assertDocument
    });
    const previewConfirmedCount = validatedRanges.filter((item) => item.binding_status === "confirmed").length;
    const previewReviewCount = validatedRanges.filter((item) => item.binding_status === "review").length;
    const unboundSignatureDates = (result.items || []).filter((item) => (
      (item.type_id === "sign_date" || (item.type_id === "date_line" && item.format_role === "sign_date"))
      && !item.preview_eligible
    )).length;
    if (unboundSignatureDates) {
      log("WARNING", "preview.signature_date.unbound", "落款日期未通过宿主定位验证，未写入批注", {
        ...contextDetails(requestContext), unbound_count: unboundSignatureDates
      });
    }
    const rows = (result.items || []).map((item) => ({
      block_index: item.block_index, paragraph_index: item.host_paragraph_index,
      type_id: item.type_id, role_name: displayRole(item),
      confidence: item.confidence, review_level: item.review_level,
      locator_verified: item.preview_eligible, binding_status: item.binding_status,
      segment_index: item.segment_index, segment_count: item.segment_count
    }));
    const previewMessage = `预览完成：识别 ${result.block_count} 项；批注 ${applied} 项（确认 ${previewConfirmedCount}，复核 ${previewReviewCount}）；未定位 ${result.unresolved_count}`
      + (unboundSignatureDates ? `；${unboundSignatureDates} 项落款日期定位未确认，未添加批注` : "");
    writeState({
      status: "PASS", stage: "preview_completed",
      message: documentContext.upgraded
        ? `已升级为 ${String(sourcePath).split("\\").pop()}；${previewMessage}`
        : previewMessage,
      recognition: result, recognition_rows: rows, preview_comment_count: applied,
      preview_confirmed_count: previewConfirmedCount, preview_review_count: previewReviewCount,
      document_identity: hostSnapshot.document_identity,
      document_name: activeDocumentName(),
      error_code: ""
    });
    if (requestContext?.source === "ribbon") {
      log("INFO", "preview.taskpane.open.skipped", "顶部预览仅在当前文档显示批注，不打开任务窗格", {
        ...contextDetails(requestContext), reason: "ribbon_only"
      });
    } else if (requestContext?.source !== "taskpane") {
      try {
        openTaskpane(requestContext);
      } catch (panelError) {
        // Preview comments already exist. A pane error is separate from a write failure.
        log("WARNING", "preview.taskpane.open.failed", "预览批注已生成，但结果窗格未能显示", {
          ...contextDetails(requestContext), error_code: stableErrorCode(panelError, "WPS_TASKPANE_OPEN_FAILED")
        });
      }
    } else {
      log("INFO", "preview.taskpane.open.skipped", "预览由现有任务窗格发起，不重复创建状态面板", {
        ...contextDetails(requestContext), reason: "taskpane_already_visible"
      });
    }
    log("INFO", "preview.completed", "预览排版完成", {
      ...contextDetails(requestContext), block_count: result.block_count, applied_count: applied,
      review_count: result.binding_review_count, unresolved_count: result.unresolved_count,
      preview_confirmed_count: previewConfirmedCount, preview_review_count: previewReviewCount,
      total_duration_ms: Date.now() - totalStartedAt
    });
    } catch (error) {
      const errorCode = stableErrorCode(error, "WPS_PREVIEW_FAILED");
      if (stage !== "range_validation") {
        const stageEvent = stage === "document_path_wait"
          ? "preview.document_path.wait.failed"
          : `preview.${stage}.failed`;
        log("ERROR", stageEvent, stage === "snapshot" ? "当前文档快照读取或传输失败，未改动批注" : "预览排版阶段失败", {
          ...contextDetails(requestContext), stage,
          error_type: error?.cause?.name || error?.name || "Error",
          error_code: errorCode
        });
      }
      log("ERROR", "preview.failed", "预览排版失败", {
        ...contextDetails(requestContext), stage,
        error_type: error && error.name ? error.name : "Error",
        error_code: errorCode,
        total_duration_ms: Date.now() - totalStartedAt
      });
      if (error?.previewUnknown) throw error;
      throw new Error(errorCode);
    }
  }

  function paperRoleName(node) {
    const names = {
      cover: "封面信息",
      title: "论文题目",
      conclusion: "结语",
      abstract: "中文摘要",
      abstract_keywords: "中文关键词",
      english_abstract: "英文摘要",
      english_keywords: "英文关键词",
      toc: "目录",
      heading: "标题",
      figure: "图或图注",
      table: "表或表注",
      equation: "公式",
      references: "参考文献",
      acknowledgments: "致谢",
      afterword: "后记",
      appendix: "附录",
      body: "正文",
      unknown: "未分类内容"
    };
    const exactNames = {
      chinese_abstract: "中文摘要标题",
      chinese_abstract_text: "中文摘要正文",
      chinese_abstract_body: "中文摘要正文",
      chinese_abstract_key: "中文摘要关键词",
      english_abstract: "英文摘要标题",
      english_abstract_text: "英文摘要正文",
      english_abstract_body: "英文摘要正文",
      english_abstract_key: "英文摘要关键词",
      introduction: "引言",
      originality_statement: "独创性声明",
      authorization: "授权书",
      references_category: "参考文献分类标题",
      appendix_subheading: "附录子标题"
    };
    if (node && node.kind === "heading" && Number.isInteger(node.level)) {
      return `${node.level}级标题`;
    }
    if (node && exactNames[node.type_id]) return exactNames[node.type_id];
    return names[node && node.kind] || "未分类内容";
  }

  async function bindPaperAnalysis(
    analysis, hostSnapshot, paperBinding, requestContext, noteBindingDiagnostics = {}
  ) {
    const paragraphs = new Map(
      (hostSnapshot.paragraphs || []).map((item) => [item.host_paragraph_index, item])
    );
    if (!paperBinding || !Array.isArray(paperBinding.physical_paragraphs)) {
      throw new Error("PAPER_BINDING_RESPONSE_INVALID");
    }
    const physicalBindings = new Map();
    for (const binding of paperBinding.physical_paragraphs) {
      const sourceIndex = binding && binding.source_physical_paragraph_index;
      if (!Number.isInteger(sourceIndex) || physicalBindings.has(sourceIndex)) {
        throw new Error("PAPER_BINDING_RESPONSE_INVALID");
      }
      physicalBindings.set(sourceIndex, binding);
    }
    const nodes = Array.isArray(analysis && analysis.nodes) ? analysis.nodes : [];
    const items = [];
    let unresolved = 0;
    let skippedBlankCount = 0;
    let bodyNodeCount = 0;
    let bodyBoundCount = 0;
    let bodyUnresolvedCount = 0;
    let firstTocIndex = -1;
    let tocTitleIndex = -1;
    for (let index = 0; index < nodes.length; index += 1) {
      const node = nodes[index] || {};
      if (node.kind !== "toc") continue;
      if (firstTocIndex < 0) firstTocIndex = index;
      if (tocTitleIndex < 0 && !Number.isInteger(node.level)) tocTitleIndex = index;
    }
    const tocPreviewIndex = tocTitleIndex >= 0 ? tocTitleIndex : firstTocIndex;
    for (let index = 0; index < nodes.length; index += 1) {
      const node = nodes[index] || {};
      if (node.kind === "unknown") {
        unresolved += 1;
        continue;
      }
      if (node.kind === "toc" && index !== tocPreviewIndex) continue;
      if (node.kind === "table") {
        unresolved += 1;
        continue;
      }
      const isBody = node.kind === "body";
      if (isBody) bodyNodeCount += 1;
      const hasSourceIndex = Object.prototype.hasOwnProperty.call(node, "source_paragraph_index");
      const rawSourceIndex = hasSourceIndex ? node.source_paragraph_index : node.paragraph_index;
      const sourceParagraphIndex = Number.isInteger(rawSourceIndex) && rawSourceIndex >= 0
        ? rawSourceIndex : null;
      const sourceBinding = Number.isInteger(sourceParagraphIndex)
        ? physicalBindings.get(sourceParagraphIndex)
        : null;
      if (sourceBinding && sourceBinding.source_is_blank === true) {
        // A blank source paragraph has no range that can receive a preview
        // comment.  It is intentionally skipped without relaxing binding for
        // any nonblank paragraph.
        skippedBlankCount += 1;
        continue;
      }
      const hostParagraphIndex = sourceBinding && Number.isInteger(sourceBinding.host_paragraph_index)
        ? sourceBinding.host_paragraph_index
        : null;
      const hostParagraph = Number.isInteger(hostParagraphIndex)
        ? paragraphs.get(hostParagraphIndex)
        : null;
      const bindingStatus = sourceBinding && String(sourceBinding.status || "");
      const matched = bindingStatus === "matched_unique" || bindingStatus === "matched_review";
      if (!matched || !hostParagraph
          || (sourceBinding.host_paragraph_id
            && sourceBinding.host_paragraph_id !== hostParagraph.host_paragraph_id)
          || hostParagraph.story_type !== "main"
          || hostParagraph.is_in_table || typeof hostParagraph.raw_text !== "string") {
        unresolved += 1;
        if (isBody) bodyUnresolvedCount += 1;
        continue;
      }
      if (!hostParagraph.raw_text.trim()) {
        skippedBlankCount += 1;
        continue;
      }
      const raw = hostParagraph.raw_text;
      const rawHash = await sha256(raw);
      const publicBindingStatus = bindingStatus === "matched_review" ? "review" : "confirmed";
      items.push({
        domain: "paper",
        block_index: index,
        paragraph_index: hostParagraphIndex,
        source_paragraph_index: sourceParagraphIndex,
        host_paragraph_index: hostParagraphIndex,
        host_raw_start_utf16: 0,
        host_raw_end_utf16: raw.length,
        host_paragraph_raw_sha256: rawHash,
        raw_fragment_sha256: rawHash,
        type_id: `paper_${String(node.type_id || node.kind || "unknown")}`,
        role_name: paperRoleName(node),
        confidence: Number(node.confidence || 0),
        binding_status: publicBindingStatus,
        recommended_action: publicBindingStatus === "review" ? "preview_only" : "verify_host_range",
        review_level: publicBindingStatus === "review" || Number(node.confidence || 0) < 0.85
          ? "review" : "confirmed",
        preview_eligible: true
      });
      if (isBody) bodyBoundCount += 1;
    }
    log("INFO", "paper.preview.binding.completed", "论文识别结果已绑定到 WPS 文档范围", {
      ...contextDetails(requestContext),
      node_count: nodes.length,
      preview_eligible_count: items.length,
      bound_count: items.length,
      unresolved_count: unresolved,
      skipped_blank_count: skippedBlankCount,
      body_node_count: bodyNodeCount,
      body_bound_count: bodyBoundCount,
      body_unresolved_count: bodyUnresolvedCount,
      note_reference_paragraph_count: Number(noteBindingDiagnostics.note_reference_paragraph_count || 0),
      note_reference_bound_count: Number(noteBindingDiagnostics.note_reference_bound_count || 0),
      note_reference_unresolved_count: Number(noteBindingDiagnostics.note_reference_unresolved_count || 0),
      footnote_reference_count: Number(noteBindingDiagnostics.footnote_reference_count || 0),
      endnote_reference_count: Number(noteBindingDiagnostics.endnote_reference_count || 0)
    });
    return {
      items,
      unresolved,
      skipped_blank_count: skippedBlankCount,
      body_node_count: bodyNodeCount,
      body_bound_count: bodyBoundCount,
      body_unresolved_count: bodyUnresolvedCount,
      note_binding_diagnostics: noteBindingDiagnostics
    };
  }

  async function runPaperPreview(requestContext, documentContext) {
    const totalStartedAt = Date.now();
    const sourcePath = documentContext.path;
    const assertDocument = bindPreviewDocument(sourcePath, requestContext);
    let stage = "paper_recognition";
    try {
      assertDocument(stage);
      // applyPreviewComments replaces this document's old session only after analysis and binding succeed.
      writeState({ status: "RUNNING", stage, message: "正在识别论文结构…", error_code: "" });
      const analysis = await api(
        "/v1/paper/analyze",
        {
          source_path: sourcePath,
          template_id: requestContext.paper_template_id,
          paper_profile_id: requestContext.paper_profile_id,
          paper_profile_revision: requestContext.paper_profile_revision,
        },
        undefined,
        requestContext
      );
      writeState({ status: "RUNNING", stage: "paper_host_snapshot", message: "论文识别完成，正在验证当前文档位置…" });
      stage = "paper_host_snapshot";
      assertDocument(stage);
      const hostSnapshot = await buildHostSnapshot(requestContext);
      assertDocument(stage);
      // Note markers are removed only from this comparison snapshot.  The
      // original snapshot below remains authoritative for hashes and ranges.
      const paperBindingContext = await buildPaperBindingSnapshot(hostSnapshot, requestContext);
      writeState({ status: "RUNNING", stage: "paper_binding", message: "正在验证论文识别结果与当前文档位置…" });
      stage = "paper_binding";
      const paperBinding = await api(
        "/v1/paper/bind",
        { source_path: sourcePath, host_snapshot: paperBindingContext.snapshot },
        undefined,
        requestContext
      );
      const noteBindingDiagnostics = completePaperNoteBindingDiagnostics(
        paperBindingContext.diagnostics,
        paperBinding
      );
      const binding = await bindPaperAnalysis(
        analysis, hostSnapshot, paperBinding, requestContext, noteBindingDiagnostics
      );
      stage = "paper_comments";
      const applied = await applyPreviewComments(
        binding.items,
        hostSnapshot.document_identity,
        requestContext,
        { domain: "paper", assertDocument }
      );
      const paperSummary = {
        template_id: String(analysis.template_id || requestContext.paper_template_id || ""),
        template_version: String(analysis.template_version || ""),
        paragraph_count: Number(analysis.paragraph_count || 0),
        heading_count: Number(analysis.heading_count || 0),
        node_count: Array.isArray(analysis.nodes) ? analysis.nodes.length : 0,
        warning_codes: Array.isArray(analysis.warning_codes) ? analysis.warning_codes : [],
        unresolved_count: binding.unresolved,
        skipped_blank_count: binding.skipped_blank_count,
        ...binding.note_binding_diagnostics,
        paper_profile_id: String(analysis.paper_profile_id || requestContext.paper_profile_id || ""),
        paper_profile_revision: Number(analysis.paper_profile_revision || requestContext.paper_profile_revision || 0),
      };
      const paperRows = binding.items.map((item) => ({
        role_name: item.role_name,
        level: Number.isInteger((analysis.nodes[item.block_index] || {}).level)
          ? analysis.nodes[item.block_index].level
          : null,
        confidence: item.confidence,
        binding_status: item.binding_status,
        review_level: item.review_level
      }));
      writeState({
        status: "PASS",
        stage: "paper_preview_completed",
        message: `论文预览完成：识别 ${paperSummary.node_count} 项；批注 ${applied} 项。`,
        paper_analysis: paperSummary,
        paper_rows: paperRows,
        paper_preview_comment_count: applied,
        document_identity: hostSnapshot.document_identity,
        document_name: activeDocumentName(),
        error_code: ""
      });
      log("INFO", "paper.preview.completed", "论文预览完成", {
        ...contextDetails(requestContext),
        node_count: paperSummary.node_count,
        preview_comment_count: applied,
        unresolved_count: binding.unresolved,
        skipped_blank_count: binding.skipped_blank_count,
        ...binding.note_binding_diagnostics,
        total_duration_ms: Date.now() - totalStartedAt
      });
    } catch (error) {
      const errorCode = stableErrorCode(error, "PAPER_PREVIEW_FAILED");
      log("ERROR", `paper.${stage}.failed`, "论文预览阶段失败", {
        ...contextDetails(requestContext), stage, error_code: errorCode,
        error_type: error && error.name ? error.name : "Error",
        total_duration_ms: Date.now() - totalStartedAt
      });
      if (error?.previewUnknown) throw error;
      throw new Error(errorCode);
    }
  }

  async function clearPaperPreview(requestContext) {
    const deleted = await clearPreviewComments({
      silent: false,
      requestContext,
      domain: "paper"
    });
    writeState({
      status: "PASS",
      stage: "paper_preview_cleared",
      message: `论文预览已清除：删除 ${deleted} 条论文批注。`,
      paper_analysis: null,
      paper_rows: [],
      paper_preview_comment_count: 0,
      error_code: ""
    });
  }

  async function clearPreview(requestContext) {
    const startedAt = Date.now();
    log("INFO", "preview.clear.start", "开始清除预览", contextDetails(requestContext));
    try {
      const deleted = await clearPreviewComments({ silent: false, requestContext });
      writeState({
        status: "PASS", stage: "preview_cleared",
        message: deleted ? `已清除 ${deleted} 条排版批注。` : "当前文档没有可清除的预览。",
        recognition: null, recognition_rows: [], preview_comment_count: 0,
        preview_confirmed_count: 0, preview_review_count: 0, error_code: ""
      });
      log("INFO", "preview.clear.completed", "预览清除完成", {
        ...contextDetails(requestContext), deleted_count: deleted,
        duration_ms: Date.now() - startedAt
      });
    } catch (error) {
      const errorCode = stableErrorCode(error, "WPS_PREVIEW_CLEAR_FAILED");
      log("ERROR", "preview.clear.failed", "预览清除失败", {
        ...contextDetails(requestContext), stage: "preview_clear",
        error_type: error && error.name ? error.name : "Error",
        error_code: errorCode,
        duration_ms: Date.now() - startedAt
      });
      throw new Error(errorCode);
    }
  }

  function formatBridgePath(sourcePath, operationId) {
    return sourcePath.replace(/\.docx$/i, `.docxtool-formatting-${operationId.slice(0, 12)}.docx`);
  }

  function assertFormatBridgeTarget(document, sourcePath, requestContext, generation) {
    const sameTarget = generation === hostGeneration && sourceIsActive(sourcePath) &&
      normalizePath(document.FullName) === normalizePath(sourcePath);
    if (sameTarget && document.Saved === true) return;
    log("WARNING", "format.bridge.source_changed", "生成结果期间源文档已切换或有未保存修改，未创建桥接文档", {
      ...contextDetails(requestContext), stage: "before_bridge_save_as",
      error_code: "WPS_DOCUMENT_CHANGED_DURING_FORMAT",
      reason: sameTarget ? "wps_saved_false" : "active_document_changed"
    });
    throw new Error("WPS_DOCUMENT_CHANGED_DURING_FORMAT");
  }

  async function saveFormatBridge(document, bridgePath, requestContext) {
    log("INFO", "format.bridge.save.start", "开始创建排版桥接文档", contextDetails(requestContext));
    logStoredTaskpaneSnapshot(
      "format.host_context.snapshot",
      "排版桥接文档创建前宿主状态已采集",
      "before_bridge_save_as",
      requestContext,
      { command: "apply" }
    );
    log("INFO", "format.bridge.save_as.call.start", "开始调用 WPS Document.SaveAs2 创建桥接文档", {
      ...contextDetails(requestContext), stage: "bridge_save_as"
    });
    try {
      document.SaveAs2(bridgePath);
    } catch (error) {
      log("ERROR", "format.bridge.save.failed", "排版桥接文档创建失败", {
        ...contextDetails(requestContext), error_code: "WPS_FORMAT_BRIDGE_SAVE_FAILED",
        error_type: error && error.name ? error.name : "Error"
      });
      throw new Error("WPS_FORMAT_BRIDGE_SAVE_FAILED");
    }
    log("INFO", "format.bridge.save_as.call.completed", "WPS Document.SaveAs2 桥接调用完成", {
      ...contextDetails(requestContext), stage: "bridge_save_as"
    });
    logStoredTaskpaneSnapshot(
      "format.host_context.snapshot",
      "排版桥接文档 SaveAs2 后宿主状态已采集",
      "after_bridge_save_as",
      requestContext,
      { command: "apply" }
    );
    log("INFO", "format.bridge.activate.wait.start", "开始等待排版桥接文档成为活动文档", {
      ...contextDetails(requestContext), stage: "format_bridge_activate"
    });
    try {
      await waitForActiveDocument(bridgePath, requestContext, "format_bridge_activate");
    } catch (error) {
      log("ERROR", "format.bridge.activate.failed", "排版桥接文档未能成为活动文档", {
        ...contextDetails(requestContext), error_code: "WPS_FORMAT_BRIDGE_ACTIVATE_FAILED",
        error_type: error && error.name ? error.name : "Error"
      });
      throw new Error("WPS_FORMAT_BRIDGE_ACTIVATE_FAILED");
    }
    log("INFO", "format.bridge.activate.wait.completed", "排版桥接文档已成为活动文档", {
      ...contextDetails(requestContext), stage: "format_bridge_activate"
    });
    logStoredTaskpaneSnapshot(
      "format.host_context.snapshot",
      "排版桥接文档激活后宿主状态已采集",
      "after_bridge_activated",
      requestContext,
      { command: "apply" }
    );
    log("INFO", "format.bridge.save.completed", "排版桥接文档创建完成", contextDetails(requestContext));
  }

  function cleanupFormatBridge(bridgeDocument, bridgePath, requestContext) {
    logStoredTaskpaneSnapshot(
      "format.host_context.snapshot",
      "排版桥接文档关闭前宿主状态已采集",
      "before_bridge_close",
      requestContext,
      { command: "apply" }
    );
    log("INFO", "format.bridge.close.start", "开始关闭排版桥接文档", contextDetails(requestContext));
    try {
      bridgeDocument.Close(0);
    } catch (error) {
      log("ERROR", "format.bridge.close.failed", "排版桥接文档关闭失败", {
        ...contextDetails(requestContext), error_code: "WPS_FORMAT_BRIDGE_CLOSE_FAILED",
        error_type: error && error.name ? error.name : "Error"
      });
      throw new Error("WPS_FORMAT_BRIDGE_CLOSE_FAILED");
    }
    log("INFO", "format.bridge.close.completed", "排版桥接文档已关闭", contextDetails(requestContext));
    logStoredTaskpaneSnapshot(
      "format.host_context.snapshot",
      "排版桥接文档关闭后宿主状态已采集",
      "after_bridge_close",
      requestContext,
      { command: "apply" }
    );
    log("INFO", "format.bridge.delete.start", "开始删除排版桥接文档", contextDetails(requestContext));
    try {
      app.FileSystem.unlinkSync(bridgePath);
    } catch (error) {
      log("ERROR", "format.bridge.delete.failed", "排版桥接文档删除失败", {
        ...contextDetails(requestContext), error_code: "WPS_FORMAT_BRIDGE_DELETE_FAILED",
        error_type: error && error.name ? error.name : "Error"
      });
      throw new Error("WPS_FORMAT_BRIDGE_DELETE_FAILED");
    }
    log("INFO", "format.bridge.delete.completed", "排版桥接文档已删除", contextDetails(requestContext));
    logStoredTaskpaneSnapshot(
      "format.host_context.snapshot",
      "排版桥接文档删除后宿主状态已采集",
      "after_bridge_delete",
      requestContext,
      { command: "apply" }
    );
    log("INFO", "format.bridge.cleanup.completed", "排版桥接文档清理完成", contextDetails(requestContext));
  }

  async function recoverFormat(operationId, sourcePath, targetPath, committed, bridgeDocument, bridgePath, requestContext) {
    if (!operationId) return;
    const preserveBridgeChanges = Boolean(
      bridgeDocument && bridgePath && bridgeDocument.Saved === false
    );
    if (committed && sourceIsActive(targetPath)) {
      const current = activeDocument();
      if (current && current.Saved === false) {
        log("ERROR", "format.recovery.unsaved_target_preserved", "WPS 报告当前结果文档处于未保存状态；为保护内容，已拒绝自动关闭并保留恢复现场", {
          ...contextDetails(requestContext), error_code: "WPS_FORMAT_RECOVERY_REQUIRED",
          reason: "wps_saved_false", document_saved: false
        });
        throw new Error("WPS_FORMAT_RECOVERY_REQUIRED");
      }
      if (typeof current.Close !== "function") {
        log("ERROR", "format.recovery.close_unsupported", "恢复事务时 WPS Document.Close 不可用", {
          ...contextDetails(requestContext), error_code: "WPS_FORMAT_RECOVERY_CLOSE_UNSUPPORTED"
        });
        throw new Error("WPS_FORMAT_RECOVERY_CLOSE_UNSUPPORTED");
      }
      try {
        current.Close(0);
      } catch (error) {
        log("ERROR", "format.recovery.close_failed", "恢复事务时关闭 WPS 文档失败", {
          ...contextDetails(requestContext), error_code: "WPS_FORMAT_RECOVERY_CLOSE_FAILED",
          error_type: error && error.name ? error.name : "Error"
        });
        throw new Error("WPS_FORMAT_RECOVERY_CLOSE_FAILED");
      }
    }
    try {
      await api("/v1/format/rollback", {
        operation_id: operationId,
        preserve_conversion: Boolean(bridgeDocument && bridgePath)
      }, undefined, requestContext);
    } catch (error) {
      log("ERROR", "format.rollback.failed", "一键排版回滚失败", { ...contextDetails(requestContext), error_code: stableErrorCode(error, "WPS_FORMAT_ROLLBACK_FAILED") });
      throw new Error("WPS_FORMAT_RECOVERY_REQUIRED");
    }
    if (!committed && !bridgeDocument && !bridgePath) return;
    if (preserveBridgeChanges) {
      let persisted = false;
      if (typeof bridgeDocument.Save === "function") {
        try {
          bridgeDocument.Save();
          persisted = true;
        } catch (error) {
          log("ERROR", "format.recovery.changed_bridge.save_failed", "WPS 报告临时文档未保存，尝试保存恢复副本失败；当前窗口保持打开", {
            ...contextDetails(requestContext),
            error_code: "WPS_DOCUMENT_CHANGED_DURING_FORMAT",
            error_type: error && error.name ? error.name : "Error"
          });
        }
      }
      log("WARNING", "format.recovery.changed_bridge.preserved", "WPS 报告临时文档曾处于未保存状态；已回滚排版事务并保留恢复副本供核对", {
        ...contextDetails(requestContext),
        error_code: "WPS_DOCUMENT_CHANGED_DURING_FORMAT",
        reason: "wps_saved_false", recovery_copy_saved: persisted
      });
      return;
    }
    if (!sourceIsActive(sourcePath)) {
      if (!app.Documents || typeof app.Documents.Open !== "function") {
        log("ERROR", "format.recovery.open_unsupported", "恢复事务时 WPS Documents.Open 不可用", {
          ...contextDetails(requestContext), error_code: "WPS_FORMAT_RECOVERY_OPEN_UNSUPPORTED"
        });
        throw new Error("WPS_FORMAT_RECOVERY_OPEN_UNSUPPORTED");
      }
      try {
        app.Documents.Open(sourcePath);
      } catch (error) {
        log("ERROR", "format.recovery.open_failed", "恢复事务时重新打开 WPS 文档失败", {
          ...contextDetails(requestContext), error_code: "WPS_FORMAT_RECOVERY_OPEN_FAILED",
          error_type: error && error.name ? error.name : "Error"
        });
        throw new Error("WPS_FORMAT_RECOVERY_OPEN_FAILED");
      }
      await waitForActiveDocument(sourcePath, requestContext, "format_recovery_reopen");
    }
    if (bridgeDocument && bridgePath) {
      cleanupFormatBridge(bridgeDocument, bridgePath, requestContext);
    }
    log("WARNING", "format.rollback.completed", "一键排版失败后已恢复原文档", contextDetails(requestContext));
  }

  function warningCount(prepared) {
    return Array.isArray(prepared.compatibility_warnings) ? prepared.compatibility_warnings.length : 0;
  }

  const PAPER_PARAGRAPH_ALIGNMENT = Object.freeze({
    left: 0,
    center: 1,
    right: 2,
    justify: 3
  });
  const PAPER_LINE_SPACING_EXACT = 4;
  const PAPER_LINE_SPACING_MULTIPLE = 5;

  function paperString(value) {
    if (value == null) return "";
    return typeof value === "string" ? value : String(value);
  }

  function paperSafeNumber(value) {
    const number = Number(value);
    return Number.isFinite(number) ? number : null;
  }

  function paperCollectionCount(collection, diagnostics) {
    if (!collection) return 0;
    try {
      const count = Number(collection.Count || 0);
      if (Number.isInteger(count) && count >= 0 && count <= 10000) return count;
    } catch (_) {}
    if (diagnostics) diagnostics.collection_read_failure_count += 1;
    return 0;
  }

  function paperCollectionItems(collection, diagnostics, knownCount) {
    if (!collection) return [];
    const count = Number.isInteger(knownCount)
      ? knownCount
      : paperCollectionCount(collection, diagnostics);
    if (!count) return [];
    try {
      if (typeof collection.Item !== "function") {
        if (diagnostics) diagnostics.collection_read_failure_count += 1;
        return [];
      }
    } catch (_) {
      if (diagnostics) diagnostics.collection_read_failure_count += 1;
      return [];
    }
    const items = [];
    for (let index = 1; index <= count; index += 1) {
      try {
        const item = collection.Item(index);
        if (item) items.push(item);
        else if (diagnostics) diagnostics.collection_read_failure_count += 1;
      } catch (_) {
        if (diagnostics) diagnostics.collection_read_failure_count += 1;
      }
    }
    return items;
  }

  function paperStyleName(value) {
    if (typeof value === "string" || typeof value === "number") return String(value);
    if (!value || typeof value !== "object") return "";
    for (const key of ["NameLocal", "Name", "StyleName", "Value"]) {
      try {
        if (value[key] != null && (typeof value[key] === "string" || typeof value[key] === "number")) {
          return String(value[key]);
        }
      } catch (_) {}
    }
    return "";
  }

  function paperNormalizedStyleName(value) {
    return paperStyleName(value).trim().toLowerCase().replace(/[\s_-]+/g, "");
  }

  function paperTocLevelFromStyle(value) {
    const name = paperNormalizedStyleName(value);
    const match = name.match(/^(?:toc|目录)([123])$/i);
    return match ? Number(match[1]) : null;
  }

  function paperTocParagraphLevel(paragraph) {
    if (!paragraph) return null;
    for (const candidate of [
      paragraph.Style,
      paragraph.style,
      paragraph.Range && paragraph.Range.Style
    ]) {
      const level = paperTocLevelFromStyle(candidate);
      if (level) return level;
    }
    return null;
  }

  function paperParagraphText(paragraph) {
    if (!paragraph) return "";
    for (const candidate of [paragraph.Range && paragraph.Range.Text, paragraph.Text]) {
      if (typeof candidate === "string") {
        return candidate.replace(/[\r\n]+$/g, "");
      }
    }
    return "";
  }

  function paperRangeKey(range) {
    if (!range || typeof range !== "object") return "";
    const start = paperSafeNumber(range.Start);
    const end = paperSafeNumber(range.End);
    return start != null && end != null ? `${start}:${end}` : "";
  }

  function paperRangeDuplicate(range) {
    if (!range) return null;
    try {
      const duplicate = range.Duplicate;
      if (duplicate) return duplicate;
    } catch (_) {}
    return null;
  }

  function paperSetRange(range, start, end) {
    if (!range || typeof range.SetRange !== "function") return false;
    range.SetRange(start, end);
    return true;
  }

  function paperFieldCode(field) {
    if (!field) return "";
    for (const candidate of [
      field.Code && field.Code.Text,
      field.Instruction,
      field.code && field.code.Text
    ]) {
      if (typeof candidate === "string") return candidate;
    }
    return "";
  }

  function paperIsTocField(field) {
    return /(?:^|\s)TOC(?:\s|\\|$)/i.test(paperFieldCode(field));
  }

  function paperIsPageField(field) {
    return /(?:^|\s)PAGE(?:\s|\\|$)/i.test(paperFieldCode(field));
  }

  function paperTocFieldRanges(tocItems, fields, diagnostics) {
    const ranges = [];
    const seen = new Set();
    const add = (range) => {
      if (!range || typeof range !== "object") {
        diagnostics.range_read_failure_count += 1;
        return;
      }
      const start = paperSafeNumber(range.Start);
      const end = paperSafeNumber(range.End);
      const hasParagraphCollection = Boolean(
        range.Paragraphs && typeof range.Paragraphs.Item === "function"
      );
      if (!hasParagraphCollection && (start == null || end == null)) {
        diagnostics.range_read_failure_count += 1;
        return;
      }
      const key = paperRangeKey(range);
      if (key && seen.has(key)) return;
      if (key) seen.add(key);
      ranges.push(range);
    };

    for (const toc of tocItems) {
      try { add(toc.Range); } catch (_) { diagnostics.range_read_failure_count += 1; }
    }
    for (const field of fields) {
      if (!paperIsTocField(field)) continue;
      try { add(field.Result || field.Range); } catch (_) { diagnostics.range_read_failure_count += 1; }
    }
    return ranges;
  }

  function paperTocState(document) {
    const diagnostics = { collection_read_failure_count: 0, range_read_failure_count: 0 };
    const tocCollection = document && document.TablesOfContents;
    const tocCount = paperCollectionCount(tocCollection, diagnostics);
    const tocItems = paperCollectionItems(tocCollection, diagnostics, tocCount);
    const fieldsCollection = document && document.Fields;
    const fieldCount = paperCollectionCount(fieldsCollection, diagnostics);
    const fields = paperCollectionItems(fieldsCollection, diagnostics, fieldCount);
    const tocFields = fields.filter(paperIsTocField);
    return {
      toc_present: tocCount > 0 || tocItems.length > 0 || tocFields.length > 0,
      ranges: paperTocFieldRanges(tocItems, fields, diagnostics),
      ...diagnostics,
    };
  }

  function paperParagraphsInRange(document, tocRange, diagnostics) {
    const paragraphs = [];
    const seen = new Set();
    const add = (paragraph) => {
      if (!paragraph || seen.has(paragraph)) return;
      seen.add(paragraph);
      paragraphs.push(paragraph);
    };
    try {
      for (const paragraph of paperCollectionItems(tocRange && tocRange.Paragraphs, diagnostics)) add(paragraph);
    } catch (_) {
      diagnostics.collection_read_failure_count += 1;
    }
    if (paragraphs.length) return paragraphs;

    const rangeStart = paperSafeNumber(tocRange && tocRange.Start);
    const rangeEnd = paperSafeNumber(tocRange && tocRange.End);
    if (rangeStart == null || rangeEnd == null) return paragraphs;
    for (const paragraph of paperCollectionItems(document && document.Paragraphs, diagnostics)) {
      const paragraphRange = paragraph && paragraph.Range;
      const start = paperSafeNumber(paragraphRange && paragraphRange.Start);
      const end = paperSafeNumber(paragraphRange && paragraphRange.End);
      if (start != null && end != null && start < rangeEnd && end > rangeStart) add(paragraph);
    }
    return paragraphs;
  }

  function paperStyleCandidates(style) {
    const candidates = [];
    for (const value of [style && style.style_id, style && style.style_name]) {
      if (value == null || !String(value).trim() || candidates.includes(String(value))) continue;
      candidates.push(String(value));
    }
    return candidates;
  }

  function paperParagraphHasStyle(paragraph, style) {
    const expected = paperStyleCandidates(style)
      .map(paperNormalizedStyleName)
      .filter(Boolean);
    if (!paragraph || !expected.length) return false;
    for (const candidate of [
      paragraph.Style,
      paragraph.style,
      paragraph.Range && paragraph.Range.Style
    ]) {
      if (expected.includes(paperNormalizedStyleName(candidate))) return true;
    }
    return false;
  }

  function paperApplyStyle(paragraph, style) {
    const candidates = paperStyleCandidates(style);
    if (!paragraph || !candidates.length) return 0;
    for (const candidate of candidates) {
      try {
        paragraph.Style = candidate;
        return 0;
      } catch (_) {}
      try {
        if (paragraph.Range) {
          paragraph.Range.Style = candidate;
          return 0;
        }
      } catch (_) {}
    }
    return 1;
  }

  function paperApplyFont(target, style, { pageNumber = false } = {}) {
    if (!target || !style) return 1;
    let font;
    try { font = target.Font; } catch (_) { font = null; }
    if (!font) return 1;
    const westernFont = style.hansi_font || style.ascii_font;
    const assignments = pageNumber
      ? [
        ["Name", westernFont],
        ["NameAscii", westernFont],
        ["NameFarEast", westernFont],
        ["NameOther", westernFont]
      ]
      : [
        ["NameFarEast", style.east_asia_font],
        ["NameAscii", style.ascii_font],
        ["NameOther", style.hansi_font || style.ascii_font]
      ];
    let failures = 0;
    for (const [property, value] of assignments) {
      if (value == null || value === "") continue;
      try { font[property] = value; } catch (_) { failures += 1; }
    }
    if (style.font_size_pt != null) {
      try { font.Size = Number(style.font_size_pt); } catch (_) { failures += 1; }
    }
    if (style.bold != null) {
      try { font.Bold = Boolean(style.bold); } catch (_) { failures += 1; }
    }
    return failures;
  }

  function paperApplyParagraphFormat(paragraph, style) {
    if (!paragraph || !style) return 1;
    let paragraphFormat;
    try {
      paragraphFormat = paragraph.Range && paragraph.Range.ParagraphFormat;
      if (!paragraphFormat) paragraphFormat = paragraph.ParagraphFormat;
    } catch (_) { paragraphFormat = null; }
    if (!paragraphFormat) return 1;
    let failures = 0;
    if (style.alignment && PAPER_PARAGRAPH_ALIGNMENT[style.alignment] != null) {
      try { paragraphFormat.Alignment = PAPER_PARAGRAPH_ALIGNMENT[style.alignment]; } catch (_) { failures += 1; }
    }
    if (style.line_spacing != null) {
      try {
        const size = Number(style.font_size_pt || 12);
        paragraphFormat.LineSpacingRule = style.line_spacing_mode === "multiple"
          ? PAPER_LINE_SPACING_MULTIPLE : PAPER_LINE_SPACING_EXACT;
        paragraphFormat.LineSpacing = style.line_spacing_mode === "multiple"
          ? Number(style.line_spacing) * size : Number(style.line_spacing);
      } catch (_) { failures += 1; }
    }
    for (const [property, value] of [
      ["SpaceBefore", style.space_before_pt],
      ["SpaceAfter", style.space_after_pt],
      ["LeftIndent", style.left_indent_pt],
      ["FirstLineIndent", style.first_line_indent_pt]
    ]) {
      if (value == null) continue;
      try { paragraphFormat[property] = Number(value); } catch (_) { failures += 1; }
    }
    return failures;
  }

  function paperApplyPageNumberFormat(paragraph, style, diagnostics) {
    if (!paragraph || !style) return { count: 0, failures: 0 };
    const range = paragraph.Range;
    let count = 0;
    let failures = 0;
    const fields = range && range.Fields;
    const fieldCount = paperCollectionCount(fields, diagnostics);
    for (const field of paperCollectionItems(fields, diagnostics, fieldCount)) {
      if (!paperIsPageField(field)) continue;
      let result = null;
      try { result = field.Result || field.Range; } catch (_) { result = null; }
      if (!result) { failures += 1; continue; }
      failures += paperApplyFont(result, style, { pageNumber: true });
      count += 1;
    }
    if (count) return { count, failures };

    let text = "";
    try { text = paperString(range && range.Text).replace(/[\r\n]+$/g, ""); } catch (_) {}
    const tabIndex = text.lastIndexOf("\t");
    if (tabIndex < 0) return { count: 0, failures };
    const start = paperSafeNumber(range && range.Start);
    if (start == null) return { count: 0, failures: failures + 1 };
    const pageText = text.slice(tabIndex + 1);
    if (!pageText || !/^[0-9IVXLCDM]+$/i.test(pageText)) return { count: 0, failures };
    const pageRange = paperRangeDuplicate(range);
    if (!pageRange || !paperSetRange(pageRange, start + tabIndex + 1, start + text.length)) {
      return { count: 0, failures: failures + 1 };
    }
    failures += paperApplyFont(pageRange, style, { pageNumber: true });
    return { count: 1, failures };
  }

  function paperApplyTocParagraph(paragraph, style, diagnostics) {
    let failures = paperApplyStyle(paragraph, style);
    failures += paperApplyParagraphFormat(paragraph, style);
    try {
      failures += paperApplyFont(paragraph.Range, style);
    } catch (_) {
      failures += 1;
    }
    const page = paperApplyPageNumberFormat(paragraph, style, diagnostics);
    return { failures: failures + page.failures, pageCount: page.count };
  }

  function paperFindTitleParagraphs(document, tocRanges, titleStyle, diagnostics) {
    const paragraphs = paperCollectionItems(document && document.Paragraphs, diagnostics);
    const firstTocStart = tocRanges.reduce((value, range) => {
      const start = paperSafeNumber(range && range.Start);
      return start == null ? value : Math.min(value, start);
    }, Number.POSITIVE_INFINITY);
    const result = [];
    for (const paragraph of paragraphs) {
      const start = paperSafeNumber(paragraph.Range && paragraph.Range.Start);
      const legacyTitle = (
        paperParagraphText(paragraph).trim() === "目录"
        && firstTocStart !== Number.POSITIVE_INFINITY
        && start != null
        && start < firstTocStart
      );
      if (paperParagraphHasStyle(paragraph, titleStyle) || legacyTitle) result.push(paragraph);
    }
    return result;
  }

  function paperTocContractAvailable(tocStyles) {
    if (!tocStyles || typeof tocStyles !== "object") return false;
    if (!tocStyles.title || typeof tocStyles.title !== "object") return false;
    if (!tocStyles.levels || typeof tocStyles.levels !== "object") return false;
    return ["1", "2", "3"].every(
      (level) => tocStyles.levels[level] && typeof tocStyles.levels[level] === "object"
    );
  }

  function formatPaperTocAfterFieldUpdate(document, tocStyles, requestContext) {
    const details = contextDetails(requestContext);
    const summary = {
      toc_present: false,
      contract_available: false,
      toc_result_located: false,
      formatted_entry_count: 0,
      unrecognized_entry_count: 0,
      complete: false,
      toc_title_count: 0,
      toc1_count: 0,
      toc2_count: 0,
      toc3_count: 0,
      toc_page_number_count: 0,
      format_failed_count: 0,
      collection_read_failure_count: 0,
      range_read_failure_count: 0
    };
    const tocState = paperTocState(document);
    summary.toc_present = tocState.toc_present;
    summary.toc_result_located = tocState.ranges.length > 0;
    summary.collection_read_failure_count = tocState.collection_read_failure_count;
    summary.range_read_failure_count = tocState.range_read_failure_count;
    summary.contract_available = paperTocContractAvailable(tocStyles);
    if (!summary.toc_present) {
      if (summary.collection_read_failure_count || summary.range_read_failure_count) {
        log("WARNING", "paper.toc.format_finalize.unresolved", "论文目录集合读取不完整，无法确认当前文档是否存在目录字段", {
          ...details,
          ...summary,
          error_code: "PAPER_TOC_FORMAT_FINALIZE_UNRESOLVED"
        });
        return summary;
      }
      summary.complete = true;
      log("INFO", "paper.toc.format_finalize.skipped", "当前文档不存在论文目录字段", {
        ...details,
        ...summary,
        error_code: ""
      });
      return summary;
    }
    if (!summary.contract_available) {
      log("WARNING", "paper.toc.format_finalize.unsupported", "论文目录格式 contract 不可用，保留 WPS 原有目录样式", {
        ...details,
        ...summary,
        error_code: "PAPER_TOC_FORMAT_CONTRACT_UNAVAILABLE"
      });
      return summary;
    }
    const tocRanges = tocState.ranges;
    if (!summary.toc_result_located) {
      log("WARNING", "paper.toc.format_finalize.unresolved", "论文目录字段结果范围无法定位，保留 WPS 兼容提示", {
        ...details,
        ...summary,
        error_code: "PAPER_TOC_FORMAT_FINALIZE_UNRESOLVED"
      });
      return summary;
    }
    const paragraphs = [];
    const seenParagraphs = new Set();
    for (const range of tocRanges) {
      for (const paragraph of paperParagraphsInRange(document, range, tocState)) {
        if (seenParagraphs.has(paragraph)) continue;
        seenParagraphs.add(paragraph);
        paragraphs.push(paragraph);
      }
    }
    const titleParagraphs = new Set(paperFindTitleParagraphs(document, tocRanges, tocStyles.title, tocState));
    for (const paragraph of titleParagraphs) {
      const result = paperApplyTocParagraph(paragraph, tocStyles.title, tocState);
      summary.toc_title_count += 1;
      summary.format_failed_count += result.failures;
    }
    for (const paragraph of paragraphs) {
      if (titleParagraphs.has(paragraph) || paperParagraphHasStyle(paragraph, tocStyles.title)) continue;
      if (!paperParagraphText(paragraph).trim()) continue;
      const level = paperTocParagraphLevel(paragraph);
      if (!level || !tocStyles.levels[String(level)]) {
        summary.unrecognized_entry_count += 1;
        continue;
      }
      const result = paperApplyTocParagraph(paragraph, tocStyles.levels[String(level)], tocState);
      summary[`toc${level}_count`] += 1;
      summary.toc_page_number_count += result.pageCount;
      summary.formatted_entry_count += 1;
      summary.format_failed_count += result.failures;
    }
    summary.collection_read_failure_count = tocState.collection_read_failure_count;
    summary.range_read_failure_count = tocState.range_read_failure_count;
    summary.complete = (
      summary.format_failed_count === 0
      && summary.unrecognized_entry_count === 0
      && summary.collection_read_failure_count === 0
      && summary.range_read_failure_count === 0
    );
    log(summary.complete ? "INFO" : "WARNING", "paper.toc.format_finalize.completed", "论文目录字段结果格式复核完成", {
      ...details,
      ...summary,
      error_code: summary.complete
        ? ""
        : summary.format_failed_count || summary.formatted_entry_count > 0
          ? "PAPER_TOC_FORMAT_FINALIZE_PARTIAL"
          : "PAPER_TOC_FORMAT_FINALIZE_UNRESOLVED"
    });
    return summary;
  }

  function savePaperFields(document, requestContext) {
    const details = contextDetails(requestContext);
    if (!document || typeof document.Save !== "function") {
      log("WARNING", "paper.fields.save.unsupported", "当前 WPS 不支持保存论文目录格式结果", {
        ...details, error_code: "PAPER_FIELDS_SAVE_UNSUPPORTED"
      });
      return false;
    }
    try {
      document.Save();
      log("INFO", "paper.fields.save.completed", "论文目录格式结果保存完成", details);
      return true;
    } catch (error) {
      log("WARNING", "paper.fields.save.failed", "论文目录格式结果保存失败，请在 WPS 中手动保存文档", {
        ...details,
        error_code: "PAPER_FIELDS_SAVE_FAILED",
        error_type: error && error.name ? error.name : "Error"
      });
      return false;
    }
  }

  function updatePaperFields(document, requestContext) {
    const details = contextDetails(requestContext);
    const fieldCollections = [];
    if (document && document.Fields && typeof document.Fields.Update === "function") {
      fieldCollections.push(document.Fields);
    }
    const sections = document && document.Sections;
    if (sections && typeof sections.Item === "function") {
      const sectionCount = Number(sections.Count || 0);
      for (let sectionIndex = 1; sectionIndex <= sectionCount; sectionIndex += 1) {
        const section = sections.Item(sectionIndex);
        for (const collectionName of ["Headers", "Footers"]) {
          const collection = section && section[collectionName];
          if (!collection || typeof collection.Item !== "function") continue;
          for (const headerFooterIndex of [1, 2, 3]) {
            const headerFooter = collection.Item(headerFooterIndex);
            if (headerFooter && headerFooter.Exists === false) continue;
            const range = headerFooter && headerFooter.Range;
            const fields = range && range.Fields;
            if (fields && typeof fields.Update === "function") fieldCollections.push(fields);
          }
        }
      }
    }
    if (!fieldCollections.length) {
      log("WARNING", "paper.fields.update.unsupported", "当前 WPS 不支持自动更新论文目录和页码字段", {
        ...details,
        error_code: "PAPER_FIELDS_UPDATE_UNSUPPORTED"
      });
      return false;
    }
    log("INFO", "paper.fields.update.start", "开始更新论文目录和页码字段", details);
    try {
      for (const fields of fieldCollections) {
        const firstErrorIndex = Number(fields.Update());
        if (!Number.isFinite(firstErrorIndex) || firstErrorIndex !== 0) {
          throw new Error("PAPER_FIELDS_UPDATE_FAILED");
        }
      }
      log("INFO", "paper.fields.update.completed", "论文目录和页码字段更新完成", details);
      return true;
    } catch (error) {
      log("WARNING", "paper.fields.update.failed", "论文目录和页码字段未自动更新，请在 WPS 中手动更新目录", {
        ...details,
        error_code: "PAPER_FIELDS_UPDATE_FAILED",
        error_type: error && error.name ? error.name : "Error"
      });
      return false;
    }
  }

  function paperWarningsAfterFieldUpdate(prepared, fieldsUpdated) {
    const warnings = Array.isArray(prepared.compatibility_warnings)
      ? prepared.compatibility_warnings.slice()
      : [];
    if (!fieldsUpdated) return warnings;
    return warnings.filter((warning) => warning !== "PAPER_FIELDS_DEFERRED_TO_WPS");
  }

  let letterheadInspection = null;

  function bindLetterhead(context) {
    const generation = hostGeneration, owner = globalObject.DocxToolHostRuntime;
    const key = normalizePath(context.path), windowId = app.ActiveWindow?.Hwnd;
    const writer = globalObject.DocxToolNativeLetterhead;
    if (!writer) throw new Error("WPS_LETTERHEAD_NATIVE_UNAVAILABLE");
    function assertCurrent() {
      if (owner !== globalObject.DocxToolHostRuntime || generation !== hostGeneration ||
          !app.ActiveDocument || normalizePath(previewDocumentKey()) !== key ||
          (windowId != null && app.ActiveWindow?.Hwnd !== windowId)) {
        throw new Error("WPS_LETTERHEAD_DOCUMENT_CHANGED");
      }
    }
    assertCurrent();
    return { writer, generation, windowId, assertCurrent };
  }

  const sameLetterheadXml = (a, b) => a === b || globalObject.DocxToolNativeFormatter?.sameSnapshot?.(a, b) === true;

  function letterheadApi(requestContext, action, data = {}) {
    return api("/v1/letterhead/native/" + action, {
      host_generation: hostGeneration, host_context_id: hostContextId, ...data
    }, undefined, requestContext);
  }

  async function releaseLetterhead(requestContext) {
    try {
      await letterheadApi(requestContext, "release");
    } catch (error) {
      // Terminal state and host replacement also dispose the Control lease.
      // Never replay an already completed document write on cleanup failure.
      log("WARNING", "letterhead.native.release.failed", "版头片段清理回执未收到，交由请求终态回收", {
        ...contextDetails(requestContext), stage: "release", error_code: stableErrorCode(error, "WPS_CONTROL_REQUEST_FAILED")
      });
    }
  }

  async function runInspectLetterhead(requestContext, context) {
    const { generation, windowId, assertCurrent } = bindLetterhead(context);
    letterheadInspection = null;
    const startedAt = Date.now();
    const send = (action, data) => letterheadApi(requestContext, action, data);
    try {
      // The first serialization can populate WPS's font table. Bind to the
      // stabilized live package, never to a previously saved version.
      const first = previewDocumentXml(), next = previewDocumentXml();
      const xml = sameLetterheadXml(first, next) ? first : next;
      const ref = { document_identity: context.identity, document_revision: await sha256(xml) };
      assertCurrent();
      const upload = await uploadDocumentSnapshot("snapshot", xml, ref, send, assertCurrent);
      assertCurrent();
      const result = await send("inspect", upload);
      assertCurrent();
      if (!sameLetterheadXml(xml, previewDocumentXml())) throw new Error("WPS_LETTERHEAD_DOCUMENT_CHANGED");
      letterheadInspection = { ...ref, generation, windowId, request: requestId(requestContext), exists: result.exists };
      writeState({
        status: "PASS", stage: "letterhead_inspected",
        message: result.exists ? "已读取当前文档版头。" : "当前文档尚未检测到版头。",
        error_code: "", letterhead_inspection: result
      });
      log("INFO", "letterhead.inspect.completed", "已从当前文档只读检查版头", {
        ...contextDetails(requestContext), command: "inspect_letterhead", stage: "snapshot",
        status: result.status || "none", replaceable: result.replaceable === true,
        chunk_count: upload.chunk_count, duration_ms: Date.now() - startedAt
      });
      return result;
    } catch (error) {
      await releaseLetterhead(requestContext);
      throw error;
    }
  }

  async function runAddLetterhead(requestContext, context) {
    const startedAt = Date.now();
    let stage = "prepare";
    try {
      const { writer, generation, windowId, assertCurrent } = bindLetterhead(context);
      writer.editable(activeDocument());
      if (!letterheadInspection && requestContext.source !== "ribbon" && !requestContext.letterhead?.replace_existing) {
        await runInspectLetterhead(requestContext, context);
      }
      const inspected = letterheadInspection;
      letterheadInspection = null;
      if (!inspected || inspected.generation !== generation || inspected.windowId !== windowId ||
          inspected.document_identity !== context.identity ||
          (requestContext.source === "ribbon" && inspected.request !== requestId(requestContext))) {
        throw new Error("WPS_LETTERHEAD_DOCUMENT_CHANGED");
      }
      const confirmed = requestContext.letterhead?.replace_existing === true;
      if (inspected.exists && !confirmed) throw new Error("WPS_LETTERHEAD_ALREADY_EXISTS");
      assertCurrent();
      const original = previewDocumentXml();
      const ref = { document_identity: context.identity, document_revision: await sha256(original) };
      if (ref.document_revision !== inspected.document_revision) throw new Error("WPS_LETTERHEAD_DOCUMENT_CHANGED");
      assertCurrent();
      writeState({ status: "RUNNING", stage: "letterhead_prepare", message: "正在生成版头…", error_code: "" });
      const plan = await letterheadApi(requestContext, "prepare", ref);
      assertCurrent();
      if (plan.document_identity !== ref.document_identity || plan.document_revision !== ref.document_revision) {
        throw new Error("WPS_LETTERHEAD_DOCUMENT_CHANGED");
      }
      const trace = (checkpoint) => {
        stage = checkpoint;
        log("INFO", "letterhead.native.stage", "版头原位处理阶段", {
          ...contextDetails(requestContext), stage, command: "add_letterhead", host_generation: generation,
          duration_ms: Date.now() - startedAt
        });
      };
      trace("preflight");
      const result = writer.apply({ document: activeDocument(), plan, confirmed, assertCurrent,
        readXml: previewDocumentXml, original, sameSnapshot: sameLetterheadXml, trace });
      const separatorUnverified = result.separator_color_verified === false;
      const completion = result.replaced ? "版头已原位替换" : "版头已原位添加";
      writeState({
        status: "PASS", stage: "letterhead_completed",
        message: separatorUnverified ? completion + "，但当前 WPS 未能确认分隔线颜色。" : completion + "。",
        error_code: "", operation_id: "", letterhead_inspection: null, recognition: null, recognition_rows: []
      });
      log(separatorUnverified ? "WARNING" : "INFO", "letterhead.add.completed",
        separatorUnverified ? "版头已原位写入，未能确认分隔线颜色；未保存文档" : "版头原位写入和回读已完成，未保存文档", {
        ...contextDetails(requestContext), ...result, readback_ok: result.verified, command: "add_letterhead", stage: "completed",
        separator_style: plan.separator_style, duration_ms: Date.now() - startedAt, save_called: false
      });
    } catch (error) {
      log("ERROR", "letterhead.native.failed", "版头原位处理失败", {
        ...contextDetails(requestContext), command: "add_letterhead", stage, duration_ms: Date.now() - startedAt,
        error_code: stableErrorCode(error, "WPS_LETTERHEAD_ADD_FAILED"), error_type: error?.name || "Error",
        rollback_snapshot_matches: error?.rolledBack === true, save_called: false
      });
      throw error;
    } finally {
      await releaseLetterhead(requestContext);
    }
  }

  function documentFormat(path) {
    const lower = String(path || "").toLowerCase();
    if (lower.endsWith(".docx")) return "docx";
    if (lower.endsWith(".doc")) return "doc";
    if (lower.endsWith(".wps")) return "wps";
    throw new Error("WPS_DOCUMENT_FORMAT_UNSUPPORTED");
  }

  async function ensureDocxForCommand(requestContext, command) {
    const document = activeDocument();
    const startedAt = Date.now();
    log("INFO", "document.format.detect.start", "开始检测当前文档格式", {
      ...contextDetails(requestContext), command
    });
    if (command === "inspect_letterhead" || command === "add_letterhead") {
      return { path: previewDocumentKey(document) };
    }
    if (command === "preview" && (requestContext?.source === "ribbon" || document.Saved !== true)) {
      const path = previewDocumentKey(document);
      const draft = !/[\\/]/.test(path);
      const sourceFormat = draft ? "unsaved" : documentFormat(path);
      const livePreview = document.Saved !== true || sourceFormat !== "docx";
      log("INFO", "document.format.detected", "已确定当前文档的预览来源", {
        ...contextDetails(requestContext), command, source_format: sourceFormat,
        stage: livePreview ? "snapshot" : "saved_document", duration_ms: Date.now() - startedAt
      });
      return { path, livePreview };
    }
    if ((command === "paper_preview" || command === "paper_apply") && requestContext.paper_profile_id) {
      // Reject stale selections before Save or preview cleanup. Control rechecks at analyze/prepare.
      const sourceKey = normalizePath(previewDocumentKey(document));
      const generation = hostGeneration;
      const profileId = requestContext.paper_profile_id;
      const { profile } = await api(
        `/v1/paper/profiles/detail?profile_id=${encodeURIComponent(profileId)}`, null, "GET", requestContext
      );
      if (profile?.profile_id !== profileId || profile.revision !== (requestContext.paper_profile_revision ?? 0)) {
        log("WARNING", "paper.profile.changed", "论文模板版本已变化，未保存文档或清理原预览", {
          ...contextDetails(requestContext), command, stage: "paper_profile_preflight", error_code: "PAPER_PROFILE_CHANGED"
        });
        throw new Error("PAPER_PROFILE_CHANGED");
      }
      if (generation !== hostGeneration || normalizePath(previewDocumentKey()) !== sourceKey) {
        throw new Error(command === "paper_apply" ? "WPS_DOCUMENT_CHANGED_DURING_FORMAT" : "PREVIEW_DOCUMENT_CHANGED");
      }
    }
    const readOnlyPreflight = (
      command === "preview"
      || command === "paper_preview"
      || command === "paper_clear_preview"
    );
    const sourcePath = command === "apply" ? savedDocumentPath() : readOnlyPreflight
      ? readOnlyCommandDocumentPath(requestContext, command)
      : await saveActiveDocument(
          requestContext,
          "document_format_preflight",
          false
        );
    const sourceFormat = documentFormat(sourcePath);
    log("INFO", "document.format.detected", "当前文档格式检测完成", {
      ...contextDetails(requestContext), command, source_format: sourceFormat,
      target_format: command === "apply" ? sourceFormat : "docx", duration_ms: Date.now() - startedAt
    });
    if (sourceFormat !== "docx" && String(command || "").startsWith("paper_")) {
      throw new Error("WPS_DOCUMENT_NOT_DOCX");
    }
    if (sourceFormat === "docx" || command === "apply") {
      return {
        path: sourcePath,
        sourcePath,
        targetPath: sourcePath,
        sourceFormat,
        upgraded: false
      };
    }

    let stage = "snapshot";
    let operationId = "";
    let committed = false;
    let bridgeDocument = null;
    let bridgePath = "";
    let targetPath = sourcePath;
    try {
      if (typeof document.SaveAs2 !== "function") throw new Error("WPS_FORMAT_BRIDGE_SAVE_UNSUPPORTED");
      if (typeof document.Close !== "function") throw new Error("WPS_FORMAT_BRIDGE_CLOSE_UNSUPPORTED");
      if (!app.Documents || typeof app.Documents.Open !== "function") throw new Error("WPS_DOCUMENT_OPEN_UNSUPPORTED");
      if (!app.FileSystem || typeof app.FileSystem.unlinkSync !== "function") throw new Error("WPS_FORMAT_BRIDGE_DELETE_UNSUPPORTED");
      writeState({
        status: "RUNNING", stage: "document_upgrade",
        message: "正在将旧格式静默升级为 DOCX…", error_code: ""
      });
      log("INFO", "document.upgrade.start", "旧格式文档静默升级开始", {
        ...contextDetails(requestContext), command, source_format: sourceFormat,
        target_format: "docx"
      });
      const before = await legacyConversionSnapshot(requestContext);
      stage = "reserve";
      const reserved = await api(
        "/v1/format/upgrade/reserve",
        { source_path: sourcePath, command },
        undefined,
        requestContext
      );
      operationId = reserved.operation_id;
      bridgePath = reserved.conversion_path;
      targetPath = reserved.target_path;
      log("INFO", "document.upgrade.reserved", "旧格式升级事务已预留", {
        ...contextDetails(requestContext), command,
        operation_id_short: operationId.slice(0, 12),
        source_format: sourceFormat, target_format: "docx"
      });
      stage = "save_as";
      log("INFO", "document.upgrade.save_as.start", "开始调用 WPS 转换旧格式文档", {
        ...contextDetails(requestContext), command,
        operation_id_short: operationId.slice(0, 12),
        source_format: sourceFormat, target_format: "docx"
      });
      try {
        document.SaveAs2(bridgePath, DOCX_SAVE_FORMAT);
      } catch (error) {
        log("ERROR", "document.upgrade.save_as.failed", "WPS 旧格式转换调用失败", {
          ...contextDetails(requestContext), command,
          operation_id_short: operationId.slice(0, 12),
          error_code: "WPS_LEGACY_CONVERSION_FAILED",
          error_type: error && error.name ? error.name : "Error"
        });
        throw new Error("WPS_LEGACY_CONVERSION_FAILED");
      }
      if (sourceIsActive(bridgePath)) bridgeDocument = document;
      await waitForActiveDocument(bridgePath, requestContext, "document_upgrade_activate");
      bridgeDocument = document;
      log("INFO", "document.upgrade.save_as.completed", "WPS 旧格式转换完成", {
        ...contextDetails(requestContext), command,
        operation_id_short: operationId.slice(0, 12),
        source_format: sourceFormat, target_format: "docx"
      });
      stage = "verify";
      log("INFO", "document.upgrade.verify.start", "开始校验旧格式转换内容", {
        ...contextDetails(requestContext), command,
        operation_id_short: operationId.slice(0, 12)
      });
      const after = await legacyConversionSnapshot(requestContext);
      verifyLegacyConversion(before, after, requestContext);
      stage = "prepare_converted";
      log("INFO", "document.upgrade.publish.start", "开始发布升级后的 DOCX", {
        ...contextDetails(requestContext), command,
        operation_id_short: operationId.slice(0, 12)
      });
      await api(
        "/v1/format/upgrade/prepare-converted",
        { operation_id: operationId },
        undefined,
        requestContext
      );
      stage = "commit";
      await api(
        "/v1/format/commit",
        { operation_id: operationId },
        undefined,
        requestContext
      );
      committed = true;
      log("INFO", "document.upgrade.publish.completed", "升级后的 DOCX 已发布", {
        ...contextDetails(requestContext), command,
        operation_id_short: operationId.slice(0, 12)
      });
      stage = "reopen";
      log("INFO", "document.upgrade.reopen.start", "开始打开升级后的 DOCX", {
        ...contextDetails(requestContext), command,
        operation_id_short: operationId.slice(0, 12)
      });
      try {
        app.Documents.Open(targetPath);
      } catch (error) {
        log("ERROR", "document.upgrade.reopen.failed", "升级后的 DOCX 打开失败", {
          ...contextDetails(requestContext), command,
          operation_id_short: operationId.slice(0, 12),
          error_code: "WPS_DOCUMENT_OPEN_FAILED",
          error_type: error && error.name ? error.name : "Error"
        });
        throw new Error("WPS_DOCUMENT_OPEN_FAILED");
      }
      await waitForActiveDocument(targetPath, requestContext, "document_upgrade_reopen");
      log("INFO", "document.upgrade.reopen.completed", "升级后的 DOCX 已打开", {
        ...contextDetails(requestContext), command,
        operation_id_short: operationId.slice(0, 12)
      });
      stage = "bridge_cleanup";
      cleanupFormatBridge(bridgeDocument, bridgePath, requestContext);
      bridgeDocument = null;
      bridgePath = "";
      stage = "finalize";
      await api(
        "/v1/format/finalize",
        { operation_id: operationId },
        undefined,
        requestContext
      );
      log("INFO", "document.upgrade.completed", "旧格式文档静默升级完成", {
        ...contextDetails(requestContext), command,
        operation_id_short: operationId.slice(0, 12),
        source_format: sourceFormat, target_format: "docx",
        duration_ms: Date.now() - startedAt
      });
      return {
        path: targetPath,
        sourcePath: targetPath,
        targetPath,
        sourceFormat,
        upgraded: true
      };
    } catch (error) {
      const errorCode = stableErrorCode(error, "WPS_DOCUMENT_UPGRADE_FAILED");
      log("ERROR", "document.upgrade.failed", "旧格式文档静默升级失败", {
        ...contextDetails(requestContext), command, stage,
        error_code: errorCode,
        error_type: error && error.name ? error.name : "Error",
        duration_ms: Date.now() - startedAt
      });
      try {
        await recoverFormat(
          operationId,
          sourcePath,
          targetPath,
          committed,
          bridgeDocument,
          bridgePath,
          requestContext
        );
      } catch (recoveryError) {
        const recoveryCode = stableErrorCode(
          recoveryError,
          "WPS_FORMAT_RECOVERY_REQUIRED"
        );
        log("ERROR", "document.upgrade.rollback.failed", "旧格式升级回滚失败", {
          ...contextDetails(requestContext), command,
          primary_error_code: errorCode,
          error_code: recoveryCode,
          error_type: recoveryError && recoveryError.name ? recoveryError.name : "Error"
        });
        throw new Error(recoveryCode);
      }
      log("WARNING", "document.upgrade.rollback.completed", "旧格式升级失败后已恢复原文档", {
        ...contextDetails(requestContext), command, error_code: errorCode
      });
      throw new Error(errorCode);
    }
  }

  const FORMAT_DIAGNOSTIC_STAGES = Object.freeze({
    preview_clear: "prepare", transaction_prepare: "prepare", bridge_save: "prepare",
    paper_comments_clear: "prepare", paper_prepare: "prepare", preflight: "prepare",
    commit: "commit", document_reopen: "reopen", paper_fields_update: "finalize",
    bridge_cleanup: "finalize", finalize: "finalize"
  });

  function formatFailure(code, stage, cause, recovery, sourceFormat) {
    const error = new Error(code);
    error.formatDiagnostic = {
      stage: FORMAT_DIAGNOSTIC_STAGES[stage], error_type: cause?.name,
      recovery, source_format: sourceFormat
    };
    return error;
  }

  // Control caps the decoded chunk at 2 MiB and the whole HTTP JSON body
  // at 16 MiB (server.py MAX_BODY_BYTES). Even worst-case JSON escaping
  // (6 bytes per ASCII control) leaves room for the bounded reference.
  // Keep ordered chunks and authorization without reducing the payload cap.
  const NATIVE_SNAPSHOT_CHUNK_BYTES = 2 * 1024 * 1024;
  const NATIVE_SNAPSHOT_MAX_UNITS = 64 * 1024 * 1024;

  function nativeDocumentXml(document) {
    const xml = document.WordOpenXML;
    if (typeof xml !== "string" || !xml.trim()) throw new Error("WPS_NATIVE_SNAPSHOT_UNAVAILABLE");
    if (xml.length > NATIVE_SNAPSHOT_MAX_UNITS) throw new Error("WPS_NATIVE_SNAPSHOT_TOO_LARGE");
    return xml;
  }

  function snapshotChunkEnd(xml, start, maxBytes=NATIVE_SNAPSHOT_CHUNK_BYTES) {
    let end = start, bytes = 0;
    while (end < xml.length) {
      const code = xml.charCodeAt(end);
      const next = xml.charCodeAt(end + 1);
      const pair = code >= 0xD800 && code <= 0xDBFF && next >= 0xDC00 && next <= 0xDFFF;
      const width = pair ? 4 : code <= 0x7F ? 1 : code <= 0x7FF ? 2 : 3;
      if (bytes + width > maxBytes) break;
      bytes += width;
      end += pair ? 2 : 1;
    }
    return end;
  }

  async function uploadDocumentSnapshot(action, xml, ref, call, checkTarget, inlineFirst = false, options = {}) {
    if (xml.length > NATIVE_SNAPSHOT_MAX_UNITS) throw new Error("WPS_NATIVE_SNAPSHOT_TOO_LARGE");
    const firstEnd = inlineFirst && xml.length ? snapshotChunkEnd(xml, 0, options.chunkBytes) : 0;
    if (firstEnd) checkTarget();
    const started = await call(action + "-start", firstEnd ? { ...ref, first_chunk: xml.slice(0, firstEnd) } : ref);
    if(typeof options.onStarted==="function")options.onStarted(started.snapshot_id);
    let index = 0, start = 0;
    if (firstEnd && started.received_chunks !== undefined) {
      if (started.received_chunks !== 1 && started.received_chunks !== 0) {
        throw new Error("WPS_NATIVE_SNAPSHOT_CHUNK_INVALID");
      }
      if (started.received_chunks === 1) {
        index = 1;
        start = firstEnd;
      }
    }
    for (; start < xml.length;) {
      checkTarget();
      const end = snapshotChunkEnd(xml, start, options.chunkBytes);
      await call(action + "-chunk", { ...ref, snapshot_id: started.snapshot_id, index, text: xml.slice(start, end) });
      index += 1;
      start = end;
    }
    return { snapshot_id: started.snapshot_id, chunk_count: index };
  }

  const NATIVE_SNAPSHOT_PARTS = Object.freeze({
    "/word/document.xml": "body",
    "/word/settings.xml": "settings",
    "/word/fontTable.xml": "fonts",
    "/word/styles.xml": "styles",
    "/word/numbering.xml": "numbering",
    "/word/_rels/document.xml.rels": "document_relationships",
    "/docProps/core.xml": "core_metadata",
    "/docProps/app.xml": "app_metadata"
  });

  function nativeSnapshotDifference(expected, actual) {
    let i = 0;
    const end = Math.min(expected.length, actual.length);
    while (i < end && expected.charCodeAt(i) === actual.charCodeAt(i)) i++;
    const classify = (xml) => {
      const start = xml.lastIndexOf("<pkg:part ", i);
      if (start < 0) return "package";
      if (xml.lastIndexOf("</pkg:part>", i) > start) return "package";
      const header = xml.slice(start, start + 256);
      const part = /\bpkg:name=["']([^"']+)["']/.exec(header)?.[1];
      return Object.hasOwn(NATIVE_SNAPSHOT_PARTS, part) ? NATIVE_SNAPSHOT_PARTS[part] : "other";
    };
    return {
      expected_part: classify(expected), observed_part: classify(actual),
      expected_length: expected.length, actual_length: actual.length, offset_utf16: i
    };
  }

  // The Ribbon owns these two subscriptions only for this request. Synchronous
  // setters can notify us too, so observe the gaps in which WPS can accept edits.
  function watchFormatEdits(document, requestContext) {
    let api;
    const registered = [];
    const guard = { changed: false, writing: false, close() {
      for (const name of registered.splice(0)) {
        try {
          if (api.RemoveApiEventListener(name) === false) throw new Error("WPS_NATIVE_PROPERTY_UNAVAILABLE");
        }
        catch (error) {
          log("WARNING", "format.native.edit_watch.failed", "排版结束后未能注销 WPS 编辑通知", {
            ...contextDetails(requestContext), stage: "unsubscribe", property_name: name, error_type: error?.name || "Error"
          });
        }
      }
    }};
    const path = normalizePath(document.FullName);
    const observe = (event, source) => {
      if (guard.writing || guard.changed) return;
      try {
        const name = (event === "ContentChange" ? source : source?.Document)?.FullName;
        if (name && normalizePath(name) !== path) return;
      } catch (_) { /* An unreadable event cannot prove the document was untouched. */ }
      guard.changed = event;
    };
    let eventName = "ApiEvent";
    try {
      api = app.ApiEvent;
      if (typeof api?.AddApiEventListener !== "function" || typeof api.RemoveApiEventListener !== "function") {
        throw new Error("WPS_NATIVE_PROPERTY_UNAVAILABLE");
      }
      for (const name of ["ContentChange", "SelectionAfterStyleChange"]) {
        eventName = name;
        const listener = (source) => observe(name, source);
        if (api.AddApiEventListener(name, listener) === false) throw new Error("WPS_NATIVE_PROPERTY_UNAVAILABLE");
        registered.push(name);
      }
      return guard;
    } catch (error) {
      guard.close();
      log("WARNING", "format.native.edit_watch.failed", "WPS 编辑通知不可用，本次保留快照核验", {
        ...contextDetails(requestContext), stage: "subscribe", property_name: eventName, error_type: error?.name || "Error"
      });
      return null;
    }
  }

  function presentationWindow() {
    const hwnd = Number(app.ActiveWindow?.Hwnd);
    return Number.isInteger(hwnd) ? hwnd >>> 0 : 0;
  }

  // Model application and on-screen presentation are different. Run the
  // final repaint outside the undo/rollback protocol, after WPS readback.
  async function presentAppliedRibbonFormat(request, isCurrent) {
    const start = Date.now();
    let stage = "target_changed";
    try {
      const hwnd = request.format_window;
      if (!hwnd || !isCurrent() || presentationWindow() !== hwnd) return 0;
      await sleep(0);
      if (!isCurrent() || presentationWindow() !== hwnd) return 0;
      stage = "screen_refresh_unavailable";
      if (typeof app.ScreenRefresh !== "function" && typeof app.ScreenRefresh !== "unknown") return 0;
      // ScreenRefresh may turn updates off again. The interactive command
      // leaves normal WPS screen updating enabled (not the silent path).
      const enableUpdating = () => {
        const updates = app.ScreenUpdating;
        if (updates !== true && updates !== -1) app.ScreenUpdating = true;
      };
      try { enableUpdating(); app.ScreenRefresh(); }
      finally { enableUpdating(); }
      stage = "screen_refresh_returned";
      await sleep(0);
      if (!isCurrent() || presentationWindow() !== hwnd) {
        stage = "target_changed";
        return 0;
      }
      return hwnd;
    } catch (_) {
      stage = "screen_refresh_failed";
      return 0;
    } finally {
      log(stage === "screen_refresh_failed" || stage === "screen_refresh_unavailable" ? "WARNING" : "DEBUG",
        "format.native.final_refresh", "已检查 WPS 最终画面刷新，不改变原位排版回执", {
          request_id: requestId(request), stage, duration_ms: Date.now() - start
        });
    }
  }

  async function runNativeFormat(requestContext, documentContext, retried = false, pinnedFormatter) {
    const requestStarted = Date.now();
    const runtimeOwner = globalObject.DocxToolHostRuntime;
    let formatter = pinnedFormatter || globalObject.DocxToolNativeFormatter;
    const document = activeDocument();
    const sourcePath = documentContext.sourcePath;
    const generation = hostGeneration;
    let initialXml;
    let postWriteXml = null;
    let operationId = "";
    const run = activeRibbonFormat?.request === requestContext ? activeRibbonFormat : null;
    const checkpointEntries = [];
    const flushCheckpoints = () => {
      if (checkpointEntries.length) postHostLog({ entries: checkpointEntries.splice(0) }, requestId(requestContext));
    };
    function checkCancellation() {
      if (run?.cancelled) throw new Error("WPS_NATIVE_FORMAT_CANCELLED");
    }
    function finishCancellablePhase() {
      if (run && run.accepting) { run.accepting = false; invalidateRibbon(); }
    }
    let liveApplied = false;
    let commandRollbackBinding = null;
    let writeStarted = false;
    let nativeStage = "preflight";
    let progressStatusAvailable = true;
    let lastProgressMessage = "";
    function reportProgressMessage(message) {
      if (!progressStatusAvailable || run?.cancelled || message === lastProgressMessage) return;
      lastProgressMessage = message;
      progressStatusAvailable = setRibbonStatus(message, requestContext, false);
      if (!progressStatusAvailable) log("WARNING", "format.native.progress.unavailable",
        "WPS 状态栏无法显示排版进度，继续执行原位写入", {
          ...contextDetails(requestContext), stage: "host_apply", error_code: "WPS_STATUS_BAR_PROGRESS_UNAVAILABLE"
        });
    }
    const documentChanged = (reason, checkpoint, details = {}) => {
      log("ERROR", "format.native.binding_changed", "文档绑定核验未通过，已停止该次排版", {
        ...contextDetails(requestContext), stage: nativeStage, checkpoint, reason,
        operation_id_short: operationId.slice(0, 12), ...details
      });
      throw new Error("WPS_DOCUMENT_CHANGED_DURING_FORMAT");
    };
    // The command consumer is busy until apply returns. A replacement Host in
    // another JS context can therefore invalidate us without changing our globals.
    let hostInvalidated = false, watching = false, revision = 0;
    const watchController = run && typeof AbortController === "function" ? new AbortController() : null;
    const assertTarget = (checkpoint = nativeStage) => {
      if (hostInvalidated || generation !== hostGeneration || globalObject.DocxToolHostRuntime !== runtimeOwner) {
        documentChanged("host_generation_changed", checkpoint);
      }
      if (!bridgeReady) documentChanged("bridge_not_ready", checkpoint);
      if (normalizePath(activeDocument().FullName) !== normalizePath(sourcePath)) {
        documentChanged("active_document_changed", checkpoint);
      }
    };
    const checkGeneration = async (watch) => {
      const started = Date.now();
      const controller = watch ? watchController : typeof AbortController === "function" ? new AbortController() : null;
      const pending = bridgeApi("/v1/bridge/state/wait", {
        after_revision: watch ? revision : 0, host_generation: generation, timeout_seconds: watch ? 25 : 0
      }, requestContext, controller?.signal);
      // Only bound the zero-wait safety check. Never race a document mutation or a live commit.
      let timer, state;
      try {
        state = watch || typeof clearTimeout !== "function" ? await pending : await Promise.race([pending, new Promise((_, reject) => {
          timer = setTimeout(() => {
            reject(new Error("WPS_BRIDGE_REQUEST_FAILED"));
            controller?.abort();
            log("WARNING", "format.native.generation.timeout", "宿主代次核验超时，已停止后续写入", {
              ...contextDetails(requestContext), stage: nativeStage, operation_id_short: operationId.slice(0, 12),
              error_code: "WPS_BRIDGE_REQUEST_FAILED", duration_ms: Date.now() - started
            });
          }, 10000);
        })]);
      } finally {
        if (timer !== undefined && typeof clearTimeout === "function") clearTimeout(timer);
      }
      if (state.host_generation !== generation || state.generation_changed) hostInvalidated = true;
      revision = state.state_revision;
    };
    const watchGeneration = () => {
      if (watching || hostInvalidated || watchController?.signal.aborted) return;
      watching = true;
      // One long poll, renewed on the next batch when necessary. Never wait on
      // a network round trip per character or start an independent polling loop.
      void checkGeneration(true).catch(() => {
        if (!watchController?.signal.aborted) hostInvalidated = true;
      }).finally(() => { watching = false; });
    };
    let snapshotTrial = false, editGuard = null, snapshotReads = 0, snapshotMs = 0;
    const clock = typeof globalObject.performance?.now === "function" ? () => globalObject.performance.now() : Date.now;
    const timings = { capture_rows_ms: 0, capture_xml_ms: 0, snapshot_upload_ms: 0, prepare_ms: 0,
      host_apply_ms: 0, structure_verify_ms: 0, commit_ms: 0, presentation_ms: 0, packet_compile_ms: 0 };
    const elapsed = (started) => Math.max(0, clock() - started);
    const readSnapshot = (target) => {
      const start = clock();
      snapshotReads++;
      try {
        const xml = nativeDocumentXml(target);
        return snapshotTrial ? formatter.normalizeTrialSnapshot(xml) : xml;
      } finally { snapshotMs += clock() - start; }
    };
    // Keep binding to the exact uploaded bytes. Only the pinned writer owns the
    // narrow, proven WPS table-margin serialization equivalence.
    const sameSnapshot = (a, b) => a === b ||
      (typeof formatter?.sameSnapshot === "function" && formatter.sameSnapshot(a, b));
    const assertCurrent = ({ phase, requireRevision, writerChecksSnapshot } = {}) => {
      assertTarget(phase);
      if (phase === "preflight_resume") return true;
      if (run && phase === "between_batches") watchGeneration();
      if (run && phase === "before_rollback") {
        return checkGeneration(false).then(() => { assertTarget(phase); return true; });
      }
      // The writer owns the edit guard and rollback checks in these phases.
      if (phase === "after_save" || phase === "between_batches" || phase === "before_rollback") return true;
      const expected = requireRevision ? initialXml : postWriteXml;
      if (!editGuard && !(run && writerChecksSnapshot && phase === "before_write") && expected != null) {
        const actual = readSnapshot(activeDocument());
        if (!sameSnapshot(expected, actual)) {
          documentChanged(requireRevision ? "source_snapshot_changed" : "proposed_snapshot_changed",
            phase || nativeStage, nativeSnapshotDifference(expected, actual));
        }
      }
      if (run && phase === "before_write") {
        return checkGeneration(false).then(() => { assertTarget(phase); watchGeneration(); return true; });
      }
      return true;
    };
    const headers = { host_generation: generation, host_context_id: hostContextId };
    const call = (action, data = {}) => api("/v1/format/native/" + action,
      Object.assign({}, headers, data), undefined, requestContext);
    const uploadSnapshot = (action, xml, ref) => uploadDocumentSnapshot(action, xml, ref, call, () => {
      if (action === "snapshot") checkCancellation();
      assertTarget();
    }, true);
    let documentRef = {}, sourceSavedAtCapture = false;
    let proposedRevision;
    try {
      if (!retried && requestContext?.source === "ribbon" &&
          typeof globalObject.DocxToolResolveNativeFormatter === "function") {
        assertTarget();
        const selection = await globalObject.DocxToolResolveNativeFormatter();
        formatter = selection.formatter;
        log(selection.errorCode ? "WARNING" : "DEBUG", "format.native.formatter.selected",
          selection.errorCode ? "排版热更新未生效，本次沿用已加载版本" : "本次排版已绑定原位写入版本", {
            ...contextDetails(requestContext), page_version: formatter.version,
            state: selection.status, error_code: selection.errorCode
          });
      }
      if (!formatter || typeof formatter.apply !== "function") throw new Error("WPS_NATIVE_FORMATTER_UNAVAILABLE");
      assertTarget();
      if (run && (formatter.supportsAsyncBatches !== true || formatter.supportsStagedBatches !== true ||
        formatter.supportsParagraphYield !== true || formatter.supportsDocumentBatch !== true)) throw new Error("WPS_NATIVE_BATCH_WRITER_UNAVAILABLE");
      checkCancellation();
      // Clear markers owned by this tool, not user comments, before binding the live snapshot.
      await clearPreviewComments({ silent: true, requestContext });
      assertTarget();
      checkCancellation();
      if (run && formatter.supportsEditGuard === true) editGuard = watchFormatEdits(document, requestContext);
      let scope;
      let hostSnapshot;
      // WPS can reserialize its document while resolving layout or while the
      // digest is pending. Rebuild the whole capture once, before any upload.
      // An uploaded revision remains strict and uses the separate receipt flow.
      nativeStage = "snapshot_capture";
      for (let attempt = 0; attempt < 2; attempt += 1) {
        assertTarget();
        if (editGuard) editGuard.changed = false;
        const rowsStarted = clock();
        scope = requestContext?.format_scope
          ? await resolvePreFormatPageScope(requestContext.format_scope, requestContext, formatter.captureNumbering) : null;
        const savedBeforeCapture = document.Saved === true;
        let physicalRows = null, partialRows = null, physicalXml = null, physicalXmlMs = 0;
        if (!scope && !config.nativeSnapshotTrialIdentity && typeof formatter.capturePhysicalRows === "function") {
          const physicalSnapshot = () => {
            if (physicalXml !== null) return physicalXml;
            const physicalXmlStarted = clock();
            physicalXml = readSnapshot(document);
            physicalXmlMs = elapsed(physicalXmlStarted);
            timings.capture_xml_ms += physicalXmlMs;
            return physicalXml;
          };
          physicalRows = formatter.capturePhysicalRows(document, physicalSnapshot);
          if (!physicalRows && typeof formatter.capturePartialPhysicalRows === "function") {
            partialRows = formatter.capturePartialPhysicalRows(document, physicalSnapshot);
          }
          if (!physicalRows && !partialRows) physicalXml = null;
        }
        hostSnapshot = scope?.host_snapshot || await buildHostSnapshot(requestContext, false, formatter.captureNumbering, physicalRows, partialRows);
        timings.capture_rows_ms += Math.max(0, elapsed(rowsStarted) - physicalXmlMs);
        assertTarget();
        snapshotTrial = typeof config.nativeSnapshotTrialIdentity === "string" && hostSnapshot.document_identity === config.nativeSnapshotTrialIdentity &&
          typeof formatter.normalizeTrialSnapshot === "function";
        const xmlStarted = clock();
        const candidateXml = physicalXml ?? readSnapshot(document);
        const revision = await sha256(candidateXml);
        assertTarget();
        // The physical proof began from the earlier live XML. Verify both
        // edit events and a fresh snapshot even when events are supported.
        const physicalProof = physicalRows || partialRows;
        const observedXml = editGuard && !physicalProof ? null : readSnapshot(activeDocument());
        const stableCapture = (!editGuard || !editGuard.changed) &&
          ((editGuard && !physicalProof) || sameSnapshot(candidateXml, observedXml));
        timings.capture_xml_ms += elapsed(xmlStarted);
        if (stableCapture) {
          initialXml = candidateXml;
          sourceSavedAtCapture = savedBeforeCapture && document.Saved === true;
          documentRef = { source_path: sourcePath, document_identity: hostSnapshot.document_identity, document_revision: revision };
          if (physicalProof) log("INFO", "format.native.snapshot.physical", "WPS 原生段落范围与当前 XML 已批量核对", {
            ...contextDetails(requestContext), paragraph_count: hostSnapshot.paragraphs.length,
            eligible_count: physicalRows ? physicalRows.length : partialRows.filter(Boolean).length,
            skipped_count: physicalRows ? 0 : partialRows.filter(row => !row).length, stage: nativeStage,
            capture_rows_ms: Math.round(timings.capture_rows_ms), capture_xml_ms: Math.round(timings.capture_xml_ms)
          });
          break;
        }
        const difference = editGuard ? { snapshot_mode: "events" } : nativeSnapshotDifference(candidateXml, observedXml);
        if (attempt) documentChanged("source_snapshot_changed", nativeStage, difference);
        log("INFO", "format.native.snapshot.capture_retry", "采集期间检测到文档变化，重新确认当前文档和排版位置", {
          ...contextDetails(requestContext), stage: nativeStage,
          reason: "source_snapshot_changed", wait_attempts: 1, write_attempted: false, ...difference
        });
      }
      writeState({ status: "RUNNING", stage: "format_prepare", message: "正在生成原位排版计划…", error_code: "" });
      log("INFO", "format.native.snapshot.start", "开始传输活动文档的原位排版快照", contextDetails(requestContext));
      nativeStage = "snapshot_upload";
      checkCancellation();
      const uploadStarted = clock();
      const upload = await uploadSnapshot("snapshot", initialXml, documentRef);
      timings.snapshot_upload_ms = elapsed(uploadStarted);
      nativeStage = "prepare";
      checkCancellation();
      const prepareStarted = clock();
      // A normal Ribbon action can finish with the live-application receipt.
      // Old writers/services and all explicit acceptance runs keep strict readback.
      const applicationOnlyRequested = Boolean(run && !config.nativeInPlaceTest && !snapshotTrial &&
        formatter.supportsApplicationOnlyReceipt === true);
      const prepared = await call("prepare", {
        ...upload, host_snapshot: hostSnapshot,
        normal_language_source_saved: sourceSavedAtCapture && document.Saved === true,
        ...(applicationOnlyRequested ? { format_verification: "not_run" } : {}),
        ...(formatter.supportsDirectCleanup === true ? { direct_cleanup: true } : {}),
        ...(formatter.supportsCleanupWithLayout === true ? { cleanup_with_layout: true } : {}),
        ...(formatter.supportsTemplateCleanup === true ? { template_cleanup: true } : {}),
        ...(formatter.supportsSoftBreakFormat === true ? { soft_break_format: true } : {}),
        ...(formatter.supportsFontPackets === true && !scope && !snapshotTrial ? { font_packets: true } : {}),
        selected_host_paragraph_indexes: scope?.selected_host_paragraph_indexes ?? null
      });
      timings.prepare_ms = elapsed(prepareStarted);
      operationId = prepared.operation_id;
      checkCancellation(); // Finish the returned plan as rolled_back if the user cancelled during prepare.
      const applicationOnly = applicationOnlyRequested && prepared.format_verification === "not_run";
      if (!applicationOnly && prepared.format_verification === "not_run") throw new Error("WPS_HOST_OUTCOME_UNKNOWN");
      // Only a positively negotiated application receipt and the actual
      // measured build can select direct target commands. The writer also
      // verifies this eligibility against the bound native document.
      let commandWrite = false;
      if (applicationOnly && !scope && !snapshotTrial && prepared.plan?.scope_mode === "whole" &&
          formatter.supportsCommandWrite === true) {
        try { commandWrite = app?.Build === "12.1.0.30321"; } catch (_) { /* Original writer. */ }
      }
      const batchLimit = prepared.native_log_batch_limit;
      const checkpointContext = { request_id: requestId(requestContext), operation_id_short: operationId.slice(0, 12) };
      rememberFormatParagraphCount(requestContext, prepared);
      // The formatter owns the authoritative live-revision checks before preflight and before writing.
      if (!prepared.plan || prepared.plan.document_identity !== documentRef.document_identity ||
          prepared.plan.document_revision !== documentRef.document_revision ||
          prepared.plan.host_generation !== generation) {
        throw new Error("WPS_NATIVE_DOCUMENT_IDENTITY_INVALID");
      }
      if (commandWrite && formatter.supportsCommandRollbackReceipt === true) {
        // Same JS invocation, not a transported/untrusted receipt. A previous
        // command cannot reuse this frozen, request-scoped binding object.
        commandRollbackBinding = Object.freeze({ operation_id: operationId, request_id: requestId(requestContext),
          document_identity: prepared.plan.document_identity, document_revision: prepared.plan.document_revision,
          host_generation: prepared.plan.host_generation });
      }
      log("INFO", "format.native.apply.start", "开始核验并应用 WPS 原生格式属性", {
        ...contextDetails(requestContext), operation_id_short: operationId.slice(0, 12),
        stage: "prepare", duration_ms: Date.now() - requestStarted
      });
      nativeStage = "host_apply";
      const applyStarted = clock();
      const result = await formatter.apply({
        document, plan: prepared.plan, hashText: sha256, assertCurrent, snapshotTrial, saveToDisk: false,
        boundSnapshotXml: initialXml,
        documentBatch: true, refreshParagraphs: false,
        ...(applicationOnly ? { formatVerification: "not_run" } : {}),
        ...(commandWrite ? { commandWrite: true } : {}),
        ...(commandRollbackBinding ? { commandRollbackBinding } : {}),
        animation: run ? { isCancelled: () => run.cancelled } : undefined,
        snapshotAccess: run && formatter.supportsEditGuard ? { editGuard, readSnapshot } : undefined,
        packetAuthorizedRows: prepared.font_packets===true && Array.isArray(prepared.font_packet_rows)?prepared.font_packet_rows:undefined,
        mixedUnderlinePackets: prepared.font_packets===true && Array.isArray(prepared.font_packet_rows) &&
          formatter.supportsFontPackets===true && formatter.supportsMixedUnderlinePackets===true,
        compilePackets: prepared.font_packets===true && Array.isArray(prepared.font_packet_rows) && formatter.supportsFontPackets===true ? async ({wordOpenXml,templateXml,rows,stage}) => {
          const started=clock();
          let snapshotId,ref;
          try {
            checkCancellation();assertTarget();
            const stageRevision=await sha256(wordOpenXml);
            const envelope=JSON.stringify({snapshot_xml:wordOpenXml,template_xml:templateXml,rows});
            const envelopeRevision=await sha256(envelope);
            assertTarget();checkCancellation();
            ref={...documentRef,operation_id:operationId,stage,stage_revision:stageRevision,envelope_revision:envelopeRevision};
            const uploaded=await uploadDocumentSnapshot("packet",envelope,ref,call,()=>{
              assertTarget();checkCancellation();
            },true,{chunkBytes:1536*1024,onStarted:id=>{snapshotId=id;}});
            const reply=await call("packet-finish",{...ref,...uploaded});
            if(run)await checkGeneration(false);
            assertTarget();
            if(reply.stage!==stage||reply.stage_revision!==stageRevision||reply.envelope_revision!==envelopeRevision||!Array.isArray(reply.fragments))
              throw new Error("WPS_NATIVE_PACKET_RECEIPT_INVALID");
            return reply.fragments;
          } catch(error) {
            // The packet route only compiles data; never apply an unbound or
            // partial reply. Clean up its spool without touching the document.
            if(ref&&snapshotId)try{await call("packet-abort",{...ref,snapshot_id:snapshotId});}
              catch(_){log("WARNING","format.native.packet.abort_unconfirmed","WPS 批量编译缓存清理尚未确认",{...contextDetails(requestContext),stage:"packet"});}
            throw error;
          } finally{timings.packet_compile_ms+=elapsed(started);}
        } : undefined,
        onCheckpoint: (details) => {
          if (details.checkpoint === "write_started") writeStarted = true;
          if (["write_completed", "write_readback_passed", "rollback_started"].includes(details.checkpoint)) finishCancellablePhase();
          if (run && details.checkpoint === "native_stage_planned") reportProgressMessage("正在排版…");
          const messages = {
            preflight_step: details.property_action === "start" ? "开始原位写入前核验" : "原位写入前核验步骤已完成",
            preflight_progress: "正在分批核对原格式，尚未写入",
            original_font_proof: "源格式 XML 与原生回读覆盖",
            original_readback_reused: "写入前原值证明复用范围",
            command_plan_compiled: "普通正文及标题已编译目标格式直写计划，保留必要原值验证",
            native_format_readback_started: "开始原生格式回读",
            native_stage_planned: "已建立分阶段原位排版计划，尚未写入",
            native_stage_started: "开始执行原位排版阶段",
            native_packet_summary: "WPS 正文和标题批量写入统计",
            native_packet_fallback: "WPS 批量写入条件未满足，采用原生逐项格式",
            native_stage_completed: "已核对本阶段实际处理批次与写入量",
            preflight_passed: "活动文档范围、目标计划和必要源格式已核验，尚未写入",
            write_started: "开始在当前文档写入原生格式",
            direct_format_cleanup: details.state === "interrupted" ? "旧格式清理中断，进入排版失败处理" :
              details.state === "skipped" ? "本次未重置旧格式，按计划逐项覆盖" : "已按核验范围清理旧格式",
            styles_created: "已在当前 WPS 文档原生创建缺少的专用段落样式，未保存",
            paragraph_batch_yielded: "事件循环已交还控制权，已重新核对文档和撤销记录",
            paragraph_batch_stopped: "原位分批写入已停止",
            paragraph_refresh_completed: "已记录前台排版批次与原生刷新结果",
            paragraph_refresh_unavailable: "WPS 画面刷新失败，继续完成当前文档排版",
            text_grid_written: "已写入文字网格并回读绘图网格，未保存",
            write_completed: "批量写入结束，准备核对最终格式和文档结构",
            write_readback_passed: "原生格式写入后回读通过，尚未保存",
            structure_started: "开始复核应用后的文档结构",
            structure_passed: "应用后的文档结构核验通过",
            numbering_materialized: "完整自动编号组已转为普通文字，已核对原文及范围外列表",
            title_blank_deleted: "已删除正文短标题相邻纯空段并重新绑定文字范围",
            attachment_mark_readback: "附件正文标记首行缩进回读通过",
            live_readback_passed: "当前文档格式回读通过，未调用保存",
            live_application_passed: "当前文档已安全应用排版（格式未逐项回读），未调用保存",
            rollback_started: "开始撤销当前原位排版写入",
            rollback_passed: details.rollback_command_fields_verification === "snapshot_only"
              ? (details.rollback_saved_matches === false
                ? "原快照和保留属性已核验恢复；直写属性以快照证明，保存标记有差异"
                : "原快照、保留属性和保存状态已核验恢复；直写属性以快照证明")
              : details.rollback_saved_matches === false
                ? "原快照和格式已恢复，WPS 保存标记仍有差异" : "已核验恢复原快照、格式属性和保存状态",
            rollback_unconfirmed: "未能核验撤销结果；请核对快照、保存状态和属性回读",
          };
          const message = details.checkpoint === "native_stage_completed" && details.change_count === 0
            ? "本阶段无需写入，已保留原格式" : messages[details.checkpoint];
          // Older Control services only accept individual events. Batch only
          // after explicit negotiation and keep every event and its sequence.
          const batchable = Number.isSafeInteger(batchLimit) && batchLimit > 1 &&
            (details.checkpoint === "paragraph_batch_yielded" || details.checkpoint === "paragraph_refresh_completed");
          if (!batchable) flushCheckpoints();
          const slowCheck = details.checkpoint === "preflight_step" && details.property_action === "completed" &&
            details.duration_ms >= 2000;
          const cleanup = details.checkpoint === "direct_format_cleanup";
          const warning = slowCheck || (cleanup && details.state === "interrupted") ||
            ["rollback_unconfirmed", "paragraph_refresh_unavailable"].includes(details.checkpoint);
          if (message) log(warning ? "WARNING" : cleanup ? "INFO" : "DEBUG",
            "format.native.checkpoint", message, {
              ...checkpointContext, ...details
            }, batchable ? checkpointEntries : undefined);
          if (batchable && checkpointEntries.length >= batchLimit) flushCheckpoints();
        },
        verifyStructure: async ({ wordOpenXml, packetLiteralRows, packetEffectiveBuild }) => {
          const verifyStarted = clock();
          finishCancellablePhase();
          postWriteXml = wordOpenXml;
          proposedRevision = await sha256(wordOpenXml);
          assertCurrent();
          const ref = { ...documentRef, operation_id: operationId, proposed_revision: proposedRevision };
          const uploaded = await uploadSnapshot("verify", wordOpenXml, ref);
          const proof = await call("verify-finish", { ...ref, ...uploaded,
            ...(prepared.font_packets===true&&Array.isArray(packetLiteralRows)?{
              packet_literal_rows:packetLiteralRows,packet_literal_font_options:true,
              ...(packetEffectiveBuild==="12.1.0.30321"?{packet_effective_build:packetEffectiveBuild}:{})
            }:{}) });
          assertCurrent();
          timings.structure_verify_ms += elapsed(verifyStarted);
          const accepted=proof.verified===true&&proof.revision===proposedRevision;
          if(accepted&&packetLiteralRows&&proof.packet_literal_values&&typeof proof.packet_literal_values==="object")
            return {verified:true,packetLiteralValues:proof.packet_literal_values};
          return accepted;
        }
      });
      // Includes all writer phases and the structure-verify callback (a subset).
      timings.host_apply_ms = elapsed(applyStarted);
      finishCancellablePhase();
      if (!result || result.applied !== true || result.saved !== false) {
        throw new Error("WPS_HOST_OUTCOME_UNKNOWN");
      }
      liveApplied = true;
      if (applicationOnly ? result.format_verification !== "not_run" || result.transaction_integrity_verified !== true || !proposedRevision
                          : result.format_verification === "not_run") throw new Error("WPS_HOST_OUTCOME_UNKNOWN");
      assertTarget();
      const commitStarted = clock();
      const receipt = await call("finish", {
        ...documentRef, operation_id: operationId, outcome: "applied", save_called: false,
        ...(applicationOnly ? { format_verification: "not_run", transaction_integrity_verified: true } : { verified: true }),
        proposed_revision: proposedRevision
      });
      timings.commit_ms = elapsed(commitStarted);
      if (receipt.state !== "applied" || (applicationOnly &&
          (receipt.format_verification !== "not_run" || receipt.transaction_integrity_verified !== true)))
        throw new Error("WPS_HOST_OUTCOME_UNKNOWN");
      const presentationStarted = clock();
      const presentationHwnd = run ? await presentAppliedRibbonFormat(requestContext, () =>
        !hostInvalidated && generation === hostGeneration && globalObject.DocxToolHostRuntime === runtimeOwner &&
        bridgeReady && normalizePath(app.ActiveDocument?.FullName) === normalizePath(sourcePath)
      ) : 0;
      timings.presentation_ms = elapsed(presentationStarted);
      const { plan: _internalPlan, native_log_batch_limit: _logLimit, font_packets: _packetCapability, font_packet_rows:_packetRows,...displayResult } = prepared;
      const appliedCount = Number.isInteger(result.paragraph_count) && result.paragraph_count >= 0
        ? result.paragraph_count : null;
      const preservedCount = prepared.preserved_numbering_count ?? 0;
      const inlineCount = prepared.preserved_inline_count ?? 0;
      const languageUnconfirmed = String(prepared.east_asia_language_state || "").startsWith("unconfirmed_");
      const partial = languageUnconfirmed || preservedCount > 0 || inlineCount > 0 ||
        _internalPlan.preserve_section_layout === true || prepared.preserved_page_geometry === true;
      const messages = [partial ? "部分排版完成" : "排版完成"];
      if (appliedCount !== null) messages[0] += `（${appliedCount} 个段落）`;
      if (applicationOnly) messages.push("格式未逐项回读");
      if (languageUnconfirmed) messages.push("东亚排版语言来源未能确认，已保留原值");
      if (preservedCount > 0) messages.push(`保留 ${preservedCount} 个无法安全转换的自动编号段落`);
      if (inlineCount > 0) messages.push(`保留 ${inlineCount} 个含换行或特殊标记的段落`);
      if (_internalPlan.preserve_section_layout) messages.push(_internalPlan.sections?.length ? "已应用页眉页脚距离，保留其余页面设置、网格和页码" : "保留原页面设置、网格和页码");
      else if (prepared.preserved_page_geometry) messages.push("保留原页面设置和网格，页码已独立核验");
      messages.push("插件未保存文档");
      if (appliedCount !== null) rememberFormatParagraphCount(requestContext, { paragraph_count: appliedCount });
      writeState({
        status: "PASS", stage: "completed", message: messages.join("。") + "。",
        error_code: "", operation_id: "", format_result: { ...displayResult, applied_paragraph_count: appliedCount,
          completion: partial ? "partial" : "complete",
          ...(applicationOnly ? { format_verification: "not_run", transaction_integrity_verified: true } : {})
        }, document_identity: documentRef.document_identity
      });
      let observedWpsBuild = "";
      try { observedWpsBuild = String(app?.Build || ""); } catch (_) { /* Optional diagnostic. */ }
      log("INFO", "format.native.completed", applicationOnly ? "当前文档原位排版已应用（格式未逐项回读），未调用保存"
        : "当前文档原位排版已应用并通过回读，未调用保存", {
        ...contextDetails(requestContext), paragraph_count: appliedCount, save_called: false,
        ...(applicationOnly ? { format_verification: "not_run", transaction_integrity_verified: true } : {}),
        writer_version: String(formatter.version || ""), wps_build: observedWpsBuild,
        host_generation: generation, source: requestContext?.source || "",
        snapshot_mode: editGuard ? "events" : "xml", write_mode: "document_batch",
        operation_id_short: operationId.slice(0, 12), total_duration_ms: Date.now() - requestStarted,
        ...Object.fromEntries(Object.entries(timings).map(([key, value]) => [key, Math.round(value)])),
        ...(Number.isSafeInteger(result.change_count) ? { change_count: result.change_count } : {})
      });
      return presentationHwnd;
    } catch (error) {
      flushCheckpoints();
      const evidence = error?.nativeEvidence;
      const snapshotOnly = evidence?.rollback_command_fields_verification !== undefined ||
        evidence?.rollback_snapshot_only_property_count !== undefined || evidence?.rollback_snapshot_receipt_verified !== undefined;
      const strictGrid = ((evidence?.rollback_grid_verification === "verified" &&
          evidence.rollback_drawing_grid_readback_matches === true && evidence.rollback_text_grid_readback_matches === true) ||
        (evidence?.rollback_grid_verification === "not_applicable" &&
          evidence.rollback_drawing_grid_readback_matches === undefined && evidence.rollback_text_grid_readback_matches === undefined)) &&
        evidence.rollback_drawing_grid_failed_property === undefined && evidence.rollback_text_grid_failed_property === undefined;
      // "verified" on a rolled_back finish is transaction recovery evidence,
      // not a claim that target-only fields were individually read in native OM.
      const commandRollbackVerified = Boolean(commandRollbackBinding &&
        error?.commandRollbackReceipt === commandRollbackBinding && error.recoveryRequired === false && error.unknown === false &&
        evidence?.rollback_snapshot_receipt_verified === true && evidence.rollback_attempted === true &&
        evidence.write_attempted === true && evidence.save_called === false && evidence.ownership_lost === false &&
        evidence.rollback_command_fields_verification === "snapshot_only" &&
        Number.isSafeInteger(evidence.rollback_snapshot_only_property_count) && evidence.rollback_snapshot_only_property_count > 0 &&
        evidence.rollback_property_readback_matches === null && evidence.rollback_standard_property_readback_matches === null &&
        evidence.rollback_retained_property_readback_matches === true && evidence.rollback_retained_standard_property_readback_matches === true &&
        evidence.rollback_undo_count === 1 && evidence.rollback_single_undo_confirmed === true &&
        evidence.rollback_saved_matches === true && evidence.rollback_saved_state_stable === true && strictGrid);
      const rollbackVerified = error?.rolledBack === true && evidence?.rollback_snapshot_matches === true &&
        evidence.rollback_setter_failed === false && (snapshotOnly ? commandRollbackVerified : evidence.rollback_property_readback_matches === true);
      const mutationPossible = writeStarted || evidence?.write_attempted === true ||
        error?.message === "WPS_HOST_OUTCOME_UNKNOWN";
      let unknown = liveApplied || Boolean(error?.recoveryRequired || error?.unknown) ||
        (snapshotOnly && !rollbackVerified) || (mutationPossible && !rollbackVerified && evidence?.write_attempted !== false);
      const primaryCode = stableErrorCode(error, "WPS_FORMAT_FAILED");
      const writerSnapshotDrift = primaryCode === "WPS_NATIVE_DOCUMENT_CHANGED" &&
        error?.phase === "preflight" && error?.nativeEvidence?.write_attempted === false &&
        error.nativeEvidence.save_called === false && error.nativeEvidence.ownership_lost === false;
      const retrySnapshot = !retried && !unknown && !writeStarted && evidence?.write_attempted === false &&
        (writerSnapshotDrift || primaryCode === "WPS_DOCUMENT_CHANGED_DURING_FORMAT");
      let retryPrepared = false;
      if (operationId) {
        try {
          const settled = await call("finish", {
            ...documentRef, operation_id: operationId, outcome: unknown ? "recovery_required" : "rolled_back",
            save_called: false, verified: !unknown, retry_snapshot: retrySnapshot
          });
          if (settled.state !== "rolled_back") unknown = true;
          retryPrepared = retrySnapshot && settled.state === "rolled_back";
        } catch (finishError) {
          unknown = true;
          log("WARNING", "format.native.finish.unconfirmed", "未能确认原位事务回执，保留恢复状态", {
            ...contextDetails(requestContext), error_code: stableErrorCode(finishError, "WPS_HOST_OUTCOME_UNKNOWN")
          });
        }
      }
      if (retryPrepared) {
        assertTarget();
        log("INFO", "format.native.snapshot.retry", "写入前快照发生变化，已结束旧计划并重新读取当前文档", {
          ...contextDetails(requestContext), stage: nativeStage, wait_attempts: 1, write_attempted: false
        });
        return runNativeFormat(requestContext, documentContext, true, formatter);
      }
      const code = unknown ? "WPS_TRANSACTION_RECOVERY_REQUIRED" : primaryCode;
      if (code === "WPS_NATIVE_FORMAT_CANCELLED" && run?.cancelled) {
        finishCancellablePhase();
        log("INFO", "format.native.cancelled", "本次原位排版已取消，未保存文档", {
          ...contextDetails(requestContext), stage: nativeStage, operation_id_short: operationId.slice(0, 12),
          save_called: false, state: operationId ? "rolled_back" : "no_transaction"
        });
        const cancelled = new Error(code);
        cancelled.nativeCancellationConfirmed = true;
        throw cancelled;
      }
      const gridPreflightFailed = primaryCode === "WPS_NATIVE_PLAN_SECTION_GRID_UNSUPPORTED" && error?.phase === "preflight";
      log(unknown ? "WARNING" : "ERROR", "format.native.failed", gridPreflightFailed
        ? "原位写入前发现 WPS 文本网格与排版计划不一致；修改网格可能影响绘图设置，未写入或保存"
        : "原位排版未确认完成", {
        ...contextDetails(requestContext), error_code: code, cause_event: primaryCode, stage: nativeStage,
        host_phase: error?.phase, operation_id_short: operationId.slice(0, 12),
        ...error?.nativeEvidence,
        ...(snapshotOnly ? { rollback_snapshot_receipt_accepted: rollbackVerified && !unknown } : {})
      });
      const failure = formatFailure(code, unknown ? "commit" : "preflight", error,
        unknown ? "recovery_required" : operationId ? "rolled_back" : "no_transaction", documentContext.sourceFormat);
      failure.nativeUnknown = unknown;
      failure.nativeFormat = true;
      throw failure;
    } finally {
      editGuard?.close();
      watchController?.abort();
      flushCheckpoints();
      if (run && formatter?.supportsEditGuard && snapshotReads) {
        log("INFO", "format.native.snapshot.summary", "已统计本次原位排版的完整文档快照读取次数与耗时", {
          ...contextDetails(requestContext), operation_id_short: operationId.slice(0, 12), stage: nativeStage,
          snapshot_mode: editGuard ? "events" : "xml", snapshot_read_count: snapshotReads, snapshot_duration_ms: snapshotMs,
          total_duration_ms: Date.now() - requestStarted,
          ...(editGuard?.changed ? { property_name: editGuard.changed } : {})
        });
      }
    }
  }

  async function runPaperApply(requestContext, documentContext) {
    const totalStartedAt = Date.now();
    const document = activeDocument();
    const generation = hostGeneration;
    const sourcePath = documentContext.sourcePath;
    const targetPath = documentContext.targetPath;
    let operationId = "";
    let committed = false;
    let bridgeDocument = null;
    let bridgePath = "";
    let stage = "paper_comments_clear";
    try {
      log("INFO", "paper.apply.start", "论文排版开始", contextDetails(requestContext));
      await clearPreviewComments({ silent: true, requestContext, domain: "paper" });
      stage = "paper_prepare";
      writeState({ status: "RUNNING", stage, message: "正在生成论文排版临时文档…", error_code: "" });
      const prepared = await api(
        "/v1/paper/prepare",
        {
          source_path: sourcePath,
          template_id: requestContext.paper_template_id,
          paper_profile_id: requestContext.paper_profile_id,
          paper_profile_revision: requestContext.paper_profile_revision,
        },
        undefined,
        requestContext
      );
      rememberFormatParagraphCount(requestContext, prepared);
      operationId = prepared.operation_id;
      assertFormatBridgeTarget(document, sourcePath, requestContext, generation);
      bridgeDocument = document;
      bridgePath = formatBridgePath(sourcePath, operationId);
      await saveFormatBridge(bridgeDocument, bridgePath, requestContext);
      stage = "commit";
      writeState({ status: "RUNNING", stage, message: "论文排版结果已生成，正在安全替换当前文档…", operation_id: operationId, error_code: "" });
      await api("/v1/format/commit", { operation_id: operationId }, undefined, requestContext);
      committed = true;
      stage = "document_reopen";
      try {
        app.Documents.Open(targetPath);
      } catch (error) {
        log("ERROR", "paper.document.open.failed", "论文排版后文档重新打开失败", {
          ...contextDetails(requestContext), error_code: "WPS_DOCUMENT_OPEN_FAILED",
          error_type: error && error.name ? error.name : "Error"
        });
        throw new Error("WPS_DOCUMENT_OPEN_FAILED");
      }
      await waitForActiveDocument(targetPath, requestContext, "paper_reopen");
      stage = "paper_fields_update";
      const updatedDocument = activeDocument();
      const fieldsUpdated = updatePaperFields(updatedDocument, requestContext);
      const tocFormat = fieldsUpdated
        ? formatPaperTocAfterFieldUpdate(updatedDocument, prepared.paper_toc_styles, requestContext)
        : { complete: false, format_failed_count: 0 };
      const fieldsSaved = fieldsUpdated && savePaperFields(updatedDocument, requestContext);
      const fieldsReady = fieldsUpdated && fieldsSaved && tocFormat.complete;
      const warnings = paperWarningsAfterFieldUpdate(prepared, fieldsReady);
      if (fieldsUpdated && !tocFormat.complete && !warnings.includes("PAPER_TOC_FORMAT_FINALIZE_PARTIAL")) {
        warnings.push("PAPER_TOC_FORMAT_FINALIZE_PARTIAL");
      }
      prepared.compatibility_warnings = warnings;
      stage = "bridge_cleanup";
      cleanupFormatBridge(bridgeDocument, bridgePath, requestContext);
      bridgeDocument = null;
      bridgePath = "";
      stage = "finalize";
      await api("/v1/format/finalize", { operation_id: operationId }, undefined, requestContext);
      operationId = "";
      committed = false;
      const documentIdentity = await currentDocumentPathHash();
      writeState({
        status: "PASS",
        stage: "paper_apply_completed",
        message: `论文排版完成：${prepared.paragraph_count || 0} 个段落，${prepared.heading_count || 0} 个标题。`,
        paper_result: prepared,
        compatibility_warnings: warnings,
        paper_analysis: null,
        paper_rows: [],
        paper_preview_comment_count: 0,
        document_identity: documentIdentity,
        document_name: activeDocumentName(),
        error_code: "",
        operation_id: ""
      });
      log("INFO", "paper.apply.completed", "论文排版完成", {
        ...contextDetails(requestContext),
        paragraph_count: Number(prepared.paragraph_count || 0),
        heading_count: Number(prepared.heading_count || 0),
        compatibility_warnings: warnings.length,
        total_duration_ms: Date.now() - totalStartedAt
      });
    } catch (error) {
      const code = stableErrorCode(error, "PAPER_APPLY_FAILED");
      log("ERROR", `paper.${stage}.failed`, "论文排版阶段失败", {
        ...contextDetails(requestContext), stage, error_code: code,
        error_type: error && error.name ? error.name : "Error",
        total_duration_ms: Date.now() - totalStartedAt
      });
      try {
        await recoverFormat(
          operationId,
          sourcePath,
          targetPath,
          committed,
          bridgeDocument,
          bridgePath,
          requestContext
        );
      } catch (recoveryError) {
        throw formatFailure(stableErrorCode(recoveryError, "WPS_FORMAT_RECOVERY_REQUIRED"),
          stage, error, "recovery_required", documentContext.sourceFormat);
      }
      throw formatFailure(code, stage, error, operationId ? "rolled_back" : "no_transaction", documentContext.sourceFormat);
    }
  }

  async function runHealth(requestContext) {
    const result = await api("/v1/health", null, "GET", requestContext);
    writeState({ status: "PASS", stage: "health", message: `本地服务正常；排版引擎版本 ${result.docxtool_version}`, health: result, error_code: "" });
    if (!requestContext || requestContext.source !== "taskpane") {
      openTaskpane(requestContext);
    }
    log("INFO", "health.pass", "WPS 本机检测通过", {
      ...contextDetails(requestContext), docxtool_version: result.docxtool_version
    });
  }

  function rememberFormatParagraphCount(requestContext, prepared) {
    const count = prepared && prepared.paragraph_count;
    if (Number.isInteger(count) && count >= 0) {
      formatRequestMetrics = { request_id: requestContext.request_id, paragraph_count: count };
    }
  }

  function requestParagraphCount(requestContext) {
    const metrics = formatRequestMetrics;
    if (!metrics || !requestContext || metrics.request_id !== requestContext.request_id) return null;
    return Number.isInteger(metrics.paragraph_count) && metrics.paragraph_count >= 0
      ? metrics.paragraph_count : null;
  }

  function completeTaskpaneRequest(requestContext, status, errorCode, durationMs, repaintWindow = 0) {
    if (!requestContext || !["taskpane", "ribbon"].includes(requestContext.source)) return;
    const completed = Object.assign({}, contextDetails(requestContext), {
      request_id: requestContext.request_id, command: requestContext.command, request_status: status,
      error_code: errorCode || "", duration_ms: durationMs
    });
    const paragraphCount = requestParagraphCount(requestContext);
    if (paragraphCount !== null) completed.paragraph_count = paragraphCount;
    writeState({ active_request: completed }, repaintWindow ? {
      request_id: completed.request_id, formatRepaint: repaintWindow
    } : null);
  }

  async function runCommand(name, requestContext) {
    if (busy && name !== "panel") {
      log("WARNING", "host.command.rejected.busy", "WPS Host 正在执行其他命令", {
        ...contextDetails(requestContext), command: name,
        error_code: "WPS_COMMAND_BUSY"
      });
      throw new Error("WPS_COMMAND_BUSY");
    }
    if (name === "panel") {
      if (!forceStatusBarVisible(name, requestContext)) throw new Error("WPS_STATUS_BAR_ENABLE_FAILED");
      openTaskpane();
      return;
    }
    if (name !== "panel_ready" && requestContext &&
        ["taskpane", "ribbon"].includes(requestContext.source) && hostState.host_recovery_notice) {
      writeState({ host_recovery_notice: null });
    }
    busy = true;
    if (name === "apply" && requestContext?.source === "ribbon") {
      activeRibbonFormat = {
        request: requestContext, accepting: true, cancelled: false, restart: null,
        generation: hostGeneration, contextId: hostContextId, owner: globalObject.DocxToolHostRuntime
      };
      log("INFO", "format.native.batch.enabled", "本次前台排版按计划批量写入，核验后刷新", {
        ...contextDetails(requestContext), write_mode: "document_batch", yield_mode: "event_loop"
      });
    }
    invalidateRibbon();
    const startedAt = Date.now();
    let styleHostInvalidated = false;
    setRibbonStatus(`正在执行：${name}`, requestContext);
    log("INFO", "host.command.start", "WPS 命令开始执行", Object.assign(contextDetails(requestContext), { command: name }));
    try {
      if (!forceStatusBarVisible(name, requestContext) && name !== "apply") throw new Error("WPS_STATUS_BAR_ENABLE_FAILED");
      let documentContext = null;
      const ribbonDocumentCommand = ["preview", "apply", "clear_preview", "inspect_letterhead", "add_letterhead"].includes(name) || (name === "sync_quick_styles" && Boolean(requestContext.ribbon_document_path_hash));
      if (ribbonDocumentCommand && requestContext?.request_id?.startsWith("ribbon-") && requestContext.source === "ribbon") {
        if (!requestContext.ribbon_document_path_hash) throw new Error("WPS_RIBBON_ACTION_EXPIRED");
        if (requestContext.ribbon_document_path_hash !== await currentDocumentPathHash(false, name)) {
          throw new Error("WPS_RIBBON_DOCUMENT_CHANGED");
        }
      }
      if (name === "preview" || name === "apply" || name === "inspect_letterhead" || name === "add_letterhead" || name === "paper_preview" || name === "paper_apply" || name === "paper_clear_preview") {
        try {
          documentContext = await ensureDocxForCommand(requestContext, name);
        } catch (error) {
          const errorCode = stableErrorCode(error, "WPS_DOCUMENT_PREFLIGHT_FAILED");
          const eventPrefix = name === "apply"
            ? "format"
            : (name === "inspect_letterhead" || name === "add_letterhead")
              ? "letterhead"
              : name.startsWith("paper_")
                ? "paper"
              : "preview";
          const failureMessage = name === "apply"
            ? "一键排版失败"
            : (name === "inspect_letterhead" || name === "add_letterhead")
              ? "版头操作失败"
              : name.startsWith("paper_")
                ? "论文排版失败"
              : "预览排版失败";
          log("ERROR", `${eventPrefix}.preflight.failed`, "功能执行前文档准备失败", {
            ...contextDetails(requestContext), command: name,
            stage: "document_preflight", error_code: errorCode,
            error_type: error && error.name ? error.name : "Error"
          });
          log("ERROR", `${eventPrefix}.failed`, failureMessage, {
            ...contextDetails(requestContext), command: name,
            stage: "document_preflight", error_code: errorCode
          });
          if (name === "apply" || name === "paper_apply") throw formatFailure(errorCode, "preflight", error);
          throw new Error(errorCode);
        }
        const documentIdentity = await reconcileDocumentContext(requestContext, name !== "apply");
        if (["preview", "inspect_letterhead", "add_letterhead"].includes(name)) {
          if (requestContext.ribbon_document_path_hash && requestContext.ribbon_document_path_hash !== documentIdentity) {
            throw new Error("WPS_RIBBON_DOCUMENT_CHANGED");
          }
          documentContext.identity = documentIdentity;
        }
        writeState({ document_identity: documentIdentity });
      }
      let repaintWindow = 0;
      if (name === "panel_ready") await runPanelReady(requestContext);
      else if (name === "preview") await runPreview(requestContext, documentContext);
      else if (name === "apply") repaintWindow = await runNativeFormat(requestContext, documentContext);
      else if (name === "paper_preview") await runPaperPreview(requestContext, documentContext);
      else if (name === "paper_apply") await runPaperApply(requestContext, documentContext);
      else if (name === "paper_clear_preview") await clearPaperPreview(requestContext);
      else if (name === "inspect_letterhead") await runInspectLetterhead(requestContext, documentContext);
      else if (name === "add_letterhead") await runAddLetterhead(requestContext, documentContext);
      else if (name === "clear_preview") await clearPreview(requestContext);
      else if (name === "health") await runHealth(requestContext);
      else if (name === "sync_quick_styles") {
        const target = activeDocument();
        if (!requestContext.format_config) throw new Error("WPS_QUICK_STYLES_CONFIG_INVALID");
        log("INFO", "quick_styles.manual.begin", "手动同步 WPS 内置样式开始", {
          ...contextDetails(requestContext), source: "manual", active_document_present: true,
          profile_style_count: Array.isArray(requestContext.format_config.styles) ? requestContext.format_config.styles.length : 0,
          line_spacing_pt: requestContext.format_config.page?.line_spacing_pt ?? null
        });
        const lifecycle = nativeStyleLifecycle(nativeStyleDocumentIdentity(target));
        const result = await quickStyles.update(target, requestContext.format_config, (event, fields) => {
          log(event.endsWith(".failed") ? "ERROR" : "INFO", event, "WPS 内置样式逐项读写诊断", {
            ...contextDetails(requestContext), source: "manual", ...fields
          });
        }, lifecycle);
        lifecycle.checkCurrent();
        const galleryComplete = result.gallery_complete;
        writeState({
          status: "PASS", stage: "quick_styles_completed",
          message: galleryComplete ? "WPS 内置正文及标题快捷样式已同步。" : "内置样式格式已同步，但部分快捷栏显示属性未能确认。",
          error_code: "",
          quick_styles_auto_sync: galleryComplete
            ? { status: "PASS", error_code: "" }
            : { status: "PARTIAL", error_code: "WPS_QUICK_STYLES_GALLERY_PARTIAL" }
        });
        log(galleryComplete ? "INFO" : "WARNING", "quick_styles.sync.completed", "WPS 原生快捷样式同步结束", {
          ...contextDetails(requestContext), style_count: result.style_count,
          matched_style_count: result.matched_style_count, hidden_style_count: result.hidden_style_count,
          scanned_paragraph_count: result.scanned_paragraph_count, migrated_paragraph_count: result.migrated_paragraph_count,
          failed_style_count: result.failed_style_count, gallery_warning_count: result.gallery_warning_count
        });
      }
      else {
        log("ERROR", "host.command.unknown", "收到未知 WPS 命令", {
          ...contextDetails(requestContext), command: name,
          error_code: "WPS_COMMAND_UNKNOWN"
        });
        throw new Error("WPS_COMMAND_UNKNOWN");
      }
      completeTaskpaneRequest(requestContext, "PASS", "", Date.now() - startedAt, repaintWindow);
      log("INFO", "host.command.completed", "WPS 命令执行完成", {
        ...contextDetails(requestContext), command: name, duration_ms: Date.now() - startedAt
      });
      const ribbonResultMessage = ["apply", "preview", "clear_preview", "add_letterhead"].includes(name)
        ? readState().message : "";
      setRibbonStatus(ribbonResultMessage || "操作完成", requestContext);
    } catch (error) {
      if (error?.nativeCancellationConfirmed) {
        activeRibbonFormat.confirmed = true;
        const message = "排版已取消。插件未保存文档。";
        writeState({ status: "READY", stage: "cancelled", message, error_code: "", operation_id: "",
          active_request: { request_id: requestContext.request_id, command: "apply", source: "ribbon",
            request_status: "CANCELLED", error_code: error.message, duration_ms: Date.now() - startedAt } });
        setRibbonStatus(message, requestContext);
        return;
      }
      if (error && error.message === "WPS_QUICK_STYLES_CANCELLED" && error.reason === "host_invalidated") {
        styleHostInvalidated = true;
        throw error;
      }
      const code = stableErrorCode(error, "WPS_COMMAND_FAILED");
      log("ERROR", "host.command.failed", "WPS 命令执行失败", {
        ...contextDetails(requestContext), command: name, error_code: code,
        duration_ms: Date.now() - startedAt
      });
      const previewUnknown = error?.previewUnknown || code === "WPS_PREVIEW_COMMENT_DELETE_UNCONFIRMED";
      const failureState = { status: "FAIL", stage: error?.nativeUnknown ? "recovery_required" : "failed", message: code === "WPS_DOCUMENT_CHANGED_DURING_FORMAT"
        ? (error?.nativeFormat ? "排版已停止：文档状态校验未通过。本次排版未保存文档。" :
          "排版已停止，以保护当前未保存的文档内容。") : code === "WPS_QUICK_STYLES_CANCELLED"
          ? "样式同步已停止：当前文档或插件状态已变化。" : commandFailureMessage(code), error_code: code };
      if (requestContext && ["taskpane", "ribbon"].includes(requestContext.source)) {
        failureState.active_request = Object.assign({}, contextDetails(requestContext), {
          request_id: requestContext.request_id, command: requestContext.command,
          request_status: (error?.nativeUnknown || previewUnknown) ? "UNKNOWN" : "FAIL", error_code: code, duration_ms: Date.now() - startedAt
        });
        if (error?.nativeUnknown && requestContext.source !== "ribbon") failureState.host_recovery_notice = failureState.active_request;
        const paragraphCount = requestParagraphCount(requestContext);
        if (paragraphCount !== null) failureState.active_request.paragraph_count = paragraphCount;
        if (error?.formatDiagnostic) failureState.active_request.format_diagnostic = error.formatDiagnostic;
      }
      if (previewUnknown) {
        failureState.stage = "preview_unconfirmed";
        failureState.message = commandFailureMessage("WPS_PREVIEW_COMMENT_ROLLBACK_INCOMPLETE");
      } else if (name === "preview" && code === "PREVIEW_PARAGRAPH_CHANGED") {
        failureState.message = "文档内容已变化，请重新预览。";
      } else if (name === "preview" && code.startsWith("WPS_NATIVE_SNAPSHOT_")) {
        failureState.message = "未能读取当前文档的内容，无法生成预览。";
      }
      if (name === "apply" && requestContext?.source === "ribbon" && code === "WPS_TRANSACTION_RECOVERY_REQUIRED") {
        failureState.message = "排版已停止，请检查当前格式。";
      }
      try {
        writeState(failureState);
      } catch (stateError) {
        log("ERROR", "host.command.failure_state.failed", "命令失败状态发布失败", {
          ...contextDetails(requestContext), command: name, primary_error_code: code,
          error_code: stableErrorCode(stateError, "WPS_COMMAND_FAILURE_STATE_WRITE_FAILED"),
          error_type: stateError && stateError.name ? stateError.name : "Error"
        });
      }
      setRibbonStatus(`操作未完成：${failureState.message}`, requestContext);
      if (code !== "WPS_QUICK_STYLES_CANCELLED" && name !== "panel_ready" &&
          (!requestContext || (requestContext.source !== "taskpane" && requestContext.source !== "ribbon"))) {
        try {
          openTaskpane(requestContext);
        } catch (panelError) {
          log("ERROR", "host.command.failure_panel_open.failed", "命令失败后任务窗格打开失败", {
            ...contextDetails(requestContext), command: name, primary_error_code: code,
            error_code: stableErrorCode(panelError, "WPS_TASKPANE_OPEN_FAILED"),
            error_type: panelError && panelError.name ? panelError.name : "Error"
          });
        }
      }
      throw new Error(code);
    } finally {
      if (activeRibbonFormat) { activeRibbonFormat.accepting = false; invalidateRibbon(); }
      let flushError = "";
      if (!styleHostInvalidated) forceStatusBarVisible(name, requestContext);
      try {
        if (!styleHostInvalidated) await flushStatePublication();
      } catch (error) {
        flushError = stableErrorCode(error, "WPS_BRIDGE_STATE_FLUSH_FAILED");
        log("ERROR", "host.bridge.state.flush_failed", "命令最终状态发布失败", {
          ...contextDetails(requestContext), command: name, error_code: flushError,
          error_type: error && error.name ? error.name : "Error"
        });
      }
      if (activeRibbonFormat?.restart) await submitRibbonRestart(activeRibbonFormat, flushError);
      activeRibbonFormat = null;
      busy = false;
      try {
        if (!styleHostInvalidated && ribbonUI && typeof ribbonUI.Invalidate === "function") ribbonUI.Invalidate();
      } catch (error) {
        log("WARNING", "ribbon.invalidate.failed", "Ribbon 状态刷新失败", {
          ...contextDetails(requestContext), command: name,
          error_code: "WPS_RIBBON_INVALIDATE_FAILED",
          error_type: error && error.name ? error.name : "Error"
        });
      }
      if (flushError) throw new Error(flushError);
    }
  }

  async function runBridgeCommand(command) {
    if (!command || command.schema_version !== "wps-command-v2") {
      log("ERROR", "host.bridge.command.schema_invalid", "通信桥命令协议无效", {
        error_code: "WPS_BRIDGE_COMMAND_SCHEMA_INVALID"
      });
      throw new Error("WPS_BRIDGE_COMMAND_SCHEMA_INVALID");
    }
    if (!command.request_id) {
      log("ERROR", "host.bridge.command.request_id_missing", "通信桥命令缺少请求 ID", {
        command: command.command || "", error_code: "WPS_REQUEST_ID_MISSING"
      });
      throw new Error("WPS_REQUEST_ID_MISSING");
    }
    if (!command.command) {
      log("ERROR", "host.bridge.command.command_missing", "通信桥命令缺少命令名称", {
        request_id: command.request_id, error_code: "WPS_REQUEST_COMMAND_MISSING"
      });
      throw new Error("WPS_REQUEST_COMMAND_MISSING");
    }
    let authorization = null;
    if (command.command === "apply" || command.command === "paper_apply") {
      authorization = command.authorization;
      if (!authorization || authorization.request_id !== command.request_id) {
        log("ERROR", "host.bridge.command.authorization_invalid", "一键排版命令缺少有效公网授权", {
          request_id: command.request_id, command: command.command,
          error_code: "WPS_APPLY_AUTHORIZATION_INVALID"
        });
        throw new Error("WPS_APPLY_AUTHORIZATION_INVALID");
      }
      if (!authorization.config_version) {
        log("ERROR", "host.bridge.command.config_version_invalid", "一键排版命令缺少服务器配置版本", {
          request_id: command.request_id, command: command.command,
          error_code: "WPS_APPLY_CONFIG_VERSION_REQUIRED"
        });
        throw new Error("WPS_APPLY_CONFIG_VERSION_REQUIRED");
      }
    }
    if (command.command === "paper_preview" || command.command === "paper_apply") {
      if (typeof command.paper_template_id !== "string" || !command.paper_template_id.trim()) {
        log("ERROR", "host.bridge.command.paper_template_missing", "论文命令缺少模板编号", {
          request_id: command.request_id, command: command.command,
          error_code: "PAPER_TEMPLATE_REQUIRED"
        });
        throw new Error("PAPER_TEMPLATE_REQUIRED");
      }
    }
    if (command.request_id === lastRequestId) {
      log("ERROR", "host.bridge.command.duplicate", "通信桥返回了重复命令", {
        request_id: command.request_id, command: command.command,
        command_sequence: command.command_sequence,
        error_code: "WPS_BRIDGE_COMMAND_DUPLICATE"
      });
      throw new Error("WPS_BRIDGE_COMMAND_DUPLICATE");
    }
    const commandSource = command.source == null ? "taskpane" : String(command.source);
    if (!["taskpane", "ribbon"].includes(commandSource)) {
      log("ERROR", "host.bridge.command.source_invalid", "通信桥命令来源无效", {
        request_id: command.request_id, command: command.command,
        error_code: "WPS_BRIDGE_COMMAND_SOURCE_INVALID"
      });
      throw new Error("WPS_BRIDGE_COMMAND_SOURCE_INVALID");
    }
    let formatWindow = 0;
    if (commandSource === "ribbon" && command.command === "apply") {
      try { formatWindow = presentationWindow(); }
      catch (error) {
        log("DEBUG", "format.toast.window.unavailable", "无法取得当前窗口句柄，改由本机核对前台窗口", {
          request_id: command.request_id, error_type: error?.name || "Error"
        });
      }
    }
    const requestContext = Object.freeze({
      request_id: command.request_id, command: command.command, source: commandSource,
      document_name: activeDocumentName(),
      config_version: authorization ? authorization.config_version : "",
      format_scope: command.format_scope || null,
      format_config: command.format_config || null,
      paper_template_id: command.paper_template_id || "",
      paper_profile_id: command.paper_profile_id || "",
      paper_profile_revision: Number.isInteger(command.paper_profile_revision) ? command.paper_profile_revision : 0,
      letterhead: command.letterhead || null,
      format_window: formatWindow,
      ribbon_document_path_hash: commandSource === "ribbon" ? String(command.document_path_hash || "") : ""
    });
    lastRequestId = command.request_id;
    const claim = { request_id: command.request_id, formatWindow };
    writeState({ ribbon_intent: null,
      active_request: Object.assign({}, contextDetails(requestContext), {
      request_id: requestContext.request_id, command: requestContext.command,
      request_status: "CLAIMED", error_code: ""
    }) }, claim);
    await flushStatePublication();
    log("INFO", "host.bridge.command.received", "Host 已收到通信桥命令", {
      ...contextDetails(requestContext), command: requestContext.command,
      command_sequence: command.command_sequence, host_generation: hostGeneration
    });
    try {
      await runCommand(requestContext.command, requestContext);
    } catch (_) {
      // runCommand records and publishes the operation-specific failure.
    } finally {
      log("INFO", "host.bridge.request.completed", "通信桥命令处理结束", {
        ...contextDetails(requestContext), command: requestContext.command, source: requestContext.source
      });
    }
  }

  async function runBridgeWaitLoop() {
    log("INFO", "host.bridge.wait.started", "Host 命令长请求已启动", {
      host_generation: hostGeneration, bridge_ready: true
    });
    while (bridgeRunning) {
      let result;
      try {
        result = await bridgeApi("/v1/bridge/host/wait", {
          host_context_id: hostContextId,
          host_generation: hostGeneration,
          timeout_seconds: 25
        }, null);
        bridgeReconnectAttempt = 0;
      } catch (error) {
        const errorCode = stableErrorCode(error, "WPS_BRIDGE_HOST_WAIT_FAILED");
        log("ERROR", "host.bridge.wait.failed", "Host 命令长请求失败", {
          host_generation: hostGeneration, error_code: errorCode,
          error_type: error && error.name ? error.name : "Error"
        });
        const waitError = new Error(errorCode);
        waitError.retryable = Boolean(error && error.retryable);
        throw waitError;
      }
      if (result.timed_out) continue;
      await runBridgeCommand(result.command);
    }
  }

  async function startBridgeSession() {
    while (started) {
      let stage = "bridge_register";
      hostContextId = `host-context-${randomId()}`;
      try {
        log("INFO", "host.bridge.register.start", "开始注册 Host 通信上下文", {
          reconnect_attempt: bridgeReconnectAttempt
        });
        const registrationDetails = { host_context_id: hostContextId };
        try {
          const version = String(app.Version || "");
          if (/^[0-9]{1,5}(?:\.[0-9]{1,5}){1,4}$/.test(version)) registrationDetails.wps_version = version;
        } catch (error) {
          log("DEBUG", "host.version.read.failed", "读取 WPS 宿主版本失败", {
            stage: "host_version", error_type: error && error.name ? error.name : "Error"
          });
        }
        const registration = await bridgeApi("/v1/bridge/host/register", registrationDetails, null);
        hostGeneration = registration.host_generation;
        bridgeRunning = true;
        bridgeReady = true;
        statePublishError = "";
        statePublishRetryable = false;
        statePublishChain = Promise.resolve();
        log("INFO", "host.bridge.register.completed", "Host 通信上下文注册完成", {
          host_generation: hostGeneration, state_revision: registration.state_revision,
          replaced: Boolean(registration.replaced), bridge_ready: true
        });
        if (!bridgeRunning || !bridgeReady) throw new Error("WPS_HOST_CONTEXT_REPLACED");
        stage = "state_publish";
        const displacedRequest = registration.last_request || null;
        const recoveryNotice = displacedRequest?.request_status === "UNKNOWN" && displacedRequest.source !== "ribbon"
          ? displacedRequest
          : (hostState.host_recovery_notice || null);
        writeState({
          status: "READY", stage: "ready", message: "WPS一键排版工具已就绪",
          quick_styles_auto_sync: null,
          host_ready: true, recognition_rows: [], compatibility_warnings: [],
          preview_comment_count: 0, preview_confirmed_count: 0, preview_review_count: 0,
          ribbon_intent: null,
          error_code: recoveryNotice?.error_code || "",
          active_request: null,
          last_request: displacedRequest,
          host_recovery_notice: recoveryNotice
        });
        await flushStatePublication();
        try {
          if (ribbonUI && typeof ribbonUI.Invalidate === "function") ribbonUI.Invalidate();
        } catch (error) {
          log("WARNING", "ribbon.invalidate.failed", "Ribbon 状态刷新失败", {
            error_code: "WPS_RIBBON_INVALIDATE_FAILED", error_type: error?.name || "Error"
          });
        }
        log("INFO", "host.start.completed", "Host Runtime 启动完成", {
          host_ready: true, host_generation: hostGeneration, bridge_ready: true
        });
        stage = "bridge_wait";
        await runBridgeWaitLoop();
      } catch (error) {
        const errorCode = stableErrorCode(error, "WPS_HOST_START_FAILED");
        bridgeRunning = false;
        bridgeReady = false;
        const staleHost = ["WPS_HOST_CONTEXT_REPLACED", "WPS_HOST_CONTEXT_MISMATCH", "WPS_HOST_GENERATION_MISMATCH"].includes(errorCode);
        if (staleHost || !error || error.retryable !== true) {
          started = false;
          log("ERROR", "host.start.rollback", staleHost
            ? "Host 已被新的运行实例取代，停止旧实例重连"
            : "Host 通信错误不可重试，停止自动重连", {
            stage, error_code: errorCode, host_generation: hostGeneration
          });
          log("ERROR", "host.start.failed", "Host Runtime 已停止", {
            stage, error_type: error && error.name ? error.name : "Error",
            error_code: errorCode, host_generation: hostGeneration
          });
          return;
        }
        const delayMs = Math.min(30000, 1000 * (2 ** Math.min(bridgeReconnectAttempt, 5)));
        bridgeReconnectAttempt += 1;
        log("WARNING", "host.bridge.reconnect.scheduled", "Host 通信暂时中断，将自动重连且不会重放旧命令", {
          stage, error_code: errorCode, error_type: error && error.name ? error.name : "Error",
          reconnect_attempt: bridgeReconnectAttempt, retry_delay_ms: delayMs,
          host_generation: hostGeneration
        });
        await sleep(delayMs);
      }
    }
  }

  function validateConfig() {
    if (!config.controlBaseUrl || !config.sessionToken) {
      log("ERROR", "host.config.missing", "WPS Control 配置缺失", {
        control_url_present: Boolean(config.controlBaseUrl),
        token_present: Boolean(config.sessionToken),
        error_code: "WPS_CONTROL_CONFIG_MISSING"
      });
      throw new Error("WPS_CONTROL_CONFIG_MISSING");
    }
    let controlUrl;
    try {
      controlUrl = new URL(config.controlBaseUrl);
    } catch (error) {
      log("ERROR", "host.config.url_invalid", "WPS Control URL 无法解析", {
        control_url_present: true, token_present: true,
        error_code: "WPS_CONTROL_URL_INVALID",
        error_type: error && error.name ? error.name : "Error"
      });
      throw new Error("WPS_CONTROL_URL_INVALID");
    }
    if (controlUrl.hostname !== "127.0.0.1" || !controlUrl.port) {
      log("ERROR", "host.config.endpoint_invalid", "WPS Control 必须使用带端口的 loopback 地址", {
        control_url_present: true, token_present: true,
        error_code: "WPS_CONTROL_ENDPOINT_INVALID"
      });
      throw new Error("WPS_CONTROL_ENDPOINT_INVALID");
    }
    log("INFO", "host.config.validated", "WPS Control 配置验证完成", {
      control_port: Number(controlUrl.port), token_present: true
    });
  }

  function start() {
    log("INFO", "host.start.enter", "Host Runtime 启动入口已进入", {});
    if (started) {
      log("INFO", "host.start.already_started", "Host Runtime 已启动，本次调用不重复初始化", {});
      return "already_started";
    }
    let stage = "config_validate";
    try {
      log("INFO", "host.config.validate.start", "开始验证 Host Runtime 配置", {});
      validateConfig();
      log("INFO", "host.config.validate.completed", "Host Runtime 配置验证完成", {});
      stage = "storage_initialize";
      log("INFO", "host.storage.initialize.start", "开始验证 PluginStorage", {});
      if (!app || !app.PluginStorage) throw new Error("WPS_PLUGIN_STORAGE_UNAVAILABLE");
      log("INFO", "host.storage.initialize.completed", "PluginStorage 验证完成", {});
      forceStatusBarVisible("startup", null);
      started = true;
      stage = "bridge_start";
      void startBridgeSession();
      log("INFO", "host.start.scheduled", "Host Runtime 后台通信已调度", {
        bridge_ready: false
      });
      return "started";
    } catch (error) {
      const errorCode = stableErrorCode(error, "WPS_HOST_START_FAILED");
      bridgeRunning = false;
      bridgeReady = false;
      started = false;
      log("ERROR", "host.start.rollback", "Host Runtime 启动已回滚", {
        stage, error_code: errorCode
      });
      log("ERROR", "host.start.failed", "Host Runtime 启动失败", {
        stage, error_type: error && error.name ? error.name : "Error",
        error_code: errorCode
      });
      throw new Error(errorCode);
    }
  }

  async function submitRibbonRestart(run, flushError) {
    const { request, restart } = run;
    const details = { request_id: restart.request_id, previous_request_id: request.request_id };
    let stage = "cancel";
    try {
      if (!run.confirmed) throw new Error(hostState.active_request?.error_code || "WPS_HOST_OUTCOME_UNKNOWN");
      stage = "publish";
      if (flushError) throw new Error(flushError);
      function checkHost() {
        if (!bridgeReady || !bridgeRunning || run.generation !== hostGeneration ||
            run.contextId !== hostContextId || run.owner !== globalObject.DocxToolHostRuntime) {
          throw new Error("WPS_RIBBON_ACTION_EXPIRED");
        }
      }
      stage = "profile";
      checkHost();
      const formatConfig = await activeRibbonFormatConfig(restart);
      stage = "document";
      if (await currentDocumentPathHash(false) !== restart.document_path_hash) {
        throw new Error("WPS_RIBBON_DOCUMENT_CHANGED");
      }
      checkHost();
      stage = "submit";
      await enqueueRibbonCommand("apply", restart, {
        format_config: formatConfig, format_scope: request.format_scope, host_context_id: run.contextId
      });
      log("INFO", "format.native.restart.submitted", "旧排版已安全结束，已提交新排版", {
        ...details, stage, duration_ms: Date.now() - restart.startedAt
      });
    } catch (error) {
      log("WARNING", "format.native.restart.blocked", "重排未确认提交，请核对旧任务回执、活动文档和连接", {
        ...details, stage, duration_ms: Date.now() - restart.startedAt,
        error_code: stableErrorCode(error, "WPS_COMMAND_FAILED"), error_type: error.name
      });
      if (run.confirmed) setRibbonStatus("未能确认重新排版，请检查当前文档和连接。", restart);
    }
  }

  function getApplyLabel() {
    if (!activeRibbonFormat?.accepting) return "一键排版";
    if (activeRibbonFormat.restart) return "正在重排";
    return activeRibbonFormat.cancelled ? "正在取消" : "重新排版";
  }

  function handleRibbonAction(id) {
    if (id === "cancel_apply" && !activeRibbonFormat) return;
    if ((id === "apply" || id === "cancel_apply") && activeRibbonFormat) {
      const run = activeRibbonFormat;
      if (run.accepting && !run.cancelled) {
        if (id === "apply") {
          run.restart = {
            request_id: `ribbon-${randomId()}`, command: "apply", source: "ribbon",
            document_path_hash: run.request.ribbon_document_path_hash, startedAt: Date.now()
          };
          log("INFO", "format.native.restart.requested", "已请求停止旧排版并重新排版", {
            request_id: run.restart.request_id, previous_request_id: run.request.request_id, stage: hostState.stage
          });
        }
        run.cancelled = true;
        log("INFO", "format.native.cancel.requested", "已请求取消当前顶部排版", contextDetails(run.request));
        setRibbonStatus(run.restart ? "正在停止上次排版…" : "正在取消排版…", run.request);
        invalidateRibbon();
      }
      return;
    }
    log("INFO", "ribbon.action.received", "收到 Ribbon 操作", {
      ...contextDetails(null), command: id, busy
    });
    if (id === "optional_tools" && !getActionEnabled(id)) {
      log("WARNING", "ribbon.optional_tools.blocked", "扩展功能未开启或当前操作尚未结束", {
        command: id, busy, error_code: getOptionalToolsLabel() ? "WPS_COMMAND_BUSY" : "WPS_MODE_DISABLED"
      });
      return;
    }
    if (id === "panel" || id === "optional_tools") {
      if (!started) {
        log("INFO", "host.start.lazy.enter", "状态面板正在补充启动 Host Runtime", {
          command: id, reason: "addin_load_not_observed", host_ready: false
        });
        try {
          const startResult = start();
          log("INFO", "host.start.lazy.scheduled", "状态面板已调度 Host Runtime 启动", {
            command: id, state: startResult, bridge_ready: false
          });
        } catch (error) {
          const errorCode = stableErrorCode(error, "WPS_HOST_START_FAILED");
          log("ERROR", "host.start.lazy.failed", "状态面板补充启动 Host Runtime 失败", {
            command: id, stage: "ribbon_panel", reason: "addin_load_not_observed",
            error_code: errorCode,
            error_type: error && error.name ? error.name : "Error"
          });
          throw new Error(errorCode);
        }
      }
      openTaskpane();
      return;
    }
    if (!started) {
      log("ERROR", "ribbon.action.blocked", "Host 尚未完成启动，Ribbon 业务命令被拒绝", {
        command: id, reason: "host_not_started", error_code: "WPS_HOST_NOT_STARTED",
        host_ready: false
      });
      throw new Error("WPS_HOST_NOT_STARTED");
    }
    const requestContext = Object.freeze({
      request_id: `ribbon-${randomId()}`, command: id, source: "ribbon",
      document_name: activeDocumentName()
    });
    log("INFO", "ribbon.action.started", "Ribbon 操作开始", Object.assign(contextDetails(requestContext), { command: id }));
    const dispatch = RIBBON_ACTIONS.has(id)
      ? dispatchRibbonAction(id, requestContext)
      : runCommand(id, requestContext);
    void dispatch.then(() => {
      log("INFO", "ribbon.action.completed", "Ribbon 操作完成", Object.assign(contextDetails(requestContext), { command: id }));
    }).catch((error) => {
      log("ERROR", "ribbon.action.failed", "Ribbon 操作失败", {
        ...contextDetails(requestContext), command: id,
        error_code: stableErrorCode(error, "WPS_COMMAND_FAILED")
      });
    });
  }

  function hideRibbonTaskpane(requestContext) {
    try {
      const storedId = taskpaneInstance ? null : readTaskpaneId(requestContext);
      const pane = taskpaneInstance || (storedId && typeof app?.GetTaskPane === "function"
        ? app.GetTaskPane(Number(storedId)) : null);
      if (!pane || pane.Visible === false) return;
      pane.Visible = false;
      if (pane.Visible !== false) throw new Error("WPS_TASKPANE_NOT_HIDDEN");
      log("INFO", "ribbon.taskpane.hide.completed", "已隐藏本插件任务窗格，继续使用顶部功能区", {
        ...contextDetails(requestContext)
      });
    } catch (error) {
      log("WARNING", "ribbon.taskpane.hide.failed", "未能隐藏本插件任务窗格，顶部操作仍可继续", {
        ...contextDetails(requestContext), error_code: stableErrorCode(error, "WPS_TASKPANE_NOT_HIDDEN")
      });
    }
  }

  async function dispatchRibbonAction(id, requestContext) {
    if (!getActionEnabled(id)) throw new Error("WPS_COMMAND_BUSY");
    ribbonDispatching = true;
    let activeContext = requestContext;
    try {
      hideRibbonTaskpane(activeContext);
      const requiresDocument = ["apply", "preview", "clear_preview", "add_letterhead"].includes(id);
      if (requiresDocument) {
        const documentPath = ["preview", "clear_preview", "add_letterhead"].includes(id) ? previewDocumentKey()
          : String(app?.ActiveDocument?.FullName || "");
        if (!documentPath) throw new Error("WPS_ACTIVE_DOCUMENT_MISSING");
        activeContext = Object.freeze({
          ...requestContext,
          document_path_hash: await sha256(normalizePath(documentPath))
        });
      }
      if (id === "format_settings") {
        const size = formatSettingsDialogSize();
        if (!app || typeof app.ShowDialog !== "function") throw new Error("WPS_FORMAT_SETTINGS_SHOW_DIALOG_UNAVAILABLE");
        const path = String(app?.ActiveDocument?.FullName || "");
        if (path) activeContext = Object.freeze({ ...activeContext, document_path_hash: await sha256(normalizePath(path)) });
        log("INFO", "ribbon.format_settings.show_dialog.start", "开始显示 Ribbon 格式设置中央窗口", {
          ...contextDetails(activeContext), dialog_width: size.width, dialog_height: size.height, modal: true
        });
        const opened = app.ShowDialog(
          formatSettingsDialogUrl(activeContext), "格式设置", size.width, size.height, true, false, 2, "", 10000, true, false, true
        );
        if (opened === false) throw new Error("WPS_FORMAT_SETTINGS_SHOW_DIALOG_UNAVAILABLE");
        return;
      }
      if (id === "apply") {
        showRibbonDialog("apply", activeContext);
        return;
      }
      if (id === "add_letterhead") {
        const inspectContext = Object.freeze({ ...activeContext, command: "inspect_letterhead" });
        const documentContext = await ensureDocxForCommand(inspectContext, "inspect_letterhead");
        documentContext.identity = activeContext.document_path_hash;
        if (documentContext.identity !== await currentDocumentPathHash(false, id)) throw new Error("WPS_RIBBON_DOCUMENT_CHANGED");
        const inspection = await runInspectLetterhead(inspectContext, documentContext);
        if (documentContext.identity !== await currentDocumentPathHash(false, id)) throw new Error("WPS_RIBBON_DOCUMENT_CHANGED");
        showRibbonDialog("add_letterhead", activeContext, { inspection });
        return;
      }
      if (id === "preview" || id === "clear_preview") {
        await enqueueRibbonCommand(id, activeContext);
        return;
      }
      throw new Error("WPS_COMMAND_UNKNOWN");
    } catch (error) {
      const code = stableErrorCode(error, "WPS_COMMAND_FAILED");
      try {
        // A dialog/submission error is not a Host command terminal receipt.
        // Preserve the previous receipt for its consumer and correlate this publication
        // with the new action. If a command was claimed during I/O, leave it alone.
        const active = readState().active_request;
        if (!busy && (!active || ["PASS", "FAIL", "UNKNOWN", "CANCELLED"].includes(active.request_status))) {
          writeState({ status: "FAIL", stage: "ribbon_action_failed", message: commandFailureMessage(code),
            error_code: code, active_request: null, last_request: active || readState().last_request || null }, activeContext);
          await flushStatePublication();
        }
      } catch (stateError) {
        log("ERROR", "ribbon.action.failure_state.failed", "Ribbon 操作失败状态发布失败", {
          ...contextDetails(activeContext), command: id, error_code: stableErrorCode(stateError, "WPS_BRIDGE_STATE_FLUSH_FAILED")
        });
      }
      setRibbonStatus(`操作未完成：${commandFailureMessage(code)}`, activeContext);
      if (id !== "apply" && typeof app?.alert === "function") app.alert(commandFailureMessage(code));
      throw new Error(code);
    } finally {
      ribbonDispatching = false;
      invalidateRibbon();
    }
  }

  function getActionEnabled(id) {
    if (id === "optional_tools") return Boolean(getOptionalToolsLabel()) && !busy && !ribbonDispatching;
    if (id === "panel") return true;
    if (id === "cancel_apply") return Boolean(activeRibbonFormat?.accepting && !activeRibbonFormat.cancelled);
    if (id === "apply" && activeRibbonFormat) return activeRibbonFormat.accepting && !activeRibbonFormat.cancelled;
    if (!started) return false;
    if (id === "health") return !busy;
    if (RIBBON_ACTIONS.has(id)) {
      if (!bridgeReady || busy || ribbonDispatching ||
          config.modeVisibility?.format === false) return false;
      if (id === "format_settings") return true;
      try {
        if (["preview", "clear_preview", "add_letterhead"].includes(id)) {
          const path = previewDocumentKey();
          return !/[\\/]/.test(path) || ["docx", "doc", "wps"].includes(documentFormat(path));
        }
        return ["docx", "doc", "wps"].includes(documentFormat(savedDocumentPath()));
      } catch (_) { return false; }
    }
    try {
      return !busy && ["docx", "doc", "wps"].includes(documentFormat(savedDocumentPath()));
    }
    catch (_) { return false; }
  }

  function invalidateRibbon() {
    try {
      if (ribbonUI && typeof ribbonUI.Invalidate === "function") ribbonUI.Invalidate();
    } catch (error) {
      log("WARNING", "ribbon.invalidate.failed", "Ribbon 状态刷新失败", {
        error_code: "WPS_RIBBON_INVALIDATE_FAILED", error_type: error?.name || "Error"
      });
    }
  }

  function setRibbonUI(value) {
    ribbonUI = value;
  }

  if (!globalObject.DocxToolEarlyLog) throw new Error("WPS_BOOTSTRAP_LOG_UNAVAILABLE");
  globalObject.DocxToolEarlyLog("INFO", "bootstrap", "runtime.config.detected", "WPS 运行配置已读取", {
    config_present: Boolean(globalObject.DocxToolWpsConfig),
    control_url_present: Boolean(config.controlBaseUrl),
    token_present: Boolean(config.sessionToken)
  });
  globalObject.DocxToolEarlyLog("INFO", "host", "host.runtime.loaded", "Host Runtime 脚本已加载", {
    application_available: Boolean(app), plugin_storage_available: Boolean(app && app.PluginStorage),
    bootstrap_id: bootstrapId, config_present: Boolean(globalObject.DocxToolWpsConfig),
    host_instance_id_short: hostInstanceIdShort
  });
  globalObject.DocxToolHostRuntime = Object.freeze({
    start,
    runCommand,
    getBusy: () => busy,
    getBridgeReady: () => bridgeReady,
    getHostGeneration: () => hostGeneration,
    getInstanceIdShort: () => hostInstanceIdShort,
    getStateSnapshot: () => JSON.parse(JSON.stringify(hostState)),
    setRibbonUI,
    handleRibbonAction,
    getOptionalToolsLabel,
    getApplyLabel,
    getActionEnabled
  });
})();
