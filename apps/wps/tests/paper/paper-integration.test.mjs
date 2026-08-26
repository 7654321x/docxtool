import {
  assert,
  makeHostHarness,
  makeTaskpaneHarness,
  requestContext,
  test,
} from "../support/wps-runtime-harness.mjs";


async function prepareTaskpane(harness) {
  await harness.flushAsync();
}


test("TaskPane scales the paper settings dialog within available screen bounds", async () => {
  const results = [];
  for (const screen of [
    { width: 1366, height: 768, availWidth: 1366, availHeight: 768 },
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
    assert.ok(width <= screen.availWidth - 48);
    assert.ok(height <= screen.availHeight - 48);
    results.push({ width, height });
  }
  assert.ok(results[1].width > results[0].width);
  assert.ok(results[2].width > results[1].width);
  assert.ok(results[1].height > results[0].height);
  assert.ok(results[2].height > results[1].height);
});


test("TaskPane loads paper templates and forwards the selected template for preview", async () => {
  const harness = makeTaskpaneHarness(
    { host_ready: true, status: "READY", updated_at: "1" },
    {
      paperTemplates: [
        { template_id: "science_general", name: "理工类通用", version: "1.0" },
        { template_id: "xizheng", name: "西政格式规范", version: "1.0" },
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
        { template_id: "science_general", name: "理工类通用", version: "1.0" },
        { template_id: "xizheng", name: "西政格式规范", version: "1.0" },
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
  assert.match(harness.dialogCalls[0][0], /paper\/paper-format-settings\.html\?v=7&template_id=xizheng/);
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

  assert.match(harness.elements.get("paper_warnings").textContent, /目录等字段未自动更新/);
  assert.doesNotMatch(harness.elements.get("paper_warnings").textContent, /PAPER_FIELDS/);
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
    { kind: "body", paragraph_index: 9, confidence: 0.75 },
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
  assert.ok(commentTexts.some((text) => text.includes("论文格式：结语")));
  assert.equal(commentTexts.filter((text) => text.includes("论文格式：目录")).length, 1);
  assert.ok(commentTexts.some((text) => text.includes("论文格式：目录；")));
  assert.ok(commentTexts.every((text) => !text.includes("目录一级标题")));
  assert.ok(commentTexts.every((text) => !text.includes("目录二级标题")));
  assert.ok(commentTexts.every((text) => !text.includes("目录三级标题")));
  assert.ok(commentTexts.every((text) => !text.includes("目录四级标题")));
  assert.ok(commentTexts.every((text) => !text.includes("未分类内容")));
  assert.equal(harness.runtime.getStateSnapshot().paper_preview_comment_count, 4);

  await harness.flushAsync();
  const bindingLog = harness.logs.find((item) => item.event === "paper.preview.binding.completed");
  assert.ok(bindingLog);
  assert.equal(bindingLog.details.body_node_count, 2);
  assert.equal(bindingLog.details.body_bound_count, 1);
  assert.equal(bindingLog.details.body_unresolved_count, 1);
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
