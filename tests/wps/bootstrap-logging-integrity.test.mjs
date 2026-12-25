import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import vm from "node:vm";
import { test } from "node:test";

const source = readFileSync("src/apps/wps/js/bootstrap-log.js", "utf8");

function boot(fetchImpl = async () => ({ ok: true })) {
  const printed = [];
  const window = {
    DocxToolBootstrapId: "bootstrap-demo",
    DocxToolWpsConfig: {
      controlBaseUrl: "http://127.0.0.1:9900",
      sessionToken: "private-secret"
    }
  };
  const console = {
    log: (...args) => printed.push(args),
    error: (...args) => printed.push(args),
    warn: (...args) => printed.push(args)
  };
  const sandbox = { window, fetch: fetchImpl, console, Set, JSON, Object, String };
  vm.runInNewContext(source, sandbox, { filename: "bootstrap-log.js" });
  return { window, printed };
}

test("early WPS logs are Chinese-first and keep all actual steps", () => {
  const { window, printed } = boot();
  for (let i = 0; i < 240; i++) {
    window.DocxToolEarlyLog("DEBUG", "bootstrap", "bootstrap.step." + i, "启动步骤完成", { stage: "start" });
  }
  assert.equal(window.DocxToolEarlyLogQueue.length, 241);
  assert.match(printed[0][0], /^【WPS 启动】早期日志脚本已加载 \| \[WPS\]\[bootstrap\]/);
  assert.match(printed.at(-1)[0], /^【WPS 启动】启动步骤完成 \| \[WPS\]\[bootstrap\] bootstrap.step.239/);
  assert.ok(printed.every(([line]) => !line.includes("private-secret")));
});

test("bootstrap logs expose the loaded host script revision without private fields", () => {
  const { window } = boot();
  window.DocxToolEarlyLog("INFO", "bootstrap", "bootstrap.host_runtime.loaded", "宿主脚本已加载",
    { page_version: "56", document_name: "private.docx" });
  const entry = window.DocxToolEarlyLogQueue.at(-1);
  assert.equal(entry.details.page_version, "56");
  assert.equal(entry.details.document_name, undefined);
});

test("flush retains all unsent records after a failed delivery", async () => {
  let count = 0;
  const delivered = [];
  const { window } = boot(async (_url, options) => {
    count++;
    if (count === 2) return { ok: false };
    delivered.push(JSON.parse(options.body).event);
    return { ok: true };
  });
  window.DocxToolEarlyLog("INFO", "bootstrap", "bootstrap.second", "第二条启动日志", {});
  window.DocxToolEarlyLog("INFO", "bootstrap", "bootstrap.third", "第三条启动日志", {});
  assert.equal(window.DocxToolEarlyLogQueue.length, 3);
  await assert.rejects(window.DocxToolFlushEarlyLogs(), /WPS_BOOTSTRAP_LOG_FLUSH_FAILED/);
  assert.equal(window.DocxToolEarlyLogQueue.length, 2);
  assert.equal(window.DocxToolEarlyLogQueue[0].event, "bootstrap.second");

  // Resume the same queue; the fake transport fails only on attempt two.
  count = 2;
  // The second attempt receives a success for both remaining events.
  const flushed = await window.DocxToolFlushEarlyLogs();
  assert.equal(flushed, 2);
  assert.equal(window.DocxToolEarlyLogQueue.length, 0);
  assert.equal(delivered.length, 3);
});

const taskpaneHtml = readFileSync("src/apps/wps/taskpane.html", "utf8");
const taskpaneBootstrapSource = [...taskpaneHtml.matchAll(/<script>([\s\S]*?)<\/script>/g)].at(-1)?.[1];
const ribbonHtml = readFileSync("src/apps/wps/ribbon-action.html", "utf8");
const ribbonBootstrapSource = [...ribbonHtml.matchAll(/<script>([\s\S]*?)<\/script>/g)].at(-1)?.[1];

async function settlePage() {
  await new Promise((resolve) => setImmediate(resolve));
  await new Promise((resolve) => setImmediate(resolve));
}

function makeTaskpanePage({ configOk = true, failScript = "" } = {}) {
  const posts = [];
  const printed = [];
  const elements = new Map(["status", "message", "error"].map((id) => [id, { dataset: {}, textContent: "" }]));
  const window = {};
  const console = {
    log: (...args) => printed.push(args),
    warn: (...args) => printed.push(args),
    error: (...args) => printed.push(args),
  };
  let context;
  const document = {
    createElement() { return { src: "", onload: null, onerror: null }; },
    getElementById(id) { return elements.get(id); },
    body: {
      appendChild(script) {
        if (script.src.includes("bootstrap-log.js")) {
          vm.runInContext(source, context, { filename: "bootstrap-log.js" });
        }
        if (failScript && script.src.includes(failScript)) script.onerror();
        else script.onload();
      },
    },
  };
  const fetch = async (url, options = {}) => {
    const target = String(url);
    if (target.includes("/runtime/config")) {
      return configOk
        ? { ok: true, json: async () => ({ controlBaseUrl: "http://127.0.0.1:9900", sessionToken: "private-secret" }) }
        : { ok: false, status: 503 };
    }
    if (target.endsWith("/v1/log")) {
      posts.push(JSON.parse(options.body));
      return { ok: true, status: 200 };
    }
    throw new Error("unexpected test request");
  };
  context = vm.createContext({ window, document, fetch, console, Set, JSON, Object, String, Promise, Error });
  return { context, window, elements, posts, printed };
}

test("TaskPane bootstrap records a safe event when runtime configuration is unavailable", async () => {
  assert.ok(taskpaneBootstrapSource);
  const page = makeTaskpanePage({ configOk: false });
  vm.runInContext(taskpaneBootstrapSource, page.context, { filename: "taskpane-inline.js" });
  await settlePage();

  const failure = page.window.DocxToolEarlyLogQueue.find((entry) => entry.event === "bootstrap.taskpane.failed");
  assert.ok(failure);
  assert.equal(failure.details.stage, "runtime_config");
  assert.equal(failure.details.error_code, "WPS_RUNTIME_CONFIG_LOAD_FAILED");
  assert.equal(failure.details.error_type, "Error");
  assert.equal(page.elements.get("status").dataset.status, "ERROR");
  assert.equal(page.posts.length, 0);
  assert.doesNotMatch(JSON.stringify(page.window.DocxToolEarlyLogQueue), /private-secret|runtime\/config/);
});

test("TaskPane bootstrap flushes the failure stage when a child script cannot load", async () => {
  const page = makeTaskpanePage({ failScript: "user-error-messages.js" });
  vm.runInContext(taskpaneBootstrapSource, page.context, { filename: "taskpane-inline.js" });
  await settlePage();

  const failure = page.posts.find((entry) => entry.event === "bootstrap.taskpane.failed");
  assert.ok(failure);
  assert.equal(failure.details.stage, "user_error_messages");
  assert.equal(failure.details.error_code, "WPS_TASKPANE_SCRIPT_LOAD_FAILED");
  assert.equal(failure.details.error_type, "Error");
  assert.equal(page.window.DocxToolEarlyLogQueue.length, 0);
  assert.doesNotMatch(JSON.stringify(page.posts), /private-secret|runtime\/config|private script path/);
});

function makeRibbonPage(search, letterhead) {
  const commands = [];
  const posts = [];
  const printed = [];
  const listeners = new Map();
  const nodes = new Map();
  const window = { close() {} };
  const console = {
    log: (...args) => printed.push(args),
    warn: (...args) => printed.push(args),
    error: (...args) => printed.push(args),
  };
  const node = (id) => {
    if (!nodes.has(id)) {
      nodes.set(id, {
        id, textContent: "", value: "", hidden: false, disabled: false, checked: false, dataset: {},
        addEventListener(event, callback) { listeners.set(`${id}:${event}`, callback); },
        focus() {},
      });
    }
    return nodes.get(id);
  };
  const document = {
    getElementById: node,
    querySelector(selector) { return selector.includes("scope") ? { value: "whole" } : null; },
    querySelectorAll() { return []; },
  };
  node("confirm");
  node("sample_letterhead");
  const fetch = async (url, options = {}) => {
    const target = String(url);
    if (target === "./runtime/config") {
      return { ok: true, json: async () => ({ controlBaseUrl: "http://127.0.0.1:9900", sessionToken: "private-secret" }) };
    }
    if (target.endsWith("/v1/log")) {
      posts.push(JSON.parse(options.body));
      return { ok: true, status: 200 };
    }
    if (target.endsWith("/v1/bridge/command")) {
      commands.push(JSON.parse(options.body));
      return { ok: true, json: async () => ({ ok: true }) };
    }
    if (target.endsWith("/v1/format/profiles/active")) {
      if (letterhead) {
        return { ok: true, json: async () => ({ ok: true, data: { active_profile: { format_config: { letterhead } } } }) };
      }
      return { ok: false, json: async () => ({ ok: false, error_code: "WPS_FORMAT_PROFILE_READ_FAILED" }) };
    }
    throw new Error("unexpected test request");
  };
  const context = vm.createContext({
    window, document, location: { search }, URLSearchParams, fetch, console, Set, JSON, Object, String,
    Promise, Error, Number, Array, Date, Boolean, DocxToolUserErrors: { messageForCode: () => "操作失败" },
  });
  vm.runInContext(source, context, { filename: "bootstrap-log.js" });
  vm.runInContext(ribbonBootstrapSource, context, { filename: "ribbon-action-inline.js" });
  return { context, window, nodes, listeners, posts, printed, commands };
}

test("Ribbon letterhead dialog fails closed and logs invalid inspection data", async () => {
  assert.ok(ribbonBootstrapSource);
  const page = makeRibbonPage("?action=add_letterhead&inspection=%7Bbad");
  await settlePage();

  assert.equal(page.nodes.get("confirm").disabled, true);
  assert.equal(page.nodes.get("sample_letterhead").disabled, true);
  assert.match(page.nodes.get("inspection_status").textContent, /版头检查结果无效/);
  const failure = page.posts.find((entry) => entry.event === "ribbon.letterhead.inspection.failed");
  assert.ok(failure);
  assert.equal(failure.details.stage, "inspection");
  assert.equal(failure.details.error_code, "WPS_RIBBON_INSPECTION_INVALID");
  assert.equal(failure.details.error_type, "SyntaxError");
  assert.doesNotMatch(JSON.stringify(page.posts), /private-secret|%7Bbad|inspection=/);
});

test("Ribbon accepts the valid no-letterhead inspection result with null fields", async () => {
  const inspection = encodeURIComponent(JSON.stringify({ status: "none", exists: false, replaceable: false, fields: null }));
  const page = makeRibbonPage(`?action=add_letterhead&inspection=${inspection}`);
  await settlePage();

  assert.equal(page.nodes.get("confirm").disabled, false);
  assert.match(page.nodes.get("inspection_status").textContent, /未检测到版头/);
  assert.equal(page.posts.some((entry) => entry.event === "ribbon.letterhead.inspection.failed"), false);
});

const singleLetterhead = {
  enabled: true, issuance_mode: "single", document_direction: "upward", mark_display_mode: "agency_with_document",
  agencies: [{ name: "模板机关" }], document_number: { agency_code: "模板", year: 2026, sequence: 2 },
  signers: [{ name: "签发人甲" }], separator_style: "star",
};
const letterheadSearch = (inspection = { status: "none", exists: false, replaceable: false, fields: null }) =>
  "?action=add_letterhead&request_id=ribbon-test&host_generation=1&host_context_id=host-context&document_path_hash="
    + "a".repeat(64) + "&inspection=" + encodeURIComponent(JSON.stringify(inspection));

test("Ribbon prefills a single agency from the active profile and only submits on confirmation", async () => {
  const page = makeRibbonPage(letterheadSearch(), singleLetterhead);
  await settlePage();
  assert.equal(page.nodes.get("mark_text").value, "模板机关文件");
  assert.equal(page.nodes.get("agency").value, "模板");
  assert.equal(page.nodes.get("year").value, "2026");
  assert.equal(page.nodes.get("sequence").value, "2");
  assert.equal(page.nodes.get("signer").value, "签发人甲");
  assert.equal(page.nodes.get("separator_style").value, "star");
  assert.equal(page.commands.length, 0);
  page.nodes.get("mark_text").value = "调整机关文件";
  page.listeners.get("form:submit")({ preventDefault() {} });
  await settlePage();
  assert.equal(page.commands.length, 1);
  assert.deepEqual(page.commands[0].letterhead, {
    mark_text: "调整机关文件", document_number: "模板〔2026〕2号", signer: "签发人甲",
    separator_style: "star", replace_existing: false,
  });
  assert.doesNotMatch(JSON.stringify(page.posts), /模板机关|签发人甲|private-secret/);
});

test("Ribbon ignores stale upward signers for downward and parallel letters, but honors manual edits", async () => {
  for (const direction of ["downward", "parallel"]) {
    const page = makeRibbonPage(letterheadSearch(), { ...singleLetterhead, document_direction: direction });
    await settlePage();
    assert.equal(page.nodes.get("signer").value, "");
    if (direction === "parallel") page.nodes.get("signer").value = "另填签发人";
    page.listeners.get("form:submit")({ preventDefault() {} });
    await settlePage();
    assert.equal(page.commands[0].letterhead.signer, direction === "parallel" ? "另填签发人" : "");
  }
});

test("Ribbon prefill does not replace existing inspection, manual edits or joint defaults", async () => {
  const existing = makeRibbonPage(letterheadSearch({
    exists: true, replaceable: true, fields: { mark_text: "文档已有", document_number: "现〔2026〕1号" },
  }), singleLetterhead);
  const typed = makeRibbonPage(letterheadSearch(), singleLetterhead);
  typed.nodes.get("mark_text").value = "手动输入";
  typed.listeners.get("letterhead_fields:input")?.();
  const joint = makeRibbonPage(letterheadSearch(), { ...singleLetterhead, issuance_mode: "joint" });
  const disabled = makeRibbonPage(letterheadSearch(), { ...singleLetterhead, enabled: false });
  const plain = makeRibbonPage(letterheadSearch(), { ...singleLetterhead, mark_display_mode: "agency_only" });
  await settlePage();
  assert.equal(existing.nodes.get("mark_text").value, "文档已有");
  assert.equal(existing.nodes.get("agency").value, "现");
  assert.equal(existing.nodes.get("replace_wrap").hidden, false);
  assert.equal(typed.nodes.get("mark_text").value, "手动输入");
  assert.equal(typed.nodes.get("agency").value, "");
  assert.equal(plain.nodes.get("mark_text").value, "模板机关");
  assert.equal(disabled.nodes.get("mark_text").value, "");
  assert.equal(joint.nodes.get("mark_text").value, "");
  assert.match(joint.nodes.get("inspection_status").textContent, /联合发文/);
  for (const page of [existing, typed, joint, disabled, plain]) assert.equal(page.commands.length, 0);
});

test("Ribbon submit failure records its stage without request or document data", async () => {
  const page = makeRibbonPage("?action=apply&request_id=ribbon-test&host_generation=1&host_context_id=host-context&document_path_hash=" + "a".repeat(64));
  const submit = page.listeners.get("form:submit");
  assert.equal(typeof submit, "function");
  submit({ preventDefault() {} });
  await settlePage();

  const failure = page.posts.find((entry) => entry.event === "ribbon.action.submit.failed");
  assert.ok(failure);
  assert.equal(failure.details.stage, "format_profile");
  assert.equal(failure.details.error_code, "WPS_FORMAT_PROFILE_READ_FAILED");
  assert.equal(failure.details.error_type, "Error");
  assert.doesNotMatch(JSON.stringify(page.posts), /private-secret|ribbon-test|host-context|a{20}/);
});
