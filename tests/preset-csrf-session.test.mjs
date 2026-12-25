import assert from "node:assert/strict";
import test from "node:test";
import { readFile } from "node:fs/promises";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import vm from "node:vm";

const __dirname = dirname(fileURLToPath(import.meta.url));
const root = resolve(__dirname, "..");
const formatScript = await readFile(join(root, "src", "frontend", "site", "assets", "format.js"), "utf8");

test("preset mutations ensure user session and attach CSRF token", async () => {
  const requests = [];
  let authMeCalls = 0;
  let authFailOnce = false;

  const context = {
    document: {
      addEventListener: () => {},
      querySelector: () => null,
      createElement: () => ({ remove: () => {} }),
      getElementById: () => ({
        addEventListener: () => {},
        classList: { add: () => {}, remove: () => {} },
      }),
      head: { appendChild: () => {} },
    },
    window: {},
    globalThis: {},
    fetch: async (url, init = {}) => {
      requests.push({ url: String(url), init });
      if (String(url).endsWith("/auth/me")) {
        authMeCalls++;
        if (authFailOnce) {
          authFailOnce = false;
          return { ok: false, status: 500, statusText: "Internal Error", json: async () => ({}) };
        }
        return {
          ok: true,
          status: 200,
          json: async () => ({
            code: "OK",
            data: { authenticated: true, user: { username: "alice" }, csrf_token: "csrf_token_123" },
          }),
        };
      }
      return { ok: true, status: 200, json: async () => ({ code: "OK", data: {} }) };
    },
  };
  context.window = context;
  context.globalThis = context;

  vm.runInNewContext(formatScript.replace("bootstrap();", ""), context);

  assert.equal(authMeCalls, 0);

  await context.requestJson("/presets", { method: "POST", body: JSON.stringify({ name: "test" }) });
  assert.equal(authMeCalls, 1);
  const postReq = requests.find((r) => r.url.endsWith("/presets") && r.init.method === "POST");
  assert.equal(postReq.init.headers["X-CSRF-Token"], "csrf_token_123");

  await context.requestJson("/presets/123", { method: "PUT", body: JSON.stringify({ name: "updated" }) });
  assert.equal(authMeCalls, 1);

  authFailOnce = true;
  const freshContext = {
    ...context,
    fetch: async (url, init = {}) => {
      requests.push({ url: String(url), init });
      if (String(url).endsWith("/auth/me")) {
        authMeCalls++;
        if (authFailOnce) {
          authFailOnce = false;
          return { ok: false, status: 500, statusText: "Fail", json: async () => ({}) };
        }
        return {
          ok: true,
          status: 200,
          json: async () => ({
            code: "OK",
            data: { authenticated: true, user: { username: "bob" }, csrf_token: "csrf_token_456" },
          }),
        };
      }
      return { ok: true, status: 200, json: async () => ({ code: "OK", data: {} }) };
    },
  };
  freshContext.window = freshContext;
  freshContext.globalThis = freshContext;
  vm.runInNewContext(formatScript.replace("bootstrap();", ""), freshContext);

  await assert.rejects(async () => {
    await freshContext.ensureUserSessionReady();
  });

  await freshContext.requestJson("/presets/456", { method: "DELETE" });
  const deleteReq = requests.find((r) => r.url.endsWith("/presets/456") && r.init.method === "DELETE");
  assert.equal(deleteReq.init.headers["X-CSRF-Token"], "csrf_token_456");
});
