// WPS Node tests canonical entry.
//
// CI and src/apps/wps/scripts/verify.ps1 both run this single entry so the list
// of mandatory WPS Node regression tests lives in exactly one place.
// Importing a missing test file fails the run (node fails fast) — a missing
// mandatory test must never be silently skipped.

import "./host-runtime.test.mjs";
import "./native-formatter.test.mjs";
import "./native-letterhead.test.mjs";
import "./native-formatter-loader.test.mjs";
import "./quick-styles.test.mjs";
import "./taskpane-runtime.test.mjs";
import "./reader-ui.test.mjs";
import "./format-settings.test.mjs";
import "./user-error-messages.test.mjs";
import "./cross-end-contract.test.mjs";
import "./bootstrap-logging-integrity.test.mjs";
import "./paper/paper-integration.test.mjs";
import "./paper/paper-format-settings.test.mjs";
