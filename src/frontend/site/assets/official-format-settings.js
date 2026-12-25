/* Compatibility bootstrap: the Official editor implementation lives in
 * official-format-settings-core.js. */
(function (root) {
  "use strict";
  if (root) {
    root.OfficialFormatSettings = root.DocxToolOfficialSettingsCore || root.OfficialFormatSettings || null;
  }
}(typeof globalThis !== "undefined" ? globalThis : (typeof window !== "undefined" ? window : this)));
