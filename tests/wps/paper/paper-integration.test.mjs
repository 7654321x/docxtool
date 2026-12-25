import {
  assert,
  makeHostHarness,
  makeTaskpaneHarness,
  paperTocStyles,
  requestContext,
  test,
} from "../support/wps-runtime-harness.mjs";


async function prepareTaskpane(harness) {
  await harness.flushAsync();
}


test("TaskPane keeps Paper settings dialog compact across screen sizes", async () => {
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
    await prepareTaskpane(harness);
    harness.click("paper_mode_tab");
    await harness.flushAsync();
    harness.click("paper_format_settings");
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


test("TaskPane loads paper templates and forwards the selected template for preview", async () => {
  const harness = makeTaskpaneHarness(
    { host_ready: true, status: "READY", updated_at: "1" },
    {
      paperTemplates: [
        { template_id: "xizheng", name: "文科类通用格式", version: "1.0" },
        { template_id: "science_general", name: "理工类通用", version: "1.0" },
      ],
      paperDefaultTemplateId: "xizheng",
    },
  );
  await prepareTaskpane(harness);

  harness.click("paper_mode_tab");
  await harness.flushAsync();

  assert.equal(harness.elements.get("paper_mode").hidden, false);
  assert.equal(harness.elements.get("format_mode").hidden, true);
  assert.equal(harness.bridgeCalls.filter((item) => item.path === "/v1/paper/templates").length, 1);
  assert.equal(harness.elements.get("paper_template").value, "xizheng");
  assert.match(harness.elements.get("paper_message").textContent, /已加载 2 个论文模板/);

  harness.click("paper_preview");
  await harness.flushAsync();

  const request = harness.commandRequests.find((item) => item.command === "paper_preview");
  assert.ok(request);
  assert.equal(request.paper_template_id, "xizheng");

  const remembered = makeTaskpaneHarness(
    { host_ready: true, status: "READY", updated_at: "1" },
    {
      paperTemplates: [
        { template_id: "xizheng", name: "文科类通用格式", version: "1.0" },
        { template_id: "science_general", name: "理工类通用", version: "1.0" },
      ],
      paperDefaultTemplateId: "xizheng",
    },
  );
  remembered.storage.setItem("docxtool_wps_paper_template_id_v1", "science_general");
  await prepareTaskpane(remembered);
  remembered.click("paper_mode_tab");
  await remembered.flushAsync();
  assert.equal(remembered.elements.get("paper_template").value, "science_general");
});


test("TaskPane omits paper_template_id when clearing paper preview", async () => {
  const harness = makeTaskpaneHarness({ host_ready: true, status: "READY", updated_at: "1" });
  await prepareTaskpane(harness);

  harness.click("paper_mode_tab");
  await harness.flushAsync();
  harness.click("paper_clear_preview");
  await harness.flushAsync();

  const request = harness.commandRequests.find((item) => item.command === "paper_clear_preview");
  assert.ok(request);
  assert.equal(Object.hasOwn(request, "paper_template_id"), false);
});


test("TaskPane opens the independent paper format settings dialog", async () => {
  const harness = makeTaskpaneHarness({ host_ready: true, status: "READY", updated_at: "1" });
  await prepareTaskpane(harness);

  harness.click("paper_mode_tab");
  await harness.flushAsync();
  harness.click("paper_format_settings");
  await harness.flushAsync();

  assert.equal(harness.dialogCalls.length, 1);
  assert.match(harness.dialogCalls[0][0], /paper\/paper-format-settings\.html\?v=13&template_id=xizheng/);
  assert.equal(harness.dialogCalls[0][1], "论文格式设置");
});


test("TaskPane renders paper compatibility warnings in Chinese", async () => {
  const harness = makeTaskpaneHarness({
    host_ready: true,
    status: "PASS",
    stage: "paper_apply_completed",
    compatibility_warnings: ["PAPER_FIELDS_DEFERRED_TO_WPS"],
    updated_at: "1",
  });
  await prepareTaskpane(harness);

  harness.click("paper_mode_tab");
  await harness.flushAsync();

  assert.match(harness.elements.get("paper_warnings").textContent, /目录等字段尚未完成自动更新/);
  assert.doesNotMatch(harness.elements.get("paper_warnings").textContent, /PAPER_FIELDS/);
});


test("TaskPane retains PASS and shows partial TOC format warning as guidance", async () => {
  const harness = makeTaskpaneHarness({
    host_ready: true, status: "PASS", stage: "paper_apply_completed",
    message: "论文排版完成：5 个段落，2 个标题。",
    compatibility_warnings: ["PAPER_TOC_FORMAT_FINALIZE_PARTIAL"],
    updated_at: "1",
  });
  await prepareTaskpane(harness);
  harness.click("paper_mode_tab");
  await harness.flushAsync();
  assert.match(harness.elements.get("paper_message").textContent, /论文排版完成/);
  assert.match(harness.elements.get("paper_warnings").textContent, /部分目录项/);
  assert.doesNotMatch(harness.elements.get("paper_warnings").textContent, /关闭 WPS|论文排版服务异常/);
});


function paperProfileHost(profileId, revision, override) {
  const host = makeHostHarness({
    routeOverride: (call) => {
      const result = override?.(call);
      if (result || call.path !== "/v1/paper/profiles/detail") return result;
      const profile = { profile_id: profileId, revision, template_id: "xizheng" };
      return { payload: { ok: true, data: { profile } } };
    },
  });
  host.profileReads = [];
  const fetch = host.context.fetch;
  host.context.fetch = (url, options) => {
    const parsed = new URL(url);
    if (parsed.pathname === "/v1/paper/profiles/detail") {
      host.profileReads.push([options.method, parsed.searchParams.get("profile_id")]);
    }
    return fetch(url, options);
  };
  return host;
}


async function seedPaperComments(host) {
  host.runtime.start();
  await host.waitForBridgeReady();
  await host.runtime.runCommand("paper_preview", {
    ...requestContext("paper_preview", "previous-paper-preview"), paper_template_id: "xizheng",
  });
  assert.equal(host.comments.Count, 1);
  const previous = host.comments.Item(1);
  const user = host.comments.Add({}, "User comment");
  user.Author = "Reviewer";
  user.Initial = "R";
  return { previous, user };
}


for (const [command, route] of [
  ["paper_preview", "/v1/paper/analyze"],
  ["paper_apply", "/v1/paper/prepare"],
]) {
  test(`${command} forwards the chosen profile revision from TaskPane through Host to Control`, async () => {
    const pane = makeTaskpaneHarness({ host_ready: true, status: "READY", updated_at: "1" });
    const profileId = "paper_0123456789abcdef";
    pane.storage.setItem("docxtool_wps_paper_profile_id_v1", profileId);
    pane.storage.setItem("docxtool_wps_paper_profile_revision_v1", "7");
    await prepareTaskpane(pane);
    pane.click("paper_mode_tab");
    await pane.flushAsync();
    pane.click(command);
    await pane.flushAsync();
    const request = pane.commandRequests.find((item) => item.command === command);
    assert.equal(request.paper_profile_id, profileId);
    assert.equal(request.paper_profile_revision, 7);

    const host = paperProfileHost(profileId, 7);
    host.runtime.start();
    await host.waitForBridgeReady();
    host.deliverBridgeCommand({
      ...request,
      ...(command === "paper_apply" ? {
        authorization: { request_id: request.request_id, config_version: "test-version" },
      } : {}),
    });
    await host.waitForBridgeReady();
    assert.deepEqual(host.profileReads, [["GET", profileId]]);
    assert.ok(!JSON.stringify(host.logs).includes(profileId));
    const call = host.apiCalls.find((item) => item.path === route);
    assert.equal(call.body.template_id, request.paper_template_id);
    assert.equal(call.body.paper_profile_id, profileId);
    assert.equal(call.body.paper_profile_revision, 7);
  });
}


for (const command of ["paper_preview", "paper_apply"]) {
  test(`${command} rejects a stale profile before saving or deleting old comments`, async () => {
    const profileId = "paper_0123456789abcdef";
    const host = paperProfileHost(profileId, 8);
    const { previous, user } = await seedPaperComments(host);
    const start = host.apiCalls.length;
    let saves = 0;
    host.document.Saved = false;
    host.document.Save = () => { saves++; host.document.Saved = true; };
    const requestId = `stale-${command}`;
    host.deliverBridgeCommand({
      ...requestContext(command, requestId), paper_template_id: "xizheng",
      paper_profile_id: profileId, paper_profile_revision: 7,
      ...(command === "paper_apply" ? {
        authorization: { request_id: requestId, config_version: "test-version" },
      } : {}),
    });
    await host.waitForBridgeReady();
    assert.equal(host.runtime.getStateSnapshot().error_code, "PAPER_PROFILE_CHANGED");
    assert.deepEqual(host.profileReads, [["GET", profileId]]);
    assert.deepEqual(host.apiCalls.slice(start).filter(({ path }) => path.startsWith("/v1/paper/"))
      .map(({ path }) => path), ["/v1/paper/profiles/detail"]);
    assert.equal(saves, 0);
    assert.equal(host.document.Saved, false);
    assert.equal(host.bridgePaths.length, 0);
    assert.equal(previous.deleted, false);
    assert.equal(user.deleted, false);
    assert.equal(host.comments.Count, 2);
  });
}


for (const [route, code] of [
  ["/v1/paper/analyze", "PAPER_PROFILE_CHANGED"],
  ["/v1/paper/bind", "PAPER_BIND_FAILED"],
]) {
  test(`paper preview retains previous comments when ${route} fails after preflight`, async () => {
    let fail = false;
    const profileId = "paper_0123456789abcdef";
    const host = paperProfileHost(profileId, 7, ({ path }) => {
      if (fail && path === route) return { ok: false, status: 400, payload: { ok: false, error_code: code } };
    });
    const { previous, user } = await seedPaperComments(host);
    fail = true;
    await assert.rejects(host.runtime.runCommand("paper_preview", {
      ...requestContext("paper_preview", "repeat-preview"), paper_template_id: "xizheng",
      paper_profile_id: profileId, paper_profile_revision: 7,
    }), { message: code });
    assert.equal(host.runtime.getStateSnapshot().error_code, code);
    assert.equal(previous.deleted, false);
    assert.equal(user.deleted, false);
    assert.equal(host.comments.Count, 2);
  });
}


test("a profile ID mismatch is rejected even with a matching revision", async () => {
  const host = paperProfileHost("paper_1123456789abcdef", 7);
  const { previous, user } = await seedPaperComments(host);
  await assert.rejects(host.runtime.runCommand("paper_apply", {
    ...requestContext("paper_apply", "mismatched-paper"), paper_template_id: "xizheng",
    paper_profile_id: "paper_0123456789abcdef", paper_profile_revision: 7,
  }), { message: "PAPER_PROFILE_CHANGED" });
  assert.ok(!host.events().includes("document.save.invoke.start"));
  assert.equal(previous.deleted, false);
  assert.equal(user.deleted, false);
});


test("system revision zero replaces only the old paper preview", async () => {
  const profileId = "system:xizheng";
  const host = paperProfileHost(profileId, 0);
  const { previous, user } = await seedPaperComments(host);
  await host.runtime.runCommand("paper_preview", {
    ...requestContext("paper_preview", "system-preview"), paper_template_id: "xizheng",
    paper_profile_id: profileId, paper_profile_revision: 0,
  });
  assert.deepEqual(host.profileReads, [["GET", profileId]]);
  assert.equal(host.runtime.getStateSnapshot().stage, "paper_preview_completed");
  assert.equal(previous.deleted, true);
  assert.equal(user.deleted, false);
  assert.equal(host.comments.Count, 2);
});


test("document switch during profile lookup never saves the next document", async () => {
  let saves = 0;
  const profileId = "paper_0123456789abcdef";
  const host = paperProfileHost(profileId, 7, ({ path, application, document }) => {
    if (path === "/v1/paper/profiles/detail") {
      application.ActiveDocument = { ...document, FullName: "D:\\other.docx", Saved: false, Save() { saves++; } };
    }
  });
  host.runtime.start();
  await host.waitForBridgeReady();
  await assert.rejects(host.runtime.runCommand("paper_apply", {
    ...requestContext("paper_apply", "switched-paper"), paper_template_id: "xizheng",
    paper_profile_id: profileId, paper_profile_revision: 7,
  }), { message: "WPS_DOCUMENT_CHANGED_DURING_FORMAT" });
  assert.equal(host.runtime.getStateSnapshot().error_code, "WPS_DOCUMENT_CHANGED_DURING_FORMAT");
  assert.equal(saves, 0);
  assert.equal(host.bridgePaths.length, 0);
});


test("Host paper preview and apply use the paper service routes", async () => {
  const previewHarness = makeHostHarness();
  previewHarness.runtime.start();
  await previewHarness.waitForBridgeReady();

  const previewRequest = requestContext("paper_preview", "request-paper-preview");
  previewRequest.paper_template_id = "xizheng";
  await previewHarness.runtime.runCommand("paper_preview", previewRequest);

  assert.deepEqual(
    previewHarness.apiCalls
      .filter((item) => !item.path.startsWith("/v1/bridge/") && item.path !== "/v1/log")
      .map((item) => item.path),
    ["/v1/paper/analyze", "/v1/paper/bind"],
  );
  assert.ok(previewHarness.events().includes("paper.preview.completed"));
  assert.equal(previewHarness.runtime.getStateSnapshot().stage, "paper_preview_completed");
  assert.equal(previewHarness.runtime.getStateSnapshot().paper_analysis.template_id, "xizheng");

  const applyHarness = makeHostHarness();
  applyHarness.runtime.start();
  await applyHarness.waitForBridgeReady();

  const applyRequest = requestContext("paper_apply", "request-paper-apply");
  applyRequest.paper_template_id = "science_general";
  await applyHarness.runtime.runCommand("paper_apply", applyRequest);

  assert.deepEqual(
    applyHarness.apiCalls
      .filter((item) => !item.path.startsWith("/v1/bridge/") && item.path !== "/v1/log")
      .map((item) => item.path),
    ["/v1/paper/prepare", "/v1/format/commit", "/v1/format/finalize"],
  );
  assert.ok(applyHarness.events().includes("paper.apply.completed"));
  assert.ok(applyHarness.events().includes("paper.fields.update.completed"));
  assert.equal(applyHarness.document.Fields.updateCalls, 1);
  assert.equal(applyHarness.document.Sections.Item(1).Headers.Item(1).Range.Fields.updateCalls, 3);
  assert.equal(applyHarness.document.Sections.Item(1).Footers.Item(1).Range.Fields.updateCalls, 3);
  assert.equal(applyHarness.runtime.getStateSnapshot().stage, "paper_apply_completed");
  assert.equal(applyHarness.runtime.getStateSnapshot().paper_result.template_id, "science_general");
  assert.deepEqual(applyHarness.runtime.getStateSnapshot().compatibility_warnings, []);
  const tocSkipped = applyHarness.logs.find(
    (entry) => entry.event === "paper.toc.format_finalize.skipped",
  );
  assert.equal(tocSkipped.details.toc_present, false);
  assert.equal(tocSkipped.details.complete, true);
});


test("Host keeps the paper field warning when WPS reports a field update error", async () => {
  const harness = makeHostHarness({ fieldUpdateResult: 1 });
  harness.runtime.start();
  await harness.waitForBridgeReady();

  const request = requestContext("paper_apply", "request-paper-fields-failed");
  request.paper_template_id = "xizheng";
  await harness.runtime.runCommand("paper_apply", request);

  assert.equal(harness.runtime.getStateSnapshot().status, "PASS");
  assert.deepEqual(
    harness.runtime.getStateSnapshot().compatibility_warnings,
    ["PAPER_FIELDS_DEFERRED_TO_WPS"],
  );
  assert.ok(harness.events().includes("paper.fields.update.failed"));
});


test("Host keeps paper warnings when a live TOC has no formatting contract", async () => {
  const harness = makeHostHarness({
    paragraphSpecs: [
      { text: "目录", start: 0, end: 2, style: "TOCTitle" },
      { text: "第一章 绪论\t1", start: 2, end: 14, style: "TOC1", toc: true },
    ],
    routeOverride: ({ path }) => {
      if (path !== "/v1/paper/prepare") return null;
      return {
        payload: {
          ok: true,
          data: {
            operation_id: "paper-operation-test",
            template_id: "xizheng",
            paragraph_count: 2,
            heading_count: 1,
            body_count: 1,
            compatibility_warnings: ["PAPER_FIELDS_DEFERRED_TO_WPS"],
            log_file: "paper-document.log",
          },
        },
      };
    },
  });
  harness.runtime.start();
  await harness.waitForBridgeReady();

  await harness.runtime.runCommand(
    "paper_apply",
    requestContext("paper_apply", "request-paper-toc-contract-missing"),
  );

  const summary = harness.logs.find(
    (entry) => entry.event === "paper.toc.format_finalize.unsupported",
  );
  assert.equal(summary.details.toc_present, true);
  assert.equal(summary.details.contract_available, false);
  assert.equal(summary.details.toc_result_located, true);
  assert.equal(summary.details.complete, false);
  assert.deepEqual(
    harness.runtime.getStateSnapshot().compatibility_warnings,
    ["PAPER_FIELDS_DEFERRED_TO_WPS", "PAPER_TOC_FORMAT_FINALIZE_PARTIAL"],
  );
});


test("Host keeps paper warnings when a live TOC result cannot be located", async () => {
  const harness = makeHostHarness({
    paragraphSpecs: [
      { text: "目录", start: 0, end: 2, style: "TOCTitle" },
      { text: "第一章 绪论\t1", start: 2, end: 14, style: "TOC1" },
    ],
    routeOverride: ({ path, document }) => {
      if (path !== "/v1/paper/prepare") return null;
      document.TablesOfContents = {
        Count: 1,
        Item() { return { Range: null }; },
      };
      return null;
    },
  });
  harness.runtime.start();
  await harness.waitForBridgeReady();

  await harness.runtime.runCommand(
    "paper_apply",
    requestContext("paper_apply", "request-paper-toc-result-unresolved"),
  );

  const summary = harness.logs.find(
    (entry) => entry.event === "paper.toc.format_finalize.unresolved",
  );
  assert.equal(summary.details.toc_present, true);
  assert.equal(summary.details.contract_available, true);
  assert.equal(summary.details.toc_result_located, false);
  assert.equal(summary.details.complete, false);
  assert.deepEqual(
    harness.runtime.getStateSnapshot().compatibility_warnings,
    ["PAPER_FIELDS_DEFERRED_TO_WPS", "PAPER_TOC_FORMAT_FINALIZE_PARTIAL"],
  );
});


test("Host reports partial completion when WPS cannot read every TOC collection item and range", async () => {
  const harness = makeHostHarness({
    paragraphSpecs: [
      { text: "目录", start: 0, end: 2, style: "TOCTitle", toc: true },
      { text: "第一章 绪论\\t1", start: 2, end: 14, style: "TOC1", toc: true },
    ],
    tocStyles: paperTocStyles(),
    routeOverride: ({ path, document }) => {
      if (path !== "/v1/paper/prepare") return null;
      const original = document.TablesOfContents;
      document.TablesOfContents = {
        Count: 3,
        Item(index) {
          if (index === 1) return original.Item(1);
          if (index === 2) throw new Error("private collection failure");
          return { get Range() { throw new Error("private range failure"); } };
        },
      };
      return null;
    },
  });
  harness.runtime.start();
  await harness.waitForBridgeReady();
  await harness.runtime.runCommand("paper_apply", requestContext("paper_apply", "toc-collection-read-partial"));

  const summary = harness.logs.find(entry => entry.event === "paper.toc.format_finalize.completed").details;
  assert.equal(summary.toc_present, true);
  assert.equal(summary.toc_result_located, true);
  assert.equal(summary.collection_read_failure_count, 1);
  assert.equal(summary.range_read_failure_count, 1);
  assert.equal(summary.complete, false);
  assert.equal(summary.error_code, "PAPER_TOC_FORMAT_FINALIZE_PARTIAL");
  assert.deepEqual(harness.runtime.getStateSnapshot().compatibility_warnings,
    ["PAPER_FIELDS_DEFERRED_TO_WPS", "PAPER_TOC_FORMAT_FINALIZE_PARTIAL"]);
  assert.doesNotMatch(JSON.stringify(summary), /private collection failure|private range failure/);
});


test("Host keeps partial warnings for a mixed recognized and unrecognized TOC result", async () => {
  const harness = makeHostHarness({
    paragraphSpecs: [
      { text: "目录", start: 0, end: 2, style: "TOCTitle", toc: true },
      { text: "第一章 绪论\t1", start: 2, end: 14, style: "TOC1", toc: true },
      { text: "另一个非空目录项\t2", start: 14, end: 28, style: "CustomTOC", toc: true },
    ],
    tocStyles: paperTocStyles(),
  });
  harness.runtime.start();
  await harness.waitForBridgeReady();
  await harness.runtime.runCommand("paper_apply", requestContext("paper_apply", "mixed-toc"));
  const summary = harness.logs.find(entry => entry.event === "paper.toc.format_finalize.completed").details;
  assert.equal(summary.complete, false);
  assert.equal(summary.toc_title_count, 1);
  assert.equal(summary.formatted_entry_count, 1);
  assert.equal(summary.unrecognized_entry_count, 1);
  assert.equal(summary.format_failed_count, 0);
  assert.equal(summary.error_code, "PAPER_TOC_FORMAT_FINALIZE_PARTIAL");
  assert.deepEqual(harness.runtime.getStateSnapshot().compatibility_warnings,
    ["PAPER_FIELDS_DEFERRED_TO_WPS", "PAPER_TOC_FORMAT_FINALIZE_PARTIAL"]);
});

test("Host excludes an in-result TOC title and blank paragraph from entry completeness", async () => {
  const harness = makeHostHarness({
    paragraphSpecs: [
      { text: "目录", start: 0, end: 2, style: "TOCTitle", toc: true },
      { text: "第一章 绪论\t1", start: 2, end: 14, style: "TOC1", toc: true },
      { text: "\r", start: 14, end: 15, style: "Normal", toc: true },
    ],
    tocStyles: paperTocStyles(),
  });
  harness.runtime.start();
  await harness.waitForBridgeReady();
  await harness.runtime.runCommand("paper_apply", requestContext("paper_apply", "toc-title-excluded"));
  const summary = harness.logs.find(entry => entry.event === "paper.toc.format_finalize.completed").details;
  assert.equal(summary.complete, true);
  assert.equal(summary.toc_title_count, 1);
  assert.equal(summary.formatted_entry_count, 1);
  assert.equal(summary.unrecognized_entry_count, 0);
  assert.deepEqual(harness.runtime.getStateSnapshot().compatibility_warnings, []);
});

test("Host finalizes the live TOC field result from the resolved paper contract before Save", async () => {
  const tocSpecs = [
    { text: "论文题目", start: 0, end: 5 },
    { text: "目录", start: 5, end: 8, style: "TOCTitle" },
    { text: "第一章 绪论\t1", start: 8, end: 20, style: "TOC 1", toc: true },
    { text: "一、研究背景\t12", start: 20, end: 31, style: "TOC2", toc: true },
    { text: "（一）研究目的\tIII", start: 31, end: 45, style: "目录 3", toc: true },
    { text: "正文内容", start: 45, end: 49 },
  ];
  const harness = makeHostHarness({
    paragraphSpecs: tocSpecs,
    tocStyles: paperTocStyles(),
  });
  harness.runtime.start();
  await harness.waitForBridgeReady();

  const request = requestContext("paper_apply", "request-paper-toc-format");
  request.paper_template_id = "xizheng";
  await harness.runtime.runCommand("paper_apply", request);

  const title = harness.document.Paragraphs.Item(2);
  const level1 = harness.document.Paragraphs.Item(3);
  const level2 = harness.document.Paragraphs.Item(4);
  const level3 = harness.document.Paragraphs.Item(5);
  assert.equal(title.Style, "TOCTitle");
  assert.equal(title.Range.Font.NameFarEast, "黑体");
  assert.equal(title.Range.Font.Size, 16);
  assert.equal(title.Range.Font.Bold, false);
  assert.equal(title.Range.ParagraphFormat.Alignment, 1);
  assert.equal(title.Range.ParagraphFormat.FirstLineIndent, 0);
  assert.equal(level1.Range.Font.NameFarEast, "黑体");
  assert.equal(level2.Range.Font.NameFarEast, "宋体");
  assert.equal(level3.Range.Font.NameFarEast, "宋体");
  for (const paragraph of [level1, level2, level3]) {
    assert.equal(paragraph.Range.Font.NameAscii, "Times New Roman");
    assert.equal(paragraph.Range.Font.NameOther, "Times New Roman");
    assert.equal(paragraph.Range.Font.Size, 12);
    assert.equal(paragraph.Range.Font.Bold, false);
    assert.equal(paragraph.Range.ParagraphFormat.Alignment, 0);
    assert.equal(paragraph.Range.ParagraphFormat.LineSpacingRule, 5);
    assert.equal(paragraph.Range.ParagraphFormat.LineSpacing, 18);
    assert.equal(paragraph.Range.ParagraphFormat.SpaceBefore, 0);
    assert.equal(paragraph.Range.ParagraphFormat.SpaceAfter, 0);
    assert.equal(paragraph.Range.ParagraphFormat.FirstLineIndent, 0);
  }
  assert.equal(level2.Range.ParagraphFormat.LeftIndent, 24);
  assert.equal(level3.Range.ParagraphFormat.LeftIndent, 48);
  assert.equal(level1.Range.duplicates[0].Font.Name, "Times New Roman");
  assert.equal(level1.Range.duplicates[0].Font.Size, 12);
  assert.equal(level2.Range.duplicates[0].Font.Name, "Times New Roman");
  assert.equal(level3.Range.duplicates[0].Font.Name, "Times New Roman");

  const events = harness.events();
  assert.ok(events.indexOf("paper.fields.update.completed") < events.indexOf("paper.toc.format_finalize.completed"));
  assert.ok(events.indexOf("paper.toc.format_finalize.completed") < events.indexOf("paper.fields.save.completed"));
  const summary = harness.logs.find((entry) => entry.event === "paper.toc.format_finalize.completed");
  assert.deepEqual(
    {
      toc_title_count: summary.details.toc_title_count,
      toc1_count: summary.details.toc1_count,
      toc2_count: summary.details.toc2_count,
      toc3_count: summary.details.toc3_count,
      toc_page_number_count: summary.details.toc_page_number_count,
      toc_present: summary.details.toc_present,
      contract_available: summary.details.contract_available,
      toc_result_located: summary.details.toc_result_located,
      formatted_entry_count: summary.details.formatted_entry_count,
      complete: summary.details.complete,
      format_failed_count: summary.details.format_failed_count,
    },
    {
      toc_title_count: 1,
      toc1_count: 1,
      toc2_count: 1,
      toc3_count: 1,
      toc_page_number_count: 3,
      toc_present: true,
      contract_available: true,
      toc_result_located: true,
      formatted_entry_count: 3,
      complete: true,
      format_failed_count: 0,
    },
  );

  await harness.runtime.runCommand("paper_apply", requestContext("paper_apply", "request-paper-toc-format-second"));
  assert.equal(harness.document.Fields.updateCalls, 2);
  assert.equal(
    harness.logs.filter((entry) => entry.event === "paper.toc.format_finalize.completed").length,
    2,
  );
});


test("Host TOC finalization follows custom profile values instead of hard-coded school styles", async () => {
  const customStyles = paperTocStyles({ level1EastAsia: "仿宋", level2EastAsia: "楷体", level3EastAsia: "仿宋", fontSize: 14 });
  const harness = makeHostHarness({
    tocStyles: customStyles,
    paragraphSpecs: [
      { text: "目录", start: 0, end: 3, style: "TOCTitle" },
      { text: "第一章 绪论\t1", start: 3, end: 15, style: "TOC1", toc: true },
    ],
  });
  harness.runtime.start();
  await harness.waitForBridgeReady();
  await harness.runtime.runCommand("paper_apply", requestContext("paper_apply", "request-paper-toc-profile"));

  const entry = harness.document.Paragraphs.Item(2);
  assert.equal(entry.Range.Font.NameFarEast, "仿宋");
  assert.equal(entry.Range.Font.Size, 14);
  assert.equal(entry.Range.duplicates[0].Font.Name, "Times New Roman");
  assert.equal(entry.Range.duplicates[0].Font.Size, 14);
});


test("Host locates a custom TOC title by style instead of its visible text", async () => {
  const customStyles = paperTocStyles({
    titleEastAsia: "仿宋",
    titleFontSize: 14,
  });
  const harness = makeHostHarness({
    tocStyles: customStyles,
    paragraphSpecs: [
      { text: "目 录", start: 0, end: 3, style: "TOCTitle" },
      { text: "第一章 绪论\t1", start: 3, end: 15, style: "TOC1", toc: true },
    ],
  });
  harness.runtime.start();
  await harness.waitForBridgeReady();

  await harness.runtime.runCommand(
    "paper_apply",
    requestContext("paper_apply", "request-paper-custom-toc-title"),
  );

  const title = harness.document.Paragraphs.Item(1);
  assert.equal(title.Style, "TOCTitle");
  assert.equal(title.Range.Font.NameFarEast, "仿宋");
  assert.equal(title.Range.Font.Size, 14);
  assert.equal(title.Range.ParagraphFormat.Alignment, 1);
  assert.equal(title.Range.ParagraphFormat.FirstLineIndent, 0);
  const summary = harness.logs.find(
    (entry) => entry.event === "paper.toc.format_finalize.completed",
  );
  assert.equal(summary.details.toc_title_count, 1);
  assert.equal(summary.details.complete, true);
});


test("Host paper preview covers body paragraphs and consolidates the table of contents", async () => {
  const nodes = [
    { kind: "heading", paragraph_index: 0, level: 1, confidence: 0.95 },
    { kind: "body", paragraph_index: 1, confidence: 0.75 },
    { kind: "conclusion", paragraph_index: 2, confidence: 1 },
    { kind: "toc", paragraph_index: 3, confidence: 1 },
    { kind: "toc", paragraph_index: 4, level: 1, confidence: 1 },
    { kind: "toc", paragraph_index: 5, level: 2, confidence: 1 },
    { kind: "toc", paragraph_index: 6, level: 3, confidence: 1 },
    { kind: "toc", paragraph_index: 7, level: 4, confidence: 1 },
    { kind: "unknown", paragraph_index: 8, confidence: 0 },
    { kind: "cover", paragraph_index: 9, confidence: 1 },
  ];
  const harness = makeHostHarness({
    rawText: "论文标题",
    paragraphSpecs: [
      { text: "论文标题", start: 0, end: 5 },
      { text: "这是正文段落。", start: 5, end: 13 },
      { text: "结语", start: 13, end: 15 },
      { text: "目录", start: 15, end: 17 },
      { text: "第一章 绪论\t1", start: 17, end: 28 },
      { text: "1.1 研究背景\t2", start: 28, end: 40 },
      { text: "1.1.1 研究方法\t3", start: 40, end: 53 },
      { text: "1.1.1.1 样本\t4", start: 53, end: 67 },
      { text: "未分类内容", start: 67, end: 72 },
      { text: "   ", start: 72, end: 75 },
    ],
    routeOverride: ({ path }) => {
      if (path !== "/v1/paper/analyze") return null;
      return {
        payload: {
          ok: true,
          data: {
            template_id: "xizheng",
            template_version: "1.0",
            paragraph_count: nodes.length,
            heading_count: 1,
            warning_codes: [],
            nodes,
          },
        },
      };
    },
  });
  harness.runtime.start();
  await harness.waitForBridgeReady();

  const request = requestContext("paper_preview", "request-paper-coverage");
  request.paper_template_id = "xizheng";
  await harness.runtime.runCommand("paper_preview", request);

  assert.equal(harness.comments.created.length, 4);
  const commentTexts = harness.comments.created.map((comment) => comment.Text);
  assert.ok(commentTexts.some((text) => text.includes("论文格式：正文")));
  assert.ok(commentTexts.some((text) => (
    text.includes("论文格式：正文") && text.includes("建议人工复核")
  )));
  assert.ok(commentTexts.some((text) => text.includes("论文格式：结语")));
  assert.equal(commentTexts.filter((text) => text.includes("论文格式：目录")).length, 1);
  assert.ok(commentTexts.some((text) => text.includes("论文格式：目录；")));
  assert.ok(commentTexts.every((text) => !text.includes("目录一级标题")));
  assert.ok(commentTexts.every((text) => !text.includes("目录二级标题")));
  assert.ok(commentTexts.every((text) => !text.includes("目录三级标题")));
  assert.ok(commentTexts.every((text) => !text.includes("目录四级标题")));
  assert.ok(commentTexts.every((text) => !text.includes("未分类内容")));
  assert.equal(harness.runtime.getStateSnapshot().paper_preview_comment_count, 4);
  assert.equal(harness.runtime.getStateSnapshot().paper_analysis.unresolved_count, 1);
  assert.equal(harness.runtime.getStateSnapshot().paper_analysis.skipped_blank_count, 1);

  await harness.flushAsync();
  const bindingLog = harness.logs.find((item) => item.event === "paper.preview.binding.completed");
  assert.ok(bindingLog);
  assert.equal(bindingLog.details.bound_count, 4);
  assert.equal(bindingLog.details.unresolved_count, 1);
  assert.equal(bindingLog.details.skipped_blank_count, 1);
  assert.equal(bindingLog.details.body_node_count, 1);
  assert.equal(bindingLog.details.body_bound_count, 1);
  assert.equal(bindingLog.details.body_unresolved_count, 0);
});


test("Host paper preview binds note-reference paragraphs without changing comment ranges", async () => {
  const paragraphSpecs = [
    { text: "普通正文" },
    { text: "段中\u0002脚注", footnotes: [{ startOffset: 2, endOffset: 3 }] },
    { text: "段尾脚注\u0002", footnotes: [{ startOffset: 4, endOffset: 5 }] },
    { text: "\u0002段首脚注", footnotes: [{ startOffset: 0, endOffset: 1 }] },
    {
      text: "双\u0002脚\u0003注",
      footnotes: [{ startOffset: 1, endOffset: 2 }, { startOffset: 3, endOffset: 4 }],
    },
    {
      text: "三联\u0002\u0003\u0004脚注",
      footnotes: [
        { startOffset: 2, endOffset: 3 },
        { startOffset: 3, endOffset: 4 },
        { startOffset: 4, endOffset: 5 },
      ],
    },
    { text: "尾注\u0005正文", endnotes: [{ startOffset: 2, endOffset: 3 }] },
    { text: "引用2\u0006后仍有3", footnotes: [{ startOffset: 3, endOffset: 4 }] },
    { text: "正文²\u0008保留³", footnotes: [{ startOffset: 3, endOffset: 4 }] },
    { text: "未知\u0001字符" },
  ];
  let position = 0;
  for (const spec of paragraphSpecs) {
    spec.start = position;
    spec.end = position + spec.text.length + 1;
    position = spec.end;
  }
  const expectedBindingTexts = [
    "普通正文",
    "段中脚注",
    "段尾脚注",
    "段首脚注",
    "双脚注",
    "三联脚注",
    "尾注正文",
    "引用2后仍有3",
    "正文²保留³",
    "未知\u0001字符",
  ];
  const nodes = paragraphSpecs.map((_, index) => ({
    kind: "body",
    paragraph_index: index,
    source_paragraph_index: index,
    confidence: 1,
  }));
  const harness = makeHostHarness({
    paragraphSpecs,
    routeOverride: ({ path, body }) => {
      if (path === "/v1/paper/analyze") {
        return {
          payload: {
            ok: true,
            data: {
              template_id: "xizheng",
              template_version: "1.0",
              paragraph_count: nodes.length,
              heading_count: 0,
              warning_codes: [],
              nodes,
            },
          },
        };
      }
      if (path === "/v1/paper/bind") {
        assert.deepEqual(
          body.host_snapshot.paragraphs.map((paragraph) => paragraph.raw_text),
          expectedBindingTexts,
        );
        return {
          payload: {
            ok: true,
            data: {
              source_paragraph_count: nodes.length,
              matched_count: nodes.length,
              unresolved_count: 0,
              physical_paragraphs: nodes.map((_, index) => ({
                source_physical_paragraph_index: index,
                host_paragraph_id: `main:${String(index).padStart(6, "0")}`,
                host_paragraph_index: index,
                status: "matched_unique",
                score: 100,
                evidence: ["PHYSICAL_RAW_TEXT_MATCH"],
                warnings: [],
              })),
            },
          },
        };
      }
      return null;
    },
  });
  harness.runtime.start();
  await harness.waitForBridgeReady();

  await harness.runtime.runCommand(
    "paper_preview",
    requestContext("paper_preview", "request-paper-note-references"),
  );

  assert.equal(harness.comments.created.length, paragraphSpecs.length);
  assert.deepEqual(
    harness.comments.created.map((comment) => comment.Range.Text),
    paragraphSpecs.map((spec) => spec.text),
  );
  const bindRequest = harness.apiCalls.find((item) => item.path === "/v1/paper/bind");
  assert.notEqual(bindRequest.body.host_snapshot.snapshot_id, "");
  const summary = harness.runtime.getStateSnapshot().paper_analysis;
  assert.equal(summary.note_reference_paragraph_count, 8);
  assert.equal(summary.note_reference_bound_count, 8);
  assert.equal(summary.note_reference_unresolved_count, 0);
  assert.equal(summary.footnote_reference_count, 10);
  assert.equal(summary.endnote_reference_count, 1);
});


test("Host paper binding keeps an unproven note-reference character unresolved", async () => {
  const paragraphSpecs = [{
    text: "正文\u0002内容",
    start: 0,
    end: 6,
    footnotes: [{ startOffset: 2, endOffset: 3, text: "not-the-host-character" }],
  }];
  const harness = makeHostHarness({
    paragraphSpecs,
    routeOverride: ({ path, body }) => {
      if (path === "/v1/paper/analyze") {
        return {
          payload: {
            ok: true,
            data: {
              template_id: "xizheng",
              template_version: "1.0",
              paragraph_count: 1,
              heading_count: 0,
              warning_codes: [],
              nodes: [{ kind: "body", paragraph_index: 0, source_paragraph_index: 0, confidence: 1 }],
            },
          },
        };
      }
      if (path === "/v1/paper/bind") {
        assert.equal(body.host_snapshot.paragraphs[0].raw_text, paragraphSpecs[0].text);
        return {
          payload: {
            ok: true,
            data: {
              source_paragraph_count: 1,
              matched_count: 0,
              unresolved_count: 1,
              physical_paragraphs: [{
                source_physical_paragraph_index: 0,
                host_paragraph_index: null,
                status: "unmatched",
                score: 0,
                evidence: [],
                warnings: ["PHYSICAL_PARAGRAPH_UNMATCHED"],
              }],
            },
          },
        };
      }
      return null;
    },
  });
  harness.runtime.start();
  await harness.waitForBridgeReady();

  await harness.runtime.runCommand(
    "paper_preview",
    requestContext("paper_preview", "request-paper-note-unproven"),
  );

  assert.equal(harness.comments.created.length, 0);
  const summary = harness.runtime.getStateSnapshot().paper_analysis;
  assert.equal(summary.note_reference_paragraph_count, 1);
  assert.equal(summary.note_reference_bound_count, 0);
  assert.equal(summary.note_reference_unresolved_count, 1);
  const warning = harness.logs.find((item) => (
    item.event === "paper.binding.note_reference.unresolved"
      && item.details.warning_code === "PAPER_BIND_NOTE_REFERENCE_RANGE_INVALID"
  ));
  assert.ok(warning);
});


test("Host paper preview prefers exact paper types for role names", async () => {
  const nodes = [
    { kind: "abstract", type_id: "chinese_abstract", paragraph_index: 0, source_paragraph_index: 0, confidence: 1 },
    { kind: "abstract", type_id: "chinese_abstract_body", paragraph_index: 1, source_paragraph_index: 1, confidence: 1 },
    { kind: "english_abstract", type_id: "english_abstract", paragraph_index: 2, source_paragraph_index: 2, confidence: 1 },
    { kind: "english_abstract", type_id: "english_abstract_body", paragraph_index: 3, source_paragraph_index: 3, confidence: 1 },
    { kind: "body", type_id: "introduction", paragraph_index: 4, source_paragraph_index: 4, confidence: 1 },
    { kind: "body", type_id: "originality_statement", paragraph_index: 5, source_paragraph_index: 5, confidence: 1 },
    { kind: "body", type_id: "authorization", paragraph_index: 6, source_paragraph_index: 6, confidence: 1 },
    { kind: "references", type_id: "references_category", paragraph_index: 7, source_paragraph_index: 7, confidence: 1 },
    { kind: "appendix", type_id: "appendix_subheading", paragraph_index: 8, source_paragraph_index: 8, confidence: 1 },
    { kind: "heading", type_id: "heading2", paragraph_index: 9, source_paragraph_index: 9, level: 2, confidence: 1 },
  ];
  const harness = makeHostHarness({
    rawText: "A",
    paragraphSpecs: nodes.map((_, index) => ({ text: `段落${index}`, start: index, end: index + 1 })),
    routeOverride: ({ path }) => {
      if (path === "/v1/paper/analyze") {
        return {
          payload: {
            ok: true,
            data: {
              template_id: "xizheng",
              template_version: "1.0",
              paragraph_count: nodes.length,
              heading_count: 1,
              warning_codes: [],
              nodes,
            },
          },
        };
      }
      if (path === "/v1/paper/bind") {
        return {
          payload: {
            ok: true,
            data: {
              source_paragraph_count: nodes.length,
              matched_count: nodes.length,
              unresolved_count: 0,
              physical_paragraphs: nodes.map((_, index) => ({
                source_physical_paragraph_index: index,
                host_paragraph_index: index,
                status: "matched_unique",
                score: 100,
                evidence: ["PHYSICAL_RAW_TEXT_MATCH"],
                warnings: [],
              })),
            },
          },
        };
      }
      return null;
    },
  });
  harness.runtime.start();
  await harness.waitForBridgeReady();

  await harness.runtime.runCommand(
    "paper_preview",
    requestContext("paper_preview", "request-paper-exact-types"),
  );

  const commentTexts = harness.comments.created.map((comment) => comment.Text);
  assert.ok(commentTexts.some((text) => text.includes("论文格式：中文摘要标题")));
  assert.ok(commentTexts.some((text) => text.includes("论文格式：中文摘要正文")));
  assert.ok(commentTexts.some((text) => text.includes("论文格式：英文摘要标题")));
  assert.ok(commentTexts.some((text) => text.includes("论文格式：英文摘要正文")));
  assert.ok(commentTexts.some((text) => text.includes("论文格式：引言")));
  assert.ok(commentTexts.some((text) => text.includes("论文格式：独创性声明")));
  assert.ok(commentTexts.some((text) => text.includes("论文格式：授权书")));
  assert.ok(commentTexts.some((text) => text.includes("论文格式：参考文献分类标题")));
  assert.ok(commentTexts.some((text) => text.includes("论文格式：附录子标题")));
  assert.ok(commentTexts.some((text) => text.includes("论文格式：2级标题")));
  const exactTitleComments = commentTexts.filter((text) => ["引言", "独创性声明", "授权书"].some((title) => text.includes(`论文格式：${title}`)));
  assert.equal(exactTitleComments.length, 3);
  assert.ok(exactTitleComments.every((text) => !text.includes("建议人工复核")));
});


test("Host paper preview uses physical binding instead of treating source index as WPS index", async () => {
  const nodes = [
    {
      node_id: "paper-node-7",
      kind: "body",
      paragraph_index: 7,
      source_paragraph_index: 7,
      confidence: 0.9,
    },
  ];
  const harness = makeHostHarness({
    rawText: "文档前置段落",
    paragraphSpecs: [
      { text: "文档前置段落", start: 0, end: 6 },
      { text: "目标正文段落", start: 6, end: 12 },
    ],
    routeOverride: ({ path }) => {
      if (path === "/v1/paper/analyze") {
        return {
          payload: {
            ok: true,
            data: {
              template_id: "xizheng",
              template_version: "1.0",
              paragraph_count: 1,
              heading_count: 0,
              warning_codes: [],
              nodes,
            },
          },
        };
      }
      if (path === "/v1/paper/bind") {
        return {
          payload: {
            ok: true,
            data: {
              source_paragraph_count: 1,
              matched_count: 1,
              unresolved_count: 0,
              physical_paragraphs: [{
                source_physical_paragraph_index: 7,
                host_paragraph_id: "main:000001",
                host_paragraph_index: 1,
                status: "matched_unique",
                score: 100,
                evidence: ["PHYSICAL_RAW_TEXT_MATCH"],
                warnings: [],
              }],
            },
          },
        };
      }
      return null;
    },
  });
  harness.runtime.start();
  await harness.waitForBridgeReady();

  const request = requestContext("paper_preview", "request-paper-physical-binding");
  request.paper_template_id = "xizheng";
  await harness.runtime.runCommand("paper_preview", request);

  assert.equal(harness.comments.created.length, 1);
  assert.equal(harness.comments.created[0].Range.Text, "目标正文段落");
  assert.equal(
    harness.apiCalls.filter((item) => item.path === "/v1/paper/bind").length,
    1,
  );
});
