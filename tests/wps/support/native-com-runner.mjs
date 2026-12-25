// Developer-only synchronous COM bridge. Execute the same writer as Ribbon;
// Python owns all native objects, the isolated document and durable journal.
import fs from "node:fs";
import vm from "node:vm";
import { createHash } from "node:crypto";

let pending = Buffer.alloc(0);
function readLine() {
  const chunks = [];
  for (;;) {
    const end = pending.indexOf(10);
    if (end >= 0) {
      chunks.push(pending.subarray(0, end));
      pending = pending.subarray(end + 1);
      return JSON.parse(Buffer.concat(chunks).toString("utf8"));
    }
    if (pending.length) chunks.push(pending);
    const buffer = Buffer.allocUnsafe(65536);
    const length = fs.readSync(0, buffer, 0, buffer.length, null);
    if (!length) throw new Error("WPS_NATIVE_HOST_FAILURE");
    pending = buffer.subarray(0, length);
  }
}
function send(data) {
  const bytes = Buffer.from(JSON.stringify(data) + "\n", "utf8");
  let offset = 0;
  while (offset < bytes.length) {
    const written = fs.writeSync(1, bytes, offset, bytes.length - offset);
    if (!written) throw new Error("WPS_NATIVE_HOST_FAILURE");
    offset += written;
  }
}
const handles = new WeakMap();
function encode(value) {
  if (handles.has(value)) return { handle: handles.get(value) };
  if (value === undefined) return null;
  return value;
}
function request(op, data = {}) {
  send({ op, ...data });
  const reply = readLine();
  if (!reply.ok) throw new Error(reply.code || "WPS_NATIVE_HOST_FAILURE");
  return reply.value;
}
function decode(value) {
  if (value?.kind === "undefined") return undefined;
  if (value?.kind !== "object") return value;
  const id = value.id;
  const proxy = new Proxy({}, {
    get(_, name) {
      const result = request("get", { id, name });
      if (result?.kind === "method") return (...args) =>
        decode(request("call", { id, name, args: args.map(encode) }));
      return decode(result);
    },
    set(_, name, item) {
      request("set", { id, name, value: encode(item) });
      return true;
    },
  });
  handles.set(proxy, id);
  return proxy;
}
// The Node VM has no browser DOM. Python uses its existing lxml parser and
// supplies the test-only shape needed by the exact same production writer.
function parsedNode(spec) {
  if (spec.nodeType !== 1) return spec;
  return { ...spec, childNodes: spec.childNodes.map(parsedNode),
    getAttributeNS(ns, name) {
      return this.attributes.find(a => a.namespaceURI === ns && a.localName === name)?.value ?? null;
    },
    removeChild(node) {
      const index = this.childNodes.indexOf(node);
      if (index < 0) throw new Error("invalid XML node");
      this.childNodes.splice(index, 1);
    },
  };
}
class DOMParser {
  parseFromString(xml) {
    return { documentElement: parsedNode(request("parse_flat_opc", { xml })) };
  }
}

const input = readLine();
const animated = input.save_to_disk === false && input.refresh_paragraphs === true;
const window = animated ? { setTimeout } : {};
vm.runInNewContext(fs.readFileSync(new URL("../../../src/apps/wps/host_runtime/native_formatter.js", import.meta.url), "utf8"), { window, DOMParser });
try {
  const result = await window.DocxToolNativeFormatter.apply({
    document: decode({ kind: "object", id: 0 }),
    plan: input.plan,
    saveToDisk: input.save_to_disk !== false,
    documentBatch: input.save_to_disk === false && !animated,
    refreshParagraphs: input.refresh_paragraphs === true,
    batchFontReadback: input.mixed_readback === true,
    trustedReadbackBuild: input.trusted_build,
    writeFastPath: input.write_fast_path === null ? undefined : input.write_fast_path === true,
    wideBodyGroups: input.wide_body_groups === null ? undefined : input.wide_body_groups === true,
    boundSnapshotXml:input.bound_snapshot,
    animation: animated ? { isCancelled: () => false } : null,
    hashText: (text) => createHash("sha256").update(text, "utf8").digest("hex"),
    assertCurrent: (details) => request("check", { details }),
    beforeSave: (details) => request("before_save", { details }),
    verifyStructure: (details) => request("verify_structure", { details }),
    onCheckpoint: (details) => request("checkpoint", { details }),
  });
  send({ op: "result", status: "PASS", loaded_writer_version: window.DocxToolNativeFormatter.version, result });
} catch (error) {
  // NativeFormatter already sanitizes failures and evidence.
  send({ op: "result", status: error.recoveryRequired || error.unknown ? "UNKNOWN" : "FAIL",
    error_code: error.message, phase: error.phase, evidence: error.nativeEvidence || {} });
}
