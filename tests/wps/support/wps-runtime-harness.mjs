import assert from "node:assert/strict";
import { createHash, webcrypto } from "node:crypto";
import { readFile } from "node:fs/promises";
import test from "node:test";
import vm from "node:vm";

const HOST_DIAGNOSTICS_SOURCE = await readFile(
  new URL("../../../src/apps/wps/host_runtime/diagnostics.js", import.meta.url),
  "utf8",
);
const QUICK_STYLES_SOURCE = await readFile(
  new URL("../../../src/apps/wps/host_runtime/quick_styles.js", import.meta.url),
  "utf8",
);
const NATIVE_LETTERHEAD_SOURCE = await readFile(
  new URL("../../../src/apps/wps/host_runtime/native_letterhead.js", import.meta.url),
  "utf8",
);
const HOST_ROLES_SOURCE = await readFile(
  new URL("../../../src/apps/wps/host_runtime/roles.js", import.meta.url),
  "utf8",
);
const HOST_SOURCE = await readFile(
  new URL("../../../src/apps/wps/host-runtime.js", import.meta.url),
  "utf8",
);
const TASKPANE_MODES_SOURCE = await readFile(
  new URL("../../../src/apps/wps/taskpane/modes.js", import.meta.url),
  "utf8",
);
const TASKPANE_SOURCE = await readFile(
  new URL("../../../src/apps/wps/taskpane.js", import.meta.url),
  "utf8",
);
const FORMAT_CONFIG_SOURCE = await readFile(
  new URL("../../../src/apps/wps/format-config.js", import.meta.url),
  "utf8",
);
const PAPER_CLIENT_SOURCE = await readFile(
  new URL("../../../src/apps/wps/paper/paper-client.js", import.meta.url),
  "utf8",
);
const PAPER_UI_SOURCE = await readFile(
  new URL("../../../src/apps/wps/paper/paper-ui.js", import.meta.url),
  "utf8",
);
const USER_ERROR_MESSAGES_SOURCE = await readFile(
  new URL("../../../src/apps/wps/js/user-error-messages.js", import.meta.url),
  "utf8",
);
const MAIN_SOURCE = await readFile(new URL("../../../src/apps/wps/main.js", import.meta.url), "utf8");
const RIBBON_SOURCE = await readFile(
  new URL("../../../src/apps/wps/js/ribbon.js", import.meta.url),
  "utf8",
);
const BOOTSTRAP_COMPLETE_SOURCE = await readFile(
  new URL("../../../src/apps/wps/js/bootstrap-complete.js", import.meta.url),
  "utf8",
);

const TASKPANE_KEY = "docxtool_wps_taskpane_id_v1";
const TASKPANE_VERSION_KEY = "docxtool_wps_taskpane_version_v1";

function sha256(value) {
  return createHash("sha256").update(value, "utf8").digest("hex");
}

function makeStorage(initial = {}) {
  const values = new Map(Object.entries(initial));
  const storage = {
    failGetKey: "",
    failSetKey: "",
    getCalls: [],
    setCalls: [],
    getItem(key) {
      this.getCalls.push(key);
      if (key === this.failGetKey) throw new Error("STORAGE_GET_FAILED");
      return values.get(key) ?? "";
    },
    setItem(key, value) {
      this.setCalls.push(key);
      if (key === this.failSetKey) throw new Error("STORAGE_SET_FAILED");
      values.set(key, String(value));
    },
  };
  return { storage, values };
}

function makeParagraphRange(rawText) {
  const range = {
    Text: `${rawText}\r`,
    Tables: { Count: 0 },
    Font: {},
    ParagraphFormat: {},
    duplicates: [],
  };
  Object.defineProperty(range, "Duplicate", {
    get() {
      const duplicate = {
        Start: range.Start,
        End: range.End,
        Text: range.Text,
        Font: {},
        ParagraphFormat: range.ParagraphFormat,
        SetRange(start, end) {
          this.Start = start;
          this.End = end;
          this.Text = range.Text.slice(start - range.Start, end - range.Start);
        },
      };
      range.duplicates.push(duplicate);
      return duplicate;
    },
  });
  range.Characters = {
    Count: rawText.length,
    Item(index) {
      const start = Number(index) - 1;
      return {
        Start: start,
        End: start + 1,
        Text: rawText.slice(start, start + 1),
        SetRange(nextStart, nextEnd) {
          this.Start = nextStart;
          this.End = nextEnd;
          this.Text = rawText.slice(nextStart, nextEnd);
        },
      };
    },
  };
  return range;
}

function makeNoteCollection(rawText, paragraphStart, references = []) {
  const notes = references.map((reference) => {
    const startOffset = Number(reference.startOffset);
    const endOffset = Number(reference.endOffset);
    return {
      Reference: {
        Start: paragraphStart + startOffset,
        End: paragraphStart + endOffset,
        Text: Object.prototype.hasOwnProperty.call(reference, "text")
          ? reference.text
          : rawText.slice(startOffset, endOffset),
      },
    };
  });
  return {
    Count: notes.length,
    Item(index) {
      return notes[index - 1];
    },
  };
}

function makeComments({ failAddAt = 0, failMetadataAt = 0, failDeleteAt = 0 } = {}) {
  const created = [];
  let addCount = 0;
  return {
    created,
    get Count() {
      return created.filter((comment) => !comment.deleted).length;
    },
    Item(index) {
      return created.filter((comment) => !comment.deleted)[index - 1];
    },
    Add(range, text) {
      addCount += 1;
      if (failAddAt === addCount) throw new Error("COMMENT_ADD_FAILED");
      let author = "";
      let initial = "";
      const commentIndex = addCount;
      const comment = {
        get Author() { return author; },
        set Author(value) {
          if (failMetadataAt === commentIndex) throw new Error("COMMENT_METADATA_FAILED");
          author = value;
        },
        get Initial() { return initial; },
        set Initial(value) {
          if (failMetadataAt === commentIndex) throw new Error("COMMENT_METADATA_FAILED");
          initial = value;
        },
        Range: range,
        Text: text,
        deleted: false,
        Delete() {
          if (failDeleteAt === commentIndex) throw new Error("COMMENT_DELETE_FAILED");
          this.deleted = true;
        },
      };
      created.push(comment);
      return comment;
    },
  };
}

function makeFieldCollection(updateResult = 0) {
  return {
    updateCalls: 0,
    Update() {
      this.updateCalls += 1;
      return updateResult;
    },
  };
}

function makeDocument(
  rawText,
  comments,
  paragraphSpecs = null,
  pageStarts = null,
  fieldUpdateResult = 0,
) {
  const specs = paragraphSpecs || [{ text: rawText, start: 0, end: rawText.length + 1 }];
  const paragraphRanges = specs.map((spec) => {
    const range = makeParagraphRange(spec.text);
    range.Start = spec.start;
    range.End = spec.end;
    range.Footnotes = makeNoteCollection(spec.text, spec.start, spec.footnotes);
    range.Endnotes = makeNoteCollection(spec.text, spec.start, spec.endnotes);
    return range;
  });
  const paragraphObjects = paragraphRanges.map((range, index) => {
    const paragraph = { Range: range, Style: { BuiltIn: true, NameLocal: "Normal" } };
    if (specs[index].style) paragraph.Style = specs[index].style;
    return paragraph;
  });
  const tocParagraphObjects = paragraphObjects.filter((_, index) => specs[index].toc === true);
  const tocRange = tocParagraphObjects.length
    ? {
      Start: Math.min(...tocParagraphObjects.map((item) => item.Range.Start)),
      End: Math.max(...tocParagraphObjects.map((item) => item.Range.End)),
      Paragraphs: {
        Count: tocParagraphObjects.length,
        Item(index) { return tocParagraphObjects[index - 1]; },
      },
    }
    : null;
  const paragraphRange = paragraphRanges[0];
  const mainFields = makeFieldCollection(fieldUpdateResult);
  const headerFields = makeFieldCollection(fieldUpdateResult);
  const footerFields = makeFieldCollection(fieldUpdateResult);
  const headerFooter = (fields) => ({ Range: { Fields: fields } });
  const section = {
    Headers: { Item() { return headerFooter(headerFields); } },
    Footers: { Item() { return headerFooter(footerFields); } },
  };
  const document = {
    FullName: "C:\\fixtures\\sample.docx",
    Name: "sample.docx",
    Saved: true,
    Tables: { Count: 0 },
    Comments: comments,
    Fields: mainFields,
    Sections: { Count: 1, Item() { return section; } },
    Save() {
      this.Saved = true;
    },
    Paragraphs: {
      Count: paragraphObjects.length,
      Item(index) { return paragraphObjects[index - 1]; },
    },
  };
  if (tocRange) {
    document.TablesOfContents = {
      Count: 1,
      Item() { return { Range: tocRange }; },
    };
  }
  if (pageStarts) {
    document.ComputeStatistics = () => pageStarts.length;
    document.GoTo = (_what, _which, count) => ({ Start: pageStarts[count - 1] });
  }
  return { document, paragraphRange };
}

function bindingItem(rawText, start, end, blockIndex = 0, overrides = {}) {
  return Object.assign({
    block_index: blockIndex,
    type_id: "body",
    review_level: "confirmed",
    confidence: 0.99,
    binding_status: "confirmed",
    recommended_action: "verify_host_range",
    preview_eligible: true,
    host_paragraph_index: 0,
    host_raw_start_utf16: start,
    host_raw_end_utf16: end,
    host_paragraph_raw_sha256: sha256(rawText),
    raw_fragment_sha256: sha256(rawText.slice(start, end)),
  }, overrides);
}

function paperTocStyles({
  level1EastAsia = "黑体",
  level2EastAsia = "宋体",
  level3EastAsia = "宋体",
  fontSize = 12,
  titleEastAsia = "黑体",
  titleFontSize = 16,
  titleAlignment = "center",
} = {}) {
  const level = (styleId, styleName, eastAsia, leftIndent = 0) => ({
    style_id: styleId,
    style_name: styleName,
    east_asia_font: eastAsia,
    ascii_font: "Times New Roman",
    hansi_font: "Times New Roman",
    cs_font: "Times New Roman",
    font_size_pt: fontSize,
    bold: false,
    alignment: "left",
    line_spacing: 1.5,
    line_spacing_mode: "multiple",
    space_before_pt: 0,
    space_after_pt: 0,
    left_indent_chars: leftIndent,
    left_indent_pt: leftIndent * fontSize,
    first_line_indent_chars: 0,
    first_line_indent_pt: 0,
  });
  return {
    schema_version: 1,
    title_style_id: "TOCTitle",
    title: {
      style_id: "TOCTitle",
      style_name: "toc title",
      east_asia_font: titleEastAsia,
      ascii_font: "Times New Roman",
      hansi_font: "Times New Roman",
      cs_font: "Times New Roman",
      font_size_pt: titleFontSize,
      bold: false,
      alignment: titleAlignment,
      line_spacing: 1.5,
      line_spacing_mode: "multiple",
      space_before_pt: 0,
      space_after_pt: 0,
      left_indent_chars: 0,
      left_indent_pt: 0,
      first_line_indent_chars: 0,
      first_line_indent_pt: 0,
    },
    levels: {
      "1": level("TOC1", "toc 1", level1EastAsia),
      "2": level("TOC2", "toc 2", level2EastAsia, 2),
      "3": level("TOC3", "toc 3", level3EastAsia, 4),
    },
  };
}

function makeHostHarness({
  rawText = "ABCD",
  bindingItems,
  failAddAt = 0,
  failMetadataAt = 0,
  failDeleteAt = 0,
  widthSetFailures = 0,
  routeOverride,
  transport = true,
  bootstrapId = "",
  convertedRawText = "",
  paragraphSpecs = null,
  pageStarts = null,
  fieldUpdateResult = 0,
  tocStyles = null,
  dialogHandler = null,
  nativeInPlaceTest = false,
} = {}) {
  const { storage, values } = makeStorage();
  const comments = makeComments({ failAddAt, failMetadataAt, failDeleteAt });
  const { document, paragraphRange } = makeDocument(
    rawText, comments, paragraphSpecs, pageStarts, fieldUpdateResult,
  );
  const logs = [];
  const apiCalls = [];
  // Startup profile reads are not business operations. Track them separately
  // so transaction-route assertions continue testing only the command chain.
  const startupProfileCalls = [];
  const intervals = [];
  const bridgeWaiters = [];
  let bridgeGeneration = 1;
  let bridgeStateRevision = 1;
  let bridgeState = { host_ready: false, status: "NOT_READY" };
  const panes = [];
  const taskpaneCreateCalls = [];
  const taskpaneOperations = [];
  const dialogCalls = [];
  let widthFailuresLeft = widthSetFailures;
  const activationCalls = [];
  const documentLifecycleCalls = [];
  const bridgePaths = [];
  const saveAsFormats = [];
  const deletedPaths = [];
  const application = {
    ActiveDocument: document,
    DisplayStatusBar: true,
    StatusBar: "",
    PluginStorage: storage,
    ribbonUI: { Invalidate() {} },
    CreateTaskPane(...args) {
      taskpaneCreateCalls.push(args);
      const paneState = { visible: false, width: 640, dockPosition: 2 };
      const pane = { ID: panes.length + 1 };
      Object.defineProperties(pane, {
        Visible: {
          get() { return paneState.visible; },
          set(value) {
            paneState.visible = Boolean(value);
            if (paneState.visible) paneState.width = 325;
            taskpaneOperations.push(`visible:${String(Boolean(value))}`);
          },
        },
        Width: {
          get() { return paneState.width; },
          set(value) {
            if (widthFailuresLeft > 0) {
              widthFailuresLeft -= 1;
              taskpaneOperations.push("width:throw");
              throw new Error("WPS_TEST_WIDTH_SETTER_FAILED");
            }
            paneState.width = Number(value);
            taskpaneOperations.push(`width:${String(Number(value))}`);
          },
        },
        DockPosition: {
          get() { return paneState.dockPosition; },
          set(value) {
            paneState.dockPosition = Number(value);
            taskpaneOperations.push(`dock:${String(Number(value))}`);
          },
        },
      });
      panes.push(pane);
      return pane;
    },
    GetTaskPane(id) {
      return panes.find((item) => item.ID === id) || null;
    },
    ShowDialog(...args) {
      dialogCalls.push(args);
      if (typeof dialogHandler === "function") dialogHandler({ args, storage, values });
      return true;
    },
    Documents: {
      Add() {
        const temporaryDocument = {
          Close(saveChanges) {
            documentLifecycleCalls.push(`temporary.close:${String(saveChanges)}`);
            if (application.ActiveDocument === temporaryDocument) {
              application.ActiveDocument = document;
            }
          },
        };
        documentLifecycleCalls.push("temporary.add");
        application.ActiveDocument = temporaryDocument;
        return temporaryDocument;
      },
      Open(path) {
        const reopened = {
          FullName: path,
          Name: String(path).split("\\").pop(),
          Saved: true,
          Tables: document.Tables,
          InlineShapes: document.InlineShapes,
          Shapes: document.Shapes,
          Sections: document.Sections,
          Comments: document.Comments,
          Fields: document.Fields,
          TablesOfContents: document.TablesOfContents,
          Paragraphs: document.Paragraphs,
          ActiveWindow: {
            Activate() { activationCalls.push("window"); },
          },
          Activate() {
            activationCalls.push("document");
          },
          Save() {
            this.Saved = true;
          },
          SaveAs2(savePath, format) {
            bridgePaths.push(savePath);
            saveAsFormats.push(format);
            this.FullName = savePath;
            this.Name = String(savePath).split("\\").pop();
            this.Saved = true;
            application.ActiveDocument = this;
          },
          Close() {
            if (application.ActiveDocument === reopened) {
              application.ActiveDocument = null;
            }
          },
        };
        application.ActiveDocument = reopened;
        return reopened;
      },
    },
    FileSystem: {
      unlinkSync(path) {
        deletedPaths.push(path);
      },
    },
    Enum: {
      msoCTPDockPositionRight: 2,
      msoCTPDockPositionFloating: 4,
      wdGoToPage: 1,
      wdGoToAbsolute: 1,
      wdStatisticPages: 2,
    },
  };
  document.Activate = () => {
    activationCalls.push("document");
    documentLifecycleCalls.push("source.activate");
    application.ActiveDocument = document;
  };
  document.ActiveWindow = {
    Activate() { activationCalls.push("window"); },
  };
  document.SaveAs2 = (path, format) => {
    bridgePaths.push(path);
    saveAsFormats.push(format);
    document.FullName = path;
    document.Name = String(path).split("\\").pop();
    if (convertedRawText) paragraphRange.Text = `${convertedRawText}\r`;
    document.Saved = true;
    application.ActiveDocument = document;
  };
  document.Close = () => {
    if (application.ActiveDocument === document) {
      application.ActiveDocument = null;
    }
  };

  const defaultItems = bindingItems || [bindingItem(rawText, 0, rawText.length)];
  async function fetch(url, options = {}) {
    const path = new URL(url).pathname;
    const body = options.body ? JSON.parse(options.body) : {};
    if (path === "/v1/log") {
      logs.push(body);
      return { ok: true, status: 200, json: async () => ({ ok: true }) };
    }
    const call = { path, body, headers: options.headers || {} };
    (path === "/v1/format/profiles/active" ? startupProfileCalls : apiCalls).push(call);
    if (routeOverride) {
      const overridden = await routeOverride({
        path,
        body,
        application,
        document,
        defaultItems,
      });
      if (overridden) {
        return {
          ok: overridden.ok ?? true,
          status: overridden.status ?? 200,
          json: async () => overridden.payload,
        };
      }
    }
    let data;
    if (path === "/v1/bridge/host/register") {
      data = {
        host_generation: bridgeGeneration,
        state_revision: bridgeStateRevision,
        replaced: false,
      };
    } else if (path === "/v1/bridge/state") {
      bridgeState = body.state;
      bridgeStateRevision += 1;
      data = {
        host_generation: bridgeGeneration,
        state_revision: bridgeStateRevision,
      };
    } else if (path === "/v1/bridge/state/wait") {
      data = { host_generation: bridgeGeneration, state_revision: bridgeStateRevision, state: bridgeState, timed_out: true };
    } else if (path === "/v1/bridge/host/wait") {
      return await new Promise((resolve) => bridgeWaiters.push(resolve));
    } else if (path === "/v1/recognize") {
      data = {
        plan_id: "plan-test",
        document_mode: "NORMAL",
        block_count: defaultItems.length,
        review_count: 0,
        unresolved_count: 0,
      };
    } else if (path === "/v1/recognize/bind") {
      data = {
        block_count: defaultItems.length,
        confirmed_count: defaultItems.filter((item) => item.binding_status === "confirmed").length,
        binding_review_count: defaultItems.filter((item) => item.binding_status === "review").length,
        unresolved_count: defaultItems.filter((item) => item.binding_status === "unresolved").length,
        preview_eligible_count: defaultItems.filter((item) => item.preview_eligible).length,
        items: defaultItems,
      };
    } else if (path === "/v1/paper/templates") {
      data = {
        templates: [
          { template_id: "xizheng", name: "文科类通用格式", version: "1.0" },
          { template_id: "science_general", name: "理工类通用", version: "1.0" },
        ],
      };
    } else if (path === "/v1/paper/analyze") {
      data = {
        template_id: body.template_id || "xizheng",
        template_version: "1.0",
        paragraph_count: 2,
        heading_count: 1,
        warning_codes: [],
        nodes: [{ kind: "heading", paragraph_index: 0, level: 1, confidence: 0.95 }],
      };
    } else if (path === "/v1/paper/bind") {
      const snapshotParagraphs = body.host_snapshot && Array.isArray(body.host_snapshot.paragraphs)
        ? body.host_snapshot.paragraphs
        : [];
      data = {
        source_paragraph_count: snapshotParagraphs.length,
        matched_count: snapshotParagraphs.length,
        unresolved_count: 0,
        physical_paragraphs: snapshotParagraphs.map((paragraph) => ({
          source_physical_paragraph_index: paragraph.host_paragraph_index,
          host_paragraph_id: paragraph.host_paragraph_id,
          host_paragraph_index: paragraph.host_paragraph_index,
          status: "matched_unique",
          score: 100,
          candidate_host_paragraph_ids: [paragraph.host_paragraph_id],
          candidate_host_paragraph_indexes: [paragraph.host_paragraph_index],
          evidence: ["PHYSICAL_RAW_TEXT_MATCH"],
          warnings: [],
          source_is_blank: !String(paragraph.raw_text || "").trim(),
        })),
      };
    } else if (path === "/v1/paper/prepare") {
      data = {
        operation_id: "paper-operation-test",
        template_id: body.template_id || "xizheng",
        paragraph_count: 2,
        heading_count: 1,
        body_count: 1,
        compatibility_warnings: ["PAPER_FIELDS_DEFERRED_TO_WPS"],
        paper_toc_styles: tocStyles || paperTocStyles(),
        log_file: "paper-document.log",
      };
    } else if (path === "/v1/health") {
      data = { docxtool_version: "test" };
    } else if (path === "/v1/format/profiles/active") {
      data = { active_profile: { format_config: { styles: [], page: { line_spacing_pt: 28 } } } };
    } else if (path === "/v1/format/prepare") {
      data = {
        operation_id: "operation-test",
        paragraph_count: 1,
        heading_count: 0,
        compatibility_warnings: [],
        log_file: "document.log",
      };
    } else if (path === "/v1/letterhead/inspect") {
      data = {
        status: "none",
        exists: false,
        replaceable: false,
        fields: null,
      };
    } else if (path === "/v1/letterhead/prepare") {
      data = {
        operation_id: "operation-test",
        state: "prepared",
        action: "generated",
      };
    } else if (path === "/v1/format/upgrade/reserve") {
      data = {
        operation_id: "operation-test",
        state: "conversion_pending",
        conversion_path: "C:\\fixtures\\.legacy.docxtool-convert-operation-te.docx",
        target_path: "C:\\fixtures\\legacy.docx",
        source_format: "doc",
      };
    } else if (path === "/v1/format/upgrade/prepare") {
      data = {
        operation_id: "operation-test",
        paragraph_count: 1,
        heading_count: 0,
        compatibility_warnings: [],
        log_file: "document.log",
      };
    } else if (path === "/v1/format/upgrade/prepare-converted") {
      data = {
        operation_id: "operation-test",
        state: "prepared",
      };
    } else {
      data = { state: "ok" };
    }
    return {
      ok: true,
      status: 200,
      json: async () => ({ ok: true, data }),
    };
  }

  const consoleLines = [];
  const quietConsole = {
    log(message) { consoleLines.push(String(message)); },
    warn(message) { consoleLines.push(String(message)); },
    error(message) { consoleLines.push(String(message)); },
  };
  const context = {
    Application: application,
    Date,
    Error,
    JSON,
    Math,
    Promise,
    TextEncoder,
    URL,
    console: quietConsole,
    crypto: webcrypto,
    fetch,
    location: { href: "http://127.0.0.1:3889/index.html" },
    setInterval(callback) {
      intervals.push(callback);
      return intervals.length;
    },
    clearInterval() {},
    setTimeout(callback) {
      callback();
      return 1;
    },
    DocxToolWpsConfig: transport ? {
      controlBaseUrl: "http://127.0.0.1:9527",
      sessionToken: "test-token",
      nativeInPlaceTest,
    } : {},
    DocxToolBootstrapId: bootstrapId,
    DocxToolEarlyLog() {},
  };
  context.window = context;
  vm.runInNewContext(USER_ERROR_MESSAGES_SOURCE, context, { filename: "user-error-messages.js" });
  vm.runInNewContext(HOST_ROLES_SOURCE, context, { filename: "host_runtime/roles.js" });
  vm.runInNewContext(HOST_DIAGNOSTICS_SOURCE, context, { filename: "host_runtime/diagnostics.js" });
  vm.runInNewContext(QUICK_STYLES_SOURCE, context, { filename: "host_runtime/quick_styles.js" });
  vm.runInNewContext(NATIVE_LETTERHEAD_SOURCE, context, { filename: "host_runtime/native_letterhead.js" });
  vm.runInNewContext(HOST_SOURCE, context, { filename: "host-runtime.js" });

  return {
    application,
    activationCalls,
    bridgePaths,
    comments,
    consoleLines,
    context,
    document,
    documentLifecycleCalls,
    deletedPaths,
    events: () => logs.map((item) => item.event),
    async flushAsync(turns = 12) {
      for (let index = 0; index < turns; index += 1) await Promise.resolve();
    },
    async waitForBridgeReady() {
      // The Host can yield via a real zero-delay timer. Counting immediate
      // callbacks races the timer on fast Linux runners; wait for the same
      // observable condition with a bounded deadline instead.
      const deadline = Date.now() + 2500;
      do {
        if (context.DocxToolHostRuntime.getBridgeReady() && bridgeWaiters.length === 1) return;
        await new Promise((resolve) => setTimeout(resolve, 1));
      } while (Date.now() < deadline);
      assert.fail("Host bridge did not become ready");
    },
    deliverBridgeCommand(command) {
      const resolve = bridgeWaiters.shift();
      assert.ok(resolve, "Host bridge has no pending wait request");
      resolve({
        ok: true,
        status: 200,
        json: async () => ({
          ok: true,
          data: {
            timed_out: false,
            command: Object.assign({
              schema_version: "wps-command-v2",
              pane_instance_id: "pane-test",
              command_sequence: 1,
              host_generation: bridgeGeneration,
            }, command),
          },
        }),
      });
    },
    get bridgeState() { return bridgeState; },
    get bridgeWaiterCount() { return bridgeWaiters.length; },
    intervals,
    logs,
    apiCalls,
    startupProfileCalls,
    runtime: context.DocxToolHostRuntime,
    saveAsFormats,
    storage,
    taskpaneCreateCalls,
    taskpaneOperations,
    dialogCalls,
    values,
  };
}

function requestContext(command, requestId) {
  return { command, request_id: requestId, source: "taskpane" };
}

function completeBootstrap(harness, bootstrapId = "bootstrap-test") {
  const earlyLogs = [];
  harness.bootstrapLogs = earlyLogs;
  harness.context.DocxToolBootstrapId = bootstrapId;
  harness.context.DocxToolEarlyLog = (level, component, event, message, details) => {
    earlyLogs.push({ level, component, event, message, details });
  };
  harness.context.DocxToolFlushEarlyLogs = async () => earlyLogs.length;
  vm.runInNewContext(
    BOOTSTRAP_COMPLETE_SOURCE,
    harness.context,
    { filename: "bootstrap-complete.js" },
  );
  return earlyLogs;
}


function makeElement(id) {
  const rect = id === "taskpane_header"
      ? { top: 0, right: 380, bottom: 64, left: 0, width: 380, height: 64 }
    : id === "content"
      ? { top: 64, right: 380, bottom: 720, left: 0, width: 380, height: 656 }
      : { top: 80, right: 200, bottom: 112, left: 0, width: 200, height: 32 };
  return {
    id,
    tagName: id === "taskpane_header" ? "HEADER" : "DIV",
    disabled: false,
    scrollTop: 0,
    clientWidth: rect.width,
    clientHeight: rect.height,
    scrollWidth: rect.width,
    scrollHeight: rect.height,
    offsetTop: rect.top,
    offsetHeight: rect.height,
    rect,
    textContent: "",
    hidden: false,
    value: "",
    style: {},
    children: [],
    dataset: {},
    listeners: new Map(),
    classList: {
      values: new Set(),
      add(value) { this.values.add(value); },
      remove(value) { this.values.delete(value); },
      toggle(value, enabled) {
        if (enabled) this.values.add(value);
        else this.values.delete(value);
      },
    },
    addEventListener(name, callback) {
      this.listeners.set(name, callback);
    },
    click() {
      this.listeners.get("click")?.({ target: this, currentTarget: this });
    },
    dispatchEvent(event) { this.listeners.get(event.type)?.(event); return true; },
    contains(target) { return target === this || this.children.some(child => child.contains(target)); },
    scrollIntoView() {},
    getBoundingClientRect() {
      return { ...this.rect };
    },
    replaceChildren(...children) { this.children = children; },
    appendChild(child) { this.children.push(child); return child; },
    append(...children) { this.children.push(...children.flat()); },
    querySelector(selector) {
      const field = String(selector).match(/^\[data-field="([^"]+)"\]$/);
      const index = String(selector).match(/^\[data-index="([^"]+)"\]$/);
      const matches = (item) => item && item.dataset && ((field && item.dataset.field === field[1]) || (index && item.dataset.index === index[1]));
      const visit = (items) => {
        for (const item of items || []) {
          if (matches(item)) return item;
          const nested = visit(item.children);
          if (nested) return nested;
        }
        return null;
      };
      return matches(this) ? this : visit(this.children);
    },
    setAttribute(name, value) {
      if (!this.attributes) this.attributes = new Map();
      this.attributes.set(name, String(value));
    },
    removeAttribute(name) { this.attributes?.delete(name); },
    focus() {},
  };
}

function makeTaskpaneHarness(initialState, {
  hideOfficialApply = false,
  transport = true,
  commandFailure = "",
  notificationAckFailure = "",
  hangFormatInitialize = false,
  enableRequestTimeouts = false,
  invalidJsonPath = "",
  stateWaitFailure = "",
  paperTemplates = [
    { template_id: "xizheng", name: "文科类通用格式", version: "1.0" },
    { template_id: "science_general", name: "理工类通用", version: "1.0" },
  ],
  paperDefaultTemplateId = "xizheng",
  modeVisibility = { format: true, paper: true, reader: true },
  taskpaneUrl = "http://127.0.0.1:3889/taskpane.html",
  availableScreen = { width: 1920, height: 1080, availWidth: 1920, availHeight: 1040 },
  nowMs = Date.now(),
  machine = {
    machine_code: "DCT-1111-2222-3333-4444",
    registration_status: "recorded",
    local_apply_available: true,
  },
} = {}) {
  const { storage, values } = makeStorage();
  const elements = new Map();
  const logs = [];
  const consoleLines = [];
  const bridgeCalls = [];
  const commandRequests = [];
  const notificationAcknowledgements = [];
  const dialogCalls = [];
  const stateWaiters = [];
  const scrollCalls = [];
  const timeouts = [];
  const windowListeners = new Map();
  const documentListeners = new Map();
  let activeDocumentReads = 0;
  let initialStatePending = true;
  let hostGeneration = initialState && initialState.host_ready ? 1 : 0;
  let stateRevision = 1;
  let nextStateWaitFailure = stateWaitFailure;
  let nextNotificationAckFailure = notificationAckFailure;
  let currentMachine = machine;
  let currentNowMs = nowMs;
  const HarnessDate = class extends Date {
    static now() { return currentNowMs; }
  };
  const ids = [
    "preview", "apply", "sync_quick_styles", "format_settings", "add_letterhead", "clear_preview",
    "format_mode", "paper_mode", "reader_mode", "format_mode_tab", "paper_mode_tab", "reader_mode_tab", "reader_error",
    "paper_preview", "paper_apply", "paper_format_settings", "paper_clear_preview", "paper_refresh_templates", "paper_template",
    "paper_message", "paper_error", "paper_warnings", "paper_summary", "paper_rows",
    "format_main_panel",
    "format_scope_mode", "format_page_spec", "format_page_scope",
    "format_scope_picker", "format_scope_trigger", "format_scope_menu", "format_scope_text", "format_scope_whole", "format_scope_pages",
    "letterhead_modal", "letterhead_mark", "letterhead_number_agency", "letterhead_number_year", "letterhead_number_sequence", "letterhead_signer",
    "letterhead_separator", "letterhead_form_error", "letterhead_cancel", "letterhead_confirm",
    "close_panel", "status", "account", "message", "error", "warnings", "notifications_panel", "notifications", "summary", "rows",
    "taskpane_header", "content",
  ];
  for (const id of ids) elements.set(id, makeElement(id));
  const modeTabs = makeElement("mode-tabs");
  elements.set("mode-tabs", modeTabs);
  const content = elements.get("content");
  const contentQuerySelector = content.querySelector.bind(content);
  content.querySelector = (selector) => (
    selector === ".mode-tabs" ? modeTabs : contentQuerySelector(selector)
  );
  elements.get("apply").hidden = hideOfficialApply;
  elements.get("apply").disabled = hideOfficialApply;
  elements.get("format_scope_mode").value = "whole";
  elements.get("format_scope_menu").hidden = true;
  elements.get("format_page_spec").value = "";
  elements.get("format_page_scope").hidden = true;
  elements.get("format_page_spec").focus = () => {};
  elements.get("letterhead_separator").value = "straight";
  elements.get("reader_mode").hidden = true;
  elements.get("paper_mode").hidden = true;
  elements.get("format_main_panel").hidden = false;
  elements.get("content").scrollTop = 80;
  const body = {
    dataset: {},
    scrollTop: 80,
    clientWidth: 380,
    clientHeight: 720,
    scrollWidth: 380,
    scrollHeight: 720,
    tagName: "BODY",
    id: "",
  };
  const document = {
    readyState: "loading",
    visibilityState: "visible",
    documentElement: {
      scrollTop: 80,
      clientWidth: 380,
      clientHeight: 720,
      scrollWidth: 380,
      scrollHeight: 720,
    },
    body,
    activeElement: body,
    addEventListener(name, callback) {
      const listeners = documentListeners.get(name) || [];
      listeners.push(callback);
      documentListeners.set(name, listeners);
    },
    elementFromPoint() {
      return elements.get("taskpane_header").rect.bottom > 0
        ? elements.get("taskpane_header")
        : elements.get("content");
    },
    getElementById(id) {
      return elements.get(id) || null;
    },
    hasFocus() {
      return true;
    },
    createElement(tagName) { return makeElement(tagName); },
    createTextNode(text) { const item = makeElement("TEXT"); item.textContent = String(text); return item; },
  };
  const defaultFormatConfig = {
    styles: [
      { name: "主标题", font: "方正小标宋简体", size: "二号", bold: false, pattern: "", indent: 0, align: "居中" },
      { name: "一级标题", font: "黑体", size: "三号", bold: false, pattern: "{a}、", indent: 2, align: "左对齐" },
      { name: "二级标题", font: "楷体_GB2312", size: "三号", bold: true, pattern: "（{b}）", indent: 2, align: "左对齐" },
      { name: "三级标题", font: "仿宋_GB2312", size: "三号", bold: true, pattern: "{c}.", indent: 2, align: "左对齐" },
      { name: "四级标题", font: "仿宋_GB2312", size: "三号", bold: false, pattern: "（{d}）", indent: 2, align: "左对齐" },
      { name: "正文", font: "仿宋_GB2312", size: "三号", bold: false, pattern: "", indent: 2, align: "两端对齐" },
      { name: "数字", font: "Times New Roman", bold: false },
      { name: "字母", font: "Times New Roman", bold: false },
      { name: "页码设置", font: "宋体", size: "四号", pattern: "— 1 —", align: "奇右|偶左" },
    ],
    page: { width_cm: 21, height_cm: 29.7, margin_top_cm: 3.7, margin_bottom_cm: 3.5, margin_left_cm: 2.8, margin_right_cm: 2.6, lines_per_page: 22, chars_per_line: 28, line_spacing_pt: 28, space_before_line: 0, space_after_line: 0, grid_alignment: "文字对齐字符网络" },
    page_number: { enabled: true, style: "dash", position: "outside", font_name: "宋体", font_size_pt: 14, first_page: true, section_numbering: "continue", offset_from_text_mm: 7 },
  };
  const cloneFormatConfig = (value) => JSON.parse(JSON.stringify(value));
  let activeFormatProfile = {
    profile_id: "system:default",
    name: "系统默认",
    is_system: true,
    revision: 0,
    config_version: "config-1",
    format_config: cloneFormatConfig(defaultFormatConfig),
  };
  function formatProfileResponse() {
    const system = {
      profile_id: "system:default",
      name: "系统默认",
      is_system: true,
      revision: 0,
      config_version: "config-1",
      format_config: cloneFormatConfig(defaultFormatConfig),
    };
    return {
      profiles: activeFormatProfile.profile_id === "system:default"
        ? [system]
        : [system, { ...activeFormatProfile, format_config: undefined }],
      active_profile_id: activeFormatProfile.profile_id,
      active_profile: cloneFormatConfig(activeFormatProfile),
      legacy_imported: false,
    };
  }
  function response(data, { ok = true, status = 200 } = {}) {
    return {
      ok,
      status,
      json: async () => data,
    };
  }
  async function fetch(url, options = {}) {
    const path = new URL(url).pathname;
    const body = options.body ? JSON.parse(options.body) : {};
    if (path === "/v1/log") {
      logs.push(body);
      return response({ ok: true });
    }
    bridgeCalls.push({
      path,
      body,
      cache: options.cache,
      headers: options.headers || {},
    });
    if (path === invalidJsonPath) {
      return { ok: true, status: 200, json: async () => { throw new Error("INVALID_JSON"); } };
    }
    if (path === "/v1/format/default") {
      return response({
        ok: true,
        data: {
          config_version: "config-1",
          format_config: structuredClone(defaultFormatConfig),
        },
      });
    }
    if (path === "/v1/format/profiles/initialize" && hangFormatInitialize) return new Promise(() => {});
    if (path === "/v1/format/profiles/initialize" || path === "/v1/format/profiles") {
      return response({ ok: true, data: formatProfileResponse() });
    }
    if (path === "/v1/format/profiles/active") {
      const data = formatProfileResponse();
      return response({ ok: true, data: {
        active_profile_id: data.active_profile_id,
        active_profile: data.active_profile,
      } });
    }
    if (path === "/v1/paper/templates") {
      return response({
        ok: true,
        data: {
          default_template_id: paperDefaultTemplateId,
          templates: paperTemplates,
        },
      });
    }
    if (path === "/v1/format/profiles/detail") {
      const data = formatProfileResponse();
      return response({ ok: true, data: {
        profile: data.active_profile,
      } });
    }
    if (path === "/v1/bridge/state/wait") {
      if (nextStateWaitFailure) {
        const code = nextStateWaitFailure;
        nextStateWaitFailure = "";
        return response({ ok: false, error_code: code }, { ok: false, status: 400 });
      }
      if (initialStatePending) {
        initialStatePending = false;
        return response({
          ok: true,
          data: {
            timed_out: false,
            generation_changed: false,
            host_generation: hostGeneration,
            state_revision: stateRevision,
            state: initialState,
            machine: currentMachine,
          },
        });
      }
      return await new Promise((resolve, reject) => stateWaiters.push({ resolve, reject }));
    }
    if (path === "/v1/account/notifications/read") {
      notificationAcknowledgements.push(body.notification_ids || []);
      if (nextNotificationAckFailure) {
        const code = nextNotificationAckFailure;
        nextNotificationAckFailure = "";
        return response({ ok: false, error_code: code }, { ok: false, status: 400 });
      }
      return response({
        ok: true,
        data: {
          acknowledged_notification_ids: body.notification_ids || [],
        },
      });
    }
    if (path === "/v1/bridge/command") {
      commandRequests.push(body);
      if (commandFailure) {
        return response(
          { ok: false, error_code: commandFailure },
          { ok: false, status: 400 },
        );
      }
      return response({
        ok: true,
        data: {
          request_id: body.request_id,
          command_sequence: commandRequests.length,
          state_revision: stateRevision + 1,
        },
      });
    }
    throw new Error(`UNEXPECTED_TASKPANE_ROUTE:${path}`);
  }
  const application = {
    PluginStorage: storage,
    ShowDialog(...args) { dialogCalls.push(args); },
    GetTaskPane() {
      return null;
    },
  };
  Object.defineProperty(application, "ActiveDocument", {
    get() {
      activeDocumentReads += 1;
      return null;
    },
  });
  const readerCalls = [];
  const reader = {
    initialize() { readerCalls.push("initialize"); },
    async activate() { readerCalls.push("activate"); },
    deactivate() { readerCalls.push("deactivate"); },
    pauseAndSave() { readerCalls.push("pauseAndSave"); },
  };
  const context = {
    Application: application,
    Date: HarnessDate,
    Event,
    Error,
    JSON,
    Math,
    Object,
    Promise,
    URL,
    location: { href: taskpaneUrl },
    console: {
      log(message) { consoleLines.push(String(message)); },
      warn(message) { consoleLines.push(String(message)); },
      error(message) { consoleLines.push(String(message)); },
    },
    document,
    fetch,
    ...(hangFormatInitialize || enableRequestTimeouts ? {AbortController: class { constructor(){this.signal={};} abort(){this.signal.aborted=true;} }} : {}),
    setTimeout(callback, delay = 0) {
      const timer={callback,delay,cancelled:false};timeouts.push(timer);return timer;
    },
    clearTimeout(timer) { if(timer)timer.cancelled=true; },
    addEventListener(name, callback) {
      const listeners = windowListeners.get(name) || [];
      listeners.push(callback);
      windowListeners.set(name, listeners);
    },
    devicePixelRatio: 1,
    innerHeight: 720,
    innerWidth: 380,
    outerHeight: 720,
    outerWidth: 380,
    screenX: 80,
    screenY: 120,
    screenLeft: 80,
    screenTop: 120,
    screen: {
      width: availableScreen.width,
      height: availableScreen.height,
      availWidth: availableScreen.availWidth,
      availHeight: availableScreen.availHeight,
      availLeft: 0,
      availTop: 0,
    },
    pageXOffset: 0,
    pageYOffset: 0,
    visualViewport: {
      height: 720,
      width: 380,
      offsetTop: 0,
      pageTop: 0,
    },
    getComputedStyle() {
      return {
        display: "block",
        opacity: "1",
        overflow: "visible",
        position: "static",
        transform: "none",
        visibility: "visible",
        zIndex: "auto",
      };
    },
    scrollTo(x, y) {
      scrollCalls.push([x, y]);
    },
    confirm() { return false; },
    DocxToolWpsConfig: transport ? {
      controlBaseUrl: "http://127.0.0.1:9527",
      sessionToken: "test-token",
      modeVisibility,
    } : {},
    DocxToolReader: reader,
  };
  context.window = context;
  context.self = context;
  context.top = context;
  vm.runInNewContext(USER_ERROR_MESSAGES_SOURCE, context, { filename: "user-error-messages.js" });
  vm.runInNewContext(FORMAT_CONFIG_SOURCE, context, { filename: "format-config.js" });
  vm.runInNewContext(PAPER_CLIENT_SOURCE, context, { filename: "paper-client.js" });
  vm.runInNewContext(PAPER_UI_SOURCE, context, { filename: "paper-ui.js" });
  vm.runInNewContext(TASKPANE_MODES_SOURCE, context, { filename: "taskpane/modes.js" });
  vm.runInNewContext(TASKPANE_SOURCE, context, { filename: "taskpane.js" });
  return {
    click(id) {
      elements.get(id).listeners.get("click")();
    },
    dispatchElementEvent(id, name, event = {}) {
      const callback = elements.get(id).listeners.get(name);
      assert.ok(callback, "missing event listener");
      callback(event);
    },
    get activeDocumentReads() { return activeDocumentReads; },
    bridgeCalls,
    commandRequests,
    notificationAcknowledgements,
    dialogCalls,
    consoleLines,
    elements,
    context,
    events: () => logs.map((item) => item.event),
    logs,
    readerCalls,
    document,
    dispatchDocumentEvent(name, event = {}) {
      (documentListeners.get(name) || []).forEach((callback) => callback(event));
    },
    dispatchWindowEvent(name, event = {}) {
      (windowListeners.get(name) || []).forEach((callback) => callback(event));
    },
    flushTimeouts() {
      while (timeouts.length) {const timer=timeouts.shift();if(!timer.cancelled)timer.callback();}
    },
    fireTimeout(delay) {
      const timer = timeouts.find((item) => !item.cancelled && item.delay === delay);
      assert.ok(timer, `No active ${delay}ms timeout`);
      timer.cancelled = true;
      timer.callback();
    },
    activeTimeoutDelays() {
      return timeouts.filter((timer) => !timer.cancelled).map((timer) => timer.delay);
    },
    scrollCalls,
    storage,
    async flushAsync(turns = 12) {
      for (let index = 0; index < turns; index += 1) await Promise.resolve();
    },
    pushState(state, { generationChanged = false, generation, machine: nextMachine } = {}) {
      const waiter = stateWaiters.shift();
      assert.ok(waiter, "TaskPane has no pending state wait request");
      hostGeneration = generation ?? hostGeneration;
      if (nextMachine) currentMachine = nextMachine;
      stateRevision += 1;
      waiter.resolve(response({
        ok: true,
        data: {
          timed_out: false,
          generation_changed: generationChanged,
          host_generation: hostGeneration,
          state_revision: stateRevision,
          state,
          machine: currentMachine,
        },
      }));
    },
    timeoutStateWait() {
      const waiter = stateWaiters.shift();
      assert.ok(waiter, "TaskPane has no pending state wait request");
      waiter.resolve(response({
        ok: true,
        data: {
          timed_out: true,
          generation_changed: false,
          host_generation: hostGeneration,
          state_revision: stateRevision,
          state: initialState,
          machine: currentMachine,
        },
      }));
    },
    failNextStateWait(code) {
      const waiter = stateWaiters.shift();
      assert.ok(waiter, "TaskPane has no pending state wait request");
      waiter.resolve(response({ ok: false, error_code: code }, { ok: false, status: 400 }));
    },
    get stateWaiterCount() { return stateWaiters.length; },
    advanceTime(milliseconds) { currentNowMs += milliseconds; },
    values,
    getActiveFormatConfig() {
      return cloneFormatConfig(activeFormatProfile.format_config);
    },
    setActiveFormatConfig(configValue) {
      activeFormatProfile = {
        ...activeFormatProfile,
        profile_id: "fmt_test_profile",
        name: "测试模板",
        is_system: false,
        revision: Number(activeFormatProfile.revision || 0) + 1,
        format_config: cloneFormatConfig(configValue),
      };
    },
  };
}


export {
  QUICK_STYLES_SOURCE,
  HOST_SOURCE,
  TASKPANE_SOURCE,
  FORMAT_CONFIG_SOURCE,
  PAPER_CLIENT_SOURCE,
  PAPER_UI_SOURCE,
  USER_ERROR_MESSAGES_SOURCE,
  MAIN_SOURCE,
  RIBBON_SOURCE,
  BOOTSTRAP_COMPLETE_SOURCE,
  TASKPANE_KEY,
  TASKPANE_VERSION_KEY,
  sha256,
  makeStorage,
  makeParagraphRange,
  makeComments,
  makeDocument,
  bindingItem,
  paperTocStyles,
  makeHostHarness,
  requestContext,
  completeBootstrap,
  makeElement,
  makeTaskpaneHarness,
  assert,
  createHash,
  webcrypto,
  readFile,
  test,
  vm,
};
