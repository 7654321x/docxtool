(function (global) {
  "use strict";

  function renderSummary(element, summary) {
    if (!element) return;
    if (!summary) {
      element.textContent = "尚未识别论文结构。";
      return;
    }
    const warnings = Array.isArray(summary.warning_codes) ? summary.warning_codes.length : 0;
    element.textContent = `模板 ${summary.template_id || "未选择"}；段落 ${summary.paragraph_count || 0}；标题 ${summary.heading_count || 0}；结构节点 ${summary.node_count || 0}；批注 ${summary.preview_comment_count || 0}${warnings ? `；提示 ${warnings} 项` : ""}`;
  }

  function renderRows(container, rows) {
    if (!container) return;
    container.replaceChildren();
    if (!Array.isArray(rows) || !rows.length) {
      const empty = document.createElement("div");
      empty.className = "paper-empty";
      empty.textContent = "完成论文预览后显示结构摘要。";
      container.appendChild(empty);
      return;
    }
    const groups = new Map();
    rows.forEach((row) => {
      const role = String(row && row.role_name || "未分类内容");
      const group = groups.get(role) || { role, count: 0, review: 0 };
      group.count += 1;
      if (row && row.review_level === "review") group.review += 1;
      groups.set(role, group);
    });
    groups.forEach((group) => {
      const item = document.createElement("div");
      item.className = "paper-row";
      item.textContent = `${group.role} ${group.count} 项${group.review ? `，待复核 ${group.review} 项` : ""}`;
      container.appendChild(item);
    });
  }

  global.DocxToolPaperUI = Object.freeze({ renderRows, renderSummary });
})(window);
