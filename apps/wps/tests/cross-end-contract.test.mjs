import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

const fixture = JSON.parse(readFileSync(
  new URL("./fixtures/cross-end-contract-v1.json", import.meta.url),
  "utf8",
));

test("WPS and Reader cross-end fixture exposes the fields consumed by clients", () => {
  assert.equal(fixture.heartbeat.account_status, "active");
  assert.equal(fixture.heartbeat.device_status, "active");
  assert.ok(Number.isInteger(fixture.heartbeat.session_expires_at));
  assert.ok(Number.isInteger(fixture.heartbeat.heartbeat_interval_seconds));
  assert.equal(fixture.format_authorize.command, "apply");
  assert.equal(fixture.format_authorize.request_id, fixture.format_result.request_id);
  assert.equal(fixture.reader_progress.revision, 3);
});
