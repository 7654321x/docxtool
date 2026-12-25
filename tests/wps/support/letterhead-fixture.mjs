import { assert, makeHostHarness, requestContext } from "./wps-runtime-harness.mjs";

export const base = "/v1/letterhead/native/";
const rows = (name, star) => ["", "", "", name, "", "", "测发〔2026〕1号\t签发人：张三", ""].map(
  (text, index) => ({ text, star: star && index === 7 }));
const story = (items) => items.map((item) => (item.star ? "\x01" : item.text) + "\r").join("");

// Model the parts of the browser XML DOM used by the Host. The real Flat OPC
// parser, integrity checks and generated DOCX are exercised by the HTTP tests.
class MockParser {
  parseFromString(value) {
    const { items, style, header, defaultStyle } = JSON.parse(value);
    const node = (localName, data) => ({
      localName, namespaceURI: "http://schemas.openxmlformats.org/wordprocessingml/2006/main",
      getElementsByTagNameNS: () => [], data, isEqualNode(other) { return other.data === data; },
    });
    const children = items.map((item) => ({ ...node("p", JSON.stringify(item)),
      getElementsByTagNameNS: (_, name) => name === "*" ? [{ localName: "pStyle", getAttributeNS: () => item.style }] : [] }));
    children.push(node("sectPr", "section"));
    const main = { getAttributeNS: () => "/word/document.xml", getElementsByTagNameNS: () => [{ children }] };
    const styles = { getAttributeNS: () => "/word/styles.xml",
      getElementsByTagNameNS: () => [{ children: [
        { ...node("style", style), getAttributeNS: () => "Normal" },
        ...(items.length > 2 ? [{ ...node("style", "mark"), getAttributeNS: (_, key) => key === "styleId" ? "DCT-LetterheadMark" : defaultStyle || null }] : []),
      ] }] };
    const hf = { ...node("header", header), getAttributeNS: () => "/word/header1.xml" };
    return { getElementsByTagName: () => [], getElementsByTagNameNS: () => [main, styles, hf] };
  }
}

export function makeLetterheadHarness({ existing = false, star = false, fault = "", path = "C:\\fixtures\\sample.docx" } = {}) {
  const previous = existing ? rows("原有机关文件", true) : [];
  const paragraphs = rows("测试机关文件", star);
  const plan = {
    fragment_path: path.startsWith("/") ? "/tmp/wps-head-abc/letterhead.docx" : "C:\\temp\\wps-head-abc\\letterhead.docx",
    bookmark: "WpsHead" + "1".repeat(32), previous, paragraphs, mark_index: 3,
    mark_size_pt: 42, separator_style: star ? "star" : "straight",
  };
  const state = { items: [...previous, {text: "未保存的正文", style: "Title"}, {text: "第二段", style: "Normal"}],
    style: "normal", header: "原页眉" };
  if (fault === "dangling") state.items.at(-1).style = "DCT-LetterheadMark";
  const actions = [];
  const harness = makeHostHarness({ routeOverride: ({ path, body }) => {
    if (!path.startsWith(base)) return null;
    let data = {};
    if (path.endsWith("snapshot-start")) data = { snapshot_id: "snapshot" };
    if (path.endsWith("inspect")) data = { exists: existing, status: existing ? "managed" : "none",
      replaceable: existing, fields: existing ? { mark_text: "原有机关文件" } : null };
    if (path.endsWith("prepare")) {
      data = { ...plan, ...body };
      if (fault === "switch") harness.application.ActiveDocument = { FullName: "C:\\fixtures\\other.docx" };
      if (fault === "edit") state.items[0].text = "外部新输入";
    }
    return { payload: { ok: true, data } };
  }});
  const doc = harness.document;
  harness.context.DOMParser = MockParser;
  const empty = { Count: 0 };
  const section = { PageSetup: { PageWidth: 595, PageHeight: 842, LeftMargin: 80, RightMargin: 73, TopMargin: 106, BottomMargin: 100 },
    Headers: empty, Footers: empty };
  const before = JSON.stringify(state);
  const current = () => story(state.items);
  const record = {
    IsRecordingCustomRecord: false, CustomRecordLevel: 0, CustomRecordName: "",
    StartCustomRecord(label) {
      actions.push("start");
      Object.assign(this, { CustomRecordName: label, CustomRecordLevel: 1, IsRecordingCustomRecord: true });
      if (fault === "start") throw new Error("after record start");
    },
    EndCustomRecord() {
      actions.push("end");
      this.CustomRecordLevel = 0;
      this.IsRecordingCustomRecord = false;
      if (fault === "settle") state.items.at(-1).text += "新输入";
    },
  };
  Object.assign(doc, {
    FullName: path, Name: path ? path.split(/[\\/]/).at(-1) : "文档1", Saved: false,
    ReadOnly: fault === "readonly", ProtectionType: -1, TrackRevisions: false, Application: { UndoRecord: record },
    Sections: { Count: 1, Item: () => section }, Fields: empty, Tables: empty, Hyperlinks: empty,
    Footnotes: empty, Endnotes: empty, InlineShapes: empty, Shapes: empty, Bookmarks: empty,
    Paragraphs: {
      get Count() { return state.items.length; },
      Item(index) {
        const start = story(state.items.slice(0, index - 1)).length;
        const item = state.items[index - 1];
        return { Range: { ...doc.Range(start, start + story([item]).length), InlineShapes: { Count: item.star ? 1 : 0 },
          Borders: { Item: () => ({ Color: 255, LineStyle: 1 }) } } };
      },
    },
    Range(start, end) {
      return { Start: start, End: end, Text: current().slice(start, end),
        Font: { Color: fault === "color" ? 0 : 255, Size: 42 },
        InsertFile(...args) {
          assert.deepEqual([start, end], [0, 0]);
          assert.deepEqual(args, [plan.fragment_path, plan.bookmark, false, false, false]);
          actions.push("insert");
          if (fault === "nochange") throw new Error("import refused");
          state.items.unshift(...paragraphs);
          if (fault === "lost-record") record.EndCustomRecord();
          if (fault === "partial" || fault === "undo-fail") throw new Error("COM after insert");
          if (fault === "switch-after") harness.application.ActiveDocument = { FullName: "C:\\fixtures\\other.docx" };
          if (fault === "extra") state.items.splice(paragraphs.length, 0, { text: "" });
          if (fault === "style") state.style = "altered";
          if (fault === "default") state.defaultStyle = "1";
          if (fault === "title") state.items.at(-2).style = "Heading1";
          if (fault === "header") state.header = "替换的页眉";
          if (fault === "anchor") state.items.at(-1).field = "changed";
          if (fault === "mixed") state.items.at(-1).text += "外部新输入";
        },
        Delete() {
          actions.push("delete");
          assert.equal(start, story(paragraphs).length);
          assert.equal(end, start + story(previous).length);
          state.items.splice(paragraphs.length, previous.length);
        },
      };
    },
    Undo(n) {
      actions.push("undo");
      assert.equal(n, 1);
      if (fault === "undo-fail") return false;
      delete state.defaultStyle;
      Object.assign(state, JSON.parse(before));
      return true;
    },
    Save() { assert.fail("must not save"); }, SaveAs2() { assert.fail("must not convert"); },
    Close() { assert.fail("must not close"); },
  });
  Object.defineProperties(doc, {
    WordOpenXML: { get: () => JSON.stringify(state) },
    Content: { get: () => doc.Range(0, current().length) },
  });
  const submit = async (context = {}) => harness.runtime.runCommand("add_letterhead", {
    ...requestContext("add_letterhead", "request-letterhead"), letterhead: {
      mark_text: "测试机关文件", document_number: "测发〔2026〕1号", signer: "张三",
      separator_style: plan.separator_style, replace_existing: existing,
    }, ...context,
  });
  return Object.assign(harness, { state, actions, submit, before, plan });
}
