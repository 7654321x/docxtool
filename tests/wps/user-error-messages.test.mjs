import {
  USER_ERROR_MESSAGES_SOURCE,
  assert,
  test,
  vm,
} from "./support/wps-runtime-harness.mjs";


function userErrors() {
  const context = {};
  context.window = context;
  vm.runInNewContext(USER_ERROR_MESSAGES_SOURCE, context, { filename: "user-error-messages.js" });
  return context.DocxToolUserErrors;
}


test("WPS points to protected content instead of a generic failure", () => {
  const errors = userErrors();
  for (const code of ["WPS_NATIVE_PLAN_STRUCTURE_CHANGED", "WPS_NATIVE_PLAN_PROTECTED_STRUCTURE_CHANGED"]) {
    assert.match(errors.messageForCode(code), /已停止排版.*内容控件、表格.*受保护结构/);
  }
  assert.match(errors.messageForCode("WPS_PREVIEW_COMMENT_DELETE_FAILED"), /未能全部清除/);
  assert.match(errors.messageForCode("WPS_PREVIEW_COMMENT_ROLLBACK_INCOMPLETE"), /无法确认/);
});

test("WPS grid height conflicts recommend adjusting line settings or margins", () => {
  assert.equal(
    userErrors().messageForCode("WPS_NATIVE_PLAN_GRID_HEIGHT_CONFLICT"),
    "每页行数 × 网格行距超过版心高度，请调低行数或行距，或调整页边距。",
  );
});

test("WPS table plan errors distinguish unsupported structures from general in-place failures", () => {
  assert.equal(
    userErrors().messageForCode("WPS_NATIVE_PLAN_TABLE_PROPERTY_UNSUPPORTED"),
    "当前表格的结构或格式无法安全原位写入。请检查嵌套或合并单元格，或关闭相关表格选项后重试。",
  );
});

test("WPS user guidance distinguishes document prerequisites from local service failures", () => {
  const errors = userErrors();

  assert.equal(
    errors.messageForCode("WPS_ACTIVE_DOCUMENT_MISSING"),
    "当前没有打开的文档，请先打开需要处理的文档。",
  );
  assert.equal(
    errors.messageForCode("WPS_DOCUMENT_PATH_MISSING"),
    "当前文档尚未保存，请先保存后重试。",
  );
  assert.equal(
    errors.messageForCode("WPS_DOCUMENT_FORMAT_UNSUPPORTED"),
    "当前文档格式暂不支持，请另存为 DOCX 后重试。",
  );
  assert.equal(
    errors.messageForCode("WPS_DOCUMENT_OPEN_FAILED"),
    "WPS 未能重新打开文档。请先检查当前窗口有无未保存内容，必要时另存副本；确认文件仍存在且未被占用后，再安全重启 WPS。",
  );
  assert.equal(
    errors.messageForCode("WPS_LEGACY_CONVERSION_FAILED"),
    "旧格式文档转换失败，请手动另存为 DOCX 后重试。",
  );
  assert.equal(
    errors.messageForCode("WPS_FORMAT_EXPORT_FAILED"),
    "文档排版导出失败，原文未被修改，请稍后重试。",
  );
  assert.equal(
    errors.messageForCode("WPS_FORMAT_EXPORT_FAILED").includes("关闭 WPS"),
    false,
  );
  assert.equal(
    errors.messageForCode("WPS_BRIDGE_STATE_WAIT_FAILED"),
    "本地服务或操作出现异常，请稍后重试。",
  );
});


test("WPS quick style failures remain distinct from successful format profile save", () => {
  const errors = userErrors();
  assert.match(errors.messageForCode("WPS_QUICK_STYLES_DOCUMENT_PROTECTED"), /只读|保护/);
  assert.match(errors.messageForCode("WPS_QUICK_STYLES_ROLLBACK_FAILED"), /未能完整恢复/);
  assert.match(errors.messageForCode("WPS_QUICK_STYLES_SYNC_FAILED"), /格式已保存/);
});

test("WPS formatting guard explains WPS unsaved status without blaming user edits", () => {
  const errors = userErrors();
  const explanation = errors.messageForCode("WPS_DOCUMENT_CHANGED_DURING_FORMAT");
  for (const phrase of ["未保存", "不一定", "停止排版", "先检查", "保存", "docxtool-formatting", "另存", "日志"]) {
    assert.ok(explanation.includes(phrase), phrase);
  }
  assert.equal(explanation.includes("检测到新的编辑内容"), false);
  assert.equal(explanation.includes("WPS_DOCUMENT_CHANGED_DURING_FORMAT"), false);

  const recovery = errors.messageForCode("WPS_FORMAT_RECOVERY_REQUIRED");
  assert.ok(recovery.includes("先检查"));
  assert.ok(recovery.includes("另存"));
  assert.ok(recovery.includes("不要直接关闭"));
});

test("WPS Ribbon document switches have a distinct cancellation message", () => {
  const errors = userErrors();
  const message = errors.messageForCode("WPS_RIBBON_DOCUMENT_CHANGED");
  assert.match(message, /活动文档已切换/);
  assert.match(message, /操作已取消/);
  assert.doesNotMatch(message, /未保存/);
  assert.match(errors.messageForCode("WPS_RIBBON_ACTION_EXPIRED"), /重新点击/);
});


test("WPS errors distinguish identity mode, recoverable warnings and unsafe close", () => {
  const errors = userErrors();
  assert.doesNotMatch(errors.messageForCode("WPS_MACHINE_STATUS_INVALID"), /重新登录|账号/);
  assert.doesNotMatch(errors.messageForCode("SESSION_EXPIRED", {identityMode:"account"}), /重新登录/);
  for (const code of ["WPS_DOCUMENT_REOPEN_TIMEOUT","WPS_DOCUMENT_ACTIVATE_FAILED","WPS_DOCUMENT_WINDOW_ACTIVATE_FAILED"]) {
    const message = errors.messageForCode(code);
    assert.match(message, /未保存/);
    assert.match(message, /另存/);
  }
  assert.match(errors.messageForCode("WPS_TRANSACTION_RECOVERY_REQUIRED"), /保留当前文档和备份/);
  assert.match(errors.messageForCode("WPS_HOST_OUTCOME_UNKNOWN"), /结果待确认.*检查当前文档/);
  assert.match(errors.messageForCode("PAPER_TOC_FORMAT_FINALIZE_PARTIAL"), /部分目录/);
  assert.doesNotMatch(errors.messageForCode("PAPER_TOC_FORMAT_FINALIZE_PARTIAL"), /关闭 WPS/);
  assert.match(errors.messageForCode("PAPER_PROFILE_NAME_REQUIRED"), /模板名称/);
  assert.match(errors.messageForCode("WPS_LETTERHEAD_DOCUMENT_NUMBER_INVALID"), /〔2026〕1号/);
  assert.doesNotMatch(errors.messageForCode("WPS_LETTERHEAD_DOCUMENT_NUMBER_INVALID"), /顺序号号/);
  assert.doesNotMatch(errors.messageForCode("PAPER_UNKNOWN_WARNING"), /关闭 WPS/);
  assert.doesNotMatch(errors.messageForCode("WPS_FORMAT_UNKNOWN_ERROR"), /关闭 WPS/);
  for (const code of ["WPS_FORMAT_IMPORT_FAILED", "PAPER_UNKNOWN_WARNING", "WPS_PUBLIC_UNKNOWN_ERROR"]) {
    assert.doesNotMatch(errors.messageForCode(code), /日志/);
  }
});


test("WPS user guidance keeps internal error codes out of visible messages", () => {
  const errors = userErrors();
  for (const code of [
    "WPS_DOCUMENT_SAVE_CALL_FAILED",
    "WPS_FORMAT_PAGE_OUT_OF_RANGE",
    "WPS_PUBLIC_SERVER_UNAVAILABLE",
    "SESSION_EXPIRED",
    "WPS_DOCUMENT_REOPEN_TIMEOUT",
    "WPS_FORMAT_RECOVERY_REQUIRED",
  ]) {
    const message = errors.messageForCode(code);
    assert.ok(message);
    assert.equal(message.includes(code), false);
  }
});


test("native letterhead messages distinguish document changes from recovery", () => {
  const errors = userErrors();
  assert.match(errors.messageForCode("WPS_LETTERHEAD_DOCUMENT_CHANGED"), /重新打开/);
  assert.match(errors.messageForCode("WPS_LETTERHEAD_NATIVE_UNAVAILABLE"), /无法安全地原位/);
  assert.match(errors.messageForCode("WPS_LETTERHEAD_READBACK_FAILED"), /未自动保存/);
  assert.match(errors.messageForCode("WPS_LETTERHEAD_RECOVERY_REQUIRED"), /不要重复操作/);
  assert.match(errors.messageForCode("WPS_LETTERHEAD_NOT_EDITABLE"), /只读.*修订.*保护/);
});


test("production plan diagnostics do not describe ordinary formatting as a trial", () => {
  const errors = userErrors();
  for (const name of ["SECTION_STRUCTURE", "SECTION_GRID", "PARAGRAPH_PROPERTY"]) {
    assert.doesNotMatch(errors.messageForCode("WPS_NATIVE_PLAN_" + name + "_UNSUPPORTED"), /试用版/);
  }
  assert.match(errors.messageForCode("WPS_NATIVE_TEST_SAMPLE_OR_SCOPE_REQUIRED"), /试用服务/);
});
