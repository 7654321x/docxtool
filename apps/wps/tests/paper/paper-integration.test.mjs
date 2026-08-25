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


test("TaskPane loads paper templates and forwards the selected template for preview", async () => {
  const harness = makeTaskpaneHarness({ host_ready: true, status: "READY", updated_at: "1" });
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
    ["/v1/paper/analyze"],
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
