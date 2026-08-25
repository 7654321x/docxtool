(function (global) {
  "use strict";

  const messages = Object.freeze({
    WPS_PUBLIC_SERVER_UNAVAILABLE: "服务器暂时无法连接，请检查网络后重试。",
    WPS_PUBLIC_CLIENT_BLOCKED: "客户端访问受限，请更新客户端或联系管理员。",
    WPS_PUBLIC_RESPONSE_INVALID: "服务器响应异常，请稍后重试。",
    WPS_PUBLIC_ACCOUNT_REQUIRED: "请从登录窗口登录或注册后重新打开 WPS。",
    SESSION_INVALID: "登录已失效，请重新登录。",
    SESSION_EXPIRED: "登录已失效，请重新登录。",
    INVALID_CREDENTIALS: "登录信息无效，请重新登录。",
    ACCOUNT_DISABLED: "当前账号已被停用，请联系管理员。",
    DEVICE_DISABLED: "当前设备已被停用，请联系管理员。",
    WPS_COMMAND_BUSY: "当前已有操作正在处理，请稍候。",
    WPS_HOST_NOT_READY: "WPS 主服务尚未就绪，请关闭 WPS 后重新打开。",
    WPS_REQUEST_ACK_TIMEOUT: "WPS 未能接收命令，请关闭 WPS 后重新打开。",
    WPS_HOST_CONTEXT_REPLACED: "WPS 状态已更新，请关闭 WPS 后重新打开。",
    WPS_PANEL_READY_TERMINAL_TIMEOUT: "WPS 工作区初始化超时，请关闭 WPS 后重新打开。",
    WPS_BRIDGE_RESPONSE_INVALID: "本地服务响应异常，请关闭 WPS 后重新打开。",
    WPS_ACCOUNT_PENDING_RESULT_COUNT_INVALID: "本地账号状态异常，请关闭 WPS 后重新打开。",
    WPS_ACTIVE_DOCUMENT_MISSING: "当前没有打开的文档，请先打开需要处理的文档。",
    WPS_DOCUMENT_PATH_MISSING: "当前文档尚未保存，请先保存后重试。",
    WPS_DOCUMENT_PATH_INVALID: "当前文档路径无效，请另存为 DOCX 后重试。",
    WPS_DOCUMENT_FORMAT_UNSUPPORTED: "当前文档格式暂不支持，请另存为 DOCX 后重试。",
    WPS_DOCUMENT_NOT_DOCX: "当前文档不是 DOCX，请先另存为 DOCX 后重试。",
    WPS_DOCUMENT_SAVE_UNSUPPORTED: "当前文档不支持直接保存，请另存为 DOCX 后重试。",
    WPS_DOCUMENT_SAVE_CALL_FAILED: "WPS 未能保存当前文档，请检查只读或文件占用状态后重试。",
    WPS_DOCUMENT_SAVE_TIMEOUT: "文档保存未完成，请确认保存成功后重试。",
    WPS_DOCUMENT_OPEN_UNSUPPORTED: "当前 WPS 版本不支持重新打开文档，请更新 WPS 后重试。",
    WPS_DOCUMENT_OPEN_FAILED: "WPS 未能重新打开当前文档，请确认文件仍存在且未被占用，然后关闭 WPS 重新打开。",
    WPS_DOCUMENT_REOPEN_TIMEOUT: "文档重新打开超时，请关闭 WPS 后重新打开，并确认文档可以正常打开。",
    WPS_DOCUMENT_ACTIVATE_UNSUPPORTED: "当前 WPS 版本不支持切换文档，请更新 WPS 后重试。",
    WPS_DOCUMENT_ACTIVATE_FAILED: "WPS 未能切换到当前文档，请关闭 WPS 后重新打开。",
    WPS_DOCUMENT_WINDOW_ACTIVATE_UNSUPPORTED: "当前 WPS 版本不支持激活文档窗口，请更新 WPS 后重试。",
    WPS_DOCUMENT_WINDOW_ACTIVATE_FAILED: "WPS 未能激活当前文档窗口，请关闭 WPS 后重新打开。",
    WPS_DOCUMENT_UPGRADE_FAILED: "旧格式文档转换失败，请手动另存为 DOCX 后重试。",
    WPS_LEGACY_CONVERSION_FAILED: "旧格式文档转换失败，请手动另存为 DOCX 后重试。",
    WPS_LEGACY_CONVERSION_CONTENT_MISMATCH: "转换后的文档内容校验未通过，未替换原文档；请手动另存为 DOCX 后重试。",
    WPS_LEGACY_UPGRADE_TARGET_EXISTS: "同目录已存在同名 DOCX，未覆盖任何文件。",
    WPS_FORMAT_PAGE_SPEC_INVALID: "请输入有效页码范围。",
    WPS_FORMAT_PAGE_OUT_OF_RANGE: "页码超出当前文档范围。",
    WPS_FORMAT_PAGE_API_UNAVAILABLE: "当前 WPS 版本不支持按页码排版。",
    WPS_FORMAT_EXPORT_FAILED: "文档排版导出失败，原文未被修改，请稍后重试。",
    WPS_APPLY_AUTHORIZATION_REQUIRED: "本次排版授权已失效，请重新点击一键排版。",
    WPS_APPLY_AUTHORIZATION_INVALID: "本次排版授权已失效，请重新点击一键排版。",
    WPS_APPLY_AUTHORIZATION_CONSUMED: "本次排版授权已使用，请重新点击一键排版。",
    PAPER_TEMPLATE_REQUIRED: "请选择论文排版模板。",
    PAPER_TEMPLATE_INVALID: "论文排版模板无效，请刷新模板列表后重试。",
    PAPER_TEMPLATE_NOT_FOUND: "未找到可用论文排版模板，请检查本地服务。",
    PAPER_TEMPLATE_RESPONSE_INVALID: "论文模板响应异常，请关闭 WPS 后重新打开。",
    PAPER_DOCUMENT_EMPTY: "论文文档没有可处理内容。",
    PAPER_HEADING_NOT_FOUND: "未识别到论文标题结构，请检查文档内容或选择其他模板。",
    WPS_PAPER_UI_UNAVAILABLE: "论文页面加载失败，请关闭 WPS 后重新打开。",
    PAPER_PREVIEW_FAILED: "论文格式预览失败，请检查文档后重试。",
    PAPER_APPLY_FAILED: "论文排版失败，原文未被修改，请稍后重试。",
    PAPER_FIELDS_DEFERRED_TO_WPS: "目录等字段未自动更新，请在 WPS 中手动更新目录。",
    WPS_FORMAT_RECOVERY_REQUIRED: "文档恢复未完成，请关闭 WPS 后重新打开，并检查原文档是否正常。",
    WPS_LETTERHEAD_MARK_REQUIRED: "请输入发文机关标志。",
    WPS_LETTERHEAD_DOCUMENT_NUMBER_INVALID: "发文字号格式应为：机关代字〔四位年份〕顺序号号。",
    WPS_LETTERHEAD_ALREADY_EXISTS: "当前文档已存在版头，请确认后再替换。",
    WPS_LETTERHEAD_EXISTING_AMBIGUOUS: "无法确定现有版头边界，未修改文档。",
    WPS_LETTERHEAD_MARK_TOO_LONG: "发文机关标志过长，无法在版心内排下。",
    WPS_LETTERHEAD_JOINT_SOURCE_UNSUPPORTED: "当前只支持单机关发文版头，未修改文档。"
  });

  function messageForCode(value) {
    const code = String(value || "");
    if (!code) return "";
    if (messages[code]) return messages[code];
    if (code.startsWith("WPS_PUBLIC_")) return "服务器暂时无法连接，请检查网络后重试。";
    if (code.startsWith("WPS_LETTERHEAD_")) return "版头操作失败，请关闭 WPS 后重新打开。";
    if (code.startsWith("WPS_FORMAT_")) return "本地格式服务异常，请关闭 WPS 后重新打开。";
    if (code.startsWith("WPS_READER_") || code.startsWith("READER_")) {
      return "本地阅读服务异常，请关闭 WPS 后重新打开。";
    }
    if (code.startsWith("PAPER_")) return "论文排版服务异常，请关闭 WPS 后重新打开。";
    return "本地服务异常，请关闭 WPS 后重新打开。";
  }

  global.DocxToolUserErrors = Object.freeze({ messageForCode });
})(window);
