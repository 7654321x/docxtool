import { makeLetterheadHarness, base as letterheadBase } from "./support/letterhead-fixture.mjs";
import {
  BOOTSTRAP_COMPLETE_SOURCE,
  FORMAT_CONFIG_SOURCE,
  HOST_SOURCE,
  MAIN_SOURCE,
  RIBBON_SOURCE,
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

test("Ribbon callbacks keep ribbonUI outside the WPS Application proxy", () => {
  const existingRibbonUI = { Invalidate() {} };
  const application = {};
  Object.defineProperty(application, "ribbonUI", {
    configurable: false,
    value: existingRibbonUI,
    writable: false,
  });
  const receivedRibbonUI = { Invalidate() {} };
  const calls = [];
  const context = {
    Application: application,
    DocxToolEarlyLog() {},
    DocxToolHostRuntime: {
      setRibbonUI(value) { calls.push(["set", value]); },
      start() { calls.push(["start"]); },
      handleRibbonAction(id) { calls.push(["action", id]); },
      getActionEnabled() { return true; },
    },
  };
  context.window = context;
  vm.runInNewContext(RIBBON_SOURCE, context, { filename: "ribbon.js" });

  assert.equal(context.DocxToolRibbonCallbacks.onAddinLoad(receivedRibbonUI), true);
  assert.equal(application.ribbonUI, existingRibbonUI);
  assert.deepEqual(calls.slice(0, 2), [["set", receivedRibbonUI], ["start"]]);
  assert.equal(context.DocxToolRibbonCallbacks.onAction({ Id: "panel" }), true);
  assert.deepEqual(calls.at(-1), ["action", "panel"]);
  const images = {
    apply: "ribbon-apply", cancel_apply: "ribbon-cancel", format_settings: "ribbon-settings", preview: "ribbon-preview",
    clear_preview: "ribbon-clear-preview", add_letterhead: "ribbon-letterhead", panel: "taskpane",
  };
  for (const [id, name] of Object.entries(images)) {
    assert.equal(context.DocxToolRibbonCallbacks.getImage({ Id: id }), `images/${name}.svg`);
    assert.equal(context.DocxToolRibbonCallbacks.getImage({ id }), `images/${name}.svg`);
  }
  assert.equal(context.DocxToolRibbonCallbacks.getImage({ Id: "unknown" }), "");
});

test("Host invalidates the Ribbon UI captured by OnAddinLoad", async () => {
  const harness = makeHostHarness();
  let invalidationCount = 0;
  harness.runtime.setRibbonUI({
    Invalidate() { invalidationCount += 1; },
  });

  await harness.runtime.runCommand(
    "health",
    requestContext("health", "request-ribbon-invalidate"),
  );

  assert.equal(invalidationCount, 2, "Ribbon refreshes when the command enters and leaves its busy state");
});

test("Host reconnects with a new generation after a transient wait failure without replaying commands", async () => {
  const registrations = [];
  let waitCalls = 0;
  const harness = makeHostHarness({
    routeOverride: async ({ path, body }) => {
      if (path === "/v1/bridge/host/register") {
        registrations.push(body.host_context_id);
        return {
          payload: {
            ok: true,
            data: {
              host_generation: registrations.length,
              state_revision: registrations.length,
              replaced: registrations.length > 1,
              last_request: registrations.length > 1 ? {
                request_id: "request-uncertain",
                command: "apply",
                request_status: "UNKNOWN",
                error_code: "WPS_HOST_OUTCOME_UNKNOWN",
              } : null,
            },
          },
        };
      }
      if (path === "/v1/bridge/host/wait" && ++waitCalls === 1) {
        return { ok: false, status: 503, payload: { ok: false, error_code: "WPS_BRIDGE_REQUEST_FAILED" } };
      }
      return null;
    },
  });

  harness.runtime.start();
  await harness.waitForBridgeReady();

  assert.equal(registrations.length, 2);
  assert.notEqual(registrations[0], registrations[1]);
  assert.equal(harness.runtime.getHostGeneration(), 2);
  assert.equal(harness.apiCalls.filter((item) => item.path === "/v1/bridge/command").length, 0);
  assert.equal(harness.runtime.getStateSnapshot().last_request.request_status, "UNKNOWN");
  assert.equal(harness.runtime.getStateSnapshot().host_recovery_notice.error_code, "WPS_HOST_OUTCOME_UNKNOWN");
  assert.ok(harness.events().includes("host.bridge.reconnect.scheduled"));
  assert.equal(harness.bridgeWaiterCount, 1);
});

test("Host reconnects when state publication fails with a transient server error", async () => {
  let registrations = 0;
  let stateCalls = 0;
  const harness = makeHostHarness({
    routeOverride: async ({ path }) => {
      if (path === "/v1/bridge/host/register") {
        registrations += 1;
        return {
          payload: {
            ok: true,
            data: { host_generation: registrations, state_revision: registrations, replaced: registrations > 1 },
          },
        };
      }
      if (path === "/v1/bridge/state" && ++stateCalls === 1) {
        return { ok: false, status: 503, payload: { ok: false, error_code: "WPS_BRIDGE_REQUEST_FAILED" } };
      }
      return null;
    },
  });

  harness.runtime.start();
  await harness.waitForBridgeReady();

  assert.equal(registrations, 2);
  assert.ok(stateCalls >= 2);
  assert.equal(harness.runtime.getHostGeneration(), 2);
  assert.ok(harness.events().includes("host.bridge.reconnect.scheduled"));
  assert.equal(harness.bridgeWaiterCount, 1);
});

test("Host does not retry a permanent bridge authorization failure", async () => {
  let registrations = 0;
  const harness = makeHostHarness({
    routeOverride: async ({ path }) => {
      if (path !== "/v1/bridge/host/register") return null;
      registrations += 1;
      return {
        ok: false,
        status: 401,
        payload: { ok: false, error_code: "WPS_CONTROL_UNAUTHORIZED" },
      };
    },
  });

  harness.runtime.start();
  await new Promise((resolve) => setImmediate(resolve));

  assert.equal(registrations, 1);
  assert.ok(harness.events().includes("host.start.failed"));
  assert.ok(!harness.events().includes("host.bridge.reconnect.scheduled"));
});

for (const action of ["preview", "clear_preview"]) {
  test(`Ribbon ${action} submits a direct bridge command without creating a TaskPane`, async () => {
    const harness = makeHostHarness();
    harness.runtime.start();
    await harness.waitForBridgeReady();

    harness.runtime.handleRibbonAction(action);
    let command;
    for (let attempt = 0; attempt < 20 && !command; attempt += 1) {
      await new Promise((resolve) => setTimeout(resolve, 5));
      await harness.flushAsync(80);
      command = harness.apiCalls.find((item) => item.path === "/v1/bridge/command");
    }
    assert.ok(command);
    assert.equal(command.body.command, action);
    assert.equal(command.body.source, "ribbon");
    assert.equal(command.body.pane_instance_id, "");
    assert.match(command.body.document_path_hash, /^[a-f0-9]{64}$/);
    assert.equal(harness.taskpaneCreateCalls.length, 0);
    assert.equal(harness.runtime.getStateSnapshot().ribbon_intent, null);
  });
}

test("A top Ribbon action hides an existing plugin pane without reopening it", async () => {
  const harness = makeHostHarness();
  harness.runtime.handleRibbonAction("panel");
  await harness.waitForBridgeReady();
  assert.equal(harness.taskpaneCreateCalls.length, 1);
  assert.ok(harness.taskpaneOperations.includes("visible:true"));

  harness.runtime.handleRibbonAction("format_settings");
  for (let attempt = 0; attempt < 20 && !harness.dialogCalls.length; attempt += 1) {
    await new Promise((resolve) => setTimeout(resolve, 5));
    await harness.flushAsync(80);
  }
  assert.equal(harness.dialogCalls.length, 1);
  assert.ok(harness.taskpaneOperations.includes("visible:false"));
  assert.equal(harness.taskpaneCreateCalls.length, 1);
  assert.ok(harness.events().includes("ribbon.taskpane.hide.completed"));
});

test("Rejected Ribbon submission publishes its own request without replaying the previous terminal receipt", async () => {
  const harness = makeHostHarness({
    routeOverride: async ({ path }) => path === "/v1/bridge/command"
      ? { ok: false, status: 400, payload: { ok: false, error_code: "WPS_COMMAND_BUSY" } }
      : null,
  });
  harness.runtime.start();
  await harness.waitForBridgeReady();
  await assert.rejects(harness.runtime.runCommand("preview", {
    ...requestContext("preview", "ribbon-previous-command"),
    source: "ribbon", ribbon_document_path_hash: "wrong-document",
  }), /WPS_RIBBON_DOCUMENT_CHANGED/);
  assert.equal(harness.runtime.getStateSnapshot().active_request.request_id, "ribbon-previous-command");
  harness.runtime.handleRibbonAction("preview");
  for (let attempt = 0; attempt < 40 && !harness.logs.some((l) => l.event === "ribbon.action.failed"); attempt++) {
    await new Promise((resolve) => setTimeout(resolve, 5));
    await harness.flushAsync(80);
  }
  const submitted = harness.apiCalls.find((item) => item.path === "/v1/bridge/command");
  assert.ok(submitted);
  const state = harness.runtime.getStateSnapshot();
  assert.equal(state.stage, "ribbon_action_failed");
  assert.equal(state.active_request, null);
  assert.equal(state.last_request.request_id, "ribbon-previous-command");
  assert.equal(state.last_request.request_status, "FAIL");
  const published = harness.logs.find((l) => l.event === "host.bridge.state.published"
    && l.details.stage === "ribbon_action_failed");
  assert.equal(published?.details.request_id, submitted.body.request_id);
  assert.notEqual(published?.details.request_id, "ribbon-previous-command");
});

test("Ribbon apply opens asynchronously and does not submit before confirmation", { timeout: 2000 }, async () => {
  let onDialog;
  const opened = new Promise(resolve => { onDialog = resolve; });
  const harness = makeHostHarness({ dialogHandler: onDialog });
  harness.runtime.start();
  await harness.waitForBridgeReady();
  harness.runtime.handleRibbonAction("apply");
  await opened;
  assert.equal(harness.apiCalls.filter(item => item.path === "/v1/bridge/command").length, 0);
  const url = new URL(harness.dialogCalls[0][0]);
  assert.equal(url.searchParams.get("v"), "13");
  assert.equal(url.searchParams.get("action"), "apply");
  assert.equal(url.searchParams.get("host_generation"), String(harness.runtime.getHostGeneration()));
  assert.ok(url.searchParams.get("host_context_id"));
  assert.match(url.searchParams.get("document_path_hash"), /^[a-f0-9]{64}$/);
  assert.equal(harness.taskpaneCreateCalls.length, 0);
});

test("Ribbon format settings opens a usable native window without premature style sync", { timeout: 2000 }, async () => {
  let onDialog;
  const opened = new Promise(resolve => { onDialog = resolve; });
  const harness = makeHostHarness({ dialogHandler: onDialog });
  harness.runtime.start();
  await harness.waitForBridgeReady();
  harness.runtime.handleRibbonAction("format_settings");
  await opened;
  assert.equal(harness.apiCalls.filter(item => item.path === "/v1/bridge/command").length, 0);
  const [url, , width, height, modal, , resizeEdge] = harness.dialogCalls[0];
  assert.equal(new URL(url).searchParams.get("v"), "20");
  assert.match(new URL(url).searchParams.get("document_path_hash"), /^[a-f0-9]{64}$/);
  assert.equal(width, 1080);
  assert.equal(height, 720);
  assert.equal(modal, true);
  assert.equal(resizeEdge, 2);
  assert.equal(harness.taskpaneCreateCalls.length, 0);
});

test("Ribbon add-letterhead inspects before opening, but never submits before confirmation", async () => {
  const harness = makeLetterheadHarness();
  harness.runtime.start();
  await harness.waitForBridgeReady();
  harness.runtime.handleRibbonAction("add_letterhead");
  await new Promise((resolve) => setTimeout(resolve, 50));
  await harness.flushAsync(120);
  assert.ok(harness.apiCalls.find(item => item.path === letterheadBase + "inspect"));
  assert.equal(harness.apiCalls.filter(item => item.path === "/v1/bridge/command").length, 0);
  const url = new URL(harness.dialogCalls[0][0]);
  assert.equal(url.searchParams.get("action"), "add_letterhead");
  assert.ok(url.searchParams.get("inspection"));
  assert.equal(harness.taskpaneCreateCalls.length, 0);
});

test("Ribbon letterhead inspects an unsaved draft without prompting, saving or queuing a write", async () => {
  const harness = makeLetterheadHarness({ path: "" });
  harness.application.confirm = () => assert.fail("save prompt must not appear");
  harness.runtime.start();
  await harness.waitForBridgeReady();
  harness.runtime.handleRibbonAction("add_letterhead");
  await new Promise(resolve => setTimeout(resolve, 50));
  await harness.flushAsync(100);
  assert.equal(harness.document.Saved, false);
  assert.equal(harness.dialogCalls.length, 1);
  assert.ok(harness.apiCalls.some(item => item.path === letterheadBase + "inspect"));
  assert.equal(harness.apiCalls.some(item => item.path === "/v1/bridge/command"), false);
  assert.deepEqual(harness.actions, []);
});

test("Ribbon preview uses document comments and never opens the side pane", async () => {
  const harness = makeHostHarness();
  harness.document.Save = () => assert.fail("Ribbon preview must not save");
  harness.document.Close = () => assert.fail("Ribbon preview must not close");
  harness.runtime.start();
  const requestId = "ribbon-preview-result";
  await harness.runtime.runCommand("preview", {
    request_id: requestId,
    command: "preview",
    source: "ribbon",
    ribbon_document_path_hash: sha256("c:\\fixtures\\sample.docx"),
  });

  const state = harness.runtime.getStateSnapshot();
  assert.equal(state.active_request.request_id, requestId);
  assert.equal(state.active_request.command, "preview");
  assert.equal(state.active_request.request_status, "PASS");
  assert.match(harness.application.StatusBar, /^预览完成/);
  assert.equal(harness.taskpaneCreateCalls.length, 0);
  assert.equal(harness.comments.created.length, 1);
  assert.deepEqual(harness.bridgePaths, []);
});

for (const [command, analyze, bind] of [
  ["preview", "/v1/recognize", "/v1/recognize/bind"],
  ["paper_preview", "/v1/paper/analyze", "/v1/paper/bind"],
]) {
  test(command + " does not bind or modify the next document after delayed recognition", async () => {
    const nextPath = "C:\\fixtures\\different.docx";
    const harness = makeHostHarness({
      routeOverride: async ({ path }) => {
        if (path === analyze) {
          harness.application.ActiveDocument = { ...harness.document, FullName: nextPath, Comments: {
            Add() { assert.fail("must not add a comment to the next document"); },
            Item() { assert.fail("must not enumerate comments of the next document"); },
          }};
        }
        return null;
      },
    });
    harness.runtime.start();
    await harness.waitForBridgeReady();
    await assert.rejects(harness.runtime.runCommand(command, {
      ...requestContext(command, "stale-" + command), paper_template_id: "local-test",
    }), /PREVIEW_DOCUMENT_CHANGED/);
    assert.equal(harness.apiCalls.some(({ path }) => path === bind), false);
    assert.equal(harness.comments.created.length, 0);
    const guard = harness.logs.find(({ event }) => event === "preview.document_binding.changed");
    assert.ok(guard);
    assert.equal(JSON.stringify(guard).includes("different.docx"), false);
  });
}

test("Host preview keeps one request_id through read-only preflight, binding, Range, and comments", async () => {
  const harness = makeHostHarness();
  assert.equal(harness.runtime.start(), "started");

  await harness.runtime.runCommand(
    "preview",
    requestContext("preview", "request-preview"),
  );

  const required = [
    "preview.recognition.completed",
    "preview.host_snapshot.completed",
    "preview.binding.completed",
    "preview.range.revalidate.completed",
    "preview.comment.created",
    "preview.comments.completed",
    "preview.completed",
    "host.command.completed",
  ];
  for (const event of required) assert.ok(harness.events().includes(event), event);
  assert.equal(harness.taskpaneCreateCalls.length, 0);
  assert.ok(harness.events().includes("preview.taskpane.open.skipped"));
  for (const entry of harness.logs.filter((item) => required.includes(item.event))) {
    assert.equal(entry.details.request_id, "request-preview", entry.event);
  }
  assert.equal(harness.comments.created.length, 1);
  assert.equal(harness.comments.created[0].deleted, false);
  assert.match(harness.comments.created[0].Text, /^识别格式：/);
  assert.doesNotMatch(harness.comments.created[0].Text, /DocxTool 预览|DocxTool Engine/);
  assert.deepEqual(
    harness.apiCalls
      .filter((item) => item.path.startsWith("/v1/recognize"))
      .map((item) => item.headers["X-DocxTool-Request-Id"]),
    ["request-preview", "request-preview"],
  );
});

test("Host writes canonical review bindings as explicit review comments", async () => {
  const reviewItem = bindingItem("ABCD", 0, 4, 0, {
    binding_status: "review",
    recommended_action: "preview_only",
    preview_eligible: true,
  });
  const harness = makeHostHarness({ bindingItems: [reviewItem] });
  harness.runtime.start();

  await harness.runtime.runCommand(
    "preview",
    requestContext("preview", "request-review-preview"),
  );

  assert.equal(harness.comments.created.length, 1);
  assert.match(harness.comments.created[0].Text, /建议人工复核/);
  assert.match(harness.comments.created[0].Author, /^WPS一键排版工具复核·/);
  assert.equal(harness.comments.created[0].Initial, "WPS");
  const state = harness.runtime.getStateSnapshot();
  assert.equal(state.preview_comment_count, 1);
  assert.equal(state.preview_confirmed_count, 0);
  assert.equal(state.preview_review_count, 1);
});

test("Host preview creates independent agency and signing-date comments on verified paragraphs", async () => {
  const agency = "北京市人民政府办公室";
  const date = "2026年1月1日";
  const items = [
    bindingItem(agency, 0, agency.length, 0, { type_id: "sign_org" }),
    bindingItem(date, 0, date.length, 1, {
      type_id: "date_line",
      format_role: "sign_date",
      host_paragraph_index: 1,
    }),
  ];
  const paragraphSpecs = [
    { text: agency, start: 0, end: agency.length + 1 },
    { text: date, start: agency.length + 1, end: agency.length + date.length + 2 },
  ];
  const harness = makeHostHarness({ rawText: agency, paragraphSpecs, bindingItems: items });
  harness.runtime.start();
  await harness.runtime.runCommand(
    "preview",
    requestContext("preview", "request-signature-date"),
  );

  assert.equal(harness.comments.created.length, 2);
  assert.match(harness.comments.created[0].Text, /识别格式：落款单位；/);
  assert.match(harness.comments.created[1].Text, /识别格式：落款日期；/);
  assert.equal(harness.comments.created[0].Range.Text, agency);
  assert.equal(harness.comments.created[1].Range.Text, date);
  assert.equal(harness.runtime.getStateSnapshot().preview_comment_count, 2);
});

test("Host does not forge an unbound signature-date comment and explains the omission", async () => {
  const agency = "北京市人民政府办公室";
  const date = "2026年1月1日";
  const items = [
    bindingItem(agency, 0, agency.length, 0, { type_id: "sign_org" }),
    bindingItem(date, 0, date.length, 1, {
      type_id: "sign_date",
      host_paragraph_index: 1,
      binding_status: "unresolved",
      recommended_action: "manual_review",
      preview_eligible: false,
    }),
  ];
  const paragraphSpecs = [
    { text: agency, start: 0, end: agency.length + 1 },
    { text: date, start: agency.length + 1, end: agency.length + date.length + 2 },
  ];
  const harness = makeHostHarness({ rawText: agency, paragraphSpecs, bindingItems: items });
  harness.runtime.start();
  await harness.runtime.runCommand(
    "preview",
    requestContext("preview", "request-signature-date-unresolved"),
  );

  assert.equal(harness.comments.created.length, 1);
  assert.match(harness.runtime.getStateSnapshot().message, /落款日期定位未确认，未添加批注/);
  assert.ok(harness.events().includes("preview.signature_date.unbound"));
});

test("Host labels all recipient-compatible paragraphs as 主送对象", async () => {
  const rawText = "AB";
  const bindingItems = [
    bindingItem(rawText, 0, 1, 0, { type_id: "addressing", format_role: "recipient" }),
    bindingItem(rawText, 1, 2, 1, { type_id: "addressing", format_role: "addressing" }),
  ];
  const harness = makeHostHarness({ rawText, bindingItems });
  harness.runtime.start();
  await harness.runtime.runCommand("preview", requestContext("preview", "request-recipient"));
  assert.deepEqual(
    harness.comments.created.map((comment) => comment.Text.split("；")[0]),
    ["识别格式：主送对象", "识别格式：主送对象"],
  );
});

test("Host preview comments use Chinese format names without internal type ids", async () => {
  const expectedByType = {
    title: "主标题", title_cont: "主标题续行", dispatch_number: "发文字号",
    addressing: "主送对象", body: "正文",
    heading1: "一级标题", heading2: "二级标题", heading3: "三级标题", heading4: "四级标题",
    responsibility_line: "责任单位", meeting_meta: "会议信息", meeting_title_meta: "会议标题信息",
    meeting_occasion: "会议地点", location_line: "会议地点",
    sign_org: "落款单位", sign_date: "落款日期", note: "来源或注释",
    embedded_document_title: "内嵌文档标题", attachment_note: "附件说明",
    attachment_title: "附件正文标题", date_line: "日期", author_line: "作者",
    role_name: "职务姓名", title2: "正文标题", glossary_title: "名词解释标题",
    glossary_item: "名词解释条目", attachment_note_item: "附件说明续项",
    attachment_page_mark: "附件正文标记", attachment_body: "附件正文",
    list: "列表", list_item: "列表项", quote: "引文", annotation: "注释", closing: "结束语",
    number: "数字", letter: "字母", page_number: "页码", superscript: "上标",
    __object_caption__: "对象题注", __table__: "表格", __image__: "图片",
    __letterhead__: "版头", internal_future_type: "未知格式",
  };
  const entries = Object.entries(expectedByType);
  const rawText = "A".repeat(entries.length);
  const items = entries.map(([typeId], index) => (
    bindingItem(rawText, index, index + 1, index, { type_id: typeId })
  ));
  const harness = makeHostHarness({ rawText, bindingItems: items });
  harness.runtime.start();

  await harness.runtime.runCommand(
    "preview",
    requestContext("preview", "request-chinese-format-names"),
  );

  assert.deepEqual(
    harness.comments.created.map((item) => item.Text.match(/^识别格式：([^；]+)/)?.[1]),
    entries.map(([, roleName]) => roleName),
  );
  for (const comment of harness.comments.created) {
    assert.doesNotMatch(comment.Text, /\b[a-z][a-z0-9_]*\b/i);
  }
});

test("Host rejects a changed canonical review Range before Comments.Add", async () => {
  const reviewItem = bindingItem("ABCD", 0, 4, 0, {
    binding_status: "review",
    recommended_action: "preview_only",
    preview_eligible: true,
    raw_fragment_sha256: sha256("changed"),
  });
  const harness = makeHostHarness({ bindingItems: [reviewItem] });
  harness.runtime.start();

  await assert.rejects(
    harness.runtime.runCommand(
      "preview",
      requestContext("preview", "request-review-changed"),
    ),
    /PREVIEW_RANGE_HASH_MISMATCH/,
  );

  assert.equal(harness.comments.created.length, 0);
  assert.ok(harness.events().includes("preview.range.fragment_mismatch"));
  assert.ok(!harness.events().includes("preview.comment.created"));
});

test("Host logs safe boundary diagnostics when the final preview character is unavailable", async () => {
  const harness = makeHostHarness();
  const characters = harness.document.Paragraphs.Item(1).Range.Characters;
  const originalItem = characters.Item.bind(characters);
  characters.Count = 4;
  characters.Item = (index) => Number(index) === 4 ? null : originalItem(index);
  harness.runtime.start();

  await assert.rejects(
    harness.runtime.runCommand(
      "preview",
      requestContext("preview", "request-boundary-diagnostics"),
    ),
    /PREVIEW_RANGE_BOUNDARY_INVALID/,
  );

  const failure = harness.logs.find((item) => item.event === "preview.range.boundary_invalid");
  assert.ok(failure);
  assert.deepEqual(
    {
      host_paragraph_index: failure.details.host_paragraph_index,
      start_utf16: failure.details.start_utf16,
      end_utf16: failure.details.end_utf16,
      raw_length: failure.details.raw_length,
      characters_count: failure.details.characters_count,
      first_ordinal: failure.details.first_ordinal,
      end_ordinal: failure.details.end_ordinal,
      first_boundary_present: failure.details.first_boundary_present,
      last_boundary_present: failure.details.last_boundary_present,
      set_range_available: failure.details.set_range_available,
    },
    {
      host_paragraph_index: 0,
      start_utf16: 0,
      end_utf16: 4,
      raw_length: 4,
      characters_count: 4,
      first_ordinal: 0,
      end_ordinal: 4,
      first_boundary_present: true,
      last_boundary_present: false,
      set_range_available: true,
    },
  );
  assert.equal(harness.comments.created.length, 0);
});

function installGroupedCharacters(harness, groupedCharacters) {
  const characters = harness.document.Paragraphs.Item(1).Range.Characters;
  characters.Count = groupedCharacters.length;
  characters.Item = (index) => {
    const ordinal = Number(index) - 1;
    if (ordinal < 0 || ordinal >= groupedCharacters.length) return null;
    return {
      Start: ordinal,
      End: ordinal + 1,
      Text: groupedCharacters[ordinal],
      SetRange(nextStart, nextEnd) {
        this.Start = nextStart;
        this.End = nextEnd;
        this.Text = groupedCharacters.slice(nextStart, nextEnd).join("");
      },
    };
  };
}

test("Host maps in-range UTF-16 offsets through WPS grouped character ranges", async () => {
  const rawText = "A\u0301B\u0301C\u0301D\u0301E\u0301F";
  const groupedCharacters = ["A\u0301", "B\u0301", "C\u0301", "D\u0301", "E\u0301", "F"];
  const startUtf16 = 2;
  const endUtf16 = 4;
  const harness = makeHostHarness({
    rawText,
    bindingItems: [bindingItem(rawText, startUtf16, endUtf16)],
  });
  installGroupedCharacters(harness, groupedCharacters);
  harness.runtime.start();

  await harness.runtime.runCommand(
    "preview",
    requestContext("preview", "request-grouped-in-range-character-range"),
  );

  assert.equal(harness.comments.created.length, 1);
  assert.equal(harness.comments.created[0].Range.Text, "B\u0301");
  assert.ok(!harness.events().includes("preview.range.readback_mismatch"));
});

test("Host maps UTF-16 preview offsets through WPS grouped character ranges", async () => {
  const rawText = "A\u0301B\u0301C\u0301D\u0301E\u0301F";
  const groupedCharacters = ["A\u0301", "B\u0301", "C\u0301", "D\u0301", "E\u0301", "F"];
  const startUtf16 = 2;
  const endUtf16 = 10;
  const harness = makeHostHarness({
    rawText,
    bindingItems: [bindingItem(rawText, startUtf16, endUtf16)],
  });
  installGroupedCharacters(harness, groupedCharacters);
  harness.runtime.start();

  await harness.runtime.runCommand(
    "preview",
    requestContext("preview", "request-grouped-character-range"),
  );

  assert.equal(harness.comments.created.length, 1);
  assert.equal(harness.comments.created[0].Range.Text, rawText.slice(startUtf16, endUtf16));
  assert.ok(harness.events().includes("preview.range.revalidate.completed"));
  assert.ok(!harness.events().includes("preview.range.boundary_invalid"));
});

test("Host rejects a UTF-16 offset inside a WPS grouped character", async () => {
  const rawText = "A\u0301B\u0301";
  const groupedCharacters = ["A\u0301", "B\u0301"];
  const harness = makeHostHarness({
    rawText,
    bindingItems: [bindingItem(rawText, 1, 2)],
  });
  installGroupedCharacters(harness, groupedCharacters);
  harness.runtime.start();

  await assert.rejects(
    harness.runtime.runCommand(
      "preview",
      requestContext("preview", "request-grouped-invalid-boundary"),
    ),
    /HOST_RANGE_UTF16_BOUNDARY_INVALID/,
  );

  assert.equal(harness.comments.created.length, 0);
  assert.ok(harness.events().includes("preview.range.utf16_boundary_invalid"));
});

test("Host writes confirmed and review comments but skips unresolved blocks", async () => {
  const items = [
    bindingItem("ABCD", 0, 1, 0),
    bindingItem("ABCD", 1, 2, 1, {
      binding_status: "review",
      recommended_action: "preview_only",
      preview_eligible: true,
    }),
    bindingItem("ABCD", null, null, 2, {
      type_id: "__table__",
      binding_status: "unresolved",
      recommended_action: "skip",
      preview_eligible: false,
      host_paragraph_index: null,
      host_paragraph_raw_sha256: "",
      raw_fragment_sha256: "",
    }),
  ];
  const harness = makeHostHarness({ bindingItems: items });
  harness.runtime.start();

  await harness.runtime.runCommand(
    "preview",
    requestContext("preview", "request-mixed-preview"),
  );

  assert.equal(harness.comments.created.length, 2);
  const [confirmedComment, reviewComment] = harness.comments.created;
  assert.match(confirmedComment.Author, /^WPS一键排版工具·/);
  assert.equal(confirmedComment.Initial, "WPS");
  assert.doesNotMatch(confirmedComment.Text, /建议人工复核/);
  assert.notEqual(confirmedComment.Text, "");
  assert.match(reviewComment.Author, /^WPS一键排版工具复核·/);
  assert.equal(reviewComment.Initial, "WPS");
  assert.match(reviewComment.Text, /建议人工复核/);
  assert.notEqual(reviewComment.Text, "");
  assert.notEqual(confirmedComment.Author, reviewComment.Author);
  const documentPathHash = sha256("c:\\fixtures\\sample.docx");
  const session = JSON.parse(harness.values.get(`docxtool_wps_preview_v2:${documentPathHash}`));
  assert.equal(session.schema_version, 2);
  assert.equal(session.authors.confirmed.author, confirmedComment.Author);
  assert.equal(session.authors.confirmed.initial, "WPS");
  assert.equal(session.authors.review.author, reviewComment.Author);
  assert.equal(session.authors.review.initial, "WPS");
  const state = harness.runtime.getStateSnapshot();
  assert.equal(state.preview_confirmed_count, 1);
  assert.equal(state.preview_review_count, 1);
  assert.equal(state.recognition.unresolved_count, 1);
 });

test("Host labels a same-paragraph heading and body as inline body", async () => {
  const harness = makeHostHarness({
    bindingItems: [bindingItem("ABCD", 0, 4, 0, { type_id: "heading2", inline_body: true })],
  });
  harness.runtime.start();

  await harness.runtime.runCommand(
    "preview",
    requestContext("preview", "request-inline-body-label"),
  );

  assert.equal(harness.comments.created.length, 1);
  assert.match(harness.comments.created[0].Text, /二级标题\+行内正文/);
});

test("Host logs paragraph-change Range failure before command summary", async () => {
  const item = bindingItem("ABCD", 0, 4);
  item.host_paragraph_raw_sha256 = "0".repeat(64);
  const harness = makeHostHarness({ bindingItems: [item] });
  harness.runtime.start();

  await assert.rejects(
    harness.runtime.runCommand(
      "preview",
      requestContext("preview", "request-range-fail"),
    ),
    /PREVIEW_PARAGRAPH_CHANGED/,
  );

  const specific = harness.events().indexOf("preview.range.paragraph_changed");
  const summary = harness.events().indexOf("host.command.failed");
  assert.ok(specific >= 0);
  assert.ok(summary > specific);
  assert.equal(harness.comments.created.length, 0);
});

function makeLivePreviewHarness(onRequest) {
  const harness = makeHostHarness({
    routeOverride: async ({ path, body, document, application }) => {
      onRequest?.(path, document, application);
      if (path === "/v1/recognize/snapshot-start") {
        return { payload: { ok: true, data: { snapshot_id: "live-preview" } } };
      }
      if (path === "/v1/recognize/snapshot-chunk") {
        return { payload: { ok: true, data: { received_chunks: body.index + 1 } } };
      }
      return null;
    }
  });
  harness.document.Saved = false;
  harness.document.WordOpenXML = "<snapshot>private-live-preview</snapshot>";
  for (const method of ["Save", "SaveAs2", "Close"]) {
    harness.document[method] = () => assert.fail("preview must not call " + method);
  }
  harness.runtime.start();
  return harness;
}

function ribbonPreviewCommand(harness, command, id) {
  const key = harness.document.FullName || harness.document.Name;
  return harness.runtime.runCommand(command, {
    command, request_id: "ribbon-" + id, source: "ribbon",
    ribbon_document_path_hash: sha256(key.toLowerCase())
  });
}

test("Ribbon previews unsaved DOCX edits, repeats and clears only its own comments without saving", async () => {
  const h = makeLivePreviewHarness();
  await h.waitForBridgeReady();
  const own = h.comments.Add({}, "user comment");
  const text = "x".repeat(2 * 1024 * 1024 - 1) + "😀private-live-preview";
  h.document.WordOpenXML = text;
  await ribbonPreviewCommand(h, "preview", "dirty");
  const calls = h.apiCalls.filter(c => c.path.startsWith("/v1/recognize"));
  assert.deepEqual(calls.map(c => c.path), ["/v1/recognize/snapshot-start", "/v1/recognize/snapshot-chunk",
    "/v1/recognize/snapshot-chunk", "/v1/recognize", "/v1/recognize/bind"]);
  assert.equal(calls[0].body.document_revision, sha256(text));
  assert.equal(calls[0].body.host_generation, 1);
  assert.equal(calls[1].body.text + calls[2].body.text, text);
  assert.ok(calls[2].body.text.startsWith("😀"));
  assert.ok(calls.slice(1, 3).every(c => Buffer.byteLength(c.body.text, "utf8") <= 2 * 1024 * 1024));
  assert.equal(calls[3].body.snapshot_id, "live-preview");
  assert.equal(calls[3].body.chunk_count, 2);
  assert.ok(calls.every(c => !("source_path" in c.body)));
  assert.equal(h.logs.find(x => x.event === "preview.snapshot.completed").details.chunk_count, 2);
  assert.doesNotMatch(JSON.stringify(h.logs), /private-live-preview/);
  assert.equal(h.comments.created.length, 2);
  h.document.WordOpenXML = "<snapshot>second edit and previous preview</snapshot>";
  await ribbonPreviewCommand(h, "preview", "dirty-again");
  assert.equal(h.comments.created.length, 3);
  assert.equal(h.comments.created[1].deleted, true);
  await ribbonPreviewCommand(h, "clear_preview", "clear-dirty");
  assert.equal(h.comments.created[2].deleted, true);
  assert.equal(own.deleted, false);
  await ribbonPreviewCommand(h, "clear_preview", "clear-empty");
  assert.match(h.application.StatusBar, /没有可清除的预览/);
  assert.equal(h.document.Saved, false);
  assert.equal(h.taskpaneCreateCalls.length, 0);
});

test("snapshot upload fills the existing UTF-8 chunk budget with mixed CJK and supplementary characters", async () => {
  const h = makeLivePreviewHarness();
  await h.waitForBridgeReady();
  const text = "中".repeat(400000) + "😀".repeat(150000) + "x".repeat(200000);
  assert.equal(Buffer.byteLength(text, "utf8"), 2000000);
  h.document.WordOpenXML = text;
  await ribbonPreviewCommand(h, "preview", "packed");
  const calls = h.apiCalls.filter(c => c.path === "/v1/recognize/snapshot-chunk");
  assert.equal(calls.length, 1);
  assert.equal(calls[0].body.index, 0);
  assert.equal(calls[0].body.text, text);
  const receipt = h.apiCalls.find(c => c.path === "/v1/recognize");
  assert.equal(receipt.body.chunk_count, 1);
  assert.equal(h.document.Saved, false);
});

test("native snapshot chunk JSON escaping remains below the separate 16 MiB HTTP cap",()=>{
  const limit=2*1024*1024, httpLimit=16*1024*1024;
  // Worst case for JSON.stringify: every source byte becomes six ASCII bytes.
  const text="\u0001".repeat(limit);
  const ref={source_path:"C:\\"+"a".repeat(4090)+".docx",
    document_identity:"a".repeat(64),document_revision:"b".repeat(64),
    proposed_revision:"c".repeat(64),operation_id:"d".repeat(64),
    host_context_id:"e".repeat(64),host_generation:1};
  assert.equal(Buffer.byteLength(text,"utf8"),limit);
  for(const body of [{...ref,first_chunk:text},{...ref,snapshot_id:"f".repeat(32),index:0,text}]){
    const json=JSON.stringify(body);
    assert.ok(Buffer.byteLength(json,"utf8")>6*limit);
    assert.ok(Buffer.byteLength(json,"utf8")<httpLimit);
  }
});

for (const name of ["", "文档1", "C:\\fixtures\\draft.doc", "C:\\fixtures\\draft.wps"]) {
  test("Ribbon preview reads live content without requiring a file or converting " + (name || "a new document"), async () => {
    const h = makeLivePreviewHarness();
    h.document.FullName = name;
    h.document.Name = name || "文档1";
    if (name.endsWith(".doc")) h.document.Saved = true;
    await h.waitForBridgeReady();
    assert.equal(h.runtime.getActionEnabled("preview"), true);
    await ribbonPreviewCommand(h, "preview", "live-format");
    assert.equal(h.comments.created.length, 1);
    await ribbonPreviewCommand(h, "clear_preview", "clear-format");
    assert.equal(h.comments.created[0].deleted, true);
    assert.equal(h.apiCalls.some(c => c.path.startsWith("/v1/format/")), false);
    assert.equal(h.document.FullName, name);
    assert.deepEqual(h.saveAsFormats, []);
  });
}

for (const repeat of [false, true]) {
  test("first manual save preserves the draft preview session for " + (repeat ? "another preview" : "clearing"), async () => {
    const h = makeLivePreviewHarness();
    h.document.FullName = "";
    h.document.Name = "文档1";
    await h.waitForBridgeReady();
    await ribbonPreviewCommand(h, "preview", "draft");
    const draft = h.comments.created[0];
    const user = h.comments.Add({}, "user comment");
    user.Author = draft.Author;
    user.Initial = "User";
    const draftKey = "docxtool_wps_preview_v2:" + sha256("文档1");
    assert.ok(h.values.get(draftKey));
    h.document.FullName = "C:\\fixtures\\saved.docx";
    h.document.Name = "saved.docx";
    h.document.Saved = true;
    if (repeat) {
      await ribbonPreviewCommand(h, "preview", "saved");
      assert.equal(draft.deleted, true);
      assert.equal(h.comments.created[2].deleted, false);
    }
    await ribbonPreviewCommand(h, "clear_preview", "clear-saved");
    assert.equal(draft.deleted, true);
    assert.equal(user.deleted, false);
    if (repeat) assert.equal(h.comments.created[2].deleted, true);
    assert.equal(h.values.get(draftKey), "");
    assert.ok(h.events().includes("preview.session.document_rebound"));
    assert.deepEqual(h.saveAsFormats, []);
  });
}

for (const repeat of [false, true]) {
  test("Save As preserves an existing official preview for " + (repeat ? "another preview" : "clearing"), async () => {
    const h = makeLivePreviewHarness();
    h.document.FullName = "C:\\fixtures\\original.docx";
    h.document.Name = "original.docx";
    await h.waitForBridgeReady();
    await ribbonPreviewCommand(h, "preview", "before-save-as");
    const original = h.comments.created[0];
    const user = h.comments.Add({}, "user comment");
    user.Author = original.Author;
    user.Initial = "User";
    const oldKey = "docxtool_wps_preview_v2:" + sha256("c:\\fixtures\\original.docx");
    assert.ok(h.values.get(oldKey));
    h.document.FullName = "C:\\fixtures\\save-as.docx";
    h.document.Name = "save-as.docx";
    h.document.Saved = true;
    if (repeat) {
      await ribbonPreviewCommand(h, "preview", "repeat-save-as");
      assert.equal(original.deleted, true);
      assert.equal(h.comments.created[2].deleted, false);
    }
    await ribbonPreviewCommand(h, "clear_preview", "clear-save-as");
    assert.equal(original.deleted, true);
    assert.equal(user.deleted, false);
    if (repeat) assert.equal(h.comments.created[2].deleted, true);
    // The original on-disk file can still contain the preview saved before Save As.
    assert.ok(h.values.get(oldKey));
    const reopened = { ...h.document, FullName: "C:\\fixtures\\original.docx", Name: "original.docx", Comments: makeComments() };
    const persisted = reopened.Comments.Add({}, "saved preview");
    persisted.Author = original.Author;
    persisted.Initial = original.Initial;
    const personal = reopened.Comments.Add({}, "saved personal comment");
    personal.Author = original.Author;
    personal.Initial = "User";
    h.application.ActiveDocument = reopened;
    await ribbonPreviewCommand({ ...h, document: reopened }, "clear_preview", "clear-original");
    assert.equal(persisted.deleted, true);
    assert.equal(personal.deleted, false);
    assert.equal(h.values.get(oldKey), "");
    assert.deepEqual(h.saveAsFormats, []);
  });
}

test("clearing a saved draft never clears the next draft reusing its old name", async () => {
  const h = makeLivePreviewHarness();
  h.document.FullName = h.document.Name = "文档1";
  await h.waitForBridgeReady();
  await ribbonPreviewCommand(h, "preview", "first-draft");
  const draftKey = "docxtool_wps_preview_v2:" + sha256("文档1");
  h.document.FullName = "C:\\fixtures\\saved.docx";
  h.document.Name = "saved.docx";
  h.document.Saved = true;
  const next = { ...h.document, FullName: "文档1", Name: "文档1", Saved: false, Comments: makeComments() };
  h.application.ActiveDocument = next;
  const nextHarness = { ...h, document: next };
  await ribbonPreviewCommand(nextHarness, "preview", "second-draft");
  const nextSession = h.values.get(draftKey);
  assert.ok(nextSession);
  h.application.ActiveDocument = h.document;
  await ribbonPreviewCommand(h, "clear_preview", "first-clear");
  assert.equal(h.comments.created[0].deleted, true);
  assert.equal(next.Comments.created[0].deleted, false);
  assert.equal(h.values.get(draftKey), nextSession);
  h.application.ActiveDocument = next;
  await ribbonPreviewCommand(nextHarness, "clear_preview", "second-clear");
  assert.equal(next.Comments.created[0].deleted, true);
});

test("undo after clear, replacement and manual deletion still clears exact preview sessions only", async () => {
  const h = makeLivePreviewHarness();
  await h.waitForBridgeReady();
  const own = h.comments.Add({}, "user");
  await ribbonPreviewCommand(h, "preview", "first");
  const old = h.comments.Item(2);
  own.Author = old.Author;
  own.Initial = "本人";
  await ribbonPreviewCommand(h, "clear_preview", "clear");
  old.deleted = false; // WPS Undo revives the comment, not PluginStorage.
  await ribbonPreviewCommand(h, "preview", "second");
  assert.equal(old.deleted, true);
  assert.equal(h.comments.Count, 2);
  const current = h.comments.Item(2);
  await ribbonPreviewCommand(h, "clear_preview", "clear-again");
  old.deleted = current.deleted = false;
  await ribbonPreviewCommand(h, "clear_preview", "clear-restored");
  assert.equal(h.comments.Count, 1);
  assert.equal(h.comments.Item(1), own);
  assert.match(h.application.StatusBar, /已清除 2 条/);
  assert.deepEqual(h.saveAsFormats, []);
});

test("paper and official sessions restored by Undo cannot clear one another", async () => {
  const h = makeHostHarness();
  h.runtime.start();
  await h.waitForBridgeReady();
  const request = { ...requestContext("paper_preview", "paper-before-clear"), paper_template_id: "xizheng" };
  await h.runtime.runCommand("paper_preview", request);
  const paper = h.comments.Item(1);
  assert.match(paper.Author, /论文/);
  await h.runtime.runCommand("paper_clear_preview", requestContext("paper_clear_preview", "paper-clear"));
  assert.equal(paper.deleted, true);
  paper.deleted = false;
  await ribbonPreviewCommand(h, "preview", "official");
  assert.equal(paper.deleted, false);
  const official = h.comments.Item(2);
  await h.runtime.runCommand("paper_clear_preview", requestContext("paper_clear_preview", "paper-reclear"));
  assert.equal(official.deleted, false);
  assert.equal(paper.deleted, true);
});

test("partial clear stops on ignored Delete, reports the actual count and can be retried", async () => {
  const h = makeHostHarness({ bindingItems: [bindingItem("ABCD", 0, 2, 0), bindingItem("ABCD", 2, 4, 1)] });
  h.runtime.start();
  await h.waitForBridgeReady();
  const own = h.comments.Add({}, "user");
  await ribbonPreviewCommand(h, "preview", "two");
  const first = h.comments.Item(2);
  const originalDelete = first.Delete;
  first.Delete = () => {};
  await assert.rejects(ribbonPreviewCommand(h, "preview", "retry-blocked"), /WPS_PREVIEW_COMMENT_DELETE_FAILED/);
  const failure = h.logs.find(entry => entry.event === "preview.comment.delete_failed").details;
  assert.equal(failure.state, "partial");
  assert.equal(failure.complete, false);
  assert.equal(failure.deleted_count, 1);
  assert.equal(h.runtime.getStateSnapshot().active_request.request_status, "FAIL");
  assert.equal(h.comments.created.length, 3);
  first.Delete = originalDelete;
  await ribbonPreviewCommand(h, "clear_preview", "retry");
  assert.equal(h.comments.Count, 1);
  assert.equal(h.comments.Item(1), own);
});

test("a Delete exception after mutation is unconfirmed, not a false clear receipt", async () => {
  const h = makeLivePreviewHarness();
  await h.waitForBridgeReady();
  await ribbonPreviewCommand(h, "preview", "one");
  const mark = h.comments.Item(1);
  mark.Delete = function () { this.deleted = true; throw new Error("after mutation"); };
  await assert.rejects(ribbonPreviewCommand(h, "clear_preview", "ambiguous"), /WPS_PREVIEW_COMMENT_DELETE_UNCONFIRMED/);
  assert.equal(h.runtime.getStateSnapshot().active_request.request_status, "UNKNOWN");
  assert.equal(h.runtime.getStateSnapshot().stage, "preview_unconfirmed");
  assert.equal(h.events().includes("preview.clear.completed"), false);
});

for (const property of ["Initial", "Author"]) {
  test("ignored " + property + " assignment cannot silently leave a preview", async () => {
    const h = makeLivePreviewHarness();
    await h.waitForBridgeReady();
    const own = h.comments.Add({}, "user");
    const add = h.comments.Add;
    h.comments.Add = (...params) => {
      const mark = add(...params);
      Object.defineProperty(mark, property, { get() { return ""; }, set() {} });
      return mark;
    };
    await assert.rejects(ribbonPreviewCommand(h, "preview", "ignored"), /WPS_PREVIEW_COMMENT_METADATA_FAILED/);
    assert.equal(h.comments.Count, 1);
    assert.equal(h.comments.Item(1), own);
    assert.ok(h.events().includes("preview.comments.rollback.completed"));
    assert.equal(h.runtime.getStateSnapshot().active_request.request_status, "FAIL");
  });
}

test("on lost Add receipt, no cleanup by position or text and no safe-rollback claim", async () => {
  const h = makeLivePreviewHarness();
  await h.waitForBridgeReady();
  const own = h.comments.Add({}, "user");
  const add = h.comments.Add;
  h.comments.Add = (...params) => { add(...params); return null; };
  await assert.rejects(ribbonPreviewCommand(h, "preview", "lost"), /WPS_PREVIEW_COMMENT_CREATE_UNCONFIRMED/);
  assert.equal(h.comments.Count, 2);
  assert.equal(own.deleted, false);
  assert.ok(h.events().includes("preview.comments.rollback.failed"));
  assert.equal(h.events().includes("preview.comments.rollback.completed"), false);
  assert.equal(h.runtime.getStateSnapshot().active_request.request_status, "UNKNOWN");
});

test("if a failed preview cannot roll back a tagged comment, a later explicit clear can recover it", async () => {
  const h = makeHostHarness({ bindingItems: [bindingItem("ABCD", 0, 2, 0), bindingItem("ABCD", 2, 4, 1)], failAddAt: 3 });
  h.runtime.start();
  await h.waitForBridgeReady();
  const own = h.comments.Add({}, "personal");
  const add = h.comments.Add;
  h.comments.Add = (...params) => {
    const mark = add(...params);
    mark.Delete = () => {};
    return mark;
  };
  await assert.rejects(ribbonPreviewCommand(h, "preview", "failed"), /WPS_PREVIEW_COMMENT_CREATE_CALL_FAILED/);
  assert.equal(h.runtime.getStateSnapshot().active_request.request_status, "UNKNOWN");
  assert.equal(h.comments.Count, 2);
  h.comments.Item(2).Delete = function () { this.deleted = true; };
  await ribbonPreviewCommand(h, "clear_preview", "recover");
  assert.equal(h.comments.Count, 1);
  assert.equal(h.comments.Item(1), own);
});

test("unreadable comment before first target preflight does not cause partial deletion", async () => {
  const h = makeLivePreviewHarness();
  await h.waitForBridgeReady();
  h.comments.Add({}, "user");
  await ribbonPreviewCommand(h, "preview", "initial");
  const item = h.comments.Item;
  h.comments.Item = i => i === 1 ? null : item(i);
  await assert.rejects(ribbonPreviewCommand(h, "clear_preview", "read-failed"), /WPS_PREVIEW_COMMENT_READ_FAILED/);
  assert.equal(h.comments.Count, 2);
  assert.equal(h.logs.find(x => x.event === "preview.comment.read_failed").details.collection_read_failure_count, 1);
  h.comments.Item = item;
  await ribbonPreviewCommand(h, "clear_preview", "read-retry");
  assert.equal(h.comments.Count, 1);
});

test("a corrupt stored preview session cannot authorize deletion of personal comments", async () => {
  const h = makeLivePreviewHarness();
  await h.waitForBridgeReady();
  const own = h.comments.Add({}, "user");
  own.Author = "本机用户";
  own.Initial = "用户";
  h.values.set("docxtool_wps_preview_v2:" + sha256(h.document.FullName.toLowerCase()),
    JSON.stringify({ author: own.Author, initial: own.Initial, session_id: "not-a-preview" }));
  await assert.rejects(ribbonPreviewCommand(h, "clear_preview", "bad-session"), /WPS_PREVIEW_SESSION_JSON_INVALID/);
  assert.equal(own.deleted, false);
  assert.doesNotMatch(JSON.stringify(h.logs), /本机用户/);
});

test("unavailable live snapshot never saves or recognizes a stale file", async () => {
  const h = makeLivePreviewHarness();
  await h.waitForBridgeReady();
  delete h.document.WordOpenXML;
  await assert.rejects(ribbonPreviewCommand(h, "preview", "no-xml"), /WPS_NATIVE_SNAPSHOT_UNAVAILABLE/);
  assert.ok(h.events().includes("preview.snapshot.failed"));
  assert.ok(!h.events().includes("document.save.invoke.start"));
  assert.equal(h.apiCalls.some(c => c.path.startsWith("/v1/recognize")), false);
  assert.match(h.application.StatusBar, /无法生成预览/);
});

test("live changes during binding stop preview before clearing existing comments", async () => {
  let change = false;
  const h = makeLivePreviewHarness((path, doc) => {
    if (change && path === "/v1/recognize/bind") doc.WordOpenXML = "<user-edit/>";
  });
  await h.waitForBridgeReady();
  await ribbonPreviewCommand(h, "preview", "original-preview");
  change = true;
  await assert.rejects(ribbonPreviewCommand(h, "preview", "changed-preview"), /PREVIEW_PARAGRAPH_CHANGED/);
  assert.equal(h.comments.created.length, 1);
  assert.equal(h.comments.created[0].deleted, false);
  assert.match(h.application.StatusBar, /文档内容已变化/);
});

test("preview stops on document switch during snapshot transfer before binding or adding comments", async () => {
  const h = makeLivePreviewHarness((path, doc, app) => {
    if (path.endsWith("snapshot-chunk")) app.ActiveDocument = { ...doc, FullName: "C:\\fixtures\\other.docx" };
  });
  await h.waitForBridgeReady();
  await assert.rejects(ribbonPreviewCommand(h, "preview", "switch-during-live"), /PREVIEW_DOCUMENT_CHANGED/);
  assert.equal(h.apiCalls.some(c => c.path === "/v1/recognize"), false);
  assert.equal(h.comments.created.length, 0);
});

test("disk-only paper check still rejects unsaved changes without invoking Save", async () => {
  for (const command of ["paper_preview"]) {
    const h = makeLivePreviewHarness();
    await h.waitForBridgeReady();
    await assert.rejects(h.runtime.runCommand(command, requestContext(command, "disk-" + command)),
      /WPS_READONLY_REQUIRES_SAVED_DOCUMENT/);
    assert.ok(h.events().includes("document.readonly_preflight.unsaved"));
    assert.ok(!h.events().includes("document.save.invoke.start"));
    assert.ok(h.events().includes("host.command.failed"));
  }
});

test("Host logs Binder API failure at binding stage", async () => {
  const harness = makeHostHarness({
    routeOverride: async ({ path }) => {
      if (path !== "/v1/recognize/bind") return null;
      return {
        ok: false,
        status: 400,
        payload: { ok: false, error_code: "WPS_BINDING_SDK_FAILED" },
      };
    },
  });
  harness.runtime.start();

  await assert.rejects(
    harness.runtime.runCommand(
      "preview",
      requestContext("preview", "request-bind-fail"),
    ),
    /WPS_BINDING_SDK_FAILED/,
  );

  const apiFailure = harness.events().indexOf("api.request.failed");
  const bindingFailure = harness.events().indexOf("preview.binding.failed");
  const commandSummary = harness.events().indexOf("host.command.failed");
  assert.ok(apiFailure >= 0);
  assert.ok(bindingFailure > apiFailure);
  assert.ok(commandSummary > bindingFailure);
});

test("Host rolls back earlier comments when a later Comments.Add fails", async () => {
  const items = [bindingItem("ABCD", 0, 2, 0), bindingItem("ABCD", 2, 4, 1)];
  const harness = makeHostHarness({ bindingItems: items, failAddAt: 2 });
  harness.runtime.start();

  await assert.rejects(
    harness.runtime.runCommand(
      "preview",
      requestContext("preview", "request-comment-fail"),
    ),
    /WPS_PREVIEW_COMMENT_CREATE_CALL_FAILED/,
  );

  assert.equal(harness.comments.created.length, 1);
  assert.equal(harness.comments.created[0].deleted, true);
  assert.ok(harness.events().includes("preview.comment.create_call.failed"));
  assert.ok(harness.events().includes("preview.comments.rollback.completed"));
  assert.ok(!harness.events().includes("preview.comments.completed"));
});

test("Host rolls back comments when preview session storage fails", async () => {
  const items = [
    bindingItem("ABCD", 0, 2, 0),
    bindingItem("ABCD", 2, 4, 1, {
      binding_status: "review",
      review_level: "critical_review",
      recommended_action: "preview_only",
    }),
  ];
  const harness = makeHostHarness({ bindingItems: items });
  harness.runtime.start();
  const documentPathHash = sha256("c:\\fixtures\\sample.docx");
  harness.storage.failSetKey = `docxtool_wps_preview_v2:${documentPathHash}`;

  await assert.rejects(
    harness.runtime.runCommand(
      "preview",
      requestContext("preview", "request-session-fail"),
    ),
    /WPS_PREVIEW_SESSION_WRITE_FAILED/,
  );

  assert.equal(harness.comments.created.length, 2);
  assert.equal(harness.comments.created[0].Initial, "WPS");
  assert.equal(harness.comments.created[1].Initial, "WPS");
  assert.ok(harness.comments.created.every((comment) => comment.deleted));
  assert.ok(harness.events().includes("preview.session.write_failed"));
  assert.ok(harness.events().includes("preview.comments.rollback.completed"));
  assert.ok(!harness.events().includes("preview.comments.completed"));
});

test("Host clears both preview authors without deleting user or other plugin comments", async () => {
  const items = [
    bindingItem("ABCD", 0, 2, 0),
    bindingItem("ABCD", 2, 4, 1, {
      binding_status: "review",
      recommended_action: "preview_only",
    }),
  ];
  const harness = makeHostHarness({ bindingItems: items });
  harness.runtime.start();

  await harness.runtime.runCommand(
    "preview",
    requestContext("preview", "request-dual-author-preview"),
  );

  const userComment = harness.comments.Add({}, "");
  userComment.Author = "本机用户";
  userComment.Initial = "用户";
  const otherPluginComment = harness.comments.Add({}, "其他插件批注");
  otherPluginComment.Author = "OtherPlugin";
  otherPluginComment.Initial = "OTP";

  await harness.runtime.runCommand(
    "clear_preview",
    requestContext("clear_preview", "request-dual-author-clear"),
  );

  assert.equal(harness.comments.created[0].deleted, true);
  assert.equal(harness.comments.created[1].deleted, true);
  assert.equal(userComment.deleted, false);
  assert.equal(otherPluginComment.deleted, false);
});

test("Host clears legacy single-author preview sessions", async () => {
  const harness = makeHostHarness();
  const legacyComment = harness.comments.Add({}, "旧版预览批注");
  legacyComment.Author = "DocxTool·legacy01";
  legacyComment.Initial = "DCT";
  const userComment = harness.comments.Add({}, "");
  userComment.Author = "本机用户";
  userComment.Initial = "用户";
  const documentPathHash = sha256("c:\\fixtures\\sample.docx");
  harness.values.set(
    `docxtool_wps_preview_v2:${documentPathHash}`,
    JSON.stringify({
      session_id: "legacy-session",
      author: legacyComment.Author,
      initial: legacyComment.Initial,
    }),
  );
  harness.runtime.start();
  await harness.waitForBridgeReady();

  await harness.runtime.runCommand(
    "clear_preview",
    requestContext("clear_preview", "request-legacy-author-clear"),
  );

  assert.equal(legacyComment.deleted, true);
  assert.equal(userComment.deleted, false);
});

test("Host keeps metadata and cleanup failures as separate comment events", async () => {
  const harness = makeHostHarness({ failMetadataAt: 1, failDeleteAt: 1 });
  harness.runtime.start();

  await assert.rejects(
    harness.runtime.runCommand(
      "preview",
      requestContext("preview", "request-comment-double-fail"),
    ),
    /WPS_PREVIEW_COMMENT_METADATA_FAILED/,
  );

  assert.ok(harness.events().includes("preview.comment.metadata.failed"));
  assert.ok(harness.events().includes("preview.comment_cleanup.item.failed"));
  assert.ok(harness.events().includes("preview.comments.rollback.failed"));
  const summary = harness.logs.find((item) => item.event === "host.command.failed");
  assert.equal(summary.details.error_code, "WPS_PREVIEW_COMMENT_METADATA_FAILED");
});


test("Host harness refuses the retired replacement prepare route", async () => {
  const h = makeHostHarness();
  const response = await h.context.fetch("http://127.0.0.1:9527/v1/format/prepare", {
    method: "POST",
    body: JSON.stringify({ source_path: h.document.FullName }),
  });
  assert.equal(response.ok, false);
  assert.equal(response.status, 400);
  assert.deepEqual(await response.json(), {
    ok: false, error_code: "WPS_FORMAT_REPLACEMENT_RETIRED",
  });
});


function makeNativeOnlyHarness(options = {}) {
  let ref;
  const harness = makeHostHarness({
    ...options,
    routeOverride: async (call) => {
      const custom = await options.routeOverride?.(call);
      if (custom) return custom;
      if (!call.path.startsWith("/v1/format/native/")) return null;
      const action = call.path.split("/").at(-1);
      if (action === "snapshot-start") ref = call.body;
      const data = {
        "snapshot-start": { snapshot_id: "isolated-snapshot" },
        "snapshot-chunk": { received_chunks: 1 },
        prepare: { operation_id: "isolated-operation", plan: ref, native_log_batch_limit: options.nativeLogBatchLimit },
        finish: { state: call.body.outcome },
      };
      return { payload: { ok: true, data: data[action] || {} } };
    },
  });
  harness.document.WordOpenXML = "<document>native-only fixture</document>";
  harness.context.DocxToolNativeFormatter = { supportsAsyncBatches: true, supportsStagedBatches: true, supportsParagraphYield: true, supportsDocumentBatch: true,
    async apply({ saveToDisk }) {
      assert.equal(saveToDisk, false);
      return { applied: true, saved: false };
    },
  };
  return harness;
}

for (const mode of ["application", "command", "old_build", "unknown_build", "selected_plan", "old_server", "old_writer", "acceptance", "bad_receipt"]) test(`Ribbon application receipt negotiation: ${mode}`, async () => {
  const actual="<snapshot>after</snapshot>", digest=createHash("sha256").update(actual).digest("hex");
  const negotiated=["application","command","old_build","unknown_build","selected_plan","bad_receipt"].includes(mode);
  const direct=mode==="command"||mode==="bad_receipt";
  let sourceRef;
  const h=makeNativeOnlyHarness({nativeInPlaceTest:mode==="acceptance",routeOverride:async ({path,body})=>{
    if (!path.startsWith("/v1/format/native/")) return null;
    const reply=data=>({payload:{ok:true,data}}), action=path.split("/").at(-1);
    if(action==="snapshot-start") { sourceRef=body; return reply({snapshot_id:"source",received_chunks:1}); }
    if(action==="prepare") {
      assert.equal(body.format_verification,negotiated||mode==="old_server"?"not_run":undefined);
      return reply({operation_id:"operation",plan:{...sourceRef,scope_mode:mode==="selected_plan"?"selected":"whole"},
        ...(negotiated?{format_verification:"not_run"}:{})});
    }
    if(action==="verify-start") { assert.equal(body.proposed_revision,digest); return reply({snapshot_id:"actual",received_chunks:1}); }
    if(action==="verify-finish") { assert.equal(body.packet_literal_rows,undefined); return reply({verified:true,revision:digest}); }
    if(action==="finish"&&body.outcome==="applied") {
      if(negotiated) {
        assert.ok(!Object.hasOwn(body,"verified")); assert.equal(body.transaction_integrity_verified,true);
        assert.equal(body.format_verification,"not_run"); assert.equal(body.proposed_revision,digest);
        return reply({state:"applied",...(mode!=="bad_receipt"?{format_verification:"not_run",transaction_integrity_verified:true}:{})});
      }
      assert.equal(body.verified,true); assert.ok(!Object.hasOwn(body,"format_verification"));
      return reply({state:"applied"});
    }
    if(action==="finish"&&body.outcome==="recovery_required")return reply({state:"recovery_required"});
    assert.fail(action);
  }});
  const writer=h.context.DocxToolNativeFormatter;
  if(mode!=="old_writer") writer.supportsApplicationOnlyReceipt=true;
  if(mode!=="application") writer.supportsCommandWrite=true;
  if(mode==="unknown_build") Object.defineProperty(h.context.Application,"Build",{get(){throw Error("unavailable");}});
  else h.context.Application.Build=mode==="old_build"?"12.1.0.29690":"12.1.0.30321";
  writer.apply=async ({formatVerification,verifyStructure,commandWrite,onCheckpoint})=>{
    assert.equal(formatVerification,negotiated?"not_run":undefined);
    assert.equal(commandWrite,direct?true:undefined);
    if(direct) onCheckpoint({checkpoint:"command_plan_compiled",paragraph_count:1,planned_property_count:5,
      command_font_count:2,command_paragraph_count:1,command_binding_count:1,retained_original_validation_obligations_count:1});
    if(negotiated) { h.document.WordOpenXML=actual; assert.equal(await verifyStructure({wordOpenXml:actual}),true); }
    return {applied:true,saved:false,paragraph_count:1,...(negotiated?{format_verification:"not_run",transaction_integrity_verified:true}:{})};
  };
  h.runtime.start();await h.waitForBridgeReady();
  const req={...requestContext("apply","application-"+mode),source:"ribbon"};
  if(mode==="bad_receipt") { await assert.rejects(h.runtime.runCommand("apply",req)); assert.equal(h.runtime.getStateSnapshot().active_request.request_status,"UNKNOWN"); }
  else {
    await h.runtime.runCommand("apply",req);
    const state=h.runtime.getStateSnapshot();
    assert.equal(state.active_request.request_status,"PASS");
    assert.equal(state.format_result.format_verification,negotiated?"not_run":undefined);
    assert.equal(state.message.includes("格式未逐项回读"),negotiated);
    if(direct) {
      const checkpoint=h.logs.find(item=>item.event==="format.native.checkpoint"&&item.details.checkpoint==="command_plan_compiled");
      assert.equal(checkpoint.details.command_font_count,2);
      assert.equal(checkpoint.details.retained_original_validation_obligations_count,1);
    }
  }
});

test("Ribbon authenticates exact command rollback evidence without pretending full native readback",async()=>{
  const modes=["exact","verified_grid","snapshot_false","saved_false","saved_unknown","unstable_saved","retained_false",
    "retained_unknown","retained_standard_false","grid_false","grid_unknown","grid_contradictory","undo_zero","undo_twice",
    "undo_false","setter_failed","ownership_lost","save_called","record_uncertain","unknown_error","unknown_flag_missing",
    "not_rolled_back","not_attempted","grid_failure_property",
    "missing_receipt","wrong_request","cloned_binding","old_writer","old_server","old_build","strict_acceptance",
    "legacy_full","legacy_full_on_command_fallback","fake_all_native","receipt_flag_false","wrong_method","count_unknown"];
  for(const mode of modes){
    const direct=!["old_server","old_build","strict_acceptance","legacy_full"].includes(mode);
    const newWriter=mode!=="old_writer";
    const legacy=mode==="legacy_full"||mode==="legacy_full_on_command_fallback";
    const accepted=mode==="exact"||mode==="verified_grid"||legacy;
    let ref;
    const h=makeNativeOnlyHarness({nativeInPlaceTest:mode==="strict_acceptance",routeOverride:async({path,body})=>{
      if(!path.startsWith("/v1/format/native/"))return null;
      const reply=data=>({payload:{ok:true,data}}),action=path.split("/").at(-1);
      if(action==="snapshot-start"){ref=body;return reply({snapshot_id:"source",received_chunks:1});}
      if(action==="prepare")return reply({operation_id:"bound-operation",plan:{...ref,scope_mode:"whole"},
        ...(body.format_verification==="not_run"&&mode!=="old_server"?{format_verification:"not_run"}:{})});
      if(action==="finish"){
        assert.equal(body.operation_id,"bound-operation");
        assert.equal(body.document_identity,ref.document_identity);assert.equal(body.document_revision,ref.document_revision);
        assert.equal(body.host_generation,ref.host_generation);assert.equal(body.save_called,false);
        assert.equal(body.outcome,accepted?"rolled_back":"recovery_required");
        assert.equal(body.verified,accepted);
        assert.equal(body.retry_snapshot,false);
        assert.equal(body.format_verification,undefined);
        assert.equal(body.transaction_integrity_verified,undefined);
        assert.equal(body.commandRollbackBinding,undefined);
        return reply({state:body.outcome});
      }
      assert.fail(action);
    }});
    const w=h.context.DocxToolNativeFormatter;
    w.supportsApplicationOnlyReceipt=mode!=="legacy_full";w.supportsCommandWrite=mode!=="legacy_full";
    if(newWriter)w.supportsCommandRollbackReceipt=true;
    h.context.Application.Build=mode==="old_build"?"12.1.0.29690":"12.1.0.30321";
    w.apply=async({commandWrite,commandRollbackBinding,onCheckpoint})=>{
      assert.equal(commandWrite,direct?true:undefined,mode);
      assert.equal(Boolean(commandRollbackBinding),direct&&newWriter,mode);
      if(commandRollbackBinding){
        assert.ok(Object.isFrozen(commandRollbackBinding));assert.equal(commandRollbackBinding.operation_id,"bound-operation");
        assert.equal(commandRollbackBinding.request_id,"rb-"+mode);assert.equal(commandRollbackBinding.document_revision,ref.document_revision);
      }
      onCheckpoint({checkpoint:"write_started"});
      const e=Object.assign(new Error("WPS_NATIVE_READBACK_MISMATCH"),{rolledBack:true,recoveryRequired:false,unknown:false});
      const evidence={write_attempted:true,save_called:false,ownership_lost:false,rollback_attempted:true,
        rollback_snapshot_matches:true,rollback_setter_failed:false,rollback_saved_matches:true,rollback_saved_state_stable:true,
        rollback_command_fields_verification:"snapshot_only",rollback_snapshot_only_property_count:7,
        rollback_property_readback_matches:null,rollback_standard_property_readback_matches:null,
        rollback_retained_property_readback_matches:true,rollback_retained_standard_property_readback_matches:true,
        rollback_grid_verification:"not_applicable",rollback_undo_count:1,rollback_single_undo_confirmed:true,
        rollback_snapshot_receipt_verified:true};
      if(legacy){
        e.nativeEvidence={write_attempted:true,rollback_snapshot_matches:true,rollback_setter_failed:false,rollback_property_readback_matches:true};
        throw e;
      }
      const supersede={
        snapshot_false:{rollback_snapshot_matches:false},saved_false:{rollback_saved_matches:false},saved_unknown:{rollback_saved_matches:undefined},
        unstable_saved:{rollback_saved_state_stable:false},retained_false:{rollback_retained_property_readback_matches:false},
        retained_unknown:{rollback_retained_property_readback_matches:null},retained_standard_false:{rollback_retained_standard_property_readback_matches:false},
        grid_false:{rollback_grid_verification:"verified",rollback_drawing_grid_readback_matches:false,rollback_text_grid_readback_matches:true},
        grid_unknown:{rollback_grid_verification:"verified",rollback_text_grid_readback_matches:true},
        grid_contradictory:{rollback_drawing_grid_readback_matches:false},
        grid_failure_property:{rollback_drawing_grid_failed_property:"GridOriginHorizontal"},
        verified_grid:{rollback_grid_verification:"verified",rollback_drawing_grid_readback_matches:true,rollback_text_grid_readback_matches:true},
        undo_zero:{rollback_undo_count:0},undo_twice:{rollback_undo_count:2},undo_false:{rollback_single_undo_confirmed:false},
        setter_failed:{rollback_setter_failed:true},ownership_lost:{ownership_lost:true},save_called:{save_called:true},
        not_attempted:{write_attempted:false},
        fake_all_native:{rollback_property_readback_matches:true},receipt_flag_false:{rollback_snapshot_receipt_verified:false},
        wrong_method:{rollback_command_fields_verification:"unsupported"},count_unknown:{rollback_snapshot_only_property_count:null}};
      Object.assign(evidence,supersede[mode]||{});
      if(mode==="record_uncertain")e.recoveryRequired=true;
      if(mode==="unknown_error")e.unknown=true;
      if(mode==="unknown_flag_missing")delete e.unknown;
      if(mode==="not_rolled_back")e.rolledBack=false;
      if(mode!=="missing_receipt"&&commandRollbackBinding)e.commandRollbackReceipt=mode==="wrong_request"?
        Object.freeze({...commandRollbackBinding,request_id:"another-request"}):mode==="cloned_binding"?
          Object.freeze({...commandRollbackBinding}):commandRollbackBinding;
      e.nativeEvidence=evidence;throw e;
    };
    h.runtime.start();await h.waitForBridgeReady();
    await assert.rejects(h.runtime.runCommand("apply",{...requestContext("apply","rb-"+mode),source:"ribbon"}),
      accepted?/WPS_NATIVE_READBACK_MISMATCH/:/WPS_TRANSACTION_RECOVERY_REQUIRED/,mode);
    const finishes=h.apiCalls.filter(c=>c.path.endsWith("/native/finish"));
    assert.equal(finishes.length,1,mode);
    assert.equal(finishes[0].headers["X-DocxTool-Request-Id"],"rb-"+mode);
    assert.equal(h.runtime.getStateSnapshot().active_request.request_status,accepted?"FAIL":"UNKNOWN",mode);
    if(mode==="exact"){
      const event=h.logs.find(x=>x.event==="format.native.failed"&&x.details?.rollback_snapshot_receipt_verified);
      assert.ok(event);assert.equal(event.details.rollback_command_fields_verification,"snapshot_only");
      assert.notEqual(event.details.rollback_property_readback_matches,true);
      assert.equal(event.details.rollback_undo_count,1);
      assert.equal(event.details.rollback_snapshot_receipt_accepted,true);
    }
  }
});

test("Host negotiates direct cleanup with the selected writer and records its actual reset counts", async () => {
  for (const version of [43, 44, 45, 46, 47, 48, 49, 50]) {
    const enabled = version >= 44;
    const h = makeNativeOnlyHarness();
    const writer = h.context.DocxToolNativeFormatter;
    if (enabled) writer.supportsDirectCleanup = true;
    if (version >= 45) writer.supportsCleanupWithLayout = true;
    if (version >= 47) writer.supportsTemplateCleanup = true;
    if (version >= 50) writer.supportsSoftBreakFormat = true;
    writer.apply = async ({onCheckpoint}) => {
      if (enabled) onCheckpoint({checkpoint:"direct_format_cleanup", paragraph_count:1, font_range_count:2,
        change_count:3, duration_ms:42, state:"completed", eligible_count:6, unchanged_count:1, protected_count:2,
        unavailable_count:1, skipped_count:4, unresolved_count:0, applied_count:2});
      return {applied:true, saved:false};
    };
    h.runtime.start();
    await h.runtime.runCommand("apply", requestContext("apply","cleanup-test"));
    const prepare = h.apiCalls.find(c => c.path === "/v1/format/native/prepare");
    assert.equal(prepare.body.direct_cleanup,enabled ? true : undefined);
    assert.equal(prepare.body.cleanup_with_layout,version >= 45 ? true : undefined);
    assert.equal(prepare.body.template_cleanup,version >= 47 ? true : undefined);
    assert.equal(prepare.body.soft_break_format,version >= 50 ? true : undefined);
    const log = h.logs.find(item => item.details?.checkpoint === "direct_format_cleanup");
    assert.equal(Boolean(log),enabled);
    if (enabled) assert.deepEqual([log.details.paragraph_count,log.details.font_range_count,log.details.change_count,
      log.details.duration_ms,log.details.state],[1,2,3,42,"completed"]);
    if (enabled) assert.deepEqual([log.details.eligible_count, log.details.unchanged_count, log.details.protected_count,
      log.details.unavailable_count, log.details.skipped_count, log.details.unresolved_count, log.details.applied_count],
      [6,1,2,1,4,0,2]);
  }
});

test("Ribbon startup and native formatting tolerate unavailable status display without bypassing identity", async () => {
  for (const mode of ["missing", "read", "write", "readback"]) {
    const harness = makeNativeOnlyHarness();
    if (mode === "missing") delete harness.application.DisplayStatusBar;
    else Object.defineProperty(harness.application, "DisplayStatusBar", {
      get() { if (mode === "read") throw Error("private detail"); return false; },
      set() { if (mode === "write") throw Error("private detail"); }
    });
    Object.defineProperty(harness.application, "StatusBar", { set() { throw Error("private detail"); } });
    assert.equal(harness.runtime.start(), "started");
    await harness.waitForBridgeReady();
    const request = { ...requestContext("apply", "no-display"), source: "ribbon" };
    await harness.runtime.runCommand("apply", request);
    assert.equal(harness.runtime.getStateSnapshot().active_request.request_status, "PASS");
    assert.ok(harness.events().includes("host.ui_state.status_bar.enable_failed"));
    assert.ok(harness.events().includes("host.ui_state.status_bar.message_failed"));
    assert.ok(!JSON.stringify(harness.logs).includes("private detail"));
    await assert.rejects(harness.runtime.runCommand("apply", {
      ...request, request_id: "ribbon-wrong-document", ribbon_document_path_hash: "0".repeat(64)
    }), /WPS_RIBBON_DOCUMENT_CHANGED/);
  }
});

test("Host keeps status visible while native formatting never reopens the source", async () => {
  const harness = makeNativeOnlyHarness();
  harness.application.DisplayStatusBar = false;
  harness.application.Documents.Open = () => assert.fail("native formatting must not reopen the source");
  harness.runtime.start();
  assert.equal(harness.application.DisplayStatusBar, true);
  await harness.runtime.runCommand("apply", requestContext("apply", "native-status"));
  assert.equal(harness.application.DisplayStatusBar, true);
});

test("Ribbon batches only negotiated checkpoints and flushes the last partial group on failure",async()=>{
  for (const limit of [undefined,32]) {
    const harness=makeNativeOnlyHarness({nativeLogBatchLimit:limit});
    harness.context.DocxToolNativeFormatter.apply=async({onCheckpoint})=>{
      for(let i=0;i<65;i++) onCheckpoint({checkpoint:"paragraph_batch_yielded",
        stage:"body_base",host_paragraph_index:i,yield_method:"scheduler",paragraph_text:"private"});
      throw Error("WPS_NATIVE_HOST_FAILURE");
    };
    harness.runtime.start();
    await assert.rejects(harness.runtime.runCommand("apply",{
      ...requestContext("apply","native-batch"),source:"ribbon"
    }),/WPS_NATIVE_HOST_FAILURE/);
    const batches=harness.logs.filter(item=>item.entries);
    assert.deepEqual(batches.map(item=>item.entries.length),limit?[32,32,1]:[]);
    const lines=harness.logs.flatMap(item=>item.entries||[item]).filter(item=>item.event==="format.native.checkpoint");
    assert.deepEqual(lines.map(item=>item.details.host_paragraph_index),Array.from({length:65},(_,i)=>i));
    assert.ok(lines.every(item=>item.details.yield_method==="scheduler" &&
      !("paragraph_text" in item.details) && item.details.request_id==="native-batch"));
  }
});

test("Ribbon uses document batching and one quiet status instead of paragraph progress", async () => {
  const harness = makeNativeOnlyHarness();
  const statusUpdates = [];
  let currentStatus = "";
  Object.defineProperty(harness.application, "StatusBar", {
    configurable: true,
    get() { return currentStatus; },
    set(value) { currentStatus = String(value); statusUpdates.push(currentStatus); },
  });
  harness.context.DocxToolNativeFormatter.apply = async ({ saveToDisk, documentBatch, refreshParagraphs, onProgress, onCheckpoint }) => {
    assert.equal(saveToDisk, false);
    assert.equal(documentBatch, true);
    assert.equal(refreshParagraphs, false);
    assert.equal(onProgress, undefined);
    onCheckpoint({ checkpoint: "native_stage_planned", block_count: 2, paragraph_count: 2 });
    onCheckpoint({ checkpoint: "native_stage_completed", stage: "body_base", merged_write_count: 1, merged_target_count: 2 });
    return { applied: true, saved: false };
  };
  harness.runtime.start();
  await harness.runtime.runCommand("apply", {
    ...requestContext("apply", "native-progress"),
    source: "ribbon",
  });

  assert.ok(statusUpdates.includes("正在排版…"));
  assert.equal(statusUpdates.some(message => /逐段|1\/2|2\/2/.test(message)), false);
  const merged = harness.logs.find(item => item.details.merged_write_count === 1);
  assert.equal(merged.details.merged_target_count, 2);
  assert.ok(harness.logs.some(item => item.event === "format.native.batch.enabled" &&
    item.details.write_mode === "document_batch"));
  assert.equal(harness.logs.filter(({ event }) => event === "host.ui_state.status_bar.message").length, 2);
  const timing = harness.logs.find(item => item.event === "format.native.completed").details;
  for (const key of ["capture_rows_ms", "capture_xml_ms", "snapshot_upload_ms", "prepare_ms", "host_apply_ms",
    "structure_verify_ms", "commit_ms", "presentation_ms"]) assert.ok(Number.isInteger(timing[key]) && timing[key] >= 0);
  assert.ok(timing.structure_verify_ms <= timing.host_apply_ms);
});

test("Staged Ribbon reports real phase boundaries and safe heading levels without premature completion", async () => {
  const harness = makeNativeOnlyHarness();
  let status = "";
  const updates = [];
  Object.defineProperty(harness.application, "StatusBar", {
    configurable: true, get() { return status; }, set(value) { status = String(value); updates.push(status); }
  });
  harness.context.DocxToolNativeFormatter.apply = async ({ onCheckpoint, onProgress }) => {
    assert.equal(onProgress, undefined);
    onCheckpoint({ checkpoint: "native_stage_planned", block_count: 9, paragraph_count: 4 });
    for (const [stage, levels] of [["page", [null]], ["body_base", [null, null]], ["headings", [0, 1, 2]],
                                   ["body_detail", [null]], ["structures", []]]) {
      for (const level of levels) {
        onCheckpoint({ checkpoint:"paragraph_batch_yielded", stage, change_count:1,
          ...(level === null ? {} : { heading_level: level }), document_text:"private-marker",
          yield_mode:"event_loop", event_loop_yield_ms:0 });
      }
      onCheckpoint({ checkpoint:"native_stage_completed", stage, block_count:levels.length, change_count:levels.length });
    }
    onCheckpoint({ checkpoint:"paragraph_batch_stopped", stage:"headings", heading_level:"private-marker" });
    return { applied:true, saved:false };
  };
  harness.runtime.start();
  await harness.waitForBridgeReady();
  await harness.runtime.runCommand("apply", { ...requestContext("apply", "staged-ui"), source:"ribbon" });
  const stages = harness.logs.filter(({details}) => details.checkpoint === "native_stage_completed").map(({details}) => details);
  assert.deepEqual(stages.map(({stage}) => stage), ["page","body_base","headings","body_detail","structures"]);
  assert.equal(stages.at(-1).change_count, 0);
  assert.ok(harness.logs.some(item => item.details.stage === "structures" && item.message.includes("无需写入")));
  assert.deepEqual(updates.filter(text => text.startsWith("正在排版：")), []);
  assert.equal(updates.some(text => text.includes("4/4")), false);
  assert.ok(updates.includes("正在排版…"));
  assert.equal(harness.runtime.getStateSnapshot().active_request.request_status, "PASS");
  const headingBatches = harness.logs.filter(({details}) => details.stage === "headings" && details.checkpoint === "paragraph_batch_yielded");
  assert.deepEqual(headingBatches.map(({details}) => details.heading_level), [0,1,2]);
  assert.equal(JSON.stringify(harness.logs).includes("private-marker"), false);
});

test("Ribbon enables cancellable document formatting without a per-character cadence; phase and receipt keep one owner", async () => {
  const harness = makeNativeOnlyHarness();
  harness.runtime.start();
  await harness.waitForBridgeReady();
  const seen = [];
  harness.context.DocxToolNativeFormatter.apply = async ({ animation, onCheckpoint }) => {
    seen.push(animation ? Object.keys(animation) : undefined);
    if (animation) {
      assert.equal(animation.isCancelled(), false);
      assert.equal(harness.runtime.getApplyLabel(), "重新排版");
      assert.equal(harness.runtime.getActionEnabled("cancel_apply"), true);
      assert.equal(harness.runtime.getActionEnabled("apply"), true);
      onCheckpoint({ checkpoint: "paragraph_batch_yielded", batch_index: 1, yield_mode: "event_loop", event_loop_yield_ms: 0 });
      onCheckpoint({ checkpoint: "write_readback_passed" });
      assert.equal(harness.runtime.getActionEnabled("apply"), false, "do not accept cancel after the last write");
      harness.runtime.handleRibbonAction("apply");
      assert.equal(animation.isCancelled(), false);
    } else {
      assert.equal(harness.runtime.getApplyLabel(), "一键排版");
      assert.equal(harness.runtime.getActionEnabled("apply"), false);
    }
    return { applied: true, saved: false };
  };
  for (const requestId of ["ribbon-fast", "ribbon-next", "ribbon-third"]) {
    await harness.runtime.runCommand("apply", {
      ...requestContext("apply", requestId), source: "ribbon",
      ribbon_document_path_hash: sha256("c:\\fixtures\\sample.docx"),
    });
  }
  await harness.runtime.runCommand("apply", requestContext("apply", "silent"));
  assert.deepEqual(seen, [["isCancelled"], ["isCancelled"], ["isCancelled"], undefined]);
  assert.equal(harness.runtime.getApplyLabel(), "一键排版");
  const batchLogs = harness.logs.filter(({details}) => details.checkpoint === "paragraph_batch_yielded");
  assert.deepEqual(batchLogs.map(({details}) => details.yield_mode), ["event_loop", "event_loop", "event_loop"]);
  assert.ok(batchLogs.every(({details}) => !("interval_ms" in details)));
});

test("A legacy intermediate refresh flag cannot misreport a verified document batch", async () => {
  const harness = makeNativeOnlyHarness();
  harness.context.DocxToolNativeFormatter.apply = async () => ({
    applied: true, saved: false, animation_refresh_unavailable: true
  });
  harness.runtime.start();
  await harness.waitForBridgeReady();
  await harness.runtime.runCommand("apply", { ...requestContext("apply", "degraded-display"), source:"ribbon" });
  const state = harness.runtime.getStateSnapshot();
  assert.equal(state.active_request.request_status, "PASS");
  assert.doesNotMatch(state.message, /逐段变化/);
  assert.match(harness.application.StatusBar, /未保存/);
});

test("Delivered Ribbon formatting requests repaint of the same window only after the applied receipt", async () => {
  const states = [];
  let receipt = false, finalRefresh = 0;
  const harness = makeNativeOnlyHarness({ routeOverride: async ({ path, body }) => {
    if (path === "/v1/format/native/finish") receipt = true;
    if (path === "/v1/bridge/state") {
      if (body.format_repaint) assert.ok(finalRefresh);
      states.push(body);
    }
    return null;
  } });
  harness.application.ActiveWindow = { Hwnd: 9876543 };
  harness.application.ScreenUpdating = false;
  harness.application.ScreenRefresh = function () {
    assert.equal(receipt, true);
    assert.equal(this.ScreenUpdating, true);
    this.ScreenUpdating = false;
    finalRefresh++;
  };
  const seen = [];
  harness.context.DocxToolNativeFormatter.apply = async ({ animation }) => {
    seen.push(animation ? Object.keys(animation) : undefined);
    return { applied: true, saved: false };
  };
  harness.runtime.start();
  await harness.waitForBridgeReady();
  const id = "ribbon-progressive-from-dialog";
  harness.deliverBridgeCommand({ command: "apply", source: "ribbon", request_id: id, pane_instance_id: "",
    document_path_hash: sha256("c:\\fixtures\\sample.docx"),
    authorization: { request_id: id, config_version: "active-test" } });
  await harness.waitForBridgeReady();
  assert.deepEqual(seen, [["isCancelled"]]);
  const bound = states.filter(item => item.format_window !== undefined);
  assert.equal(bound.length, 1);
  assert.equal(bound[0].format_window, 9876543);
  assert.equal(bound[0].state.active_request.request_status, "CLAIMED");
  assert.equal(bound[0].state.active_request.request_id, id);
  const repaint = states.filter(item => item.format_repaint !== undefined);
  assert.equal(repaint.length, 1);
  assert.equal(repaint[0].format_repaint, 9876543);
  assert.equal(repaint[0].state.active_request.request_status, "PASS");
  assert.equal(repaint[0].state.active_request.request_id, id);
  assert.equal(harness.application.ScreenUpdating, true);
  assert.equal(finalRefresh, 1);
  assert.ok(states.every(item => !JSON.stringify(item.state).includes("9876543")));
  assert.ok(!JSON.stringify(harness.logs).includes("9876543"));
  assert.equal(harness.runtime.getStateSnapshot().active_request.request_id, id);
  assert.equal(harness.runtime.getStateSnapshot().active_request.request_status, "PASS");
});

test("Failed repaint or a changed window/document cannot turn an applied receipt into failure or toast completion", async () => {
  for (const changed of ["none", "window", "document", "after_refresh"]) {
    const states = [];
    const harness = makeNativeOnlyHarness({ routeOverride: async ({ path, body }) => {
      if (path === "/v1/bridge/state") states.push(body);
      if (path === "/v1/format/native/finish") {
        if (changed === "window") harness.application.ActiveWindow.Hwnd = 22;
        if (changed === "document") switchDocument();
      }
      return null;
    } });
    const switchDocument = () => {
      harness.application.ActiveDocument = { ...harness.document, FullName: "C:\\fixtures\\other.docx" };
    };
    harness.application.ActiveWindow = { Hwnd: 11 };
    harness.application.ScreenUpdating = true;
    let called = 0;
    harness.application.ScreenRefresh = () => {
      called++;
      if (changed === "after_refresh") switchDocument();
      else throw new Error("refresh unsupported");
    };
    harness.runtime.start();
    await harness.waitForBridgeReady();
    const id = "ribbon-repaint-degraded";
    harness.deliverBridgeCommand({ command: "apply", source: "ribbon", request_id: id, pane_instance_id: "",
      document_path_hash: sha256("c:\\fixtures\\sample.docx"),
      authorization: { request_id: id, config_version: "active-test" } });
    await harness.waitForBridgeReady();
    assert.equal(harness.runtime.getStateSnapshot().active_request.request_status, "PASS");
    assert.equal(called, ["none", "after_refresh"].includes(changed) ? 1 : 0);
    assert.ok(states.every(item => !item.format_repaint));
  }
});

test("Pressing the separate cancel button cancels only the active request and keeps unknown outcomes distinct", async () => {
  for (const unknown of [false, true]) {
    const harness = makeNativeOnlyHarness();
    let entered, resume;
    const paused = new Promise(resolve => { entered = resolve; });
    const go = new Promise(resolve => { resume = resolve; });
    harness.context.DocxToolNativeFormatter.apply = async ({ animation }) => {
      entered(); await go;
      assert.equal(animation.isCancelled(), true);
      const error = new Error("WPS_NATIVE_FORMAT_CANCELLED");
      error.recoveryRequired = unknown;
      throw error;
    };
    harness.runtime.start();
    await harness.waitForBridgeReady();
    const alerts = [];
    harness.application.alert = message => alerts.push(message);
    const id = "ribbon-cancel-" + String(unknown);
    const result = harness.runtime.runCommand("apply", {
      ...requestContext("apply", id), source: "ribbon", ribbon_document_path_hash: sha256("c:\\fixtures\\sample.docx"),
    });
    await paused;
    assert.equal(harness.runtime.getActionEnabled("preview"), false);
    harness.runtime.handleRibbonAction("cancel_apply");
    harness.runtime.handleRibbonAction("cancel_apply");
    assert.equal(harness.runtime.getApplyLabel(), "正在取消");
    assert.equal(harness.runtime.getActionEnabled("apply"), false);
    assert.equal(harness.dialogCalls.length, 0);
    resume();
    if (unknown) await assert.rejects(result, /WPS_TRANSACTION_RECOVERY_REQUIRED/);
    else await result;
    const state = harness.runtime.getStateSnapshot();
    assert.equal(state.active_request.request_id, id);
    assert.equal(state.active_request.request_status, unknown ? "UNKNOWN" : "CANCELLED");
    assert.deepEqual(alerts, []);
    if (unknown) assert.match(state.message, /排版已停止/);
    assert.equal(state.stage, unknown ? "recovery_required" : "cancelled");
    assert.equal(harness.runtime.getApplyLabel(), "一键排版");
    const finish = harness.apiCalls.find(({path}) => path === "/v1/format/native/finish");
    assert.equal(finish.body.outcome, unknown ? "recovery_required" : "rolled_back");
    assert.equal(finish.body.save_called, false);
    assert.equal(harness.events().includes("format.native.cancelled"), !unknown);
    assert.equal(harness.logs.filter(({event}) => event === "format.native.cancel.requested").length, 1);
    assert.equal(harness.events().includes("host.command.failed"), unknown);
  }
});

test("Cancellation during async preparation settles the returned plan without entering the writer", async () => {
  let entered, resume;
  const waiting = new Promise(resolve => { entered = resolve; });
  const go = new Promise(resolve => { resume = resolve; });
  const harness = makeNativeOnlyHarness({ routeOverride: async ({path}) => {
    if (path === "/v1/format/native/prepare") { entered(); await go; }
    return null;
  } });
  harness.context.DocxToolNativeFormatter.apply = () => assert.fail("cancelled preparation must not write");
  harness.runtime.start();
  await harness.waitForBridgeReady();
  const run = harness.runtime.runCommand("apply", { ...requestContext("apply", "prepare-cancel"), source:"ribbon" });
  await waiting;
  harness.runtime.handleRibbonAction("cancel_apply");
  resume(); await run;
  assert.equal(harness.runtime.getStateSnapshot().active_request.request_status, "CANCELLED");
  assert.equal(harness.apiCalls.find(({path}) => path === "/v1/format/native/finish").body.outcome, "rolled_back");
});

for (const scenario of ["verified", "prepare", "unknown", "finish", "flush", "switch", "replace"]) {
  test("Ribbon restart waits for safe cancellation and fresh submission: " + scenario, async () => {
    const order = [];
    const restart = () => {
      harness.runtime.handleRibbonAction("apply");
      harness.runtime.handleRibbonAction("apply");
      assert.equal(harness.runtime.getApplyLabel(), "正在重排");
      assert.equal(harness.runtime.getActionEnabled("cancel_apply"), false);
    };
    const harness = makeNativeOnlyHarness({
      rawText: "第一页", paragraphSpecs: [{ text: "第一页", start: 0, end: 4 }], pageStarts: [0],
      routeOverride: async ({ path, body, document }) => {
        if (path === "/v1/format/native/prepare" && scenario === "prepare") restart();
        if (path === "/v1/format/native/finish") {
          order.push(body.outcome);
          if (scenario === "finish") return { payload: { ok: true, data: { state: "recovery_required" } } };
        }
        if (path === "/v1/bridge/state" && body.state.active_request?.request_status === "CANCELLED") {
          order.push("cancelled");
          if (scenario === "flush") return { ok: false, status: 503, payload: { ok: false } };
        }
        if (path === "/v1/format/profiles/active") {
          order.push("profile");
          if (scenario === "switch") document.FullName = "C:\\fixtures\\other.docx";
          if (scenario === "replace") harness.context.DocxToolHostRuntime = {};
        }
        if (path === "/v1/bridge/command") {
          order.push("submit");
          return { payload: { ok: true, data: { command_sequence: 2 } } };
        }
        return null;
      }
    });
    harness.context.DocxToolNativeFormatter.apply = async ({ animation, onCheckpoint }) => {
      assert.notEqual(scenario, "prepare");
      onCheckpoint({ checkpoint: "write_started" });
      restart();
      assert.equal(animation.isCancelled(), true);
      throw Object.assign(new Error("WPS_NATIVE_FORMAT_CANCELLED"), {
        rolledBack: true, nativeEvidence: { write_attempted: true, rollback_snapshot_matches: true,
          rollback_property_readback_matches: scenario !== "unknown", rollback_setter_failed: false }
      });
    };
    harness.runtime.start();
    await harness.waitForBridgeReady();
    const old = { ...requestContext("apply", "ribbon-old"), source: "ribbon",
      ribbon_document_path_hash: sha256("c:\\fixtures\\sample.docx"), format_config: { stale: true },
      format_scope: scenario === "verified" ? { mode: "pre_format_pages", page_spec: "1" } : null };
    const result = harness.runtime.runCommand("apply", old);
    if (["unknown", "finish"].includes(scenario)) await assert.rejects(result, /WPS_TRANSACTION_RECOVERY_REQUIRED/);
    else if (scenario === "flush") await assert.rejects(result);
    else await result;
    const commands = harness.apiCalls.filter(call => call.path === "/v1/bridge/command");
    assert.equal(harness.runtime.getBusy(), false);
    assert.equal(harness.runtime.getActionEnabled("cancel_apply"), false);
    assert.equal(harness.dialogCalls.length, 0);
    assert.equal(harness.logs.filter(item => item.event === "format.native.restart.requested").length, 1);
    if (["verified", "prepare"].includes(scenario)) {
      assert.deepEqual(order, ["rolled_back", "cancelled", "profile", "submit"]);
      assert.equal(commands.length, 1);
      const { body } = commands[0];
      assert.notEqual(body.request_id, old.request_id);
      assert.match(body.request_id, /^ribbon-/);
      assert.ok(body.host_context_id);
      assert.equal(body.document_path_hash, old.ribbon_document_path_hash);
      assert.deepEqual(body.format_scope ?? null, old.format_scope);
      assert.equal(body.format_config.page.line_spacing_pt, 28);
      assert.equal(harness.events().includes("format.native.restart.submitted"), true);
    } else {
      assert.equal(commands.length, 0);
      assert.equal(harness.events().includes("format.native.restart.blocked"), true);
    }
  });
}

test("Old selected foreground writers cannot silently run a synchronous animation", async () => {
  for (const capability of ["supportsAsyncBatches", "supportsStagedBatches", "supportsParagraphYield", "supportsDocumentBatch"]) {
    const harness = makeNativeOnlyHarness();
    delete harness.context.DocxToolNativeFormatter[capability];
    harness.context.DocxToolNativeFormatter.apply = () => assert.fail("old writer must not silently bypass the requested mode");
    harness.runtime.start();
    await harness.waitForBridgeReady();
    await assert.rejects(harness.runtime.runCommand("apply", { ...requestContext("apply", "old-writer"), source:"ribbon" }),
      /WPS_NATIVE_BATCH_WRITER_UNAVAILABLE/);
    assert.equal(harness.apiCalls.some(({path}) => path === "/v1/format/native/prepare"), false);
  }
});

test("Closing the active document stops the current Ribbon writer without a modal or stale retry", async () => {
  const harness = makeNativeOnlyHarness();
  const alerts = [];
  harness.application.alert = message => alerts.push(message);
  harness.context.DocxToolNativeFormatter.apply = async ({ assertCurrent, onCheckpoint }) => {
    onCheckpoint({ checkpoint: "write_started" });
    harness.application.ActiveDocument = null;
    assertCurrent({ phase: "between_batches" });
    assert.fail("closed document must stop the writer");
  };
  harness.runtime.start();
  await harness.waitForBridgeReady();
  await assert.rejects(harness.runtime.runCommand("apply", {
    ...requestContext("apply", "closed-doc"), source: "ribbon"
  }), /WPS_TRANSACTION_RECOVERY_REQUIRED/);
  assert.equal(harness.runtime.getBusy(), false);
  assert.deepEqual(alerts, []);
  assert.equal(harness.apiCalls.filter(call => call.path.endsWith("/native/prepare")).length, 1);
  assert.equal(harness.apiCalls.find(call => call.path.endsWith("/native/finish")).body.outcome, "recovery_required");
});

test("Ribbon observes replacement in a separate Host context without polling per character",async()=>{
  let release;
  const waits=[];
  const harness=makeNativeOnlyHarness({routeOverride:async({path,body})=>{
    if(path!=="/v1/bridge/state/wait") return null;
    waits.push(body);
    if(body.timeout_seconds===0) return null;
    return new Promise(resolve=>{release=()=>resolve({payload:{ok:true,data:{
      host_generation:body.host_generation+1,generation_changed:true,state_revision:body.after_revision+1
    }}});});
  }});
  harness.context.DocxToolNativeFormatter.apply=async({assertCurrent})=>{
    await assertCurrent({phase:"before_write",requireRevision:true});
    for(let i=0;i<50;i++) await assertCurrent({phase:"between_batches"});
    assert.equal(waits.length,2);
    release();
    await harness.flushAsync();
    assert.throws(()=>assertCurrent({phase:"between_batches"}),/WPS_DOCUMENT_CHANGED_DURING_FORMAT/);
    assert.throws(()=>assertCurrent({phase:"before_rollback"}),/WPS_DOCUMENT_CHANGED_DURING_FORMAT/);
    throw Object.assign(Error("WPS_NATIVE_RECOVERY_REQUIRED"),{recoveryRequired:true});
  };
  harness.runtime.start();
  await harness.waitForBridgeReady();
  await assert.rejects(harness.runtime.runCommand("apply",{
    ...requestContext("apply","replaced-host"),source:"ribbon"
  }),/WPS_TRANSACTION_RECOVERY_REQUIRED/);
  assert.deepEqual(waits.map(item=>item.timeout_seconds),[0,25]);
  assert.equal(harness.apiCalls.find(call=>call.path.endsWith("/native/finish")).body.outcome,"recovery_required");
  assert.ok(harness.logs.some(e=>e.event==="format.native.binding_changed" && e.details.reason==="host_generation_changed"));
});

test("Host forces the status bar on when formatting fails", async () => {
  const harness = makeNativeOnlyHarness({
    routeOverride: async ({ path, application }) => {
      if (path !== "/v1/format/native/prepare") return null;
      application.DisplayStatusBar = false;
      return {
        ok: false,
        status: 500,
        payload: { ok: false, error_code: "WPS_TEST_FORMAT_FAILED" },
      };
    },
  });
  harness.application.DisplayStatusBar = false;
  harness.runtime.start();

  await assert.rejects(
    harness.runtime.runCommand(
      "apply",
      requestContext("apply", "request-status-bar-failure"),
    ),
    /WPS_TEST_FORMAT_FAILED/,
  );

  assert.equal(harness.application.DisplayStatusBar, true);
});

test("Host forces the status bar on after preview changes the host state", async () => {
  const harness = makeHostHarness({
    routeOverride: async ({ path, application }) => {
      if (path === "/v1/recognize") application.DisplayStatusBar = false;
      return null;
    },
  });
  harness.application.DisplayStatusBar = false;
  harness.runtime.start();

  await harness.runtime.runCommand(
    "preview",
    requestContext("preview", "request-preview-status-bar"),
  );

  assert.equal(harness.application.DisplayStatusBar, true);
});

for (const inlineAccepted of [false, true]) test(`Native DOCX captures unsaved content and applies without saving (inline=${inlineAccepted})`, async () => {
  const nativeCalls = [];
  let fingerprint;
  const xml = "<snapshot>unsaved edits</snapshot>";
  const harness = makeHostHarness({
    routeOverride: async ({ path, body }) => {
      if (!path.startsWith("/v1/format/native/")) return null;
      const action = path.split("/").pop();
      nativeCalls.push(action);
      const reply = (data) => ({ payload: { ok: true, data } });
      if (action === "snapshot-start") {
        assert.equal(body.first_chunk, xml);
        const { first_chunk, ...ref } = body;
        fingerprint = ref;
        return reply({ snapshot_id: "snapshot-test", ...(inlineAccepted ? { received_chunks: 1 } : {}) });
      }
      if (action === "snapshot-chunk") {
        assert.equal(body.index, 0);
        assert.equal(body.text, xml);
        return reply({ received_chunks: 1 });
      }
      if (action === "prepare") {
        assert.equal(body.host_snapshot.document_identity, fingerprint.document_identity);
        assert.equal(body.chunk_count, 1);
        return reply({ operation_id: "operation-test", paragraph_count: 2, planned_paragraph_count: 1,
          preserved_numbering_count: 1, preserved_inline_count: 2,
          plan: { ...fingerprint, preserve_section_layout: true } });
      }
      if (action === "finish") {
        assert.equal(body.outcome, "applied");
        assert.equal(body.save_called, false);
        return reply({ state: "applied" });
      }
      assert.fail(action);
    },
  });
  let reads = 0;
  let currentXml = xml;
  Object.defineProperty(harness.document, "WordOpenXML", {
    get() { return ++reads === 1 ? "<snapshot>before WPS fills font table</snapshot>" : currentXml; },
    set(value) { currentXml = value; },
  });
  harness.document.Saved = false;
  harness.document.Save = () => assert.fail("native formatting must not save");
  harness.context.DocxToolNativeFormatter = { supportsAsyncBatches: true, supportsStagedBatches: true, supportsParagraphYield: true, supportsDocumentBatch: true,
    async apply({ document, assertCurrent, saveToDisk }) {
      assert.equal(document, harness.document);
      assertCurrent({ requireRevision: true });
      document.WordOpenXML = "<snapshot>formatted</snapshot>";
      assert.equal(saveToDisk, false);
      return { applied: true, saved: false, paragraph_count: 1 };
    }
  };
  harness.runtime.start();
  await harness.waitForBridgeReady();
  await harness.runtime.runCommand("apply", requestContext("apply", "native-success"));
  assert.deepEqual(nativeCalls, inlineAccepted ? ["snapshot-start", "prepare", "finish"] : ["snapshot-start", "snapshot-chunk", "prepare", "finish"]);
  assert.equal(harness.document.Saved, false);
  assert.equal(harness.application.ActiveDocument, harness.document);
  assert.deepEqual(harness.bridgePaths, []);
  assert.equal(harness.apiCalls.some(({ path }) => path === "/v1/format/prepare"), false);
  assert.equal(harness.runtime.getStateSnapshot().active_request.request_status, "PASS");
  const state = harness.runtime.getStateSnapshot();
  assert.equal(state.format_result.plan, undefined);
  assert.equal(state.format_result.completion, "partial");
  assert.equal(state.format_result.applied_paragraph_count, 1);
  assert.equal(state.active_request.paragraph_count, 1);
  assert.match(state.message, /部分排版完成（1 个段落）.*保留 1 个.*自动编号段落.*保留原页面设置/);
  assert.match(state.message, /保留 2 个含换行或特殊标记的段落/);
  assert.ok(harness.events().includes("format.native.snapshot.capture_retry"));
});

test("Native margin trial never normalizes a different active document", async () => {
  const harness = makeHostHarness({ nativeInPlaceTest: true });
  harness.context.DocxToolWpsConfig.nativeSnapshotTrialIdentity = "a".repeat(64);
  let reads = 0;
  Object.defineProperty(harness.document, "WordOpenXML", { get() { return "<snapshot>" + ++reads + "</snapshot>"; } });
  harness.context.DocxToolNativeFormatter = { supportsAsyncBatches: true, supportsStagedBatches: true, supportsParagraphYield: true, supportsDocumentBatch: true,
    apply: () => assert.fail("wrong-document trial must not write"),
    normalizeTrialSnapshot: () => assert.fail("wrong-document trial must not normalize"),
  };
  harness.runtime.start();
  await harness.waitForBridgeReady();
  await assert.rejects(harness.runtime.runCommand("apply", requestContext("apply", "native-wrong-trial-doc")),
    /WPS_DOCUMENT_CHANGED_DURING_FORMAT/);
});

test("Native Ribbon recaptures a post-digest snapshot change before starting the first upload", async () => {
  const first = "<snapshot>first candidate</snapshot>";
  const stable = "<snapshot>stable</snapshot>";
  const calls = [];
  let captured;
  const harness = makeHostHarness({
    routeOverride: async ({ path, body }) => {
      if (!path.startsWith("/v1/format/native/")) return null;
      const action = path.split("/").at(-1);
      calls.push(action);
      if (action === "snapshot-start") {
        assert.equal(reads, 4, "one capture and one post-digest recheck per attempt");
        captured = body;
      }
      if (action === "snapshot-chunk") assert.equal(body.text, stable);
      if (action === "finish") {
        assert.equal(body.outcome, "applied");
        assert.equal(body.save_called, false);
      }
      const data = action === "snapshot-start" ? { snapshot_id: "snapshot-early-retry" } :
        action === "prepare" ? { operation_id: "operation-early-retry", plan: captured } :
        action === "finish" ? { state: "applied" } : {};
      return { payload: { ok: true, data } };
    }
  });
  let reads = 0;
  Object.defineProperty(harness.document, "WordOpenXML", {
    get() { return ++reads === 1 ? first : stable; },
  });
  harness.document.Save = () => assert.fail("early retry must not save");
  harness.context.DocxToolNativeFormatter = { supportsAsyncBatches: true, supportsStagedBatches: true, supportsParagraphYield: true, supportsDocumentBatch: true,
    apply({ assertCurrent }) {
      assertCurrent({ phase: "before_write", requireRevision: true });
      return { applied: true, saved: false };
    },
  };
  harness.runtime.start();
  await harness.waitForBridgeReady();
  await harness.runtime.runCommand("apply", {
    ...requestContext("apply", "native-capture-retry"), source: "ribbon",
  });
  assert.deepEqual(calls, ["snapshot-start", "snapshot-chunk", "prepare", "finish"]);
  assert.equal(harness.runtime.getStateSnapshot().active_request.request_status, "PASS");
  const retries = harness.logs.filter((entry) => entry.event === "format.native.snapshot.capture_retry");
  assert.equal(retries.length, 1);
  assert.equal(retries[0].details.stage, "snapshot_capture");
  assert.equal(retries[0].details.reason, "source_snapshot_changed");
  assert.equal(retries[0].details.write_attempted, false);
  assert.equal(JSON.stringify(retries[0]).includes("first candidate"), false);
});

test("Host checks equivalence with the pinned writer but uploads and binds the exact captured bytes", async () => {
  for (const equivalent of [true, false]) {
    const first = "<document>capture</document>", second = "<document>serialized</document>";
    const harness = makeNativeOnlyHarness();
    let reads = 0, compared = 0, checked = false;
    Object.defineProperty(harness.document, "WordOpenXML", {
      get() { return ++reads % 2 ? first : second; }
    });
    harness.context.DocxToolNativeFormatter.sameSnapshot = (a, b) => {
      assert.equal(a, first); assert.equal(b, second); compared++;
      // Real formatter tests cover the precise OOXML margin-equivalence predicate.
      return equivalent;
    };
    harness.context.DocxToolNativeFormatter.apply = ({ boundSnapshotXml, plan, assertCurrent }) => {
      assert.equal(boundSnapshotXml, first);
      assert.equal(plan.document_revision, sha256(first));
      assertCurrent({ phase: "preflight", requireRevision: true });
      assertCurrent({ phase: "before_write", requireRevision: true });
      checked = true;
      return { applied: true, saved: false };
    };
    harness.runtime.start();
    await harness.waitForBridgeReady();
    const result = harness.runtime.runCommand("apply", { ...requestContext("apply", "native-byte-ownership"), source: "ribbon" });
    if (equivalent) {
      await result;
      assert.equal(checked, true);
      assert.equal(compared, 2);
      assert.equal(harness.apiCalls.find(({path}) => path === "/v1/format/native/snapshot-chunk").body.text, first);
      assert.equal(harness.events().includes("format.native.snapshot.capture_retry"), false);
    } else {
      await assert.rejects(result, /WPS_DOCUMENT_CHANGED_DURING_FORMAT/);
      assert.equal(checked, false);
      assert.equal(compared, 2);
      assert.equal(harness.apiCalls.some(({path}) => path.startsWith("/v1/format/native/")), false);
    }
  }
});

test("Native DOCX does not upload a snapshot that keeps changing on consecutive reads", async () => {
  const harness = makeHostHarness({ nativeInPlaceTest: true });
  let reads = 0;
  Object.defineProperty(harness.document, "WordOpenXML", { get() { return "<snapshot>" + ++reads + "</snapshot>"; } });
  harness.context.DocxToolNativeFormatter = { supportsAsyncBatches: true, supportsStagedBatches: true, supportsParagraphYield: true, supportsDocumentBatch: true, apply: () => assert.fail("unstable snapshot must not write") };
  harness.runtime.start();
  await harness.waitForBridgeReady();
  await assert.rejects(harness.runtime.runCommand("apply", requestContext("apply", "native-unstable")),
    /WPS_DOCUMENT_CHANGED_DURING_FORMAT/);
  assert.equal(harness.apiCalls.some(({ path }) => path.startsWith("/v1/format/native/")), false);
  assert.equal(harness.events().filter((event) => event === "format.native.snapshot.capture_retry").length, 1);
});

test("Native Ribbon shows pre-write rejection and logs only a safe Flat OPC part", async () => {
  const settingsXml = (text) => '<pkg:package><pkg:part pkg:name="/word/settings.xml">' +
    '<pkg:xmlData><w:settings>' + text + '</w:settings></pkg:xmlData></pkg:part></pkg:package>';
  let fingerprint;
  const calls = [];
  const harness = makeHostHarness({
    nativeInPlaceTest: true,
    routeOverride: async ({ path, body }) => {
      if (!path.startsWith("/v1/format/native/")) return null;
      const action = path.split("/").at(-1);
      calls.push(action);
      if (action === "snapshot-start") fingerprint = body;
      if (action === "finish") {
        assert.equal(body.outcome, "rolled_back");
        assert.equal(body.save_called, false);
      }
      const data = action === "snapshot-start" ? { snapshot_id: "snapshot-test" } :
        action === "prepare" ? { operation_id: "operation-test", plan: fingerprint } :
        action === "finish" ? { state: body.outcome } : {};
      return { payload: { ok: true, data } };
    },
  });
  harness.document.WordOpenXML = settingsXml("before");
  harness.document.Save = () => assert.fail("must not save an edited document");
  harness.context.DocxToolNativeFormatter = { supportsAsyncBatches: true, supportsStagedBatches: true, supportsParagraphYield: true, supportsDocumentBatch: true,
    apply({ document, assertCurrent }) {
      assertCurrent({ phase: "preflight", requireRevision: true });
      document.WordOpenXML = settingsXml("SENSITIVE-TEXT");
      assertCurrent({ phase: "before_write", requireRevision: true });
      assert.fail("must not write after source change");
    },
  };
  harness.runtime.start();
  await harness.waitForBridgeReady();
  await assert.rejects(harness.runtime.runCommand("apply", {
    ...requestContext("apply", "native-ribbon-revision-rejected"), source: "ribbon",
  }), /WPS_DOCUMENT_CHANGED_DURING_FORMAT/);
  const record = harness.logs.find((entry) => entry.event === "format.native.binding_changed");
  assert.equal(record.details.checkpoint, "before_write");
  assert.equal(record.details.reason, "source_snapshot_changed");
  assert.equal(record.details.expected_part, "settings");
  assert.equal(record.details.observed_part, "settings");
  assert.equal(JSON.stringify(record).includes("SENSITIVE-TEXT"), false);
  assert.deepEqual(calls, ["snapshot-start", "snapshot-chunk", "prepare", "finish"]);
  assert.equal(harness.taskpaneCreateCalls.length, 0);
  assert.equal(harness.runtime.getStateSnapshot().active_request.request_status, "FAIL");
});

test("Native DOCX rejects unsupported Engine output without saving or falling back", async () => {
  const harness = makeHostHarness({
    nativeInPlaceTest: true,
    routeOverride: async ({ path }) => {
      const reply = (data) => ({ payload: { ok: true, data } });
      if (path.endsWith("/snapshot-start")) return reply({ snapshot_id: "snapshot-test" });
      if (path.endsWith("/snapshot-chunk")) return reply({ received_chunks: 1 });
      if (path === "/v1/format/native/prepare") {
        return { ok: false, status: 400, payload: { ok: false, error_code: "WPS_NATIVE_PLAN_SECTION_STRUCTURE_UNSUPPORTED" } };
      }
      return null;
    },
  });
  harness.document.WordOpenXML = "<snapshot>unsaved edits</snapshot>";
  harness.document.Saved = false;
  harness.document.Save = () => assert.fail("unsupported plan must not save");
  harness.context.DocxToolNativeFormatter = { supportsAsyncBatches: true, supportsStagedBatches: true, supportsParagraphYield: true, supportsDocumentBatch: true, apply: () => assert.fail("unsupported plan must not write") };
  harness.runtime.start();
  await harness.waitForBridgeReady();
  await assert.rejects(harness.runtime.runCommand("apply", {
    ...requestContext("apply", "native-rejected"), source: "ribbon",
  }),
    /WPS_NATIVE_PLAN_SECTION_STRUCTURE_UNSUPPORTED/);
  assert.equal(harness.application.ActiveDocument, harness.document);
  assert.equal(harness.document.Saved, false);
  assert.deepEqual(harness.bridgePaths, []);
  assert.equal(harness.apiCalls.some(({ path }) => path === "/v1/format/prepare"), false);
  assert.equal(harness.runtime.getStateSnapshot().active_request.request_status, "FAIL");
  assert.equal(harness.taskpaneCreateCalls.length, 0);
});

test("Native DOCX sends redacted property evidence to the local log endpoint", async () => {
  let fingerprint;
  const harness = makeHostHarness({
    nativeInPlaceTest: true,
    routeOverride: async ({ path, body }) => {
      if (!path.startsWith("/v1/format/native/")) return null;
      if (path.endsWith("/snapshot-start")) fingerprint = body;
      const data = path.endsWith("/snapshot-start") ? { snapshot_id: "snapshot-test" } :
        path.endsWith("/prepare") ? { operation_id: "operation-test", plan: fingerprint } :
        path.endsWith("/finish") ? { state: body.outcome } : {};
      return { payload: { ok: true, data } };
    },
  });
  harness.document.WordOpenXML = "<snapshot>private-unsaved-text</snapshot>";
  harness.document.Saved = false;
  harness.document.Save = () => assert.fail("preflight rejection must not save");
  harness.context.DocxToolNativeFormatter = { supportsAsyncBatches: true, supportsStagedBatches: true, supportsParagraphYield: true, supportsDocumentBatch: true, apply() {
    const error = new Error("WPS_NATIVE_PLAN_SECTION_GRID_UNSUPPORTED");
    error.phase = "preflight";
    error.nativeEvidence = {
      property_group: "section", property_name: "CharsLine", property_action: "check_existing_grid",
      expected_value: 28, actual_value: 27, word_open_xml: "private-unsaved-text",
    };
    throw error;
  } };
  harness.runtime.start();
  await harness.waitForBridgeReady();
  await assert.rejects(harness.runtime.runCommand("apply", requestContext("apply", "native-grid-log")),
    /WPS_NATIVE_PLAN_SECTION_GRID_UNSUPPORTED/);
  const entry = harness.logs.find(({ event }) => event === "format.native.failed");
  assert.equal(entry.details.host_phase, "preflight");
  assert.equal(entry.details.property_name, "CharsLine");
  assert.equal(entry.details.expected_value, 28);
  assert.equal(entry.details.actual_value, 27);
  assert.doesNotMatch(JSON.stringify(entry), /private-unsaved-text/);
});

test("Host sends only the authorization identity to the local Engine route", async () => {
  const harness = makeNativeOnlyHarness();
  harness.runtime.start();
  const context = requestContext("apply", "request-authorized-config");
  context.config_version = "config-1";

  await harness.runtime.runCommand("apply", context);

  const prepare = harness.apiCalls.find((item) => item.path === "/v1/format/native/prepare");
  assert.equal(prepare.headers["X-DocxTool-Request-Id"], context.request_id);
  assert.equal(Object.hasOwn(prepare.body, "format_config"), false);
});

test("native capture uses only optional positive COM ParaID, never a paragraph ordinal", async () => {
  const specs = Array.from({ length: 5 }, (_, i) => ({ text: "段", start: i * 2, end: i * 2 + 2 }));
  const h = makeNativeOnlyHarness({ rawText: "段", paragraphSpecs: specs });
  h.context.DocxToolNativeFormatter.captureNumbering = () => undefined;
  let reads = 0;
  for (let i = 0; i < specs.length; i++) {
    Object.defineProperty(h.document.Paragraphs.Item(i + 1), "ParaID", { get() {
      reads++;
      if (i === 3) throw new Error("not implemented");
      return [0x12abc, 0, "0000000F", undefined, 19][i];
    } });
  }
  h.runtime.start();
  await h.runtime.runCommand("apply", requestContext("apply", "witness-test"));
  const prepare = h.apiCalls.find((call) => call.path === "/v1/format/native/prepare");
  assert.equal(reads, 4);
  const ids = Array.from(prepare.body.host_snapshot.paragraphs, (row) => row.native_para_id);
  assert.deepEqual(ids, [0x12abc, undefined, undefined, undefined, undefined]);
});

for (const [mode, documentCount, count, expected] of [
  ["plain", 0, 0, false],
  ["table", 1, 1, true],
  ["no collection, no tables", 0, null, false],
  ["count unavailable, no tables", 0, undefined, false],
  ["no collection, document has tables", 1, null, "WPS_HOST_TABLE_MEMBERSHIP_UNSUPPORTED"],
  ["count unavailable, document has tables", 1, undefined, "WPS_HOST_TABLE_MEMBERSHIP_UNSUPPORTED"],
  ["count getter fails", 1, "throw", "WPS_HOST_TABLE_MEMBERSHIP_READ_FAILED"],
]) test(`native capture reads table membership once: ${mode}`, async () => {
  const h = makeNativeOnlyHarness();
  h.document.Tables = { Count: documentCount };
  let collectionReads = 0, countReads = 0;
  const tables = count === null ? undefined : {
    get Count() {
      countReads++;
      if (count === "throw") throw new Error("table Count unavailable");
      return count;
    },
  };
  Object.defineProperty(h.document.Paragraphs.Item(1).Range, "Tables", {
    get() { collectionReads++; return tables; },
  });
  h.runtime.start();
  const format = h.runtime.runCommand("apply", requestContext("apply", "table-membership"));
  if (typeof expected === "string") {
    await assert.rejects(format, new RegExp(expected));
    assert.equal(h.apiCalls.some(call => call.path.startsWith("/v1/format/native/")), false);
  } else {
    await format;
    const prepare = h.apiCalls.find(call => call.path === "/v1/format/native/prepare");
    assert.equal(prepare.body.host_snapshot.paragraphs[0].is_in_table, expected);
  }
  assert.equal(collectionReads, 1);
  assert.equal(countReads, count === null ? 0 : 1);
});


test("whole long capture uses proven physical rows only and falls back without weakening native capture", async () => {
  const specs=Array.from({length:100},(_,i)=>({text:"A",start:i*2,end:i*2+2}));
  const rows=specs.map((p,i)=>({native_para_id:i+1,host_paragraph_id:`main:${String(i).padStart(6,"0")}`,
    host_paragraph_index:i,story_id:"main",story_type:"main",story_paragraph_index:i,section_index:null,
    is_in_table:false,range_start:p.start,range_end:p.end,raw_text:p.text}));
  for (const accepted of [true,false]) {
    const h=makeNativeOnlyHarness({rawText:"A",paragraphSpecs:specs});
    let physicalCalls=0, nativeCalls=0;
    h.context.DocxToolNativeFormatter.capturePhysicalRows=(_doc,readXml)=>{physicalCalls++; assert.equal(readXml(),h.document.WordOpenXML);return accepted?rows:null};
    h.context.DocxToolNativeFormatter.captureNumbering=()=>{nativeCalls++;return undefined};
    h.runtime.start();
    await h.runtime.runCommand("apply", requestContext("apply",`physical-${accepted}`));
    const prepare=h.apiCalls.find(x=>x.path==="/v1/format/native/prepare");
    assert.equal(physicalCalls,1);
    assert.equal(nativeCalls,accepted?0:100);
    assert.equal(prepare.body.host_snapshot.paragraphs.length,100);
    assert.equal(h.logs.filter(x=>x.event==="format.native.snapshot.physical").length,accepted?1:0);
    assert.equal(prepare.body.host_snapshot.paragraphs[0].native_para_id,accepted?1:undefined);
  }
});

test("complex physical capture reuses one XML and natively captures only unproven rows", async () => {
  const specs=Array.from({length:100},(_,i)=>({text:"A",start:i*2,end:i*2+2}));
  const rows=specs.map((p,i)=>({native_para_id:i+1,host_paragraph_id:`main:${String(i).padStart(6,"0")}`,
    host_paragraph_index:i,story_id:"main",story_type:"main",story_paragraph_index:i,section_index:null,
    is_in_table:false,range_start:p.start,range_end:p.end,raw_text:p.text}));
  rows[25]=null;rows[50]=null;
  const h=makeNativeOnlyHarness({rawText:"A",paragraphSpecs:specs});
  let full=0,partial=0,nativeCalls=0,reads=0;
  Object.defineProperty(h.document,"WordOpenXML",{get(){reads++;return "<snapshot/>"}});
  h.context.DocxToolNativeFormatter.capturePhysicalRows=(_doc,read)=>{full++;read();return null};
  h.context.DocxToolNativeFormatter.capturePartialPhysicalRows=(_doc,read)=>{partial++;const n=reads;assert.equal(read(),"<snapshot/>");assert.equal(reads,n);return rows};
  h.context.DocxToolNativeFormatter.captureNumbering=()=>{nativeCalls++;return undefined};
  h.runtime.start();await h.runtime.runCommand("apply",requestContext("apply","physical-partial"));
  const prepare=h.apiCalls.find(x=>x.path==="/v1/format/native/prepare");
  assert.equal(full,1);assert.equal(partial,1);assert.equal(nativeCalls,2);
  assert.equal(prepare.body.host_snapshot.paragraphs.length,100);
  assert.equal(prepare.body.host_snapshot.paragraphs[24].native_para_id,25);
  assert.equal(prepare.body.host_snapshot.paragraphs[99].native_para_id,undefined);
  assert.equal(prepare.body.host_snapshot.paragraphs[25].native_para_id,undefined);
  assert.equal(h.logs.filter(x=>x.event==="format.native.snapshot.physical").length,1);
});

test("partial Ribbon proof keeps a fresh XML comparison even when edit events register", async () => {
  const specs=Array.from({length:100},(_,i)=>({text:"A",start:i*2,end:i*2+2}));
  const rows=specs.map((p,i)=>({native_para_id:i+1,host_paragraph_id:`main:${String(i).padStart(6,"0")}`,
    host_paragraph_index:i,story_id:"main",story_type:"main",story_paragraph_index:i,section_index:null,
    is_in_table:false,range_start:p.start,range_end:p.end,raw_text:p.text}));rows[20]=null;
  const h=makeNativeOnlyHarness({rawText:"A",paragraphSpecs:specs});
  const first="<snapshot>first</snapshot>", second="<snapshot>second</snapshot>";
  let reads=0,captures=0;const listeners=new Map();
  h.application.ApiEvent={AddApiEventListener(name,fn){listeners.set(name,fn);return true},RemoveApiEventListener(name){listeners.delete(name);return true}};
  h.context.DocxToolNativeFormatter.supportsEditGuard=true;
  h.context.DocxToolNativeFormatter.captureNumbering=()=>undefined;
  h.context.DocxToolNativeFormatter.capturePhysicalRows=()=>null;
  h.context.DocxToolNativeFormatter.capturePartialPhysicalRows=(_doc,read)=>{assert.ok(listeners.has("ContentChange"));assert.ok(listeners.has("SelectionAfterStyleChange"));captures++;read();return rows};
  Object.defineProperty(h.document,"WordOpenXML",{get(){return ++reads===1?first:second}});
  h.runtime.start();await h.waitForBridgeReady();const id="partial-guard-drift";
  h.deliverBridgeCommand({command:"apply",source:"ribbon",request_id:id,pane_instance_id:"",
    document_path_hash:sha256("c:\\fixtures\\sample.docx"),authorization:{request_id:id,config_version:"active-test"}});
  await h.waitForBridgeReady();
  assert.equal(captures,2);
  assert.equal(h.apiCalls.find(x=>x.path==="/v1/format/native/snapshot-chunk").body.text,second);
  assert.equal(listeners.size,0);
});

test("physical capture cannot upload an XML revision changed during its native proof", async () => {
  const specs=Array.from({length:100},(_,i)=>({text:"A",start:i*2,end:i*2+2}));
  const rows=specs.map((p,i)=>({native_para_id:i+1,host_paragraph_id:`main:${String(i).padStart(6,"0")}`,
    host_paragraph_index:i,story_id:"main",story_type:"main",story_paragraph_index:i,section_index:null,
    is_in_table:false,range_start:p.start,range_end:p.end,raw_text:p.text}));
  const first="<snapshot>first</snapshot>", second="<snapshot>second</snapshot>";
  const h=makeNativeOnlyHarness({rawText:"A",paragraphSpecs:specs});
  let reads=0, captures=0;
  Object.defineProperty(h.document,"WordOpenXML",{get(){return ++reads===1?first:second}});
  h.context.DocxToolNativeFormatter.capturePhysicalRows=(_doc,readXml)=>{captures++;readXml();return rows};
  h.runtime.start();
  await h.runtime.runCommand("apply",requestContext("apply","physical-drift"));
  assert.equal(captures,2);
  assert.equal(h.apiCalls.filter(x=>x.path==="/v1/format/native/snapshot-start").length,1);
  assert.equal(h.apiCalls.find(x=>x.path==="/v1/format/native/snapshot-chunk").body.text,second);
  assert.equal(h.logs.filter(x=>x.event==="format.native.snapshot.capture_retry").length,1);
});

test("Host fixes requested pre-format pages before preparing the document", async () => {
  const paragraphSpecs = [
    { text: "第一页", start: 0, end: 4 },
    { text: "跨页段落", start: 4, end: 13 },
    { text: "第三页", start: 13, end: 17 },
  ];
  const harness = makeNativeOnlyHarness({
    rawText: "第一页",
    paragraphSpecs,
    pageStarts: [0, 8, 13],
  });
  harness.runtime.start();
  const context = requestContext("apply", "request-page-scope");
  context.config_version = "config-1";
  context.format_scope = { mode: "pre_format_pages", page_spec: "2-3" };

  await harness.runtime.runCommand("apply", context);

  const prepare = harness.apiCalls.find((item) => item.path === "/v1/format/native/prepare");
  assert.deepEqual(
    Array.from(prepare.body.selected_host_paragraph_indexes),
    [1, 2],
  );
  assert.equal(prepare.body.host_snapshot.paragraphs.length, 3);
  assert.equal(
    harness.logs.filter((item) => item.event === "format.scope.resolved").length,
    1,
  );
});

test("page scope reads document end only when it bounds a requested page", async () => {
  for (const [page, selected, requiredEndReads] of [[2, [1], 0], [3, [2], 3]]) {
    const specs = Array.from({ length: 3 }, (_, i) => ({ text: "A", start: 2 * i, end: 2 * i + 2 }));
    const h = makeNativeOnlyHarness({ rawText: "A", paragraphSpecs: specs, pageStarts: [0, 2, 4] });
    let beforeGoTo = false, items = 0, ends = 0;
    const rows = h.document.Paragraphs, item = rows.Item.bind(rows);
    for (let i = 0; i < specs.length; i++) {
      const range = item(i + 1).Range, value = range.End;
      Object.defineProperty(range, "End", { get() { if (beforeGoTo) ends++; return value; } });
    }
    rows.Item = (index) => { if (beforeGoTo) items++; return item(index); };
    const compute = h.document.ComputeStatistics, goTo = h.document.GoTo;
    h.document.ComputeStatistics = (...args) => { beforeGoTo = true; return compute(...args); };
    h.document.GoTo = (...args) => { beforeGoTo = false; return goTo(...args); };
    h.runtime.start();
    const ctx = requestContext("apply", "page-scope-count-" + page);
    ctx.format_scope = { mode: "pre_format_pages", page_spec: String(page) };
    await h.runtime.runCommand("apply", ctx);
    const prepare = h.apiCalls.find(x => x.path === "/v1/format/native/prepare");
    assert.deepEqual(Array.from(prepare.body.selected_host_paragraph_indexes), selected);
    assert.equal(prepare.body.host_snapshot.paragraphs.length, specs.length);
    assert.deepEqual([items, ends], [requiredEndReads, requiredEndReads]);
  }
});

test("page scope rejects empty page intervals before sending a formatting plan", async () => {
  for (const [starts, page] of [[[0, 0, 4], "1"], [[0, 2, 6], "3"]]) {
    const specs = Array.from({ length: 3 }, (_, i) => ({ text: "A", start: 2 * i, end: 2 * i + 2 }));
    const h = makeNativeOnlyHarness({ rawText: "A", paragraphSpecs: specs, pageStarts: starts });
    const ctx = requestContext("apply", "empty-page-scope-" + page);
    ctx.format_scope = { mode: "pre_format_pages", page_spec: page };
    h.runtime.start();
    await assert.rejects(h.runtime.runCommand("apply", ctx), /WPS_FORMAT_PAGE_API_UNAVAILABLE/);
    assert.equal(h.apiCalls.some(x => x.path === "/v1/format/native/prepare"), false);
  }
});

test("Host rejects a pre-format page beyond the original page count", async () => {
  const harness = makeNativeOnlyHarness({
    paragraphSpecs: [{ text: "第一页", start: 0, end: 4 }],
    pageStarts: [0],
  });
  harness.runtime.start();
  const context = requestContext("apply", "request-page-out-of-range");
  context.config_version = "config-1";
  context.format_scope = { mode: "pre_format_pages", page_spec: "2" };

  await assert.rejects(
    harness.runtime.runCommand("apply", context),
    /WPS_FORMAT_PAGE_OUT_OF_RANGE/,
  );
  assert.equal(
    harness.apiCalls.some((item) => item.path === "/v1/format/native/prepare"),
    false,
  );
});

test("Host operation logs do not expose the active document name", async () => {
  const harness = makeHostHarness();
  harness.runtime.start();

  await harness.runtime.runCommand(
    "health",
    requestContext("health", "request-document-name"),
  );

  const started = harness.logs.find((item) => item.event === "host.command.start");
  assert.equal(Object.hasOwn(started.details, "document_name"), false);
});

test("Host silently upgrades a legacy DOC before recognition preview", async () => {
  const harness = makeHostHarness();
  harness.document.FullName = "C:\\fixtures\\legacy.doc";
  harness.document.Name = "legacy.doc";
  harness.runtime.start();
  await harness.waitForBridgeReady();
  assert.equal(harness.runtime.getActionEnabled("apply"), true);
  assert.equal(harness.runtime.getActionEnabled("preview"), true);

  await harness.runtime.runCommand(
    "preview",
    requestContext("preview", "request-legacy-doc"),
  );

  assert.deepEqual(harness.saveAsFormats, [12]);
  assert.equal(harness.application.ActiveDocument.FullName, "C:\\fixtures\\legacy.docx");
  assert.deepEqual(
    harness.apiCalls
      .filter((item) => item.path.startsWith("/v1/format/"))
      .map((item) => item.path),
    [
      "/v1/format/upgrade/reserve",
      "/v1/format/upgrade/prepare-converted",
      "/v1/format/commit",
      "/v1/format/finalize",
    ],
  );
  const state = harness.runtime.getStateSnapshot();
  assert.equal(state.status, "PASS");
  assert.equal(state.error_code, "");
  assert.match(state.message, /已升级为 legacy\.docx/);
  assert.equal(state.preview_comment_count, 1);
});

test("Host does not upgrade legacy documents for health or clear preview", async () => {
  const harness = makeHostHarness();
  harness.document.FullName = "C:\\fixtures\\legacy.wps";
  harness.document.Name = "legacy.wps";
  harness.runtime.start();

  await harness.runtime.runCommand(
    "health",
    requestContext("health", "request-legacy-health"),
  );
  await harness.runtime.runCommand(
    "clear_preview",
    requestContext("clear_preview", "request-legacy-clear"),
  );

  assert.deepEqual(harness.saveAsFormats, []);
  assert.equal(harness.application.ActiveDocument.FullName, "C:\\fixtures\\legacy.wps");
  assert.equal(
    harness.apiCalls.filter((item) => item.path.startsWith("/v1/format/")).length,
    0,
  );
  const state = harness.runtime.getStateSnapshot();
  assert.equal(state.status, "PASS");
  assert.match(state.message, /没有可清除的预览/);
});

test("Host does not repeat legacy conversion after the first preview upgrade", async () => {
  const harness = makeHostHarness();
  harness.document.FullName = "C:\\fixtures\\legacy.wps";
  harness.document.Name = "legacy.wps";
  harness.runtime.start();

  await harness.runtime.runCommand(
    "preview",
    requestContext("preview", "request-upgrade-first"),
  );
  await harness.runtime.runCommand(
    "clear_preview",
    requestContext("clear_preview", "request-upgrade-clear"),
  );
  await harness.runtime.runCommand(
    "preview",
    requestContext("preview", "request-upgrade-second"),
  );

  assert.deepEqual(harness.saveAsFormats, [12]);
  assert.equal(
    harness.apiCalls.filter(
      (item) => item.path === "/v1/format/upgrade/reserve",
    ).length,
    1,
  );
  assert.equal(
    harness.apiCalls.filter((item) => item.path === "/v1/recognize").length,
    2,
  );
  assert.equal(harness.application.ActiveDocument.FullName, "C:\\fixtures\\legacy.docx");
});

test("Public apply uses the live legacy DOC without saving or replacing it", async () => {
  const harness = makeNativeOnlyHarness();
  harness.document.FullName = "C:\\fixtures\\legacy.doc";
  harness.document.Name = "legacy.doc";
  harness.document.Save = () => assert.fail("legacy document must not save");
  harness.runtime.start();
  await harness.runtime.runCommand("apply", requestContext("apply", "legacy-native-only"));
  assert.deepEqual(harness.saveAsFormats, []);
  assert.ok(harness.apiCalls.some(({ path, body }) => path.endsWith("snapshot-start") && body.source_path.endsWith(".doc")));
  assert.equal(harness.apiCalls.some(({ path }) => path.startsWith("/v1/format/upgrade/")), false);
});

test("Host blocks a legacy upgrade target collision before SaveAs2", async () => {
  for (const command of ["preview"]) {
    const harness = makeHostHarness({
      routeOverride: async ({ path }) => {
        if (path !== "/v1/format/upgrade/reserve") return null;
        return {
          ok: false,
          status: 409,
          payload: { ok: false, error_code: "WPS_LEGACY_UPGRADE_TARGET_EXISTS" },
        };
      },
    });
    harness.document.FullName = "C:\\fixtures\\legacy.doc";
    harness.document.Name = "legacy.doc";
    harness.runtime.start();

    await assert.rejects(
      harness.runtime.runCommand(
        command,
        requestContext(command, `request-legacy-collision-${command}`),
      ),
      /WPS_LEGACY_UPGRADE_TARGET_EXISTS/,
    );

    assert.deepEqual(harness.saveAsFormats, []);
    assert.equal(harness.application.ActiveDocument.FullName, "C:\\fixtures\\legacy.doc");
    assert.deepEqual(
      harness.apiCalls
        .filter((item) => item.path.startsWith("/v1/format/"))
        .map((item) => item.path),
      ["/v1/format/upgrade/reserve"],
    );
  }
});

test("Host restores the legacy source when preview upgrade reopen fails", async () => {
  let openCount = 0;
  const harness = makeHostHarness({
    routeOverride: async ({ path, application }) => {
      if (path !== "/v1/format/commit") return null;
      const openDocument = application.Documents.Open.bind(application.Documents);
      application.Documents.Open = (documentPath) => {
        openCount += 1;
        if (openCount === 1) throw new Error("OPEN_FAILED");
        return openDocument(documentPath);
      };
      return null;
    },
  });
  harness.document.FullName = "C:\\fixtures\\legacy.doc";
  harness.document.Name = "legacy.doc";
  harness.runtime.start();

  await assert.rejects(
    harness.runtime.runCommand(
      "preview",
      requestContext("preview", "request-preview-upgrade-reopen-fail"),
    ),
    /WPS_DOCUMENT_OPEN_FAILED/,
  );

  assert.equal(openCount, 2);
  assert.equal(harness.application.ActiveDocument.FullName, "C:\\fixtures\\legacy.doc");
  assert.ok(harness.events().includes("document.upgrade.reopen.failed"));
  assert.ok(harness.events().includes("document.upgrade.rollback.completed"));
  assert.deepEqual(
    harness.apiCalls
      .filter((item) => item.path.startsWith("/v1/format/"))
      .map((item) => item.path),
    [
      "/v1/format/upgrade/reserve",
      "/v1/format/upgrade/prepare-converted",
      "/v1/format/commit",
      "/v1/format/rollback",
    ],
  );
});

test("Host rolls back when the WPS legacy SaveAs2 call fails", async () => {
  const harness = makeHostHarness({
    routeOverride: async ({ path, document }) => {
      if (path !== "/v1/format/upgrade/reserve") return null;
      document.SaveAs2 = () => {
        throw new Error("SAVE_AS_FAILED");
      };
      return null;
    },
  });
  harness.document.FullName = "C:\\fixtures\\legacy.wps";
  harness.document.Name = "legacy.wps";
  harness.runtime.start();

  await assert.rejects(
    harness.runtime.runCommand(
      "preview",
      requestContext("preview", "request-legacy-save-as-fail"),
    ),
    /WPS_LEGACY_CONVERSION_FAILED/,
  );

  assert.equal(harness.application.ActiveDocument.FullName, "C:\\fixtures\\legacy.wps");
  assert.ok(harness.events().includes("document.upgrade.save_as.failed"));
  assert.deepEqual(
    harness.apiCalls
      .filter((item) => item.path.startsWith("/v1/format/"))
      .map((item) => item.path),
    ["/v1/format/upgrade/reserve", "/v1/format/rollback"],
  );
});

test("Host rolls back a legacy conversion whose visible content changed", async () => {
  const harness = makeHostHarness({ convertedRawText: "changed" });
  harness.document.FullName = "C:\\fixtures\\legacy.doc";
  harness.document.Name = "legacy.doc";
  harness.runtime.start();

  await assert.rejects(
    harness.runtime.runCommand(
      "preview",
      requestContext("preview", "request-legacy-mismatch"),
    ),
    /WPS_LEGACY_CONVERSION_CONTENT_MISMATCH/,
  );

  assert.ok(harness.events().includes("document.upgrade.verify.failed"));
  assert.equal(harness.application.ActiveDocument.FullName, "C:\\fixtures\\legacy.doc");
  assert.deepEqual(
    harness.apiCalls
      .filter((item) => item.path.startsWith("/v1/format/"))
      .map((item) => item.path),
    ["/v1/format/upgrade/reserve", "/v1/format/rollback"],
  );
});

test("Host start registers one long request without storage polling", async () => {
  const harness = makeHostHarness();

  assert.equal(harness.runtime.start(), "started");
  await harness.waitForBridgeReady();

  assert.equal(harness.runtime.getStateSnapshot().host_ready, true);
  assert.equal(harness.intervals.length, 0);
  assert.equal(harness.bridgeWaiterCount, 1);
  assert.deepEqual(
    harness.apiCalls
      .filter((item) => item.path.startsWith("/v1/bridge/"))
      .map((item) => item.path),
    ["/v1/bridge/host/register", "/v1/bridge/state", "/v1/bridge/host/wait"],
  );
});

for (const [paper, reader, label] of [
  [false, false, ""], [true, false, "论文排版"], [false, true, "阅读器"], [true, true, "论文与阅读"]
]) {
  test("Ribbon opens only configured optional tools: " + (label || "default hidden"), async () => {
    const h = makeHostHarness();
    const modeVisibility = { format: true, paper, reader };
    h.context.DocxToolWpsConfig.modeVisibility = modeVisibility;
    vm.runInNewContext(MAIN_SOURCE.split("(function () {")[0], h.context);
    vm.runInNewContext(RIBBON_SOURCE, h.context);
    const control = { Id: "optional_tools" };
    assert.equal(h.context.GetOptionalToolsVisible(), Boolean(label));
    assert.equal(h.context.GetActionEnabled(control), Boolean(label));
    assert.equal(h.context.GetImage(control), "images/taskpane.svg");
    h.context.OnAction(control);
    if (!label) {
      assert.equal(h.taskpaneCreateCalls.length, 0);
      assert.ok(h.events().includes("ribbon.optional_tools.blocked"));
      return;
    }
    assert.equal(h.context.GetOptionalToolsLabel(), label);
    await h.waitForBridgeReady();
    h.context.OnAction(control);
    assert.equal(h.taskpaneCreateCalls.length, 1);
    const pane = makeTaskpaneHarness({ host_ready: true, status: "READY" }, {
      modeVisibility, taskpaneUrl: h.taskpaneCreateCalls[0][0], hideOfficialApply: true
    });
    await pane.flushAsync();
    assert.equal(pane.elements.get("format_mode_tab").hidden, true);
    assert.equal(pane.elements.get("format_mode").hidden, true);
    assert.equal(pane.elements.get("paper_mode_tab").hidden, !paper);
    assert.equal(pane.elements.get("reader_mode_tab").hidden, !reader);
    assert.equal(pane.elements.get("mode-tabs").hidden, !(paper && reader));
    if (paper) assert.equal(pane.elements.get("paper_template").value, "xizheng");
    if (reader && paper) pane.click("reader_mode_tab");
    await pane.flushAsync();
    assert.deepEqual(pane.readerCalls, reader ? ["initialize", "activate"] : []);
    assert.equal(pane.commandRequests.length, 0);
  });
}

test("Panel action starts one Host bridge when OnAddinLoad was not observed", async () => {
  const harness = makeHostHarness();

  harness.runtime.handleRibbonAction("panel");
  await harness.waitForBridgeReady();

  assert.equal(harness.intervals.length, 0);
  assert.equal(harness.bridgeWaiterCount, 1);
  assert.equal(harness.taskpaneCreateCalls.length, 1);
  assert.equal(harness.taskpaneCreateCalls[0].length, 1);
  assert.match(harness.taskpaneCreateCalls[0][0], /taskpane\.html\?v=79$/);
  assert.equal(harness.values.get(TASKPANE_VERSION_KEY), "79");
  assert.ok(harness.events().includes("host.start.lazy.enter"));
  assert.ok(harness.events().includes("host.start.lazy.scheduled"));

  harness.runtime.handleRibbonAction("panel");
  assert.equal(
    harness.apiCalls.filter((item) => item.path === "/v1/bridge/host/register").length,
    1,
  );
});

test("Panel records TaskPane creation and reuse host properties", () => {
  const harness = makeHostHarness();
  harness.runtime.start();

  harness.runtime.handleRibbonAction("panel");

  const created = harness.logs.find((entry) => entry.event === "taskpane.create.completed");
  const shown = harness.logs.find((entry) => entry.event === "taskpane.show.completed");
  const width = harness.logs.find((entry) => entry.event === "taskpane.width.completed");
  const widthStarted = harness.logs.find((entry) => entry.event === "taskpane.width.write.start");
  const rebuilt = harness.logs.find((entry) => entry.event === "taskpane.rebuild.completed");
  assert.equal(created.details.pane_id, "1");
  assert.equal(created.details.pane_visible, false);
  assert.equal(created.details.pane_dock_position, 2);
  assert.equal(shown.details.pane_visible, true);
  assert.equal(shown.details.pane_width, 325);
  assert.equal(shown.details.pane_visible_before, false);
  assert.equal(shown.details.pane_visible_after, true);
  assert.equal(shown.details.pane_visible_effective, true);
  assert.equal(widthStarted.details.pane_width_before, 325);
  assert.equal(widthStarted.details.pane_width_requested, 422);
  assert.equal(width.details.pane_width, 422);
  assert.equal(width.details.pane_width_after, 422);
  assert.equal(width.details.pane_width_effective, true);
  assert.equal(rebuilt.details.pane_branch, "created");
  assert.equal(rebuilt.details.pane_expected_dock_position, 2);
  const snapshots = harness.logs.filter((entry) => entry.event === "taskpane.host_state.snapshot");
  assert.deepEqual(
    snapshots.slice(0, 4).map((entry) => entry.details.checkpoint),
    ["after_open_0ms", "after_open_100ms", "after_open_500ms", "after_open_1000ms"],
  );
  assert.ok(snapshots.slice(0, 4).every((entry) => entry.details.pane_found === true));
  assert.ok(snapshots.slice(0, 4).every((entry) => entry.details.active_document_present === true));

  harness.runtime.handleRibbonAction("panel");

  const reused = harness.logs.filter((entry) => entry.event === "taskpane.reuse.completed").at(-1);
  assert.equal(reused.details.pane_branch, "memory_reused");
  assert.equal(reused.details.pane_visible, true);
  assert.equal(reused.details.pane_width, 422);
  assert.equal(reused.details.pane_dock_position, 2);
});

test("Panel applies the native width after show and returns focus to the document", () => {
  const harness = makeHostHarness();
  harness.runtime.start();

  harness.runtime.handleRibbonAction("panel");

  assert.deepEqual(
    harness.taskpaneOperations.slice(0, 3),
    ["dock:2", "visible:true", "width:422"],
  );
  assert.deepEqual(harness.activationCalls, ["document", "window"]);
  const events = harness.events();
  assert.ok(events.indexOf("taskpane.dock_position.completed") < events.indexOf("taskpane.show.completed"));
  assert.ok(events.indexOf("taskpane.show.completed") < events.indexOf("taskpane.width.completed"));
  assert.ok(events.indexOf("taskpane.show.completed") < events.indexOf("taskpane.document_focus.completed"));
});

test("Panel retains a visible pane and recovers native width after panel_ready", async () => {
  const harness = makeHostHarness({ widthSetFailures: 1 });
  harness.runtime.start();
  await harness.waitForBridgeReady();
  harness.runtime.handleRibbonAction("panel");
  assert.equal(harness.taskpaneCreateCalls.length, 1);
  assert.ok(harness.events().includes("taskpane.width.retry.pending"));
  assert.equal(harness.logs.find((entry) => entry.event === "taskpane.width.retry.pending").level, "INFO");
  assert.ok(harness.events().includes("taskpane.rebuild.completed"));
  assert.ok(!harness.events().includes("taskpane.rebuild.failed"));
  const rebuilt = harness.logs.find((entry) => entry.event === "taskpane.rebuild.completed");
  assert.equal(rebuilt.details.pane_width_effective, false);
  await harness.runtime.runCommand("panel_ready", requestContext("panel_ready", "request-width-retry"));
  assert.equal(harness.taskpaneCreateCalls.length, 1);
  assert.deepEqual(harness.taskpaneOperations.filter((op) => op.startsWith("width:")), ["width:throw", "width:422"]);
  assert.ok(harness.events().includes("taskpane.width.completed"));
  assert.ok(!harness.events().includes("taskpane.width.failed"));
});

test("Panel reports persistent native width failure without orphaning pane", async () => {
  const harness = makeHostHarness({ widthSetFailures: 2 });
  harness.runtime.start();
  await harness.waitForBridgeReady();
  harness.runtime.handleRibbonAction("panel");
  await harness.runtime.runCommand("panel_ready", requestContext("panel_ready", "request-width-fail"));
  const failure = harness.logs.find((entry) => entry.event === "taskpane.width.failed");
  assert.ok(failure);
  assert.equal(failure.details.stage, "width_write");
  assert.equal(failure.details.reason, "WPS_TEST_WIDTH_SETTER_FAILED");
  assert.equal(failure.details.pane_width_effective, false);
  assert.ok(!harness.events().includes("taskpane.rebuild.failed"));
  assert.ok(harness.events().includes("panel_ready.completed"));
  harness.runtime.handleRibbonAction("panel");
  assert.equal(harness.taskpaneCreateCalls.length, 1);
  assert.ok(harness.events().includes("taskpane.width.completed"));
});

test("Panel reuses the in-process TaskPane even when persistent pane storage was cleared", async () => {
  const harness = makeHostHarness();
  harness.runtime.start();
  harness.runtime.handleRibbonAction("panel");
  harness.values.set(TASKPANE_KEY, "");
  harness.values.set(TASKPANE_VERSION_KEY, "");

  await harness.runtime.runCommand(
    "health",
    { ...requestContext("health", "request-memory-pane-reuse"), source: "ribbon" },
  );

  assert.equal(harness.taskpaneCreateCalls.length, 1);
  assert.ok(harness.events().includes("taskpane.memory_reuse.completed"));
});

test("panel_ready acknowledges an already visible pane without document lifecycle or delay", async () => {
  const harness = makeHostHarness();
  harness.runtime.start();
  await harness.waitForBridgeReady();
  harness.runtime.handleRibbonAction("panel");
  const operationStart = harness.taskpaneOperations.length;
  const activationStart = harness.activationCalls.length;
  const lifecycleStart = harness.documentLifecycleCalls.length;
  const sourcePath = harness.document.FullName;
  const originalSaved = harness.document.Saved;
  const originalSelection = harness.application.Selection;
  // A document-changing or fallback timer is not required when Width is ready.
  harness.context.setTimeout = () => { throw new Error("UNEXPECTED_PANEL_READY_DELAY"); };
  await harness.runtime.runCommand("panel_ready", requestContext("panel_ready", "request-panel-ready"));
  assert.deepEqual(harness.taskpaneOperations.slice(operationStart), []);
  assert.deepEqual(harness.activationCalls.slice(activationStart), []);
  assert.deepEqual(harness.documentLifecycleCalls.slice(lifecycleStart), []);
  assert.equal(harness.application.ActiveDocument, harness.document);
  assert.equal(harness.application.Selection, originalSelection);
  assert.equal(harness.document.FullName, sourcePath);
  assert.equal(harness.document.Saved, originalSaved);
  const events = harness.events();
  assert.ok(events.includes("panel_ready.layout_settle.skipped"));
  assert.equal(events.includes("panel_ready.layout_settle.start"), false);
  assert.equal(events.some((e) => e.startsWith("panel_ready.temporary_document.")), false);
  assert.ok(events.includes("panel_ready.host_snapshot.before"));
  assert.ok(events.includes("panel_ready.host_snapshot.after"));
  assert.equal(harness.runtime.getStateSnapshot().active_request.request_status, "PASS");
});

test("panel_ready succeeds with no active document and unusable document APIs", async () => {
  const harness = makeHostHarness();
  harness.runtime.start();
  await harness.waitForBridgeReady();
  harness.runtime.handleRibbonAction("panel");
  const activationBefore = harness.activationCalls.length;
  const lifecycleBefore = harness.documentLifecycleCalls.length;
  harness.application.ActiveDocument = null;
  harness.application.Documents.Add = () => { throw new Error("FORBIDDEN_TEMPORARY_DOCUMENT"); };
  harness.document.Activate = () => { throw new Error("FORBIDDEN_SOURCE_ACTIVATE"); };
  harness.document.Close = () => { throw new Error("FORBIDDEN_DOCUMENT_CLOSE"); };
  await harness.runtime.runCommand("panel_ready", requestContext("panel_ready", "no-document"));
  assert.equal(harness.runtime.getStateSnapshot().active_request.request_status, "PASS");
  assert.equal(harness.application.ActiveDocument, null);
  assert.deepEqual(harness.documentLifecycleCalls.slice(lifecycleBefore), []);
  assert.deepEqual(harness.activationCalls.slice(activationBefore), []);
  assert.ok(harness.events().includes("panel_ready.completed"));
});

test("panel_ready pending width retry never creates or activates a document", async () => {
  const harness = makeHostHarness({ widthSetFailures: 1 });
  harness.runtime.start();
  await harness.waitForBridgeReady();
  harness.runtime.handleRibbonAction("panel");
  const before = harness.activationCalls.length;
  const lifecycleBefore = harness.documentLifecycleCalls.length;
  harness.application.Documents.Add = () => { throw new Error("FORBIDDEN_TEMPORARY_DOCUMENT"); };
  await harness.runtime.runCommand("panel_ready", requestContext("panel_ready", "width-no-document"));
  assert.deepEqual(harness.taskpaneOperations.filter((op) => op.startsWith("width:")), ["width:throw", "width:422"]);
  assert.deepEqual(harness.activationCalls.slice(before), []);
  assert.deepEqual(harness.documentLifecycleCalls.slice(lifecycleBefore), []);
  assert.ok(harness.events().includes("panel_ready.layout_settle.start"));
  assert.ok(harness.events().includes("panel_ready.layout_settle.completed"));
  assert.equal(harness.runtime.getStateSnapshot().active_request.request_status, "PASS");
});

test("panel_ready skips a pending width retry if pane becomes stale during settle", async () => {
  const harness = makeHostHarness({ widthSetFailures: 1 });
  harness.runtime.start();
  await harness.waitForBridgeReady();
  harness.runtime.handleRibbonAction("panel");
  const pane = harness.application.GetTaskPane(1);
  const lifecycleBefore = harness.documentLifecycleCalls.length;
  harness.context.setTimeout = (callback) => { pane.Visible = false; callback(); return 1; };
  await assert.rejects(harness.runtime.runCommand("panel_ready", requestContext("panel_ready", "pane-became-stale")), /WPS_PANEL_READY_PANE_NOT_VISIBLE/);
  assert.deepEqual(harness.taskpaneOperations.filter((op) => op.startsWith("width:")), ["width:throw"]);
  assert.deepEqual(harness.documentLifecycleCalls.slice(lifecycleBefore), []);
  assert.equal(harness.runtime.getStateSnapshot().active_request.request_status, "FAIL");
});

test("Panel reuse does not rebuild when returning document focus fails", () => {
  const harness = makeHostHarness();
  harness.runtime.start();
  harness.runtime.handleRibbonAction("panel");
  harness.document.Activate = () => { throw new Error("DOCUMENT_ACTIVATE_FAILED"); };

  assert.doesNotThrow(() => harness.runtime.handleRibbonAction("panel"));

  assert.equal(
    harness.events().filter((event) => event === "taskpane.rebuild.start").length,
    1,
  );
  assert.ok(harness.events().includes("taskpane.document_activate.failed"));
  assert.ok(harness.events().includes("taskpane.document_focus.non_blocking"));
  assert.equal(harness.application.GetTaskPane(1).Visible, true);
});

test("Panel replaces a stale TaskPane page before showing it", () => {
  const harness = makeHostHarness();
  harness.runtime.start();
  const stalePane = harness.application.CreateTaskPane("http://127.0.0.1:3889/taskpane.html");
  stalePane.Visible = true;
  harness.values.set(TASKPANE_KEY, String(stalePane.ID));

  harness.runtime.handleRibbonAction("panel");

  assert.equal(stalePane.Visible, false);
  assert.equal(harness.taskpaneCreateCalls.length, 2);
  assert.match(harness.taskpaneCreateCalls[1][0], /taskpane\.html\?v=79$/);
  assert.equal(harness.values.get(TASKPANE_VERSION_KEY), "79");
  assert.ok(harness.events().includes("taskpane.page_version.mismatch"));
});

test("Bootstrap completion restores one Host long request", async () => {
  const harness = makeHostHarness();

  const firstBootstrapLogs = completeBootstrap(harness, "bootstrap-first");
  await harness.waitForBridgeReady();

  assert.equal(harness.intervals.length, 0);
  assert.equal(harness.bridgeWaiterCount, 1);
  assert.deepEqual(
    firstBootstrapLogs.map((entry) => entry.event),
    ["bootstrap.completed", "bootstrap.host_start.enter", "bootstrap.host_start.completed"],
  );
  assert.equal(
    firstBootstrapLogs.find((entry) => entry.event === "bootstrap.host_start.completed").details.state,
    "started",
  );

  harness.deliverBridgeCommand({
    request_id: "request-after-bootstrap",
    command: "health",
  });
  await harness.waitForBridgeReady();
  const claimed = harness.logs.find((entry) => entry.event === "host.bridge.command.received");
  assert.equal(claimed.details.request_id, "request-after-bootstrap");
  assert.equal(claimed.details.command, "health");
  assert.equal(harness.runtime.getStateSnapshot().status, "PASS");
  assert.equal(harness.bridgeWaiterCount, 1);

  const repeatedBootstrapLogs = completeBootstrap(harness, "bootstrap-first");
  assert.equal(harness.bridgeWaiterCount, 1);
  assert.equal(
    repeatedBootstrapLogs.find((entry) => entry.event === "bootstrap.host_start.completed").details.state,
    "already_started",
  );
});

test("A fresh Bootstrap context starts a fresh Host instance", async () => {
  const first = makeHostHarness({ bootstrapId: "bootstrap-first" });
  const second = makeHostHarness({ bootstrapId: "bootstrap-second" });

  completeBootstrap(first, "bootstrap-first");
  completeBootstrap(second, "bootstrap-second");
  await first.waitForBridgeReady();
  await second.waitForBridgeReady();

  assert.equal(first.bridgeWaiterCount, 1);
  assert.equal(second.bridgeWaiterCount, 1);
  const firstStart = first.logs.find((entry) => entry.event === "host.start.completed");
  const secondStart = second.logs.find((entry) => entry.event === "host.start.completed");
  assert.equal(firstStart.details.bootstrap_id, "bootstrap-first");
  assert.equal(secondStart.details.bootstrap_id, "bootstrap-second");
  assert.notEqual(
    firstStart.details.host_instance_id_short,
    secondStart.details.host_instance_id_short,
  );
});

test("Host bridge registration failure stops the wait chain", async () => {
  const harness = makeHostHarness({
    routeOverride: async ({ path }) => path === "/v1/bridge/host/register" ? {
      ok: false,
      status: 400,
      payload: { ok: false, error_code: "WPS_HOST_REGISTRATION_REJECTED" },
    } : null,
  });
  harness.runtime.start();
  await harness.flushAsync();

  assert.equal(harness.runtime.getBridgeReady(), false);
  const failed = harness.logs.find((item) => item.event === "host.start.failed");
  assert.equal(failed.details.error_code, "WPS_HOST_REGISTRATION_REJECTED");
  assert.equal(failed.details.stage, "bridge_register");
});

test("Host state publish failure stops the wait chain with one stable code", async () => {
  const harness = makeHostHarness({
    routeOverride: async ({ path }) => path === "/v1/bridge/state" ? {
      ok: false,
      status: 400,
      payload: { ok: false, error_code: "WPS_BRIDGE_STATE_REJECTED" },
    } : null,
  });
  harness.runtime.start();
  // Startup now reads the active local format profile before publishing READY.
  // Allow that additional asynchronous step to finish before asserting failure.
  await harness.flushAsync(80);

  assert.equal(harness.runtime.getBridgeReady(), false);
  const specific = harness.logs.find((item) => item.event === "host.bridge.state.publish_failed");
  const summary = harness.logs.find((item) => item.event === "host.start.failed");
  assert.equal(specific.details.error_code, "WPS_BRIDGE_STATE_REJECTED");
  assert.equal(summary.details.error_code, "WPS_BRIDGE_STATE_REJECTED");
});

test("Host distinguishes TaskPane creation, layout, focus, and storage failures", async () => {
  const cases = [
    {
      code: "WPS_TASKPANE_ID_READ_FAILED",
      event: "taskpane.storage_id.read_failed",
      setup(harness) { harness.storage.failGetKey = TASKPANE_KEY; },
    },
    {
      code: "WPS_TASKPANE_CREATE_FAILED",
      event: "taskpane.create_call.failed",
      setup(harness) {
        harness.application.CreateTaskPane = () => { throw new Error("CREATE_FAILED"); };
      },
    },
    {
      code: "WPS_TASKPANE_DOCK_POSITION_FAILED",
      event: "taskpane.dock_position.failed",
      setup(harness) {
        harness.application.CreateTaskPane = () => {
          const pane = { ID: 99, Visible: false, Width: 640 };
          Object.defineProperty(pane, "DockPosition", {
            get() { return 2; },
            set() { throw new Error("DOCK_POSITION_FAILED"); },
          });
          return pane;
        };
      },
    },
    {
      code: "WPS_DOCUMENT_ACTIVATE_FAILED",
      event: "taskpane.document_activate.failed",
      setup(harness) {
        harness.document.Activate = () => { throw new Error("DOCUMENT_ACTIVATE_FAILED"); };
      },
    },
    {
      code: "WPS_DOCUMENT_WINDOW_ACTIVATE_FAILED",
      event: "taskpane.document_window_activate.failed",
      setup(harness) {
        harness.document.ActiveWindow.Activate = () => { throw new Error("WINDOW_ACTIVATE_FAILED"); };
      },
    },
    {
      code: "WPS_TASKPANE_ID_WRITE_FAILED",
      event: "taskpane.storage_id.write_failed",
      setup(harness) { harness.storage.failSetKey = TASKPANE_KEY; },
    },
  ];

  for (const item of cases) {
    const harness = makeHostHarness();
    harness.runtime.start();
    item.setup(harness);
    if (item.code.startsWith("WPS_DOCUMENT_")) {
      await assert.doesNotReject(harness.runtime.runCommand(
        "health", { ...requestContext("health", `request-${item.code}`), source: "ribbon" },
      ));
      assert.ok(harness.events().includes("taskpane.document_focus.non_blocking"));
      assert.equal(harness.events().includes("host.command.failed"), false);
    } else {
      await assert.rejects(harness.runtime.runCommand(
        "health", { ...requestContext("health", `request-${item.code}`), source: "ribbon" },
      ), new RegExp(item.code));
      const summary = harness.logs.find((entry) => entry.event === "host.command.failed");
      assert.equal(summary.details.error_code, item.code);
    }
    assert.ok(harness.events().includes(item.event), item.event);
  }
});

test("Host long request distinguishes schema and field failures", async () => {
  const cases = [
    [{ schema_version: "invalid", request_id: "request-1", command: "health" }, "host.bridge.command.schema_invalid"],
    [{ schema_version: "wps-command-v2", command: "health" }, "host.bridge.command.request_id_missing"],
    [{ schema_version: "wps-command-v2", request_id: "request-no-command" }, "host.bridge.command.command_missing"],
  ];
  for (const [command, event] of cases) {
    const harness = makeHostHarness();
    harness.runtime.start();
    await harness.waitForBridgeReady();
    harness.deliverBridgeCommand(command);
    await harness.flushAsync();
    assert.ok(harness.events().includes(event), event);
    assert.equal(harness.runtime.getBridgeReady(), false);
  }
});

test("Host rejects apply bridge commands without matching public authorization", async () => {
  const harness = makeHostHarness();
  harness.runtime.start();
  await harness.waitForBridgeReady();
  harness.deliverBridgeCommand({
    request_id: "request-apply-no-auth",
    command: "apply",
  });
  await harness.flushAsync();

  assert.ok(harness.events().includes("host.bridge.command.authorization_invalid"));
  assert.equal(harness.runtime.getBridgeReady(), false);
});

test("Host adds a letterhead with a native bookmark instead of a save or file transaction", async () => {
  const harness = makeLetterheadHarness();
  harness.runtime.start();
  await harness.waitForBridgeReady();
  await harness.submit();
  const paths = harness.apiCalls
    .filter(item => !item.path.startsWith("/v1/bridge/") && item.path !== "/v1/log")
    .map(item => item.path);
  assert.deepEqual(paths, ["snapshot-start", "snapshot-chunk", "inspect", "prepare", "release"]
    .map(action => letterheadBase + action));
  assert.deepEqual(harness.actions, ["start", "insert", "end"]);
  assert.equal(harness.runtime.getStateSnapshot().message, "版头已原位添加。");
  assert.equal(harness.application.ActiveDocument, harness.document);
  assert.deepEqual(harness.saveAsFormats, []);
});

test("paper_apply rolls back an unused plan without taking focus or saving edits", async () => {
  const harness = makeHostHarness({ routeOverride: async ({ path }) => {
    if (path === "/v1/paper/prepare") harness.document.Saved = false;
    return null;
  }});
  harness.document.SaveAs2 = () => assert.fail("stale result must not create a bridge");
  harness.runtime.start();
  await harness.waitForBridgeReady();
  const request = requestContext("paper_apply", "stale-bridge-paper_apply");
  await assert.rejects(harness.runtime.runCommand("paper_apply", request), /WPS_DOCUMENT_CHANGED_DURING_FORMAT/);
  assert.ok(harness.apiCalls.some(({ path }) => path === "/v1/format/rollback"));
  assert.equal(harness.apiCalls.some(({ path }) => path === "/v1/format/commit"), false);
  assert.equal(harness.document.Saved, false);
  assert.ok(harness.events().includes("format.bridge.source_changed"));
});

for (const suffix of ["doc", "wps"]) {
  test("Host inspects and adds a native letterhead without converting legacy ." + suffix, async () => {
    const path = "C:\\fixtures\\legacy." + suffix;
    const h = makeLetterheadHarness({ path });
    h.runtime.start();
    await h.waitForBridgeReady();
    await h.runtime.runCommand("inspect_letterhead", requestContext("inspect_letterhead", "inspect-legacy"));
    assert.deepEqual(h.actions, []);
    await h.submit();
    assert.deepEqual(h.actions, ["start", "insert", "end"]);
    assert.deepEqual(h.saveAsFormats, []);
    assert.deepEqual(h.deletedPaths, []);
    assert.equal(h.application.ActiveDocument.FullName, path);
    assert.equal(h.document.Saved, false);
  });
}

test("Host reports a dedicated Ribbon document-switch cancellation", async () => {
  const harness = makeHostHarness();
  harness.runtime.start();

  await assert.rejects(
    harness.runtime.runCommand("apply", {
      ...requestContext("apply", "ribbon-document-switch"),
      source: "ribbon",
      ribbon_document_path_hash: "previous-document-hash",
    }),
    /WPS_RIBBON_DOCUMENT_CHANGED/,
  );

  const failure = harness.runtime.getStateSnapshot();
  assert.equal(failure.error_code, "WPS_RIBBON_DOCUMENT_CHANGED");
  assert.match(failure.message, /活动文档已切换/);
  assert.doesNotMatch(failure.message, /未保存/);
  assert.equal(
    harness.apiCalls.some((item) => item.path.startsWith("/v1/format/")),
    false,
  );
});

test("Ribbon failures update status without opening a TaskPane", async () => {
  const harness = makeHostHarness();
  harness.runtime.start();
  await assert.rejects(
    harness.runtime.runCommand("preview", {
      ...requestContext("preview", "ribbon-preview-failure"),
      source: "ribbon",
      ribbon_document_path_hash: "previous-document-hash",
    }),
    /WPS_RIBBON_DOCUMENT_CHANGED/,
  );
  assert.equal(harness.taskpaneCreateCalls.length, 0);
  assert.equal(harness.runtime.getStateSnapshot().error_code, "WPS_RIBBON_DOCUMENT_CHANGED");
  assert.match(harness.application.StatusBar, /活动文档已切换/);
});

test("Native format discards a stale pre-write plan and retries once with a fresh snapshot", async () => {
  const harness = makeNativeOnlyHarness();
  let tries = 0;
  harness.context.DocxToolNativeFormatter.apply = async ({ document, assertCurrent }) => {
    tries++;
    if (tries === 1) {
      document.WordOpenXML += "<wps-metadata/>";
      try { assertCurrent({ phase: "before_write", requireRevision: true }); }
      catch (error) {
        error.nativeEvidence = { write_attempted: false };
        throw error;
      }
      assert.fail("stale plan was not rejected");
    }
    assertCurrent({ phase: "before_write", requireRevision: true });
    return { applied: true, saved: false };
  };
  harness.runtime.start();
  await harness.runtime.runCommand("apply", requestContext("apply", "native-retry"));
  const finishes = harness.apiCalls.filter(({ path }) => path.endsWith("native/finish")).map(({ body }) => body);
  assert.deepEqual(finishes.map(({ outcome }) => outcome), ["rolled_back", "applied"]);
  assert.equal(finishes[0].retry_snapshot, true);
  assert.ok(finishes.every(({ save_called }) => save_called === false));
  assert.equal(tries, 2);
});

for (const [phase, writeAttempted, expectedAttempts] of [
  ["preflight", false, 2], ["preflight", true, 1], ["applied", false, 1],
]) {
  test("Native digest mismatch only retries a confirmed unwritten plan: " + phase + "/" + writeAttempted, async () => {
    const harness = makeNativeOnlyHarness();
    let tries = 0;
    harness.context.DocxToolNativeFormatter.apply = async () => {
      if (++tries > 1) return { applied: true, saved: false };
      const error = new Error("WPS_NATIVE_DOCUMENT_CHANGED");
      error.phase = phase;
      error.nativeEvidence = { write_attempted: writeAttempted, save_called: false, ownership_lost: false };
      throw error;
    };
    harness.runtime.start();
    await harness.waitForBridgeReady();
    const run = harness.runtime.runCommand("apply", requestContext("apply", "native-digest-retry"));
    if (writeAttempted) await assert.rejects(run, /WPS_TRANSACTION_RECOVERY_REQUIRED/);
    else if (expectedAttempts === 1) await assert.rejects(run, /WPS_NATIVE_DOCUMENT_CHANGED/);
    else await run;
    const finishes = harness.apiCalls.filter(({ path }) => path.endsWith("native/finish")).map(({ body }) => body);
    assert.equal(tries, expectedAttempts);
    assert.equal(finishes[0].retry_snapshot, expectedAttempts === 2);
  });
}

test("Ribbon selects a new writer on the next request without reopening; non-ribbon uses the boot writer", async () => {
  const harness = makeNativeOnlyHarness();
  const selected = [];
  let version = "1";
  const writer = (v) => ({
    version: v, supportsAsyncBatches: true, supportsStagedBatches: true, supportsParagraphYield: true, supportsDocumentBatch: true,
    async apply({ document, saveToDisk }) {
      assert.equal(document, harness.document);
      assert.equal(saveToDisk, false);
      selected.push(v);
      // Simulate a release while the request is in flight.
      version = "2";
      return { applied: true, saved: false };
    },
  });
  harness.context.DocxToolNativeFormatter = writer("boot");
  harness.context.DocxToolResolveNativeFormatter = async () => ({ formatter: writer(version), status: "updated" });
  harness.application.Documents.Open = () => assert.fail("must not reopen");
  harness.document.Save = () => assert.fail("must not save");
  harness.runtime.start();
  for (const id of ["hot-1", "hot-2"]) {
    await harness.runtime.runCommand("apply", {
      ...requestContext("apply", id), source: "ribbon",
      ribbon_document_path_hash: sha256("c:\\fixtures\\sample.docx"),
    });
  }
  await harness.runtime.runCommand("apply", requestContext("apply", "silent"));
  assert.deepEqual(selected, ["1", "2", "boot"]);
  const logs = harness.logs.filter(({ event }) => event === "format.native.formatter.selected");
  assert.deepEqual(logs.map(({ details }) => details.page_version), ["1", "2"]);
});


test("a stalled pre-write generation query aborts without issuing writes or retrying prepare",async()=>{
  const h=makeNativeOnlyHarness({routeOverride:async({path,body})=>{
    if(path==="/v1/bridge/state/wait" && body.timeout_seconds===0) return new Promise(()=>{});
  }});
  let wrote=false, cleared=false;
  h.context.DocxToolNativeFormatter.apply=async({assertCurrent})=>{
    await assertCurrent({phase:"before_write",requireRevision:true,writerChecksSnapshot:true});
    wrote=true;
  };
  h.runtime.start();
  await h.waitForBridgeReady();
  h.context.setTimeout=(fn,ms)=>{if(ms===10000) setImmediate(fn); else fn();return 27;};
  h.context.clearTimeout=id=>{if(id===27) cleared=true;};
  await assert.rejects(h.runtime.runCommand("apply",{...requestContext("apply","guard-timeout"),source:"ribbon"}),
    /WPS_BRIDGE_REQUEST_FAILED/);
  assert.equal(wrote,false);
  assert.ok(cleared);
  assert.ok(h.events().includes("format.native.generation.timeout"));
  assert.equal(h.apiCalls.filter(c=>c.path.endsWith("/native/prepare")).length,1);
  assert.equal(h.apiCalls.find(c=>c.path.endsWith("/native/finish")).body.outcome,"rolled_back");
});

test("partial writes need a verified rollback before Host reports a safe failure",async()=>{
  for (const proven of [true,false]) {
    const h=makeNativeOnlyHarness();
    h.context.DocxToolNativeFormatter.apply=async({onCheckpoint})=>{
      onCheckpoint({checkpoint:"write_started"});
      const error=new Error("WPS_NATIVE_HOST_FAILURE");
      if(proven) Object.assign(error,{rolledBack:true,nativeEvidence:{
        write_attempted:true,rollback_snapshot_matches:true,
        rollback_property_readback_matches:true,rollback_setter_failed:false
      }});
      throw error;
    };
    h.runtime.start();
    await h.waitForBridgeReady();
    await assert.rejects(h.runtime.runCommand("apply",{...requestContext("apply","partial"),source:"ribbon"}),
      proven?/WPS_NATIVE_HOST_FAILURE/:/WPS_TRANSACTION_RECOVERY_REQUIRED/);
    const finish=h.apiCalls.find(c=>c.path.endsWith("/native/finish")).body;
    assert.equal(finish.outcome,proven?"rolled_back":"recovery_required");
    assert.equal(finish.verified,proven);
    assert.equal(finish.retry_snapshot,false);
  }
});

test("a fresh Ribbon request uses the current document without a previous-run prompt",async()=>{
  const h=makeNativeOnlyHarness({routeOverride:async({path,body})=>{
    if(path.endsWith("/snapshot-start")) {
      assert.equal(body.fresh_in_place,undefined);
      assert.equal(body.review_recovery,undefined);
      return {payload:{ok:true,data:{snapshot_id:"fresh"}}};
    }
    return null;
  }});
  let confirmations=0;
  h.application.confirm=()=>{confirmations++;return false;};
  h.runtime.start();
  await h.waitForBridgeReady();
  const result=h.runtime.runCommand("apply",{...requestContext("apply","independent"),source:"ribbon"});
  // Stub has no valid Engine plan. Binding must still stop before write.
  await assert.rejects(result,/WPS_NATIVE_DOCUMENT_IDENTITY_INVALID/);
  const prepare=h.apiCalls.find(c=>c.path.endsWith("/native/prepare"));
  assert.equal(prepare.body.snapshot_id,"fresh");
  assert.equal(prepare.body.recovery_confirmed,undefined);
  assert.equal(confirmations,0);
});

for (const scenario of ["old-server","old-formatter","accepted","wrong-digest","chunk-failed"]) test(`packet compiler negotiation, identity and cleanup: ${scenario}`,async()=>{
  const calls=[], digest=value=>createHash("sha256").update(value,"utf8").digest("hex");
  const sourceXml="<snapshot>source</snapshot>",stageXml="<snapshot>stage</snapshot>",templateXml="<template>mark-free</template>";
  const rows=[{source_index:0,host_paragraph_index:1,para_id:"12345678",text:"sample",spans:[{start:0,end:6,change:{Color:0}}]}];
  let originalRef,packetRef,envelope;
  const h=makeHostHarness({
    routeOverride:async({path,body})=>{
      if(!path.startsWith("/v1/format/native/"))return null;
      const action=path.split("/").at(-1);calls.push(action);
      const reply=data=>({payload:{ok:true,data}});
      if(action==="snapshot-start"){originalRef={document_identity:body.document_identity,document_revision:body.document_revision,host_generation:body.host_generation};return reply({snapshot_id:"original",received_chunks:1});}
      if(action==="prepare"){
        assert.equal(body.font_packets,true);
        return reply({operation_id:"operation",paragraph_count:1,plan:originalRef,...(scenario==="old-server"?{}:{font_packets:true,font_packet_rows:[0]})});
      }
      if(action==="packet-start"){
        assert.equal(body.operation_id,"operation");
        for(const k of Object.keys(originalRef))assert.equal(body[k],originalRef[k],k);
        assert.equal(body.stage,"body_base");assert.equal(body.stage_revision,digest(stageXml));
        envelope=JSON.parse(body.first_chunk);
        assert.equal(body.envelope_revision,digest(body.first_chunk));
        assert.deepEqual(envelope,{snapshot_xml:stageXml,template_xml:templateXml,rows});
        packetRef=body;
        return reply({snapshot_id:"packet",received_chunks:scenario==="chunk-failed"?0:1});
      }
      if(action==="packet-chunk")throw new Error("mock packet chunk disconnected");
      if(action==="packet-finish"){
        assert.equal(body.snapshot_id,"packet");assert.equal(body.chunk_count,1);
        assert.equal(body.stage_revision,packetRef.stage_revision);assert.equal(body.envelope_revision,packetRef.envelope_revision);
        return reply({stage:"body_base",stage_revision:scenario==="wrong-digest"?"not-the-stage":body.stage_revision,
          envelope_revision:body.envelope_revision,fragments:[{index:0,host_paragraph_index:1,para_id:"12345678",xml:"<actual-packet/>"}]});
      }
      if(action==="packet-abort"){
        assert.equal(body.snapshot_id,"packet");assert.equal(body.stage_revision,packetRef.stage_revision);
        return reply({discarded:true});
      }
      if(action==="finish")return reply({state:"applied"});
      assert.fail(action);
    }
  });
  h.document.WordOpenXML=sourceXml;
  h.context.DocxToolNativeFormatter={supportsAsyncBatches:true,supportsStagedBatches:true,supportsParagraphYield:true,
    supportsDocumentBatch:true,supportsFontPackets:true,supportsMixedUnderlinePackets:scenario!=="old-formatter",async apply({compilePackets,mixedUnderlinePackets}){
      assert.equal(mixedUnderlinePackets,scenario!=="old-server"&&scenario!=="old-formatter");
      if(scenario==="old-server")assert.equal(compilePackets,undefined);
      else if(scenario==="accepted"||scenario==="old-formatter"){
        const fragments=await compilePackets({wordOpenXml:stageXml,templateXml,rows,stage:"body_base"});
        assert.equal(fragments[0].xml,"<actual-packet/>");
      }else await assert.rejects(compilePackets({wordOpenXml:stageXml,templateXml,rows,stage:"body_base"}));
      return {applied:true,saved:false,paragraph_count:1};
    }};
  h.runtime.start();await h.waitForBridgeReady();
  await h.runtime.runCommand("apply",requestContext("apply","packet-"+scenario));
  assert.equal(h.runtime.getStateSnapshot().active_request.request_status,"PASS");
  const expected={ "old-server":["snapshot-start","prepare","finish"],
    accepted:["snapshot-start","prepare","packet-start","packet-finish","finish"],
    "old-formatter":["snapshot-start","prepare","packet-start","packet-finish","finish"],
    "wrong-digest":["snapshot-start","prepare","packet-start","packet-finish","packet-abort","finish"],
    "chunk-failed":["snapshot-start","prepare","packet-start","packet-chunk","packet-abort","finish"]};
  assert.deepEqual(calls,expected[scenario]);
});

for(const match of [true,false])for(const build of [undefined,"12.1.0.30321","12.1.0.99999"])test(`packet literal proof uses the existing post-write snapshot receipt (match=${match}, build=${build})`,async()=>{
  const source="<snapshot>source</snapshot>",actual="<snapshot>post</snapshot>",calls=[];
  const digest=value=>createHash("sha256").update(value,"utf8").digest("hex");
  const rows=[{source_index:0,host_paragraph_index:0,para_id:"12345678",text:"sample",checks:[{id:0,start:0,end:6,key:"Bold",expected:false}]}];
  let originalRef;
  const h=makeHostHarness({routeOverride:async({path,body})=>{
    if(!path.startsWith("/v1/format/native/"))return null;
    const action=path.split("/").at(-1);calls.push(action);
    const reply=data=>({payload:{ok:true,data}});
    if(action==="snapshot-start"){originalRef={document_identity:body.document_identity,document_revision:body.document_revision,host_generation:body.host_generation};return reply({snapshot_id:"source",received_chunks:1});}
    if(action==="prepare")return reply({operation_id:"op",plan:originalRef,font_packets:true,font_packet_rows:[0],paragraph_count:1});
    if(action==="verify-start"){assert.equal(body.first_chunk,actual);assert.equal(body.proposed_revision,digest(actual));return reply({snapshot_id:"actual",received_chunks:1});}
    if(action==="verify-finish"){
      assert.deepEqual(body.packet_literal_rows,rows);
      assert.equal(body.packet_literal_font_options,true);
      assert.equal(body.packet_effective_build,build==="12.1.0.30321"?build:undefined);
      return reply({verified:true,revision:match?digest(actual):"bad",packet_literal_values:{"0":false}});
    }
    if(action==="finish")return reply({state:"applied"});
    assert.fail(action);
  }});
  h.document.WordOpenXML=source;
  h.context.DocxToolNativeFormatter={supportsAsyncBatches:true,supportsStagedBatches:true,supportsParagraphYield:true,
    supportsDocumentBatch:true,supportsFontPackets:true,async apply({document,verifyStructure}){
      document.WordOpenXML=actual;
      const proof=await verifyStructure({wordOpenXml:actual,packetLiteralRows:rows,packetEffectiveBuild:build});
      if(match){assert.equal(proof.verified,true);assert.equal(proof.packetLiteralValues["0"],false);}
      else assert.equal(proof,false);
      return {applied:true,saved:false,paragraph_count:1};
    }};
  h.runtime.start();await h.waitForBridgeReady();
  await h.runtime.runCommand("apply",requestContext("apply","literal-"+match));
  assert.deepEqual(calls,["snapshot-start","prepare","verify-start","verify-finish","finish"]);
});
