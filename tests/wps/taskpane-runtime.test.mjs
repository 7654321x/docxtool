import {
  BOOTSTRAP_COMPLETE_SOURCE,
  FORMAT_CONFIG_SOURCE,
  HOST_SOURCE,
  MAIN_SOURCE,
  TASKPANE_KEY,
  TASKPANE_SOURCE,
  TASKPANE_VERSION_KEY,
  assert,
  bindingItem,
  completeBootstrap,
  createHash,
  makeComments,
  makeDocument,
  makeElement,
  makeHostHarness,
  makeParagraphRange,
  makeStorage,
  makeTaskpaneHarness,
  readFile,
  requestContext,
  sha256,
  test,
  vm,
  webcrypto,
} from "./support/wps-runtime-harness.mjs";

test("TaskPane resets the WPS viewport again after page load settles", () => {
  const harness = makeTaskpaneHarness({ host_ready: true, status: "READY", updated_at: "1" });

  assert.deepEqual(harness.scrollCalls, [[0, 0]]);
  assert.equal(harness.document.documentElement.scrollTop, 0);
  assert.equal(harness.document.body.scrollTop, 0);
  assert.equal(harness.elements.get("content").scrollTop, 0);

  harness.document.documentElement.scrollTop = 80;
  harness.document.body.scrollTop = 80;
  harness.elements.get("content").scrollTop = 80;
  harness.dispatchWindowEvent("load");
  harness.flushTimeouts();

  assert.deepEqual(harness.scrollCalls, [[0, 0], [0, 0]]);
  assert.equal(harness.document.documentElement.scrollTop, 0);
  assert.equal(harness.document.body.scrollTop, 0);
  assert.equal(harness.elements.get("content").scrollTop, 0);
  const completed = harness.logs.filter(
    (item) => item.event === "taskpane.viewport.reset.completed",
  );
  assert.deepEqual(completed.map((item) => item.details.stage), ["initial", "load_settled"]);
  assert.equal(completed[1].details.root_scroll_top, 0);
  assert.equal(completed[1].details.body_scroll_top, 0);
  assert.equal(completed[1].details.content_scroll_top, 0);
});

test("TaskPane renders protocol statuses in Chinese", async () => {
  const cases = [
    ["READY", "就绪"],
    ["RUNNING", "处理中"],
    ["PASS", "成功"],
    ["FAIL", "失败"],
  ];
  for (const [protocolStatus, displayStatus] of cases) {
    const harness = makeTaskpaneHarness({
      host_ready: true,
      status: protocolStatus,
      updated_at: "1",
    });
    await harness.flushAsync();
    assert.equal(harness.elements.get("status").textContent, displayStatus);
    assert.equal(harness.elements.get("status").dataset.status, protocolStatus);
  }

  const notReady = makeTaskpaneHarness({
    host_ready: false,
    status: "NOT_READY",
    updated_at: "1",
  });
  await notReady.flushAsync();
  assert.equal(notReady.elements.get("status").textContent, "未就绪");
});

test("TaskPane switches format and reader modes without submitting reader commands to HostBridge", async () => {
  const harness = makeTaskpaneHarness({ host_ready: true, status: "READY", updated_at: "1" });
  await harness.flushAsync();

  assert.deepEqual(harness.readerCalls, ["initialize"]);
  assert.equal(harness.elements.get("format_mode").hidden, false);
  assert.equal(harness.elements.get("reader_mode").hidden, true);
  harness.click("reader_mode_tab");
  await harness.flushAsync();
  assert.equal(harness.elements.get("format_mode").hidden, true);
  assert.equal(harness.elements.get("reader_mode").hidden, false);
  assert.ok(harness.readerCalls.includes("activate"));
  assert.equal(harness.commandRequests.length, 0);

  harness.click("format_mode_tab");
  await harness.flushAsync();
  assert.equal(harness.elements.get("format_mode").hidden, false);
  assert.equal(harness.elements.get("reader_mode").hidden, true);
  assert.ok(harness.readerCalls.includes("deactivate"));
  assert.equal(harness.commandRequests.length, 0);
});

test("TaskPane defaults to format mode and does not initialize disabled modes", async () => {
  const harness = makeTaskpaneHarness(
    { host_ready: true, status: "READY", updated_at: "1" },
    { modeVisibility: { format: true, paper: false, reader: false } },
  );
  await harness.flushAsync();

  assert.equal(harness.elements.get("format_mode_tab").hidden, false);
  assert.equal(harness.elements.get("paper_mode_tab").hidden, true);
  assert.equal(harness.elements.get("reader_mode_tab").hidden, true);
  assert.equal(harness.elements.get("format_mode").hidden, false);
  assert.equal(harness.elements.get("paper_mode").hidden, true);
  assert.equal(harness.elements.get("reader_mode").hidden, true);
  assert.equal(harness.elements.get("mode-tabs").hidden, true);
  assert.equal(
    harness.elements.get("mode-tabs").style.gridTemplateColumns,
    "repeat(1, minmax(0, 1fr))",
  );
  assert.deepEqual(harness.readerCalls, []);
  assert.ok(harness.elements.get("format_mode_tab").classList.values.has("primary"));
});

test("TaskPane cannot enter a disabled mode by clicking its hidden tab", async () => {
  const harness = makeTaskpaneHarness(
    { host_ready: true, status: "READY", updated_at: "1" },
    { modeVisibility: { format: true, paper: false, reader: false } },
  );
  await harness.flushAsync();
  harness.click("paper_mode_tab");
  await harness.flushAsync();

  assert.equal(harness.elements.get("format_mode").hidden, false);
  assert.equal(harness.elements.get("paper_mode").hidden, true);
  assert.equal(harness.readerCalls.length, 0);
});

test("TaskPane keyboard navigation skips disabled modes", async () => {
  const harness = makeTaskpaneHarness(
    { host_ready: true, status: "READY", updated_at: "1" },
    { modeVisibility: { format: true, paper: false, reader: true } },
  );
  await harness.flushAsync();
  let prevented = false;
  harness.dispatchElementEvent("mode-tabs", "keydown", {
    key: "ArrowRight",
    preventDefault() { prevented = true; },
  });
  await harness.flushAsync();

  assert.equal(prevented, true);
  assert.equal(harness.elements.get("format_mode").hidden, true);
  assert.equal(harness.elements.get("reader_mode").hidden, false);
  assert.ok(harness.readerCalls.includes("activate"));
});

test("TaskPane enables paper mode when its configuration switch is true", async () => {
  const harness = makeTaskpaneHarness(
    { host_ready: true, status: "READY", updated_at: "1" },
    { modeVisibility: { format: true, paper: true, reader: false } },
  );
  await harness.flushAsync();
  harness.click("paper_mode_tab");
  await harness.flushAsync();

  assert.equal(harness.elements.get("format_mode").hidden, true);
  assert.equal(harness.elements.get("paper_mode").hidden, false);
  assert.equal(harness.elements.get("mode-tabs").hidden, false);
  assert.equal(harness.elements.get("format_mode_tab").hidden, false);
  assert.ok(harness.elements.get("paper_mode_tab").classList.values.has("primary"));
  assert.equal(harness.elements.get("reader_mode_tab").hidden, true);
});

test("TaskPane shows the mode tabs when reader is the second enabled mode", async () => {
  const harness = makeTaskpaneHarness(
    { host_ready: true, status: "READY", updated_at: "1" },
    { modeVisibility: { format: true, paper: false, reader: true } },
  );
  await harness.flushAsync();

  assert.equal(harness.elements.get("mode-tabs").hidden, false);
  assert.equal(harness.elements.get("format_mode_tab").hidden, false);
  assert.equal(harness.elements.get("paper_mode_tab").hidden, true);
  assert.equal(harness.elements.get("reader_mode_tab").hidden, false);
  assert.equal(harness.elements.get("format_mode").hidden, false);
  assert.equal(harness.elements.get("paper_mode").hidden, true);
  assert.equal(harness.elements.get("reader_mode").hidden, true);
});

test("TaskPane activates the first enabled mode when format mode is disabled", async () => {
  const harness = makeTaskpaneHarness(
    { host_ready: true, status: "READY", updated_at: "1" },
    { modeVisibility: { format: false, paper: true, reader: false } },
  );
  await harness.flushAsync();

  assert.equal(harness.elements.get("format_mode_tab").hidden, true);
  assert.equal(harness.elements.get("paper_mode_tab").hidden, false);
  assert.equal(harness.elements.get("paper_mode").hidden, false);
  assert.ok(harness.elements.get("paper_mode_tab").classList.values.has("primary"));
  assert.equal(
    harness.elements.get("mode-tabs").style.gridTemplateColumns,
    "repeat(1, minmax(0, 1fr))",
  );
});

test("TaskPane keeps format mode available when all switches are false", async () => {
  const harness = makeTaskpaneHarness(
    { host_ready: true, status: "READY", updated_at: "1" },
    { modeVisibility: { format: false, paper: false, reader: false } },
  );
  await harness.flushAsync();

  assert.equal(harness.elements.get("format_mode_tab").hidden, false);
  assert.equal(harness.elements.get("format_mode").hidden, false);
  assert.equal(harness.elements.get("paper_mode_tab").hidden, true);
  assert.equal(harness.elements.get("reader_mode_tab").hidden, true);
  assert.deepEqual(harness.readerCalls, []);
});

test("TaskPane opens the central format settings dialog without hiding the main panel", async () => {
  const harness = makeTaskpaneHarness({ host_ready: true, status: "READY", updated_at: "1" });
  await harness.flushAsync();
  harness.click("format_settings");
  await harness.flushAsync();
  assert.equal(harness.elements.get("format_main_panel").hidden, false);
  assert.equal(harness.dialogCalls.length, 1, JSON.stringify({ events: harness.events(), error: harness.elements.get("error").textContent, message: harness.elements.get("message").textContent }));
  assert.match(harness.dialogCalls[0][0], /format-settings\.html\?v=20$/);
  assert.equal(harness.dialogCalls[0][1], "格式设置");
  assert.equal(harness.dialogCalls[0][4], true);
  assert.equal(harness.dialogCalls[0][5], false);
  assert.equal(harness.dialogCalls[0][9], true);
  assert.equal(harness.dialogCalls[0][11], true);
  assert.equal(harness.storage.getItem("docxtool_wps_format_config_draft_v1"), "");
});

test("TaskPane keeps Official settings dialog compact across screen sizes", async () => {
  const results = [];
  for (const screen of [
    { width: 1366, height: 768, availWidth: 1366, availHeight: 768 },
    { width: 1600, height: 900, availWidth: 1600, availHeight: 900 },
    { width: 1920, height: 1080, availWidth: 1920, availHeight: 1080 },
    { width: 2560, height: 1440, availWidth: 2560, availHeight: 1440 },
  ]) {
    const harness = makeTaskpaneHarness(
      { host_ready: true, status: "READY", updated_at: "1" },
      { availableScreen: screen },
    );
    await harness.flushAsync();
    harness.click("format_settings");
    await harness.flushAsync();

    const [, , width, height] = harness.dialogCalls[0];
    assert.ok(width <= screen.availWidth - 40);
    assert.ok(height <= screen.availHeight - 40);
    results.push({ width, height });
  }
  assert.deepEqual(results, [
    { width: 1080, height: 688 },
    { width: 1080, height: 720 },
    { width: 1080, height: 720 },
    { width: 1120, height: 760 },
  ]);
});

test("TaskPane refreshes the active template after settings are saved before Preview and Apply", async () => {
  const harness = makeTaskpaneHarness({ host_ready: true, status: "READY", updated_at: "1" });
  await harness.flushAsync(80);

  const updated = harness.getActiveFormatConfig();
  updated.page.margin_top_cm = 4;
  harness.setActiveFormatConfig(updated);
  harness.click("preview");
  await harness.flushAsync();

  const preview = harness.commandRequests.find((item) => item.command === "preview");
  assert.equal(preview.format_config.page.margin_top_cm, 4);
  assert.equal(preview.format_config.page.lines_per_page, 22);
  assert.equal(preview.format_config.page.grid_alignment, "文字对齐字符网络");
  assert.equal(preview.format_config.page_number.first_page, true);
  assert.equal(
    harness.bridgeCalls.filter((item) => item.path === "/v1/format/profiles/active").at(-1).cache,
    "no-store",
  );

  harness.pushState({
    host_ready: true,
    status: "PASS",
    active_request: {
      request_id: preview.request_id,
      command: "preview",
      request_status: "PASS",
    },
  });
  await harness.flushAsync();

  const updatedAgain = harness.getActiveFormatConfig();
  updatedAgain.page.margin_bottom_cm = 4.2;
  harness.setActiveFormatConfig(updatedAgain);
  harness.click("apply");
  await harness.flushAsync();

  const apply = harness.commandRequests.find((item) => item.command === "apply");
  assert.equal(apply.format_config.page.margin_top_cm, 4);
  assert.equal(apply.format_config.page.margin_bottom_cm, 4.2);
  assert.equal(
    harness.bridgeCalls.filter((item) => item.path === "/v1/format/profiles/active").at(-1).cache,
    "no-store",
  );
});

test("TaskPane times out a hanging format profile initialization without opening dialog", async () => {
  const harness = makeTaskpaneHarness(
    { host_ready: true, status: "READY", updated_at: "1" },
    { hangFormatInitialize: true },
  );
  await harness.flushAsync();
  harness.click("format_settings");
  await harness.flushAsync(80);
  assert.ok(harness.activeTimeoutDelays().includes(8000));
  harness.flushTimeouts();
  await harness.flushAsync(80);
  assert.equal(harness.dialogCalls.length, 0);
  assert.match(harness.elements.get("error").textContent, /本地服务/);
  assert.ok(harness.events().includes("wps.control.request.timeout"));
  assert.ok(harness.events().includes("wps.format_profile.initialize.timeout"));
});

test("TaskPane gives a 25-second state long poll a client deadline with grace", async () => {
  const harness = makeTaskpaneHarness(
    { host_ready: true, status: "READY", updated_at: "1" },
    { enableRequestTimeouts: true },
  );
  await harness.flushAsync(80);

  assert.ok(harness.activeTimeoutDelays().includes(28000));
  assert.equal(harness.events().includes("wps.control.request.timeout"), false);
});

test("TaskPane gives a 5-second state long poll an 8-second client deadline", async () => {
  const harness = makeTaskpaneHarness(
    { host_ready: true, status: "READY", updated_at: "1" },
    { enableRequestTimeouts: true },
  );
  await harness.flushAsync(30);
  harness.click("clear_preview");
  await harness.flushAsync();
  harness.pushState({ host_ready: true, status: "READY", updated_at: "2" });
  await harness.flushAsync(30);

  assert.ok(harness.activeTimeoutDelays().includes(8000));
  assert.equal(harness.events().includes("wps.control.request.timeout"), false);
});

test("TaskPane accepts a normal long-poll response before its client deadline", async () => {
  const harness = makeTaskpaneHarness(
    { host_ready: true, status: "READY", updated_at: "1" },
    { enableRequestTimeouts: true },
  );
  await harness.flushAsync(30);
  harness.pushState({ host_ready: true, status: "READY", updated_at: "2" });
  await harness.flushAsync(30);

  assert.equal(harness.events().includes("wps.control.request.timeout"), false);
  assert.equal(harness.stateWaiterCount, 1);
});

test("TaskPane aborts a state long poll only after its extended client deadline", async () => {
  const harness = makeTaskpaneHarness(
    { host_ready: true, status: "READY", updated_at: "1" },
    { enableRequestTimeouts: true },
  );
  await harness.flushAsync(30);
  harness.fireTimeout(28000);
  await harness.flushAsync(100);

  assert.ok(harness.events().includes("wps.control.request.timeout"));
  assert.ok(harness.events().includes("taskpane.bridge.state.wait.stopped"));
});

test("TaskPane submits panel_ready once after READY and load_settled", async () => {
  const harness = makeTaskpaneHarness({ host_ready: true, status: "READY", updated_at: "1" });
  await harness.flushAsync();

  assert.equal(harness.commandRequests.length, 0);
  assert.equal(harness.elements.get("preview").disabled, true);

  harness.dispatchWindowEvent("load");
  harness.flushTimeouts();
  await harness.flushAsync();

  assert.equal(harness.commandRequests.length, 1);
  const panelRequest = harness.commandRequests[0];
  assert.equal(panelRequest.command, "panel_ready");
  assert.equal(panelRequest.host_generation, 1);
  assert.equal(harness.elements.get("preview").disabled, true);

  harness.dispatchWindowEvent("load");
  harness.flushTimeouts();
  await harness.flushAsync();
  assert.equal(harness.commandRequests.length, 1);

  harness.pushState({
    host_ready: true,
    status: "READY",
    updated_at: "2",
    active_request: {
      request_id: panelRequest.request_id,
      command: "panel_ready",
      request_status: "CLAIMED",
    },
  });
  await harness.flushAsync();
  harness.pushState({
    host_ready: true,
    status: "READY",
    updated_at: "3",
    active_request: {
      request_id: panelRequest.request_id,
      command: "panel_ready",
      request_status: "PASS",
    },
  });
  await harness.flushAsync();

  assert.equal(harness.elements.get("preview").disabled, false);
  assert.equal(
    harness.events().filter((event) => event === "taskpane.panel_ready.submit.start").length,
    1,
  );
  assert.equal(
    harness.events().filter((event) => event === "taskpane.panel_ready.completed").length,
    1,
  );
  const snapshots = harness.logs.filter(
    (item) => item.event === "taskpane.panel_ready.layout.snapshot",
  );
  assert.deepEqual(snapshots.map((item) => item.details.stage), ["panel_ready_before", "panel_ready_after"]);
  assert.ok(snapshots.every((item) => item.details.window_screen_y === 120));
});

test("TaskPane records bounded first-load geometry, focus, and event-loop probes", () => {
  const harness = makeTaskpaneHarness({ host_ready: true, status: "READY", updated_at: "1" });

  const initial = harness.logs.find(
    (item) => item.event === "taskpane.layout.snapshot" && item.details.stage === "initial",
  );
  assert.equal(initial.details.inner_width, 380);
  assert.equal(initial.details.inner_height, 720);
  assert.equal(initial.details.header_top, 0);
  assert.equal(initial.details.header_height, 64);
  assert.equal(initial.details.header_clipped_top, false);
  assert.equal(initial.details.document_has_focus, true);
  assert.equal(initial.details.active_element_tag, "BODY");
  assert.equal(initial.details.top_element_id, "taskpane_header");
  assert.equal(initial.details.window_screen_x, 80);
  assert.equal(initial.details.window_screen_y, 120);
  assert.equal(initial.details.screen_width, 1920);
  assert.equal(initial.details.screen_avail_height, 1040);
  assert.equal(initial.details.physical_inner_width, 380);
  assert.equal(initial.details.physical_header_height, 64);
  assert.equal(initial.details.window_top_is_self, true);
  assert.equal(initial.details.frame_element_present, false);
  assert.equal(initial.details.header_transform, "none");

  const header = harness.elements.get("taskpane_header");
  header.rect.top = -64;
  header.rect.bottom = 0;
  harness.document.activeElement = harness.elements.get("content");
  harness.dispatchWindowEvent("resize");

  const clipped = harness.logs.find((item) => item.event === "taskpane.layout.header_clipped");
  assert.equal(clipped.details.stage, "resize");
  assert.equal(clipped.details.header_clipped_top, true);
  assert.equal(clipped.details.top_element_id, "content");
  assert.equal(clipped.details.error_code, "WPS_TASKPANE_HEADER_CLIPPED");

  harness.flushTimeouts();
  const probes = harness.logs.filter((item) => item.event === "taskpane.event_loop.probe");
  assert.deepEqual(probes.map((item) => item.details.scheduled_delay_ms), [100, 500, 1000]);
  assert.ok(probes.every((item) => item.details.timer_drift_ms >= 0));
  assert.ok(probes.every((item) => item.details.state_wait_in_flight === true));

  harness.dispatchWindowEvent("pagehide", { persisted: false });
  harness.dispatchWindowEvent("beforeunload");
  harness.dispatchWindowEvent("unload");
  assert.ok(harness.events().includes("taskpane.lifecycle.pagehide"));
  assert.ok(harness.events().includes("taskpane.lifecycle.beforeunload"));
  assert.ok(harness.events().includes("taskpane.lifecycle.unload"));
});

test("TaskPane blocks not-ready and busy states with distinct events", async () => {
  const notReady = makeTaskpaneHarness({
    host_ready: false,
    status: "NOT_READY",
    updated_at: "1",
  });
  await notReady.flushAsync();
  notReady.click("preview");
  await notReady.flushAsync();
  assert.ok(notReady.events().includes("taskpane.request.blocked.host_not_ready"));
  assert.equal(notReady.elements.get("error").textContent, "WPS 主服务尚未就绪，请关闭 WPS 后重新打开。");

  const busy = makeTaskpaneHarness({ host_ready: true, status: "READY", updated_at: "1" });
  await busy.flushAsync();
  busy.click("clear_preview");
  await busy.flushAsync();
  busy.click("preview");
  await busy.flushAsync();
  assert.ok(busy.events().includes("taskpane.request.blocked.busy"));
  assert.equal(busy.elements.get("error").textContent, "当前已有操作正在处理，请稍候。");
});

test("TaskPane submits through the bridge and observes claim and completion", async () => {
  const harness = makeTaskpaneHarness({ host_ready: true, status: "READY", updated_at: "1" });
  await harness.flushAsync();
  harness.dispatchWindowEvent("load");
  harness.flushTimeouts();
  await harness.flushAsync();
  const panelRequest = harness.commandRequests.find((item) => item.command === "panel_ready");
  harness.pushState({
    host_ready: true,
    status: "READY",
    active_request: {
      request_id: panelRequest.request_id,
      command: "panel_ready",
      request_status: "PASS",
    },
  });
  await harness.flushAsync();
  harness.click("preview");
  await harness.flushAsync();
  const clicked = harness.logs.find((item) => item.event === "taskpane.action.clicked");
  assert.equal(clicked.details.command, "preview");
  assert.equal(clicked.details.window_screen_y, 120);
  assert.equal(clicked.details.header_top, 0);
  const request = harness.commandRequests.find((item) => item.command === "preview");
  assert.equal(request.command, "preview");
  assert.equal(request.host_generation, 1);
  assert.ok(harness.events().includes("taskpane.bridge.command.submit.completed"));

  harness.pushState({
    host_ready: true,
    status: "RUNNING",
    updated_at: "2",
    active_request: {
      request_id: request.request_id,
      command: "preview",
      request_status: "CLAIMED",
    },
  });
  await harness.flushAsync();
  harness.pushState({
    host_ready: true,
    status: "PASS",
    updated_at: "3",
    active_request: {
      request_id: request.request_id,
      command: "preview",
      request_status: "PASS",
    },
  });
  await harness.flushAsync();
  assert.ok(harness.events().includes("taskpane.request.claimed"));
  assert.ok(harness.events().includes("taskpane.request.completed"));
  assert.deepEqual(
    harness.logs
      .filter((item) => item.event === "taskpane.command.layout.snapshot")
      .filter((item) => item.details.command === "preview")
      .map((item) => item.details.stage),
    ["request_prepare", "request_claimed", "request_completed"],
  );
  assert.equal(harness.elements.get("preview").disabled, false);
});

test("TaskPane uses the five-second ACK wait after command enqueue", async () => {
  const ready = { host_ready: true, status: "READY", updated_at: "1" };
  const harness = makeTaskpaneHarness(ready);
  await harness.flushAsync();
  harness.click("clear_preview");
  await harness.flushAsync();

  harness.pushState(ready);
  await harness.flushAsync();

  const stateWaits = harness.bridgeCalls.filter(
    (item) => item.path === "/v1/bridge/state/wait",
  );
  assert.equal(stateWaits.at(-1).body.timeout_seconds, 5);
});

test("Current TaskPane cannot submit official apply or select an apply range", async () => {
  const ready = { host_ready: true, status: "READY", updated_at: "1" };
  const harness = makeTaskpaneHarness(ready, { hideOfficialApply: true });
  await harness.flushAsync();
  assert.equal(harness.elements.get("apply").disabled, true);
  assert.equal(harness.elements.get("apply").listeners.has("click"), false);
  assert.equal(harness.elements.get("format_scope_trigger").listeners.has("click"), false);
  assert.ok(harness.events().includes("taskpane.apply.ribbon_only"));
  assert.equal(harness.elements.get("preview").listeners.has("click"), true);
  assert.equal(harness.elements.get("format_settings").listeners.has("click"), true);
  assert.equal(harness.elements.get("paper_apply").listeners.has("click"), true);
  assert.equal(harness.commandRequests.some(({ command }) => command === "apply"), false);
});

test("TaskPane sends a pre-format page scope only for specified pages", async () => {
  const ready = { host_ready: true, status: "READY", updated_at: "1" };
  const scoped = makeTaskpaneHarness(ready);
  await scoped.flushAsync();
  scoped.elements.get("format_scope_mode").value = "pre_format_pages";
  scoped.elements.get("format_page_spec").value = "3,5-6";
  scoped.click("apply");
  await scoped.flushAsync();
  const scopedRequest = scoped.commandRequests.find((item) => item.command === "apply");
  assert.deepEqual(
    JSON.parse(JSON.stringify(scopedRequest.format_scope)),
    { mode: "pre_format_pages", page_spec: "3,5-6" },
  );

  const whole = makeTaskpaneHarness(ready);
  await whole.flushAsync();
  whole.click("apply");
  await whole.flushAsync();
  const wholeRequest = whole.commandRequests.find((item) => item.command === "apply");
  assert.equal(wholeRequest.format_scope, null);
});

test("TaskPane validates and submits the add-letterhead form in Chinese", async () => {
  const harness = makeTaskpaneHarness({ host_ready: true, status: "READY", updated_at: "1" });
  await harness.flushAsync();
  harness.click("add_letterhead");
  await harness.flushAsync();
  const inspectRequest = harness.commandRequests.find(
    (item) => item.command === "inspect_letterhead",
  );
  assert.ok(inspectRequest);
  harness.pushState({
    host_ready: true,
    status: "PASS",
    active_request: {
      request_id: inspectRequest.request_id,
      command: "inspect_letterhead",
      request_status: "PASS",
    },
    letterhead_inspection: { status: "none", exists: false, fields: null },
  });
  await harness.flushAsync();

  harness.elements.get("letterhead_mark").value = "测试机关文件";
  harness.elements.get("letterhead_number_agency").value = "测发";
harness.elements.get("letterhead_number_year").value = "2026";
harness.elements.get("letterhead_number_sequence").value = "1";
  harness.elements.get("letterhead_signer").value = "张三";
  harness.elements.get("letterhead_separator").value = "star";
  harness.click("letterhead_confirm");
  await harness.flushAsync();
  const request = harness.commandRequests.find(
    (item) => item.command === "add_letterhead",
  );
  assert.deepEqual(JSON.parse(JSON.stringify(request.letterhead)), {
    mark_text: "测试机关文件",
    document_number: "测发〔2026〕1号",
    signer: "张三",
    separator_style: "star",
    replace_existing: false,
  });

  const invalid = makeTaskpaneHarness({ host_ready: true, status: "READY", updated_at: "1" });
  await invalid.flushAsync();
  invalid.elements.get("letterhead_mark").value = "测试机关文件";
  invalid.elements.get("letterhead_number_agency").value = "格式错误";
invalid.elements.get("letterhead_number_year").value = "";
invalid.elements.get("letterhead_number_sequence").value = "";
  invalid.click("letterhead_confirm");
  await invalid.flushAsync();
  assert.match(
    invalid.elements.get("letterhead_form_error").textContent,
    /请填写四位年份/,
  );
});

test("TaskPane confirms before replacing an inspected existing letterhead", async () => {
  const harness = makeTaskpaneHarness({
    host_ready: true,
    status: "PASS",
    letterhead_inspection: {
      status: "managed",
      exists: true,
      replaceable: true,
      fields: {
        mark_text: "旧机关文件",
        document_number: "旧发〔2026〕1号",
        signer: "",
        separator_style: "straight",
      },
    },
  });
  let confirmed = 0;
  harness.context.confirm = () => {
    confirmed += 1;
    return true;
  };
  await harness.flushAsync();
  harness.elements.get("letterhead_mark").value = "新机关文件";
  harness.elements.get("letterhead_number_agency").value = "新发";
harness.elements.get("letterhead_number_year").value = "2026";
harness.elements.get("letterhead_number_sequence").value = "2";
  harness.click("letterhead_confirm");
  await harness.flushAsync();

  const request = harness.commandRequests.find(
    (item) => item.command === "add_letterhead",
  );
  assert.equal(confirmed, 1);
  assert.equal(request.letterhead.replace_existing, true);
});

test("TaskPane rejects an empty specified page range in Chinese", async () => {
  const harness = makeTaskpaneHarness({ host_ready: true, status: "READY", updated_at: "1" });
  await harness.flushAsync();
  harness.elements.get("format_scope_mode").value = "pre_format_pages";
  harness.elements.get("format_page_spec").value = "   ";

  harness.click("apply");
  await harness.flushAsync();

  assert.equal(
    harness.commandRequests.some((item) => item.command === "apply"),
    false,
  );
  assert.equal(harness.elements.get("message").textContent, "请输入有效页码范围。");
});

test("TaskPane accepts a terminal panel_ready PASS that arrives after ACK timeout", async () => {
  const ready = { host_ready: true, status: "READY", updated_at: "1" };
  const harness = makeTaskpaneHarness(ready, { nowMs: 1000 });
  await harness.flushAsync();
  harness.dispatchWindowEvent("load");
  harness.flushTimeouts();
  await harness.flushAsync();
  const panelRequest = harness.commandRequests.find((item) => item.command === "panel_ready");

  harness.advanceTime(5001);
  harness.pushState(ready);
  await harness.flushAsync(50);
  assert.ok(harness.events().includes("taskpane.request.timeout"));

  harness.pushState({
    host_ready: true,
    status: "READY",
    updated_at: "2",
    last_request: {
      request_id: panelRequest.request_id,
      command: "panel_ready",
      request_status: "PASS",
    },
  });
  await harness.flushAsync(50);

  assert.ok(harness.events().includes("taskpane.panel_ready.completed"));
  assert.equal(harness.elements.get("preview").disabled, false);
  assert.equal(harness.elements.get("apply").disabled, false);
});

test("TaskPane keeps a late terminal panel_ready FAIL disabled and ignores duplicates", async () => {
  const ready = { host_ready: true, status: "READY", updated_at: "1" };
  const harness = makeTaskpaneHarness(ready, { nowMs: 1000 });
  await harness.flushAsync();
  harness.dispatchWindowEvent("load");
  harness.flushTimeouts();
  await harness.flushAsync();
  const panelRequest = harness.commandRequests.find((item) => item.command === "panel_ready");

  harness.advanceTime(5001);
  harness.pushState(ready);
  await harness.flushAsync(50);
  const failureState = {
    host_ready: true,
    status: "FAIL",
    updated_at: "2",
    last_request: {
      request_id: panelRequest.request_id,
      command: "panel_ready",
      request_status: "FAIL",
      error_code: "WPS_PANEL_READY_FAILED",
    },
  };
  harness.pushState(failureState);
  await harness.flushAsync(50);
  harness.pushState(failureState);
  await harness.flushAsync(50);

  assert.equal(
    harness.events().filter((event) => event === "taskpane.panel_ready.failed").length,
    1,
  );
  assert.equal(harness.elements.get("preview").disabled, true);
  assert.equal(harness.elements.get("apply").disabled, true);
});

test("TaskPane ignores an unrelated terminal state while waiting for panel_ready", async () => {
  const ready = { host_ready: true, status: "READY", updated_at: "1" };
  const harness = makeTaskpaneHarness(ready, { nowMs: 1000 });
  await harness.flushAsync();
  harness.dispatchWindowEvent("load");
  harness.flushTimeouts();
  await harness.flushAsync();

  harness.advanceTime(5001);
  harness.pushState(ready);
  await harness.flushAsync(50);
  harness.pushState({
    host_ready: true,
    status: "PASS",
    updated_at: "2",
    last_request: {
      request_id: "unrelated-request",
      command: "clear_preview",
      request_status: "PASS",
    },
  });
  await harness.flushAsync(50);

  assert.equal(harness.events().includes("taskpane.panel_ready.completed"), false);
  assert.equal(harness.elements.get("preview").disabled, true);
  assert.equal(harness.bridgeCalls.filter((item) => item.path === "/v1/bridge/command").length, 1);
});

test("TaskPane stops a panel_ready wait at thirty seconds and prepares a fresh pane", async () => {
  const ready = { host_ready: true, status: "READY", updated_at: "1" };
  const harness = makeTaskpaneHarness(ready, { nowMs: 1000 });
  await harness.flushAsync();
  harness.dispatchWindowEvent("load");
  harness.flushTimeouts();
  await harness.flushAsync();

  harness.advanceTime(29999);
  harness.timeoutStateWait();
  await harness.flushAsync(50);
  assert.equal(harness.events().includes("taskpane.panel_ready.terminal_timeout"), false);
  assert.equal(harness.stateWaiterCount, 1);

  harness.advanceTime(1);
  harness.timeoutStateWait();
  await harness.flushAsync(50);

  assert.equal(
    harness.events().filter((event) => event === "taskpane.panel_ready.terminal_timeout").length,
    1,
  );
  assert.equal(harness.stateWaiterCount, 0);
  assert.equal(harness.values.get("docxtool_wps_taskpane_id_v1"), "");
  assert.equal(harness.values.get("docxtool_wps_taskpane_version_v1"), "");
  assert.equal(harness.elements.get("error").textContent, "WPS 工作区初始化超时，请关闭 WPS 后重新打开。");
  assert.match(harness.elements.get("message").textContent, /关闭 WPS 后重新打开/);
  assert.equal(harness.elements.get("preview").disabled, true);
  assert.equal(harness.elements.get("apply").disabled, true);
});

test("TaskPane releases an ordinary command after the five-second ACK timeout", async () => {
  const ready = { host_ready: true, status: "READY", updated_at: "1" };
  const harness = makeTaskpaneHarness(ready, { nowMs: 1000 });
  await harness.flushAsync();
  harness.click("clear_preview");
  await harness.flushAsync();

  harness.advanceTime(5001);
  harness.pushState(ready);
  await harness.flushAsync(50);
  harness.click("clear_preview");
  await harness.flushAsync();

  assert.equal(harness.commandRequests.filter((item) => item.command === "clear_preview").length, 2);
  assert.equal(
    harness.events().filter((event) => event === "taskpane.request.timeout").length,
    1,
  );
  assert.equal(harness.events().includes("taskpane.panel_ready.terminal_timeout"), false);
});

test("TaskPane summary separates confirmed, review, and unresolved preview items", async () => {
  const harness = makeTaskpaneHarness({
    host_ready: true,
    status: "PASS",
    updated_at: "1",
    preview_comment_count: 2,
    preview_confirmed_count: 1,
    preview_review_count: 1,
    recognition: {
      document_mode: "NORMAL",
      block_count: 3,
      unresolved_count: 1,
    },
    recognition_rows: [],
  });
  await harness.flushAsync();

  assert.match(harness.elements.get("summary").textContent, /识别 3 项/);
  assert.match(harness.elements.get("summary").textContent, /文档模式 普通公文/);
  assert.doesNotMatch(harness.elements.get("summary").textContent, /NORMAL/);
  assert.match(harness.elements.get("summary").textContent, /批注 2/);
  assert.match(harness.elements.get("summary").textContent, /确认 1/);
  assert.match(harness.elements.get("summary").textContent, /复核 1/);
  assert.match(harness.elements.get("summary").textContent, /未定位 1/);
});

test("TaskPane groups recognition rows into role counts with confirmation and review badges", async () => {
  const harness = makeTaskpaneHarness({
    host_ready: true,
    status: "PASS",
    updated_at: "1",
    recognition: { document_mode: "NORMAL", block_count: 3, unresolved_count: 0 },
    recognition_rows: [
      { role_name: "一级标题", binding_status: "confirmed", review_level: "confirmed" },
      { role_name: "一级标题", binding_status: "confirmed", review_level: "confirmed" },
      { role_name: "附件", binding_status: "review", review_level: "review" },
    ],
  });
  await harness.flushAsync();

  assert.equal(harness.elements.get("rows").children.length, 2);
  assert.match(harness.elements.get("rows").children[0].textContent, /一级标题 2 项 已确认/);
  assert.match(harness.elements.get("rows").children[1].textContent, /附件 1 项 待复核 1 项/);
  assert.match(harness.elements.get("rows").children[0].innerHTML, /recognition-pill/);
  assert.match(harness.elements.get("rows").children[1].innerHTML, /recognition-review/);
});


test("TaskPane mixed role never marks whole group confirmed", async () => {
  const harness = makeTaskpaneHarness({
    host_ready: true, status: "PASS", updated_at: "1",
    recognition: {document_mode: "NORMAL", block_count: 3, unresolved_count: 1},
    recognition_rows: [
      {role_name: "标题", binding_status: "confirmed", review_level: "confirmed"},
      {role_name: "标题", binding_status: "review", review_level: "review"},
      {role_name: "标题", binding_status: "unresolved", review_level: "unresolved"},
    ],
  });
  await harness.flushAsync();
  const item = harness.elements.get("rows").children[0];
  assert.match(item.textContent, /已确认 1 项/);
  assert.match(item.textContent, /待复核 1 项/);
  assert.match(item.textContent, /未定位 1 项/);
  assert.doesNotMatch(item.textContent, /3 项 已确认$/);
  assert.doesNotMatch(item.innerHTML, /#check/);
});

test("TaskPane never exposes an internal type id when no Chinese role is supplied", async () => {
  const harness = makeTaskpaneHarness({
    host_ready: true,
    status: "PASS",
    updated_at: "1",
    recognition: { document_mode: "UNKNOWN", block_count: 1, unresolved_count: 0 },
    recognition_rows: [{
      paragraph_index: 0,
      type_id: "internal_future_type",
      role_name: "",
      confidence: 0.9,
      binding_status: "confirmed",
      review_level: "confirmed",
    }],
  });
  await harness.flushAsync();

  assert.match(harness.elements.get("rows").children[0].textContent, /未知/);
  assert.doesNotMatch(
    harness.elements.get("rows").children[0].textContent,
    /internal_future_type/,
  );
});

test("TaskPane keeps local formatting available while registration is pending", async () => {
  const ready = { host_ready: true, status: "READY", updated_at: "1" };
  const harness = makeTaskpaneHarness(ready, {
    machine: { machine_code: "DCT-1111-2222-3333-4444", registration_status: "pending", local_apply_available: true },
  });
  await harness.flushAsync();
  harness.dispatchWindowEvent("load");
  harness.flushTimeouts();
  await harness.flushAsync();
  const panelRequest = harness.commandRequests.find((item) => item.command === "panel_ready");
  assert.ok(panelRequest);
  harness.pushState({
    host_ready: true, status: "READY",
    active_request: { request_id: panelRequest.request_id, command: "panel_ready", request_status: "PASS" },
  });
  await harness.flushAsync();
  assert.equal(harness.elements.get("apply").disabled, false);
  assert.equal(harness.elements.get("paper_apply").disabled, false);
  assert.equal(harness.bridgeCalls.filter((item) => item.path.startsWith("/v1/account")).length, 0);
});

test("TaskPane does not invent pending public result uploads for local PASS", async () => {
  const harness = makeTaskpaneHarness({
    host_ready: true, status: "PASS", updated_at: "1",
    active_request: { request_id: "local-apply", command: "apply", request_status: "PASS" },
  });
  await harness.flushAsync();
  assert.equal(harness.elements.get("status").textContent, "成功");
  assert.doesNotMatch(harness.elements.get("warnings").textContent, /待联网同步|公网补报/);
  assert.equal(harness.events().includes("taskpane.result.sync.pending"), false);
});

test("TaskPane logs bridge command failure before request summary", async () => {
  const harness = makeTaskpaneHarness(
    { host_ready: true, status: "READY", updated_at: "1" },
    { commandFailure: "WPS_COMMAND_BUSY" },
  );
  await harness.flushAsync(30);
  harness.click("clear_preview");
  await harness.flushAsync();
  const specific = harness.events().indexOf("taskpane.bridge.command.submit.failed");
  const summary = harness.events().indexOf("taskpane.request.failed");
  assert.ok(specific >= 0);
  assert.ok(summary > specific);
  assert.equal(harness.elements.get("error").textContent, "当前已有操作正在处理，请稍候。");
});

test("TaskPane distinguishes an invalid bridge command response", async () => {
  const harness = makeTaskpaneHarness(
    { host_ready: true, status: "READY", updated_at: "1" },
    { invalidJsonPath: "/v1/bridge/command" },
  );
  await harness.flushAsync(30);
  harness.click("clear_preview");
  await harness.flushAsync();
  const specific = harness.events().indexOf("taskpane.bridge.command.submit.failed");
  const summary = harness.events().indexOf("taskpane.request.failed");
  assert.ok(specific >= 0);
  assert.ok(summary > specific);
  assert.equal(harness.elements.get("error").textContent, "本地服务响应异常，请关闭 WPS 后重新打开。");
});

test("TaskPane stops when its initial state long request fails", async () => {
  const harness = makeTaskpaneHarness(
    { host_ready: true, status: "READY", updated_at: "1" },
    { stateWaitFailure: "WPS_BRIDGE_STATE_UNAVAILABLE" },
  );
  await harness.flushAsync();

  assert.equal(harness.elements.get("preview").disabled, true);
  assert.equal(
    harness.events().filter((event) => event === "taskpane.bridge.state.wait.failed").length,
    1,
  );
  assert.equal(
    harness.events().filter((event) => event === "taskpane.bridge.state.wait.stopped").length,
    1,
  );
  assert.equal(harness.stateWaiterCount, 0);
  assert.equal(harness.values.get("docxtool_wps_taskpane_id_v1"), "");
  assert.equal(harness.values.get("docxtool_wps_taskpane_version_v1"), "");
  assert.ok(harness.events().includes("taskpane.bridge.state.wait.recovery_prepared"));
});

test("TaskPane rejects an invalid machine registration state", async () => {
  const harness = makeTaskpaneHarness(
    { host_ready: true, status: "READY", updated_at: "1" },
    { machine: { machine_code: "DCT-1111-2222-3333-4444", registration_status: "bad", local_apply_available: true } },
  );
  await harness.flushAsync();
  assert.equal(harness.elements.get("preview").disabled, true);
  assert.equal(harness.events().filter((event) => event === "taskpane.machine.state.invalid").length, 1);
  assert.equal(harness.events().filter((event) => event === "taskpane.bridge.state.wait.stopped").length, 1);
  assert.equal(harness.stateWaiterCount, 0);
});

test("TaskPane stops after the first runtime state long-request failure", async () => {
  const harness = makeTaskpaneHarness({ host_ready: true, status: "READY", updated_at: "1" });
  await harness.flushAsync();
  harness.failNextStateWait("WPS_BRIDGE_STATE_UNAVAILABLE");
  await harness.flushAsync();

  assert.equal(harness.elements.get("preview").disabled, true);
  assert.equal(
    harness.events().filter((event) => event === "taskpane.bridge.state.wait.failed").length,
    1,
  );
  assert.equal(
    harness.events().filter((event) => event === "taskpane.bridge.state.wait.stopped").length,
    1,
  );
  assert.equal(harness.stateWaiterCount, 0);
});

test("Idle TaskPane keeps one long request and does not touch WPS objects", async () => {
  const harness = makeTaskpaneHarness({ host_ready: true, status: "READY", updated_at: "1" });
  await harness.flushAsync();

  assert.equal(harness.stateWaiterCount, 1);
  assert.equal(harness.activeDocumentReads, 0);
  assert.deepEqual(harness.storage.getCalls, [
    "docxtool_wps_format_config_current_v1",
  ]);
  assert.equal(TASKPANE_SOURCE.includes("setInterval("), false);
  assert.equal(HOST_SOURCE.includes("setInterval("), false);
});

test("TaskPane terminates a pending command when Host generation changes", async () => {
  const harness = makeTaskpaneHarness({ host_ready: true, status: "READY", updated_at: "1" });
  await harness.flushAsync();
  harness.click("preview");
  await harness.flushAsync();
  const request = harness.commandRequests[0];

  harness.pushState(
    { host_ready: false, status: "NOT_READY", error_code: "WPS_HOST_CONTEXT_REPLACED" },
    { generationChanged: true, generation: 2 },
  );
  await harness.flushAsync();

  assert.ok(harness.events().includes("taskpane.bridge.host_generation.changed"));
  assert.ok(harness.events().includes("taskpane.request.failed.host_replaced"));
  assert.equal(harness.elements.get("error").textContent, "WPS 状态已更新，请关闭 WPS 后重新打开。");
  assert.ok(request.request_id);
});

test("TaskPane shows one recovery warning per mode when a delivered command has unknown outcome", async () => {
  const notice = {
    request_id: "request-uncertain",
    command: "apply",
    request_status: "UNKNOWN",
    error_code: "WPS_HOST_OUTCOME_UNKNOWN",
  };
  const harness = makeTaskpaneHarness({
    host_ready: true,
    status: "READY",
    updated_at: "1",
    last_request: notice,
    host_recovery_notice: notice,
  });
  await harness.flushAsync();

  const checkSingleWarning = (pattern) => {
    for (const prefix of ["", "paper_"]) {
      assert.equal(harness.elements.get(prefix + "message").textContent, "");
      assert.match(harness.elements.get(prefix + "error").textContent, pattern);
    }
  };
  checkSingleWarning(/结果待确认.*检查当前文档/);

  harness.pushState({
    host_ready: true,
    status: "READY",
    last_request: { request_id: "panel-ready", command: "panel_ready", request_status: "PASS" },
    host_recovery_notice: notice,
  });
  await harness.flushAsync();

  checkSingleWarning(/结果待确认.*检查当前文档/);

  harness.pushState({
    host_ready: false,
    status: "READY",
    host_recovery_notice: { ...notice, error_code: "" },
    error_code: "WPS_TRANSACTION_RECOVERY_REQUIRED",
  });
  await harness.flushAsync();
  checkSingleWarning(/保留当前文档和备份/);

  harness.pushState({
    host_ready: true,
    status: "READY",
    last_request: notice,
    host_recovery_notice: null,
    stage: "paper_format",
  });
  await harness.flushAsync();
  assert.equal(harness.elements.get("error").textContent, "");
  assert.equal(harness.elements.get("paper_error").textContent, "");
  assert.ok(harness.commandRequests.every((request) => request.command !== "apply"));
});

test("TaskPane submits panel_ready again after Host generation changes", async () => {
  const ready = { host_ready: true, status: "READY", updated_at: "1" };
  const harness = makeTaskpaneHarness(ready);
  await harness.flushAsync();
  harness.dispatchWindowEvent("load");
  harness.flushTimeouts();
  await harness.flushAsync();
  const firstPanelRequest = harness.commandRequests.find((item) => item.command === "panel_ready");
  harness.pushState({
    host_ready: true,
    status: "READY",
    active_request: {
      request_id: firstPanelRequest.request_id,
      command: "panel_ready",
      request_status: "PASS",
    },
  });
  await harness.flushAsync();

  harness.pushState(ready, { generationChanged: true, generation: 2 });
  await harness.flushAsync();

  const panelRequests = harness.commandRequests.filter((item) => item.command === "panel_ready");
  assert.equal(panelRequests.length, 2);
  assert.equal(panelRequests[1].host_generation, 2);
  assert.notEqual(panelRequests[1].request_id, firstPanelRequest.request_id);
  assert.equal(harness.elements.get("preview").disabled, true);
});

test("Host and TaskPane keep local evidence when log transport is unavailable", () => {
  const host = makeHostHarness({ transport: false });
  assert.throws(() => host.runtime.start(), /WPS_CONTROL_CONFIG_MISSING/);
  assert.ok(host.consoleLines.some((line) => line.includes("log.transport.unavailable")));

  const taskpane = makeTaskpaneHarness(
    { host_ready: false, status: "NOT_READY", updated_at: "1" },
    { transport: false },
  );
  taskpane.click("preview");
  assert.ok(taskpane.consoleLines.some((line) => line.includes("log.transport.unavailable")));
});

test("Bootstrap logs the exact asynchronous child-script boundary that failed", async () => {
  const consoleLines = [];
  const context = {
    Error,
    Math,
    Date,
    console: {
      log(message) {
        consoleLines.push(String(message));
      },
      warn(message) {
        consoleLines.push(String(message));
      },
      error(message) {
        consoleLines.push(String(message));
      },
    },
    fetch: async () => ({ ok: true, json: async () => ({}) }),
    document: {
      readyState: "loading",
      createElement() {
        return {};
      },
      head: {
        appendChild(script) { script.onerror(); },
      },
    },
  };
  context.window = context;
  vm.runInNewContext(MAIN_SOURCE, context, { filename: "main.js" });
  for (let index = 0; index < 8; index += 1) await Promise.resolve();
  assert.ok(
    consoleLines.some((line) => line.includes("bootstrap.bootstrap_log.failed")),
  );
  assert.ok(
    !consoleLines.some((line) => line.includes("bootstrap.runtime_config.failed")),
  );
});

test("TaskPane page-range control appears on demand and preserves the entered range", async () => {
  const harness = makeTaskpaneHarness({ host_ready: true, status: "READY", updated_at: "1" });
  await harness.flushAsync();
  const select = harness.elements.get("format_scope_mode");
  const input = harness.elements.get("format_page_spec");
  const row = harness.elements.get("format_page_scope");
  assert.equal(row.hidden, true);
  select.value = "pre_format_pages";
  harness.dispatchElementEvent("format_scope_mode", "change");
  assert.equal(row.hidden, false);
  assert.equal(input.disabled, false);
  input.value = "3,5-6";
  select.value = "whole";
  harness.dispatchElementEvent("format_scope_mode", "change");
  assert.equal(row.hidden, true);
  assert.equal(input.value, "3,5-6");
  select.value = "pre_format_pages";
  harness.dispatchElementEvent("format_scope_mode", "change");
  harness.click("apply");
  await harness.flushAsync();
  assert.deepEqual(JSON.parse(JSON.stringify(harness.commandRequests.find(item => item.command === "apply").format_scope)),
    { mode: "pre_format_pages", page_spec: "3,5-6" });
});

test("TaskPane scope menu preserves selection events, dismisses and navigates without committing", async () => {
  const harness = makeTaskpaneHarness({host_ready: true, status: "READY"});
  await harness.flushAsync();
  const menu = harness.elements.get("format_scope_menu");
  let focused = "";
  for (const id of ["format_scope_trigger", "format_scope_whole", "format_scope_pages"]) {
    harness.elements.get(id).focus = () => { focused = id; };
  }
  harness.click("format_scope_trigger");
  assert.equal(menu.hidden, false);
  assert.equal(focused, "format_scope_whole");
  harness.dispatchElementEvent("format_scope_whole", "keydown", {key:"ArrowDown", preventDefault(){}});
  assert.equal(focused, "format_scope_pages");
  assert.equal(harness.elements.get("format_scope_mode").value, "whole");
  harness.dispatchElementEvent("format_scope_pages", "keydown", {key:"Escape", preventDefault(){}});
  assert.equal(menu.hidden, true);
  assert.equal(focused, "format_scope_trigger");
  harness.click("format_scope_trigger");
  harness.click("format_scope_pages");
  assert.equal(menu.hidden, true);
  assert.equal(harness.elements.get("format_scope_mode").value, "pre_format_pages");
  assert.equal(harness.elements.get("format_page_scope").hidden, false);
  assert.equal(harness.elements.get("format_scope_text").textContent, "指定页码");
  assert.equal(harness.elements.get("format_scope_pages").attributes.get("aria-selected"), "true");
  harness.elements.get("format_page_spec").value = "3-5";
  harness.click("format_scope_trigger");
  harness.click("format_scope_whole");
  assert.equal(harness.elements.get("format_page_scope").hidden, true);
  assert.equal(harness.elements.get("format_page_spec").value, "3-5");
  harness.click("format_scope_trigger");
  harness.dispatchDocumentEvent("click", {target:harness.elements.get("message")});
  assert.equal(menu.hidden, true);
});

test("TaskPane visual mode attribute follows successful switches", async () => {
  const harness = makeTaskpaneHarness({ host_ready: true, status: "READY", updated_at: "1" });
  await harness.flushAsync();
  assert.equal(harness.document.body.dataset.activeMode, "format");
  harness.click("paper_mode_tab");
  await harness.flushAsync();
  assert.equal(harness.document.body.dataset.activeMode, "paper");
  harness.click("format_mode_tab");
  await harness.flushAsync();
  assert.equal(harness.document.body.dataset.activeMode, "format");
});

test("TaskPane composes a trimmed document number without requiring punctuation", async () => {
  const harness = makeTaskpaneHarness({ host_ready: true, status: "READY" });
  await harness.flushAsync();
  for (const [id, value] of Object.entries({
    letterhead_mark: "Test agency", letterhead_number_agency: " Test ",
    letterhead_number_year: " 2026 ", letterhead_number_sequence: " 123456 ",
  })) harness.elements.get(id).value = value;
  harness.click("letterhead_confirm");
  await harness.flushAsync();
  assert.equal(harness.commandRequests.find(item => item.command === "add_letterhead").letterhead.document_number,
    "Test\u30142026\u3015123456\u53f7");
});

test("TaskPane identifies and focuses each missing document-number component", async () => {
  for (const part of ["agency", "year", "sequence"]) {
    const harness = makeTaskpaneHarness({ host_ready: true, status: "READY" });
    await harness.flushAsync();
    let focused = false;
    harness.elements.get("letterhead_number_" + part).focus = () => { focused = true; };
    harness.elements.get("letterhead_mark").value = "北京市人民政府文件";
    for (const [key, value] of Object.entries({ agency: "京政发", year: "2026", sequence: "1" })) {
      harness.elements.get("letterhead_number_" + key).value = key === part ? "" : value;
    }
    harness.click("letterhead_confirm");
    await harness.flushAsync();
    assert.equal(harness.commandRequests.some(item => item.command === "add_letterhead"), false);
    assert.equal(focused, true);
    assert.match(harness.elements.get("letterhead_form_error").textContent, /请填写/);
    harness.elements.get("letterhead_number_" + part).value = { agency: "京政发", year: "2026", sequence: "1" }[part];
    harness.elements.get("letterhead_separator").value = "star";
    harness.click("letterhead_confirm");
    await harness.flushAsync();
    assert.equal(harness.commandRequests.find(item => item.command === "add_letterhead").letterhead.document_number,
      "京政发〔2026〕1号");
    assert.equal(harness.elements.get("letterhead_form_error").textContent, "");
  }
});

test("TaskPane rejects missing or invalid document-number components before submission", async () => {
  for (const values of [["", "2026", "1"], ["Test", "", "1"], ["Test", "2026", ""],
    ["Test", "26", "1"], ["Test", "202X", "1"], ["Test", "2026", "1a"],
    ["Test", "2026", "1234567"], ["Test\u3014", "2026", "1\u53f7"]]) {
    const harness = makeTaskpaneHarness({ host_ready: true, status: "READY" });
    await harness.flushAsync();
    harness.elements.get("letterhead_mark").value = "Test agency";
    ["agency", "year", "sequence"].forEach((part, index) => {
      harness.elements.get("letterhead_number_" + part).value = values[index];
    });
    harness.click("letterhead_confirm");
    await harness.flushAsync();
    assert.equal(harness.commandRequests.some(item => item.command === "add_letterhead"), false);
    assert.ok(harness.elements.get("letterhead_form_error").textContent);
  }
});

test("TaskPane refills the three fields from inspected letterhead and cancels without adding", async () => {
  const harness = makeTaskpaneHarness({ host_ready: true, status: "READY" });
  await harness.flushAsync();
  harness.click("add_letterhead");
  await harness.flushAsync();
  const inspect = harness.commandRequests.find(item => item.command === "inspect_letterhead");
  harness.pushState({host_ready: true, status: "PASS", active_request: {
    request_id: inspect.request_id, command: "inspect_letterhead", request_status: "PASS",
  }, letterhead_inspection: {exists: true, replaceable: true, fields: {
    mark_text: "Test agency", document_number: "Test\u30142025\u301512\u53f7", signer: "", separator_style: "straight",
  }}});
  await harness.flushAsync();
  assert.equal(harness.elements.get("letterhead_number_agency").value, "Test");
  assert.equal(harness.elements.get("letterhead_number_year").value, "2025");
  assert.equal(harness.elements.get("letterhead_number_sequence").value, "12");
  harness.click("letterhead_cancel");
  assert.equal(harness.elements.get("letterhead_modal").hidden, true);
  assert.equal(harness.commandRequests.some(item => item.command === "add_letterhead"), false);
});

test("TaskPane status styling follows failure, recovery and transport error", async () => {
  const harness = makeTaskpaneHarness({host_ready: true, status: "READY"});
  await harness.flushAsync();
  for (const status of ["FAIL", "RUNNING", "PASS", "READY"]) {
    harness.pushState({host_ready: true, status});
    await harness.flushAsync();
    assert.equal(harness.elements.get("status").dataset.status, status);
  }
  harness.failNextStateWait("WPS_BRIDGE_STATE_UNAVAILABLE");
  await harness.flushAsync();
  assert.equal(harness.elements.get("status").dataset.status, "ERROR");
});
