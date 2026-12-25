import assert from "node:assert/strict";
import { mkdtemp, readFile, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { after, test } from "node:test";

const __dirname = dirname(fileURLToPath(import.meta.url));
const root = resolve(__dirname, "..");
const workerSource = await readFile(join(root, "src", "frontend", "site", "_worker.js"), "utf8");
const tempDir = await mkdtemp(join(tmpdir(), "docxtool-worker-"));
const workerModulePath = join(tempDir, "worker.mjs");

await writeFile(
  workerModulePath,
  `${workerSource}
export { backendPath, filterCookieHeader, isAdminProxyPath, isApiPath, methodAllowed, shouldProxyPath };
`,
  "utf8",
);

const worker = await import(pathToFileURL(workerModulePath).href);

after(async () => {
  await rm(tempDir, { force: true, recursive: true });
});

async function callWorker(pathname, options = {}) {
  const fetchCalls = [];
  const assetsCalls = [];
  const originalFetch = globalThis.fetch;
  const method = options.method || "GET";
  const requestInit = {
    headers: options.headers || {},
    method,
  };

  if (options.body !== undefined && method !== "GET" && method !== "HEAD") {
    requestInit.body = options.body;
  }

  const env = {
    ASSETS: {
      fetch: async (request) => {
        assetsCalls.push(request);
        if (options.assetsError) throw options.assetsError;
        return new Response(`asset:${new URL(request.url).pathname}`, { status: 203 });
      },
    },
    BACKEND_BASE_URL: "https://backend.example",
    PROXY_SECRET: "worker-secret",
    ...options.env,
  };

  globalThis.fetch = async (target, init) => {
    fetchCalls.push({ init, target: String(target) });
    if (options.fetchError) throw options.fetchError;
    return new Response("proxied", { headers: options.backendHeaders || {}, status: 209 });
  };

  try {
    const request = new Request(`https://front.example${pathname}`, requestInit);
    if (options.cf !== undefined) {
      Object.defineProperty(request, "cf", { configurable: true, value: options.cf });
    }
    const response = await worker.default.fetch(request, env);
    return { assetsCalls, fetchCalls, response };
  } finally {
    globalThis.fetch = originalFetch;
  }
}

async function responseJson(response) {
  return JSON.parse(await response.text());
}

test("path helpers only proxy api and allow-listed admin routes", () => {
  assert.equal(worker.shouldProxyPath("/api/upload"), true);
  assert.equal(worker.shouldProxyPath("/api/paper/templates"), true);
  assert.equal(worker.shouldProxyPath("/api/unknown"), true);
  assert.equal(worker.shouldProxyPath("/monitor"), true);
  assert.equal(worker.shouldProxyPath("/log/task-id"), true);
  assert.equal(worker.shouldProxyPath("/admin"), true);
  assert.equal(worker.shouldProxyPath("/admin/growth"), true);
  assert.equal(worker.shouldProxyPath("/admin/growth-extra"), false);
  assert.equal(worker.shouldProxyPath("/admin/system"), true);
  assert.equal(worker.shouldProxyPath("/admin/system-extra"), false);
  assert.equal(worker.methodAllowed("/admin/system", "GET"), true);
  assert.equal(worker.methodAllowed("/admin/system", "POST"), false);
  assert.equal(worker.shouldProxyPath("/admin/web/tasks"), true);
  assert.equal(worker.shouldProxyPath("/admin/wps/users/wusr_1"), true);
  assert.equal(worker.shouldProxyPath("/admin/wps/users/wusr_1/password"), true);
  assert.equal(worker.shouldProxyPath("/admin/wps/users/wusr_1/notifications"), true);
  assert.equal(worker.shouldProxyPath("/admin/wps/users/wusr_1/unexpected"), false);
  assert.equal(worker.shouldProxyPath("/wps-api/v1/auth/me"), true);
  assert.equal(worker.shouldProxyPath("/wps-api/v1/device/session"), true);
  assert.equal(worker.shouldProxyPath("/wps-api/v1/device/identify"), true);
  assert.equal(worker.shouldProxyPath("/admin/wps/machines"), true);
  assert.equal(worker.shouldProxyPath("/wps-api/v1/unknown"), false);
  assert.equal(worker.shouldProxyPath("/monitor-evil"), false);
  assert.equal(worker.shouldProxyPath("/apiary"), false);
  assert.equal(worker.shouldProxyPath("/unknown"), false);

  assert.equal(worker.backendPath("/api/upload"), "/upload");
  assert.equal(worker.backendPath("/api/paper/templates"), "/paper/templates");
  assert.equal(worker.backendPath("/api/status/abc"), "/status/abc");
  assert.equal(worker.backendPath("/api/v2/status/abc"), "/v2/status/abc");
  assert.equal(worker.backendPath("/api/download/abc"), "/download/abc");
  assert.equal(worker.backendPath("/api/admin/session"), "/admin/session");
  assert.equal(worker.backendPath("/monitor"), "/monitor");
  assert.equal(worker.backendPath("/admin/growth"), "/admin/growth");
  assert.equal(worker.backendPath("/admin/system"), "/admin/system");
  assert.equal(worker.backendPath("/log/task-id"), "/log/task-id");
  assert.equal(worker.backendPath("/admin/wps/users/wusr_1"), "/admin/wps/users/wusr_1");
  assert.equal(worker.backendPath("/wps-api/v1/auth/me"), "/wps-api/v1/auth/me");
  assert.equal(worker.backendPath("/wps-api/v1/device/session"), "/wps-api/v1/device/session");
  assert.equal(worker.backendPath("/wps-api/v1/device/identify"), "/wps-api/v1/device/identify");
  assert.equal(worker.backendPath("/admin/wps/machines"), "/admin/wps/machines");
  assert.equal(worker.backendPath("/api/unknown"), "");
});

test("v2 task status proxies GET with long-poll query and rejects other methods", async () => {
  const path = "/api/v2/status/task-id?wait_ms=5000&known_status=queued&known_phase=queued";
  const proxied = await callWorker(path);
  assert.equal(proxied.response.status, 209);
  assert.equal(proxied.fetchCalls.length, 1);
  assert.equal(proxied.fetchCalls[0].target, "https://backend.example/v2/status/task-id?wait_ms=5000&known_status=queued&known_phase=queued");
  assert.equal(proxied.fetchCalls[0].init.method, "GET");
  assert.equal(proxied.assetsCalls.length, 0);

  for (const method of ["HEAD", "POST", "PUT", "DELETE"]) {
    const rejected = await callWorker(path, { method });
    assert.equal(rejected.response.status, 405);
    assert.equal(rejected.fetchCalls.length, 0);
    assert.equal(rejected.assetsCalls.length, 0);
  }
});

test("api upload proxies PUT and rejects other methods", async () => {
  const proxied = await callWorker("/api/upload?x=1", { body: "docx-bytes", method: "PUT", headers: { "X-DocxTool-Web-Device-ID": "device_1234567890" } });

  assert.equal(proxied.response.status, 209);
  assert.equal(proxied.fetchCalls.length, 1);
  assert.equal(proxied.fetchCalls[0].target, "https://backend.example/upload?x=1");
  assert.equal(proxied.fetchCalls[0].init.method, "PUT");
  assert.equal(proxied.fetchCalls[0].init.headers.get("X-DocxTool-Web-Device-ID"), "device_1234567890");

  const rejected = await callWorker("/api/upload", { method: "GET" });
  assert.equal(rejected.response.status, 405);
  assert.deepEqual(await responseJson(rejected.response), {
    code: "METHOD_NOT_ALLOWED",
    error: "Method not allowed",
  });
  assert.equal(rejected.fetchCalls.length, 0);
});

test("WPS recognition relay proxies POST through the protected gateway", async () => {
  const path = "/wps-api/v1/recognition/relay";
  const result = await callWorker(path, { method: "POST", body: '{"result":"synthetic"}' });
  assert.equal(result.response.status, 209);
  assert.equal(result.fetchCalls[0].target, `https://backend.example${path}`);
  assert.equal(result.fetchCalls[0].init.headers.get("X-Proxy-Secret"), "worker-secret");
  assert.equal(await new Response(result.fetchCalls[0].init.body).text(), '{"result":"synthetic"}');
  const rejected = await callWorker(path);
  assert.equal(rejected.response.status, 405);
  assert.equal(rejected.fetchCalls.length, 0);
});

test("WPS machine results and diagnostics proxy POST through the protected gateway", async () => {
  for (const endpoint of ["format-result", "format-diagnostic"]) {
    const path = `/wps-api/v1/machine/${endpoint}`;
    const result = await callWorker(path, { method: "POST", body: '{"request_id":"test"}' });
    assert.equal(result.response.status, 209);
    assert.equal(result.fetchCalls[0].target, `https://backend.example${path}`);
    assert.equal(result.fetchCalls[0].init.headers.get("X-Proxy-Secret"), "worker-secret");
    const rejected = await callWorker(path);
    assert.equal(rejected.response.status, 405);
    assert.equal(rejected.fetchCalls.length, 0);
  }
});

test("anonymous visits proxy only POST and preserve origin without a user cookie", async () => {
  const body = JSON.stringify({ path: "/format" });
  const result = await callWorker("/api/page-visit", {
    method: "POST", body,
    headers: { "Content-Type": "application/json", Origin: "https://front.example" },
  });

  assert.equal(result.response.status, 209);
  assert.equal(result.assetsCalls.length, 0);
  assert.equal(result.fetchCalls[0].target, "https://backend.example/page-visit");
  const request = result.fetchCalls[0].init;
  const headers = new Headers(request.headers);
  assert.equal(request.method, "POST");
  assert.equal(headers.get("Origin"), "https://front.example");
  assert.equal(headers.get("X-Proxy-Secret"), "worker-secret");
  assert.equal(headers.has("Cookie"), false);
  assert.equal(await new Response(request.body).text(), body);

  for (const method of ["GET", "HEAD", "PUT", "DELETE"]) {
    const rejected = await callWorker("/api/page-visit", { method });
    assert.equal(rejected.response.status, 405);
    assert.equal(rejected.fetchCalls.length, 0);
    assert.equal(rejected.assetsCalls.length, 0);
  }
});

test("paper template catalog proxies GET through the same API gateway", async () => {
  const result = await callWorker("/api/paper/templates");

  assert.equal(result.response.status, 209);
  assert.equal(result.fetchCalls.length, 1);
  assert.equal(result.fetchCalls[0].target, "https://backend.example/paper/templates");
  assert.equal(result.fetchCalls[0].init.method, "GET");

  const rejected = await callWorker("/api/paper/templates", { method: "POST", body: "{}" });
  assert.equal(rejected.response.status, 405);
  assert.equal(rejected.fetchCalls.length, 0);
});

test("admin and log routes proxy with strict method rules", async () => {
  const routes = [
    ["/monitor", "GET", "/monitor"],
    ["/stats", "GET", "/stats"],
    ["/ip", "GET", "/ip"],
    ["/admin/login", "GET", "/admin/login"],
    ["/admin/login", "POST", "/admin/login"],
    ["/admin/logout", "POST", "/admin/logout"],
    ["/admin/session", "GET", "/admin/session"],
    ["/admin", "GET", "/admin"],
    ["/admin/growth?range=7d&sort=date&order=desc", "GET", "/admin/growth?range=7d&sort=date&order=desc"],
    ["/admin/web/tasks", "GET", "/admin/web/tasks"],
    ["/admin/wps", "GET", "/admin/wps"],
    ["/admin/wps/users/wusr_1", "GET", "/admin/wps/users/wusr_1"],
    ["/admin/wps/users/wusr_1/status", "POST", "/admin/wps/users/wusr_1/status"],
    ["/admin/wps/users/wusr_1/password", "POST", "/admin/wps/users/wusr_1/password"],
    ["/admin/wps/users/wusr_1/notifications", "POST", "/admin/wps/users/wusr_1/notifications"],
    ["/admin/wps/users/wusr_1/delete", "POST", "/admin/wps/users/wusr_1/delete"],
    ["/admin/wps/devices/wdev_1/status", "POST", "/admin/wps/devices/wdev_1/status"],
    ["/ban?ip=203.0.113.10", "POST", "/ban?ip=203.0.113.10"],
    ["/unban?ip=203.0.113.10", "POST", "/unban?ip=203.0.113.10"],
    ["/limit", "POST", "/limit"],
    ["/cleanup", "POST", "/cleanup"],
    ["/log/task-id", "GET", "/log/task-id"],
  ];

  for (const [pathname, method, targetPath] of routes) {
    const result = await callWorker(pathname, { method });
    assert.equal(result.response.status, 209, `${method} ${pathname}`);
    assert.equal(result.fetchCalls[0].target, `https://backend.example${targetPath}`);
  }

  const rejected = await callWorker("/ban?ip=203.0.113.10", { method: "GET" });
  assert.equal(rejected.response.status, 405);
  assert.equal(rejected.fetchCalls.length, 0);

  const wrongMethod = await callWorker("/admin/wps/users/wusr_1/status", { method: "GET" });
  assert.equal(wrongMethod.response.status, 405);
  assert.equal(wrongMethod.fetchCalls.length, 0);
});

test("growth GET proxies query and admin session while rejecting non-read methods", async () => {
  const path = "/admin/growth?range=7d&start_date=2026-09-01&end_date=2026-09-30&sort=date&order=desc";
  const result = await callWorker(path, {
    headers: { Cookie: "docxtool_admin_session=growth-session; unrelated=value" },
  });
  assert.equal(result.assetsCalls.length, 0);
  assert.equal(result.fetchCalls.length, 1);
  assert.equal(result.fetchCalls[0].target, `https://backend.example${path}`);
  assert.equal(result.fetchCalls[0].init.headers.get("Cookie"), "docxtool_admin_session=growth-session");
  assert.equal(result.fetchCalls[0].init.headers.get("X-Proxy-Secret"), "worker-secret");
  assert.equal(result.fetchCalls[0].init.redirect, "manual");
  for (const method of ["POST", "PUT", "DELETE", "PATCH", "HEAD"]) {
    const rejected = await callWorker(path, { method });
    assert.equal(rejected.response.status, 405, method);
    assert.equal(rejected.fetchCalls.length, 0, method);
    assert.equal(rejected.assetsCalls.length, 0, method);
  }
  const preflight = await callWorker(path, { method: "OPTIONS" });
  assert.equal(preflight.response.status, 204);
  assert.equal(preflight.fetchCalls.length, 0);
  assert.equal(preflight.assetsCalls.length, 0);
});

test("root and static assets fall through to pages assets", async () => {
  for (const pathname of ["/", "/index.html", "/assets/app.css"]) {
    const result = await callWorker(pathname);
    assert.equal(result.response.status, 203, pathname);
    assert.equal(await result.response.text(), `asset:${pathname}`, pathname);
    assert.equal(result.fetchCalls.length, 0, pathname);
    assert.equal(result.assetsCalls.length, 1, pathname);
  }
});

test("similar non-proxy paths fall through to static assets", async () => {
  for (const pathname of ["/monitor-evil", "/apiary", "/unknown"]) {
    const result = await callWorker(pathname);
    assert.equal(result.response.status, 203, pathname);
    assert.equal(result.fetchCalls.length, 0, pathname);
    assert.equal(result.assetsCalls.length, 1, pathname);
  }
});

test("unknown api paths return api not found without hitting assets", async () => {
  const result = await callWorker("/api/unknown", { method: "GET" });

  assert.equal(result.response.status, 404);
  assert.deepEqual(await responseJson(result.response), {
    code: "API_NOT_FOUND",
    error: "API not found",
  });
  assert.equal(result.fetchCalls.length, 0);
  assert.equal(result.assetsCalls.length, 0);
});

test("missing proxy configuration returns clear errors", async () => {
  const missingBackend = await callWorker("/api/upload", {
    body: "docx-bytes",
    env: { BACKEND_BASE_URL: "" },
    method: "PUT",
  });
  assert.equal(missingBackend.response.status, 500);
  assert.deepEqual(await responseJson(missingBackend.response), {
    code: "BACKEND_NOT_CONFIGURED",
    error: "Cloudflare Pages env BACKEND_BASE_URL is not configured",
  });

  const missingSecret = await callWorker("/api/upload", {
    body: "docx-bytes",
    env: { PROXY_SECRET: "" },
    method: "PUT",
  });
  assert.equal(missingSecret.response.status, 500);
  assert.deepEqual(await responseJson(missingSecret.response), {
    code: "PROXY_SECRET_NOT_CONFIGURED",
    error: "Cloudflare Pages env PROXY_SECRET is not configured",
  });
});

test("two Pages variables are sufficient for API proxying", async () => {
  const result = await callWorker("/api/health", {
    env: {
      BACKEND_BASE_URL: "https://backend.example",
      PROXY_SECRET: "worker-secret",
    },
  });
  const headers = result.fetchCalls[0].init.headers;

  assert.equal(result.response.status, 209);
  assert.equal(result.fetchCalls[0].target, "https://backend.example/health");
  assert.equal(headers.get("X-Proxy-Secret"), "worker-secret");
  assert.equal(headers.get("X-Docxtool-Proxy"), "cloudflare-pages");
  assert.equal(headers.has("CF-Access-Client-Id"), false);
  assert.equal(headers.has("CF-Access-Client-Secret"), false);
});

test("worker source keeps origin deployment details out of the public proxy", () => {
  assert.doesNotMatch(workerSource, /["']https?:\/\/[^"']+/);
  assert.doesNotMatch(workerSource, /\b(?:\d{1,3}\.){3}\d{1,3}\b/);
  assert.equal(workerSource.includes("cloudflared"), false);
  assert.equal(workerSource.includes("env.BACKEND_BASE_URL"), true);
  assert.equal(workerSource.includes("env.PROXY_SECRET"), true);
});

test("proxy rejects non-HTTPS, direct-IP, and path-bearing backend origins", async () => {
  for (const backendBase of [
    "http://backend.example",
    "https://203.0.113.9",
    "https://backend.example/private",
  ]) {
    const result = await callWorker("/api/presets", {
      env: { BACKEND_BASE_URL: backendBase },
    });
    assert.equal(result.response.status, 500, backendBase);
    assert.deepEqual(await responseJson(result.response), {
      code: "BACKEND_URL_INVALID",
      error: "Cloudflare Pages env BACKEND_BASE_URL must be an HTTPS hostname origin",
    });
    assert.equal(result.fetchCalls.length, 0, backendBase);
  }
});

test("proxy strips sensitive inbound headers and forwards only allowed cookies", async () => {
  const result = await callWorker("/api/upload", {
    body: "docx-bytes",
    headers: {
      Authorization: "Bearer user-secret",
      "CF-Access-Client-Id": "attacker-client-id",
      "CF-Access-Client-Secret": "attacker-client-secret",
      "CF-Connecting-IP": "203.0.113.5",
      Cookie: "docxtool_admin_session=session-id; docxtool_anon_user=v1.token; docxtool_user_session=user-token; other=value",
      "X-Admin-Token": "admin-secret",
      "X-Custom": "kept",
      "X-Forwarded-For": "198.51.100.1",
      "X-Proxy-Secret": "attacker-secret",
    },
    method: "PUT",
  });
  const headers = result.fetchCalls[0].init.headers;

  assert.equal(headers.get("X-Proxy-Secret"), "worker-secret");
  assert.equal(headers.get("X-Docxtool-Proxy"), "cloudflare-pages");
  assert.equal(headers.has("CF-Access-Client-Id"), false);
  assert.equal(headers.has("CF-Access-Client-Secret"), false);
  assert.equal(headers.get("X-Forwarded-Host"), "front.example");
  assert.equal(headers.get("X-Forwarded-Proto"), "https");
  assert.equal(headers.get("CF-Connecting-IP"), "203.0.113.5");
  assert.equal(headers.get("X-Forwarded-For"), "203.0.113.5");
  assert.equal(headers.get("X-Real-IP"), "203.0.113.5");
  assert.equal(headers.get("Cookie"), "docxtool_admin_session=session-id; docxtool_anon_user=v1.token; docxtool_user_session=user-token");
  assert.equal(headers.get("X-Custom"), "kept");
  assert.equal(headers.has("Authorization"), false);
  assert.equal(headers.has("X-Admin-Token"), false);
});

test("WPS public routes preserve only their Bearer session and no browser cookies", async () => {
  const result = await callWorker("/wps-api/v1/auth/me", {
    headers: {
      Authorization: "Bearer wps-session-token",
      Cookie: "docxtool_admin_session=admin; other=value",
      "CF-Access-Client-Id": "attacker-client-id",
      "CF-Access-Client-Secret": "attacker-client-secret",
      "X-Proxy-Secret": "attacker-secret",
    },
  });
  const headers = result.fetchCalls[0].init.headers;

  assert.equal(result.response.status, 209);
  assert.equal(result.fetchCalls[0].target, "https://backend.example/wps-api/v1/auth/me");
  assert.equal(headers.get("Authorization"), "Bearer wps-session-token");
  assert.equal(headers.has("Cookie"), false);
  assert.equal(headers.get("X-Proxy-Secret"), "worker-secret");
  assert.equal(headers.has("CF-Access-Client-Id"), false);
  assert.equal(headers.has("CF-Access-Client-Secret"), false);

  assert.equal((await callWorker("/wps-api/v1/auth/me", { method: "POST" })).response.status, 405);
  assert.equal((await callWorker("/wps-api/v1/heartbeat", { method: "POST", body: "{}" })).response.status, 209);
});

test("WPS client version proxies only its exact GET path with existing header boundaries", async () => {
  const path = "/wps-api/v1/client/version";
  assert.equal(worker.shouldProxyPath(path), true);
  assert.equal(worker.backendPath(path), path);
  const result = await callWorker(path, {
    headers: {
      Authorization: "Bearer version-test-session",
      Cookie: "docxtool_admin_session=private; other=value",
      "X-Proxy-Secret": "forged",
      "CF-Connecting-IP": "203.0.113.8",
      "X-Forwarded-For": "192.0.2.9",
      "CF-Access-Client-Secret": "forged-access",
      "X-DocxTool-IP-Country": "forged-location",
    },
  });
  assert.equal(result.response.status, 209);
  assert.equal(result.assetsCalls.length, 0);
  assert.equal(result.fetchCalls[0].target, `https://backend.example${path}`);
  const headers = result.fetchCalls[0].init.headers;
  assert.equal(headers.get("Authorization"), "Bearer version-test-session");
  assert.equal(headers.has("Cookie"), false);
  assert.equal(headers.get("X-Proxy-Secret"), "worker-secret");
  assert.equal(headers.get("CF-Connecting-IP"), "203.0.113.8");
  assert.equal(headers.get("X-Forwarded-For"), "203.0.113.8");
  assert.equal(headers.has("CF-Access-Client-Secret"), false);
  assert.equal(headers.has("X-DocxTool-IP-Country"), false);
  for (const method of ["POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"]) {
    assert.equal(worker.methodAllowed(path, method), false);
    const denied = await callWorker(path, { method });
    assert.equal(denied.response.status, 405, method);
    assert.equal(denied.fetchCalls.length, 0, method);
  }
  for (const other of [`${path}/`, `${path}/extra`, "/wps-api/v1/client/unknown"]) {
    assert.equal(worker.shouldProxyPath(other), false);
    assert.equal(worker.backendPath(other), "");
    assert.equal((await callWorker(other)).fetchCalls.length, 0);
  }
});

test("WPS proxy removes forged location headers and rebuilds them from request.cf", async () => {
  const result = await callWorker("/wps-api/v1/device/session", {
    method: "POST",
    body: "{}",
    cf: { country: "JP", region: "Tokyo", city: "Tokyo" },
    headers: {
      "CF-Connecting-IP": "203.0.113.5",
      "X-DocxTool-IP-Country": "attacker-country",
      "X-DocxTool-IP-Region": "attacker-region",
      "X-DocxTool-IP-City": "attacker-city",
    },
  });
  const headers = result.fetchCalls[0].init.headers;

  assert.equal(headers.get("X-DocxTool-IP-Country"), "JP");
  assert.equal(headers.get("X-DocxTool-IP-Region"), "Tokyo");
  assert.equal(headers.get("X-DocxTool-IP-City"), "Tokyo");

  const missing = await callWorker("/wps-api/v1/device/session", {
    method: "POST",
    body: "{}",
    cf: {},
    headers: {
      "X-DocxTool-IP-Country": "attacker-country",
      "X-DocxTool-IP-Region": "attacker-region",
      "X-DocxTool-IP-City": "attacker-city",
    },
  });
  const missingHeaders = missing.fetchCalls[0].init.headers;
  assert.equal(missingHeaders.has("X-DocxTool-IP-Country"), false);
  assert.equal(missingHeaders.has("X-DocxTool-IP-Region"), false);
  assert.equal(missingHeaders.has("X-DocxTool-IP-City"), false);
});

test("user auth routes proxy only their allowed methods", async () => {
  assert.equal((await callWorker("/api/auth/me", { method: "GET" })).response.status, 209);
  assert.equal((await callWorker("/api/auth/me", { method: "POST" })).response.status, 405);
  for (const path of ["/api/auth/register", "/api/auth/login", "/api/auth/logout"]) {
    assert.equal((await callWorker(path, { method: "POST", body: "{}" })).response.status, 209, path);
    assert.equal((await callWorker(path, { method: "GET" })).response.status, 405, path);
  }
});

test("proxy preserves anonymous Set-Cookie from backend", async () => {
  const result = await callWorker("/api/presets", {
    backendHeaders: {
      "Set-Cookie": "docxtool_anon_user=v1.token; HttpOnly; SameSite=Lax; Secure",
    },
  });

  assert.equal(
    result.response.headers.get("Set-Cookie"),
    "docxtool_anon_user=v1.token; HttpOnly; SameSite=Lax; Secure",
  );
});

test("admin login preserves backend relative redirects and secure session cookies", async () => {
  const result = await callWorker("/admin/login", {
    backendHeaders: {
      Location: "/admin",
      "Set-Cookie": "docxtool_admin_session=session-id; HttpOnly; SameSite=Strict; Secure; Path=/",
    },
    body: "token=admin-token",
    method: "POST",
  });

  assert.equal(result.response.headers.get("Location"), "/admin");
  assert.equal(
    result.response.headers.get("Set-Cookie"),
    "docxtool_admin_session=session-id; HttpOnly; SameSite=Strict; Secure; Path=/",
  );
});

test("worker failure boundaries log safe event fields", async () => {
  const originalError = console.error;
  const logs = [];
  console.error = (...args) => logs.push(args);

  try {
    const invalidBackend = await callWorker("/api/presets", {
      env: { BACKEND_BASE_URL: "not-a-url" },
    });
    assert.equal(invalidBackend.response.status, 500);

    const proxyFailure = await callWorker("/api/presets", {
      fetchError: new Error("secret backend URL"),
    });
    assert.equal(proxyFailure.response.status, 502);

    const assetFailure = await callWorker("/download", {
      assetsError: new Error("secret asset path"),
    });
    assert.equal(assetFailure.response.status, 500);
  } finally {
    console.error = originalError;
  }

  const loggedFields = logs.map((entry) => entry[1]);
  assert.deepEqual(
    loggedFields.map((fields) => fields.error_code).sort(),
    ["BACKEND_URL_INVALID", "PROXY_WORKER_ERROR", "WORKER_ERROR"].sort(),
  );
  assert.ok(loggedFields.every((fields) => fields.error_type === "TypeError" || fields.error_type === "Error"));
  assert.equal(JSON.stringify(logs).includes("secret backend URL"), false);
  assert.equal(JSON.stringify(logs).includes("secret asset path"), false);
});
