(function (global) {
  "use strict";

  const messages = Object.freeze({
    WPS_PUBLIC_SERVER_UNAVAILABLE: "服务器暂时无法连接，请检查网络后重试。",
    WPS_PUBLIC_CLIENT_BLOCKED: "客户端访问受限，请更新客户端或联系管理员。",
    WPS_PUBLIC_RESPONSE_INVALID: "服务器响应异常，请稍后重试。",
    WPS_RELAY_RESPONSE_INVALID: "服务器返回的识别结果异常，请稍后重试。",
    WPS_RELAY_SERIALIZATION_FAILED: "识别结果无法处理，原文档未被修改。",
    WPS_RELAY_TOO_LARGE: "识别结果超过服务器大小限制，原文档未被修改。",
    WPS_RELAY_RATE_LIMITED: "请求过于频繁，请稍后再试。",
    WPS_COMMAND_BUSY: "当前已有操作正在处理，请稍候。",
    WPS_QUICK_STYLES_CONFIG_INVALID: "公文快捷样式配置无效，请检查格式设置后重试。",
    WPS_QUICK_STYLES_UNAVAILABLE: "当前 WPS 文档不支持修改内置快捷样式，请检查 WPS 版本。",
    WPS_QUICK_STYLES_MODULE_UNAVAILABLE: "公文快捷样式组件加载失败，请重新启动 WPS一键排版工具。",
    WPS_QUICK_STYLES_DOCUMENT_PROTECTED: "当前文档处于只读或受保护状态，快捷样式没有同步。",
    WPS_QUICK_STYLES_DOCUMENT_CHANGED: "同步时活动文档发生变化，请切回目标文档后重新打开格式设置。",
    WPS_QUICK_STYLES_WRITE_FAILED: "当前文档的快捷样式修改失败，请检查格式是否需要手动恢复。",
    WPS_QUICK_STYLES_ROLLBACK_FAILED: "快捷样式更新失败且未能完整恢复，请先检查文档样式并另存副本。",
    WPS_QUICK_STYLES_SYNC_FAILED: "格式已保存，但快捷样式同步请求失败，请稍后重试。",
    WPS_HOST_NOT_READY: "WPS 主服务尚未就绪，请关闭 WPS 后重新打开。",
    WPS_REQUEST_ACK_TIMEOUT: "WPS 未能接收命令，请关闭 WPS 后重新打开。",
    WPS_HOST_CONTEXT_REPLACED: "WPS 状态已更新，请关闭 WPS 后重新打开。",
    WPS_HOST_OUTCOME_UNKNOWN: "上次操作结果待确认。请先检查当前文档，再决定是否重试。",
    WPS_PANEL_READY_TERMINAL_TIMEOUT: "WPS 工作区初始化超时，请关闭 WPS 后重新打开。",
    WPS_BRIDGE_RESPONSE_INVALID: "本地服务响应异常，请关闭 WPS 后重新打开。",
    WPS_ACTIVE_DOCUMENT_MISSING: "当前没有打开的文档，请先打开需要处理的文档。",
    WPS_DOCUMENT_PATH_MISSING: "当前文档尚未保存，请先保存后重试。",
    WPS_DOCUMENT_PATH_INVALID: "当前文档路径无效，请另存为 DOCX 后重试。",
    WPS_DOCUMENT_FORMAT_UNSUPPORTED: "当前文档格式暂不支持，请另存为 DOCX 后重试。",
    WPS_NATIVE_BATCH_DISPLAY_UNAVAILABLE: "当前 WPS 无法按段刷新画面，未开始写入格式。",
    WPS_NATIVE_BATCH_WRITER_UNAVAILABLE: "尚未加载支持分阶段逐段排版的写入模块。请重新打开 WPS 后再试。",
    WPS_FORMAT_REPLACEMENT_RETIRED: "旧版文件替换已停用，请重新打开 WPS 后从顶部一键排版。",
    WPS_DOCUMENT_NOT_DOCX: "当前文档不是 DOCX，请先另存为 DOCX 后重试。",
    WPS_DOCUMENT_SAVE_UNSUPPORTED: "当前文档不支持直接保存，请另存为 DOCX 后重试。",
    WPS_DOCUMENT_SAVE_CALL_FAILED: "WPS 未能保存当前文档，请检查只读或文件占用状态后重试。",
    WPS_DOCUMENT_SAVE_TIMEOUT: "文档保存未完成，请确认保存成功后重试。",
    WPS_PREVIEW_SESSION_JSON_INVALID: "无法确认原预览批注的归属，未清除批注。请检查文档中的预览标记。",
    WPS_PREVIEW_COMMENT_READ_FAILED: "WPS 无法完整读取批注，已停止操作。请检查文档批注后再试。",
    WPS_PREVIEW_COMMENT_DELETE_FAILED: "预览批注未能全部清除。请检查文档后再次点击「清除预览」。",
    WPS_PREVIEW_COMMENT_DELETE_UNSUPPORTED: "当前 WPS 不支持删除该预览批注，未开始清除。",
    WPS_PREVIEW_COMMENT_ROLLBACK_INCOMPLETE: "无法确认批注操作是否完整，可能仍有预览标记。请检查当前文档的批注。",
    WPS_PREVIEW_COMMENT_METADATA_FAILED: "WPS 未能正确记录预览批注的作者，预览已停止。",
    WPS_PREVIEW_SESSION_WRITE_FAILED: "无法保存预览批注的标识，预览已停止。",
    PREVIEW_DOCUMENT_CHANGED: "预览期间切换了文档。本次预览已停止，请在目标文档重新点击。",
    WPS_READONLY_REQUIRES_SAVED_DOCUMENT: "当前文档有未保存修改。预览不会自动保存，请先自行保存后再试。",
    WPS_DOCUMENT_CHANGED_DURING_FORMAT: "WPS 提示当前文档处于未保存状态，程序已停止排版以避免覆盖内容。这不一定是你手动编辑导致的。请先检查并保存当前文档；若文件名含 docxtool-formatting，请先另存副本，再核对内容。确认保存后重新排版；未操作仍反复出现时，请反馈处理日志。",
    WPS_RIBBON_DOCUMENT_CHANGED: "活动文档已切换，功能区操作已取消。请切回目标文档后重试。",
    WPS_RIBBON_ACTION_EXPIRED: "功能区操作已失效，请重新点击对应按钮。",
    WPS_RIBBON_DIALOG_UNSUPPORTED: "当前 WPS 版本不支持中央功能窗口，请更新 WPS 后重试。",
    WPS_RIBBON_DIALOG_RESULT_INVALID: "中央功能窗口返回的数据无效，请重新点击对应按钮。",
    WPS_FORMAT_SETTINGS_SHOW_DIALOG_UNAVAILABLE: "当前 WPS 版本不支持格式设置窗口，请更新 WPS 后重试。",
    WPS_DOCUMENT_PATH_HASH_INVALID: "当前文档身份校验失败，功能区操作已取消。",
    WPS_REQUEST_SOURCE_INVALID: "WPS 操作来源无效，请重新启动 WPS一键排版工具后重试。",
    WPS_BRIDGE_COMMAND_SOURCE_INVALID: "WPS 操作来源无效，请重新启动 WPS一键排版工具后重试。",
    WPS_TRANSACTION_RECOVERY_REQUIRED: "排版结果未确认。请保留当前文档和备份。",
    WPS_DOCUMENT_OPEN_UNSUPPORTED: "当前 WPS 版本不支持重新打开文档，请更新 WPS 后重试。",
    WPS_DOCUMENT_OPEN_FAILED: "WPS 未能重新打开文档。请先检查当前窗口有无未保存内容，必要时另存副本；确认文件仍存在且未被占用后，再安全重启 WPS。",
    WPS_DOCUMENT_REOPEN_TIMEOUT: "文档重新打开超时。请先检查当前窗口是否有未保存内容，必要时另存副本，确认内容安全后再重新启动 WPS。",
    WPS_DOCUMENT_ACTIVATE_UNSUPPORTED: "当前 WPS 版本不支持切换文档，请更新 WPS 后重试。",
    WPS_DOCUMENT_ACTIVATE_FAILED: "WPS 未能切换到当前文档，请先检查其他窗口的未保存内容并另存需要保留的副本，之后再重启 WPS。",
    WPS_DOCUMENT_WINDOW_ACTIVATE_UNSUPPORTED: "当前 WPS 版本不支持激活文档窗口，请更新 WPS 后重试。",
    WPS_DOCUMENT_WINDOW_ACTIVATE_FAILED: "WPS 未能激活当前文档窗口，请先检查未保存内容，必要时另存副本，之后再重启 WPS。",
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
    PAPER_FIELDS_DEFERRED_TO_WPS: "目录等字段尚未完成自动更新，请在 WPS 中检查并手动更新目录。",
    PAPER_TOC_FORMAT_FINALIZE_PARTIAL: "论文排版已完成，但部分目录项的格式未能自动调整。请检查目录标题、缩进和页码格式，必要时手动修正。",
    PAPER_TOC_FORMAT_FINALIZE_UNRESOLVED: "论文目录部分项目未能确认格式，请打开目录核对并按需手动调整。",
    PAPER_FIELDS_SAVE_UNSUPPORTED: "WPS 未能保存更新后的目录字段，请先检查并保存文档，再核对目录。",
    PAPER_FIELDS_UPDATE_FAILED: "WPS 未能自动更新论文目录字段，请在文档中手动更新并检查结果。",
    PAPER_PROFILE_NAME_REQUIRED: "请输入模板名称。",
    PAPER_PROFILE_NAME_TOO_LONG: "模板名称不能超过 80 个字符。",
    PAPER_PROFILE_NAME_CONFLICT: "当前身份下已存在同名模板，请修改名称后重试。",
    PAPER_PROFILE_REVISION_CONFLICT: "模板已在其他窗口或操作中更新，请重新打开模板核对修改后再保存。",
    PAPER_PROFILE_SYSTEM_LOCKED: "系统内置模板不能直接删除或覆盖，请新建自定义模板。",
    PAPER_PROFILE_CONFIG_INVALID: "模板设置不符合要求，请检查修改内容后再保存。",
    PAPER_PROFILE_CHANGED: "论文模板已更新，请重新打开论文格式设置，确认模板后重试。",
    PAPER_PROFILE_REVISION_INVALID: "论文模板版本未能确认，请重新打开论文格式设置后重试。",
    PAPER_PROFILE_REQUIRED: "请先选择要使用的模板。",
    PAPER_PROFILE_NOT_FOUND: "所选模板不存在或已不可用，请刷新模板列表后重试。",
    WPS_FORMAT_RECOVERY_REQUIRED: "排版后自动恢复未完成，当前窗口可能仍有未保存内容。请先检查并另存当前文档，再核对原文档和备份；确认内容安全前不要直接关闭窗口。如无法恢复，请联系支持并提供处理日志。",
    WPS_LETTERHEAD_MARK_REQUIRED: "请输入发文机关标志。",
    WPS_LETTERHEAD_NUMBER_AGENCY_REQUIRED: "请填写机关代字，例如：京政发。",
    WPS_LETTERHEAD_NUMBER_YEAR_REQUIRED: "请填写四位年份，例如：2026。",
    WPS_LETTERHEAD_NUMBER_SEQUENCE_REQUIRED: "请填写顺序号；输入框中的示例不是已填写的内容。",
    WPS_LETTERHEAD_DOCUMENT_NUMBER_INVALID: "发文字号格式应为机关代字加四位年份及序号，例如：京政发〔2026〕1号。",
    WPS_LETTERHEAD_ALREADY_EXISTS: "当前文档已存在版头，请确认后再替换。",
    WPS_LETTERHEAD_EXISTING_AMBIGUOUS: "无法确定现有版头边界，未修改文档。",
    WPS_LETTERHEAD_MARK_TOO_LONG: "发文机关标志过长，无法在版心内排下。",
    WPS_LETTERHEAD_JOINT_SOURCE_UNSUPPORTED: "当前只支持单机关发文版头，未修改文档。",
    WPS_LETTERHEAD_DOCUMENT_CHANGED: "文档已切换或内容有变化。请重新打开「添加版头」。",
    WPS_LETTERHEAD_NATIVE_UNAVAILABLE: "当前 WPS 无法安全地原位添加版头，已停止。",
    WPS_LETTERHEAD_READBACK_FAILED: "写入后未能核对版头与文档内容。本次未自动保存。",
    WPS_LETTERHEAD_RECOVERY_REQUIRED: "未能确认版头已安全撤销。本次未自动保存，请先检查当前文档，不要重复操作。",
    WPS_LETTERHEAD_NOT_EDITABLE: "文档处于只读、修订或保护状态，不能原位添加版头。"
  });

  function messageForCode(value, options) {
    const code = String(value || "");
    if (!code) return "";
    if (messages[code]) return messages[code];
    if (code.startsWith("WPS_PUBLIC_")) return "服务器请求未能完成，请检查网络或稍后重试。";
    if (code.startsWith("WPS_LETTERHEAD_")) return "版头操作未能完成，请检查版头内容并重试；如涉及未保存文档，请先确认内容安全。";
    if (code === "WPS_NATIVE_TEST_USE_LETTERHEAD_COPY") return "试用环境中，请在专用版头验收样本上使用「添加版头」；排版验收稿不会被改动。";
    if (code === "WPS_NATIVE_TEST_SAMPLE_OR_SCOPE_REQUIRED") return "试用服务只在指定测试副本开放「预览格式」「清除预览」和「一键排版 → 全文」。请切换到指定副本后重试。";
    if (code === "WPS_NATIVE_PLAN_SECTION_STRUCTURE_UNSUPPORTED") return "当前文档有无法安全核对的页脚或分节格式，已停止。本次未自动保存或替换原文件。";
    if (code === "WPS_NATIVE_PLAN_GRID_HEIGHT_CONFLICT") return "每页行数 × 网格行距超过版心高度，请调低行数或行距，或调整页边距。";
    if (code === "WPS_NATIVE_PLAN_TABLE_PROPERTY_UNSUPPORTED") return "当前表格的结构或格式无法安全原位写入。请检查嵌套或合并单元格，或关闭相关表格选项后重试。";
    if (code === "WPS_NATIVE_PLAN_SECTION_GRID_UNSUPPORTED") return "无法在保留原绘图设置的前提下调整文本网格，已在写入前停止。";
    if (code === "WPS_NATIVE_PLAN_PARAGRAPH_PROPERTY_UNSUPPORTED") return "当前文档有一项段落格式无法原位写入，已在写入前停止。";
    if (code === "WPS_NATIVE_PROPERTY_UNAVAILABLE") return "当前 WPS 版本无法读取一项格式属性，已在写入前停止，未修改文档。";
    if (code === "WPS_NATIVE_PLAN_STRUCTURE_CHANGED" || code === "WPS_NATIVE_PLAN_PROTECTED_STRUCTURE_CHANGED") {
      return "无法保证原文档结构不变，已停止排版。请检查正文中的内容控件、表格等受保护结构。";
    }
    if (code.startsWith("WPS_PREVIEW_COMMENT_")) return "WPS 批注操作未完成，请检查当前文档的批注。";
    if (code.startsWith("WPS_NATIVE_PLAN_")) return "当前文档的排版结果无法等价原位写入，已停止，未保存或替换原文档。";
    if (code.startsWith("WPS_NATIVE_SNAPSHOT_")) return "未能获取或核验当前文档快照，排版未开始。";
    if (code.startsWith("WPS_FORMAT_")) return "格式操作未能完成，请检查当前文档和设置后重试。";
    if (code.startsWith("WPS_READER_") || code.startsWith("READER_")) {
      return "本地阅读操作未能完成，请检查所选书籍或文件后重试。";
    }
    if (code.startsWith("PAPER_")) return "论文操作未能完成，请检查模板和文档后重试。";
    return "本地服务或操作出现异常，请稍后重试。";
  }

  global.DocxToolUserErrors = Object.freeze({ messageForCode });
})(window);
