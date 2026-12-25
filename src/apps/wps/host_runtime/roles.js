(function () {
  "use strict";
  // Domain-label display only; no WPS objects or Host Range access.
  const roleNames = {
    title: "主标题", main_title: "主标题",
    title_cont: "主标题续行", title_continuation: "主标题续行",
    dispatch_number: "发文字号",
    heading1: "一级标题", heading2: "二级标题", heading3: "三级标题", heading4: "四级标题",
    body: "正文", addressing: "主送对象", recipient: "主送对象",
    responsibility_line: "责任单位", key_value: "通用键值行", key_value_line: "通用键值行",
    meeting_meta: "会议信息", meeting_title_meta: "会议标题信息",
    meeting_occasion: "会议地点", location_line: "会议地点",
    date_line: "日期", author_line: "作者", role_name: "职务姓名",
    title2: "正文标题", glossary_title: "名词解释标题", glossary_item: "名词解释条目",
    sign_org: "落款单位", signature_org: "落款单位",
    sign_date: "落款日期", signature_date: "落款日期",
    note: "来源或注释", source_note: "来源或注释",
    embedded_document_title: "内嵌文档标题",
    attachment_note: "附件说明", attachment_note_item: "附件说明续项",
    attachment_title: "附件正文标题", attachment_page_mark: "附件正文标记", attachment_body: "附件正文",
    list: "列表", list_item: "列表项", quote: "引文", annotation: "注释", closing: "结束语",
    number: "数字", letter: "字母", page_number: "页码", superscript: "上标",
    __table__: "表格", __image__: "图片", __letterhead__: "版头",
    __object_caption__: "对象题注", caption: "对象题注", unknown: "未知格式"
  };
  function displayRole(item) {
    if (item && item.domain === "paper" && item.role_name) return String(item.role_name);
    // The WPS adapter may clarify a generic date adjacent to a signature
    // as a signing date. Keep the SDK's original type and binding untouched.
    const displayType = item.type_id === "date_line" && item.format_role === "sign_date"
      ? "sign_date" : item.type_id;
    const role = roleNames[displayType] || "未知格式";
    return item.inline_body ? `${role}+行内正文` : role;
  }

  window.DocxToolHostRoles = Object.freeze({ displayRole });
})();
