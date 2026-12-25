/* Compatibility bootstrap: the Paper editor implementation lives in
 * paper-format-settings-core.js. This entry only exposes the canonical API. */
(function (root) {
  "use strict";
  root.WebPaperFormatSettings = root.DocxToolPaperSettingsWebAdapter || root.DocxToolPaperSettingsCore || root.WebPaperFormatSettings || null;
}(typeof globalThis !== "undefined" ? globalThis : (typeof window !== "undefined" ? window : this)));
