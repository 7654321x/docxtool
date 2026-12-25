(function () {
  "use strict";
  const MODE_ORDER = ["format", "paper", "reader"];
  function normalizeModeVisibility(value) {
    const source = value && typeof value === "object" ? value : {};
    const normalized = {
      format: source.format === undefined ? true : source.format === true,
      paper: source.paper === true,
      reader: source.reader === true,
    };
    if (!MODE_ORDER.some((mode) => normalized[mode])) normalized.format = true;
    return normalized;
  }

  window.DocxToolTaskpaneModes = Object.freeze({
    MODE_ORDER: Object.freeze(MODE_ORDER),
    normalizeModeVisibility
  });
})();
