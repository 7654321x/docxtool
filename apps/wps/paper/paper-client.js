(function (global) {
  "use strict";

  const TEMPLATE_ID_RE = /^[a-z][a-z0-9_]{1,63}$/;

  function validateTemplateId(value) {
    const templateId = String(value || "").trim();
    if (!TEMPLATE_ID_RE.test(templateId)) throw new Error("PAPER_TEMPLATE_INVALID");
    return templateId;
  }

  function normalizeTemplates(value) {
    if (!Array.isArray(value) || !value.length) throw new Error("PAPER_TEMPLATE_NOT_FOUND");
    const seen = new Set();
    return value.map((item) => {
      if (!item || typeof item !== "object") throw new Error("PAPER_TEMPLATE_RESPONSE_INVALID");
      const templateId = validateTemplateId(item.template_id);
      const name = String(item.name || templateId).trim();
      const version = String(item.version || "").trim();
      if (!name || !version || seen.has(templateId)) throw new Error("PAPER_TEMPLATE_RESPONSE_INVALID");
      seen.add(templateId);
      return { template_id: templateId, name, version };
    });
  }

  global.DocxToolPaperClient = Object.freeze({
    normalizeTemplates,
    validateTemplateId,
  });
})(window);
