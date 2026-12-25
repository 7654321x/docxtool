/* Compatibility bootstrap. The WPS Paper host adapter is owned by
 * this package at ./paper-format-settings-adapter.js. */
(function (root) {
  "use strict";
  if (!root.DocxToolPaperSettingsDialog && root.DocxToolPaperSettingsWpsAdapter) {
    root.DocxToolPaperSettingsDialog = root.DocxToolPaperSettingsWpsAdapter;
  }
}(globalThis));
