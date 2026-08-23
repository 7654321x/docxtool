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
    "WPS 未能重新打开当前文档，请确认文件仍存在且未被占用，然后关闭 WPS 重新打开。",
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
    "本地服务异常，请关闭 WPS 后重新打开。",
  );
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
