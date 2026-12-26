import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { readFile } from "node:fs/promises";
import test from "node:test";
import vm from "node:vm";
import { MessageChannel } from "node:worker_threads";
import { makeHostHarness, requestContext } from "./support/wps-runtime-harness.mjs";

const hash = (s) => createHash("sha256").update(s, "utf8").digest("hex");
const source = await readFile(new URL("../../src/apps/wps/host_runtime/native_formatter.js", import.meta.url), "utf8");
const window = {};
vm.runInNewContext(source, { window }, { filename: "native_formatter.js" });
const { apply, prepareNewPageBoxes } = window.DocxToolNativeFormatter;
const coll = (values = []) => ({ get Count() { return values.length; }, Item(i) {
  assert.ok(i >= 1 && i <= values.length, "1-based live WPS collection"); return values[i - 1];
} });
function fixture(texts = ["甲😀","甲😀"]) {
  const events = [], model = { texts, userEdit: "", rev: "", callCount: 0, saved: false };
  let afterSet = null, saveImpl = () => { model.saved = true; };
  function tracked(tag, initial) {
    return new Proxy({ ...initial }, { set(obj, key, value) {
      events.push(tag + "." + key); obj[key] = value; if (afterSet) afterSet(tag, key, obj);
      return true;
    } });
  }
  const style = (name) => ({ NameLocal: name, BuiltIn: -1, Font: tracked("style", { Size: 12, Bold: 0 }),
    ParagraphFormat: tracked("style", { Alignment: 0 }), Priority: 99, Visibility: 0 });
  const normal = style("正文"), heading = style("标题 1"), title = style("Docxtool Title");
  title.BuiltIn = 0; title.BaseStyle = normal;
  const styles = new Map([[-1, normal], [-2, heading], ["Docxtool Title", title], ["正文", normal], ["标题 1", heading]]);
  const page = tracked("page", { PageWidth: 600, PageHeight: 802, LayoutMode: 1, CharsLine: 28, LinesPage: 22 });
  const base = (i) => model.texts.slice(0, i).reduce((acc, s) => acc + s.length + 1, 0);
  function range(start, end, value) { return { Start: start, End: end, Text: value }; }
  const pars = model.texts.map((_, i) => {
    const fmt = tracked("p" + i, { Alignment: 0, LineSpacingRule: 0, LineSpacing: 10, KeepWithNext: 0, PageBreakBefore: 0 });
    const paragraph = { _style: normal, get Style() { return this._style; }, set Style(s) {
      events.push("p" + i + ".Style"); this._style = s;
      if (afterSet) afterSet("p" + i, "Style", s);
    }, get Range() {
      const text = model.texts[i] + "\r";
      return { ...range(base(i), base(i) + text.length, text), ParagraphFormat: fmt, Tables: coll(), InlineShapes: coll(model.picture ? [{}] : []) };
    } };
    return paragraph;
  });
  const fonts = new Map();
  for (let i = 0; i < model.texts.length; i++) {
    let pos = base(i);
    for (const c of model.texts[i]) {
      fonts.set(pos, tracked("f" + pos, { Size: c === "😀" ? 14 : 12, Bold: 0, NameFarEast: "宋体" })); pos += c.length;
    }
  }
  const mainText = () => model.texts.map((t) => t + "\r").join("");
  const doc = {
    FullName: "X:\\Controlled\\in-place.docx", ReadOnly: false, ProtectionType: -1, TrackRevisions: 0,
    get Saved() { return model.saved; },
    get Content() { return range(0, mainText().length, mainText()); },
    get WordOpenXML() {
      return JSON.stringify([model.texts, model.userEdit, model.rev, pars.map((p) => [p.Style.NameLocal, p.Range.ParagraphFormat]),
        [...fonts.values()], page, normal.Font, heading.Font, title.Font, this.Comments.Item(1).Scope.Start]);
    },
    Paragraphs: coll(pars), Styles: { Item(k) { assert.ok(styles.has(k)); return styles.get(k); } },
    Sections: coll([{ PageSetup: page, Headers: coll([{ Exists: -1, LinkToPrevious: 0, Range: range(0, 4, "页眉内容"), Shapes: coll() }]),
      Footers: coll([{ Exists: false }]) }]),
    Tables: coll([{ Range: range(0, 2, "单元") }]), Comments: coll([{ Scope: range(0, 1, "甲"), Range: range(0, 2, "批注") }]),
    Footnotes: coll([{ Reference: range(0, 1, "*"), Range: range(0, 2, "脚注") }]), Endnotes: coll(),
    Fields: coll([{ Code: range(0, 4, "PAGE"), Result: range(0, 1, "1"), Type: 33 }]),
    Bookmarks: coll([{ Name: "Mark", Range: range(0, 1, "甲") }]),
    Hyperlinks: coll([{ Range: range(0, 1, "甲"), Address: "about:blank", SubAddress: "" }]),
    InlineShapes: coll([{ Range: range(0, 1, "\u0001"), Type: 3 }]), Shapes: coll([{ Anchor: range(0, 1, "甲"), Type: 1 }]),
    Range(start, end) {
      const text = mainText().slice(start, end);
      const selected = [...fonts].filter(([n]) => n >= start && n < end).map(([, f]) => f);
      const font = new Proxy({}, { get(_, k) {
        if (!selected.length) return undefined;
        return selected.every((f) => f[k] === selected[0][k]) ? selected[0][k] : 9999999;
      }, set(_, k, v) { selected.forEach((f) => { f[k] = v; }); return true; } });
      return { ...range(start, end, text), Font: font };
    },
    Save() { events.push("save"); model.callCount++; return saveImpl(); },
  };
  const row = (i) => ({
    source_index: i, output_index: i, host_paragraph_index: i, range_start: base(i), range_end: base(i) + model.texts[i].length + 1,
    text_length_utf16: model.texts[i].length, text_sha256: hash(model.texts[i]), style_id: "Heading1", style_name: "heading 1",
    format: { Alignment: 1, LineSpacingRule: 4, LineSpacing: 28.05, KeepWithNext: true },
    runs: [{ start_utf16: 0, end_utf16: model.texts[i].length, text_sha256: hash(model.texts[i]), font: { Size: 16, Bold: true } }],
  });
  const plan = { kind: "wps_native_format_plan", schema_version: 1, document_identity: hash(doc.FullName), host_generation: 1,
    document_revision: hash(doc.WordOpenXML), scope_mode: "whole", paragraphs: model.texts.map((_,i)=>row(i)), styles: [],
    sections: [{ section_index: 0, format: { PageWidth: 595.3, PageHeight: 841.9, LayoutMode: 1, CharsLine: 28, LinesPage: 22 } }] };
  const opts = { document: doc, plan, hashText: hash, assertCurrent() { return true; },
    beforeSave() { events.push("journal"); return { status: "commit_started" }; } };
  return { opts, doc, model, events, styles, page, fonts,
    afterSet(callback) { afterSet = callback; }, save(callback) { saveImpl = callback; } };
}


function tableApplyFixture(f = fixture(["表😀", "普通正文"])) {
  const doc = f.doc, p = doc.Paragraphs.Item(1), initial = p.Range;
  const row = {HeadingFormat: 0, Cells: coll([{ Range:{ ...initial, Paragraphs:coll([p]) } }])};
  const original = {PreferredWidthType:1, PreferredWidth:12, TopPadding:2,
    RightPadding:4, LeftPadding:6, BottomPadding:8};
  const table = {...original, Range:initial, Rows:coll([row]), NestingLevel:1};
  doc.Tables = coll([table]);
  Object.defineProperty(p,"Range",{get:()=>({...initial,Tables:doc.Tables})});
  const prior = Object.getOwnPropertyDescriptor(doc,"WordOpenXML").get;
  Object.defineProperty(doc,"WordOpenXML",{get() {
    return prior.call(doc) + JSON.stringify([Object.keys(original).map(k=>table[k]), row.HeadingFormat]);
  }});
  doc.Undo = (count) => {
    assert.equal(count,1);
    f.events.push("table_undo");
    Object.assign(table,original);
    row.HeadingFormat = 0;
    initial.ParagraphFormat.Alignment = 0;
    doc.Range(0,3).Font.Bold = 0;
    return true;
  };
  const action = {row_index:0,cell_index:0,paragraph_index:0,host_paragraph_index:0,
    range_start:0,range_end:4,text_length_utf16:3,text_sha256:hash(f.model.texts[0]),bold:true,alignment:1};
  const spec = {table_index:0,width_pct:87.5,header_repeat:true,
    padding_pt:{top:0,left:0,right:0,bottom:0},paragraphs:[action]};
  Object.assign(f.opts.plan,{document_revision:hash(doc.WordOpenXML),sections:[],paragraphs:[],tables:[spec]});
  f.opts.verifyStructure = ({wordOpenXml}) => wordOpenXml===doc.WordOpenXML;
  return {...f, table, row, spec, action};
}

test("table: whole-document foreground/silent reuse the same in-place undo and verify stage", async () => {
  for (const quiet of [true,false]) {
    const f = tableApplyFixture(), h = phaseHarness(f,quiet), record = f.doc.Application.UndoRecord;
    let opened = 0, closed = 0;
    const start = record.StartCustomRecord, end = record.EndCustomRecord;
    record.StartCustomRecord = label => {opened++;start(label);};
    record.EndCustomRecord = () => {closed++;end();};
    const before = f.doc.WordOpenXML, text = f.doc.Content.Text;
    const result = await h.run();
    assert.equal(result.applied,true);
    assert.equal(result.saved,false);
    assert.deepEqual([opened,closed],[1,1]);
    assert.ok(h.notes.some(n=>n.checkpoint==="structure_passed"));
    assert.ok(h.notes.some(n=>n.checkpoint==="native_stage_completed" && n.stage==="structures"));
    assert.equal(f.doc.Content.Text,text);
    assert.equal(f.table.PreferredWidthType,2);
    assert.equal(f.table.PreferredWidth,87.5);
    for (const side of ["Top","Bottom","Left","Right"]) assert.equal(f.table[side+"Padding"],0);
    assert.equal(f.row.HeadingFormat,true);
    assert.equal(f.doc.Paragraphs.Item(1).Range.ParagraphFormat.Alignment,1);
    assert.equal(f.doc.Range(0,3).Font.Bold,true);
    assert.equal(f.doc.Range(4,5).Font.Bold,0);
    assert.equal(f.model.callCount,0);
    if (quiet) assert.equal(h.ticks.length,0);
    assert.equal(f.doc.Undo(1),true);
    assert.equal(f.doc.WordOpenXML,before);
  }
});

test("table: malformed scope, anchors and unauthorized properties fail before any write", async () => {
  for (const corrupt of [
    f=>{f.opts.plan.scope_mode="selected";},
    f=>{f.action.text_sha256=hash("别的内容");},
    f=>{f.action.range_end++;}, f=>{f.action.row_index=1;},
    f=>{f.spec.width_pct=101;}, f=>{f.spec.padding_pt.top=-1;},
    f=>{f.spec.Text="替换";}, f=>{f.table.NestingLevel=2;},
    f=>{delete f.opts.verifyStructure;},
  ]) {
    const f=tableApplyFixture(), h=phaseHarness(f,true), before=f.doc.WordOpenXML;
    corrupt(f);
    await assert.rejects(h.run(),/WPS_NATIVE_(PLAN_INVALID|PROTECTED_RANGE|PLAN_SECTION_STRUCTURE_UNSUPPORTED)/);
    assert.equal(f.doc.WordOpenXML,before);
    assert.deepEqual(f.events,[]);
  }
});

test("table: failed COM setter or rejected post-write structure rolls back once", async () => {
  for (const fault of ["write","proof"]) {
    const f=tableApplyFixture(), h=phaseHarness(f,true), before=f.doc.WordOpenXML;
    if (fault==="proof") f.opts.verifyStructure=()=>false;
    else {
      let top=f.table.TopPadding;
      Object.defineProperty(f.table,"TopPadding",{get:()=>top,set(v){top=v;if(v===0) throw Error("write failed");}});
    }
    await assert.rejects(h.run(),e=>e.rolledBack && !e.recoveryRequired &&
      e.message===(fault==="write"?"WPS_NATIVE_HOST_FAILURE":"WPS_NATIVE_PRESERVATION_MISMATCH"));
    assert.equal(f.doc.WordOpenXML,before);
    assert.equal(f.events.filter(e=>e==="table_undo").length,1);
  }
});

test("table: scoped Chinese line-break properties preserve explicit OFF independently of alignment", async () => {
  const f=tableApplyFixture(), h=phaseHarness(f,true);
  const format=f.doc.Paragraphs.Item(1).Range.ParagraphFormat;
  Object.assign(format,{FarEastLineBreakControl:0,HangingPunctuation:-1});
  delete f.action.bold;
  delete f.action.alignment;
  Object.assign(f.action,{far_east_line_break:true,hanging_punctuation:false});
  f.opts.plan.tables=[{table_index:0,paragraphs:[f.action]}];
  f.opts.plan.document_revision=hash(f.doc.WordOpenXML);
  assert.equal((await h.run()).applied,true);
  assert.equal(format.FarEastLineBreakControl,true);
  assert.equal(format.HangingPunctuation,false);
  assert.equal(format.Alignment,0);
  assert.equal(f.doc.Range(0,3).Font.Bold,0);
});

test("table: one undo owns the non-default text grid, cells and centered page numbers in both modes",async()=>{
  for (const quiet of [true,false]) {
    const grid=gridApplyFixture(), page=grid.pageBox.page;
    const sections=grid.opts.plan.sections, clearGrid=grid.doc.Undo;
    const f=tableApplyFixture(grid), h=phaseHarness(f,quiet), doc=f.doc;
    const record=doc.Application.UndoRecord, start=record.StartCustomRecord, end=record.EndCustomRecord;
    const boxes=f.opts.plan.page_boxes;
    boxes.pop();
    for (const box of boxes) Object.assign(box,{position:"center",alignment:1,indent_side:"center",
      indent_chars:0,font_name:"宋体",font_size_pt:12.5});
    sections[0].text_grid={chars:30,lines:24,line_pitch:520,char_space:3037};
    f.opts.plan.sections=sections;
    // Start with a consistent physical pitch so the mock's Undo can restore it.
    page.LinesPage=35;
    const initialPage={...page}, initialGrid=page.LinesPage;
    const normal=doc.Styles.Item(-1), initialSize=normal.Font.Size;
    const before=doc.WordOpenXML, undoCells=doc.Undo;
    f.opts.plan.document_revision=hash(before);
    const events=[];
    record.StartCustomRecord=name=>{events.push("open");start(name);};
    record.EndCustomRecord=()=>{
      assert.equal(page.LinesPage,24);
      assert.equal(page.CharsLine,30);
      assert.equal(f.table.PreferredWidth,87.5);
      assert.equal(f.row.HeadingFormat,true);
      assert.equal(doc.Range(0,3).Font.Bold,true);
      assert.deepEqual(f.pageBox.created.map(s=>[s.Left,s.TextFrame.TextRange.Font.Size]),[[-999995,12.5],[-999995,12.5]]);
      events.push("close");end();
    };
    f.opts.verifyStructure=({wordOpenXml})=>{
      assert.equal(wordOpenXml,doc.WordOpenXML);
      assert.match(wordOpenXml,/linePitch="520"/);
      events.push("proof");
      return true;
    };
    doc.Undo=count=>{
      events.push("undo");
      assert.equal(count,1);
      clearGrid(count);
      Object.assign(page,initialPage);
      page.LinesPage=initialGrid;
      normal.Font.Size=initialSize;
      return undoCells(count);
    };
    assert.equal((await h.run()).applied,true);
    assert.deepEqual(events,["open","close","proof"]);
    assert.equal(f.model.callCount,0);
    if (quiet) assert.equal(h.ticks.length,0);
    assert.ok(doc.Undo(1));
    assert.equal(doc.WordOpenXML,before);
    assert.equal(f.pageBox.created.length,0);
    assert.equal(f.table.PreferredWidth,12);
    assert.equal(doc.Range(0,3).Font.Bold,0);
    assert.deepEqual(events,["open","close","proof","undo"]);
  }
});

function newStyleFixture() {
  const f = fixture();
  const title = f.styles.get("Docxtool Title");
  f.styles.delete("Docxtool Title");
  const state = Object.getOwnPropertyDescriptor(f.doc, "WordOpenXML").get;
  Object.defineProperty(f.doc, "WordOpenXML", { get() {
    return state.call(this) + String(f.styles.has("Docxtool Title"));
  } });
  let recording = false;
  f.doc.Application = { UndoRecord: {
    get IsRecordingCustomRecord() { return recording; },
    StartCustomRecord() { recording = true; f.events.push("begin_undo"); },
    EndCustomRecord() { recording = false; f.events.push("end_undo"); },
  } };
  f.doc.Undo = () => { f.events.push("undo"); return f.styles.delete("Docxtool Title"); };
  f.doc.Styles.Add = (name, type) => {
    assert.ok(recording);
    assert.equal(name, "Docxtool Title");
    assert.equal(type, 1);
    title.Type = type;
    f.events.push("add_style"); f.styles.set(name, title);
    return title;
  };
  f.opts.plan.styles = [{ style_id: "DCT-Title", name: "Docxtool Title", source_exists: false,
    source_name: null, create_native: true, based_on: "Normal", format: { Alignment: 1 },
    font: { Size: 22 }, gallery: { Visibility: false } }];
  Object.assign(f.opts.plan.paragraphs[0], { style_id: "DCT-Title", style_name: "Docxtool Title" });
  f.opts.plan.document_revision = hash(f.doc.WordOpenXML);
  return f;
}

test("WPS creates a missing catalog style and binds before one native Save", async () => {
  const f = newStyleFixture();
  const stages = [];
  f.opts.onCheckpoint = (details) => stages.push(details);
  assert.ok((await apply(f.opts)).saved);
  assert.equal(f.doc.Paragraphs.Item(1).Style.NameLocal, "Docxtool Title");
  assert.equal(f.styles.get("Docxtool Title").Font.Size, 22);
  assert.equal(f.model.callCount, 1);
  assert.deepEqual(f.events.filter((v) => ["begin_undo", "add_style", "p0.Style", "end_undo", "journal", "save"].includes(v)),
    ["begin_undo", "add_style", "p0.Style", "end_undo", "journal", "save"]);
  assert.equal(stages.find((row) => row.checkpoint === "styles_created").style_count, 1);
});

test("WPS validates paragraphs before creating styles and undoes throwing Styles.Add without saving", async () => {
  const invalid = newStyleFixture();
  invalid.opts.plan.paragraphs[1].text_sha256 = hash("no match");
  await assert.rejects(apply(invalid.opts), /PARAGRAPH_CHANGED/);
  assert.deepEqual(invalid.events, []);
  const failed = newStyleFixture(), original = failed.doc.WordOpenXML;
  const add = failed.doc.Styles.Add;
  failed.doc.Styles.Add = (...args) => { add(...args); throw new Error("PRIVATE"); };
  await assert.rejects(apply(failed.opts), (e) => e.message === "WPS_NATIVE_HOST_FAILURE" && e.rolledBack && !e.recoveryRequired);
  assert.deepEqual(failed.events, ["begin_undo", "add_style", "end_undo", "undo"]);
  assert.equal(failed.doc.WordOpenXML, original);
  assert.equal(failed.model.callCount, 0);
});

// Writer 12.1.0.29690 inserts absent heading styles on first Item(-2…-5).
// The remapped IDs can also change an existing footer with no user edit.
function lazyHeadingFixture({ silent = true, throwOn = null } = {}) {
  const f = asyncFixture(), lookups = [], notes = [];
  const { doc, opts, styles } = f;
  opts.refreshParagraphs = !silent;
  opts.onCheckpoint = entry => notes.push(entry);
  styles.delete(-2); styles.delete("标题 1");
  const add = doc.Styles.Add;
  doc.Styles.Add = name => {
    const stage = add(name);
    stage.ParagraphFormat.Alignment = 0;
    return stage;
  };
  const get = doc.Styles.Item;
  doc.Styles.Item = key => {
    if (Number.isInteger(key) && key <= -2 && key >= -5 && !styles.has(key)) {
      lookups.push([key, doc.Application.UndoRecord.IsRecordingCustomRecord]);
      styles.set(key, { NameLocal: "标题 " + (-1-key), BuiltIn: -1, BaseStyle: styles.get(-1),
        Font: { Size: 12 }, ParagraphFormat: { Alignment: 0 }, Visibility: false });
      if (key === throwOn) throw new Error("COM lookup failed after mutation");
    }
    return get(key);
  };
  opts.plan.styles = [1,2,3,4].map(level => ({
    style_id: "Heading" + level, name: "heading " + level, source_exists: false,
    source_name: null, based_on: "Normal", font: { Size: 15 + level },
    format: { Alignment: 1 }, gallery: { Visibility: true }
  }));
  Object.assign(opts.plan.paragraphs[0], { style_id: "Heading1", style_name: "heading 1" });
  const before = doc.WordOpenXML;
  opts.plan.document_revision = hash(before);
  return { ...f, lookups, notes, before };
}

test("missing builtin headings first materialize inside one silent or animated UndoRecord", async () => {
  for (const silent of [true, false]) {
    const f = lazyHeadingFixture({ silent });
    assert.ok((await f.run()).applied);
    assert.deepEqual(f.lookups, [-2,-3,-4,-5].map(id => [id,true]));
    assert.equal(f.notes.find(n => n.property_action === "defer_builtin_headings").style_count, 4);
    assert.equal(f.notes.some(n => n.checkpoint === "styles_created"), false);
    assert.equal(f.doc.Paragraphs.Item(1).Style, f.styles.get(-2));
    assert.equal(f.labels.length, 1);
    for (const level of [1,2,3,4]) {
      const heading = f.styles.get(-1-level);
      assert.equal(heading.Font.Size, 15 + level);
      assert.equal(heading.ParagraphFormat.Alignment, 1);
      assert.equal(heading.Visibility, true);
    }
    assert.equal(f.model.callCount, 0);
    assert.ok(f.doc.Undo(1));
    assert.equal(f.doc.WordOpenXML, f.before);
  }
});

test("rejected or cancelled preflight must not materialize missing builtin headings", async () => {
  for (const action of ["paragraph", "invalid", "cancel"]) {
    const f = lazyHeadingFixture({ silent: false });
    if (action === "paragraph") f.opts.plan.paragraphs[1].text_sha256 = hash("mismatch");
    if (action === "invalid") f.opts.plan.styles[3].font = { Unknown: 1 };
    if (action === "cancel") f.opts.onCheckpoint = x => {
      if (x.checkpoint === "preflight_passed") f.cancel();
    };
    await assert.rejects(f.run(), e => !e.nativeEvidence.write_attempted);
    assert.deepEqual(f.lookups, []);
    assert.equal(f.labels.length, 0);
    assert.equal(f.doc.WordOpenXML, f.before);
  }
});

test("a failing missing builtin lookup rolls back only this undo group without saving", async () => {
  const f = lazyHeadingFixture({ throwOn: -3 });
  await assert.rejects(f.run(), e => e.message === "WPS_NATIVE_STYLE_UNAVAILABLE" && e.rolledBack && !e.recoveryRequired);
  assert.deepEqual(f.lookups, [[-2,true],[-3,true]]);
  assert.equal(f.events.filter(x => x === "undo-ours").length, 1);
  assert.equal(f.model.callCount, 0);
  assert.equal(f.doc.WordOpenXML, f.before);
});

test("WPS gallery visibility is set after paragraph bindings that reset it", async () => {
  const f = fixture();
  const heading = f.styles.get(-2);
  heading.Visibility = true;
  f.opts.plan.styles = [{ style_id: "Heading1", name: "heading 1", source_exists: true,
    source_name: "heading 1", based_on: null, format: {}, font: {}, gallery: { Visibility: true } }];
  f.afterSet((tag, key, style) => {
    if (key === "Style" && style === heading) style.Visibility = false;
  });
  await apply(f.opts);
  assert.equal(heading.Visibility, true);
  assert.equal(f.model.callCount, 1);
});

function pageBoxFixture() {
  const created = [], events = [];
  const page = {}, headers = [false, false, false].map((Exists) => ({ Exists }));
  const footers = [9, 11, 8].map((story) => ({
    Exists: false, LinkToPrevious: false,
    Range: { StoryType: story, Text: "\r", Start: 0, Duplicate: { StoryType: story,
      SetRange(Start, End) { Object.assign(this, { Start, End }); }, Collapse(mode) { assert.equal(mode, 1); } }, ParagraphFormat: {} },
    Shapes: { get Count() { return created.length; }, Item(i) { return created[i - 1]; }, AddTextbox(_, x, y, width, height, anchor) {
      assert.deepEqual([x, y, width, height], [0, 0, 144, 144]);
      const fields = [], state = { Text: "", Start: 0, Font: {}, ParagraphFormat: {}, Duplicate: {
        SetRange(start, end) { assert.equal(start, end); assert.equal(start, 2); },
      } };
      state.Fields = { ...coll(fields), get Count() { return fields.length; }, Add(_, Type, code, preserve) {
        assert.equal(code, ""); assert.equal(preserve, false);
        fields.push({ Type, Code: { Text: " PAGE  " } });
        state.Text = state.Text.slice(0, 2) + "1" + state.Text.slice(2);
      } };
      const shape = { Type: 17, Anchor: { ...anchor, StoryType: story }, WrapFormat: {}, Fill: {}, Line: {},
        Delete() { assert.ok(created.includes(shape)); created.splice(created.indexOf(shape), 1); },
        TextFrame: { TextRange: state } };
      created.push(shape);
      footers.find((footer) => footer.Range.StoryType === story).Exists = true;
      return shape;
    } },
  }));
  const doc = { Sections: coll([{ PageSetup: page, Headers: coll(headers), Footers: coll(footers) }]),
    Save() { events.push("save"); } };
  const boxes = ["default", "first", "even"].map((kind) => ({
    kind, alignment: kind === "even" ? 0 : 2, indent_side: kind === "even" ? "left" : "right", indent_chars: 1,
    font_name: "native font", font_size_pt: 14, bold: false, shape_name: "DocxTool Page Number", prefix: "— ", suffix: " —",
  }));
  return { doc, boxes, page, headers, footers, created, events };
}

test("new page-box writer uses the anchored story and dynamic PAGE, not the cross-story shape count", () => {
  const f = pageBoxFixture(), transaction = prepareNewPageBoxes(f.doc, f.boxes);
  assert.equal(f.created.length, 0);
  transaction.write(); transaction.verify();
  assert.deepEqual(f.created.map((s) => s.Anchor.StoryType), [9, 11, 8]);
  assert.equal(f.created[2].TextFrame.TextRange.ParagraphFormat.CharacterUnitLeftIndent, 1);
  assert.deepEqual(f.events, []);
  assert.throws(() => transaction.write(), /PLAN_INVALID/);
  f.created[2].Anchor.StoryType = 9;
  assert.throws(() => transaction.verify(), /READBACK_MISMATCH/);
});

test("the page-box writer refuses existing stories, duplicate kinds and unrecognized text before writing", () => {
  for (const conflict of [
    (f) => { f.headers[0].Exists = true; },
    (f) => { f.footers[2].Exists = true; },
    (f) => { f.boxes[2] = f.boxes[1]; },
    (f) => { f.boxes[1].prefix = "arbitrary text"; },
  ]) {
    const f = pageBoxFixture(); conflict(f);
    assert.throws(() => prepareNewPageBoxes(f.doc, f.boxes).write());
    assert.equal(f.created.length, 0);
    assert.deepEqual(f.page, {});
    assert.deepEqual(f.events, []);
  }
});

test("the page-box writer recognizes WPS virtual primary stories without opening existing content", () => {
  const virtual = () => ({ Exists: true, Shapes: coll(), Range: {
    Text: "\r", Fields: coll(), InlineShapes: coll(), Tables: coll(),
  } });
  const f = pageBoxFixture();
  Object.assign(f.headers[0], virtual());
  const footer = virtual();
  Object.assign(f.footers[0], { Exists: true });
  Object.assign(f.footers[0].Range, footer.Range);
  assert.ok(prepareNewPageBoxes(f.doc, f.boxes));
  f.headers[0].Range.Fields = coll([{}]);
  assert.throws(() => prepareNewPageBoxes(f.doc, f.boxes).write(), /PROTECTED_RANGE/);
  assert.deepEqual(f.page, {});
});

function alternativePageNumbers(style, position) {
  const f = pageBoxFixture();
  if (position !== "outside") f.boxes.pop();
  for (const box of f.boxes) {
    if (position !== "outside") Object.assign(box, {
      position, alignment: {left: 0, center: 1, right: 2}[position], indent_side: position, indent_chars: 0,
    });
    if (style === "dash") continue;
    delete box.prefix; delete box.suffix; delete box.shape_name;
    box.style = style;
    const footer = f.footers[{default: 0, first: 1, even: 2}[box.kind]];
    const range = footer.Range, fields = [];
    Object.assign(range, { Start: 17, Font: {} });
    Object.defineProperty(range, "End", { get() { return range.Start + range.Text.length; } });
    Object.defineProperty(range, "Duplicate", { get() { return {
      Start: range.Start, StoryType: range.StoryType,
      SetRange(Start, End) {
        Object.assign(this, { Start, End, at: Start - range.Start });
      },
      Delete() {
        assert.equal(this.Start, range.Start); assert.equal(this.End, range.End - 1);
        fields.splice(0); range.Text = "\r";
      },
      set Text(text) {
        assert.equal(this.at, 0);
        assert.equal(range.Text, "\r");
        range.Text = text + "\r";
      },
    }; } });
    range.Fields = { get Count() { return fields.length; }, Item(i) { return fields[i-1]; },
      Add(at, Type, code, preserve) {
        assert.equal(code, ""); assert.equal(preserve, false);
        footer.Exists = true;
        const token = Type === 33 ? "4" : "15";
        fields.unshift({ Type, Code: { Text: Type === 33 ? " PAGE " : " NUMPAGES " } });
        range.Text = range.Text.slice(0, at.at) + token + range.Text.slice(at.at);
      },
    };
  }
  return f;
}

for (const position of ["outside", "center", "left", "right"]) {
  for (const style of ["dash", "plain", "cn", "cn_total"]) {
    test("native dynamic page number " + style + " @ " + position, () => {
      const f = alternativePageNumbers(style, position), op = prepareNewPageBoxes(f.doc, f.boxes);
      op.write(); op.verify(); op.verifyFresh();
      assert.equal(f.page.OddAndEvenPagesHeaderFooter, position === "outside" ? -1 : 0);
      assert.equal(f.page.DifferentFirstPageHeaderFooter, -1);
      assert.equal(f.footers[2].Exists, position === "outside");
      if (style === "dash") {
        assert.equal(f.created[0].Left, {left: -999998, center: -999995, right: -999996, outside: -999993}[position]);
        f.created[0].Left = 0;
      } else {
        assert.equal(f.created.length, 0);
        const range = f.footers[1].Range;
        assert.equal(range.Text, {plain: "4", cn: "第 4 页", cn_total: "第 4 页 共 15 页"}[style] + "\r");
        range.Fields.Item(range.Fields.Count).Code.Text = " DATE ";
      }
      assert.throws(() => op.verifyFresh(), /READBACK_MISMATCH/);
    });
  }
}

test("native page numbers reject mixed or unowned templates before creating a field", () => {
  for (const change of [
    (f) => { f.boxes[0].style = "unknown"; },
    (f) => { f.boxes[0].style = "plain"; },
    (f) => { f.boxes[0].prefix = "extra"; },
    (f) => { f.boxes[0].position = "right"; },
    (f) => { f.footers[1].Exists = true; f.footers[1].Range.Text = "other"; },
  ]) {
    const f = alternativePageNumbers("cn", "center");
    change(f);
    assert.throws(() => prepareNewPageBoxes(f.doc, f.boxes).write());
    assert.equal(f.footers[0].Range.Fields.Count, 0);
    assert.deepEqual(f.page, {});
  }
});

function enablePageMarkers(doc) {
  const markers = [];
  doc.Bookmarks = {
    get Count() { return markers.length; },
    Item(i) { return markers[i-1]; },
    Add(Name, { Start, End, StoryType }) {
      assert.equal(Start, End);
      const marker = { Name, Range: { Start, End, StoryType }, Delete() {
        assert.ok(markers.includes(marker)); markers.splice(markers.indexOf(marker), 1);
      } };
      markers.push(marker);
      return marker;
    },
  };
  return markers;
}

function refreshBoxes(f) {
  return f.boxes.map((box) => ({ ...box, font_size_pt: 17, font_name: "refreshed", replaces: { ...box } }));
}

for (const style of ["plain", "cn", "cn_total", "dash"]) {
  test("owned " + style + " fields are rebuilt in place, markers and unrelated bookmarks survive", () => {
    const f = alternativePageNumbers(style, "outside"), markers = enablePageMarkers(f.doc);
    const business = f.doc.Bookmarks.Add("Business", { Start: 2, End: 2, StoryType: 1 });
    const create = prepareNewPageBoxes(f.doc, f.boxes);
    create.write(); create.verifyFresh();
    const original = markers.slice(1);
    assert.equal(original.length, 3);
    const refresh = prepareNewPageBoxes(f.doc, refreshBoxes(f));
    refresh.write(); refresh.verify(); refresh.verifyFresh();
    assert.deepEqual(markers.map((m) => m.Range.StoryType), [1, 9, 11, 8]);
    assert.equal(markers[0], business); assert.ok(!refresh.ownsMarker(business));
    for (const marker of markers.slice(1)) {
      assert.ok(!original.includes(marker)); assert.ok(refresh.ownsMarker(marker));
    }
    if (style === "dash") {
      assert.equal(f.created.length, 3);
      assert.ok(f.created.every((s) => s.TextFrame.TextRange.Font.Size === 17));
    } else {
      for (const footer of f.footers) {
        assert.equal(footer.Range.Fields.Count, style === "cn_total" ? 2 : 1);
        assert.equal(footer.Range.Font.Size, 17);
      }
    }
    assert.deepEqual(f.events, []);
  });
}

test("all owner markers, links, live fields and linked stories are checked before any deletion", () => {
  for (const change of [
    (f, m) => m.pop(),
    (f, m) => m[2].Range.StoryType = 1,
    (f, m) => m[2].Range.End++,
    (f) => f.footers[2].LinkToPrevious = true,
    (f) => f.footers[2].Range.Text = "Company\r",
    (f) => f.created[2].TextFrame.TextRange.Text = "— 12345 8 —",
    (f) => f.created[2].TextFrame.TextRange.Fields.Item(1).Code.Text = " DATE ",
    (f) => f.created[2].Anchor.StoryType = 9,
  ]) {
    const f = pageBoxFixture(), markers = enablePageMarkers(f.doc);
    prepareNewPageBoxes(f.doc, f.boxes).write();
    change(f, markers);
    const before = [...markers], shapes = [...f.created];
    assert.throws(() => prepareNewPageBoxes(f.doc, refreshBoxes(f)).write());
    assert.deepEqual(markers, before); assert.deepEqual(f.created, shapes);
  }
});

test("an owner-like body bookmark is never moved or replaced", () => {
  const f = pageBoxFixture(), markers = enablePageMarkers(f.doc);
  const business = f.doc.Bookmarks.Add("dctwpspn1_default_dash_outside", { Start: 2, End: 2, StoryType: 1 });
  const op = prepareNewPageBoxes(f.doc, f.boxes);
  op.write(); op.verifyFresh();
  assert.deepEqual(markers, [business]); assert.equal(op.ownsMarker(business), false);
});

function pageBoxApplyFixture() {
  const base = fixture(), f = pageBoxFixture();
  base.doc.Sections = f.doc.Sections;
  Object.defineProperty(base.doc, "WordOpenXML", { get() {
    return JSON.stringify([base.model.userEdit, f.page, f.created.map((s) => [s.Name, s.Anchor.StoryType, s.TextFrame.TextRange.Font.Size])]);
  } });
  let recording = false;
  base.doc.Application = { UndoRecord: {
    get IsRecordingCustomRecord() { return recording; },
    StartCustomRecord() { assert.equal(recording, false); recording = true; base.events.push("record-start"); },
    EndCustomRecord() { assert.equal(recording, true); recording = false; base.events.push("record-end"); },
  } };
  base.doc.Undo = (count) => {
    assert.equal(count, 1);
    assert.equal(recording, false);
    base.events.push("undo");
    f.created.splice(0);
    for (const key of Object.keys(f.page)) delete f.page[key];
    for (const footer of f.footers) { footer.Exists = false; footer.Range.ParagraphFormat = {}; }
    return true;
  };
  Object.assign(base.opts.plan, { paragraphs: [], sections: [], page_boxes: f.boxes, document_revision: hash(base.doc.WordOpenXML) });
  return { ...base, pageBox: f };
}


test("selective refresh shares one undo record and restores prior numbering on a partial failure", async () => {
  for (const fail of [false, true]) {
    const f = pageBoxApplyFixture(), boxes = f.pageBox, markers = enablePageMarkers(f.doc);
    prepareNewPageBoxes(f.doc, boxes.boxes).write();
    const before = f.doc.WordOpenXML, original = [...boxes.created], owners = [...markers];
    f.opts.plan.document_revision = hash(before);
    f.opts.plan.page_boxes = refreshBoxes(boxes);
    f.opts.verifyStructure = () => true;
    if (fail) {
      boxes.footers[1].Shapes.AddTextbox = () => { throw Error("COM write failure"); };
      f.doc.Undo = (count) => {
        assert.equal(count, 1);
        f.events.push("undo");
        boxes.created.splice(0, boxes.created.length, ...original);
        markers.splice(0, markers.length, ...owners);
        return true;
      };
      await assert.rejects(apply(f.opts));
      assert.deepEqual(f.events, ["record-start", "record-end", "undo"]);
      assert.equal(f.doc.WordOpenXML, before);
    } else {
      const result = await apply(f.opts);
      assert.equal(result.change_count, 3);
      assert.deepEqual(f.events, ["record-start", "record-end", "journal", "save"]);
      assert.ok(boxes.created.every((s) => s.TextFrame.TextRange.Font.Size === 17));
    }
  }
});

function wpsPageFixture() {
  const f = pageBoxApplyFixture(), { page, footers, created, boxes } = f.pageBox;
  const markerList = enablePageMarkers(f.doc);
  Object.assign(page, { DifferentFirstPageHeaderFooter: 0, OddAndEvenPagesHeaderFooter: 0, NumberStyle: 57 });
  const primary = footers[0], field = { Type: 33, Code: { Text: " PAGE  \\* MERGEFORMAT " }, Locked: false };
  Object.assign(primary, { Exists: true, PageNumbers: page });
  Object.assign(primary.Range, { Fields: coll(), InlineShapes: coll(), Tables: coll() });
  const shape = { Type: 17, Name: "文本框 1", Anchor: { StoryType: 9, Start: 0 }, Line: { Visible: 0 },
    Fill: { Visible: 0 }, RelativeHorizontalPosition: 0, Left: -999993,
    TextFrame: { TextRange: { Text: "1\r", Fields: coll([field]), Font: { Size: 12 } } },
    Delete() {
      assert.equal(page.NumberStyle, 0);
      assert.deepEqual(created, [shape]);
      created.pop();
    },
  };
  created.push(shape);
  boxes[0].wps_number_in_dash = true;
  f.opts.plan.document_revision = hash(f.doc.WordOpenXML);
  f.opts.verifyStructure = () => true;
  return { ...f, ...f.pageBox, events: f.events, shape, field, primary, markerList };
}

test("one verified WPS dash field migrates to the Engine slots without duplicate dashes; a single undo restores it", async () => {
  for (const fail of [false, true]) {
    const f = wpsPageFixture(), before = f.doc.WordOpenXML, original = { ...f.page };
    f.doc.Undo = count => {
      assert.equal(count, 1);
      f.events.push("undo");
      f.created.splice(0, f.created.length, f.shape);
      f.markerList.splice(0);
      Object.assign(f.page, original);
      return true;
    };
    if (fail) {
      f.footers[1].Shapes.AddTextbox = () => { throw Error("COM failure during first-page write"); };
      await assert.rejects(apply(f.opts));
      assert.equal(f.model.callCount, 0);
    } else {
      const result = await apply(f.opts);
      assert.equal(result.change_count, 3);
      assert.equal(f.page.NumberStyle, 0);
      assert.deepEqual(f.markerList.map(m => m.Range.StoryType), [9, 11, 8]);
      assert.deepEqual(f.created.map(s => s.TextFrame.TextRange.Text), ["— 1 —", "— 1 —", "— 1 —"]);
      assert.equal(f.doc.Undo(1), true);
    }
    assert.deepEqual(f.events.filter(e => ["record-start", "record-end", "undo"].includes(e)),
      ["record-start", "record-end", "undo"]);
    assert.equal(f.doc.WordOpenXML, before);
  }
});

test("WPS migration proves the live story and field before changing numbering", () => {
  for (const mutate of [
    f => { f.field.Type = 26; }, f => { f.field.Locked = true; },
    f => { f.shape.TextFrame.TextRange.Text = "业务文字 1"; },
    f => { f.field.Code.Text = " PAGE \\* ROMAN"; }, f => { f.shape.Anchor.Start = 3; },
    f => { f.primary.LinkToPrevious = true; }, f => { f.primary.Range.Text = "Header\r"; },
    f => { f.page.DifferentFirstPageHeaderFooter = -1; }, f => { f.page.NumberStyle = 2; },
    f => { f.created.push({ ...f.shape }); }, f => { f.boxes[1].wps_number_in_dash = true; },
    f => { f.boxes[0].wps_number_in_dash = false; }, f => { f.shape.Line.Visible = -1; },
  ]) {
    const f = wpsPageFixture();
    mutate(f);
    const before = f.doc.WordOpenXML;
    assert.throws(() => prepareNewPageBoxes(f.doc, f.boxes).write());
    assert.equal(f.doc.WordOpenXML, before);
    assert.equal(f.created[0], f.shape);
  }
});

function gridApplyFixture({ matches = false, pitch, linesPage } = {}) {
  const f = pageBoxApplyFixture(), page = f.pageBox.page;
  Object.assign(page, { PageHeight: 841.9, TopMargin: 104.9, BottomMargin: 99.2, LayoutMode: 0, CharsLine: 40 });
  Object.assign(f.doc, { GridDistanceHorizontal: 9, GridDistanceVertical: 8, GridSpaceBetweenHorizontalLines: 3,
    GridSpaceBetweenVerticalLines: 1, GridOriginHorizontal: 15, GridOriginVertical: 20, GridOriginFromMargin: false, SnapToGrid: true });
  let actualPitch = pitch ?? (matches ? 560 : 360), lines = linesPage ?? (matches ? 22 : 35);
  if (matches) {
    page.LayoutMode = 1;
    page.CharsLine = 28;
    f.styles.get(-1).Font.Size = 16;
    f.events.length = 0;
  }
  Object.defineProperty(page, "LinesPage", { configurable: true,
    get() { return lines; }, set(value) {
      lines = value;
      actualPitch = Math.round((page.PageHeight - page.TopMargin - page.BottomMargin) * 20 / lines);
      f.doc.GridSpaceBetweenHorizontalLines = 2;
      f.doc.GridDistanceVertical = 14;
    },
  });
  const oldXml = Object.getOwnPropertyDescriptor(f.doc, "WordOpenXML").get;
  Object.defineProperty(f.doc, "WordOpenXML", { configurable: true, get() {
    return oldXml.call(this) + '<pkg:part pkg:name="/word/document.xml"><w:docGrid' +
      (matches ? ' w:type="linesAndChars"' : '') + ' w:linePitch="' + actualPitch + '" w:charSpace="-842"/></pkg:part>';
  } });
  f.opts.plan.styles = [{ style_id: "Normal", name: "Normal", source_exists: true,
    based_on: null, format: {}, font: { Size: 16 }, gallery: {} }];
  f.opts.plan.sections = [{ section_index: 0, format: {}, text_grid: { chars: 28, lines: 22, line_pitch: 560, char_space: -842 } }];
  f.opts.plan.document_revision = hash(f.doc.WordOpenXML);
  f.opts.verifyStructure = ({ wordOpenXml }) => {
    assert.match(wordOpenXml, /linePitch="560"/);
    assert.equal(page.BottomMargin, 99.2);
    assert.equal(f.doc.GridSpaceBetweenHorizontalLines, 3);
    assert.equal(f.doc.GridDistanceVertical, 8);
    return true;
  };
  return f;
}

test("grid-only plans bind the active WPS axes and verify structure without adding page numbers", async () => {
  for (const mode of [0, 1, 2, 3]) {
    const f = gridApplyFixture(), page = f.pageBox.page;
    delete f.opts.plan.page_boxes;
    const wanted = { layout_mode: mode };
    if (mode !== 0) Object.assign(wanted, { lines: 24, line_pitch: 520 });
    const chars = mode === 1 || mode === 3;
    if (chars) Object.assign(wanted, { chars: 30, char_space: -5155 });
    f.opts.plan.sections[0].text_grid = wanted;
    let verified = 0;
    f.opts.verifyStructure = ({ wordOpenXml }) => {
      verified++;
      assert.equal(page.LayoutMode, mode);
      assert.equal(page.CharsLine, chars ? 30 : 40);
      assert.equal(page.LinesPage, mode ? 24 : 35);
      assert.equal(page.BottomMargin, 99.2);
      assert.match(wordOpenXml, mode ? /linePitch="520"/ : /linePitch="360"/);
      return true;
    };
    const result = await apply({ ...f.opts, saveToDisk: false });
    assert.equal(verified, 1);
    assert.equal(f.pageBox.created.length, 0);
    assert.equal(f.model.callCount, 0);
    assert.equal(result.saved, false);
  }
});

test("an already identical grid readbacks without setters, refresh, Save or an empty Undo in both modes", async () => {
  for (const foreground of [false, true]) {
    const f = gridApplyFixture({ matches: true }), page = f.pageBox.page;
    delete f.opts.plan.page_boxes;
    f.model.saved = true;
    const original = f.doc.WordOpenXML;
    const undoRecord = f.doc.Application.UndoRecord;
    Object.defineProperty(f.doc.Application, "UndoRecord", { get() {
      assert.fail("an unchanged grid must not bind an UndoRecord");
    } });
    Object.defineProperty(f.doc.Application, "ScreenRefresh", { get() {
      assert.fail("an unchanged grid must not touch redraw");
    } });
    f.doc.Undo = () => assert.fail("an unchanged grid never calls Undo");
    const setters = [];
    for (const key of ["LayoutMode", "CharsLine", "LinesPage", "BottomMargin"]) {
      const value = page[key];
      Object.defineProperty(page, key, { enumerable: Object.getOwnPropertyDescriptor(page, key).enumerable, get: () => value,
        set: () => setters.push(key) });
    }
    f.opts.plan.document_revision = hash(f.doc.WordOpenXML);
    const before = f.doc.WordOpenXML;
    let verified = 0;
    f.opts.verifyStructure = ({ wordOpenXml }) => {
      assert.equal(wordOpenXml, before);
      verified++;
      return true;
    };
    const previousTimer = window.setTimeout;
    window.setTimeout = setTimeout;
    let result;
    try {
      result = await apply({ ...f.opts, saveToDisk:false,
        ...(foreground ? { refreshParagraphs:true, animation:{} } : {}) });
    } finally {
      if (previousTimer) window.setTimeout = previousTimer;
      else delete window.setTimeout;
    }
    assert.equal(result.applied, true);
    assert.equal(result.change_count, 0);
    assert.equal(f.doc.Saved, true);
    assert.equal(f.doc.WordOpenXML, original);
    assert.equal(verified, 1);
    assert.deepEqual(setters, []);
    assert.deepEqual(f.events, []);
    assert.equal(undoRecord.IsRecordingCustomRecord, false);
  }
});

test("an unchanged grid cannot bypass structure approval or detectably stale live readback", async () => {
  for (const rejectStructure of [false, true]) {
    const f = gridApplyFixture({ matches: true });
    delete f.opts.plan.page_boxes;
    f.opts.verifyStructure = () => {
      if (rejectStructure) return false;
      f.doc.GridOriginHorizontal = 80; // Readback drift not represented by the package.
      return true;
    };
    await assert.rejects(apply({ ...f.opts, saveToDisk: false }),
      rejectStructure ? /WPS_NATIVE_PRESERVATION_MISMATCH/ : /WPS_NATIVE_READBACK_MISMATCH/);
    assert.deepEqual(f.events, []);
    assert.equal(f.model.callCount, 0);
  }
});

test("a local alignment change does not rewrite an already bound text grid", async () => {
  const f = gridApplyFixture({ matches: true }), page = f.pageBox.page;
  delete f.opts.plan.page_boxes;
  f.opts.plan.styles[0].format.Alignment = 3;
  const setters = [];
  for (const key of ["LayoutMode", "CharsLine", "LinesPage", "BottomMargin"]) {
    const value = page[key];
    Object.defineProperty(page, key, {get: () => value, set: () => setters.push(key)});
  }
  const events = [];
  const result = await apply({...f.opts, saveToDisk:false, onCheckpoint:e=>events.push(e)});
  assert.equal(result.change_count, 1);
  assert.equal(f.styles.get(-1).ParagraphFormat.Alignment, 3);
  assert.deepEqual(setters, []);
  assert.ok(events.some(e=>e.checkpoint==="structure_passed" && e.total_duration_ms >= 0));
  assert.ok(events.some(e=>e.checkpoint==="live_readback_passed"));
});

test("text grid still writes if COM count or bound physical pitch differs", async () => {
  for (const difference of [{ pitch:520 }, { linesPage:24 }]) {
    const f=gridApplyFixture({ matches:true, ...difference });
    delete f.opts.plan.page_boxes;
    const result = await apply({ ...f.opts, saveToDisk:false });
    assert.equal(result.change_count, 3);
    assert.deepEqual(f.events, ["record-start", "record-end"]);
    assert.equal(f.doc.Saved, false);
    assert.equal(f.pageBox.page.LinesPage, 22);
  }
});

test("text grid cannot bypass structure verification or include inactive axes", async () => {
  for (const mode of [0, 2, "1", 5, null]) {
    const f = gridApplyFixture();
    f.opts.plan.sections[0].text_grid.layout_mode = mode;
    await assert.rejects(apply(f.opts), /WPS_NATIVE_PLAN_INVALID/);
    assert.deepEqual(f.events, []);
  }
  const f = gridApplyFixture();
  delete f.opts.plan.page_boxes;
  delete f.opts.verifyStructure;
  await assert.rejects(apply(f.opts), /WPS_NATIVE_PLAN_SECTION_STRUCTURE_UNSUPPORTED/);
  assert.deepEqual(f.events, []);
});

test("native text grid restores custom drawing values and final margins before Save", async () => {
  const f = gridApplyFixture();
  assert.equal((await apply(f.opts)).saved, true);
  assert.equal(f.model.callCount, 1);
});

test("native text grid rejects unexpected serialized pitch after Save without retry", async () => {
  const f = gridApplyFixture();
  f.save(() => {
    f.model.saved = true;
    f.pageBox.page.LinesPage = 21;
  });
  await assert.rejects(apply(f.opts), /WPS_NATIVE_SAVE_UNCONFIRMED/);
  assert.equal(f.model.callCount, 1);
  assert.equal(f.events.includes("undo"), false);
});

test("structural plan only saves after a fresh readback and structural approval", async () => {
  const f = pageBoxApplyFixture();
  const checkpoints = [];
  f.opts.onCheckpoint = (entry) => {
    checkpoints.push(entry.checkpoint);
    if (entry.checkpoint === "write_started") throw Error("test logger failed");
  };
  f.opts.verifyStructure = ({ wordOpenXml }) => {
    assert.equal(wordOpenXml, f.doc.WordOpenXML);
    f.events.push("verify-structure");
    return true;
  };
  const result = await apply(f.opts);
  assert.equal(result.change_count, 3);
  assert.deepEqual(f.events, ["record-start", "record-end", "verify-structure", "journal", "save"]);
  assert.deepEqual(checkpoints, ["preflight_passed", "write_started", "write_readback_passed", "structure_started",
    "structure_passed", "commit_acknowledged", "save_started", "saved_readback_passed"]);
});

test("structural snapshot binds after WPS finalizes its undo record", async () => {
  const f = pageBoxApplyFixture();
  const record = f.doc.Application.UndoRecord;
  const close = record.EndCustomRecord;
  record.EndCustomRecord = () => {
    close();
    f.page.FinalizedByHost = true;
  };
  f.opts.verifyStructure = ({ wordOpenXml }) => wordOpenXml === f.doc.WordOpenXML;
  assert.equal((await apply(f.opts)).saved, true);
});

function normalAlignmentFixture() {
  const f = fixture(["普通正文"]), row = f.opts.plan.paragraphs[0];
  const def = { style_id: "Normal", name: "Normal", source_exists: true, source_name: "Normal",
    based_on: null, format: { Alignment: 3 }, font: {}, gallery: {}, source_alignment: 3 };
  f.opts.plan.sections = [];
  f.opts.plan.styles = [def];
  Object.assign(row, { style_id: "Normal", style_name: "正文", format: { Alignment: 0 } });
  row.runs[0].font = { Size: 12, Bold: false };
  f.model.saved = true;
  let reads = 0, alignment = 3;
  f.styles.get(-1).ParagraphFormat = {
    get Alignment() { reads++; f.model.saved = false; return alignment; },
    set Alignment(value) { alignment = value; f.events.push("normal.Alignment"); }
  };
  return { ...f, def, row, reads: () => reads, drift: (value) => { alignment = value; } };
}

test("bound Normal alignment preserves Saved on no-op and failed identity checks in both modes", async () => {
  for (const quiet of [true, false]) for (const saved of [true, false]) for (const stale of [true, false]) {
    const f = normalAlignmentFixture(), h = phaseHarness(f, quiet);
    f.model.saved = saved;
    f.opts.assertCurrent = ({ phase }) => !stale || phase !== "before_write";
    f.doc.Application.UndoRecord.StartCustomRecord = () => assert.fail("no mutation planned");
    if (stale) await assert.rejects(h.run(), /WPS_NATIVE_DOCUMENT_CHANGED/);
    else assert.equal((await h.run()).change_count, 0);
    assert.equal(f.reads(), 0);
    assert.equal(f.doc.Saved, saved);
    assert.deepEqual(f.events, []);
  }
});

test("Normal alignment evidence cannot bypass unknown fields, a changed target or the actual live readback", async () => {
  const unknown = normalAlignmentFixture();
  unknown.def.format.SpaceBefore = 0;
  await assert.rejects(phaseHarness(unknown).run(), /WPS_NATIVE_PROPERTY_UNAVAILABLE/);
  assert.equal(unknown.reads(), 0);
  assert.equal(unknown.doc.Saved, true);
  const bad = normalAlignmentFixture();
  bad.def.format.Alignment = 1;
  await assert.rejects(phaseHarness(bad).run(), /WPS_NATIVE_PLAN_INVALID/);
  assert.deepEqual(bad.events, []);
  const unproven = normalAlignmentFixture();
  delete unproven.def.source_alignment;
  await phaseHarness(unproven).run();
  assert.ok(unproven.reads() > 0);
  assert.equal(unproven.doc.Saved, false);
  for (const quiet of [true, false]) {
    const f = normalAlignmentFixture(), h = phaseHarness(f, quiet);
    f.row.format.Alignment = 2;
    f.afterSet((tag, key, obj) => {
      if (tag === "p0" && key === "Alignment" && obj.Alignment === 2) f.drift(1);
    });
    f.doc.Undo = count => {
      assert.equal(count, 1);
      f.doc.Paragraphs.Item(1).Range.ParagraphFormat.Alignment = 0;
      f.drift(3);
      return true;
    };
    await assert.rejects(h.run(), e => e.rolledBack && e.message === "WPS_NATIVE_READBACK_MISMATCH" &&
      e.nativeEvidence.property_name === "Alignment" && e.nativeEvidence.actual_value === 1);
    assert.ok(f.reads() >= 2);
    assert.equal(f.model.callCount, 0);
    assert.equal(f.doc.Saved, false);
  }
});

test("post-save style proof avoids a WPS paragraph-format getter that dirties the document", async () => {
  for (const changedStylePart of [false, true]) {
    const f = fixture();
    const heading = f.styles.get(-2);
    const format = heading.ParagraphFormat;
    Object.defineProperty(heading, "ParagraphFormat", { get() {
      if (f.model.callCount) f.model.saved = false;
      return format;
    } });
    const live = Object.getOwnPropertyDescriptor(f.doc, "WordOpenXML").get;
    Object.defineProperty(f.doc, "WordOpenXML", { get() {
      const style = f.model.callCount && changedStylePart ? "different" : format.Alignment;
      return live.call(this) + '<pkg:part pkg:name="/word/styles.xml">' + style + '</pkg:part>';
    } });
    f.opts.plan.document_revision = hash(f.doc.WordOpenXML);
    f.opts.plan.styles = [{ style_id: "Heading1", name: "Heading 1", source_exists: true,
      source_name: "Heading 1", based_on: null, font: {}, format: { Alignment: 1 }, gallery: {} }];
    if (changedStylePart) {
      await assert.rejects(apply(f.opts), (e) => e.nativeEvidence.property_action === "after_save_properties_dirty");
    } else {
      assert.equal((await apply(f.opts)).saved, true);
    }
    assert.equal(f.model.callCount, 1);
  }
});

test("missing native paragraph property identifies the exact paragraph before any mutation", async () => {
  const f = fixture();
  f.opts.plan.paragraphs[1].format.SpaceBefore = 12;
  await assert.rejects(apply(f.opts), (e) => e.nativeEvidence.property_origin === "native_paragraph" &&
    e.nativeEvidence.host_paragraph_index === 1 && e.nativeEvidence.property_name === "SpaceBefore" &&
    e.nativeEvidence.expected_value === 12 && e.nativeEvidence.save_called === false);
  assert.deepEqual(f.events, []);
});

test("structural rejection restores exact baseline with one grouped undo, not a save", async () => {
  for (const mode of ["reject", "throw", "no-verifier", "concurrent-edit"]) {
    const f = pageBoxApplyFixture(), baseline = f.doc.WordOpenXML;
    if (mode !== "no-verifier") f.opts.verifyStructure = () => {
      if (mode === "throw") throw Error("private");
      if (mode === "concurrent-edit") f.model.userEdit = "new edit";
      return false;
    };
    await assert.rejects(apply(f.opts), (e) => {
      assert.equal(e.rolledBack, mode === "reject" || mode === "throw");
      assert.equal(e.recoveryRequired, mode === "concurrent-edit");
      return true;
    });
    if (mode === "no-verifier") assert.deepEqual(f.events, []);
    else if (mode === "concurrent-edit") assert.deepEqual(f.events, ["record-start", "record-end"]);
    else {
      assert.deepEqual(f.events, ["record-start", "record-end", "undo"]);
      assert.equal(f.doc.WordOpenXML, baseline);
    }
    assert.equal(f.model.callCount, 0);
  }
});

test("uses exact positions and native COM booleans, verifies the existing grid, and saves once", async () => {
  const f = fixture(), { doc, opts, model, events } = f;
  opts.plan.styles = [{ style_id: "Normal", name: "Normal", source_exists: true, based_on: null,
    font: { Size: 16 }, format: {}, gallery: {} }];
  opts.plan.paragraphs[1].style_id = "DCT-Title"; opts.plan.paragraphs[1].style_name = "Docxtool Title";
  f.save(() => { model.saved = -1; model.rev = "save-updated metadata"; });
  assert.equal((await apply(opts)).saved, true);
  assert.deepEqual(events.slice(-2), ["journal", "save"]); assert.equal(model.callCount, 1);
  assert.equal(doc.Paragraphs.Item(1).Style.NameLocal, "标题 1");
  assert.equal(doc.Paragraphs.Item(2).Style.NameLocal, "Docxtool Title");
  assert.equal(doc.Paragraphs.Item(2).Range.ParagraphFormat.LineSpacing, 28.05);
  assert.deepEqual([f.page.CharsLine, f.page.LinesPage], [28, 22]);
  assert.equal(events.some((event) => /^page\.(LayoutMode|CharsLine|LinesPage)$/.test(event)), false);
  assert.equal([...f.fonts.values()].every((font) => font.Size === 16 && font.Bold), true);
  assert.equal(doc.Footnotes.Count, 1); assert.equal(doc.Comments.Item(1).Range.Text, "批注");
  assert.equal(doc.Styles.Item(-1).Font.Size, 16);
});

test("changing the section grid is rejected before any setter or commit handshake", async () => {
  for (const [key, value] of [["LayoutMode", 0], ["CharsLine", 25], ["LinesPage", 20]]) {
    const f = fixture();
    f.opts.plan.sections[0].format[key] = value;
    await assert.rejects(apply(f.opts), (e) =>
      e.message === "WPS_NATIVE_PLAN_SECTION_GRID_UNSUPPORTED" && !e.recoveryRequired && e.phase === "preflight" &&
      e.nativeEvidence.property_name === key && e.nativeEvidence.expected_value === value &&
      e.nativeEvidence.actual_value === f.page[key]);
    assert.deepEqual(f.events, []);
  }
});

test("geometry changing the grid indirectly rolls back without touching grid setters", async () => {
  const f = fixture(), before = f.doc.WordOpenXML;
  f.afterSet((tag, key, o) => {
    if (tag === "page" && key === "PageWidth") o.CharsLine = o.PageWidth === 600 ? 28 : 27;
  });
  await assert.rejects(apply(f.opts), (e) => e.message === "WPS_NATIVE_READBACK_MISMATCH" && e.rolledBack &&
    e.nativeEvidence.property_name === "CharsLine" && e.nativeEvidence.expected_value === 28 &&
    e.nativeEvidence.actual_value === 27 && e.nativeEvidence.rollback_snapshot_matches &&
    e.nativeEvidence.rollback_saved_matches && e.nativeEvidence.rollback_property_readback_matches);
  assert.deepEqual(f.events, ["page.PageWidth", "page.PageHeight", "page.PageHeight", "page.PageWidth"]);
  assert.equal(f.doc.WordOpenXML, before);
});

function lineBreakFixture(enable, ignorePunctuation = false) {
  const f = fixture(["甲，乙。", "保持原样。"]);
  const [first, second] = f.opts.plan.paragraphs;
  f.opts.plan.sections = [];
  for (const row of [first, second]) {
    row.style_id = "Normal"; row.style_name = "Normal";
    row.format = {}; row.runs[0].font = {};
  }
  first.format = { FarEastLineBreakControl: enable, HangingPunctuation: !enable };
  const readback = f.doc.Paragraphs.Item(1).Range.ParagraphFormat;
  const original = { FarEastLineBreakControl: enable ? 0 : -1, HangingPunctuation: enable ? -1 : 0 };
  const values = { ...original };
  for (const key of Object.keys(values)) {
    Object.defineProperty(readback, key, { enumerable: true, configurable: true,
      get() { return values[key]; },
      set(value) {
        assert.strictEqual(typeof value, "boolean");
        if (!ignorePunctuation || key !== "HangingPunctuation") values[key] = value ? -1 : 0;
      },
    });
  }
  f.doc.Undo = (n) => {
    assert.equal(n, 1); f.events.push("undo"); Object.assign(values, original); return true;
  };
  f.opts.plan.document_revision = hash(f.doc.WordOpenXML);
  return { ...f, values, first };
}

test("line breaks: native boolean writes and numeric WPS readback work in both modes and directions", async () => {
  for (const quiet of [true, false]) for (const enabled of [true, false]) {
    const f = lineBreakFixture(enabled), text = f.doc.Content.Text;
    assert.equal((await phaseHarness(f, quiet).run()).applied, true);
    assert.deepEqual(f.values, { FarEastLineBreakControl: enabled ? -1 : 0, HangingPunctuation: enabled ? 0 : -1 });
    assert.deepEqual(f.events, ["p0.FarEastLineBreakControl", "p0.HangingPunctuation"]);
    assert.equal(f.doc.Content.Text, text);
    assert.equal(f.model.callCount, 0);
  }
});

test("line breaks: missing or invalid flags fail before writing; ignored punctuation is diagnosed and undone", async () => {
  for (const mode of ["missing", "invalid", "ignored"]) {
    const f = lineBreakFixture(true, mode === "ignored");
    if (mode === "missing") delete f.doc.Paragraphs.Item(1).Range.ParagraphFormat.HangingPunctuation;
    if (mode === "invalid") f.first.format.FarEastLineBreakControl = 2;
    const original = f.doc.WordOpenXML;
    f.opts.plan.document_revision = hash(original);
    await assert.rejects(phaseHarness(f, true).run(), (error) => {
      if (mode === "invalid") return /PLAN_INVALID/.test(error.message);
      assert.equal(error.nativeEvidence.property_name, "HangingPunctuation");
      assert.equal(error.nativeEvidence.host_paragraph_index, 0);
      if (mode === "ignored") {
        assert.equal(error.nativeEvidence.expected_value, false);
        assert.equal(error.nativeEvidence.actual_value, -1);
        assert.equal(error.rolledBack, true);
      }
      return true;
    });
    if (mode !== "ignored") assert.deepEqual(f.events, []);
    assert.equal(f.doc.WordOpenXML, original);
    assert.equal(f.model.callCount, 0);
  }
});

test("scoped Normal with unchanged spacing binds only the chosen paragraph and requires live readback", async () => {
  for (const scenario of ["ok", "changed", "missing", "other-style", "direct", "global"]) {
    const f = fixture(), logs = [];
    const { opts, doc } = f;
    opts.plan.scope_mode = "selected";
    opts.plan.sections = [];
    opts.plan.paragraphs.shift();
    const [row] = opts.plan.paragraphs;
    Object.assign(row, { style_id: "Normal", style_name: "Normal", verify_contextual_spacing_off: true,
      format: { Alignment: 1 } });
    row.runs[0].font = {};
    const format = doc.Paragraphs.Item(2).Range.ParagraphFormat;
    let recording = false, originalAlignment;
    doc.Application = { UndoRecord: {
      get IsRecordingCustomRecord() { return recording; },
      StartCustomRecord() { recording = true; originalAlignment = format.Alignment; },
      EndCustomRecord() { recording = false; },
    } };
    doc.Undo = count => {
      assert.equal(count, 1); assert.equal(recording, false);
      format.Alignment = originalAlignment;
      return true;
    };
    opts.saveToDisk = false;
    opts.onCheckpoint = info => logs.push(info);
    if (scenario === "other-style") {
      doc.Paragraphs.Item(2)._style = f.styles.get(-2);
      opts.plan.document_revision = hash(doc.WordOpenXML);
    }
    if (scenario === "direct") row.format.NoSpaceBetweenParagraphsOfSameStyle = false;
    if (scenario === "global") opts.plan.styles.push({ style_id: "Normal" });
    const original = doc.WordOpenXML;
    let checked = 0;
    if (scenario !== "missing") opts.verifyStructure = ({wordOpenXml}) => {
      checked++;
      assert.equal(wordOpenXml, doc.WordOpenXML);
      return scenario !== "changed";
    };
    if (scenario === "ok") {
      assert.equal((await apply(opts)).applied, true);
      assert.equal(doc.Paragraphs.Item(2).Range.ParagraphFormat.Alignment, 1);
      assert.equal(logs.find(x => x.checkpoint === "structure_started").property_action, "verify_scoped_off");
    } else {
      await assert.rejects(apply(opts), scenario === "changed" ? /PRESERVATION_MISMATCH/ :
        scenario === "missing" ? /SECTION_STRUCTURE_UNSUPPORTED/ :
        scenario === "other-style" ? /STYLE_IDENTITY_INVALID/ : /PLAN_INVALID/);
      assert.equal(doc.WordOpenXML, original);
      if (scenario !== "changed") assert.deepEqual(f.events, []);
    }
    assert.equal(checked, ["ok", "changed"].includes(scenario) ? 1 : 0);
    assert.equal(doc.Paragraphs.Item(1).Range.ParagraphFormat.Alignment, 0);
    assert.ok(!f.events.some(v => /^(style|page|p0)\.|\.Style$|save/.test(v)));
    assert.equal(f.model.callCount, 0);
  }
});


test("a scoped plan addresses the second identical paragraph only; global changes are forbidden", async () => {
  const { opts, doc } = fixture();
  opts.plan.scope_mode = "selected"; opts.plan.paragraphs.shift();
  await assert.rejects(apply(opts), /PLAN_INVALID/);
  opts.plan.sections = []; await apply(opts);
  assert.equal(doc.Paragraphs.Item(1).Range.ParagraphFormat.Alignment, 0);
  assert.equal(doc.Paragraphs.Item(2).Range.ParagraphFormat.Alignment, 1);
});

test("invalid late mapping or unsupported/protected property fails before the first mutation", async () => {
  for (const change of [
    (f) => { f.opts.plan.paragraphs[1].range_start++; },
    (f) => { f.opts.plan.paragraphs[1].text_sha256 = hash("other"); },
    (f) => { f.opts.plan.paragraphs[1].runs[0].end_utf16 = 2; }, // inside a surrogate pair
    (f) => { f.opts.plan.paragraphs[1].runs[0].text_sha256 = hash("different"); },
    (f) => { f.opts.plan.paragraphs[1].style_id = "unknown"; },
    (f) => { f.opts.plan.paragraphs[1].format.IndentUnsupported = 2; },
    (f) => { f.opts.plan.paragraphs[1].replace_text = "unsupported action"; },
    (f) => { f.opts.plan.paragraphs[1].runs[0].start_utf16 = 1; }, // missing prefix/partial plan
    (f) => { Object.defineProperty(f.doc.Paragraphs.Item(2).Range.ParagraphFormat, "Alignment", { value: 0, writable: false }); },
    (f) => { f.opts.plan.paragraphs[1].format.SpaceBefore = 12; }, // no live getter
    (f) => { f.opts.plan.paragraphs[1].host_paragraph_index = 0; },
    (f) => { f.doc.TrackRevisions = true; }, (f) => { f.doc.ProtectionType = 2; },
    (f) => { f.opts.plan.styles = [{ style_id: "DCT-New", source_exists: false, name: "New" }]; },
  ]) {
    const f = fixture(); change(f);
    await assert.rejects(apply(f.opts));
    assert.deepEqual(f.events, []); assert.equal(f.model.callCount, 0);
  }
});

test("unsaved edits during asynchronous preflight are not overwritten even when body text is identical", async () => {
  const f = fixture();
  f.opts.hashText = (s) => { f.model.userEdit = "unrelated formatting during preflight"; return hash(s); };
  await assert.rejects(apply(f.opts), /DOCUMENT_CHANGED/); assert.deepEqual(f.events, []);
});

test("a COM setter throwing after mutation is restored first; heterogeneous font originals are retained", async () => {
  const f = fixture(), before = f.doc.WordOpenXML;
  let failed = false;
  f.afterSet((tag, key, o) => {
    if (!failed && tag === "f5" && key === "Bold" && o.Bold) { failed = true; throw Error("PRIVATE_DOCUMENT_TITLE"); }
  });
  await assert.rejects(apply(f.opts), (e) => e.message === "WPS_NATIVE_HOST_FAILURE" && e.rolledBack && !e.recoveryRequired);
  const pos = f.events.indexOf("f5.Bold");
  assert.ok(pos >= 0); assert.equal(f.events[pos + 1], "f5.Bold");
  assert.equal(f.doc.WordOpenXML, before); assert.equal(f.events.includes("journal"), false);
});

test("native failure evidence excludes font values, document text and thrown COM details", async () => {
  const f = fixture(), row = f.opts.plan.paragraphs[0];
  row.runs[0].font.NameFarEast = "private-font-label";
  let failed = false;
  f.afterSet((tag, key) => {
    if (!failed && tag === "f0" && key === "NameFarEast") { failed = true; throw Error("private-com-message"); }
  });
  await assert.rejects(apply(f.opts), (e) => {
    assert.equal(e.nativeEvidence.property_name, "NameFarEast");
    assert.equal(e.nativeEvidence.property_action, "set");
    assert.doesNotMatch(JSON.stringify(e), /private-|宋体|Controlled|甲/);
    assert.equal("expected_value" in e.nativeEvidence, false);
    return true;
  });
});

test("silent coerced property readback is rolled back instead of committed", async () => {
  const f = fixture(), before = f.doc.WordOpenXML;
  f.afterSet((tag, key, o) => { if (tag === "p1" && key === "LineSpacing" && o[key] === 28.05) o[key] = 28; });
  await assert.rejects(apply(f.opts), (e) => e.message === "WPS_NATIVE_READBACK_MISMATCH" && e.rolledBack);
  assert.equal(f.doc.WordOpenXML, before); assert.equal(f.model.callCount, 0);
});

test("loss of an anchor blocks save; unverified rollback requires recovery and no replay", async () => {
  const f = fixture(); let notified = 0;
  f.opts.onRollbackFailure = () => { notified++; };
  f.afterSet(() => { f.doc.Comments.Item(1).Scope.Start = 1; });
  await assert.rejects(apply(f.opts), (e) => e.recoveryRequired && !e.rolledBack);
  assert.equal(notified, 1); assert.equal(f.model.callCount, 0);
});

test("missing durable journal acknowledgement never saves; clean rollback does not erase protected state", async () => {
  for (const beforeSave of [() => undefined, () => true, () => ({ status: "prepared" }), () => { throw Error("network detail"); }]) {
    const f = fixture(), before = f.doc.WordOpenXML; f.opts.beforeSave = beforeSave;
    await assert.rejects(apply(f.opts), (e) => e.recoveryRequired && e.unknown && e.rolledBack);
    assert.equal(f.model.callCount, 0); assert.equal(f.doc.WordOpenXML, before);
  }
});

test("document switch or edit while awaiting commit acknowledgement neither saves nor overwrites the user's edit", async () => {
  for (const switchDoc of [true, false]) {
    const f = fixture(); f.opts.assertCurrent = ({ phase }) => !(switchDoc && phase === "before_save");
    f.opts.beforeSave = () => { f.model.userEdit = "new unsaved user edit"; return { status: "commit_started" }; };
    await assert.rejects(apply(f.opts), (e) => e.recoveryRequired && e.unknown && !e.rolledBack);
    assert.equal(f.model.userEdit, "new unsaved user edit"); assert.equal(f.model.callCount, 0);
  }
});

test("after entering Save, ambiguous exception, false Saved, or failed post-save check never rolls back or retries", async () => {
  for (const mode of ["throws", "unsaved", "readback"]) {
    const f = fixture();
    f.save(() => {
      if (mode === "throws") { f.model.saved = true; throw Error("untrusted text"); }
      if (mode === "readback") { f.model.saved = true; f.page.CharsLine = 18; }
    });
    await assert.rejects(apply(f.opts), (e) => e.message === "WPS_NATIVE_SAVE_UNCONFIRMED" && e.unknown && !e.rolledBack);
    assert.equal(f.model.callCount, 1); assert.equal(f.doc.Paragraphs.Item(2).Style.NameLocal, "标题 1");
  }
});

test("after Save the formatter checks a newly obtained property bag, not a stale successful proxy", async () => {
  const f = fixture();
  f.save(() => {
    f.model.saved = true;
    const p = f.doc.Paragraphs.Item(2), old = p.Range;
    Object.defineProperty(p, "Range", { get: () => ({ ...old, ParagraphFormat: { ...old.ParagraphFormat, Alignment: 0 } }) });
  });
  await assert.rejects(apply(f.opts), (e) => e.phase === "after_save" && e.unknown && e.recoveryRequired);
  assert.equal(f.model.callCount, 1);
});

test("refuses a live protected field absent from a purported simple plan before mutation", async () => {
  const f = fixture(), p = f.doc.Paragraphs.Item(2), old = p.Range;
  Object.defineProperty(p, "Range", { get: () => ({ ...old, Fields: coll([{}]) }) });
  await assert.rejects(apply(f.opts), /WPS_NATIVE_PROTECTED_RANGE/);
  assert.deepEqual(f.events, []);
});


for (const alreadySet of [false, true]) {
  test(alreadySet ? "Existing attachment break is verified without starting an undo record"
    : "Protected attachment only gets a page break after structural verification", async () => {
    const f = fixture();
    f.model.picture = true;
    let recording = false;
    f.doc.Application = { UndoRecord: {
      get IsRecordingCustomRecord() { return recording; },
      StartCustomRecord() { assert.equal(alreadySet, false); recording = true; },
      EndCustomRecord() { recording = false; },
    } };
    f.doc.Undo = () => { assert.fail("successful operation must not undo"); };
    if (alreadySet) {
      f.doc.Paragraphs.Item(1).Range.ParagraphFormat.PageBreakBefore = true;
      f.events.length = 0;
    }
    const row = f.opts.plan.paragraphs[0];
    delete row.style_id;
    delete row.style_name;
    row.runs = [];
    row.format = { PageBreakBefore: true };
    row.protected_attachment_page_break = true;
    f.opts.plan.paragraphs = [row];
    f.opts.plan.sections = [];
    f.opts.verifyStructure = () => {
      f.events.push("verify-structure");
      assert.equal(f.doc.Paragraphs.Item(1).Range.ParagraphFormat.PageBreakBefore, true);
      return true;
    };
    f.opts.plan.document_revision = hash(f.doc.WordOpenXML);
    const result = await apply(f.opts);
    assert.equal(result.saved, true);
    assert.equal(result.change_count, alreadySet ? 0 : 1);
    assert.deepEqual(f.events, [...(alreadySet ? [] : ["p0.PageBreakBefore"]), "verify-structure", "journal", "save"]);
  });
}

test("Live apply verifies formatting inside one UndoRecord without requiring Save", async () => {
  const f = fixture();
  let recording = false;
  f.doc.Application = { UndoRecord: {
    get IsRecordingCustomRecord() { return recording; },
    StartCustomRecord() { recording = true; f.events.push("begin_undo"); },
    EndCustomRecord() { recording = false; f.events.push("end_undo"); },
  }};
  f.doc.Undo = () => assert.fail("successful formatting keeps its undo record");
  delete f.doc.Save;
  delete f.opts.beforeSave;
  f.opts.saveToDisk = false;
  const result = await apply(f.opts);
  assert.equal(result.applied, true);
  assert.equal(result.saved, false);
  assert.ok(result.change_count > 0);
  assert.deepEqual(f.events.filter((item) => item.endsWith("_undo")), ["begin_undo", "end_undo"]);
  assert.equal(f.doc.Saved, false);
});

test("Live rollback uses restored contents even if WPS keeps the dirty flag", async () => {
  const f = pageBoxApplyFixture(), baseline = f.doc.WordOpenXML;
  f.opts.saveToDisk = false;
  f.model.saved = true;
  const revert = f.doc.Undo;
  f.doc.Undo = (count) => {
    const result = revert(count);
    f.model.saved = false;
    return result;
  };
  f.opts.verifyStructure = () => false;
  await assert.rejects(apply(f.opts), (e) => e.rolledBack && !e.recoveryRequired &&
    e.nativeEvidence.rollback_snapshot_matches && e.nativeEvidence.rollback_property_readback_matches &&
    e.nativeEvidence.rollback_saved_matches === false);
  assert.equal(baseline, f.doc.WordOpenXML);
  assert.equal(f.model.callCount, 0);
});

test("Live formatting groups newly created styles before validating their bindings", async () => {
  const f = newStyleFixture();
  f.opts.saveToDisk = false;
  const result = await apply(f.opts);
  assert.equal(result.applied, true);
  assert.ok(f.styles.has("Docxtool Title"));
  assert.equal(f.model.callCount, 0);
  assert.deepEqual(f.events.filter((item) => item.endsWith("_undo")), ["begin_undo", "end_undo"]);
});

test("Ribbon refreshes each changed paragraph, without changing save or undo behavior", async () => {
  for (const mode of ["visible", "silent", "refresh-fails", "refresh-unsupported"]) {
    const f = fixture(), refreshes = [], steps = [], samples = [], progress = [];
    let recording = false, turn;
    window.setTimeout = (callback) => { turn = callback; };
    const app = { ScreenUpdating: true, ScreenRefresh() {
      assert.equal(this.ScreenUpdating, true);
      // WPS documents that ScreenRefresh can leave continuous updates off.
      this.ScreenUpdating = false;
      assert.equal(recording, true);
      refreshes.push(f.events.slice());
      if (mode === "refresh-fails") throw Error("display failure");
    }, UndoRecord: {
      get IsRecordingCustomRecord() { return recording; },
      StartCustomRecord() { recording = true; f.events.push("begin_undo"); },
      EndCustomRecord() { recording = false; f.events.push("end_undo"); },
    }};
    if (mode === "refresh-unsupported") delete app.ScreenRefresh;
    f.doc.Application = app;
    f.doc.Undo = () => assert.fail("successful formatting must not undo");
    f.opts.saveToDisk = false;
    f.opts.refreshParagraphs = mode !== "silent";
    f.opts.onCheckpoint = (event) => {
      steps.push(event.stage === "paragraph_refresh_js_turn" ? event.state : event.checkpoint);
      if (event.stage === "paragraph_refresh_trace") samples.push(event);
    };
    f.opts.onProgress = (event) => progress.push({ ...event, refresh_count: refreshes.length, undo_open: recording });
    const result = await apply(f.opts);
    assert.equal(result.applied, true);
    assert.equal(result.saved, false);
    assert.equal(app.ScreenUpdating, true);
    if (mode === "silent" || mode === "refresh-unsupported") assert.equal(turn, undefined);
    else {
      assert.equal(typeof turn, "function");
      turn();
      assert.ok(steps.includes("after_write_loop"));
    }
    delete window.setTimeout;
    assert.deepEqual(f.events.filter((item) => item.endsWith("_undo")), ["begin_undo", "end_undo"]);
    if (mode === "visible") {
      assert.equal(refreshes.length, 2);
      assert.ok(refreshes[0].includes("p0.Style"));
      assert.ok(!refreshes[0].includes("p1.Style"));
      assert.ok(refreshes[1].includes("p1.Style"));
      assert.equal(samples.map((e) => e.host_paragraph_index).join(","), "0,1");
      assert.ok(samples.every((e) => e.change_count > 0 && e.state === "api_returned" &&
        e.write_duration_ms >= 0 && e.refresh_duration_ms >= 0 &&
        !("interval_ms" in e) && !("observed_delay_ms" in e)));
      assert.deepEqual(progress.map(({ host_paragraph_index, completed_paragraph_count, total_paragraph_count, refresh_state, refresh_count }) => ({
        host_paragraph_index, completed_paragraph_count, total_paragraph_count, refresh_state, refresh_count
      })), [
        { host_paragraph_index: 0, completed_paragraph_count: 1, total_paragraph_count: 2, refresh_state: "api_returned", refresh_count: 1 },
        { host_paragraph_index: 1, completed_paragraph_count: 2, total_paragraph_count: 2, refresh_state: "api_returned", refresh_count: 2 }
      ]);
      assert.ok(progress.every((event) => event.change_count > 0 && event.undo_open));
    } else if (mode === "silent") {
      assert.equal(refreshes.length, 0);
      assert.deepEqual(progress, []);
    } else if (mode === "refresh-fails") {
      assert.equal(refreshes.length, 1);
      assert.ok(steps.includes("paragraph_refresh_unavailable"));
      assert.equal(samples[0].state, "api_failed");
      assert.equal(progress.length, 2);
      assert.ok(progress.every((event) => event.refresh_state === "api_failed" && event.undo_open));
      assert.deepEqual(progress.map((event) => event.refresh_count), [1, 1]);
    } else {
      assert.equal(refreshes.length, 0);
      assert.ok(steps.includes("paragraph_refresh_unavailable"));
      assert.equal(progress.length, 2);
      assert.ok(progress.every((event) => event.refresh_state === "unsupported" && event.undo_open));
      assert.deepEqual(progress.map((event) => event.refresh_count), [0, 0]);
    }
  }
});


// Exercise the actual writer scheduler and native property bags. A mock timer
// is never page-frame evidence; real WPS rendering/undo are tracked separately.
function asyncFixture({ shared = false, texts, parser } = {}) {
  const f = fixture(texts), labels = [], snapshots = [], waits = [], frames = [], direct = new Map();
  let grouped = false, activeLabel = "", userCancel = false, current = true, timerHook = () => {};
  const paragraphs = [f.doc.Paragraphs.Item(1), f.doc.Paragraphs.Item(2)];
  const canonical = f.styles.get("正文");
  f.opts.plan.sections = [];
  f.opts.plan.paragraphs.forEach((row) => {
    row.style_id = "Normal"; row.style_name = "Normal"; row.format = {};
    row.runs[0].font = { Size:16 };
  });
  f.opts.plan.styles = shared ? [{ style_id:"Normal", name:"Normal", source_exists:true, source_name:"Normal",
    based_on:null, format:{}, font:{Size:16}, gallery:{} }] : [];
  Object.defineProperty(f.doc.Styles,"Count",{get() {return f.styles.size;}});
  f.doc.Styles.Add = (name) => {
    const style = { NameLocal:name, BuiltIn:0, Font:{Size:canonical.Font.Size}, ParagraphFormat:{},
      Delete() { f.styles.delete(name); }, BaseStyle: canonical };
    f.styles.set(name, style); return style;
  };
  const getSizeAt = (position) => direct.get(position) ?? f.fonts.get(position)?.Size ?? 12;
  const getSizes = (i) => {
    const start = paragraphs[i].Range.Start, text = f.model.texts[i];
    return Array.from(new Intl.Segmenter("und",{granularity:"grapheme"}).segment(text)).map(({index,segment}) => {
      const positions = [...f.fonts.keys()].filter((position) => position >= start + index && position < start + index + segment.length);
      const values = positions.map(getSizeAt);
      return values.length && values.every((value) => value === values[0]) ? values[0] : 9999999;
    });
  };
  const range = f.doc.Range.bind(f.doc);
  let errorAt = null;
  f.doc.Range = (start, end) => {
    const result = range(start, end), i = start < 4 ? 0 : 1;
    const selected = [...f.fonts.keys()].filter((position) => position >= start && position < end);
    Object.defineProperty(result,"Font",{ value: {
      get Size() {
        const values = selected.map(getSizeAt);
        return values.length && values.every((value) => value === values[0]) ? values[0] : 9999999;
      },
      set Size(value) { selected.forEach((position) => direct.set(position,value));
        if (i === errorAt) throw Error("COM put failed after write"); },
    }});
    return result;
  };
  const state = () => ({ text:f.model.userEdit, direct:[...direct],
    canonical:canonical.Font.Size, styles:[...f.styles.keys()], bindings:paragraphs.map((p) => p.Style.NameLocal) });
  Object.defineProperty(f.doc,"WordOpenXML",{get() { return JSON.stringify(state()); }});
  const app = { ScreenUpdating:false, ScreenRefresh() {
    assert.equal(this.ScreenUpdating,true);
    frames.push(paragraphs.map((_,i) => getSizes(i)));
    this.ScreenUpdating = false;
  }, UndoRecord:{
    get IsRecordingCustomRecord() { return grouped; }, get CustomRecordLevel() { return Number(grouped); },
    get CustomRecordName() { return activeLabel; },
    StartCustomRecord(name) { assert.equal(grouped,false); snapshots.push(state()); labels.push(name);
      grouped=true; activeLabel=name; },
    EndCustomRecord() { assert.ok(grouped); grouped=false; activeLabel=""; f.events.push("close-record"); }
  }};
  f.doc.Application = app;
  f.doc.Undo = (n) => {
    assert.equal(n,1); assert.equal(grouped,false); f.events.push("undo-ours");
    const before = snapshots.pop();
    f.model.userEdit=before.text; direct.clear(); before.direct.forEach(([k,v])=>direct.set(k,v));
    canonical.Font.Size=before.canonical;
    paragraphs.forEach((p,i)=>{p.Style=f.styles.get(before.bindings[i]);});
    for (const k of f.styles.keys()) if (!before.styles.includes(k)) f.styles.delete(k);
    return true;
  };
  const win = {setTimeout(resume,ms) { waits.push(ms); setImmediate(()=>{timerHook(waits.length);resume();}); }};
  vm.runInNewContext(source,{window:win,DOMParser:parser});
  f.opts.assertCurrent = () => current;
  f.opts.saveToDisk = false; f.opts.refreshParagraphs = true;
  f.opts.animation = {isCancelled:()=>userCancel};
  f.opts.plan.document_revision=hash(f.doc.WordOpenXML);
  return {...f, win, run:()=>win.DocxToolNativeFormatter.apply(f.opts), labels, frames, waits, direct, getSizes, state,
    timerHook(fn) { timerHook=fn; }, cancel() { userCancel=true; }, failAt(i) { errorAt=i; },
    switchDocument() { current=false; },
    foreignRecord() { current=false;grouped=true;activeLabel="outside operation"; },
  };
}

test("new catalog styles clear only planned indent pairs inside one live undo record", async () => {
  for (const silent of [false, true]) for (const unavailable of [false, true]) {
    const f = asyncFixture(), name = "Docxtool Title", add = f.doc.Styles.Add;
    f.styles.delete(name);
    f.opts.refreshParagraphs = !silent;
    const format = { FirstLineIndent: 0, CharacterUnitFirstLineIndent: 0,
      RightIndent: 0, CharacterUnitRightIndent: 0, CharacterUnitLeftIndent: 1.5 };
    f.doc.Styles.Add = (key, type) => {
      assert.ok(f.doc.Application.UndoRecord.IsRecordingCustomRecord);
      const style = add(key);
      style.Type = type;
      style.ParagraphFormat = new Proxy({ ...format, FirstLineIndent: 54.5, CharacterUnitFirstLineIndent: 2,
        RightIndent: 18, CharacterUnitLeftIndent: 0 }, {
        set(values, property, value) {
          values[property] = value;
          if (property === "CharacterUnitFirstLineIndent" && value === 0) values.FirstLineIndent = 54.5;
          return true;
        }
      });
      if (unavailable && key === name) delete style.ParagraphFormat.RightIndent;
      return style;
    };
    f.opts.plan.styles = [{ style_id: "DCT-Title", name, source_exists: false, source_name: null,
      create_native: true, based_on: "Normal", format, font: { Size: 22 }, gallery: {} }];
    Object.assign(f.opts.plan.paragraphs[0], { style_id: "DCT-Title", style_name: name });
    const original = f.doc.WordOpenXML;
    f.opts.plan.document_revision = hash(original);
    if (unavailable) {
      await assert.rejects(f.run(), e => e.message === "WPS_NATIVE_PROPERTY_UNAVAILABLE" && e.rolledBack);
    } else {
      assert.ok((await f.run()).applied);
      assert.equal(f.doc.Paragraphs.Item(1).Style, f.styles.get(name));
      assert.deepEqual(f.styles.get(name).ParagraphFormat, format);
      assert.ok(f.doc.Undo(1));
    }
    assert.equal(f.labels.length, 1);
    assert.equal(f.model.callCount, 0);
    assert.equal(f.doc.WordOpenXML, original);
  }
});

test("shared style dual-zero reset survives character setters and canonical rebinding before Undo closes", async () => {
  for (const quiet of [false, true]) {
    const f = fixture(["测试标题"]), style = f.styles.get(-1);
    const row = f.opts.plan.paragraphs[0];
    Object.assign(row, {style_id:"Normal", style_name:"Normal", format:{}});
    row.runs[0].font = {};
    const target = {FirstLineIndent:0, CharacterUnitFirstLineIndent:0, CharacterUnitLeftIndent:2};
    const values = {FirstLineIndent:54.5, CharacterUnitFirstLineIndent:2, CharacterUnitLeftIndent:2};
    const writes = [];
    function coupled(initial, onWrite) {
      return new Proxy(initial, {set(obj,key,value) {
        obj[key]=value;
        if (key==="CharacterUnitFirstLineIndent" && value===0) obj.FirstLineIndent=54.5;
        onWrite(key,value);
        return true;
      }});
    }
    style.ParagraphFormat = coupled(values,(key,value)=>writes.push([key,value]));
    let visible = 0;
    Object.defineProperty(style,"Visibility",{get:()=>visible,set(value){visible=value;values.FirstLineIndent=54.5;}});
    Object.defineProperty(f.doc.Styles,"Count",{get:()=>f.styles.size});
    f.doc.Styles.Add = name => {
      const temp={NameLocal:name,BuiltIn:0,Font:{},ParagraphFormat:coupled({...values},()=>{}),
        Delete(){f.styles.delete(name);values.FirstLineIndent=54.5;}};
      f.styles.set(name,temp);
      return temp;
    };
    f.opts.plan.styles=[{style_id:"Normal",name:"Normal",source_exists:true,source_name:"Normal",
      based_on:null,format:target,font:{},gallery:{Visibility:true}}];
    f.opts.plan.sections=[];
    const previous = Object.getOwnPropertyDescriptor(f.doc,"WordOpenXML").get;
    Object.defineProperty(f.doc,"WordOpenXML",{get(){return previous.call(this)+JSON.stringify([values,visible]);}});
    f.opts.plan.document_revision=hash(f.doc.WordOpenXML);
    const h=phaseHarness(f,quiet), record=f.doc.Application.UndoRecord, close=record.EndCustomRecord;
    let closed=0;
    record.EndCustomRecord=()=>{assert.equal(values.FirstLineIndent,0);assert.equal(values.CharacterUnitFirstLineIndent,0);closed++;close();};
    const result=await h.run();
    assert.equal(result.applied,true);
    assert.equal(closed,1);
    assert.deepEqual(values,target);
    assert.ok(writes.findIndex(([key])=>key==="CharacterUnitFirstLineIndent") <
      writes.findIndex(([key])=>key==="FirstLineIndent"));
    assert.equal(writes.filter(([key])=>key==="FirstLineIndent").length,2);
    assert.ok(!writes.some(([key])=>key==="CharacterUnitLeftIndent"));
    assert.equal(f.model.callCount,0);
    f.opts.plan.document_revision=hash(f.doc.WordOpenXML);
    assert.equal((await h.run()).change_count,0);
    assert.equal(closed,1);
  }
});

test("Ribbon yields to the WPS event loop after each changed paragraph without fixed pacing delay",async()=>{
  const f=asyncFixture();
  const original=f.doc.WordOpenXML;
  assert.equal((await f.run()).applied,true);
  assert.deepEqual(f.frames,[
    [[16,16],[12,14]], [[16,16],[16,16]]
  ]);
  assert.deepEqual(f.waits,[0,0]);
  assert.equal(f.labels.length,1);
  assert.equal(f.doc.Application.ScreenUpdating,false);
  assert.equal(f.model.callCount,0);
  assert.ok(f.doc.Undo(1)); assert.equal(f.doc.WordOpenXML,original);
});

test("supported hosts yield after native refresh without timers, counting actual writes across phases",async()=>{
  const f=asyncFixture(), notes=[], order=[];
  let clock=0;
  f.win.performance={now:()=>clock};
  f.win.scheduler={async yield(){
    order.push("yield");
    clock+=0.25;
    await new Promise(resolve=>setImmediate(resolve));
  }};
  const refresh=f.doc.Application.ScreenRefresh;
  f.doc.Application.ScreenRefresh=function(){order.push("refresh");clock+=1.5;return refresh.call(this);};
  f.opts.onCheckpoint=event=>notes.push(event);
  assert.equal((await f.run()).applied,true);
  assert.deepEqual(f.waits,[]);
  assert.deepEqual(order,Array(2).fill(["refresh","yield"]).flat());
  const yielded=notes.filter(n=>n.checkpoint==="paragraph_batch_yielded");
  assert.equal(yielded.length,2);
  assert.ok(yielded.every(n=>n.yield_method==="scheduler" && n.event_loop_yield_ms===0.25 &&
    n.refresh_duration_ms===1.5 && n.host_check_performed));
  const summary=notes.find(n=>n.stage==="paragraph_refresh_summary");
  assert.equal(summary.event_loop_yield_ms,0.5);
  assert.equal(summary.refresh_duration_ms,3);
  assert.equal(summary.font_write_count,4);
  assert.equal(summary.paragraph_batch_count,2);
  assert.equal(summary.refresh_count,2);
  assert.equal(summary.paragraph_duration_ms,3.5);
});

test("message tasks reuse one channel and release both ports on completion, cancel and edit",async()=>{
  for (const action of ["complete","cancel","edit"]) {
    const f=asyncFixture(), notes=[];
    let created=0, closed=0, tasks=0;
    f.win.MessageChannel=class extends MessageChannel {
      constructor() {
        super();
        created++;
        for (const port of [this.port1,this.port2]) {
          const close=port.close.bind(port);
          port.close=()=>{closed++;close();};
        }
        this.port1.on("message",()=>{
          tasks++;
          assert.equal(tasks,f.frames.length);
          if(action==="cancel") f.cancel();
          if(action==="edit") f.model.userEdit="changed elsewhere";
        });
      }
    };
    f.opts.onCheckpoint=n=>notes.push(n);
    if(action==="complete") assert.ok((await f.run()).applied);
    else await assert.rejects(f.run(),e=>action==="cancel" ? e.rolledBack && !e.recoveryRequired :
      e.recoveryRequired && !e.rolledBack);
    assert.equal(created,1);assert.equal(closed,2);assert.deepEqual(f.waits,[]);
    assert.equal(tasks,action==="complete"?2:1);
    assert.equal(f.events.includes("undo-ours"),action==="cancel");
    assert.equal(notes.find(n=>n.yield_method)?.yield_method,"message_channel");
  }
});

test("clean cancellation reads all affected paragraph fonts, failures retain full verification",async()=>{
  for(const action of ["cancel","binding","failure","mismatch","sibling"]) {
    const f=asyncFixture({shared:action==="binding"}), notes=[], positions=[];
    const range=f.doc.Range, undo=f.doc.Undo;
    let restored=false;
    f.doc.Range=(start,end)=>{
      if(restored) positions.push(start);
      return range(start,end);
    };
    f.doc.Undo=n=>{
      const ok=undo(n);restored=true;
      if(action==="mismatch") f.model.userEdit="unexpected content";
      if(action==="sibling") f.fonts.get(1).Size=30;
      return ok;
    };
    f.opts.onCheckpoint=n=>notes.push(n);
    if(action==="failure") f.failAt(0); else f.timerHook(()=>f.cancel());
    const uncertain=action==="mismatch" || action==="sibling";
    await assert.rejects(f.run(),e=>e.recoveryRequired===uncertain && e.rolledBack===!uncertain);
    const result=notes.find(n=>n.checkpoint===(uncertain?"rollback_unconfirmed":"rollback_passed"));
    const full=action==="failure" || action==="mismatch";
    assert.deepEqual(positions,full?[0,1,4,5]:[0,1]);
    assert.equal(result.planned_property_count-result.property_op_count,full?0:2);
    for(const key of ["snapshot_duration_ms","write_duration_ms","safety_check_ms","total_duration_ms"])
      assert.ok(result[key]>=0,key);
  }
});

test("a shared Normal change is revealed on each actual paragraph, not globally in the first frame",async()=>{
  const f=asyncFixture({shared:true}), before=f.doc.WordOpenXML, names=[...f.styles.keys()];
  const initials=[];
  f.timerHook(()=>initials.push(f.styles.get("正文").Font.Size));
  assert.equal((await f.run()).applied,true);
  assert.deepEqual(f.frames,[
    [[16,16],[12,14]], [[16,16],[16,16]], [[16,16],[16,16]]
  ]);
  assert.deepEqual(initials,[12,12,16]); // canonical style changes after both rows
  assert.deepEqual(f.waits,[0,0,0]);
  assert.deepEqual(f.state().bindings,["正文","正文"]);
  assert.deepEqual([...f.styles.keys()],names); assert.equal(f.direct.size,4);
  assert.ok(f.doc.Undo(1)); assert.equal(f.doc.WordOpenXML,before);
});

test("a rejected scheduler rechecks ownership before rollback, including edits made while yielding",async()=>{
  for (const externalEdit of [false,true]) {
    const f=asyncFixture(), original=f.doc.WordOpenXML;
    f.win.scheduler={async yield(){
      if(externalEdit) f.model.userEdit="external edit";
      throw Error("scheduler rejected");
    }};
    await assert.rejects(f.run(),e=>externalEdit ? e.recoveryRequired && !e.rolledBack :
      e.rolledBack && e.message==="WPS_NATIVE_BATCH_DISPLAY_UNAVAILABLE");
    assert.equal(f.events.includes("undo-ours"),!externalEdit);
    assert.equal(f.waits.length,0);
    if(externalEdit) assert.equal(f.model.userEdit,"external edit");
    else assert.equal(f.doc.WordOpenXML,original);
  }
});

test("cancel and late COM failures undo only the proven-owned group, with no save/replay",async()=>{
  for (const which of ["cancel","late"]) {
    const f=asyncFixture(), original=f.doc.WordOpenXML;
    if(which==="cancel") f.timerHook(()=>f.cancel()); else f.failAt(1);
    await assert.rejects(f.run(),e=>e.rolledBack && !e.recoveryRequired &&
      e.message===(which==="cancel"?"WPS_NATIVE_FORMAT_CANCELLED":"WPS_NATIVE_HOST_FAILURE"));
    assert.equal(f.doc.WordOpenXML,original);
    assert.equal(f.events.filter(x=>x==="undo-ours").length,1); assert.equal(f.model.callCount,0);
  }
});

test("an edit mixed into a record or switching to another record never undoes external work",async()=>{
  for(const which of ["edit","switch"]) {
    const f=asyncFixture();f.timerHook(()=>{
      if(which==="switch")f.foreignRecord();else f.model.userEdit="intervening user edit";
    });
    await assert.rejects(f.run(),e=>e.recoveryRequired && e.nativeEvidence.ownership_lost);
    assert.deepEqual(f.frames,[[[16,16],[12,14]]]); assert.ok(!f.events.includes("undo-ours"));
    if(which==="switch") { assert.equal(f.doc.Application.UndoRecord.CustomRecordName,"outside operation");
      assert.ok(!f.events.includes("close-record")); }
    else assert.equal(f.model.userEdit,"intervening user edit");
  }
});

test("silent mode ignores animation parameters: no timers, screen changes or staging styles",async()=>{
  const f=asyncFixture({shared:true});f.opts.refreshParagraphs=false;
  await f.run(); assert.deepEqual(f.waits,[]); assert.deepEqual(f.frames,[]);
  assert.equal(f.doc.Application.ScreenUpdating,false);assert.deepEqual(f.labels,["一键排版"]);
});

test("silent preflight logs only real stage boundaries, with no writes or waits added", async () => {
  for (const interrupted of [false, true]) {
    const f = asyncFixture({shared:true}), notes = [];
    f.opts.refreshParagraphs = false;
    f.opts.onCheckpoint = entry => notes.push({...entry, records:f.labels.length});
    if (interrupted) f.opts.assertCurrent = ({phase}) => phase !== "before_write";
    if (interrupted) {
      await assert.rejects(f.run(), error => error.nativeEvidence.write_attempted === false);
      assert.equal(f.labels.length,0);
    } else {
      assert.equal((await f.run()).applied,true);
      assert.equal(f.labels.length,1);
    }
    const boundaries = notes.filter(x=>x.checkpoint==="preflight_step");
    const stages = ["range_binding", "layout_binding", "host_generation", "source_snapshot"];
    let expected = stages.flatMap(stage=>[[stage,"start"],[stage,"completed"]]);
    if (interrupted) expected = expected.slice(0,5);
    assert.deepEqual(boundaries.map(step=>[step.stage,step.property_action]), expected);
    assert.ok(boundaries.every(step=>step.records===0 && step.host_phase==="preflight" && step.duration_ms>=0));
    assert.equal(notes.some(x=>x.checkpoint==="preflight_progress"),false);
    assert.equal(notes.some(x=>x.checkpoint==="write_started"),!interrupted);
    assert.deepEqual(f.waits,[]);
    assert.deepEqual(f.frames,[]);
  }
});

test("a paragraph-boundary switch, close or simultaneous cancellation cannot reach another setter or Undo",async()=>{
  for (const scenario of ["switch","switch_cancel","unchanged_tail","closed"]) {
    const f=asyncFixture();
    if (scenario==="unchanged_tail") f.fonts.get(1).Size=16;
    if (scenario==="closed") f.opts.assertCurrent=({phase})=>{
      if (phase==="between_batches") throw new Error("document closed");
      return true;
    };
    f.timerHook(()=>{
      if (scenario!=="closed") f.switchDocument();
      if (scenario==="switch_cancel") f.cancel();
    });
    await assert.rejects(f.run(),e=>e.recoveryRequired && e.nativeEvidence.ownership_lost && !e.rolledBack);
    assert.deepEqual([...f.direct.keys()],scenario==="unchanged_tail"?[0]:[0,1]);
    assert.equal(f.waits.length,1);
    assert.ok(!f.events.includes("undo-ours"));
  }
});

test("a late COM failure rechecks the active document immediately before rollback",async()=>{
  const f=asyncFixture(), checks=[];
  f.opts.assertCurrent=({phase})=>{checks.push(phase);return phase!=="before_rollback";};
  f.failAt(0);
  await assert.rejects(f.run(),e=>e.recoveryRequired && e.nativeEvidence.ownership_lost);
  assert.equal(checks.at(-1),"before_rollback");
  assert.ok(!f.events.includes("undo-ours"));
});

test("a bad last UTF-16 range prevents the first mutation and never opens an undo group",async()=>{
  const f=asyncFixture(), range=f.doc.Range;
  f.doc.Range=(start,end)=>{
    const r=range(start,end);
    if(start===5) r.End++;
    return r;
  };
  await assert.rejects(f.run(),e=>e.message==="WPS_NATIVE_RUN_POSITION_CHANGED" && !e.nativeEvidence.write_attempted);
  assert.deepEqual(f.labels,[]);
  assert.equal(f.direct.size,0);
  assert.deepEqual(f.waits,[]);
});

test("rebinding existing styles preserves local overrides, gradual changes and the original undo baseline",async()=>{
  for (const scope of ["selected","whole"]) for (const wanted of [12,16,18]) {
    const cancel = wanted === 18;
    const f=fixture(["甲乙丙"]), p=f.doc.Paragraphs.Item(1), normal=f.styles.get(-1), heading=f.styles.get(-2);
    const plan=f.opts.plan, row=plan.paragraphs[0];
    plan.scope_mode=scope; plan.sections=[]; row.format={};
    heading.Font.Size=16;
    row.runs[0].font={Size:wanted};
    if(scope==="whole") plan.styles=[{style_id:"Heading1",name:"heading 1",source_name:"heading 1",
      source_exists:true,based_on:null,font:{Size:16},format:{},gallery:{}}];
    const initialSize=f.styles.size;
    Object.defineProperty(f.doc.Styles,"Count",{get:()=>f.styles.size});
    f.doc.Styles.Add=name=>{
      const style={NameLocal:name,BuiltIn:false,Font:{Size:16},ParagraphFormat:{},Delete(){f.styles.delete(name);}};
      f.styles.set(name,style);
      return style;
    };
    const values=new Map(),range=f.doc.Range;
    const sizes=()=>[0,1,2].map(i=>values.get(i)??p.Style.Font.Size);
    f.doc.Range=(start,end)=>{
      const r=range(start,end);
      r.Font={get Size(){return values.get(start)??p.Style.Font.Size;},set Size(v){for(let i=start;i<end;i++)values.set(i,v);}};
      return r;
    };
    Object.defineProperty(f.doc,"WordOpenXML",{get:()=>JSON.stringify([p.Style.NameLocal,sizes(),[...f.styles.keys()]])});
    plan.document_revision=hash(f.doc.WordOpenXML);
    let undone=0,requested=false;
    f.doc.Undo=()=>{undone++;p.Style=normal;values.clear();for(const k of f.styles.keys())if(f.styles.get(k).Delete)f.styles.delete(k);return true;};
    const h=phaseHarness(f,false,n=>{if(cancel && n===1)requested=true;});
    f.opts.animation.isCancelled=()=>requested;
    if(cancel){
      await assert.rejects(h.run(),e=>e.rolledBack && e.message==="WPS_NATIVE_FORMAT_CANCELLED" &&
        e.nativeEvidence.rollback_property_readback_matches && e.nativeEvidence.rollback_snapshot_matches);
      assert.equal(undone,1);assert.deepEqual(sizes(),[12,12,12]);assert.equal(p.Style,normal);
    }else{
      assert.ok((await h.run()).applied);assert.equal(p.Style,heading);
      assert.deepEqual(sizes(),[wanted,wanted,wanted]);assert.equal(undone,0);
    }
    assert.ok(h.frames.length && h.frames.every(frame=>JSON.parse(frame)[1].every(size=>size===wanted)));
    if (wanted === 12) {
      // The inherited source size already matches the Engine's local override.
      // Switching back to the 16pt target style must not erase it or flash 16pt.
      assert.ok(h.frames.every(frame=>JSON.parse(frame)[1].every(size=>size===12)));
      assert.equal(h.notes.find(note=>note.stage==="paragraph_refresh_summary").font_write_count,1);
    }
    assert.equal(f.styles.size,initialSize);assert.equal(f.model.callCount,0);
  }
});


test("native snapshot equivalence is limited to identical four-sided inherited WPS row margins",()=>{
  const same=window.DocxToolNativeFormatter.sameSnapshot;
  const base="<w:tblCellMar>"+["top","left","bottom","right"].map((x,i)=>
    '<w:'+x+' w:w="'+[0,108,0,108][i]+'" w:type="dxa"/>').join("")+"</w:tblCellMar>";
  const row = '<w:tblPrEx>'+base+'</w:tblPrEx>';
  const part='<pkg:part pkg:name="/word/document.xml"><pkg:xmlData><w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">';
  const pack=(r,cell=base,tail="",parent="tr")=>'<pkg:package>'+part+'<w:body><w:tbl><w:tblPr>'+cell+
    '</w:tblPr><w:'+parent+'>'+r+'<w:tc><w:p><w:r><w:t>A</w:t></w:r></w:p></w:tc></w:'+parent+
    '></w:tbl></w:body></w:document></pkg:xmlData></pkg:part><pkg:part pkg:name="/docProps/core.xml">'+tail+'</pkg:part></pkg:package>';
  const border = '<w:tblBorders><w:top w:val="single" w:sz="4"/></w:tblBorders>';
  const edged = content => "<w:tblPrEx>" + border + content + "</w:tblPrEx>";
  assert.equal(same(pack(row),pack("")),true);
  assert.equal(same(pack(edged(base)),pack(edged(""))),true);
  assert.equal(same(pack(edged("")),pack(edged(base))),true);
  for(const [left,right] of [
    [pack(edged(base)),pack("")],
    [pack(edged(base)),pack(edged("").replace('w:sz="4"', 'w:sz="6"'))],
    [pack(edged(base.replace("108","107"))),pack(edged(""))],
    [pack(edged(base+"<w:tblCellMar/>")),pack(edged(""))],
    [pack(edged(base)+"<w:tblPrEx/>"),pack(edged("")+"<w:tblPrEx/>")],
    [pack(edged(base),base+"<w:tblCellMar/>"),pack(edged(""),base+"<w:tblCellMar/>")],
    [pack(edged(base)).replace("<w:tblPr>","<w:tblPr/><w:tblPr>"),
      pack(edged("")).replace("<w:tblPr>","<w:tblPr/><w:tblPr>")],
    [pack(edged(base),base,"11"),pack(edged(""),base,"12")],
    [pack(edged(base)),pack(edged("")).replace(">A<",">C<")],
    [pack(row.replace("108","107")),pack("")], [pack(row,base.replace("108","107")),pack("",base.replace("108","107"))],
    [pack(row.replace("<w:tblPrEx>","<w:tblPrEx w:rsidR=\"1\">")),pack("")],
    [pack(row.replace("</w:tblPrEx>","<w:tblW w:w=\"10\"/></w:tblPrEx>")),pack("")],
    [pack(row+row),pack("")], [pack(row,base+base),pack("",base+base)],
    [pack(row,base,"","tc"),pack("",base,"","tc")],
    [pack(row),pack("").replace(">A<",">B<")], [pack(row,base,"1"),pack("",base,"2")],
    [pack(row).replace("/2006/main","/foreign"),pack("").replace("/2006/main","/foreign")],
    [pack("",base,row),pack("")],
  ]) assert.equal(same(left,right),false);
});

test("Ribbon display capability failures retain readback, yields and one undo record", async () => {
  for (const [key, action] of [["ScreenRefresh", "unsupported"], ["ScreenRefresh", "read"],
    ["ScreenUpdating", "read"], ["ScreenUpdating", "enable"], ["ScreenUpdating", "restore"]]) {
    const f = asyncFixture(), app = f.doc.Application, original = f.doc.WordOpenXML, notes = [];
    f.opts.onCheckpoint = note => notes.push(note);
    f.opts.onProgress = () => { throw Error("display only"); };
    if (action === "unsupported") delete app[key];
    else if (action === "read") Object.defineProperty(app, key, { get() { throw Error("private detail"); } });
    else {
      let enabled = false;
      app.ScreenRefresh = () => {};
      Object.defineProperty(app, key, {
        get() { return enabled; },
        set(value) {
          if (value === (action === "enable")) throw Error("private detail");
          enabled = value;
        }
      });
    }
    const result = await f.run();
    assert.ok(result.applied && !result.saved && result.animation_refresh_unavailable);
    assert.deepEqual(f.waits, [0, 0]);
    assert.equal(f.labels.length, 1);
    assert.equal(f.model.callCount, 0);
    assert.deepEqual(f.getSizes(0), [16, 16]);
    assert.deepEqual(f.getSizes(1), [16, 16]);
    const issue = notes.find(n => n.checkpoint === "paragraph_refresh_unavailable");
    assert.equal(issue.property_name, key);
    assert.equal(issue.property_action, action);
    assert.ok(!JSON.stringify(issue).includes("private detail"));
    assert.equal(notes.find(n => n.stage === "paragraph_refresh_summary").host_check_count, 2);
    assert.ok(notes.some(n => n.checkpoint === "write_readback_passed"));
    assert.ok(f.doc.Undo(1));
    assert.equal(f.doc.WordOpenXML, original);
  }
});

test("Ribbon display restoration failure cannot mask cancellation or lost ownership", async () => {
  for (const changed of [false, true]) {
    const f = asyncFixture(), app = f.doc.Application, original = f.doc.WordOpenXML;
    let enabled = false;
    app.ScreenRefresh = () => {};
    Object.defineProperty(app, "ScreenUpdating", {
      get() { return enabled; },
      set(value) { if (!value) throw Error("restore failed"); enabled = value; }
    });
    f.timerHook(() => { if (changed) f.switchDocument(); f.cancel(); });
    await assert.rejects(f.run(), e => changed
      ? e.recoveryRequired && e.nativeEvidence.ownership_lost && !e.rolledBack
      : e.message === "WPS_NATIVE_FORMAT_CANCELLED" && e.rolledBack);
    assert.equal(f.events.includes("undo-ours"), !changed);
    assert.equal(f.model.callCount, 0);
    if (!changed) assert.equal(f.doc.WordOpenXML, original);
  }
});

test("a lost Ribbon refresh is reported without discarding the verified result", async () => {
  const broken=asyncFixture();broken.doc.Application.ScreenRefresh=()=>{throw Error("display only");};
  const notes=[];broken.opts.onCheckpoint=note=>notes.push(note);
  const result=await broken.run();assert.ok(result.applied && result.animation_refresh_unavailable);
  assert.equal(broken.model.callCount,0);assert.equal(broken.labels.length,1);
  const summary=notes.find(n=>n.stage==="paragraph_refresh_summary");
  assert.equal(summary.refresh_attempt_count,1);assert.equal(summary.refresh_count,0);
  assert.equal(summary.host_check_count,2);assert.equal(summary.font_write_count,4);
  assert.equal(notes.filter(n=>n.checkpoint==="paragraph_refresh_unavailable").length,1);
});

function documentFixture(texts = ["甲一", "乙二", "丙三"], mode = "plain", parser, writerSource) {
  const f = fixture(texts), h = phaseHarness(f, true, undefined, parser, writerSource);
  f.opts.documentBatch = true;
  f.opts.plan.sections = [];
  const paragraphs = texts.map((_, i) => f.doc.Paragraphs.Item(i + 1));
  const batches = [], attempted = [], fontWrites = [];
  const original = f.doc.Range.bind(f.doc);
  const body = f.opts.plan.paragraphs;
  for (const row of body) Object.assign(row, {
    style_id:"Normal", style_name:"Normal", format:{Alignment:1, LineSpacingRule:4, LineSpacing:28.05}
  });
  f.doc.Range = (start, end) => {
    const span = original(start, end);
    if (!span.Text.includes("\r")) {
      span.Font = new Proxy(span.Font, {set(target, key, value) {
        fontWrites.push([start, end, key]);
        target[key] = value;
        return true;
      }});
      return span;
    }
    attempted.push([start, end]);
    if (mode === "unsupported") throw Error("multiple paragraphs unavailable");
    if (mode === "moved") span.Start++;
    const rows = paragraphs.filter(p => p.Range.Start >= start && p.Range.Start < end);
    for (const key of ["Tables", "Fields", "Bookmarks", "InlineShapes", "Comments", "ContentControls", "Revisions"]) {
      span[key] = coll(mode === key ? [{}] : []);
    }
    return Object.assign(span, {StoryType:1, Paragraphs:coll(rows), Sections:coll(mode === "section" ? [{},{}] : [{}]),
      ListFormat:{ListType:mode === "list" ? 1 : 0}, ParagraphFormat:new Proxy({}, {set(_, key, value) {
        batches.push([start, end, key]);
        for (const p of rows) {
          p.Range.ParagraphFormat[key] = value;
          if (mode === "partial") break;
          if (mode === "throw") throw Error("after first paragraph");
        }
        return true;
      }})});
  };
  const run = async () => {
    const before = f.doc.WordOpenXML;
    f.opts.plan.document_revision = hash(before);
    const saved = paragraphs.map(p => ({format:{...p.Range.ParagraphFormat}, style:p.Style}));
    const fonts = [...f.fonts].map(([i, font]) => [i, {...font}]);
    f.doc.Undo = count => {
      assert.equal(count, 1);
      assert.equal(f.doc.Application.UndoRecord.IsRecordingCustomRecord, false);
      f.events.push("undo-ours");
      paragraphs.forEach((p,i) => { p.Style = saved[i].style; Object.assign(p.Range.ParagraphFormat, saved[i].format); });
      for (const [i, font] of fonts) Object.assign(f.fonts.get(i), font);
      return true;
    };
    return h.run();
  };
  return {...f, ...h, run, paragraphs, batches, attempted, fontWrites, body};
}

test("capable Writer isolates a soft break even with identical Bold/Size plans on both sides", async () => {
  const parts = ["a","\v","b","\f","c"], text = parts.join("");
  const f = documentFixture([text]), row = f.body[0]; row.verify_source_layout = true;
  f.opts.plan.preserve_body_objects = true;
  row.runs = parts.map((ch, i) => ({ start_utf16:i, end_utf16:i+1, text_sha256:hash(ch),
    font:ch === "\f" ? {} : {Bold:true,Size:23} }));
  f.opts.verifyStructure = () => true;
  assert.ok((await f.run()).applied);
  assert.deepEqual(f.fontWrites.filter(([a,b])=>a<=1 && b>1).map(x=>x.join(":")).sort(), ["1:2:Bold","1:2:Size"]);
  assert.ok(!f.fontWrites.some(([a,b])=>a<=3 && b>3));
  assert.equal(f.model.texts[0],text);
});

test("manual controls are digest-only spans with no font writes and one undo on a failed proof", async () => {
  for (const valid of [true, false]) {
    const parts = ["甲😀", "\v", "乙", "\f", "丙"], text = parts.join("");
    const f = documentFixture([text]), row = f.body[0], before = f.doc.WordOpenXML;
    row.verify_source_layout = true;
    f.opts.plan.preserve_body_objects = true;
    let offset = 0;
    row.runs = parts.map((part, i) => {
      const start = offset;
      offset += part.length;
      return { start_utf16:start, end_utf16:offset, text_sha256:hash(part),
        font:i % 2 ? {} : {Size:16, Bold:true} };
    });
    f.opts.verifyStructure = () => valid;
    if (valid) {
      assert.ok((await f.run()).applied);
      for (const i of [0,1,4,6]) assert.equal(f.fonts.get(i).Size, 16);
    } else {
      await assert.rejects(f.run(), e => e.rolledBack);
      assert.equal(f.events.filter(e => e === "undo-ours").length, 1);
      assert.equal(f.doc.WordOpenXML, before);
    }
    assert.ok(f.fontWrites.length > 0);
    for (const [start,end] of f.fontWrites) assert.doesNotMatch(text.slice(start,end), /[\v\f]/);
    assert.equal(f.model.texts[0], text);
  }
});

function cleanupFixture(mode = "plain") {
  const f = documentFixture(["甲😀", "表格", "乙二"]);
  const resets = [], range = f.doc.Range;
  const table = f.paragraphs[1], tableRange = table.Range;
  Object.defineProperty(table, "Range", {get:()=>({...tableRange, Tables:coll([{}])})});
  f.body.splice(1, 1);
  f.body[0].direct_cleanup = {paragraph:true, font:true};
  f.body[0].runs = [
    {start_utf16:0, end_utf16:1, text_sha256:hash("甲"), font:{Size:16, Bold:true}},
    {start_utf16:1, end_utf16:3, text_sha256:hash("😀"), font:{Size:16, Bold:false}},
  ];
  f.doc.Range = (start, end) => {
    const r = range(start,end);
    if (start !== 0 || end !== 3) return r;
    for (const key of ["Tables","Fields","Bookmarks","InlineShapes","Comments","ContentControls","Revisions","Hyperlinks"]) {
      r[key] = coll(mode === key ? [{}] : []);
    }
    if (mode === "getter") Object.defineProperty(r,"Fields",{get(){throw Error("unsupported");}});
    if (mode === "moved") r.Start++;
    const reset = (kind) => {
      assert.equal(f.doc.Application.UndoRecord.IsRecordingCustomRecord, true);
      resets.push([kind,start,end]);
      if (kind === "paragraph") f.paragraphs[0].Range.ParagraphFormat.Alignment = 2;
      else for (const pos of [0,1]) {
        const font = f.fonts.get(pos);
        Object.assign(font, {Size:8, Bold:true});
        if ("Shadow" in font) font.Shadow = 0;
      }
      if (mode === "throw-" + kind) throw Error("private host error");
    };
    const font = r.Font;
    return Object.assign(r, {
      StoryType:mode === "story" ? 2 : 1, ListFormat:{ListType:mode === "list" ? 1 : 0},
      Paragraphs:coll(mode === "multiple" ? [{},{}] : [{}]), Sections:coll(mode === "sections" ? [{},{}] : [{}]),
      ParagraphFormat:mode === "unsupported" ? {} : {Reset:()=>reset("paragraph")},
      Font:new Proxy(font, {get(target,key) {
        if (key === "Reset") return mode === "unsupported" ? undefined : ()=>reset("font");
        return target[key];
      }})
    });
  };
  return {...f, resets};
}

test("direct cleanup resets only opted-in text before the five stages and stays in one undo record", async () => {
  assert.equal(window.DocxToolNativeFormatter.supportsDirectCleanup, true);
  for (const silent of [false, true]) {
    const f = cleanupFixture();
    if (silent) delete f.opts.animation;
    const before = f.doc.WordOpenXML;
    assert.ok((await f.run()).applied);
    assert.deepEqual(f.resets, [["paragraph",0,3],["font",0,3]]);
    assert.equal(f.paragraphs[0].Range.ParagraphFormat.Alignment, 1);
    assert.equal(f.fonts.get(0).Bold, true);
    assert.equal(f.fonts.get(1).Bold, false);
    assert.equal(f.fonts.get(1).Size, 16);
    assert.equal(f.paragraphs[1].Range.ParagraphFormat.Alignment, 0);
    assert.equal(f.fonts.get(4).Size, 12);
    assert.equal(f.fonts.get(7).Size, 16);
    const detail = f.notes.find(n=>n.checkpoint==="direct_format_cleanup");
    assert.ok(f.notes.indexOf(detail) < f.notes.findIndex(n=>n.checkpoint==="native_stage_started"));
    assert.deepEqual([detail.state,detail.paragraph_count,detail.font_range_count,detail.change_count],["completed",1,1,2]);
    assert.ok(detail.duration_ms >= 0 && !JSON.stringify(detail).includes("甲"));
    assert.equal(f.model.callCount, 0);
    assert.ok(f.doc.Undo(1));
    assert.equal(f.doc.WordOpenXML, before);
  }
});

test("direct cleanup skips ambiguous ranges and unavailable Reset but never accepts a moved range", async () => {
  for (const mode of ["Tables","Fields","Bookmarks","InlineShapes","Comments","ContentControls","Revisions","Hyperlinks",
                       "story","multiple","sections","list","getter","unsupported","moved"]) {
    const f = cleanupFixture(mode);
    if (mode === "moved") await assert.rejects(f.run(), /WPS_NATIVE_RUN_POSITION_CHANGED/);
    else {
      assert.ok((await f.run()).applied, mode);
      assert.equal(f.paragraphs[0].Range.ParagraphFormat.Alignment, 1);
      assert.equal(f.fonts.get(0).Size, 16);
    }
    assert.deepEqual(f.resets, [], mode);
    const detail = f.notes.find(n=>n.checkpoint==="direct_format_cleanup");
    assert.equal(detail.state, mode === "moved" ? "interrupted" : "skipped");
    assert.equal(detail.unresolved_count, mode === "moved" ? 1 : 0);
    assert.equal(detail.skipped_count, mode === "moved" ? 1 : 2);
    if (mode !== "moved") {
      assert.equal(detail[["getter","unsupported"].includes(mode) ? "unavailable_count" : "protected_count"], 2, mode);
    }
  }
});

test("cleanup can coexist with mandatory source layout proof, and a failed proof rolls back", async () => {
  assert.equal(window.DocxToolNativeFormatter.supportsCleanupWithLayout, true);
  for (const valid of [true, false]) {
    const f = cleanupFixture(), before = f.doc.WordOpenXML;
    f.body[0].verify_source_layout = true;
    f.body[0].direct_cleanup = {paragraph:true};
    let verified = 0;
    f.opts.verifyStructure = ({wordOpenXml}) => {
      assert.equal(wordOpenXml, f.doc.WordOpenXML);
      verified++;
      return valid;
    };
    if (valid) assert.ok((await f.run()).applied);
    else {
      await assert.rejects(f.run(), e=>e.message === "WPS_NATIVE_PRESERVATION_MISMATCH" && e.rolledBack);
      assert.equal(f.doc.WordOpenXML,before);
      assert.equal(f.events.filter(e=>e==="undo-ours").length,1);
    }
    assert.deepEqual(f.resets,[["paragraph",0,3]]);
    assert.equal(verified,1);
    const detail = f.notes.find(n=>n.checkpoint==="direct_format_cleanup");
    assert.deepEqual([detail.block_count,detail.eligible_count,detail.applied_count,detail.skipped_count,
      detail.unresolved_count],[2,1,1,1,0]);
  }
});

test("template decorations alone trigger a mark-free reset and a verified single undo", async () => {
  assert.equal(window.DocxToolNativeFormatter.supportsTemplateCleanup, true);
  for (const mode of ["plain", "unsupported", "Bookmarks", "throw-paragraph", "cancel", "bad-proof"]) {
    const f = cleanupFixture(mode);
    f.body.length = 1;
    const row = f.body[0];
    row.verify_source_layout = true;
    row.format = {Alignment:0};
    row.runs[0].font = {Size:12, Bold:false};
    row.runs[1].font = {Size:14, Bold:false};
    row.decoration_cleanup = {paragraph:true, font:true};
    for (const pos of [0,1]) Object.assign(f.fonts.get(pos), {Bold:false, Shadow:-1});
    f.opts.verifyStructure = () => mode !== "bad-proof";
    if (mode === "cancel") f.opts.animation.isCancelled = () => f.resets.length > 0;
    const before = f.doc.WordOpenXML;
    if (["throw-paragraph", "cancel", "bad-proof"].includes(mode)) {
      await assert.rejects(f.run(), error => error.rolledBack && error.nativeEvidence.rollback_snapshot_matches);
      assert.equal(f.events.filter(e => e === "undo-ours").length, 1);
    } else {
      assert.ok((await f.run()).applied);
      assert.deepEqual(f.resets, mode === "plain" ? [["paragraph",0,3],["font",0,3]] : []);
      assert.equal(f.paragraphs[0].Range.ParagraphFormat.Alignment, 0);
      assert.deepEqual([f.fonts.get(0).Size, f.fonts.get(1).Size], [12,14]);
      assert.equal(f.fonts.get(0).Shadow, mode === "plain" ? 0 : -1);
      if (mode === "plain") assert.ok(f.doc.Undo(1));
    }
    assert.equal(f.doc.WordOpenXML, before);
    assert.equal(f.model.callCount, 0);
  }
});

test("a decoration reset must be a nonempty subset of approved cleanup with a structure receipt", async () => {
  for (const bad of [{font:true}, {paragraph:false}, {all:true}, null, {}, "no-proof", "no-cleanup"]) {
    const f = cleanupFixture();
    f.body[0].direct_cleanup = {paragraph:true};
    if (bad === "no-cleanup") delete f.body[0].direct_cleanup;
    if (bad !== "no-proof") f.body[0].verify_source_layout = true;
    f.body[0].decoration_cleanup = typeof bad === "string" ? {paragraph:true} : bad;
    f.opts.verifyStructure = () => true;
    await assert.rejects(f.run(), /WPS_NATIVE_PLAN_INVALID/);
    assert.deepEqual(f.resets, []);
  }
});

test("no direct formatting and fully matching targets log zero resets without changing the plan", async () => {
  for (const matching of [false,true]) {
    const f = cleanupFixture();
    if (matching) {
      f.body[0].format = {Alignment:0};
      f.body[0].direct_cleanup = {paragraph:true};
    } else delete f.body[0].direct_cleanup;
    await f.run();
    assert.deepEqual(f.resets,[]);
    const summary = f.notes.filter(n=>n.checkpoint==="direct_format_cleanup");
    assert.equal(summary.length,1);
    const [detail]=summary;
    assert.deepEqual([detail.state,detail.change_count,detail.skipped_count,detail.applied_count,detail.eligible_count,
      detail.unchanged_count],["skipped",0,2,0,Number(matching),Number(matching)]);
  }
});

test("direct cleanup treats cancellation and mutate-then-throw as real writes requiring verified Undo", async () => {
  for (const mode of ["throw-font", "throw-paragraph", "cancel"]) {
    const f = cleanupFixture(mode), before = f.doc.WordOpenXML;
    f.opts.animation.isCancelled = () => mode === "cancel" && f.resets.length > 0;
    await assert.rejects(f.run(), error => {
      assert.equal(error.message, mode === "cancel" ? "WPS_NATIVE_FORMAT_CANCELLED" : "WPS_NATIVE_HOST_FAILURE");
      assert.ok(error.rolledBack && error.nativeEvidence.write_attempted && error.nativeEvidence.rollback_property_readback_matches);
      assert.ok(!JSON.stringify(error).includes("private host error"));
      return true;
    });
    assert.equal(f.doc.WordOpenXML,before);
    assert.equal(f.events.filter(e=>e==="undo-ours").length,1);
    const detail = f.notes.find(n=>n.checkpoint==="direct_format_cleanup");
    assert.equal(detail.state,"interrupted");
    assert.equal(detail.applied_count, mode === "throw-paragraph" ? 0 : 1);
    assert.equal(detail.unresolved_count, mode === "throw-paragraph" ? 1 : 0);
    assert.equal(f.model.callCount,0);
  }
});

test("direct cleanup never broadens a plan or dirties an already matching category", async () => {
  for (const bad of [{font:false},{font:1},{all:true},{},null]) {
    const f = cleanupFixture();
    f.body[0].direct_cleanup = bad;
    await assert.rejects(f.run(), /WPS_NATIVE_PLAN_INVALID/);
    assert.deepEqual(f.resets,[]);
  }
  const f = cleanupFixture();
  f.body[0].format = {Alignment:0};
  await f.run();
  assert.deepEqual(f.resets,[["font",0,3]]);
  const badTable = cleanupFixture();
  badTable.body[0].host_paragraph_index = 1;
  await assert.rejects(badTable.run(),/WPS_NATIVE_PARAGRAPH_CHANGED/);
  assert.deepEqual(badTable.resets,[]);
});

test("document batches merge only paragraph setters, never the last mark, mixed emphasis or text", async () => {
  for (const silent of [true, false]) {
    const f = documentFixture(["甲😀","乙二","丙三"]);
    if (silent) delete f.opts.animation;
    f.body[1].runs = [0,1].map(i => ({start_utf16:i, end_utf16:i+1, text_sha256:hash("乙二"[i]), font:{Size:16, Bold:i===0}}));
    const before = f.doc.WordOpenXML;
    assert.equal((await f.run()).applied, true);
    assert.deepEqual(f.attempted, [[0,9]]);
    assert.deepEqual(f.batches.map(x=>x[2]), ["Alignment", "LineSpacingRule", "LineSpacing"]);
    assert.ok(f.paragraphs.every(p=>p.Range.ParagraphFormat.LineSpacing === 28.05));
    assert.ok(f.fontWrites.every(([start,end]) => !f.doc.Content.Text.slice(start,end).includes("\r")));
    assert.equal(f.fonts.get(4).Bold, true);
    assert.equal(f.fonts.get(5).Bold, 0);
    assert.deepEqual(f.ticks, []);
    assert.deepEqual(f.frames, []);
    assert.equal(f.notes.find(e=>e.checkpoint==="native_stage_planned").write_mode, silent ? "document_sync" : "document_batch");
    const stages = f.notes.filter(e=>e.checkpoint==="native_stage_completed");
    assert.deepEqual(stages.map(e=>e.stage), ["page","body_base","headings","body_detail","structures"]);
    assert.equal(stages[1].merged_write_count, 3);
    assert.equal(stages[1].merged_target_count, 9);
    assert.equal(f.notes.some(e=>e.checkpoint==="write_readback_passed"), false);
    assert.ok(f.notes.some(e=>e.checkpoint==="live_readback_passed"));
    assert.equal(f.model.callCount, 0);
    assert.ok(f.doc.Undo(1));
    assert.equal(f.doc.WordOpenXML, before);
  }
});

test("document batching preserves inherited matches, selected scope, structural boundaries and style differences", async () => {
  for (const mode of ["Tables","Fields","Comments","Bookmarks","ContentControls","InlineShapes","Revisions",
                       "section","list","unsupported","selected","gap","different","heading","inherit"]) {
    const f = documentFixture(undefined, mode);
    if (mode === "selected") { f.opts.plan.scope_mode = "selected"; f.body.pop(); }
    if (mode === "gap") f.body.splice(1,1);
    if (mode === "different") f.body[1].format.Alignment = 2;
    if (mode === "heading") Object.assign(f.body[1], {style_id:"Heading1",style_name:"heading 1"});
    if (mode === "inherit") f.paragraphs[1].Range.ParagraphFormat.Alignment = 1;
    f.events.length = 0;
    assert.ok((await f.run()).applied, mode);
    if (mode === "unsupported" || mode === "section" || mode === "Tables") assert.equal(f.attempted.length, 1);
    if (mode === "inherit") {
      assert.equal(f.batches.length, 2);
      assert.ok(!f.events.includes("p1.Alignment"));
      assert.ok(f.events.includes("p0.Alignment") && f.events.includes("p2.Alignment"));
    } else assert.deepEqual(f.batches, [], mode);
    if (mode === "selected" || mode === "gap") {
      const i = mode === "gap" ? 1 : 2;
      assert.deepEqual(f.attempted, []);
      assert.equal(f.paragraphs[i].Range.ParagraphFormat.Alignment, 0);
      assert.equal(f.fonts.get(i * 3).Size, 12);
    }
    if (mode === "different") assert.equal(f.paragraphs[1].Range.ParagraphFormat.Alignment, 2);
    if (mode === "heading") assert.equal(f.paragraphs[1].Style, f.styles.get(-2));
  }
});

test("a matching document skips the setter pass but still catches a last-minute live format difference", async () => {
  for (const changed of [false, true]) {
    const f = documentFixture(["甲乙","丙丁"]), calls = [];
    for (const row of f.body) {
      row.format = {Alignment:0};
      row.runs[0].font = {Size:12};
    }
    f.opts.boundSnapshotXml = f.doc.WordOpenXML;
    f.opts.snapshotAccess = {editGuard:{changed:false}, readSnapshot:doc=>doc.WordOpenXML};
    const range = f.doc.Range, note = f.opts.onCheckpoint;
    f.doc.Range = (start,end) => { calls.push([start,end]); return range(start,end); };
    f.opts.onCheckpoint = e => {
      note(e);
      if (changed && e.checkpoint === "write_completed") f.fonts.get(4).Size = 11;
    };
    f.doc.Application.UndoRecord.StartCustomRecord = () => assert.fail("empty undo record");
    if (changed) await assert.rejects(f.run(), e=>e.message==="WPS_NATIVE_READBACK_MISMATCH" && !e.nativeEvidence.write_attempted);
    else assert.equal((await f.run()).change_count, 0);
    assert.deepEqual(calls, [[0,2],[3,5],[0,2],[3,5]]);
    assert.deepEqual(f.fontWrites, []);
    assert.deepEqual(f.batches, []);
  }
});

test("batch mode validates run boundaries before coalescing and preserves original Unicode text", async () => {
  const text = "e\u0301👩‍💻";
  for (const mode of ["same","conflict","surrogate","digest"]) {
    const f = documentFixture([text]);
    const mid = mode === "surrogate" ? 3 : 1;
    f.body[0].runs = [
      {start_utf16:0, end_utf16:mid, text_sha256:hash(text.slice(0,mid)), font:{Size:16}},
      {start_utf16:mid, end_utf16:text.length, text_sha256:hash(mode==="digest" ? "changed" : text.slice(mid)),
        font:{Size:mode==="conflict" ? 14 : 16}}
    ];
    if (mode === "same") {
      assert.ok((await f.run()).applied);
      assert.deepEqual(f.fontWrites, [[0,text.length,"Size"]]);
    } else {
      await assert.rejects(f.run(), e=>!e.nativeEvidence.write_attempted &&
        e.message===(mode==="digest" ? "WPS_NATIVE_RUN_CHANGED" : "WPS_NATIVE_PLAN_INVALID"));
      assert.equal(f.events.length, 0);
    }
    assert.equal(f.doc.Content.Text, text+"\r");
  }
});

test("partial multi-row writes and COM errors undo once, bad range identity stops before setters", async () => {
  for (const mode of ["partial","throw","moved"]) {
    const f = documentFixture(undefined, mode), before = f.doc.WordOpenXML;
    const code = {partial:"WPS_NATIVE_READBACK_MISMATCH", throw:"WPS_NATIVE_HOST_FAILURE", moved:"WPS_NATIVE_RUN_POSITION_CHANGED"}[mode];
    await assert.rejects(f.run(), e=>e.message===code && (mode==="moved" ? !e.nativeEvidence.write_attempted :
      e.rolledBack && e.nativeEvidence.rollback_snapshot_matches && e.nativeEvidence.rollback_property_readback_matches));
    assert.equal(f.events.filter(e=>e==="undo-ours").length, mode==="moved" ? 0 : 1);
    assert.equal(f.doc.WordOpenXML, before);
    assert.equal(f.model.callCount, 0);
  }
});

test("application-only receipt keeps protection and Undo without final format getters", async () => {
  for (const mode of ["strict", "applied", "format_fault", "structure_fault", "object_fault", "external_edit", "throw"]) {
    const f = documentFixture(undefined, mode === "throw" ? "throw" : "plain"),
      before = f.doc.WordOpenXML, record = f.doc.Application.UndoRecord, close = record.EndCustomRecord,
      range = f.doc.Range;
    if (mode !== "strict") f.opts.formatVerification = "not_run";
    let final = false, finalRangeReads = 0, structureChecks = 0;
    record.EndCustomRecord = () => {
      close(); final = true;
      if (mode === "format_fault") f.fonts.get(0).Size = 9;
      // Changes to protected live objects must still fail even if the server accepted.
      if (mode === "object_fault") f.doc.Comments.Item(1).Scope.Start = 1;
    };
    const optsGuard = {changed:false};
    f.opts.boundSnapshotXml = before;
    f.opts.snapshotAccess = {editGuard:optsGuard, readSnapshot:doc=>doc.WordOpenXML};
    f.doc.Range = (start,end) => {
      if (final && !f.events.includes("undo-ours")) finalRangeReads++;
      return range(start,end);
    };
    f.opts.verifyStructure = async ({wordOpenXml,packetLiteralRows}) => {
      assert.equal(wordOpenXml,f.doc.WordOpenXML);
      assert.equal(packetLiteralRows,undefined);
      structureChecks++;
      if (mode === "external_edit") f.model.rev = "foreign formatting update";
      return mode !== "structure_fault";
    };
    if (mode === "object_fault") {
      // The original text/annotation state must be part of the actual Undo fixture.
      const always = f.doc.Comments.Item(1).Scope;
      const realStart = record.StartCustomRecord;
      record.StartCustomRecord = label => {
        const start = always.Start, undo = f.doc.Undo;
        f.doc.Undo = count => { const result = undo(count); always.Start = start; return result; };
        realStart(label);
      };
    }
    if (["structure_fault", "object_fault", "external_edit", "throw"].includes(mode)) {
      await assert.rejects(f.run(), error => mode === "external_edit"
        ? error.nativeEvidence.ownership_lost && !error.rolledBack
        : error.rolledBack && error.nativeEvidence.rollback_snapshot_matches);
      assert.equal(f.events.filter(value=>value==="undo-ours").length,mode==="external_edit"?0:1);
      if (mode !== "external_edit") assert.equal(f.doc.WordOpenXML,before);
      assert.ok(!f.notes.some(e=>e.checkpoint==="live_application_passed"));
    } else {
      const result = await f.run();
      assert.equal(result.applied,true); assert.equal(result.saved,false);
      if (mode === "strict") {
        assert.ok(finalRangeReads>0);
        assert.ok(f.notes.some(e=>e.checkpoint==="live_readback_passed"));
      } else {
        assert.equal(finalRangeReads,0); assert.equal(structureChecks,1);
        assert.equal(result.format_verification,"not_run");
        assert.equal(result.transaction_integrity_verified,true);
        assert.ok(!f.notes.some(e=>e.checkpoint==="live_readback_passed"));
        assert.ok(f.notes.some(e=>e.checkpoint==="live_application_passed" && e.format_verification==="not_run"));
        assert.equal(f.fonts.get(0).Size,mode==="format_fault"?9:16);
        assert.equal(f.doc.Content.Text,f.model.texts.join("\r")+"\r");
        assert.ok(f.doc.Undo(1)); assert.equal(f.doc.WordOpenXML,before);
      }
    }
    assert.equal(f.model.callCount,0);
  }
});

function commandFixture(texts, mode = "plain", parser, writerSource) {
  const f = documentFixture(texts, mode, parser, writerSource);
  f.doc.Application.Build = "12.1.0.30321";
  // The basic fixture has protected object witnesses. This measured direct
  // route admits ordinary text only, with the retained comment anchor for
  // transaction-protection tests.
  for (const key of ["Tables", "InlineShapes", "Shapes"]) f.doc[key] = coll();
  f.opts.commandWrite = true;
  f.opts.formatVerification = "not_run";
  f.opts.verifyStructure = ({wordOpenXml}) => wordOpenXml === f.doc.WordOpenXML;
  return f;
}

test("target command ranges merge independently without overwriting a local omission or text", async () => {
  const f = commandFixture(["标题甲abc", "标题二"]), [row, heading] = f.body;
  const before = f.doc.WordOpenXML, text = f.model.texts[0];
  row.runs = [[0,2,{Size:16,Bold:true}], [2,3,{Size:16}], [3,6,{Size:16,Bold:false}]]
    .map(([start_utf16,end_utf16,font])=>({start_utf16,end_utf16,font,text_sha256:hash(text.slice(start_utf16,end_utf16))}));
  heading.style_id="Heading1";heading.style_name="heading 1";
  f.fonts.get(2).Bold=1; // deliberate gap: target plan does not own this property
  const original = f.doc.WordOpenXML, range = f.doc.Range;
  let originalFontReads=0;
  f.doc.Range=(start,end)=>{
    const r=range(start,end);
    if(!r.Text.includes("\r")) r.Font=new Proxy(r.Font,{get(target,key) {
      if(key==="Size"||key==="Bold")originalFontReads++;
      return target[key];
    }});
    return r;
  };
  const result = await f.run();
  assert.equal(originalFontReads,0);
  assert.ok(result.applied); assert.equal(result.saved,false); assert.equal(result.format_verification,"not_run");
  assert.equal(result.transaction_integrity_verified,true);assert.ok(!Object.hasOwn(result,"verified"));
  const compiled = f.notes.find(e=>e.checkpoint==="command_plan_compiled");
  assert.equal(compiled.paragraph_count,2); assert.equal(compiled.command_binding_count,2);
  assert.ok(compiled.command_paragraph_count>0 && compiled.command_font_count>0);
  assert.ok(!f.notes.some(e=>e.checkpoint==="live_readback_passed"));
  assert.deepEqual(f.fontWrites.filter(([a,b,key])=>a<text.length && key==="Size"),[[0,6,"Size"]]);
  assert.deepEqual(f.fontWrites.filter(([a,b,key])=>a<text.length && key==="Bold"),[[0,2,"Bold"],[3,6,"Bold"]]);
  assert.equal(f.fonts.get(2).Bold,1);assert.equal(f.doc.Content.Text,"标题甲abc\r标题二\r");
  assert.ok(f.doc.Undo(1)); assert.equal(f.doc.WordOpenXML,original);
  assert.notEqual(before,original); assert.equal(f.model.callCount,0);
});

test("command writer falls back on unknown build, strict verification, and protected topology", async()=>{
  for(const mode of ["unknown_build","getter","strict","table","image","shape","section_layout"]) {
    const f=commandFixture(["正文甲"]);
    if(mode==="unknown_build") f.doc.Application.Build="12.1.0.29690";
    if(mode==="getter") Object.defineProperty(f.doc.Application,"Build",{get(){throw Error("unavailable");}});
    if(mode==="strict") delete f.opts.formatVerification;
    if(mode==="table") f.doc.Tables=coll([{Range:{Start:0,End:1,Text:"正"}}]);
    if(mode==="image") f.doc.InlineShapes=coll([{Range:{Start:0,End:1,Text:"正"},Type:3}]);
    if(mode==="shape") f.doc.Shapes=coll([{Anchor:{Start:0,End:1,Text:"正"},Type:1}]);
    if(mode==="section_layout") f.opts.plan.preserve_section_layout=true;
    const result=await f.run();
    assert.ok(result.applied,mode);
    assert.ok(!f.notes.some(e=>e.checkpoint==="command_plan_compiled"),mode);
    assert.equal(result.format_verification,mode==="strict"?undefined:"not_run",mode);
    assert.equal(f.fonts.get(0).Size,16,mode);
  }
});

test("command setup rejects unknown font key and missing UndoRecord before any writes", async()=>{
  for(const mode of ["unknown_font","no_undo"]) {
    const f=commandFixture(["正文甲"]),before=f.doc.WordOpenXML;
    if(mode==="unknown_font") f.body[0].runs[0].font={Size:16,NotAFontProperty:1};
    else delete f.doc.Application.UndoRecord;
    await assert.rejects(f.run(),e=>!e.nativeEvidence.write_attempted&&
      e.message===(mode==="unknown_font"?"WPS_NATIVE_PLAN_INVALID":"WPS_NATIVE_PROPERTY_UNAVAILABLE"));
    assert.equal(f.doc.WordOpenXML,before);assert.equal(f.events.length,0);
  }
});

test("failed target commands undo once with explicit snapshot-only proof and never undo foreign edits", async()=>{
  for(const mode of ["setter","structure","external_edit"]) {
    const f=commandFixture(["正文甲"]),before=f.doc.WordOpenXML;
    if(mode==="setter") {let thrown=false; f.afterSet((tag,key)=>{if(!thrown&&tag==="f0"&&key==="Size"){thrown=true;throw Error("after native mutation");}});}
    else f.opts.verifyStructure=()=>{
      if(mode==="external_edit") f.model.rev="foreign formatting";
      return mode!=="structure";
    };
    await assert.rejects(f.run(),e=>{
      if(mode==="external_edit") return e.nativeEvidence.ownership_lost && !e.rolledBack;
      assert.ok(e.rolledBack&&e.nativeEvidence.rollback_snapshot_matches);
      assert.ok(e.nativeEvidence.rollback_snapshot_only_property_count>0);
      assert.equal(e.nativeEvidence.rollback_command_fields_verification,"snapshot_only");
      assert.equal(e.nativeEvidence.rollback_property_readback_matches,null);
      assert.equal(e.nativeEvidence.rollback_retained_property_readback_matches,true);
      return true;
    });
    assert.equal(f.events.filter(e=>e==="undo-ours").length,mode==="external_edit"?0:1);
    if(mode!=="external_edit") assert.equal(f.doc.WordOpenXML,before);
    assert.ok(!f.notes.some(e=>e.checkpoint==="live_application_passed"));assert.equal(f.model.callCount,0);
  }
});

test("command rollback receipt requires the exact invocation, verified single undo and strict original saved state",async()=>{
  for(const mode of ["exact","stable_dirty","saved_changed_during_read","snapshot_residual","wrong_revision","unfrozen","no_binding","after_rollback_rejected",
    "after_rollback_edit","after_rollback_saved","original_saved_unknown"]){
    const f=commandFixture(["正文测试"]);f.model.saved=true;
    const before=f.doc.WordOpenXML, plan=f.opts.plan;
    const binding={operation_id:"owned-operation",request_id:"this-request",document_identity:plan.document_identity,
      document_revision:mode==="wrong_revision"?"foreign-revision":hash(before),host_generation:plan.host_generation};
    if(mode!=="no_binding")f.opts.commandRollbackBinding=mode==="unfrozen"?binding:Object.freeze(binding);
    f.opts.verifyStructure=()=>false;
    let dirtied=false;
    if(mode==="stable_dirty"||mode==="snapshot_residual")f.afterSet(()=>{
      if(f.events.includes("undo-ours")) {
        if(mode==="stable_dirty")f.model.saved=false;
        else f.model.rev="surviving XML drift";
      }
    });
    if(mode==="saved_changed_during_read"){
      const old=Object.getOwnPropertyDescriptor(f.doc,"WordOpenXML").get;
      Object.defineProperty(f.doc,"WordOpenXML",{get(){
        const xml=old.call(f.doc);
        if(f.events.includes("undo-ours")&&!dirtied){dirtied=true;f.model.saved=false;}
        return xml;
      }});
    }
    if(mode==="after_rollback_rejected")f.opts.assertCurrent=({phase})=>phase!=="after_rollback";
    if(mode==="after_rollback_edit"||mode==="after_rollback_saved")f.opts.assertCurrent=({phase})=>{
      if(phase==="after_rollback"){
        if(mode==="after_rollback_edit")f.model.rev="new foreign revision";
        else f.model.saved=false;
      }
      return true;
    };
    if(mode==="original_saved_unknown"){
      let savedReads=0;
      Object.defineProperty(f.doc,"Saved",{get(){
        if(f.events.includes("undo-ours"))return false;
        return ++savedReads===2?undefined:true;
      }});
    }
    const strictLocalSuccess=["exact","wrong_revision","unfrozen","no_binding"].includes(mode);
    await assert.rejects(f.run(),e=>{
      assert.equal(e.rolledBack,strictLocalSuccess,mode);
      assert.equal(e.recoveryRequired,!strictLocalSuccess,mode);
      assert.equal(e.nativeEvidence.rollback_single_undo_confirmed,true,mode);
      assert.equal(e.nativeEvidence.rollback_undo_count,1,mode);
      assert.equal(e.nativeEvidence.rollback_property_readback_matches,null,mode);
      assert.equal(e.nativeEvidence.rollback_standard_property_readback_matches,null,mode);
      assert.equal(e.nativeEvidence.rollback_command_fields_verification,"snapshot_only",mode);
      if(mode==="exact"){
        assert.equal(e.commandRollbackReceipt,binding);
        assert.equal(e.nativeEvidence.rollback_snapshot_receipt_verified,true);
        assert.equal(e.nativeEvidence.rollback_retained_property_readback_matches,true);
        assert.equal(e.nativeEvidence.rollback_retained_standard_property_readback_matches,true);
        assert.equal(e.nativeEvidence.rollback_saved_matches,true);
        assert.equal(e.nativeEvidence.rollback_grid_verification,"not_applicable");
      }else{
        assert.equal(e.commandRollbackReceipt,undefined,mode);
        assert.notEqual(e.nativeEvidence.rollback_snapshot_receipt_verified,true,mode);
      }
      if(mode==="snapshot_residual"||mode==="after_rollback_edit")assert.equal(e.nativeEvidence.rollback_snapshot_matches,false);
      if(["stable_dirty","after_rollback_saved","original_saved_unknown"].includes(mode))assert.equal(e.nativeEvidence.rollback_saved_matches,false);
      if(mode==="saved_changed_during_read")assert.equal(e.nativeEvidence.rollback_saved_state_stable,false);
      return true;
    });
    assert.equal(f.events.filter(e=>e==="undo-ours").length,1,mode);
    assert.equal(f.model.callCount,0,mode);
  }
});

test("final mixed-parent readback covers each leaf, falls back on ambiguity and detects a changed last glyph", async () => {
  for (const mode of ["uniform","ambiguous","getter","font","range","tail","wrong-bounds"]) {
    const f = documentFixture(["甲乙丙丁"]);
    f.fonts.get(2).Size = f.fonts.get(3).Size = 14;
    f.body[0].runs[0].font = {Size:16};
    const before = f.doc.WordOpenXML, calls = [];
    const record = f.doc.Application.UndoRecord, close = record.EndCustomRecord, range = f.doc.Range;
    let final = false;
    record.EndCustomRecord = () => { close(); final = true; if (mode === "tail") f.fonts.get(3).Size = 11; };
    f.doc.Range = (start, end) => {
      const r = range(start, end);
      if (!final || f.events.includes("undo-ours")) return r;
      calls.push([start,end]);
      if (start !== 0 || end !== 4) return r;
      if (mode === "wrong-bounds") r.End--;
      if (mode === "range") throw Error("aggregate unavailable");
      if (mode === "font") Object.defineProperty(r, "Font", { get() { throw Error("font"); } });
      if (mode === "getter") r.Font = {get Size() { throw Error("size"); }};
      if (mode === "ambiguous") r.Font = {Size:9999999};
      return r;
    };
    if (mode === "tail" || mode === "wrong-bounds") {
      await assert.rejects(f.run(), e=>e.rolledBack && e.nativeEvidence.rollback_property_readback_matches &&
        e.message===(mode==="tail" ? "WPS_NATIVE_READBACK_MISMATCH" : "WPS_NATIVE_RUN_POSITION_CHANGED"));
      assert.equal(f.doc.WordOpenXML, before);
    } else {
      assert.ok((await f.run()).applied);
      const receipt = f.notes.find(e=>e.checkpoint==="live_readback_passed");
      assert.equal(receipt.native_batch_proven_property_count, mode==="uniform" ? 2 : 0);
      assert.equal(receipt.native_batch_range_count, 1);
      assert.equal(receipt.native_readback_property_count + receipt.native_batch_proven_property_count, receipt.property_op_count);
      assert.deepEqual(calls, mode==="uniform" ? [[0,4]] : [[0,4],[0,2],[2,4]]);
    }
  }
});

test("document batching uses one canonical style and rechecks cancellation, edits and ownership at budget yields", async () => {
  for (const mode of ["normal","cancel","edit","switch","record","failure"]) {
    const f = asyncFixture({shared:true}), before = f.doc.WordOpenXML, notes = [];
    f.opts.documentBatch = true; f.opts.refreshParagraphs = false;
    f.opts.boundSnapshotXml = before;
    f.opts.snapshotAccess = {editGuard:{changed:false}, readSnapshot:doc=>doc.WordOpenXML};
    f.win.performance = {now:()=>f.direct.size ? 60 : 0};
    f.opts.onCheckpoint = e=>notes.push(e);
    f.doc.Styles.Add = () => assert.fail("no temporary style");
    f.timerHook(() => {
      if (mode === "cancel") f.cancel();
      if (mode === "edit") f.opts.snapshotAccess.editGuard.changed = true;
      if (mode === "switch") f.switchDocument();
      if (mode === "record") f.foreignRecord();
    });
    if (mode === "failure") f.failAt(1);
    if (mode === "normal") {
      assert.ok((await f.run()).applied);
      assert.deepEqual(f.getSizes(1), [16,16]);
      assert.equal(f.state().canonical, 16);
      assert.ok(f.doc.Undo(1));
      assert.equal(f.doc.WordOpenXML, before);
    } else if (mode === "cancel" || mode === "failure") {
      await assert.rejects(f.run(), e=>e.rolledBack && e.nativeEvidence.rollback_snapshot_matches &&
        e.message===(mode==="cancel" ? "WPS_NATIVE_FORMAT_CANCELLED" : "WPS_NATIVE_HOST_FAILURE"));
      assert.equal(f.doc.WordOpenXML, before);
      assert.equal(f.events.filter(e=>e==="undo-ours").length, 1);
    } else {
      await assert.rejects(f.run(), e=>e.recoveryRequired && e.nativeEvidence.ownership_lost);
      assert.ok(!f.events.includes("undo-ours"));
      assert.ok(notes.some(e=>e.checkpoint==="paragraph_batch_stopped"));
    }
    assert.equal(f.labels.length,1);
    assert.deepEqual(f.frames, []);
    assert.deepEqual(f.waits, [0]);
    assert.equal(f.model.callCount, 0);
  }
});

test("document-batch font ranges reuse exact SetRange, fall back on unsupported moves, and reject wrong bounds", async () => {
  for (const mode of ["normal","unsupported","moved"]) {
    const f=asyncFixture({texts:["AB","CD"]});
    f.opts.documentBatch=true; f.opts.refreshParagraphs=false;
    const base=f.doc.Range.bind(f.doc);let moves=0;
    f.doc.Range=(start,end)=>{
      let current=base(start,end), corrupt=false;
      return new Proxy({}, {get(_,key){
        if(key==="SetRange")return (a,b)=>{
          moves++;
          if(mode==="unsupported")throw Error("unsupported positioning");
          current=base(a,b); if(mode==="moved")corrupt=true;
        };
        if(key==="Start"&&corrupt)return current.Start+1;
        return current[key];
      }});
    };
    const before=f.doc.WordOpenXML;
    if(mode==="moved") {
      await assert.rejects(f.run(),e=>e.message==="WPS_NATIVE_RUN_POSITION_CHANGED" && !e.nativeEvidence.write_attempted);
      assert.equal(f.doc.WordOpenXML,before);
    } else {
      assert.ok((await f.run()).applied);
      assert.deepEqual(f.getSizes(0),[16,16]);assert.deepEqual(f.getSizes(1),[16,16]);
      assert.ok(f.doc.Undo(1));assert.equal(f.doc.WordOpenXML,before);
    }
    assert.ok(moves>0,mode);
  }
});

test("document batch does not undo a new record opened during async rollback confirmation", async () => {
  const f = asyncFixture();
  f.opts.documentBatch = true; f.opts.refreshParagraphs = false;
  f.failAt(1);
  f.opts.assertCurrent = ({phase}) => {
    if (phase === "before_rollback") f.foreignRecord();
    return true;
  };
  await assert.rejects(f.run(), e=>e.recoveryRequired && e.nativeEvidence.ownership_lost);
  assert.ok(!f.events.includes("undo-ours"));
  assert.equal(f.model.callCount, 0);
});

function phaseHarness(f, quiet=false, onTimer, parser, writerSource=source) {
  const ticks=[], frames=[], notes=[];
  let recording=false, label="";
  f.doc.Application={ ScreenUpdating:true, ScreenRefresh() { frames.push(f.doc.WordOpenXML); },
    UndoRecord:{get IsRecordingCustomRecord(){return recording;},get CustomRecordLevel(){return Number(recording);},
      get CustomRecordName(){return label;},StartCustomRecord(value){recording=true;label=value;},
      EndCustomRecord(){recording=false;label="";}} };
  if (!f.doc.Undo) f.doc.Undo=()=>false;
  f.opts.saveToDisk=false; f.opts.refreshParagraphs=!quiet;
  f.opts.animation={};
  f.opts.onCheckpoint=(event)=>notes.push({...event,setters:f.events.length});
  const win={setTimeout(callback,ms){ticks.push(ms);onTimer?.(ticks.length);setImmediate(callback);}};
  vm.runInNewContext(writerSource,{window:win,DOMParser:parser});
  return {notes,ticks,frames,win,run:()=>win.DocxToolNativeFormatter.apply(f.opts)};
}

for (const [role, sid, name, label] of [
  ["recipient", "DCT-Recipient", "Docxtool Recipient", "各社区服务站："],
  ["attachment_page_mark", "DCT-AttachmentMark", "Docxtool Attachment Mark", "附件 1"],
  ["attachment_title", "DCT-AttachmentTitle", "Docxtool Attachment Title", "问题整改记录表"],
]) test(`${role} binding clears inherited points on the live paragraph, not the old format proxy`, async () => {
  for (const quiet of [false, true]) {
    const f = fixture([label, "请认真组织开展专项检查。"]);
    const [row, body] = f.opts.plan.paragraphs;
    const normal = f.styles.get(-1);
    const recipient = { ...normal, NameLocal: name, BuiltIn: 0, BaseStyle: normal };
    f.styles.set(name, recipient);
    row.style_id = sid; row.style_name = name;
    row.format = { LeftIndent: 0, RightIndent: 0, FirstLineIndent: 0,
      CharacterUnitLeftIndent: 0, CharacterUnitRightIndent: 0, CharacterUnitFirstLineIndent: 0 };
    if (role === "attachment_title") Object.assign(row.format, {
      Alignment: 1, LineSpacingRule: 4, LineSpacing: 28, LineUnitBefore: 1, LineUnitAfter: 1,
      DisableLineHeightGrid: false,
    });
    body.style_id = "Normal"; body.style_name = "Normal"; body.format = {};
    for (const item of [row, body]) item.runs[0].font = {};
    f.opts.plan.sections = [];
    const p = f.doc.Paragraphs.Item(1), oldRange = Object.getOwnPropertyDescriptor(p, "Range").get;
    const prior = { ...row.format, FirstLineIndent: 42.5, CharacterUnitFirstLineIndent: 2 };
    const current = { ...row.format, FirstLineIndent: 42.5, LeftIndent: 32, RightIndent: 16 };
    if (role === "attachment_title") Object.assign(current, {
      Alignment: 0, LineSpacingRule: 0, LineSpacing: 18, LineUnitBefore: 0, LineUnitAfter: 3,
      DisableLineHeightGrid: true,
    });
    Object.defineProperty(p, "Range", { get() {
      return { ...oldRange.call(p), ParagraphFormat: p.Style === recipient ? current : prior };
    } });
    const other = f.doc.Paragraphs.Item(2).Range.ParagraphFormat;
    other.CharacterUnitFirstLineIndent = 2; other.FirstLineIndent = 42.5;
    f.opts.plan.document_revision = hash(f.doc.WordOpenXML);
    const h = phaseHarness(f, quiet);
    assert.equal((await h.run()).applied, true);
    assert.equal(current.FirstLineIndent, 0);
    assert.equal(current.CharacterUnitFirstLineIndent, 0);
    assert.equal(prior.FirstLineIndent, 42.5);
    assert.equal(other.FirstLineIndent, 42.5);
    assert.equal(current.LeftIndent, 0);
    assert.equal(current.RightIndent, 0);
    assert.deepEqual(current, row.format);
    const checkpoint = role === "attachment_page_mark" ? "attachment_mark_readback" : "live_readback_passed";
    const live = h.notes.find(e => e.checkpoint === checkpoint && e.type_id === role);
    if (role === "attachment_title") assert.equal(live.property_action, "verify_attachment_title_indent");
    assert.equal(live.type_id, role); assert.equal(live.host_paragraph_index, 0);
    assert.equal(live.observed_indent_pt, 0); assert.equal(live.actual_value, 0);
    assert.ok(!JSON.stringify(live).includes(label));
    f.opts.plan.document_revision = hash(f.doc.WordOpenXML);
    assert.equal((await h.run()).change_count, 0);
    assert.equal(f.model.callCount, 0);
    if (quiet) assert.equal(h.ticks.length, 0);
  }
});

test("ordinary zero indents bind to the live paragraph after style changes in both modes", async () => {
  for (const quiet of [false, true]) {
    const f = fixture(["专项核查通知"]), row = f.opts.plan.paragraphs[0], p = f.doc.Paragraphs.Item(1);
    row.style_id = "DCT-Title"; row.style_name = "Docxtool Title";
    const normal = f.styles.get(-1);
    const target = { ...normal, NameLocal: row.style_name, BuiltIn: 0, BaseStyle: normal };
    f.styles.set(row.style_name, target);
    row.format = { FirstLineIndent: 0, CharacterUnitFirstLineIndent: 0,
      CharacterUnitLeftIndent: 1.5, RightIndent: 0, CharacterUnitRightIndent: 0 };
    row.runs[0].font = {}; f.opts.plan.sections = [];
    const oldRange = Object.getOwnPropertyDescriptor(p, "Range").get;
    const prior = { ...row.format };
    const live = { ...prior, FirstLineIndent: 42.5, RightIndent: 18 };
    Object.defineProperty(p, "Range", { get() {
      return { ...oldRange.call(p), ParagraphFormat: p.Style === target ? live : prior };
    } });
    f.opts.plan.document_revision = hash(f.doc.WordOpenXML);
    const h = phaseHarness(f, quiet);
    assert.equal((await h.run()).applied, true);
    assert.deepEqual(live, row.format);
    assert.equal(f.model.callCount, 0);
    if (quiet) assert.equal(h.ticks.length, 0);
  }
});

test("Heading2 dual-zero first line settles after character units and font, without changing nonzero indents", async () => {
  for (const quiet of [true, false]) for (const scope of ["whole", "selected"]) {
    const f = fixture(["简短标题", "（一）普通二级标题"]);
    const heading = { ...f.styles.get(-1), NameLocal: "标题 2", Font: { Size: 14, Bold: false } };
    f.styles.set(-3, heading);
    f.styles.set("标题 2", heading);
    Object.defineProperty(f.doc.Styles, "Count", { get: () => f.styles.size });
    f.doc.Styles.Add = name => {
      const style = { NameLocal: name, BuiltIn: 0, Font: { ...heading.Font }, ParagraphFormat: {},
        Delete() { f.styles.delete(name); } };
      f.styles.set(name, style);
      return style;
    };
    const [short, numbered] = f.opts.plan.paragraphs;
    for (const row of [short, numbered]) {
      row.style_id = "Heading2"; row.style_name = "heading 2";
    }
    short.format = { Alignment: 1, FirstLineIndent: 0, CharacterUnitFirstLineIndent: 0, LineSpacing: 28 };
    numbered.format = { CharacterUnitFirstLineIndent: 2 };
    numbered.runs[0].font = {};
    f.opts.plan.scope_mode = scope; f.opts.plan.sections = [];
    if (scope === "selected") f.opts.plan.paragraphs.pop();
    const [p, next] = [f.doc.Paragraphs.Item(1), f.doc.Paragraphs.Item(2)];
    const fmt = p.Range.ParagraphFormat, other = next.Range.ParagraphFormat;
    Object.assign(fmt, { FirstLineIndent: 32, CharacterUnitFirstLineIndent: 2 });
    Object.assign(other, { FirstLineIndent: 32, CharacterUnitFirstLineIndent: 2 });
    if (scope === "whole") next.Style = heading;
    // Real Writer exposes these two values separately. A transition to
    // zero characters can retain/recompute the old point indent.
    f.afterSet((tag, key, values) => {
      if (tag === "p0" && key === "CharacterUnitFirstLineIndent" &&
          values.CharacterUnitFirstLineIndent === 0) values.FirstLineIndent = 32;
    });
    f.opts.plan.document_revision = hash(f.doc.WordOpenXML);
    const original = f.doc.WordOpenXML, text = f.doc.Content.Text;
    const h = phaseHarness(f, quiet);
    const originalStyle = p.Style, fontBefore = [...f.fonts].map(([i, val]) => [i, val.Size, val.Bold]);
    let undoCount = 0;
    f.doc.Undo = (count) => {
      assert.equal(count, 1); assert.equal(f.doc.Application.UndoRecord.IsRecordingCustomRecord, false);
      undoCount++;
      p.Style = originalStyle;
      Object.assign(fmt, { Alignment: 0, FirstLineIndent: 32, CharacterUnitFirstLineIndent: 2, LineSpacing: 10 });
      for (const [i, size, bold] of fontBefore) Object.assign(f.fonts.get(i), { Size: size, Bold: bold });
      return true;
    };
    f.events.length = 0;
    const out = await h.run();
    assert.equal(out.applied, true);
    assert.equal(fmt.FirstLineIndent, 0);
    assert.equal(fmt.CharacterUnitFirstLineIndent, 0);
    assert.equal(other.FirstLineIndent, 32);
    assert.equal(other.CharacterUnitFirstLineIndent, 2);
    assert.equal(f.events.filter(event => event === "p0.FirstLineIndent").length, 1);
    assert.ok(f.events.lastIndexOf("p0.FirstLineIndent") > f.events.lastIndexOf("p0.CharacterUnitFirstLineIndent"));
    assert.ok(f.events.lastIndexOf("p0.FirstLineIndent") > f.events.lastIndexOf("f0.Bold"));
    assert.equal(f.doc.Content.Text, text);
    assert.equal(f.model.callCount, 0);
    assert.ok(f.doc.Undo(1));
    assert.equal(undoCount, 1);
    assert.equal(f.doc.WordOpenXML, original);
  }
});

test("Normal paragraph settles explicit dual-zero after a native character-indent setter reinstates 28 points", async () => {
  for (const quiet of [true, false]) {
    const f = fixture(["Body"]);
    const row = f.opts.plan.paragraphs[0], fmt = f.doc.Paragraphs.Item(1).Range.ParagraphFormat;
    row.style_id = "Normal"; row.style_name = "Normal";
    row.format = { FirstLineIndent:0, CharacterUnitFirstLineIndent:0, CharacterUnitLeftIndent:2 };
    row.runs[0].font = {}; f.opts.plan.sections = [];
    Object.assign(fmt, { FirstLineIndent:28, CharacterUnitFirstLineIndent:2, CharacterUnitLeftIndent:0 });
    f.afterSet((tag,key,values) => {
      if (tag === "p0" && key === "CharacterUnitFirstLineIndent" && values.CharacterUnitFirstLineIndent === 0) values.FirstLineIndent = 28;
    });
    f.opts.plan.document_revision = hash(f.doc.WordOpenXML);
    const out = await phaseHarness(f,quiet).run();
    assert.equal(out.applied,true); assert.equal(fmt.FirstLineIndent,0);
    assert.equal(fmt.CharacterUnitFirstLineIndent,0); assert.equal(fmt.CharacterUnitLeftIndent,2);
  }
});

test("a WPS setter silently ignoring a recipient point reset fails readback before save", async () => {
  const f = fixture(["各社区服务站："]), row = f.opts.plan.paragraphs[0];
  const name = "Docxtool Recipient", p = f.doc.Paragraphs.Item(1);
  f.styles.set(name, { ...f.styles.get(-1), NameLocal: name, BuiltIn: 0 });
  row.style_id = "DCT-Recipient"; row.style_name = name;
  row.format = { FirstLineIndent: 0, CharacterUnitFirstLineIndent: 0 };
  row.runs[0].font = {}; f.opts.plan.sections = [];
  const fmt = p.Range.ParagraphFormat;
  fmt.CharacterUnitFirstLineIndent = 0;
  Object.defineProperty(fmt, "FirstLineIndent", { enumerable: true, get: () => 42.5, set() {} });
  const baseline = f.doc.WordOpenXML;
  f.opts.plan.document_revision = hash(baseline);
  await assert.rejects(apply(f.opts), e => e.message === "WPS_NATIVE_READBACK_MISMATCH" &&
    e.rolledBack && e.nativeEvidence.property_name === "FirstLineIndent" &&
    e.nativeEvidence.actual_value === 42.5 && e.nativeEvidence.expected_value === 0);
  assert.equal(f.doc.WordOpenXML, baseline);
  assert.equal(f.model.callCount, 0);
});

test("a uniform twenty-character paragraph uses one bound range and one guarded yield",async()=>{
  const text="甲乙丙丁戊己庚辛壬癸甲乙丙丁戊己庚辛壬癸";
  const f=fixture([text]),row=f.opts.plan.paragraphs[0];
  row.style_id="Heading1";row.style_name="标题 1";row.format={};
  row.runs=[{start_utf16:0,end_utf16:text.length,text_sha256:hash(text),font:{Size:16}}];
  f.doc.Paragraphs.Item(1).Style=f.styles.get(-2);
  f.opts.plan.sections=[];f.opts.plan.styles=[];f.opts.plan.document_revision=hash(f.doc.WordOpenXML);
  let timerCount=0;const hostChecks=[];
  f.opts.assertCurrent=({phase})=>{if(phase==="between_batches") hostChecks.push(timerCount);return true;};
  const h=phaseHarness(f,false,()=>{timerCount++;});
  assert.equal((await h.run()).applied,true);
  const yielded=h.notes.filter(x=>x.checkpoint==="paragraph_batch_yielded");
  assert.equal(yielded.length,1);
  assert.deepEqual(hostChecks,[1]);
  assert.equal(yielded[0].batch_kind,"paragraph");
  assert.ok(yielded[0].host_check_performed);
  assert.ok(yielded.every(x=>x.host_check_interval===0 && x.host_check_policy==="every_yield"));
  const summary=h.notes.find(x=>x.checkpoint==="paragraph_refresh_completed" && x.stage==="paragraph_refresh_summary");
  assert.equal(summary.font_range_count,1);assert.equal(summary.host_check_count,1);
});

test("a paragraph coalesces only adjacent matching targets and paints the final local emphasis once", async () => {
  const text = "甲乙丙丁戊己", f = fixture([text]), row = f.opts.plan.paragraphs[0];
  f.doc.Paragraphs.Item(1).Style = f.styles.get(-2);
  f.opts.plan.document_revision = hash(f.doc.WordOpenXML);
  f.opts.plan.sections = [];
  row.runs = [
    [0, 1, { Size: 16, Bold: false }], [1, 2, { Bold: false, Size: 16 }],
    [2, 4, { Size: 16, Bold: true }], [4, 6, { Size: 18, NameFarEast: "黑体" }]
  ].map(([start, end, font]) => ({
    start_utf16: start, end_utf16: end, text_sha256: hash(text.slice(start, end)), font
  }));
  const range = f.doc.Range, calls = new Set();
  f.doc.Range = (start, end) => { calls.add(start + "-" + end); return range(start, end); };
  const h = phaseHarness(f);
  assert.ok((await h.run()).applied);
  assert.deepEqual([...calls], ["0-2", "2-4", "4-6"]);
  assert.equal(h.notes.find(x => x.stage === "paragraph_refresh_summary").font_range_count, 3);
  assert.equal(h.frames.length, 1);
  assert.deepEqual(h.ticks, [0]);
  const fonts = JSON.parse(h.frames[0])[4];
  assert.deepEqual(fonts.map(font => font.Size), [16, 16, 16, 16, 18, 18]);
  assert.deepEqual(fonts.map(font => !!font.Bold), [false, false, true, true, false, false]);
  assert.deepEqual(fonts.map(font => font.NameFarEast), ["宋体", "宋体", "宋体", "宋体", "黑体", "黑体"]);
});

test("an unchanged paragraph completes without any write, native refresh or presentation yield", async () => {
  const f = fixture(["甲乙丙丁"]), row = f.opts.plan.paragraphs[0];
  f.opts.plan.sections = [];
  Object.assign(row, { style_id: "Normal", style_name: "正文", format: { Alignment: 0 } });
  row.runs[0].font = { Size: 12, Bold: false };
  const h = phaseHarness(f);
  assert.equal((await h.run()).change_count, 0);
  assert.deepEqual(f.events, []);
  assert.deepEqual(h.frames, []);
  assert.deepEqual(h.ticks, []);
  const summary = h.notes.find(x => x.stage === "paragraph_summary");
  assert.equal(summary.refresh_count, 0);
  assert.equal(summary.font_write_count, 0);
  assert.equal(summary.last_refresh_state, "unchanged");
});

test("animated native writes treat combining marks, variation selectors, flags, skin tones, keycaps and ZWJ emoji as atomic graphemes",async()=>{
  const text="中A1，e\u0301✈️👍🏽🇯🇵👩‍💻1️⃣😀";
  const expected=["中","A","1","，","e\u0301","✈️","👍🏽","🇯🇵","👩‍💻","1️⃣","😀"];
  const f=fixture([text]),row=f.opts.plan.paragraphs[0];
  row.style_id="Heading1";row.style_name="标题 1";row.format={};
  row.runs=[{start_utf16:0,end_utf16:text.length,text_sha256:hash(text),font:{Size:16}}];
  f.doc.Paragraphs.Item(1).Style=f.styles.get(-2);
  const combiningStart=expected.slice(0,4).reduce((sum,value)=>sum+value.length,0);
  f.fonts.get(combiningStart+1).Size=14; // A mixed original inside one grapheme must still be written atomically.
  f.opts.plan.sections=[];f.opts.plan.styles=[];f.opts.plan.document_revision=hash(f.doc.WordOpenXML);
  const rangeCalls=[],range=f.doc.Range.bind(f.doc);
  f.doc.Range=(start,end)=>{rangeCalls.push([start,end]);return range(start,end);};
  const rangeCountsAtTimer=[];
  const h=phaseHarness(f,false,()=>rangeCountsAtTimer.push(rangeCalls.length));
  assert.equal((await h.run()).applied,true);
  const yielded=h.notes.filter(x=>x.checkpoint==="paragraph_batch_yielded");
  assert.equal(yielded.length,1);assert.deepEqual(h.ticks,[0]);
  assert.equal(yielded[0].batch_kind,"paragraph");
  assert.equal(h.frames.length,1);
  assert.deepEqual(JSON.parse(h.frames[0])[4].map(font=>font.Size),Array.from(text,()=>16));
  assert.deepEqual(rangeCalls[0],[0,text.length]);
  assert.ok(rangeCalls.some(([start,end])=>start===combiningStart+1 && end===combiningStart+2));
  assert.ok(rangeCalls.every(([start,end])=>!/[\uDC00-\uDFFF]/.test(text[start]||"") &&
    !/[\uDC00-\uDFFF]/.test(text[end]||"")));
  const summary=h.notes.find(x=>x.stage==="paragraph_refresh_summary");
  assert.equal(summary.font_write_count,summary.font_range_count);
  assert.ok(summary.font_range_count>1);
  assert.equal(rangeCalls.length-rangeCountsAtTimer[0],2*summary.font_range_count);
});

test("a grapheme spanning Engine runs is one display batch, while conflicting target fonts fail before writes",async()=>{
  const text="e\u0301",f=fixture([text]),row=f.opts.plan.paragraphs[0];
  row.style_id="Heading1";row.style_name="标题 1";row.format={};
  f.doc.Paragraphs.Item(1).Style=f.styles.get(-2);
  row.runs=[
    {start_utf16:0,end_utf16:1,text_sha256:hash("e"),font:{Size:16}},
    {start_utf16:1,end_utf16:2,text_sha256:hash("\u0301"),font:{Size:16}}
  ];
  f.opts.plan.sections=[];f.opts.plan.styles=[];f.opts.plan.document_revision=hash(f.doc.WordOpenXML);
  const h=phaseHarness(f);
  assert.equal((await h.run()).applied,true);
  const yielded=h.notes.filter(x=>x.checkpoint==="paragraph_batch_yielded");
  assert.equal(yielded.length,1);
  assert.equal(h.notes.find(x=>x.stage==="paragraph_refresh_summary").font_range_count,1);
  assert.deepEqual(JSON.parse(h.frames[0])[4].map(font=>font.Size),[16,16]);

  const conflict=fixture([text]),bad=conflict.opts.plan.paragraphs[0];
  bad.style_id="Heading1";bad.style_name="标题 1";bad.format={};
  conflict.doc.Paragraphs.Item(1).Style=conflict.styles.get(-2);
  bad.runs=[
    {start_utf16:0,end_utf16:1,text_sha256:hash("e"),font:{Size:16}},
    {start_utf16:1,end_utf16:2,text_sha256:hash("\u0301"),font:{Size:18}}
  ];
  conflict.opts.plan.sections=[];conflict.opts.plan.styles=[];
  conflict.opts.plan.document_revision=hash(conflict.doc.WordOpenXML);
  const baselineEvents=conflict.events.length;
  const rejected=phaseHarness(conflict);
  await assert.rejects(rejected.run(),(error)=>error.message==="WPS_NATIVE_PLAN_INVALID" &&
    error.nativeEvidence?.property_action==="grapheme_run_conflict");
  assert.deepEqual(rejected.ticks,[]);assert.deepEqual(rejected.frames,[]);assert.equal(conflict.events.length,baselineEvents);
});

test("one preplanned phase order for Ribbon and quiet; titles by level, bodies top-to-bottom, no phantom structure frames",async()=>{
  const roles=["Heading3","Normal","Heading1","DCT-Title","Heading1","Heading4","Normal","DCT-AttachmentTitle","Heading2"];
  const final=[];
  for(const quiet of [false,true]){
    const f=fixture(roles.map(()=>"甲😀"));
    const title=f.styles.get("Docxtool Title");
    for(let level=2;level<=4;level++){
      const obj={...f.styles.get(-2),NameLocal:"标题 "+level};
      f.styles.set(-level-1,obj);f.styles.set(obj.NameLocal,obj);
    }
    const att={...title,NameLocal:"Docxtool Attachment Title"};f.styles.set(att.NameLocal,att);
    f.opts.plan.paragraphs.forEach((row,i)=>{
      row.style_id=roles[i];
      row.style_name=roles[i]==="DCT-AttachmentTitle"?att.NameLocal:roles[i]==="DCT-Title"?title.NameLocal:roles[i];
    });
    const h=phaseHarness(f,quiet);
    assert.equal((await h.run()).applied,true);
    const completed=h.notes.filter(x=>x.checkpoint==="native_stage_completed");
    assert.deepEqual(completed.map(x=>x.stage),["page","body_base","headings","body_detail","structures"]);
    assert.deepEqual(h.notes.filter(x=>x.checkpoint==="native_stage_started").map(x=>x.stage),completed.map(x=>x.stage));
    const planned=h.notes.find(x=>x.checkpoint==="native_stage_planned");
    assert.equal(planned.setters,0);
    assert.equal(planned.font_range_count,18);
    assert.equal(planned.font_property_op_count,36);
    assert.equal(planned.write_mode,quiet?"document_sync":"paragraph_batch");
    assert.equal(completed.at(-1).change_count,0);assert.equal(completed.at(-1).block_count,0);
    final.push(f.doc.WordOpenXML);
    if(quiet) {assert.deepEqual(h.ticks,[]);assert.deepEqual(h.frames,[]);continue;}
    const yielded=h.notes.filter(x=>x.checkpoint==="paragraph_batch_yielded");
    const expected=[["page",undefined,undefined,undefined]];
    for(const index of [1,6]) expected.push(["body_base",index,undefined,"paragraph"]);
    for(const [level,index] of [[0,3],[0,7],[1,2],[1,4],[2,8],[3,0],[4,5]]) expected.push(["headings",index,level,"paragraph"]);
    for(const index of [1,6]) expected.push(["body_detail",index,undefined,"paragraph"]);
    assert.deepEqual(yielded.map(x=>[x.stage,x.host_paragraph_index,x.heading_level,x.batch_kind]),expected);
    const totals=h.notes.find(x=>x.stage==="paragraph_refresh_summary");
    assert.equal(totals.write_mode,"paragraph_batch");
    assert.equal(totals.font_range_count,18);
    assert.equal(totals.paragraph_batch_count,11);
    assert.equal(totals.font_write_count,36);
    assert.equal(totals.refresh_count,12);
    const rows=h.notes.filter(x=>x.stage==="paragraph_summary");
    assert.equal(rows.length,9);
    assert.ok(rows.every(row=>row.font_write_count===4));
    assert.deepEqual(h.ticks,yielded.map(()=>0));assert.equal(h.frames.length,h.ticks.length);
  }
  assert.equal(final[0],final[1]);
});

test("the real footer plan dispatches only at the last phase and owns one native refresh and event-loop yield",async()=>{
  const f=pageBoxApplyFixture();f.opts.verifyStructure=()=>true;
  const h=phaseHarness(f);
  assert.equal((await h.run()).applied,true);
  const completed=h.notes.filter(x=>x.checkpoint==="native_stage_completed");
  assert.ok(completed.slice(0,-1).every(x=>x.change_count===0));
  assert.equal(completed.at(-1).stage,"structures");assert.equal(completed.at(-1).block_count,1);
  assert.deepEqual(h.notes.filter(x=>x.checkpoint==="paragraph_batch_yielded").map(x=>x.stage),["structures"]);
  assert.deepEqual(h.ticks,[0]);assert.equal(f.pageBox.created.length,3);
});


test("slow preflight yields before undo, detects edits and cancellation without writing", async () => {
  for (const scenario of ["cancel", "switch", "edit", "normal"]) {
    const f = asyncFixture(), ranges = f.doc.Range.bind(f.doc), notes = [];
    let time = 0, reading = true;
    f.win.performance = {now: () => time};
    f.doc.Range = (a,b) => {
      if (reading) time += 1100;
      return ranges(a,b);
    };
    f.opts.onCheckpoint = entry => {
      notes.push(entry);
      if (entry.checkpoint === "native_stage_planned") reading = false;
    };
    f.timerHook(n => {
      if (n !== 1) return;
      assert.equal(f.labels.length, 0);
      if (scenario === "cancel") f.cancel();
      if (scenario === "switch") f.switchDocument();
      if (scenario === "edit") f.model.userEdit = "external";
    });
    if (scenario === "normal") {
      assert.equal((await f.run()).applied, true);
      assert.equal(f.frames.length,2);
      assert.deepEqual(notes.filter(e=>e.checkpoint==="preflight_step").map(e=>[e.stage,e.property_action]),
        ["range_binding","layout_binding","original_readback","host_generation","source_snapshot"]
          .flatMap(stage=>[[stage,"start"],[stage,"completed"]]));
    } else {
      await assert.rejects(f.run(), error => error.nativeEvidence.write_attempted === false &&
        !error.recoveryRequired && error.message === (scenario === "cancel" ?
          "WPS_NATIVE_FORMAT_CANCELLED" : "WPS_NATIVE_DOCUMENT_CHANGED"));
      assert.equal(f.frames.length,0);
      assert.equal(f.labels.length,0);
      assert.equal(f.events.includes("undo-ours"),false);
    }
    assert.ok(notes.some(e=>e.checkpoint==="preflight_progress" && e.planned_property_count>0));
    assert.ok(f.waits.every(t=>t===0));
  }
});

test("batch preflight bounds collection lookups, still visits every row and rejects count drift", async () => {
  for (const drift of [false, true]) {
    const texts = Array.from({length: 12}, (_, i) => "普通正文" + i);
    const f = documentFixture(texts);
    const collection = f.doc.Paragraphs;
    let checking = false, counts = 0, items = 0;
    f.doc.Paragraphs = {
      get Count() {
        if (checking && ++counts > 1 && drift) return texts.length + 1;
        return collection.Count;
      },
      Item(i) { if (checking) items++; return collection.Item(i); }
    };
    f.opts.onCheckpoint = e => {
      if (e.checkpoint === "preflight_step" && e.stage === "range_binding")
        checking = e.property_action === "start";
    };
    if (drift) {
      await assert.rejects(f.run(), e => e.message === "WPS_NATIVE_DOCUMENT_CHANGED" &&
        e.nativeEvidence.write_attempted === false);
      assert.deepEqual(f.events, []);
    } else assert.equal((await f.run()).applied, true);
    assert.equal(counts, 2);
    assert.equal(items, texts.length);
  }
});

test("preflight compares the style identity captured before a live style proxy was renamed", async () => {
  const f = documentFixture();
  f.opts.onCheckpoint = e => {
    if (e.checkpoint === "preflight_step" && e.stage === "original_readback" && e.property_action === "start")
      f.styles.get(-1).NameLocal = "renamed";
  };
  await assert.rejects(f.run(), e => e.message === "WPS_NATIVE_READBACK_MISMATCH" &&
    e.nativeEvidence.write_attempted === false);
  assert.deepEqual(f.events, []);
});

test("fragment digests overlap only in bounded groups, with every repeated occurrence checked", async () => {
  for (const bad of [false, true]) {
    const text = "abcdefghijklmnopq".repeat(3);
    const f = documentFixture([text]);
    const row = f.body[0], font = row.runs[0].font;
    row.runs = [...text].map((letter, i) => ({
      start_utf16:i, end_utf16:i+1, text_sha256:hash(letter), font
    }));
    if (bad) row.runs.at(-1).text_sha256 = hash("x");
    let reads = 0, pending = 0, peak = 0;
    f.opts.hashText = async value => {
      if (value.length === 1) {
        reads++;
        peak = Math.max(peak, ++pending);
        await new Promise(resolve => setImmediate(resolve));
        pending--;
      }
      return hash(value);
    };
    if (bad) {
      await assert.rejects(f.run(), e => e.message === "WPS_NATIVE_RUN_CHANGED" &&
        e.nativeEvidence.write_attempted === false);
      assert.deepEqual(f.events, []);
    } else assert.equal((await f.run()).applied, true);
    assert.equal(reads, 17);
    assert.equal(peak, 16);
    assert.equal(pending, 0);
  }
});

test("preflight checks each mixed parent and its two original ranges once", async () => {
  const f=asyncFixture(), range=f.doc.Range.bind(f.doc);
  let checking=true, reads=0;
  f.doc.Range=(a,b)=>{
    const r=range(a,b), font=r.Font;
    return {...r,Font:new Proxy(font,{get(target,key){
      if(checking && key==="Size") reads++;
      return target[key];
    }})};
  };
  f.opts.onCheckpoint=e=>{if(e.checkpoint==="write_started") checking=false;};
  await f.run();
  assert.equal(reads,6);
});

test("Ribbon host and writer share two snapshots, including verification after the undo group", async () => {
  for (const scenario of ["plain", "structure", "external", "style", "verify-edit", "preflight-edit", "old-host"]) {
    const f = asyncFixture(), listeners = new Map(), snapshots = [], receipts = [];
    const structural = ["structure", "verify-edit", "preflight-edit"].includes(scenario);
    if (structural) f.opts.plan.paragraphs[0].verify_contextual_spacing_off = true;
    const live = Object.getOwnPropertyDescriptor(f.doc, "WordOpenXML").get;
    Object.defineProperty(f.doc, "WordOpenXML", { get() {
      snapshots.push({ closed: f.events.includes("close-record"), xml: live() });
      return snapshots.at(-1).xml;
    } });
    let prepared = 0, checkedXml;
    const h = makeHostHarness({ routeOverride: ({path, body}) => {
      if (!path.startsWith("/v1/format/native/")) return null;
      const action = path.split("/").at(-1);
      let data = {};
      if (action.endsWith("-start")) data = { snapshot_id: "snapshot" };
      if (action === "snapshot-start") Object.assign(f.opts.plan, {
        document_identity: body.document_identity, document_revision: body.document_revision, host_generation: body.host_generation
      });
      if (action === "prepare") {
        prepared++;
        if (scenario === "preflight-edit" && prepared === 1) listeners.get("ContentChange")(f.doc);
        data = { operation_id: "operation-" + prepared, paragraph_count: 2, plan: f.opts.plan };
      }
      if (action === "verify-chunk") checkedXml = body.text;
      if (action === "verify-finish") {
        if (scenario === "verify-edit") listeners.get("ContentChange")(f.doc);
        data = { verified: true, revision: body.proposed_revision };
      }
      if (action === "finish") {
        receipts.push(body.outcome);
        data = {state:body.outcome};
      }
      return {payload:{ok:true,data}};
    }});
    h.application.ActiveDocument = f.doc;
    h.application.ApiEvent = {
      AddApiEventListener(name, listener) {
        if (scenario === "old-host" && name === "SelectionAfterStyleChange") return false;
        assert.ok(!listeners.has(name));
        listeners.set(name, listener);
      },
      RemoveApiEventListener(name) { listeners.delete(name); }
    };
    // Cross the work budget on the first actual write, without a paint.
    h.context.performance = { now: () => f.direct.size ? 60 : 0 };
    const turns = [];
    h.context.scheduler = { async yield() {
      await new Promise(resolve => setImmediate(resolve));
      turns.push(f.direct.size);
      if (turns.length !== 1) return;
      listeners.get("ContentChange")?.({FullName:"other.docx"});
      if (scenario === "external") listeners.get("ContentChange")(f.doc);
      if (scenario === "style") listeners.get("SelectionAfterStyleChange")({});
    }};
    vm.runInNewContext(source, h.context);
    h.runtime.start();
    await h.waitForBridgeReady();
    const command = h.runtime.runCommand("apply", {...requestContext("apply", "guard-" + scenario), source:"ribbon"});
    if (["external", "style", "verify-edit"].includes(scenario)) {
      await assert.rejects(command, /WPS_TRANSACTION_RECOVERY_REQUIRED/);
      assert.deepEqual(receipts, ["recovery_required"]);
      assert.equal(f.frames.length, 0);
      assert.deepEqual(turns, [2]);
      assert.ok(!f.events.includes("undo-ours"));
    } else {
      await command;
      assert.deepEqual(receipts, scenario === "preflight-edit" ? ["rolled_back", "applied"] : ["applied"]);
      assert.equal(f.frames.length, 0);
      assert.deepEqual(turns, [2]);
      assert.equal(f.labels.length, 1);
      assert.deepEqual(f.getSizes(1), [16,16]);
      if (scenario !== "old-host") {
        assert.equal(snapshots.length, prepared + 1);
        assert.equal(snapshots.at(-1).closed, structural);
        if (structural) assert.equal(checkedXml, snapshots.at(-1).xml);
        const result = h.logs.find(e => e.details?.checkpoint === "live_readback_passed");
        assert.ok(result.details.readback_duration_ms >= 0 && result.details.property_op_count > 0);
      } else {
        assert.ok(h.events().includes("format.native.edit_watch.failed"));
      }
    }
    const totals = h.logs.filter(e => e.event === "format.native.snapshot.summary");
    assert.equal(totals.length, prepared);
    assert.ok(totals.every(e => e.details.total_duration_ms >= 0));
    assert.ok(h.logs.filter(e => e.event === "format.native.apply.start")
      .every(e => e.details.stage === "prepare" && e.details.duration_ms >= 0));
    assert.equal(totals.at(-1).details.snapshot_mode, scenario === "old-host" ? "xml" : "events");
    assert.equal(totals.reduce((n,e) => n + e.details.snapshot_read_count, 0), snapshots.length);
    assert.equal(listeners.size, 0);
    assert.equal(f.model.callCount, 0);
  }
});

test("event-guarded Ribbon reads one style per binding pass and verifies all final ranges exactly once", async () => {
  for (const n of [1,28]) {
    const f = fixture(Array(n).fill("甲".repeat(48)));
    f.opts.plan.sections = [];
    for (const [i,row] of f.opts.plan.paragraphs.entries()) {
      f.doc.Paragraphs.Item(i+1).Style = f.styles.get(-2);
      row.format = {};
      row.runs = [0,1].map(start => ({start_utf16:start, end_utf16:start ? 48 : 1,
        text_sha256:hash("甲".repeat(start ? 47 : 1)), font:{Size:16}}));
      f.fonts.get(i*49).Size = 14;
    }
    const h = phaseHarness(f);
    let styles=0, reads=0, ranges=0, finalRanges=0, final=false;
    const live = Object.getOwnPropertyDescriptor(f.doc,"WordOpenXML").get;
    Object.defineProperty(f.doc,"WordOpenXML",{ get(){reads++; return live.call(this);} });
    f.opts.boundSnapshotXml = f.doc.WordOpenXML;
    f.opts.plan.document_revision = hash(f.opts.boundSnapshotXml);
    f.opts.snapshotAccess = {editGuard:{changed:false}, readSnapshot:doc=>doc.WordOpenXML};
    f.doc.Application.ScreenRefresh = () => {};
    const item=f.doc.Styles.Item, range=f.doc.Range.bind(f.doc);
    f.doc.Styles.Item=k=>{styles++;return item(k);};
    f.doc.Range=(a,b)=>{ranges++;if (final) finalRanges++;return range(a,b);};
    const close=f.doc.Application.UndoRecord.EndCustomRecord;
    f.doc.Application.UndoRecord.EndCustomRecord=()=>{close();final=true;};
    assert.equal((await h.run()).applied,true);
    assert.equal(reads,2);
    assert.equal(styles,1);
    assert.equal(finalRanges,n*2);
    assert.equal(ranges,n*7); // Mixed parent, two original Runs, two writes, two final reads.
    assert.ok([...f.fonts.values()].every(font=>font.Size===16));
    const summary=h.notes.find(e=>e.stage==="paragraph_refresh_summary");
    assert.equal(summary.refresh_count,n);
    assert.equal(summary.snapshot_duration_ms,0);
    assert.equal(summary.host_check_count,n);
  }
});

test("event guard preserves rollback verification and catches changes after EndCustomRecord", async () => {
  for (const scenario of ["cancel", "failure", "coerced", "length"]) {
    const f=asyncFixture(), original=f.doc.WordOpenXML;
    f.opts.boundSnapshotXml=original;
    f.opts.snapshotAccess={editGuard:{changed:false},readSnapshot:doc=>doc.WordOpenXML};
    if (scenario==="cancel") f.timerHook(()=>f.cancel());
    if (scenario==="failure") f.failAt(1);
    if (scenario==="length") f.timerHook(()=>{f.model.texts[0]+="x";});
    if (scenario==="coerced") {
      const record=f.doc.Application.UndoRecord, close=record.EndCustomRecord;
      record.EndCustomRecord=()=>{close();f.direct.set(0,11);};
    }
    if (scenario==="length") {
      await assert.rejects(f.run(),e=>e.recoveryRequired && e.nativeEvidence.ownership_lost);
      assert.ok(!f.events.includes("undo-ours"));
      assert.equal(f.frames.length,1);
    } else {
      await assert.rejects(f.run(),e=>e.rolledBack && e.nativeEvidence.rollback_snapshot_matches &&
        e.nativeEvidence.rollback_property_readback_matches && (scenario!=="coerced" || e.message==="WPS_NATIVE_READBACK_MISMATCH"));
      assert.equal(f.doc.WordOpenXML,original);
      assert.equal(f.events.filter(e=>e==="undo-ours").length,1);
    }
  }
});

test("attachment page marker keeps the Chinese role font and final configured digit font in both modes", async () => {
  for (const quiet of [false, true]) {
    const label = "附件 12", f = fixture([label]);
    const normal = f.styles.get(-1), name = "Docxtool Attachment Mark";
    Object.assign(normal.Font, { NameFarEast: "宋体", NameAscii: "宋体" });
    f.styles.set(name, { ...normal, NameLocal: name, BuiltIn: 0, BaseStyle: normal,
      Font: { Size: 12, Bold: 0, NameFarEast: "宋体", NameAscii: "宋体" } });
    const row = f.opts.plan.paragraphs[0];
    row.style_id = "DCT-AttachmentMark";
    row.style_name = name;
    row.format = {};
    row.runs = [
      [0, 3, "黑体"], [3, 5, "Times New Roman"],
    ].map(([start, end, family]) => ({
      start_utf16: start, end_utf16: end, text_sha256: hash(label.slice(start, end)),
      font: { NameFarEast: family, NameAscii: family, Size: 16 },
    }));
    for (const font of f.fonts.values()) font.NameAscii = "宋体";
    f.opts.plan.sections = [];
    f.opts.plan.document_revision = hash(f.doc.WordOpenXML);
    const h = phaseHarness(f, quiet);
    assert.equal((await h.run()).applied, true);
    assert.deepEqual([...f.fonts.values()].map(x => x.NameAscii),
      ["黑体", "黑体", "黑体", "Times New Roman", "Times New Roman"]);
    assert.deepEqual([...f.fonts.values()].map(x => x.Size), [16, 16, 16, 16, 16]);
    assert.equal(f.model.texts[0], label);
    assert.equal(f.model.callCount, 0);
  }
});


test("a proven terminal section marker stays outside every write and requires page readback", async () => {
  for (const scenario of ["supported", "unexpected-break", "different-text", "missing-verification"]) {
    const f = fixture(["2026年1月1日"]), p = f.doc.Paragraphs.Item(1), original = p.Range;
    const marker = scenario === "unexpected-break" ? "\r" : "\f";
    const before = scenario === "different-text" ? "0" + original.Text.slice(1, -1) : original.Text.slice(0, -1);
    Object.defineProperty(p, "Range", { get: () => ({ ...original, Text: before + marker }) });
    f.opts.plan.sections = [];
    f.opts.plan.preserve_section_layout = true;
    f.opts.plan.paragraphs[0].terminal_section_break = true;
    let readbacks = 0;
    const verifyStructure = scenario === "missing-verification" ? undefined : () => { readbacks++; return true; };
    f.doc.Undo = () => { throw new Error("unexpected undo"); };
    f.doc.Application = { UndoRecord: { IsRecordingCustomRecord: false,
      StartCustomRecord() { this.IsRecordingCustomRecord = true; },
      EndCustomRecord() { this.IsRecordingCustomRecord = false; },
    } };
    if (scenario !== "supported") {
      await assert.rejects(apply({ ...f.opts, verifyStructure, saveToDisk: false }),
        /WPS_NATIVE_(PARAGRAPH_CHANGED|PLAN_SECTION_STRUCTURE_UNSUPPORTED)/);
      assert.deepEqual(f.events, []);
      continue;
    }
    const range = f.doc.Range.bind(f.doc);
    f.doc.Range = (start, end) => {
      assert.ok(end <= before.length, "section marker must not be formatted");
      return range(start, end);
    };
    const result = await apply({ ...f.opts, verifyStructure, saveToDisk: false });
    assert.equal(result.applied, true);
    assert.equal(readbacks, 1);
    assert.equal(p.Range.Text, before + "\f");
    assert.equal(f.model.callCount, 0);
  }
});


for (const key of ["preserve_section_layout", "preserve_body_objects"]) test(key + " requires readback even without a terminal marker", async () => {
  const cases = ["verified", "no-readback"];
  if (key === "preserve_section_layout") cases.push("section-write");
  for (const scenario of cases) {
    const f = fixture(["Existing protected content"]);
    if (scenario !== "section-write") f.opts.plan.sections = [];
    f.opts.plan[key] = true;
    let readbacks = 0;
    const verifyStructure = scenario === "no-readback" ? undefined : () => { readbacks++; return true; };
    f.doc.Undo = () => { throw new Error("unexpected undo"); };
    f.doc.Application = { UndoRecord: { IsRecordingCustomRecord: false,
      StartCustomRecord() { this.IsRecordingCustomRecord = true; },
      EndCustomRecord() { this.IsRecordingCustomRecord = false; },
    } };
    if (scenario !== "verified") {
      await assert.rejects(apply({ ...f.opts, verifyStructure, saveToDisk: false }),
        /WPS_NATIVE_(PLAN_INVALID|PLAN_SECTION_STRUCTURE_UNSUPPORTED)/);
      assert.deepEqual(f.events, []);
      continue;
    }
    const result = await apply({ ...f.opts, verifyStructure, saveToDisk: false });
    assert.equal(result.applied, true);
    assert.equal(readbacks, 1);
    assert.equal(f.model.callCount, 0);
  }
});


test("preserve-layout avoids materializing virtual HeaderFooter.Range and repairs inherited alignment before readback", async () => {
  const f = fixture(["标题一"]);
  f.opts.plan.sections = [];
  f.opts.plan.preserve_section_layout = true;
  f.opts.plan.styles = [
    { style_id: "Heading1", name: "heading 1", source_exists: true, based_on: null,
      format: { Alignment: 0 }, font: {}, gallery: {} },
    { style_id: "Normal", name: "Normal", source_exists: true, based_on: null,
      format: { Alignment: 3 }, font: {}, gallery: {} },
  ];
  const heading = f.styles.get(-2), normal = f.styles.get(-1);
  let explicit;
  Object.defineProperty(heading.ParagraphFormat, "Alignment", {
    get() { return explicit ?? normal.ParagraphFormat.Alignment; },
    set(value) { explicit = value; },
  });
  Object.defineProperty(f.doc.Sections.Item(1).Headers.Item(1), "Range", {
    get() { throw Error("materializing a virtual header mutates the document"); },
  });
  f.doc.Application = { UndoRecord: { IsRecordingCustomRecord: false,
    StartCustomRecord() { this.IsRecordingCustomRecord = true; },
    EndCustomRecord() { this.IsRecordingCustomRecord = false; },
  } };
  f.doc.Undo = () => { throw Error("unexpected undo"); };
  let verified = 0;
  await apply({ ...f.opts, verifyStructure() { verified++; return true; }, saveToDisk: false });
  assert.equal(heading.ParagraphFormat.Alignment, 0);
  assert.equal(normal.ParagraphFormat.Alignment, 3);
  assert.equal(verified, 1);
  assert.equal(f.model.callCount, 0);
});

test("late shared alignment reset settles only planned paragraph alignment within Undo", async () => {
  const f = fixture(["Writable body paragraph", "Untargeted text"]);
  const row = f.opts.plan.paragraphs[0], normal = f.styles.get(-1);
  const format = f.doc.Paragraphs.Item(1).Range.ParagraphFormat;
  let localAlignment, writesInsideUndo = 0;
  Object.defineProperty(format, "Alignment", {
    enumerable: true,
    get() { return localAlignment ?? normal.ParagraphFormat.Alignment; },
    set(value) {
      assert.equal(f.doc.Application.UndoRecord.IsRecordingCustomRecord, true);
      localAlignment = value; writesInsideUndo++;
    },
  });
  row.format = { Alignment: 3 };
  row.runs[0].font = {};
  Object.assign(f.opts.plan, { paragraphs: [row], sections: [], preserve_section_layout: true,
    styles: [{ style_id: "Normal", name: "Normal", source_exists: true, based_on: null,
      format: { Alignment: 0 }, font: {}, gallery: {} }],
    document_revision: hash(f.doc.WordOpenXML),
  });
  f.afterSet((tag,key) => {
    if (tag === "p0" && key === "Style") normal.ParagraphFormat.Alignment = 3;
  });
  const untreated = f.doc.Paragraphs.Item(2).Range.ParagraphFormat;
  const untouched = { ...untreated };
  const baselineText = f.doc.Content.Text;
  f.opts.verifyStructure = () => true;
  const result = await phaseHarness(f,true).run();
  assert.equal(result.applied,true);
  assert.equal(normal.ParagraphFormat.Alignment,0);
  assert.equal(format.Alignment,3);
  assert.equal(writesInsideUndo,1);
  assert.deepEqual(untreated,untouched);
  assert.equal(f.doc.Content.Text,baselineText);
  assert.equal(f.model.callCount,0);
});

test("source layout guard relies on XML when generic WordWrap is unavailable", async () => {
  for (const scenario of ["keep", "native-getter", "failed-readback", "invalid-plan"]) {
    const f = fixture(["甲乙"]);
    const row = f.opts.plan.paragraphs[0];
    f.opts.plan.sections = [];
    row.style_id = "Normal";
    row.style_name = "Normal";
    row.runs[0].font = {};
    row.format = { Alignment: 1 };
    const format = f.doc.Paragraphs.Item(1).Range.ParagraphFormat;
    if (scenario === "native-getter") {
      format.WordWrap = false;
      f.opts.plan.document_revision = hash(f.doc.WordOpenXML);
      f.events.length = 0;
    }
    f.doc.Application = { UndoRecord: { IsRecordingCustomRecord: false,
      StartCustomRecord() { this.IsRecordingCustomRecord = true; },
      EndCustomRecord() { this.IsRecordingCustomRecord = false; },
    } };
    f.doc.Undo = count => { assert.equal(count, 1); format.Alignment = 0; return true; };
    if (scenario !== "invalid-plan") row.verify_source_layout = true;
    // This stub exposes no WordWrap getter. Do not fabricate a value.
    row.format.WordWrap = true;
    let reads = 0;
    const success = scenario === "keep" || scenario === "native-getter";
    const verifyStructure = () => { reads++; return success; };
    if (success) {
      const result = await apply({ ...f.opts, verifyStructure, saveToDisk:false });
      assert.equal(result.applied, true);
      assert.equal(reads, 1);
    } else {
      await assert.rejects(apply({ ...f.opts, verifyStructure, saveToDisk:false }),
        e => e.message === (scenario === "invalid-plan" ? "WPS_NATIVE_PLAN_INVALID" : "WPS_NATIVE_PRESERVATION_MISMATCH"));
    }
    assert.equal(f.events.includes("p0.WordWrap"), scenario === "native-getter");
    if (scenario === "native-getter") assert.equal(format.WordWrap, true);
    assert.equal(f.model.saved, false);
  }
});

// Isolated document/DOM test doubles exercise the common native writer only.
{

  const W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main";
  const W14 = "http://schemas.microsoft.com/office/word/2010/wordml";
  const P = "http://schemas.microsoft.com/office/2006/xmlPackage";
  const hash = (s) => createHash("sha256").update(s).digest("hex");

  const attr = (namespaceURI, localName, value) => ({ namespaceURI, localName, value });
  class E {
    nodeType = 1;
    constructor(namespaceURI, localName, childNodes = [], attributes = []) {
      Object.assign(this, { namespaceURI, localName, childNodes, attributes });
    }
    removeChild(node) {
      const index = this.childNodes.indexOf(node);
      if (index < 0) throw new Error("wrong node");
      this.childNodes.splice(index, 1);
    }
    getAttributeNS(ns, name) {
      return this.attributes.find(a => a.namespaceURI === ns && a.localName === name)?.value ?? null;
    }
  }
  class SnapshotReader {
    parseFromString(s) {
      const tableStart = s.indexOf("<pkg:part");
      const m = JSON.parse(tableStart === -1 ? s : s.slice(0, tableStart));
      const tableShape = tableStart === -1 ? [] : [new E(W, "tbl", [{ nodeType: 3, nodeValue: s.slice(tableStart) }])];
      return { documentElement: new E(P, "package", [
        new E(P, "part", [new E(P, "xmlData", [new E(W, "document", [new E(W, "body", [...m.pars.map(
          ({ id, text, style, format, font, numbering, cleared }) => new E(W, "p", [
            new E(W, "pPr", [new E(W, "jc", [{ nodeType: 3, nodeValue: JSON.stringify([style, format]) }]),
              ...(numbering ? [new E(W, "numPr", [{nodeType:3,nodeValue:JSON.stringify(numbering)}])] : []),
              ...(cleared ? [new E(W, "numPr", [
                ...(cleared.level === null ? [] : [new E(W, "ilvl", [], [attr(W,"val",cleared.level)])]),
                new E(W, "numId", [], [attr(W,"val",cleared.id)]),
                ...(cleared.extra ? [new E(W, "numberingChange")] : []),
              ])] : [])]),
            new E(W, "r", [new E(W, "rPr", [{nodeType:3,nodeValue:JSON.stringify(font)}]),
              ...text.split(/(\t)/).map(s => s === "\t" ? new E(W, "tab") : new E(W, "t", [{nodeType:3,nodeValue:s}]))]),
          ], [attr(W14, "paraId", id)]),
        ), ...tableShape])])])], [attr(P, "name", "/word/document.xml")]),
      ]) };
    }
  }
  const window = {};
  vm.runInNewContext(source, { window, DOMParser: SnapshotReader });
  const { apply } = window.DocxToolNativeFormatter;
  const coll = (arr = []) => ({ get Count() { return arr.length; }, Item(i) { return arr[i - 1]; } });

  test("long physical capture proves every native ID, range, text and simple XML; uncertainties use native fallback", () => {
    const build = (mutate, partial = false) => {
      const texts = Array.from({length: 100}, (_, i) => `Record ${i} \u{1f600}`);
      const nativeRows = []; let offset = 0;
      const paragraphs = texts.map((text, i) => {
        const start = offset; offset += text.length + 1;
        nativeRows.push({ ParaID: i + 1, Range: { Start: start, End: offset } });
        return new E(W, "p", [new E(W, "r", [new E(W, "t", [{nodeType: 3, nodeValue: text}])])],
          [attr(W14, "paraId", (i + 1).toString(16).padStart(8, "0"))]);
      });
      const style = new E(W, "style", [], [attr(W,"type","paragraph"), attr(W,"styleId","normal"), attr(W,"default","1")]);
      const styles = new E(W, "styles", [style]);
      const body = new E(W, "body", [...paragraphs, new E(W, "sectPr")]);
      const part = (name, root) => new E(P,"part",[new E(P,"xmlData",[root])],[attr(P,"name",name)]);
      const root = new E(P,"package",[part("/word/document.xml",new E(W,"document",[body])),part("/word/styles.xml",styles)]);
      const doc = { Paragraphs: coll(nativeRows), Tables: {Count:0}, Lists:{Count:0}, InlineShapes:{Count:0},
        Content:{Start:0,End:offset,Text:texts.map(text => text+"\r").join("")} };
      mutate?.({doc,body,style,paragraphs,nativeRows});
      const window = {};
      class Parser { parseFromString() { return {documentElement:root}; } }
      vm.runInNewContext(source, {window,DOMParser:Parser});
      let xmlReads=0;
      const capture=partial?window.DocxToolNativeFormatter.capturePartialPhysicalRows:window.DocxToolNativeFormatter.capturePhysicalRows;
      const rows=capture(doc,()=>{xmlReads++;return "<snapshot/>"});
      return {rows,texts,xmlReads};
    };
    const {rows,texts,xmlReads} = build();
    assert.equal(xmlReads,1);
    assert.equal(build(({doc})=>doc.Lists.Count=1).xmlReads,0);
    assert.equal(build(({doc})=>doc.Paragraphs={Count:12}).xmlReads,0);
    assert.equal(rows.length,100);
    assert.deepEqual(Array.from(rows,x=>x.raw_text),texts);
    assert.deepEqual(Array.from(rows,x=>x.native_para_id),Array.from({length:100},(_,i)=>i+1));
    for (const mutate of [
      ({doc})=>doc.Lists.Count=1,
      ({doc})=>doc.Tables.Count=1,
      ({doc})=>doc.Content.Text=doc.Content.Text.replace("Record","Alter!"),
      ({nativeRows})=>nativeRows[99].ParaID=7,
      ({nativeRows})=>nativeRows[99].Range.Start+=1,
      ({body})=>body.childNodes.unshift(new E(W,"tbl")),
      ({style})=>style.childNodes.push(new E(W,"pPr",[new E(W,"numPr")])),
      ({paragraphs})=>paragraphs[0].childNodes.unshift(new E(W,"pPr",[new E(W,"pStyle")])),
      ({paragraphs})=>paragraphs[0].childNodes.push(new E(W,"fldSimple")),
      ({paragraphs})=>paragraphs[0].childNodes.push(new E(W,"bookmarkStart",[],[attr(W,"id","1")])),
      ({paragraphs})=>paragraphs[0].childNodes.unshift(new E(W,"pPr",[new E(W,"sectPr")]))
    ]) assert.equal(build(mutate).rows,null);
    const partial=build(({doc,body,paragraphs,nativeRows})=>{
      const table=new E(W,"tbl",[new E(W,"tr",[new E(W,"tc",[paragraphs[10]])])]);
      body.childNodes[10]=table;
      doc.Tables=coll([{Range:nativeRows[10].Range}]);
      paragraphs[20].childNodes.push(new E(W,"r",[new E(W,"drawing")]));
      doc.InlineShapes=coll([{Range:nativeRows[20].Range}]);
      paragraphs[30].childNodes.unshift(new E(W,"pPr",[new E(W,"numPr")]));
      doc.Lists=coll([{ListParagraphs:coll([nativeRows[30]])}]);
    },true);
    assert.equal(partial.xmlReads,1);
    assert.equal(partial.rows.filter(Boolean).length,97);
    for(const i of [10,20,30])assert.equal(partial.rows[i],null);
    for(let i=0;i<100;i++)if(partial.rows[i])assert.deepEqual({...partial.rows[i]},{...rows[i]});
    const changed=build(({doc})=>doc.Content.Text=doc.Content.Text.replace("Record","Alter!"),true);
    assert.equal(changed.rows[0],null);assert.equal(changed.rows.filter(Boolean).length,99);
    assert.equal(build(({nativeRows})=>nativeRows[99].ParaID=7,true).rows,null);
    assert.equal(build(({doc})=>doc.Lists={Count:1},true).rows,null);
    assert.equal(build(({doc})=>doc.Tables=coll([{Range:{Start:0,End:0}}]),true).rows,null);
  });

  test("original XML proof only admits exact measured WPS build and literal fields", () => {
    const text="Plain source";
    const rp=new E(W,"rPr",[new E(W,"sz",[],[attr(W,"val","28")]),new E(W,"b",[],[attr(W,"val","0")]),
      new E(W,"rFonts",[],[attr(W,"ascii","Example"),attr(W,"hAnsi","Example"),attr(W,"eastAsia","Example")])]);
    const para=new E(W,"p",[new E(W,"r",[rp,new E(W,"t",[{nodeType:3,nodeValue:text}])])]);
    const normal=new E(W,"style",[new E(W,"rPr",[new E(W,"bCs"),new E(W,"szCs",[],[attr(W,"val","22")]),new E(W,"spacing",[],[attr(W,"val","20")])])],[attr(W,"type","paragraph"),attr(W,"styleId","Normal"),attr(W,"default","1")]);
    const styles=new E(W,"styles",[normal]);
    const body=new E(W,"body",[para,new E(W,"sectPr")]);
    const part=(name,root)=>new E(P,"part",[new E(P,"xmlData",[root])],[attr(P,"name",name)]);
    const root=new E(P,"package",[part("/word/document.xml",new E(W,"document",[body])),part("/word/styles.xml",styles)]);
    const testWindow={};class Parser{parseFromString(){return {documentElement:root}}}
    const injected=source.replace("supportsParagraphYield: true, capturePhysicalRows,","supportsParagraphYield: true, originalFontProof, boundInheritedFontProof, READBACK_UNKNOWN, capturePhysicalRows,");
    vm.runInNewContext(injected,{window:testWindow,DOMParser:Parser});
    const {originalFontProof,boundInheritedFontProof,READBACK_UNKNOWN}=testWindow.DocxToolNativeFormatter;
    const doc={Application:{Build:"12.1.0.30321",Options:{ApplyFarEastFontsToAscii:true,ConvertHighAnsiToFarEast:true}}};
    const plan={scope_mode:"whole",paragraphs:Array(100).fill({})};
    const witness={row:{index:0,start:0,text},start:0,end:text.length};
    const proof=originalFontProof(doc,plan,"<snapshot/>",true);
    assert.equal(proof(witness,"Size"),14);
    assert.equal(proof(witness,"Bold"),false);
    assert.equal(proof(witness,"NameFarEast"),"Example");
    assert.equal(proof(witness,"BoldBi"),true);
    assert.equal(proof(witness,"SizeBi"),11);
    assert.equal(proof(witness,"Spacing"),1);
    assert.equal(proof(witness,"Superscript"),false);
    assert.equal(proof(witness,"NameBi"),READBACK_UNKNOWN);
    assert.equal(proof({...witness,row:{...witness.row,text:"Wrong"}},"Size"),READBACK_UNKNOWN);
    assert.equal(originalFontProof({...doc,Application:{...doc.Application,Build:"12.1.0.1"}},plan,"<snapshot/>",true),null);
    assert.equal(originalFontProof(doc,{...plan,paragraphs:[{}]},"<snapshot/>",true),null);
    assert.equal(originalFontProof(doc,{...plan,numbering:{groups:[]}},"<snapshot/>",true),null);
    assert.equal(originalFontProof(doc,plan,"<snapshot/>",false),null);
    const finalProof=boundInheritedFontProof({body,styles},true,true);
    assert.equal(finalProof(witness,"Bold"),false);
    assert.equal(finalProof(witness,"Size"),14);
    assert.equal(finalProof(witness,"SizeBi"),11);
    assert.equal(finalProof(witness,"NameFarEast"),"Example");
    assert.equal(finalProof(witness,"NameBi"),READBACK_UNKNOWN);
    assert.equal(finalProof({...witness,row:{...witness.row,text:"Wrong"}},"Size"),READBACK_UNKNOWN);
    for(const alignment of ["superscript","subscript","baseline"]){
      rp.childNodes.push(new E(W,"vertAlign",[],[attr(W,"val",alignment)]));
      const current=boundInheritedFontProof({body,styles},true,true);
      assert.equal(current(witness,"SizeBi"),alignment==="baseline"?11:READBACK_UNKNOWN);
      assert.equal(current(witness,"Size"),alignment==="baseline"?14:READBACK_UNKNOWN);
      assert.equal(originalFontProof(doc,plan,"<snapshot/>",true)(witness,"SizeBi"),alignment==="baseline"?11:READBACK_UNKNOWN);
      rp.childNodes.pop();
    }
    for(const [key,slot,theme] of [["NameAscii","ascii","asciiTheme"],["NameFarEast","eastAsia","eastAsiaTheme"],["NameOther","hAnsi","hAnsiTheme"],["NameBi","cs","cstheme"],["NameBi","cs","csTheme"]]){
      const fonts=rp.childNodes.pop();
      rp.childNodes.push(new E(W,"rFonts",[],[attr(W,slot,"Example"),attr(W,theme,"")]));
      assert.equal(boundInheritedFontProof({body,styles},true,true)(witness,key),READBACK_UNKNOWN,key+theme);
      rp.childNodes.pop();rp.childNodes.push(fonts);
    }
    const child=new E(W,"style",[new E(W,"basedOn",[],[attr(W,"val","Normal")]),new E(W,"rPr",[new E(W,"bCs")])],[attr(W,"type","paragraph"),attr(W,"styleId","Child")]);
    styles.childNodes.push(child);para.childNodes.unshift(new E(W,"pPr",[new E(W,"pStyle",[],[attr(W,"val","Child")])]));
    assert.equal(originalFontProof(doc,plan,"<snapshot/>",true)(witness,"BoldBi"),READBACK_UNKNOWN);
    rp.childNodes.push(new E(W,"bCs",[],[attr(W,"val","0")]));
    assert.equal(originalFontProof(doc,plan,"<snapshot/>",true)(witness,"BoldBi"),false);
    rp.childNodes.pop();
    child.childNodes.push(new E(W,"basedOn",[],[attr(W,"val","Child")]));
    assert.equal(originalFontProof(doc,plan,"<snapshot/>",true)(witness,"BoldBi"),READBACK_UNKNOWN);
  });

  test("fresh XML proof admits only exactly bound ordinary glyphs around an explicit soft break",()=>{
    const txt=x=>new E(W,"t",[{nodeType:3,nodeValue:x}]);
    const sz=new E(W,"sz",[],[attr(W,"val","28")]);
    const bold=new E(W,"b",[],[attr(W,"val","1")]);
    const rp=new E(W,"rPr",[sz,bold]);
    const breakNode=new E(W,"br",[],[attr(W,"type","textWrapping")]);
    const run=new E(W,"r",[rp,txt("AB"),breakNode,txt("CD")]);
    const para=new E(W,"p",[new E(W,"pPr",[new E(W,"jc",[],[attr(W,"val","left")])]),run]);
    const normal=new E(W,"style",[new E(W,"rPr",[new E(W,"szCs",[],[attr(W,"val","22")])])],[attr(W,"type","paragraph"),attr(W,"styleId","Normal"),attr(W,"default","1")]);
    const styles=new E(W,"styles",[normal]), body=new E(W,"body",[para,new E(W,"sectPr")]);
    const win={};const injected=source.replace("supportsParagraphYield: true, capturePhysicalRows,","supportsParagraphYield: true, boundNativeFontReadback, boundInheritedFontProof, boundDirectParagraphReadback, underlineBoundaryProof, READBACK_UNKNOWN, capturePhysicalRows,");
    vm.runInNewContext(injected,{window:win});
    const f=win.DocxToolNativeFormatter,u=f.READBACK_UNKNOWN,witness={index:0,start:100,text:"AB\vCD"};
    const range=(a,b,row=witness)=>({row,start:100+a,end:100+b});
    const direct=f.boundNativeFontReadback({body,styles},true,true),inherited=f.boundInheritedFontProof({body,styles},true,true);
    for(const [a,b] of [[0,2],[3,5]]){assert.equal(direct(range(a,b),"Size"),14);assert.equal(inherited(range(a,b),"SizeBi"),11);}
    for(const [a,b] of [[2,3],[0,5],[1,4]]){assert.equal(direct(range(a,b),"Size"),u);assert.equal(inherited(range(a,b),"SizeBi"),u);assert.equal(direct.allowsNativeBi(witness,100+a,100+b),false);}
    assert.equal(f.boundDirectParagraphReadback({body,styles})(witness,"Alignment"),u);
    assert.deepEqual(Array.from(f.underlineBoundaryProof({body})(range(0,5))),[102,103]);
    assert.equal(direct(range(0,2,{...witness,text:"AB\vXY"}),"Size"),u);
    for(const invalid of [new E(W,"br",[],[attr(W,"type","page")]),new E(W,"br",[],[attr(W,"type","column")]),new E(W,"br",[],[attr(W,"type","textWrapping"),attr(W,"clear","all")]),new E(W,"fldChar")]){
      run.childNodes[2]=invalid;
      assert.equal(f.boundNativeFontReadback({body,styles},true,true)(range(0,2),"Size"),u);
      assert.equal(f.boundInheritedFontProof({body,styles},true,true)(range(3,5),"SizeBi"),u);
    }
  });

  function fixture(mode = "whole", graphics = false) {
    const original = ["Lead 📚", "", "Short title 2", "", "Follow e\u0301", "", "End"];
    const list = original.map((text, i) => ({
      id: (i + 1).toString(16).padStart(8, "0"), text, style: "Normal", format: {Alignment: 0}, font: {Bold: 0},
    }));
    const pc = (i) => list.slice(0, i).reduce((n, a) => n + a.text.length + 1, 0);
    const content = () => list.map(a => a.text + "\r").join("");
    const events = [];
    let undo, opened = false;
    const normal = { NameLocal: "Normal", BuiltIn: -1, Font:{Bold:0} };
    const heading = { NameLocal: "Heading 2", BuiltIn: -1, Font:{Bold:0} };
    const style = { Add(){ throw new Error("Not reached"); }, Item(k) { return [-3, "Heading 2"].includes(k) ? heading : normal; } };
    const ranges = {
      Tables: coll(), Fields: coll(), Bookmarks: coll(), InlineShapes: coll(), Comments: coll(),
      ContentControls: coll(), Revisions: coll(), ListFormat: {ListType: 0},
    };
    const doc = {
      FullName: "D:\\scratch\\title-tests.docx", ReadOnly: false, ProtectionType: -1, TrackRevisions: 0, Saved: false,
      get WordOpenXML() { return JSON.stringify({ pars: list, other: this.userEdit || "" }) + (this.tableXml?.(list) || ""); },
      get Content() { return { Start: 0, End: content().length, Text: content(), StoryType: 1 }; },
      Styles: style,
      Sections: coll([{ Headers: coll(), Footers: coll() }]),
      ...Object.fromEntries(["Tables", "Comments","Footnotes","Endnotes","Fields","Bookmarks","Hyperlinks","InlineShapes","Shapes"].map(k=>[k,coll()])),
      Paragraphs: {
        get Count() { return list.length; },
        Item(i) {
          const a = list[i-1];
          return { get Range() {
            return { ...doc.Range(pc(i-1), pc(i)), ParagraphFormat: a.format };
          }, get Style() { return a.style==="Normal" ? normal : heading; },
          set Style(next) { a.style=next.NameLocal; events.push(["style", a.id, next.NameLocal]); } };
        },
      },
      Range(Start, End) {
        const p = list.findIndex((a,i) => pc(i) <= Start && Start < pc(i+1));
        const a = list[p];
        return { Start, End, Text: content().slice(Start,End), StoryType:1, Font:a?.font, ...ranges,
          Delete() {
            assert.ok(opened);
            events.push(["delete",a.id]);
            list.splice(p,1);
            if (doc.badDelete) list[p].format.Alignment = 2;
            return 0;
          },
        };
      },
      Application: {ScreenUpdating: true, ScreenRefresh() {}, UndoRecord: {
        get IsRecordingCustomRecord() { return opened; },
        get CustomRecordLevel() { return opened ? 1 : 0; },
        CustomRecordName: "",
        StartCustomRecord(name) {
          undo = {list: list.slice(), copy: structuredClone(list)};
          opened=true; this.CustomRecordName=name; events.push(["undo_start"]);
        },
        EndCustomRecord() { opened=false; events.push(["undo_end"]); },
      }},
      Undo(count) {
        assert.equal(count,1); assert.ok(!opened);
        list.splice(0,list.length,...undo.list);
        for (let i=0;i<list.length;i++) {
          list[i].style=undo.copy[i].style;
          list[i].text=undo.copy[i].text;
          list[i].numbering=undo.copy[i].numbering;
          list[i].cleared=undo.copy[i].cleared;
          Object.assign(list[i].format,undo.copy[i].format);
          Object.assign(list[i].font,undo.copy[i].font);
        }
        events.push(["undo"]); return true;
      },
      Save() { assert.fail("native live-only layout may not call Save"); },
    };
    if (graphics) {
      doc.Shapes=coll([{Type:3,get Anchor() { const i=list.findIndex(x=>x.id==="00000005");return doc.Range(pc(i),pc(i)+1); }}]);
    }
    const row=(i)=>({ source_index:i,output_index:i,host_paragraph_index:i,range_start:pc(i),range_end:pc(i+1),
      text_length_utf16:list[i].text.length,text_sha256:hash(list[i].text),style_id:"Heading2",style_name:"Heading 2",
      format:{Alignment:1},runs:[{start_utf16:0,end_utf16:list[i].text.length,text_sha256:hash(list[i].text),font:{Bold:true}}],
    });
    const edit=(i,side)=>({source_index:i,host_index:i,start:pc(i),end:pc(i+1),para_id:list[i].id,title_index:2,side});
    const plan={kind:"wps_native_format_plan",schema_version:1,document_identity:hash(doc.FullName),
      document_revision:hash(doc.WordOpenXML), host_generation:1, scope_mode:mode, styles:[], sections:[], paragraphs:[row(2)],
      title_blank_deletions:mode==="whole"?[edit(3,"after"),edit(1,"before")]:[edit(1,"before")]};
    const opts={document:doc, plan, hashText:hash, assertCurrent:()=>true, saveToDisk:false,
      verifyStructure:({wordOpenXml})=>wordOpenXml===doc.WordOpenXML};
    return {list,doc,plan,opts,events,original,pc,row,run:()=>apply(opts)};
  }

  function numberedFixture(animated, withBlanks = true) {
    const f = fixture("selected"), {doc,list,plan,opts,pc,row,events} = f;
    list[0].numbering = { label:"(A)", level:1, trailing:2, group:"outside" };
    list[4].numbering = { label:"7.", level:1, trailing:0, group:"selected" };
    list[5].text = "i) typed e\u0301 🧑‍💻";
    list[5].numbering = { label:"7.i)", level:2, trailing:1, group:"selected" };
    if (!withBlanks) delete plan.title_blank_deletions;
    plan.paragraphs.push(row(4),row(5));
    const old = doc.Range;
    doc.Range = (start,end) => {
      const r = old(start,end), index = list.findIndex((_,i) => pc(i)<=start && start<pc(i+1));
      const a=list[index], num=a?.numbering;
      if (!num) return r;
      const members = list.filter(b => b.numbering?.group===num.group);
      const within = list.filter((_,i) => start<=pc(i) && pc(i+1)<=end);
      r.Paragraphs = coll(within);
      r.ListFormat = {
        ListType:4, ListString:num.label, ListLevelNumber:num.level,
        ListTemplate:{ ListLevels:coll([{TrailingCharacter:num.trailing},{TrailingCharacter:num.trailing}]) },
        List:{ ListParagraphs:coll(members.map(b=>({Range:{Start:pc(list.indexOf(b))}}))) },
        ConvertNumbersToText(type) {
          assert.equal(type,1); assert.equal(doc.Application.UndoRecord.CustomRecordLevel,1);
          events.push(["convert",a.id]);
          for (const b of within) {
            b.text = (doc.badLabel ? "?" : b.numbering.label) + b.text;
            if (doc.zeroNumbering) {
              b.cleared = {
                id: doc.zeroNumbering === "active" ? "21" : "0",
                level: doc.zeroNumbering === "without_level" ? null :
                  String(doc.zeroNumbering === "wrong_level" ? 8 : b.numbering.level - 1),
                extra: doc.zeroNumbering === "extra",
              };
            }
            delete b.numbering;
          }
          if (doc.corruptOutside) list[0].numbering.label = "X";
          if (doc.corruptRich) a.font.Bold = -1;
        },
      };
      if (doc.protected && index===5) r.Bookmarks=coll([{}]);
      return r;
    };
    const real = doc.Range;
    doc.Range = (start,end) => {
      const r = real(start,end);
      if (start===end) r.InsertBefore = text => {
        assert.equal(doc.Application.UndoRecord.CustomRecordLevel,1);
        const i=list.findIndex((_,j)=>pc(j)<=start && start<pc(j+1)), at=start-pc(i);
        events.push(["separator",text]);
        list[i].text=list[i].text.slice(0,at)+text+list[i].text.slice(at);
      };
      return r;
    };
    const entries=[4,5].map(i=>{
      const {label,level,trailing}=list[i].numbering, separator=["\t"," ",""][trailing];
      const prefix=label+separator;
      return {source_index:i,host_index:i,start:pc(i),end:pc(i+1),list_type:4,level,label,separator,
        prefix_runs:[{length:prefix.length,text_sha256:hash(prefix),font:{Bold:true}}],
        projected_sha256:hash(prefix+list[i].text)};
    });
    plan.numbering={groups:[entries],held:[0]};
    plan.document_revision=hash(doc.WordOpenXML);
    if (animated) {
      window.setTimeout=setTimeout;
      Object.assign(opts,{refreshParagraphs:true,boundSnapshotXml:doc.WordOpenXML,
        animation:{isCancelled:()=>!!doc.stop},snapshotAccess:{editGuard:{changed:false,writing:false},readSnapshot:()=>doc.WordOpenXML}});
    }
    return f;
  }

  test("numbering rebind accepts redundant inherited row margin serialization only; real border drift undoes", async () => {
    for (const corruptBorder of [false, true]) {
      const f=numberedFixture(false, false);
      const margins="<w:tblCellMar>"+["top","left","bottom","right"].map((edge,i) =>
        '<w:'+edge+' w:w="'+[0,108,0,108][i]+'" w:type="dxa"/>').join("")+"</w:tblCellMar>";
      f.doc.tableXml = list => {
        const before = !!list[4].numbering;
        return '<pkg:part pkg:name="/word/document.xml"><pkg:xmlData><w:document xmlns:w="'+W+
          '"><w:body><w:tbl><w:tblPr>'+margins+'</w:tblPr><w:tr><w:tblPrEx><w:tblBorders>'+
          '<w:top w:val="'+(!before && corruptBorder ? "double" : "single")+'"/></w:tblBorders>'+
          (before ? margins : "")+'</w:tblPrEx><w:tc/></w:tr></w:tbl></w:body></w:document></pkg:xmlData></pkg:part>';
      };
      const original = f.doc.WordOpenXML;
      f.plan.document_revision = hash(original);
      if (corruptBorder) {
        await assert.rejects(f.run(), /WPS_NATIVE_PRESERVATION_MISMATCH/);
        assert.equal(f.doc.WordOpenXML, original);
        assert.equal(f.events.filter(([e])=>e==="undo").length, 1);
      } else {
        const result = await f.run();
        assert.equal(result.applied, true);
        assert.equal(f.events.filter(([e])=>e==="convert").length, 1);
        assert.equal(f.events.filter(([e])=>e==="undo").length, 0);
      }
    }
  });

  test("numbering capture reuses only a stable list object in one read phase", () => {
    const {captureNumbering} = window.DocxToolNativeFormatter;
    const n = 100, points = Array.from({length:n}, (_, i) => i * 10);
    let memberReads = 0;
    const list = { ListParagraphs: { Count:n, Item(i) { memberReads++; return {Range:{Start:points[i-1]}}; } } };
    const range = i => ({Start:points[i],
      ListFormat:{ListType:3, ListLevelNumber:1, ListString:String(i+1)+".", List:list,
        ListTemplate:{ListLevels:coll([{TrailingCharacter:2}])}, ConvertNumbersToText(){}},
      ...Object.fromEntries(["Tables","Fields","Bookmarks","InlineShapes","Comments","ContentControls","Revisions"]
        .map(k=>[k,{Count:0}]))});
    const session = {memberships:new Map(), unavailable:false};
    for (let i=0;i<n;i++) {
      const witness = captureNumbering(range(i),session);
      assert.equal(witness.label,String(i+1)+".");
      assert.equal(witness.member_starts.length,n);
    }
    assert.equal(memberReads,n);
    assert.equal(session.unavailable,false);
    captureNumbering(range(0),{memberships:new Map(),unavailable:false});
    assert.equal(memberReads,2*n); // New snapshot must prove membership again.
    assert.equal(captureNumbering({ListFormat:{get ListType(){throw Error("unavailable");}}},session),undefined);
    assert.equal(session.unavailable,true);
  });

  test("live group and blanks share a single Undo, exact UTF-16 text and outside list in both modes",async()=>{
    for (const animated of [true,false]) for (const blanks of [true,false]) {
      const f=numberedFixture(animated,blanks), before=f.doc.WordOpenXML;
      const source=f.list.map(a=>a.text);
      const read=window.DocxToolNativeFormatter.captureNumbering(f.doc.Paragraphs.Item(5).Range);
      assert.deepEqual([...read.member_starts],[f.pc(4),f.pc(5)]);
      assert.equal(read.label,"7.");
      const result=await f.run();
      assert.ok(result.applied); assert.equal(result.saved,false);
      assert.equal(f.doc.Saved,false);
      assert.deepEqual(f.list.map(a=>a.text),source.map((s,i)=>i===4?"7.\t"+s:i===5?"7.i) "+s:s)
        .filter((s,i)=>!blanks || i!==1));
      assert.equal(f.list[0].numbering.label,"(A)");
      assert.deepEqual(f.events.filter(e=>e[0]==="separator").map(e=>e[1]),[" ","\t"]);
      assert.deepEqual(f.events.filter(e=>e[0].startsWith("undo")).map(e=>e[0]),["undo_start","undo_end"]);
      f.doc.Undo(1);
      assert.equal(f.doc.WordOpenXML,before);
    }
  });

  test("WPS inert numId zero after conversion neither cuts text nor grants list ownership", async () => {
    for (const mode of ["without_level", "matching_level", "active", "wrong_level", "extra"]) {
      const f = numberedFixture(false,false), before = f.doc.WordOpenXML;
      f.doc.zeroNumbering = mode;
      if (mode === "without_level" || mode === "matching_level") {
        assert.equal((await f.run()).applied, true);
        assert.equal(f.list[4].cleared.id, "0");
        assert.equal(f.list[4].text, "7.\tFollow e\u0301");
        f.doc.Undo(1);
      } else {
        await assert.rejects(f.run(), e => e.message === "WPS_NATIVE_PRESERVATION_MISMATCH" &&
          e.nativeEvidence?.property_action === "verify_list_suffix" &&
          e.nativeEvidence?.binding_status === "after_conversion" &&
          e.nativeEvidence?.failure_reason === "numbering_not_cleared" &&
          e.nativeEvidence?.host_paragraph_index === 4);
      }
      assert.equal(f.doc.WordOpenXML,before);
    }
  });

  test("partial, protected, changed group and invalid prefix receipt never start a record",async()=>{
    for (const change of [f=>f.plan.numbering.groups[0].pop(),f=>{f.doc.protected=true;},
      f=>{f.plan.numbering.groups[0][1].projected_sha256=hash("different");},
      f=>{f.plan.numbering.groups[0][0].level=2;}]) {
      const f=numberedFixture(false);
      change(f);
      await assert.rejects(f.run());
      assert.deepEqual(f.events,[]);
    }
  });

  test("list damage, failed final receipt and cancellation undo only owned changes",async()=>{
    for (const issue of ["badLabel","corruptOutside","corruptRich","cancel","receipt"]) {
      const f=numberedFixture(true),before=f.doc.WordOpenXML;
      if (issue==="cancel") f.opts.assertCurrent=({phase})=>{if(phase==="after_title_blank_rebind")f.doc.stop=true;return true;};
      else if(issue==="receipt") f.opts.verifyStructure=()=>false;
      else f.doc[issue]=true;
      await assert.rejects(f.run(),e=>e.rolledBack===true);
      assert.deepEqual(f.events.filter(e=>e[0]==="undo"),[["undo"]]);
      assert.equal(f.doc.WordOpenXML,before);
    }
    const f=numberedFixture(true);
    f.opts.assertCurrent=({phase})=>!["after_title_blank_rebind","before_rollback"].includes(phase);
    await assert.rejects(f.run(),e=>e.recoveryRequired===true);
    assert.equal(f.events.some(e=>e[0]==="undo"),false);
  });

  test("short title whole/specified pages use exact offsets, preserve shapes and ordinary blank, and undo one", async () => {
    for (const mode of ["whole", "selected"]) {
      const f=fixture(mode,true), before=f.doc.WordOpenXML;
      const result=await f.run();
      assert.equal(result.applied,true); assert.equal(result.saved,false);
      assert.deepEqual(f.list.map(p=>p.id), mode==="whole"?
        ["00000001","00000003","00000005","00000006","00000007"]:
        ["00000001","00000003","00000004","00000005","00000006","00000007"]);
      assert.equal(f.list[1].format.Alignment,1); assert.equal(f.list[1].font.Bold,true);
      assert.equal(f.events.filter(x=>x[0]==="undo_start").length,1);
      assert.equal(f.events.filter(x=>x[0]==="undo_end").length,1);
      assert.equal(f.doc.Undo(1),true);assert.equal(f.doc.WordOpenXML,before);
    }
  });

  test("short title: unexpected layout changes on deletion roll back before any setter", async () => {
    const f=fixture(); const before=f.doc.WordOpenXML;
    f.doc.badDelete=true;
    await assert.rejects(f.run(),(e)=>e.rolledBack===true && e.message==="WPS_NATIVE_PRESERVATION_MISMATCH");
    assert.equal(f.doc.WordOpenXML,before);
    assert.ok(f.events.some(e=>e[0]==="undo"));
    assert.ok(!f.events.some(e=>e[0]==="style"));
  });

  test("short title: invalid ID and protected overlap do not open an undo record", async () => {
    for (const corrupt of [
      f=>{f.plan.title_blank_deletions[0].para_id="0000000F";},
      f=>{f.doc.Bookmarks=coll([{Name:"synthetic",Range:f.doc.Range(0,f.doc.Content.End)}]);},
    ]) {
      const f=fixture();
      corrupt(f);
      await assert.rejects(f.run());
      assert.deepEqual(f.events,[]);
    }
  });


  test("visible path cancellation at structural rebind restores the original single record", async () => {
    const f=fixture(), before=f.doc.WordOpenXML;
    window.setTimeout=setTimeout;
    let stopped=false;
    const editGuard={changed:false,writing:false};
    Object.assign(f.opts, { refreshParagraphs:true, boundSnapshotXml:before,
      animation:{isCancelled:()=>stopped}, snapshotAccess:{editGuard,readSnapshot:()=>f.doc.WordOpenXML},
      assertCurrent:({phase})=>{
        if (phase==="after_title_blank_rebind") {
          assert.equal(editGuard.writing,false);
          stopped=true;
        }
        return true;
      }
    });
    await assert.rejects(f.run(),(e)=>e.rolledBack===true && e.message==="WPS_NATIVE_FORMAT_CANCELLED");
    assert.equal(f.doc.WordOpenXML,before);
    assert.equal(f.events.filter(e=>e[0]==="undo").length,1);
  });

  test("possible user edit during structural rebind is not undone", async () => {
    const f=fixture(), before=f.doc.WordOpenXML;
    window.setTimeout=setTimeout;
    const editGuard={changed:false,writing:false};
    Object.assign(f.opts, { refreshParagraphs:true,boundSnapshotXml:before,
      animation:{isCancelled:()=>false},snapshotAccess:{editGuard,readSnapshot:()=>f.doc.WordOpenXML},
      assertCurrent:({phase})=>{
        if (phase==="after_title_blank_rebind") {
          assert.equal(editGuard.writing,false);
          editGuard.changed=true;
          f.doc.userEdit="Unowned edit";
        }
        return true;
      }
    });
    await assert.rejects(f.run(),(e)=>e.recoveryRequired===true && e.nativeEvidence.ownership_lost===true);
    assert.equal(f.doc.userEdit,"Unowned edit");
    assert.equal(f.events.filter(e=>e[0]==="undo").length,0);
  });

}

// Synchronous Writer format evidence. The DOM fixture is not a real WPS proof.
// The parser is a deterministic fake; no real WPS/XML serialization claim.
function directFixtureDom() {
  const wp="http://schemas.openxmlformats.org/wordprocessingml/2006/main";
  const pkg="http://schemas.microsoft.com/office/2006/xmlPackage";
  const element=(namespaceURI,localName,children,attrName,attrValue)=>{
    const attrs=typeof attrName==="object" ? attrName : attrName ? {[attrName]:attrValue} : {};
    return {
      nodeType:1,namespaceURI,localName,childNodes:children,
      attributes:Object.entries(attrs).map(([localName,value])=>({namespaceURI,localName,value})),
      getAttributeNS:(uri,key)=>uri===namespaceURI && Object.hasOwn(attrs,key) ? attrs[key] : null,
    };
  };
  const w=(...args)=>element(wp,...args), p=(...args)=>element(pkg,...args);
  return class {
    parseFromString(xml) {
      const {rows,paragraphProps,styleProps,paraIds,runMeta}=JSON.parse(xml);
      const props=spec=>w("pPr",(spec??[]).map(([name,attrs])=>w(name,[],attrs??{})));
      const paragraphs=rows.map((row,i)=>
        w("p",[...(paragraphProps?.[i]?[props(paragraphProps[i])]:[]),...row.map(([letter,size,rgb,underline,slots])=>
          w("r",[w("rPr",[w("sz",[],"val",String(size*2)), ...(rgb ? [w("color",[],rgb)] : []),
            ...(underline ? [w("u",[],underline)] : []), ...(slots ? [w("rFonts",[],slots)] : []), ...(runMeta?.[i]?[w("lang",[],{val:runMeta[i]})]:[])]),
            {...w("t",[{nodeType:3,nodeValue:letter}]),textContent:letter}]))]));
      for(let i=0;i<paragraphs.length;i++)if(paraIds?.[i]){
        const node=paragraphs[i],ns="http://schemas.microsoft.com/office/word/2010/wordml";
        const previous=node.getAttributeNS;
        node.attributes.push({namespaceURI:ns,localName:"paraId",value:paraIds[i]});
        node.getAttributeNS=(uri,key)=>uri===ns&&key==="paraId"?paraIds[i]:previous(uri,key);
      }
      return {documentElement:p("package",[
        p("part",[p("xmlData",[w("document",[w("body",paragraphs)])])],"name","/word/document.xml"),
        p("part",[p("xmlData",[w("styles",styleProps?[w("style",[props(styleProps)],{type:"paragraph",styleId:"Normal",default:"1"})]:[])])],"name","/word/styles.xml")])};
    }
  };
}

for (const mode of ["shadow", "shadow-stale", "candidate", "candidate-stale", "candidate-unproven", "candidate-mutated-row", "candidate-source-mixed"]) {
  test(`ordinary paragraph delta keeps a native terminal check: ${mode}`, async () => {
    const sourceMixed = mode === "candidate-source-mixed";
    const texts = Array(100).fill(sourceMixed ? "甲乙" : "甲");
    const f = documentFixture(texts, "plain", directFixtureDom());
    const measurements = [];
    let stage = "";
    f.opts.onCheckpoint = (entry) => {
      if (entry.checkpoint === "native_stage_started") stage = entry.stage;
      if (entry.checkpoint === "native_stage_completed") stage = "";
      if (entry.checkpoint === "write_before_set_proof") measurements.push(entry);
    };
    f.opts.animation = undefined;
    const shadow = mode.startsWith("shadow");
    const stale = mode.endsWith("stale");
    f.opts.paragraphDeltaMode = shadow ? "shadow" : "candidate";
    f.doc.Application.Build = "12.1.0.30321";
    for (const row of f.body) {
      row.format = mode === "candidate-mutated-row" ? { Alignment: 1, KeepWithNext: false } : { Alignment: 1 };
      row.runs[0].font = { Size: 16 };
    }
    f.paragraphs.forEach((p, i) => {
      p.Range.ParagraphFormat.Alignment = mode === "candidate-mutated-row" || stale && i === 0 ? 0 : 1;
      if (sourceMixed) f.fonts.get(i * 3 + 1).Size = 14;
    });
    const xml = () => JSON.stringify({
      rows: texts.map((text, i) => {
        const start = i * (text.length + 1);
        if (sourceMixed && stage !== "body_base")
          return Array.from(text, (char, j) => [char, f.fonts.get(start + j).Size, null, null, null]);
        return [[text, f.fonts.get(start).Size, null, null, null]];
      }),
      styleProps: [],
      paragraphProps: f.paragraphs.map((p, i) => {
        const alignment = p.Range.ParagraphFormat.Alignment;
        if (mode === "candidate-unproven") return [];
        const falselyMatched = stale && i === 0 && stage === "body_base";
        return [["jc", { val: alignment === 1 || falselyMatched ? "center" : "left" }], ["keepNext", { val: "0" }]];
      }),
    });
    Object.defineProperty(f.doc, "WordOpenXML", { get: xml });
    const before = xml();
    if (mode === "candidate-stale") {
      await assert.rejects(f.run(), e => e.rolledBack && e.message === "WPS_NATIVE_READBACK_MISMATCH");
      assert.equal(f.events.filter(e => e === "undo-ours").length, 1);
      assert.equal(xml(), before);
    } else {
      assert.equal((await f.run()).applied, true);
    }
    assert.equal(measurements.length, 1);
    const [proof] = measurements;
    assert.equal(proof.eligible_count, mode === "candidate-unproven" ? 0 : 100);
    assert.equal(proof.skipped_count, mode.startsWith("candidate") && !["candidate-unproven", "candidate-mutated-row"].includes(mode) ? 100 : 0);
    assert.equal(proof.native_readback_property_count, shadow || mode === "candidate-mutated-row" ? 100 : 0);
    assert.equal(proof.xml_readback_disagreement_count, mode === "shadow-stale" ? 1 : 0);
    const expectedMatches = ["candidate-unproven", "candidate-mutated-row"].includes(mode) ? 0 : mode === "shadow-stale" ? 99 : 100;
    assert.equal(proof.xml_readback_property_count, expectedMatches);
  });
}

test("proven source property transitions skip discarded parent Font bindings without merging write scopes",async()=>{
  for(const mode of ["exact","unknown-build"]){
    const f=fixture(Array(100).fill("甲乙")),h=phaseHarness(f,true,undefined,directFixtureDom());
    f.opts.documentBatch=true;f.opts.animation=undefined;f.opts.writeFastPath=false;
    f.opts.batchFontReadback=false;
    f.doc.Application.Build=mode==="exact"?"12.1.0.30321":"12.1.0.1";
    f.opts.plan.sections=[];
    for(const row of f.opts.plan.paragraphs){
      Object.assign(row,{style_id:"Normal",style_name:"Normal",format:{}});
      row.runs[0].font={Size:16,Color:0x332211};
    }
    for(const font of f.fonts.values())font.Color=0x332211;
    f.fonts.get(1).Size=14;
    const xml=()=>JSON.stringify({rows:f.model.texts.map((s,i)=>Array.from(s,(c,j)=>{
      const font=f.fonts.get(i*3+j);return [c,font.Size,{val:"112233"}];
    }))});
    Object.defineProperty(f.doc,"WordOpenXML",{get:xml});
    const before=xml();f.opts.plan.document_revision=hash(before);
    const originals=[...f.fonts].map(([pos,font])=>[pos,{...font}]);
    f.doc.Undo=count=>{assert.equal(count,1);for(const [pos,font] of originals)Object.assign(f.fonts.get(pos),font);return true;};
    let preflight=true,parentFonts=0;
    const note=f.opts.onCheckpoint;
    f.opts.onCheckpoint=e=>{note?.(e);if(e.checkpoint==="native_stage_planned")preflight=false;};
    const range=f.doc.Range;
    f.doc.Range=(start,end)=>{
      const r=range(start,end);
      return {...r,get Font(){if(preflight&&start===0&&end===2)parentFonts++;return r.Font;}};
    };
    assert.equal((await h.run()).applied,true,mode);
    assert.equal(parentFonts,mode==="exact"?0:1,mode);
    for(const font of f.fonts.values()){assert.equal(font.Size,16);assert.equal(font.Color,0x332211);}
    assert.equal(f.doc.Undo(1),true);assert.equal(xml(),before);
  }
});

test("silent exact source proof reuses only previously proven originals and keeps final checks", async()=>{
  for (const mode of ["exact","options-off","unknown-build","changed-snapshot","wrong-final"]) {
    const f=fixture(Array(100).fill("\u7532\u4e59")),h=phaseHarness(f,true,undefined,directFixtureDom());
    f.opts.documentBatch=true; f.opts.animation=undefined; f.opts.writeFastPath=false; f.opts.batchFontReadback=false;
    f.doc.Application.Build=mode==="unknown-build"?"12.1.0.1":"12.1.0.30321";
    f.doc.Application.Options={ApplyFarEastFontsToAscii:true,ConvertHighAnsiToFarEast:mode!=="options-off"};
    f.opts.plan.sections=[];
    for (const row of f.opts.plan.paragraphs) {
      Object.assign(row,{style_id:"Normal",style_name:"Normal",format:{}});
      row.runs[0].font={Size:16,Bold:true};
    }
    const xml=()=>JSON.stringify({rows:f.model.texts.map((str,i)=>Array.from(str,(ch,j)=>[ch,f.fonts.get(i*3+j).Size])),
      bolds:[...f.fonts.values()].map(font=>font.Bold),edit:f.model.userEdit});
    Object.defineProperty(f.doc,"WordOpenXML",{get:xml});
    const before=xml(), original=[...f.fonts].map(([pos,font])=>[pos,{...font}]);
    f.opts.plan.document_revision=hash(before);
    f.doc.Undo=count=>{assert.equal(count,1); f.afterSet(null); for (const [pos,font] of original) Object.assign(f.fonts.get(pos),font);return true;};
    let phase="preflight", reads={Size:0,Bold:0};
    const note=f.opts.onCheckpoint;
    f.opts.onCheckpoint=e=>{note(e);if(e.checkpoint==="native_stage_planned")phase="original";if(e.checkpoint==="preflight_passed")phase="write";};
    const range=f.doc.Range;
    f.doc.Range=(start,end)=>{const r=range(start,end);return {...r,Font:new Proxy(r.Font,{get(target,key){
      if(phase==="original" && Object.hasOwn(reads,key)) reads[key]++;return target[key];
    }})};};
    if(mode==="changed-snapshot") f.opts.assertCurrent=({phase})=>{if(phase==="before_write")f.model.userEdit="foreign";return true;};
    if(mode==="wrong-final") f.afterSet((tag,key,obj)=>{if(tag==="f0"&&key==="Size")obj.Size=13;});
    if(mode==="changed-snapshot") {
      await assert.rejects(h.run(),/WPS_NATIVE_DOCUMENT_CHANGED/);
      assert.equal(h.notes.some(e=>e.checkpoint==="original_readback_reused"),false);
      assert.equal(f.events.length,0); continue;
    }
    if(mode==="wrong-final") {
      await assert.rejects(h.run(),/WPS_NATIVE_READBACK_MISMATCH/);
      assert.equal(xml(),before);continue;
    }
    assert.equal((await h.run()).applied,true,mode);
    const reused=h.notes.find(e=>e.checkpoint==="original_readback_reused");
    if(mode==="exact") {
      assert.equal(reused.xml_readback_property_count,100);
      assert.equal(reads.Size,0);assert.ok(reads.Bold>=100);
    } else {assert.equal(reused,undefined);assert.ok(reads.Size>=100);}
    assert.equal(h.notes.find(e=>e.checkpoint==="live_readback_passed").native_readback_property_count>0,true);
    for (const font of f.fonts.values()) {assert.equal(font.Size,16);assert.ok(font.Bold===true||font.Bold===-1||font.Bold===1);}
    assert.equal(f.doc.Undo(1),true);assert.equal(xml(),before);
  }
});

test("direct paragraph semantic readback uses only measured explicit fields with independent native fallback", async()=>{
  for(const mode of ["hybrid","native","unknown-build","duplicate","bidi","mismatch"]){
    const f=fixture(Array(100).fill("甲乙")),h=phaseHarness(f,true,undefined,directFixtureDom());
    f.opts.documentBatch=true;f.opts.animation=undefined;f.opts.writeFastPath=false;
    if(mode==="native")f.opts.batchFontReadback=false;
    f.doc.Application.Build=mode==="unknown-build"?"12.1.0.1":"12.1.0.30321";
    f.opts.plan.sections=[];
    const formats=[],wanted={Alignment:1,LineSpacingRule:4,LineSpacing:28.05,KeepWithNext:true,KeepTogether:false,WidowControl:false};
    const originals=[];let final=false,reads=0;
    for(let i=0;i<100;i++){
      const p=f.doc.Paragraphs.Item(i+1),get=Object.getOwnPropertyDescriptor(p,"Range").get;
      const fmt=get.call(p).ParagraphFormat;
      fmt.KeepTogether=0;fmt.WidowControl=0;
      originals.push({...fmt});formats.push(fmt);
      Object.assign(f.opts.plan.paragraphs[i],{style_id:"Normal",style_name:"Normal",format:{...wanted}});
      f.opts.plan.paragraphs[i].runs[0].font={};
      Object.defineProperty(p,"Range",{get(){
        const r=get.call(this);
        return {...r,ParagraphFormat:new Proxy(fmt,{get(t,k){if(final&&Object.hasOwn(wanted,k))reads++;return t[k];},set(t,k,v){t[k]=v;return true;}})};
      }});
    }
    const xml=()=>JSON.stringify({rows:f.model.texts.map(s=>Array.from(s,c=>[c,12])),
      styleProps:mode==="bidi"?[["bidi",{}]]:[],
      paragraphProps:formats.map((v,i)=>[
        ["jc",{val:["left","center","right","both"][mode==="mismatch"&&i===0&&final?0:v.Alignment]}],
        ["keepNext",{val:v.KeepWithNext?"1":"0"}],["keepLines",{val:v.KeepTogether?"1":"0"}],["widowControl",{val:v.WidowControl?"1":"0"}],
        ["spacing",{line:String(Math.round(v.LineSpacing*20)),lineRule:v.LineSpacingRule===4?"exact":"auto"}],
        ...(mode==="duplicate"&&i===0?[["jc",{val:"left"}]]:[])
      ])});
    Object.defineProperty(f.doc,"WordOpenXML",{get:xml});
    const before=xml();f.opts.plan.document_revision=hash(before);
    const record=f.doc.Application.UndoRecord,close=record.EndCustomRecord;
    record.EndCustomRecord=()=>{close();final=true;};
    f.doc.Undo=count=>{assert.equal(count,1);final=false;for(let i=0;i<100;i++)Object.assign(formats[i],originals[i]);return true;};
    assert.equal((await h.run()).applied,true,mode);
    const proof=h.notes.find(e=>e.checkpoint==="live_readback_passed");
    const expected=["native","unknown-build","bidi"].includes(mode)?0:mode==="duplicate"||mode==="mismatch"?599:600;
    assert.equal(proof.xml_paragraph_readback_property_count??0,expected,mode);
    assert.equal(reads,600-expected,mode);
    assert.equal(f.doc.Undo(1),true);assert.equal(xml(),before);
  }
});

test("long exact-build hybrid readback has a genuine explicit native A/B control and guarded write budget", async () => {
  for (const mode of ["auto", "native", "unknown-build", "no-guard", "cancel", "edit", "switch", "record"]) {
    const texts = Array(100).fill("甲乙");
    const f = asyncFixture({texts, parser:directFixtureDom()});
    f.opts.documentBatch = true;
    f.opts.refreshParagraphs = false;
    f.doc.Application.Build = mode === "unknown-build" ? "12.1.0.1" : "12.1.0.30321";
    if (mode === "native") f.opts.batchFontReadback = false;
    const notes = [], hostChecks = [];
    let final = false, finalReads = 0;
    const record = f.doc.Application.UndoRecord, close = record.EndCustomRecord;
    record.EndCustomRecord = () => { close(); final = true; };
    const range = f.doc.Range;
    f.doc.Range = (...args) => {
      const r = range(...args);
      return {...r, Font:new Proxy(r.Font, {
        get(target, key) {
          if (final && key === "Size") finalReads++;
          return target[key];
        }
      })};
    };
    Object.defineProperty(f.doc, "WordOpenXML", {get() {
      return JSON.stringify({rows:texts.map((str, i) => Array.from(str, (ch, j) => {
        const pos = i * 3 + j;
        return [ch, f.direct.get(pos) ?? f.fonts.get(pos).Size];
      }))});
    }});
    const before = f.doc.WordOpenXML;
    f.opts.plan.document_revision = hash(before);
    if (mode !== "no-guard") {
      f.opts.boundSnapshotXml = before;
      f.opts.snapshotAccess = {editGuard:{changed:false}, readSnapshot:doc=>doc.WordOpenXML};
    }
    f.win.performance = {now:()=>f.direct.size};
    f.opts.onCheckpoint = event=>notes.push(event);
    f.opts.assertCurrent = ({phase}) => {
      if (phase === "between_batches") {
        hostChecks.push(f.direct.size);
        if (mode === "switch") return false;
      }
      return true;
    };
    f.timerHook(() => {
      if (mode === "cancel") f.cancel();
      if (mode === "edit") f.opts.snapshotAccess.editGuard.changed = true;
      if (mode === "record") f.foreignRecord();
    });
    if (["cancel", "edit", "switch", "record"].includes(mode)) {
      await assert.rejects(f.run(), e => mode === "cancel"
        ? e.message === "WPS_NATIVE_FORMAT_CANCELLED" && e.rolledBack
        : e.recoveryRequired && e.nativeEvidence.ownership_lost, mode);
      assert.deepEqual(hostChecks, [200], mode);
      assert.equal(f.events.filter(e=>e==="undo-ours").length, mode === "cancel" ? 1 : 0, mode);
      assert.equal(f.doc.WordOpenXML === before, mode === "cancel", mode);
      assert.equal(f.model.callCount, 0);
      continue;
    }
    assert.equal((await f.run()).applied, true, mode);
    const receipt = notes.find(e=>e.checkpoint==="live_readback_passed");
    const hybrid = mode === "auto" || mode === "no-guard";
    assert.equal(receipt.xml_readback_property_count, hybrid ? 100 : undefined, mode);
    assert.equal(finalReads, hybrid ? 0 : 100, mode);
    assert.deepEqual(hostChecks, mode === "auto" || mode === "native" ? [200] : [50,100,150,200], mode);
    assert.equal(notes.filter(e=>e.checkpoint==="paragraph_batch_yielded").length, hostChecks.length);
    assert.equal(f.model.callCount, 0);
    assert.ok(f.doc.Undo(1));
    assert.equal(f.doc.WordOpenXML, before);
  }
});

test("write-stage snapshot candidate skips only matching unchanged rows and invalidates after a setter", async () => {
  for (const mode of ["candidate", "hybrid", "correlated-error", "baseline", "unknown-build", "snapshot-failure", "yield"]) {
    const texts = Array(100).fill("甲乙"), f = fixture(texts);
    phaseHarness(f, true);
    f.opts.documentBatch = true;
    f.opts.writeFastPath = mode !== "baseline";
    f.opts.batchFontReadback = ["hybrid","correlated-error"].includes(mode) ? undefined : false;
    f.doc.Application.Build = mode === "unknown-build" ? "12.1.0.1" : "12.1.0.30321";
    f.opts.plan.sections = [];
    f.opts.plan.paragraphs.forEach((row, i) => {
      Object.assign(row, {style_id:"Normal", style_name:"Normal", format:{}});
      row.runs[0].font = {Color:0x332211, Underline:0};
      for (let j=0;j<2;j++) Object.assign(f.fonts.get(i*3+j), {Color:i===0 || (mode==="correlated-error" && i===1)?0x665544:0x332211, Underline:0});
    });
    f.afterSet((tag,key,values) => {
      if (key === "Color" && /^f[01]$/.test(tag)) values.Underline = 1;
    });
    let poison=false;
    const xml = () => JSON.stringify({rows:texts.map((str,i)=>Array.from(str,(ch,j)=>{
      const font=f.fonts.get(i*3+j), color=poison && i===1?0x332211:font.Color;
      const rgb=[color&255,(color>>8)&255,(color>>16)&255].map(n=>n.toString(16).padStart(2,"0")).join("");
      return [ch,font.Size,{val:rgb},{val:font.Underline===0?"none":"single"}];
    }))});
    let writingDetail=false, failedSnapshot=false;
    Object.defineProperty(f.doc,"WordOpenXML",{get(){
      if(mode==="snapshot-failure" && writingDetail && !failedSnapshot){
        failedSnapshot=true;throw Error("transient optional snapshot failure");
      }
      return xml();
    }});
    const originalSnapshot=xml();
    f.opts.plan.document_revision=hash(originalSnapshot);
    const reads={Color:0,Underline:0}, notes=[];
    const originalFonts=[...f.fonts].map(([pos,font])=>[pos,{...font}]);
    f.doc.Undo=count=>{
      assert.equal(count,1);f.events.push("undo-ours");poison=false;
      for(const [pos,font] of originalFonts)Object.assign(f.fonts.get(pos),font);
      return true;
    };
    f.opts.onCheckpoint=e=>{
      notes.push(e);
      if (e.checkpoint==="native_stage_started") {
        writingDetail=e.stage==="body_detail";
        if(writingDetail && mode==="correlated-error")poison=true;
      }
      if (e.checkpoint==="native_stage_completed") writingDetail=false;
    };
    const range=f.doc.Range;
    f.doc.Range=(...args)=>{
      const r=range(...args);
      return {...r,Font:new Proxy(r.Font,{
        get(target,key){if(writingDetail && Object.hasOwn(reads,key))reads[key]++; return target[key];}
      })};
    };
    let ticks=0;
    const win={setTimeout};
    if(mode==="yield")win.performance={now:()=>writingDetail?(ticks+=300):0};
    vm.runInNewContext(source,{window:win,DOMParser:directFixtureDom()});
    if(mode==="correlated-error"){
      await assert.rejects(win.DocxToolNativeFormatter.apply(f.opts),e=>e.rolledBack && e.message==="WPS_NATIVE_READBACK_MISMATCH" && e.nativeEvidence.property_name==="Color");
      assert.equal(notes.find(e=>e.checkpoint==="write_before_set_proof").xml_readback_property_count,198);
      assert.equal(f.events.filter(e=>e==="undo-ours").length,1);
      assert.equal(f.doc.WordOpenXML,originalSnapshot);
      assert.equal(f.fonts.get(3).Color,0x665544);
      assert.equal(f.model.callCount,0);
      continue;
    }
    assert.equal((await win.DocxToolNativeFormatter.apply(f.opts)).applied,true,mode);
    for (const font of f.fonts.values()) {
      assert.equal(font.Color,0x332211);
      assert.equal(font.Underline,0);
    }
    const proof=notes.find(e=>e.checkpoint==="write_before_set_proof");
    if(mode==="candidate" || mode==="hybrid"){
      assert.equal(proof.xml_readback_property_count,198);
      assert.deepEqual(reads,{Color:1,Underline:1});
    } else {
      if(mode==="snapshot-failure"){
        assert.equal(failedSnapshot,true);
        assert.equal(proof.xml_readback_property_count,0);
      }else if(mode==="yield"){
        assert.ok(notes.some(e=>e.checkpoint==="paragraph_batch_yielded"));
        assert.equal(proof.xml_readback_property_count,0);
      }else assert.equal(proof,undefined);
      assert.deepEqual(reads,{Color:100,Underline:100});
    }
    assert.equal(notes.find(e=>e.checkpoint==="live_readback_passed").native_readback_property_count>0,true);
    assert.equal(f.model.callCount,0);
  }
});

test("30321 false-uniform Underline is split at source and newly materialized final boundaries", async()=>{
  for(const mode of ["source-mixed","late-hybrid","late-native"]){
    const f=fixture(Array(100).fill("甲乙")), h=phaseHarness(f,true,undefined,directFixtureDom());
    f.opts.documentBatch=true;f.opts.animation=undefined;
    f.opts.batchFontReadback=mode==="late-native"?false:undefined;
    f.opts.writeFastPath=false;f.doc.Application.Build="12.1.0.30321";
    f.opts.plan.sections=[];
    for(const row of f.opts.plan.paragraphs){
      Object.assign(row,{style_id:"Normal",style_name:"Normal",format:{}});
      row.runs[0].font={Underline:0};
    }
    for(const font of f.fonts.values())font.Underline=0;
    if(mode==="source-mixed")f.fonts.get(1).Underline=1;
    else {f.fonts.get(3).Underline=1;f.fonts.get(4).Underline=1;}
    const xml=()=>JSON.stringify({rows:f.model.texts.map((str,i)=>Array.from(str,(ch,j)=>{
      const font=f.fonts.get(i*3+j);return [ch,font.Size,null,{val:font.Underline===0?"none":"single"}];
    }))});
    Object.defineProperty(f.doc,"WordOpenXML",{get:xml});
    const before=xml(), original=[...f.fonts].map(([pos,font])=>[pos,font.Underline]);
    f.opts.plan.document_revision=hash(before);
    f.doc.Undo=count=>{
      assert.equal(count,1);f.events.push("undo-ours");
      for(const [pos,value] of original)f.fonts.get(pos).Underline=value;
      return true;
    };
    const range=f.doc.Range;
    let final=false, falseUniform=0;
    f.doc.Range=(start,end)=>{
      const r=range(start,end);
      return {...r,Font:new Proxy(r.Font,{
        get(target,key){
          const value=target[key];
          if(key==="Underline"&&value===9999999){falseUniform++;return 0;}
          return value;
        },
        set(target,key,value){target[key]=value;return true;}
      })};
    };
    const record=f.doc.Application.UndoRecord,close=record.EndCustomRecord;
    record.EndCustomRecord=()=>{
      close();if(!final&&mode!=="source-mixed")f.fonts.get(1).Underline=1;final=true;
    };
    if(mode==="source-mixed"){
      assert.equal((await h.run()).applied,true);
      assert.equal(f.fonts.get(0).Underline,0);
      assert.equal(f.fonts.get(1).Underline,0);
      assert.equal(falseUniform,0,"must not trust the broad original underline getter");
      assert.equal(f.doc.Undo(1),true);
    }else{
      await assert.rejects(h.run(),e=>e.rolledBack&&e.message==="WPS_NATIVE_READBACK_MISMATCH"&&e.nativeEvidence.property_name==="Underline");
      assert.equal(f.events.filter(e=>e==="undo-ours").length,1);
    }
    assert.equal(xml(),before,mode);
    assert.equal(f.model.callCount,0);
  }
});

test("paired paragraph setters acquire a fresh proxy after every mutation, exact build only", async () => {
  for (const mode of ["auto", "baseline", "unknown-build"]) {
    const f = fixture(Array(100).fill("甲乙")), h = phaseHarness(f,true,undefined,directFixtureDom());
    f.opts.documentBatch=true; f.opts.animation=undefined; f.opts.batchFontReadback=false;
    if(mode==="baseline") f.opts.writeFastPath=false;
    f.doc.Application.Build=mode==="unknown-build"?"12.1.0.1":"12.1.0.30321";
    f.opts.plan.sections=[];
    let headingStage=false, rangeReads=0;
    const versions=Array(100).fill(0), originals=[];
    for (let i=0;i<100;i++) {
      const p=f.doc.Paragraphs.Item(i+1), getter=Object.getOwnPropertyDescriptor(p,"Range").get;
      const original=getter.call(p).ParagraphFormat;
      originals.push({p,original,style:p.Style,format:{...original}});
      Object.assign(f.opts.plan.paragraphs[i],{format:{Alignment:1,KeepWithNext:true}});
      f.opts.plan.paragraphs[i].runs[0].font={};
      Object.defineProperty(p,"Range",{get(){
        if(headingStage) rangeReads++;
        const span=getter.call(this), stamp=versions[i];
        return {...span,ParagraphFormat:new Proxy(span.ParagraphFormat,{
          get(target,key){assert.equal(stamp,versions[i],"read from invalidated proxy");return target[key];},
          set(target,key,value){assert.equal(stamp,versions[i],"write to invalidated proxy");target[key]=value;versions[i]++;return true;}
        })};
      }});
    }
    f.afterSet((tag,key)=>{
      if(key==="Style"&&/^p\d+$/.test(tag))versions[Number(tag.slice(1))]++;
    });
    const before=f.doc.WordOpenXML;
    f.opts.plan.document_revision=hash(before);
    f.doc.Undo=count=>{
      assert.equal(count,1);
      for(const {p,original,style,format} of originals){p.Style=style;Object.assign(original,format);}
      return true;
    };
    f.opts.onCheckpoint=e=>{
      if(e.checkpoint==="native_stage_started")headingStage=e.stage==="headings";
      if(e.checkpoint==="native_stage_completed")headingStage=false;
    };
    assert.equal((await h.run()).applied,true,mode);
    assert.equal(rangeReads,mode==="auto"?200:400,mode);
    for(const {p} of originals){
      assert.equal(p.Range.ParagraphFormat.Alignment,1);
      assert.equal(p.Range.ParagraphFormat.KeepWithNext,true);
    }
    assert.equal(f.model.callCount,0);
    assert.equal(f.doc.Undo(1),true);
    assert.equal(f.doc.WordOpenXML,before);
  }
});

test("wide body groups count paragraph work separately and keep each font span within its row", async () => {
  for(const mode of ["auto","wide","baseline","unknown-build"]){
    const f=documentFixture(Array(130).fill("甲乙"),"plain",directFixtureDom());
    f.opts.animation=undefined;
    f.opts.batchFontReadback=false;f.opts.writeFastPath=false;
    if(mode!=="auto")f.opts.wideBodyGroups=mode!=="baseline";
    f.doc.Application.Build=mode==="unknown-build"?"12.1.0.1":"12.1.0.30321";
    for(const row of f.body)row.format={Alignment:1};
    const before=f.doc.WordOpenXML;
    assert.equal((await f.run()).applied,true,mode);
    const wide=mode==="wide"||mode==="auto";
    assert.deepEqual(f.attempted[0],wide?[0,383]:[0,95],mode);
    assert.equal(f.batches.length,wide?2:5,mode);
    for(const p of f.paragraphs)assert.equal(p.Range.ParagraphFormat.Alignment,1);
    for(const font of f.fonts.values()){assert.equal(font.Size,16);assert.equal(font.Bold,true);}
    for(const [start,end] of f.fontWrites)assert.doesNotMatch(f.doc.Content.Text.slice(start,end),/\r/);
    assert.equal(f.model.callCount,0);
    assert.equal(f.doc.Undo(1),true);
    assert.equal(f.doc.WordOpenXML,before);
  }
});

test("wide paragraph group rolls back partial setters and checks cancellation before font writes", async()=>{
  for(const mode of ["partial","throw","cancel"]){
    const f=documentFixture(Array(130).fill("甲乙"),mode==="cancel"?"plain":mode,directFixtureDom());
    f.opts.batchFontReadback=false;f.opts.writeFastPath=false;
    f.doc.Application.Build="12.1.0.30321";
    for(const row of f.body)row.format={Alignment:1};
    if(mode==="cancel"){
      f.win.performance={now:()=>f.batches.length?300:0};
      f.opts.animation={isCancelled:()=>f.ticks.length>0};
    }else f.opts.animation=undefined;
    const before=f.doc.WordOpenXML;
    await assert.rejects(f.run(),e=>e.rolledBack&&e.message===(mode==="cancel"?"WPS_NATIVE_FORMAT_CANCELLED":
      mode==="throw"?"WPS_NATIVE_HOST_FAILURE":"WPS_NATIVE_READBACK_MISMATCH"),mode);
    assert.equal(f.doc.WordOpenXML,before,mode);
    assert.equal(f.events.filter(e=>e==="undo-ours").length,1);
    if(mode==="cancel")assert.equal(f.fontWrites.length,0);
    assert.equal(f.model.callCount,0);
  }
});

test("external edit or host switch after wide paragraph setters stops before font writes without foreign Undo",async()=>{
  for(const mode of ["external-edit","host-switch"]){
    const f=documentFixture(Array(130).fill("甲乙"),"plain",directFixtureDom());
    f.opts.batchFontReadback=false;f.opts.writeFastPath=false;
    f.doc.Application.Build="12.1.0.30321";
    for(const row of f.body)row.format={Alignment:1};
    f.win.performance={now:()=>f.batches.length?300:0};
    f.opts.assertCurrent=({phase})=>{
      if(phase==="between_batches"){
        assert.ok(f.batches.length>0);
        assert.equal(f.fontWrites.length,0);
        if(mode==="host-switch")return false;
        f.model.userEdit="external edit";
      }
      return true;
    };
    await assert.rejects(f.run(),e=>e.recoveryRequired&&e.nativeEvidence.ownership_lost,mode);
    assert.equal(f.fontWrites.length,0);
    assert.equal(f.events.filter(e=>e==="undo-ours").length,0);
    assert.equal(f.model.callCount,0);
    if(mode==="external-edit")assert.equal(f.model.userEdit,"external edit");
  }
});

function fontReadbackScenario(state="all_proven", guarded=false) {
  const f=asyncFixture({ texts:["甲乙","丙丁"], parser:directFixtureDom() });
  const notes=[], readCounts={ before:0, after:0 };
  let afterRecord=false, finalGets=0;
  const old=f.doc.Range;
  f.doc.Range=(...args)=>{
    const target=old(...args);
    const font=new Proxy(target.Font,{
      get(value,key){
        if(key==="Size")readCounts[afterRecord?"after":"before"]++;
        return value[key];
      },
    });
    // Range.Font is a nonconfigurable fixture property. Keep its other own
    // values on a small wrapper instead of replacing that descriptor.
    return {...target, Font:font};
  };
  const docXml=()=>{
    const rows=f.model.texts.map((text,i)=>
      Array.from(text).map((letter,index)=>[letter,f.getSizes(i)[index]]));
    const changed=afterRecord&&++finalGets>=(guarded?2:3)&&state==="late_revision";
    return JSON.stringify({rows,revision:changed?"external":"bound"});
  };
  Object.defineProperty(f.doc,"WordOpenXML",{get:docXml});
  f.opts.plan.document_revision=hash(f.doc.WordOpenXML);
  f.opts.plan.scope_mode="whole";
  f.opts.refreshParagraphs=false;
  f.opts.batchFontReadback=true;
  if(guarded){
    f.opts.documentBatch=true;
    f.opts.boundSnapshotXml=f.doc.WordOpenXML;
    f.opts.snapshotAccess={editGuard:{changed:false},readSnapshot:doc=>doc.WordOpenXML};
    f.win.performance={now:()=>0};
  }
  f.opts.onCheckpoint=(event)=>notes.push(event);
  const record=f.doc.Application.UndoRecord;
  const close=record.EndCustomRecord;
  record.EndCustomRecord=()=>{
    close();
    afterRecord=true;
    if(state==="final_sheet_value_changed")f.direct.set(4,18);
  };
  return {...f,readCounts,notes};
}

test("readback candidate uses fresh direct XML at both stages, never duplicate planned-value getter", async()=>{
  const f=fontReadbackScenario();
  const initial=f.doc.WordOpenXML;
  assert.equal((await f.run()).applied,true);
  for(const name of ["write_readback_passed","live_readback_passed"]){
    const checked=f.notes.find(x=>x.checkpoint===name);
    assert.equal(checked.xml_readback_property_count,2);
    assert.ok(checked.native_readback_property_count>0); // Untyped properties remain live.
  }
  assert.equal(f.readCounts.after,0);
  assert.equal(f.model.callCount,0);
  assert.ok(f.doc.Undo(1));
  assert.equal(f.doc.WordOpenXML,initial);
});

test("readback candidate cannot use in-record sizes as post-record evidence", async()=>{
  const f=fontReadbackScenario("final_sheet_value_changed");
  const initial=f.doc.WordOpenXML;
  await assert.rejects(f.run(),e=>e.message==="WPS_NATIVE_READBACK_MISMATCH"&&
    e.nativeEvidence.property_name==="Size"&&e.rolledBack);
  assert.ok(f.readCounts.after>0);
  assert.equal(f.doc.WordOpenXML,initial);
  assert.equal(f.model.callCount,0);
});

test("readback candidate treats a changed revision as ownership loss, never undo foreign state", async()=>{
  const f=fontReadbackScenario("late_revision");
  await assert.rejects(f.run(),e=>e.message==="WPS_NATIVE_RECOVERY_REQUIRED"&&e.recoveryRequired&&
    e.nativeEvidence.property_action==="consume_live_font_readback"&&e.nativeEvidence.ownership_lost);
  assert.equal(f.events.filter(x=>x==="undo-ours").length,0);
  assert.equal(f.model.callCount,0);
});

test("edit guard alone cannot replace final XML revision proof for silent changes", async()=>{
  const f=fontReadbackScenario("late_revision",true);
  await assert.rejects(f.run(),e=>e.message==="WPS_NATIVE_RECOVERY_REQUIRED"&&e.recoveryRequired&&
    e.nativeEvidence.property_action==="consume_live_font_readback"&&e.nativeEvidence.ownership_lost);
  assert.equal(f.opts.snapshotAccess.editGuard.changed,false);
  assert.equal(f.events.filter(x=>x==="undo-ours").length,0);
  assert.equal(f.model.callCount,0);
});

test("batch readback remains off without a trusted Writer option", async()=>{
  const f=fontReadbackScenario();
  delete f.opts.batchFontReadback;
  assert.equal((await f.run()).applied,true);
  assert.ok(f.readCounts.after>0);
  assert.equal(f.notes.find(x=>x.checkpoint==="live_readback_passed").xml_readback_property_count,undefined);
  assert.equal(f.model.callCount,0);
});


function nativeBiCandidateFixture({threshold=32, changedKey, mixedKey, wrongText=false, splitAt}={}) {
  assert.equal(threshold,32);
  const scope={window:{}};
  const base='  const formatter = Object.freeze';
  const injected=source.replace(base,
    '  window.__biReadbackForTest=batchNativeBiReadback;\n'+base);
  assert.notEqual(injected,source);
  vm.runInNewContext(injected,scope,{filename:"candidate-native-bi-readback"});
  const text="排".repeat(threshold);
  const row={index:0,start:110,text};
  const right={index:1,start:110+16,text:text.slice(16)};
  const options=["BoldBi","ItalicBi"];
  const ops=Array.from({length:threshold},(_,i)=>
    options.map(key=>({key,value:!(changedKey===key && i===16),same:(a,b)=>a===b,
      fontReadback:{row:splitAt && i>=splitAt ? right : row,start:110+i,end:111+i}}))).flat();
  let selected=0,nativeReads=[];
  const doc={Range(start,end) {
    assert.equal(start,110);
    assert.equal(end,110+threshold);
    selected++;
    const bag={Start:start,End:end,Text:wrongText ? text.slice(0,-1)+"版" : text};
    for(const key of options)Object.defineProperty(bag,key,{
      get(){nativeReads.push(key);return mixedKey===key ? 9999999 : true;}
    });
    return bag;
  }};
  return {ops,read:(allows=()=>true,selectedOps=ops)=>{
    const proof=scope.window.__biReadbackForTest(doc,selectedOps,allows);
    return {...proof,selected,nativeReads:[...nativeReads],acceptedKeys:[...proof.accepted].map(op=>op.key)};
  }};
}

test("native Bi proof combines two measured continuous property groups and validates the exact text",()=>{
  const positive=nativeBiCandidateFixture().read();
  assert.equal(positive.selected,1);
  assert.equal(positive.aggregateGetters,2);
  assert.equal(positive.accepted.size,64);
  const wrong=nativeBiCandidateFixture({wrongText:true}).read();
  assert.equal(wrong.selected,1);
  assert.equal(wrong.aggregateGetters,0);
  assert.equal(wrong.accepted.size,0);
});

test("native Bi proof keeps mixed tail unresolved, without claiming the other property was mixed",()=>{
  const mixed=nativeBiCandidateFixture({mixedKey:"BoldBi"}).read();
  assert.equal(mixed.aggregateGetters,2);
  assert.equal(mixed.accepted.size,32);
  assert.ok(mixed.acceptedKeys.every(name=>name==="ItalicBi"));
});

test("native Bi proof does not bridge differing targets, rows, or styles and requires both sized groups",()=>{
  const different=nativeBiCandidateFixture({changedKey:"BoldBi"}).read();
  const split=nativeBiCandidateFixture({splitAt:16}).read();
  const protectedRange=nativeBiCandidateFixture().read(()=>false);
  const small=nativeBiCandidateFixture();
  const below=small.read(()=>true,small.ops.slice(0,-2));
  for(const skipped of [different,split,protectedRange,below]){
    assert.equal(skipped.selected,0);
    assert.equal(skipped.accepted.size,0);
  }
});

test("30321 final readback keeps aggregate Bi admission, detects a mixed last leaf, and gates other builds",async()=>{
  for(const mode of ["uniform","tail","unknown-build"]){
    const texts=["排".repeat(64),...Array(99).fill("正文")], f=fixture(texts);
    const h=phaseHarness(f,true,undefined,directFixtureDom());
    f.opts.documentBatch=true;f.opts.animation=undefined;
    f.opts.batchFontReadback=true;
    f.doc.Application.Build=mode==="unknown-build"?"12.1.0.1":"12.1.0.30321";
    f.opts.plan.sections=[];
    for(const row of f.opts.plan.paragraphs){
      Object.assign(row,{style_id:"Normal",style_name:"Normal",format:{}});
      row.runs[0].font=row.host_paragraph_index===0?{Size:16,BoldBi:false,ItalicBi:true}:{};
    }
    for(const [pos,font] of f.fonts)Object.assign(font,{Size:pos<64&&pos%2?14:12,BoldBi:0,ItalicBi:0});
    const originalFonts=[...f.fonts].map(([pos,font])=>[pos,{...font}]);
    const xml=()=>JSON.stringify({rows:texts.map((str,i)=>Array.from(str,(ch,j)=>{
      const pos=i===0?j:65+(i-1)*3+j, font=f.fonts.get(pos);
      return [ch,font.Size,null,null,null,font.BoldBi,font.ItalicBi];
    }))});
    Object.defineProperty(f.doc,"WordOpenXML",{get:xml});
    const before=xml();f.opts.plan.document_revision=hash(before);
    f.doc.Undo=count=>{
      assert.equal(count,1);f.events.push("undo-ours");
      for(const [pos,font] of originalFonts)Object.assign(f.fonts.get(pos),font);
      return true;
    };
    let final=false, aggregateGets=0;
    const record=f.doc.Application.UndoRecord,close=record.EndCustomRecord;
    record.EndCustomRecord=()=>{
      close();final=true;
      if(mode==="tail")f.fonts.get(63).ItalicBi=0;
    };
    const range=f.doc.Range;
    f.doc.Range=(start,end)=>{
      const r=range(start,end);
      if(final&&start===0&&end===64)for(const key of ["BoldBi","ItalicBi"])Object.defineProperty(r,key,{
        get(){aggregateGets++;return r.Font[key];}
      });
      return r;
    };
    if(mode==="tail"){
      await assert.rejects(h.run(),e=>e.rolledBack&&e.message==="WPS_NATIVE_READBACK_MISMATCH"&&e.nativeEvidence.property_name==="ItalicBi");
      assert.equal(xml(),before);
      assert.equal(f.events.filter(e=>e==="undo-ours").length,1);
      assert.equal(aggregateGets,2);
    }else{
      assert.equal((await h.run()).applied,true);
      const proof=h.notes.find(e=>e.checkpoint==="live_readback_passed");
      assert.equal(proof.native_batch_proven_property_count,mode==="uniform"?128:0);
      assert.equal(aggregateGets,mode==="uniform"?2:0);
      assert.equal(f.doc.Undo(1),true);assert.equal(xml(),before);
    }
    assert.equal(f.model.callCount,0);
  }
});

function actualColorUnderlineCandidate({ tailChange, inherited = false, theme = false, explicitUnderlineColor = false, trusted = "12.1.0.29690" } = {}) {
  const f=asyncFixture({texts:["\u7532\u4e59","\u4e19\u4e01"],parser:directFixtureDom()});
  const colorAt=new Map(), underlineAt=new Map();
  const targets={Color:0xab3412,Underline:1};
  const all=[...f.fonts.keys()];
  let afterRecord=false, baseline=null;
  const afterReads=[],notes=[];
  const old=f.doc.Range;
  f.doc.Range=(start,end)=>{
    const range=old(start,end);
    const positions=all.filter(p=>p>=start&&p<end);
    const font=new Proxy(range.Font,{
      get(obj,key){
        if(!Object.hasOwn(targets,key)) return obj[key];
        if(afterRecord) afterReads.push(key);
        const data=key==="Color"?colorAt:underlineAt;
        const values=positions.map(pos=>data.get(pos)??0);
        return values.length&&values.every(v=>v===values[0])?values[0]:9999999;
      },
      set(obj,key,value){
        if(!Object.hasOwn(targets,key)) return Reflect.set(obj,key,value);
        const data=key==="Color"?colorAt:underlineAt;
        positions.forEach(pos=>data.set(pos,value));
        return true;
      }
    });
    return {...range,Font:font};
  };
  const hexColor=(bgr)=>{
    const s=bgr.toString(16).padStart(6,"0");
    return s.slice(4,6)+s.slice(2,4)+s.slice(0,2);
  };
  const wEnum={0:"none",1:"single",3:"double"};
  Object.defineProperty(f.doc,"WordOpenXML",{get(){
    let at=0;
    return JSON.stringify({
      rows:f.model.texts.map((row,i)=>Array.from(row,(c,j)=>{
        const pos=all[at++];
        return [c,f.getSizes(i)[j],inherited?null:{val:hexColor(colorAt.get(pos)??0),...(theme ? {themeColor:"accent1",themeTint:"33"} : {})},
          {val:wEnum[underlineAt.get(pos)??0],...(explicitUnderlineColor ? {color:"1234AB"} : {})}];
      })),
    });
  }});
  const start=f.doc.Application.UndoRecord.StartCustomRecord;
  const end=f.doc.Application.UndoRecord.EndCustomRecord;
  f.doc.Application.UndoRecord.StartCustomRecord=(name)=>{
    start(name);
    baseline=[new Map(colorAt),new Map(underlineAt)];
  };
  f.doc.Application.UndoRecord.EndCustomRecord=()=>{
    end();
    afterRecord=true;
    if(tailChange === "Color") colorAt.set(all.at(-1),0x1234ab);
    if(tailChange === "Underline") underlineAt.set(all.at(-1),3);
  };
  const rollback=f.doc.Undo;
  f.doc.Undo=count=>{
    assert.ok(baseline);
    const ok=rollback(count);
    colorAt.clear(); underlineAt.clear();
    for(const [k,v] of baseline[0]) colorAt.set(k,v);
    for(const [k,v] of baseline[1]) underlineAt.set(k,v);
    return ok;
  };
  f.opts.plan.document_revision=hash(f.doc.WordOpenXML);
  f.opts.plan.scope_mode="whole";
  f.opts.refreshParagraphs=false;
  f.opts.batchFontReadback=true;
  f.opts.trustedReadbackBuild=trusted;
  f.opts.onCheckpoint=event=>notes.push(event);
  for(const p of f.opts.plan.paragraphs) Object.assign(p.runs[0].font,targets);
  return {...f,afterReads,notes};
}

test("RGB underline draft: both snapshots prove direct fields, then one owned Undo restores them",async()=>{
  const f=actualColorUnderlineCandidate();
  const original=f.doc.WordOpenXML;
  assert.equal((await f.run()).applied,true);
  assert.deepEqual(f.afterReads,[]);
  for(const phase of ["write_readback_passed","live_readback_passed"]){
    const proof=f.notes.find(e=>e.checkpoint===phase);
    assert.equal(proof.xml_readback_property_count,6);
    assert.equal(proof.xml_color_readback_property_count,2);
    assert.equal(proof.xml_underline_readback_property_count,2);
  }
  assert.equal(f.model.callCount,0);
  assert.ok(f.doc.Undo(1));
  assert.equal(f.doc.WordOpenXML,original);
});
test("RGB underline draft: missing direct color remains native even if inherited matches",async()=>{
  const f=actualColorUnderlineCandidate({inherited:true});
  const original=f.doc.WordOpenXML;
  assert.equal((await f.run()).applied,true);
  assert.deepEqual(f.afterReads,["Color","Color"]);
  assert.ok(f.doc.Undo(1));
  assert.equal(f.doc.WordOpenXML,original);
});
for(const tailChange of ["Color","Underline"]) test("RGB underline draft: a changed final-only "+tailChange+" cannot reuse pre-End XML, and rolls back",async()=>{
  const f=actualColorUnderlineCandidate({tailChange});
  const original=f.doc.WordOpenXML;
  await assert.rejects(f.run(),e=>e.message==="WPS_NATIVE_READBACK_MISMATCH"&&
    e.nativeEvidence.property_name===tailChange&&e.rolledBack);
  assert.ok(f.afterReads.includes(tailChange));
  assert.equal(f.doc.WordOpenXML,original);
  assert.equal(f.events.filter(e=>e==="undo-ours").length,1);
  assert.equal(f.model.callCount,0);
});

test("direct color or underline theme metadata and other host builds keep existing WPS proof",async()=>{
  for(const [opts, keys] of [
    [{theme:true},["Color","Color"]],
    [{explicitUnderlineColor:true},["Underline","Underline"]],
    [{trusted: "12.1.0.00000"},["Color","Underline","Color","Underline"]],
  ]){
    const f=actualColorUnderlineCandidate(opts);
    const original=f.doc.WordOpenXML;
    assert.equal((await f.run()).applied,true);
    assert.deepEqual(f.afterReads,keys);
    assert.equal(f.model.callCount,0);
    assert.ok(f.doc.Undo(1));
    assert.equal(f.doc.WordOpenXML,original);
  }
});

function literalSlotCandidate({ wrongTail, missingOther = false, theme = false, hint,
  complexText = false, defaultPath = false, options = {
    ApplyFarEastFontsToAscii:-1, ConvertHighAnsiToFarEast:1,
  }, build = "12.1.0.29690" } = {}) {
  const texts=complexText?["\u0627\u0628","\u4e19\u4e01"]:["\u7532\u4e59","\u4e19\u4e01"];
  const f=asyncFixture({texts,parser:directFixtureDom()});
  const slots={NameAscii:"ascii",NameFarEast:"eastAsia",NameOther:"hAnsi"};
  const before={NameAscii:"Arial",NameFarEast:"Times New Roman",NameOther:"Courier New"};
  const desired={NameAscii:"Calibri",NameFarEast:"Traditional",NameOther:"Consolas"};
  const writes=new Map();
  const locations=[...f.fonts.keys()];
  const checkReads=[];
  let phase="inside", recordFont;
  const known=(p,k)=>writes.get(p)?.[k]??before[k];
  const oldRange=f.doc.Range;
  f.doc.Range=(start,end)=>{
    const core=oldRange(start,end), positions=locations.filter(i=>i>=start&&i<end);
    const font=new Proxy(core.Font,{
      get(target,key){
        if(!Object.hasOwn(slots,key)) return target[key];
        if(phase==="after") checkReads.push(key);
        const values=positions.map(p=>known(p,key));
        return values.length&&values.every(v=>v===values[0]) ? values[0] : "";
      },
      set(target,key,value){
        if(!Object.hasOwn(slots,key)) return Reflect.set(target,key,value);
        for(const p of positions) writes.set(p,{...writes.get(p),[key]:value});
        return true;
      }
    });
    return {...core,Font:font};
  };
  Object.defineProperty(f.doc,"WordOpenXML",{get(){
    let offset=0;
    return JSON.stringify({rows:texts.map((str,i)=>Array.from(str,(ch,idx)=>{
      const pos=locations[offset++];
      const names=Object.fromEntries(Object.entries(slots).map(([key,xml])=>[xml,known(pos,key)]));
      if(missingOther) delete names.hAnsi;
      if(theme) names.asciiTheme="majorAscii";
      if(hint) names.hint=hint;
      return [ch,f.getSizes(i)[idx],null,null,names];
    }))});
  }});
  f.doc.Application.Options=options;
  const record=f.doc.Application.UndoRecord,start=record.StartCustomRecord,end=record.EndCustomRecord;
  record.StartCustomRecord=(name)=>{start(name);recordFont=new Map(writes);};
  record.EndCustomRecord=()=>{
    end();
    phase="after";
    if(wrongTail){
      const last=locations.at(-1);
      writes.set(last,{...writes.get(last),[wrongTail]:before[wrongTail]});
    }
  };
  const oldUndo=f.doc.Undo;
  f.doc.Undo=(count)=>{
    const ok=oldUndo(count);
    writes.clear();
    for(const [p,values] of recordFont) writes.set(p,values);
    return ok;
  };
  const proofs=[];
  f.opts.plan.scope_mode="whole";
  f.opts.plan.document_revision=hash(f.doc.WordOpenXML);
  for(const row of f.opts.plan.paragraphs) Object.assign(row.runs[0].font,desired);
  f.opts.refreshParagraphs=false;
  f.opts.batchFontReadback=!defaultPath;
  f.opts.trustedReadbackBuild=build;
  f.opts.onCheckpoint=(event)=>proofs.push(event);
  return {...f,proofs,checkReads};
}

test("literal three font slots are independently proven in both live stages, without weakening one Undo",async()=>{
  const f=literalSlotCandidate(), init=f.doc.WordOpenXML;
  assert.equal((await f.run()).applied,true);
  assert.deepEqual(f.checkReads,[]);
  const stages=f.proofs.filter(p=>["write_readback_passed","live_readback_passed"].includes(p.checkpoint));
  assert.equal(stages.length,2);
  assert.ok(stages.every(p=>p.xml_font_slot_readback_property_count===6));
  assert.equal(f.model.callCount,0);
  assert.ok(f.doc.Undo(1));
  assert.equal(f.doc.WordOpenXML,init);
});

test("unsupported literal slots skip WPS language option getters",async()=>{
  let calls=0;
  const f=literalSlotCandidate({hint:"eastAsia", options:{
    get ApplyFarEastFontsToAscii(){calls++; return true;}, ConvertHighAnsiToFarEast:true,
  }});
  assert.equal((await f.run()).applied,true);
  assert.equal(calls,0);
  assert.equal(f.checkReads.length,6);
});

test("only the absent high ANSI font slot remains native, not inferred from ASCII or east Asia",async()=>{
  const f=literalSlotCandidate({missingOther:true});
  assert.equal((await f.run()).applied,true);
  assert.deepEqual(f.checkReads,["NameOther","NameOther"]);
  assert.equal(f.proofs.find(p=>p.checkpoint==="live_readback_passed").xml_font_slot_readback_property_count,4);
});

test("inherited or themed names, font hints, complex scripts, and uncertain host options cannot silently pass literal proof",async()=>{
  const all=["NameFarEast","NameAscii","NameOther","NameFarEast","NameAscii","NameOther"];
  for(const [opts,accepted] of [
    [{theme:true},0],[{hint:"eastAsia"},0],[{hint:"cs"},0],[{complexText:true},3],
    [{options:{}},0],[{options:{ApplyFarEastFontsToAscii:true,ConvertHighAnsiToFarEast:false}},0],
    [{options:{get ApplyFarEastFontsToAscii(){throw Error("unsupported");}}},0],
    [{build:"14.0.0.12345"},0],[{defaultPath:true},undefined],
  ]){
    const f=literalSlotCandidate(opts);
    assert.equal((await f.run()).applied,true);
    assert.deepEqual(f.checkReads,accepted===3?all.slice(0,3):all);
    assert.equal(f.proofs.find(p=>p.checkpoint==="live_readback_passed").xml_font_slot_readback_property_count,accepted);
  }
});

for(const slot of ["NameAscii","NameFarEast","NameOther"])
  test("only a fresh final XML can prove " + slot + " and a changed final glyph is caught and undone",async()=>{
    const f=literalSlotCandidate({wrongTail:slot}), init=f.doc.WordOpenXML;
    await assert.rejects(f.run(),e=>e.message==="WPS_NATIVE_READBACK_MISMATCH" &&
      e.nativeEvidence.property_name===slot&&e.rolledBack);
    assert.ok(f.checkReads.includes(slot));
    assert.equal(f.events.filter(e=>e==="undo-ours").length,1);
    assert.equal(f.doc.WordOpenXML,init);
  });

for(const mode of ["heading-text-once","heading-text-invalid","packet-success","internal-goback","ordinary-bookmark","partial-authority","stale-receipt","compile-inactive","cancel-during-compile","edit-during-compile","host-switch-during-compile","edit-without-event-at-yield","edit-and-cancel-at-yield","edit-and-failed-yield","literal-preserved","literal-mismatch","edit-without-event-at-literal","alter-metadata","alter-final-paraid","wrong-packet-readback-text","wrong-packet-candidate-index","application-only-literal","application-only-meta","application-only-paraid"]) test(`native whole-row packets preserve ownership: ${mode}`,async()=>{
  let verifyingFinal = false, finalParses = 0, headingStage=false;
  const headingMode=mode.startsWith("heading-text-"), headingRangeReads=[];
  class CountingParser extends directFixtureDom() {
    parseFromString(...args) {
      if (verifyingFinal) finalParses++;
      return super.parseFromString(...args);
    }
  }
  const texts=Array(100).fill("甲"),f=documentFixture(texts,"plain",CountingParser);
  f.opts.onCheckpoint = ({ checkpoint, stage }) => {
    if (checkpoint === "native_format_readback_started" && stage === "final_native_readback") verifyingFinal = true;
    if (checkpoint === "live_readback_passed") verifyingFinal = false;
    if(checkpoint==="native_stage_started")headingStage=stage==="headings";
    if(checkpoint==="native_stage_completed"&&stage==="headings")headingStage=false;
  };
  if(headingMode)f.paragraphs.forEach((paragraph,i)=>{
    const old=Object.getOwnPropertyDescriptor(paragraph,"Range").get;
    let acquisitions=0;
    Object.defineProperty(paragraph,"Range",{get(){
      const range=old.call(paragraph);
      if(!headingStage)return range;
      const n=++acquisitions,actual=range.Text;
      const receipt={gets:0};headingRangeReads.push(receipt);
      Object.defineProperty(range,"Text",{get(){
        receipt.gets++;
        return mode==="heading-text-invalid"&&i===0&&n===1?"\r":actual;
      }});
      return range;
    }});
  });
  let cancelled=false,compiled=0,inserted=0,dispatched=false,literalCalls=0;
  const applicationOnly=mode.startsWith("application-only");
  const metadataFault=["alter-metadata","application-only-meta"].includes(mode);
  const paraIdFault=["alter-final-paraid","application-only-paraid"].includes(mode);
  const literalMode=["literal-preserved","literal-mismatch","edit-without-event-at-literal","application-only-literal"].includes(mode);
  if(applicationOnly) f.opts.formatVerification="not_run";
  f.opts.batchFontReadback=true;f.opts.writeFastPath=false;
  f.doc.Application.Build="12.1.0.30321";
  f.doc.Application.Options={ApplyFarEastFontsToAscii:true,ConvertHighAnsiToFarEast:true};
  f.doc.TrackRevisions=0;
  for(const k of ["Tables","InlineShapes","Lists","Bookmarks","Comments","Fields","Revisions","ContentControls"])f.doc[k]=coll([]);
  for(let i=0;i<f.paragraphs.length;i++)f.paragraphs[i].ParaID=i+1;
  if(["internal-goback","ordinary-bookmark"].includes(mode))f.doc.Bookmarks=coll([{Name:mode==="internal-goback"?"_GoBack":"user-bookmark",Range:{Start:0,End:0,Text:""}}]);
  for(const row of f.body){row.format={Alignment:1};row.runs[0].font={Size:16,Bold:true,...(literalMode?{Color:0}:{})};
    if(headingMode){row.style_id="Heading1";row.style_name="heading 1";}}
  for(const font of f.fonts.values()){font.Size=12;font.Bold=literalMode;if(literalMode)font.Color=255;}
  if(metadataFault)f.fonts.get(0).Meta="zh-CN";
  for(let i=0;i<texts.length;i++)f.fonts.get(i*2).XmlId=(i+1).toString(16).padStart(8,"0").toUpperCase();
  if(paraIdFault){
    const record=f.doc.Application.UndoRecord,finish=record.EndCustomRecord.bind(record);
    record.EndCustomRecord=()=>{finish();f.fonts.get(0).XmlId="FF00AA00";};
  }

  if(literalMode)f.body.at(-1).verify_source_layout=true;
  const range=f.doc.Range.bind(f.doc);
  let pendingReadback;
  const packetReadbacks = [];
  const collection = f.doc.Paragraphs;
  const count = Object.getOwnPropertyDescriptor(collection, "Count").get;
  let scanCollectionGets = 0, scanCountGets = 0, redirectCandidate = false;
  const getParagraph = collection.Item.bind(collection);
  collection.Item = index => {
    if (redirectCandidate && index === 2) {
      redirectCandidate = false;
      return getParagraph(3);
    }
    return getParagraph(index);
  };
  Object.defineProperty(collection, "Count", { get() {
    scanCountGets++;
    if (pendingReadback) pendingReadback.countGets++;
    return count.call(collection);
  }});
  Object.defineProperty(f.doc, "Paragraphs", { get() {
    scanCollectionGets++;
    if (pendingReadback) pendingReadback.collectionGets++;
    return collection;
  }});
  f.doc.Range=(start,end)=>{
    const result=range(start,end);
    const receipt = pendingReadback;
    if(!result.Text.includes("\r")){
      Object.defineProperty(result, "WordOpenXML", { get() {
        if (mode === "wrong-packet-candidate-index") redirectCandidate = true;
        return "<mark-free/>";
      }});
      result.InsertXML=xml=>{
        const spec=JSON.parse(xml);assert.equal(spec.start,start);assert.equal(spec.end,end);
        for(let at=start;at<end;at++){f.fonts.get(at).Size=16;f.fonts.get(at).Bold=true;if(literalMode)f.fonts.get(at).Color=0;}
        if(metadataFault&&start===0)f.fonts.get(0).Meta="en-US";
        inserted++;
        pendingReadback = { start, end, collectionGets: 0, countGets: 0, textGets: 0 };
      };
    }
    if (receipt) {
      assert.equal(start, receipt.start);
      assert.equal(end, receipt.end);
      pendingReadback = undefined;
      packetReadbacks.push(receipt);
      const text = result.Text;
      Object.defineProperty(result, "Text", { get() {
        receipt.textGets++;
        return mode === "wrong-packet-readback-text" ? "错" : text;
      }});
    }
    return result;
  };
  const xml=()=>JSON.stringify({rows:texts.map((t,i)=>[[t,f.fonts.get(i*2).Size,literalMode?(f.fonts.get(i*2).Color===0?"000000":"FF0000"):null,null,null]]),
    paragraphProps:f.paragraphs.map(p=>[["jc",{val:String(p.Range.ParagraphFormat.Alignment)}]]),
    paraIds:texts.map((_,i)=>f.fonts.get(i*2).XmlId),
    runMeta:texts.map((_,i)=>f.fonts.get(i*2).Meta||null),
    userEdit:f.model.userEdit||""});
  Object.defineProperty(f.doc, "WordOpenXML", { get() {
    scanCollectionGets = scanCountGets = 0;
    return xml();
  }});
  const before=xml(),editGuard={writing:false,changed:false};
  if(["cancel-during-compile","edit-during-compile","host-switch-during-compile","edit-without-event-at-yield","edit-and-cancel-at-yield","edit-and-failed-yield","edit-without-event-at-literal"].includes(mode)){
    f.opts.animation={isCancelled:()=>cancelled};
    f.opts.boundSnapshotXml=before;
    f.opts.snapshotAccess={editGuard,readSnapshot:xml};
    f.opts.assertCurrent=({phase})=>!(mode==="host-switch-during-compile"&&dispatched&&phase==="between_batches");
  }else f.opts.animation=undefined;
  f.opts.packetAuthorizedRows=Array.from({length:texts.length},(_,i)=>i).filter(i=>mode!=="partial-authority"||i%2===0);
  if(applicationOnly)f.opts.verifyStructure=({wordOpenXml,packetLiteralRows,packetEffectiveBuild})=>{
    assert.equal(wordOpenXml,xml());assert.equal(packetLiteralRows,undefined);assert.equal(packetEffectiveBuild,undefined);
    return true;
  };
  else if(literalMode)f.opts.verifyStructure=({wordOpenXml,packetLiteralRows,packetEffectiveBuild})=>{
    assert.equal(packetEffectiveBuild,"12.1.0.30321");
    assert.equal(wordOpenXml,xml());assert.ok(packetLiteralRows.length>0);
    const result={};for(const row of packetLiteralRows)for(const check of row.checks){
      assert.equal(check.key,"Bold");assert.equal(check.expected,true);
      result[check.id]=mode==="literal-mismatch"?false:true;literalCalls++;
    }
    if(mode==="edit-without-event-at-literal")f.fonts.get(2).Size=15;
    return {verified:true,packetLiteralValues:result};
  };

  const externalYield=["edit-without-event-at-yield","edit-and-cancel-at-yield","edit-and-failed-yield"].includes(mode);
  if(externalYield){
    f.win.performance={now:()=>inserted>0?300:0};
    f.win.setTimeout=(cb)=>{
      if(inserted>0){
        f.fonts.get(2).Size=15;
        if(mode==="edit-and-cancel-at-yield")cancelled=true;
        if(mode==="edit-and-failed-yield")throw Error("scheduler failed after unobserved edit");
      }
      setImmediate(cb);
    };
  }
  f.opts.compilePackets=mode==="compile-inactive"?undefined:async({rows,stage,wordOpenXml,templateXml})=>{
    compiled++;dispatched=true;
    if (mode === "packet-success") {
      assert.equal(rows.length, texts.length);
      assert.equal(scanCollectionGets, 1);
      assert.equal(scanCountGets, 1);
    }
    assert.equal(stage,headingMode?"headings":"body_base");assert.equal(wordOpenXml,xml());assert.equal(templateXml,"<mark-free/>");
    if(mode==="cancel-during-compile")cancelled=true;
    if(mode==="edit-during-compile"){editGuard.changed=true;f.model.userEdit="unowned";}
    return rows.map((r,i)=>({index:r.source_index,host_paragraph_index:r.host_paragraph_index,
      para_id:mode==="stale-receipt"&&i===0?"0000DEAD":r.para_id,
      xml:JSON.stringify({start:r.host_paragraph_index*2,end:r.host_paragraph_index*2+1})}));
  };
  if(metadataFault||paraIdFault){
    await assert.rejects(f.run(),e=>e.rolledBack&&e.message==="WPS_NATIVE_PRESERVATION_MISMATCH");
    assert.equal(f.events.filter(e=>e==="undo-ours").length,1);assert.equal(xml(),before);
  }else if(mode==="wrong-packet-candidate-index"){
    await assert.rejects(f.run(), e => e.rolledBack && e.message === "WPS_NATIVE_PARAGRAPH_CHANGED");
    assert.equal(f.events.filter(e => e === "undo-ours").length, 1);
    assert.equal(xml(), before);
  }else if(mode==="wrong-packet-readback-text"){
    await assert.rejects(f.run(),e=>e.rolledBack&&e.message==="WPS_NATIVE_RUN_POSITION_CHANGED");
    assert.equal(f.events.filter(e=>e==="undo-ours").length,1);
    assert.equal(xml(),before);
  }else if(mode==="cancel-during-compile"){
    await assert.rejects(f.run(),e=>e.rolledBack&&e.message==="WPS_NATIVE_FORMAT_CANCELLED");
    assert.equal(f.events.filter(e=>e==="undo-ours").length,1);assert.equal(xml(),before);
  }else if(mode==="edit-during-compile"||mode==="host-switch-during-compile"||externalYield||mode==="edit-without-event-at-literal"){
    await assert.rejects(f.run(),e=>e.recoveryRequired&&e.nativeEvidence.ownership_lost);
    assert.equal(f.events.filter(e=>e==="undo-ours").length,0);
    if(mode==="edit-during-compile")assert.equal(f.model.userEdit,"unowned");
    if(externalYield||mode==="edit-without-event-at-literal")assert.equal(f.fonts.get(2).Size,15);
  }else{
    const result=await f.run();assert.equal(result.applied,true);
    if(applicationOnly){assert.equal(result.format_verification,"not_run");assert.ok(!f.notes.some(e=>e.checkpoint==="live_readback_passed"));}
    for(const font of f.fonts.values()){assert.equal(font.Size,16);assert.equal(font.Bold,true);if(literalMode)assert.equal(font.Color,0);}
    assert.equal(f.doc.Undo(1),true);assert.equal(xml(),before);
  }
  assert.equal(compiled,["compile-inactive","ordinary-bookmark","wrong-packet-candidate-index"].includes(mode)?0:1,mode);
  assert.equal(inserted,["packet-success","internal-goback","heading-text-once"].includes(mode)||metadataFault||paraIdFault?100:mode==="partial-authority"?50:externalYield||mode==="wrong-packet-readback-text"?1:literalMode||mode==="heading-text-invalid"?99:0,mode);
  if(headingMode){assert.ok(headingRangeReads.length>=100);assert.ok(headingRangeReads.every(r=>r.gets<=1));}
  assert.equal(packetReadbacks.length, inserted);
  assert.ok(packetReadbacks.every(r => r.collectionGets === 1 && r.countGets === 1 && r.textGets === 1));
  if (mode === "packet-success") assert.equal(finalParses, 1);
  if(literalMode)assert.equal(literalCalls,applicationOnly?0:99);
});


// Strict short-document fixture for the real 30321 inherited-zero failure:
// live scalar 0 setters are ignored, detached own-format assignment works.
function zeroStyleSpacingFixture(mode="existing"){
  const W="http://schemas.openxmlformats.org/wordprocessingml/2006/main";
  const P="http://schemas.microsoft.com/office/2006/xmlPackage";
  const el=(namespaceURI,localName,attrs={},childNodes=[])=>({nodeType:1,namespaceURI,localName,childNodes,
    attributes:Object.entries(attrs).map(([localName,value])=>({namespaceURI,localName,value})),
    getAttributeNS:(ns,key)=>ns===namespaceURI&&Object.hasOwn(attrs,key)?attrs[key]:null});
  const w=(...args)=>el(W,...args), p=(...args)=>el(P,...args);
  const text=value=>({nodeType:3,nodeValue:JSON.stringify(value)});
  class Parser{
    parseFromString(xml){
      const x=JSON.parse(xml);
      const style=(id,name,spacing,tab,alignment)=>w("style",{type:"paragraph",styleId:id},[
        w("name",{val:name}),w("pPr",{},[
          w("spacing",spacing),w("tabs",{},[w("tab",{pos:tab})]),w("jc",{val:String(alignment)})])]);
      return {documentElement:p("package",{},[
        p("part",{name:"/word/document.xml"},[p("xmlData",{},[w("document",{},[w("body",{},[text(x.body)])])])]),
        p("part",{name:"/word/styles.xml"},[p("xmlData",{},[w("styles",{},[
          style("1","Normal",{before:"100",after:"200"},"1100",0),
          ...(x.exists?[style("164","Docxtool Title",x.spacing,x.tab,x.alignment)]:[])])])]),
        p("part",{name:"/word/footer1.xml"},[p("xmlData",{},[w("ftr",{},[text("dirty-footer")])])])])};
    }
  }
  const f=asyncFixture({texts:["甲乙","丙丁"],parser:Parser}),name="Docxtool Title";
  const normal=f.styles.get(-1), fields=["LineUnitBefore","SpaceBefore","LineUnitAfter","SpaceAfter"];
  let values={SpaceBefore:5,LineUnitBefore:0,SpaceAfter:10,LineUnitAfter:0,Alignment:0};
  let spacing={line:"480",lineRule:"exact"}, tab="1100", assignments=0, clones=0, bag;
  if(mode==="already-correct"){values.SpaceBefore=values.SpaceAfter=0;spacing={...spacing,before:"0",after:"0"};}
  const cloneApp=()=>f.doc.Application;
  function cloneFrom(target){
    clones++;
    if(mode==="alias")return bag;
    if(mode==="opaque-alias")return new Proxy({...target,Application:cloneApp()},{set(o,k,v){o[k]=v;target[k]=v;return true;}});
    if(mode==="unsupported")return undefined;
    if(mode==="wrong-owner")return {...target,Application:{ActiveDocument:{FullName:"foreign.docx"}}};
    return {...target,Application:cloneApp()};
  }
  function nativeBag(target){
    return new Proxy(target,{get(o,k){if(k==="Duplicate")return cloneFrom(o);return o[k];},
      set(o,k,v){if(!fields.includes(k)||v!==0)o[k]=v;return true;}});
  }
  function makeTitle(){
    const title={NameLocal:name,BuiltIn:0,Type:1,Font:{},BaseStyle:normal};
    bag=nativeBag(values);
    Object.defineProperty(title,"ParagraphFormat",{
      get:()=>bag,
      set(copy){
        assignments++;
        values=Object.fromEntries(Object.keys(values).map(k=>[k,copy[k]]));
        if(mode!=="wrong-xml"){
          if(values.SpaceBefore===0&&values.LineUnitBefore===0)spacing={...spacing,before:"0",beforeLines:"0"};
          if(values.SpaceAfter===0&&values.LineUnitAfter===0)spacing={...spacing,after:"0",afterLines:"0"};
        }
        if(mode==="unplanned")tab="9999";
        bag=nativeBag(values);
        if(mode==="throw")throw Error("mutated then failed");
      }
    });
    return title;
  }
  const isNew=mode==="new", title=makeTitle();
  f.styles.set(name,title);
  if(isNew)f.styles.delete(name);
  const oldAdd=f.doc.Styles.Add;
  f.doc.Styles.Add=(key,type)=>{
    if(key!==name)return oldAdd(key,type);
    f.styles.set(key,title);return title;
  };
  f.doc.Application.Build=mode==="unknown"?"12.1.0.30200":"12.1.0.30321";
  f.doc.Application.ActiveDocument=f.doc;
  f.opts.plan.styles=[{style_id:"DCT-Title",name,source_exists:!isNew,source_name:isNew?null:name,
    ...(isNew?{create_native:true}:{}),based_on:"Normal",
    format:{Alignment:1,...(mode==="partial"?{SpaceAfter:0}:mode==="only-after"?
      {SpaceAfter:0,LineUnitAfter:0}:Object.fromEntries(fields.map(k=>[k,0])))},
    font:{},gallery:{}}];
  Object.assign(f.opts.plan.paragraphs[0],{style_id:"DCT-Title",style_name:name});
  f.opts.refreshParagraphs=false;f.opts.animation=undefined;f.opts.documentBatch=true;
  f.opts.batchFontReadback=false;f.opts.writeFastPath=false;
  Object.defineProperty(f.doc,"WordOpenXML",{get:()=>JSON.stringify({body:f.state(),exists:f.styles.has(name),
    spacing,tab,alignment:values.Alignment,styleValues:values})});
  const initial={values:{...values},spacing:{...spacing},tab,object:values,bag};
  const undo=f.doc.Undo;
  f.doc.Undo=n=>{const ok=undo(n);Object.assign(initial.object,initial.values);values=initial.object;
    spacing={...initial.spacing};tab=initial.tab;bag=initial.bag;return ok;};
  const close=f.doc.Application.UndoRecord.EndCustomRecord;
  f.doc.Application.UndoRecord.EndCustomRecord=()=>{
    close();if(mode==="final-zero-lost"&&assignments)delete spacing.afterLines,delete spacing.after;
  };
  const notes=[];f.opts.onCheckpoint=e=>notes.push(e);
  f.opts.plan.document_revision=hash(f.doc.WordOpenXML);
  return {...f,notes,counts:()=>({assignments,clones}),values:()=>values};
}
for(const mode of ["existing","new","only-after","already-correct","unknown","partial","alias","opaque-alias","unsupported",
  "wrong-owner","throw","unplanned","wrong-xml","final-zero-lost"])
test("native style zero spacing "+mode,async()=>{
  const f=zeroStyleSpacingFixture(mode),before=f.doc.WordOpenXML;
  if(["existing","new","only-after","already-correct"].includes(mode)){
    assert.ok((await f.run()).applied);
    assert.equal(f.values().SpaceBefore,mode==="only-after"?5:0);
    assert.equal(f.values().SpaceAfter,0);
    assert.equal(f.counts().assignments,mode==="already-correct"?0:1);
    assert.equal(f.counts().clones,mode==="already-correct"?0:1);
    assert.equal(f.notes.filter(n=>n.checkpoint==="native_style_zero_spacing_repaired").length,
      mode==="already-correct"?0:1);
    assert.ok(f.doc.Undo(1));
  }else{
    await assert.rejects(f.run(),e=>e.rolledBack&&!e.recoveryRequired&&
      /WPS_NATIVE_(READBACK_MISMATCH|PRESERVATION_MISMATCH|HOST_FAILURE|PROPERTY_UNAVAILABLE)/.test(e.message),mode);
    if(["unknown","partial"].includes(mode))assert.equal(f.counts().clones,0);
    if(["alias","opaque-alias","unsupported","wrong-owner","unknown","partial"].includes(mode))
      assert.equal(f.counts().assignments,0);
  }
  assert.equal(f.doc.WordOpenXML,before);
  assert.equal(f.labels.length,1);
  assert.equal(f.events.filter(e=>e==="undo-ours").length,1);
  assert.equal(f.model.callCount,0);
});

// Private candidate cases: serialized docGrid/part equality deliberately does
// not prove hidden native drawing origins or active grid count caches.
function rollbackGridWitnessFixture({ sourceMode=0, fault="", clean=true, targetMode=1 }={}) {
  const f=fixture(["ordinary body"]), doc=f.doc, page=f.page, normal=f.styles.get(-1), model=f.model;
  model.saved=clean;
  const nativeSource={LayoutMode:sourceMode,CharsLine:[1,3].includes(sourceMode)?40:undefined,
    LinesPage:sourceMode?35:undefined};
  const nativePage={...nativeSource};
  const drawingSource={GridDistanceHorizontal:9,GridDistanceVertical:8,
    GridSpaceBetweenHorizontalLines:1,GridSpaceBetweenVerticalLines:1,GridOriginHorizontal:15,
    GridOriginVertical:20,GridOriginFromMargin:true,SnapToGrid:true};
  const drawing={...drawingSource}, readAfterUndo=[];
  let postUndo=false, undoCount=0, recording=false, recordName="", faultFired=false, size=12;
  let serial={type:sourceMode,pitch:360,charSpace:0};
  const originalSerial={...serial};
  Object.assign(page,{PageHeight:841.9,TopMargin:104.9,BottomMargin:99.2});
  const target={layout_mode:targetMode};
  if(targetMode)Object.assign(target,{lines:22,line_pitch:560});
  if([1,3].includes(targetMode))Object.assign(target,{chars:28,char_space:-842});
  const afterRead=key=>{
    if(!postUndo)return;
    readAfterUndo.push(key);
    if(key==="normal.Size"&&!faultFired&&fault==="getter-xml"){
      model.rev="unplanned metadata from a verification getter";faultFired=true;
    }
    if(key==="normal.Size"&&!faultFired&&fault==="getter-saved"){
      model.saved=false;faultFired=true;
    }
    if(key==="GridOriginHorizontal"&&!faultFired&&fault==="grid-getter-xml"){
      model.rev="native grid getter materialized settings";faultFired=true;
    }
  };
  for(const key of Object.keys(nativePage))Object.defineProperty(page,key,{configurable:true,enumerable:true,
    get(){afterRead(key);return nativePage[key];},
    set(value){
      assert.equal(postUndo,false,"no native grid setter after Undo");
      nativePage[key]=value;
      if(key==="LayoutMode")serial.type=value;
      if(key==="CharsLine"){serial.charSpace=-842;drawing.GridSpaceBetweenHorizontalLines=2;}
      if(key==="LinesPage"){serial.pitch=Math.round((page.PageHeight-page.TopMargin-page.BottomMargin)*20/value);
        drawing.GridDistanceVertical=14;}
    }});
  for(const key of Object.keys(drawing))Object.defineProperty(doc,key,{configurable:true,
    get(){
      afterRead(key);
      if(postUndo&&key==="GridOriginVertical"&&fault==="grid-unknown")return undefined;
      if(postUndo&&key==="GridOriginHorizontal"&&fault==="grid-throw")throw new Error("unavailable private getter");
      if(postUndo&&key==="GridOriginHorizontal"&&fault==="grid-immediate-only"&&
         readAfterUndo.filter(v=>v===key).length===1)return 30;
      return drawing[key];
    },
    set(value){assert.equal(postUndo,false,"no drawing grid setter after Undo");drawing[key]=value;}});
  Object.defineProperty(normal.Font,"Size",{configurable:true,enumerable:true,
    get(){afterRead("normal.Size");return size;},
    set(value){assert.equal(postUndo,false,"no ordinary property setter after Undo");size=value;}});
  Object.defineProperty(doc,"WordOpenXML",{configurable:true,get(){
    return JSON.stringify([model.userEdit,model.rev,size,serial])+
      '<pkg:part pkg:name="/word/document.xml"><w:docGrid'+
      (serial.type? ' w:type="'+["default","linesAndChars","lines","snapToChars"][serial.type]+'"':'')+
      ' w:linePitch="'+serial.pitch+'" w:charSpace="'+serial.charSpace+'"/></pkg:part>';
  }});
  doc.Application={UndoRecord:{
    get IsRecordingCustomRecord(){return recording;},get CustomRecordLevel(){return Number(recording);},
    get CustomRecordName(){return recordName;},
    StartCustomRecord(label){assert.equal(recording,false);recording=true;recordName=label;f.events.push("record-start");},
    EndCustomRecord(){assert.equal(recording,true);recording=false;recordName="";f.events.push("record-end");}
  }};
  doc.Undo=count=>{
    assert.equal(count,1);assert.equal(recording,false);undoCount++;
    assert.equal(undoCount,1,"never a second Undo");
    Object.assign(nativePage,nativeSource);Object.assign(drawing,drawingSource);serial={...originalSerial};
    size=12;postUndo=true;
    if(fault==="origin")drawing.GridOriginHorizontal=79.4;
    if(fault==="active-chars")nativePage.CharsLine=41;
    if(fault==="active-lines")nativePage.LinesPage=36;
    if(fault==="source-mode")nativePage.LayoutMode=3;
    if(fault==="inactive-chars")nativePage.CharsLine=9999999;
    if(fault==="inactive-lines")nativePage.LinesPage=9999999;
    if(fault==="stable-dirty"||fault==="getter-saved")model.saved=fault==="stable-dirty"?false:true;
    if(fault==="dirty-became-clean")model.saved=true;
    return true;
  };
  Object.assign(f.opts.plan,{paragraphs:[],styles:[{style_id:"Normal",name:"Normal",source_exists:true,
    based_on:null,font:{Size:16},format:{},gallery:{}}],sections:[{section_index:0,format:{},text_grid:target}],
    document_revision:hash(doc.WordOpenXML)});
  f.opts.saveToDisk=false;
  f.opts.verifyStructure=()=>false; // independent late fault forces the owned Undo
  const before=doc.WordOpenXML, notes=[];
  f.opts.onCheckpoint=e=>notes.push({...e});
  return {...f,readAfterUndo,before,notes,get undoCount(){return undoCount;}};
}

test("rollback native grid: identical serialized content cannot prove stale origin, missing or throwing getters",async()=>{
  for(const fault of ["origin","grid-unknown","grid-throw","grid-immediate-only"]){
    const f=rollbackGridWitnessFixture({fault});
    await assert.rejects(apply(f.opts), e=>{
      assert.equal(e.message,"WPS_NATIVE_RECOVERY_REQUIRED");
      assert.equal(e.recoveryRequired,true);
      assert.equal(e.rolledBack,false);
      assert.equal(e.nativeEvidence.failure_reason,"WPS_NATIVE_PRESERVATION_MISMATCH");
      assert.equal(e.nativeEvidence.rollback_snapshot_matches,true);
      assert.equal(e.nativeEvidence.rollback_standard_property_readback_matches,true);
      assert.equal(e.nativeEvidence.rollback_text_grid_readback_matches,true);
      assert.equal(e.nativeEvidence.rollback_drawing_grid_readback_matches,false);
      assert.equal(e.nativeEvidence.rollback_property_readback_matches,false);
      assert.equal(e.nativeEvidence.rollback_drawing_grid_failed_property,
        fault==="grid-unknown"?"GridOriginVertical":"GridOriginHorizontal");
      return true;
    });
    assert.equal(f.doc.WordOpenXML,f.before);
    assert.equal(f.undoCount,1);
    assert.equal(f.model.callCount,0);
    assert.ok(f.notes.some(n=>n.checkpoint==="rollback_unconfirmed"&&n.rollback_drawing_grid_readback_matches===false));
  }
});

test("rollback native grid: verify actual source mode and only its active axes",async()=>{
  for(const [sourceMode,fault,key] of [[1,"active-chars","CharsLine"],[2,"active-lines","LinesPage"],[3,"active-lines","LinesPage"],[0,"source-mode","LayoutMode"]]){
    const f=rollbackGridWitnessFixture({sourceMode,fault});
    await assert.rejects(apply(f.opts),e=>e.recoveryRequired&&!e.rolledBack&&
      e.nativeEvidence.rollback_snapshot_matches===true&&
      e.nativeEvidence.rollback_drawing_grid_readback_matches===true&&
      e.nativeEvidence.rollback_text_grid_readback_matches===false&&
      e.nativeEvidence.rollback_text_grid_failed_property===key);
    assert.equal(f.undoCount,1);
  }
  for(const [sourceMode,fault] of [[0,"inactive-chars"],[0,"inactive-lines"],[2,"inactive-chars"]]){
    const f=rollbackGridWitnessFixture({sourceMode,fault,targetMode:0});
    await assert.rejects(apply(f.opts),e=>e.rolledBack&&!e.recoveryRequired&&
      e.nativeEvidence.rollback_drawing_grid_readback_matches===true&&
      e.nativeEvidence.rollback_text_grid_readback_matches===true&&
      e.nativeEvidence.rollback_property_readback_matches===true);
    assert.equal(f.readAfterUndo.includes("CharsLine"),false);
    assert.equal(f.readAfterUndo.includes("LinesPage"),sourceMode!==0);
    assert.equal(f.undoCount,1);
  }
});

test("rollback native grid: clean source, original grid enabled or disabled, complete receipt",async()=>{
  for(const sourceMode of [0,1,2,3]){
    const f=rollbackGridWitnessFixture({sourceMode,targetMode:0});
    await assert.rejects(apply(f.opts), e=>e.message==="WPS_NATIVE_PRESERVATION_MISMATCH"&&e.rolledBack&&
      e.nativeEvidence.rollback_snapshot_matches===true&&e.nativeEvidence.rollback_saved_matches===true&&
      e.nativeEvidence.rollback_saved_state_stable===true&&e.nativeEvidence.rollback_standard_property_readback_matches===true&&
      e.nativeEvidence.rollback_drawing_grid_readback_matches===true&&e.nativeEvidence.rollback_text_grid_readback_matches===true);
    assert.equal(f.undoCount,1);
    assert.equal(f.doc.WordOpenXML,f.before);
    assert.equal(f.model.callCount,0);
    assert.ok(f.notes.some(n=>n.checkpoint==="rollback_passed"&&n.rollback_text_grid_readback_matches===true));
  }
});

test("rollback native grid: fresh post-getter snapshot and Saved state must still match",async()=>{
  for(const fault of ["getter-xml","grid-getter-xml","getter-saved","dirty-became-clean"]){
    const f=rollbackGridWitnessFixture({fault,clean:fault!=="dirty-became-clean"});
    await assert.rejects(apply(f.opts),e=>{
      assert.equal(e.message,"WPS_NATIVE_RECOVERY_REQUIRED");
      assert.equal(e.recoveryRequired,true);
      assert.equal(e.rolledBack,false);
      assert.equal(e.nativeEvidence.rollback_property_readback_matches,true);
      if(fault.includes("xml"))assert.equal(e.nativeEvidence.rollback_snapshot_matches,false);
      else {
        assert.equal(e.nativeEvidence.rollback_snapshot_matches,true);
        assert.equal(e.nativeEvidence.rollback_saved_matches,false);
        if(fault==="getter-saved")assert.equal(e.nativeEvidence.rollback_saved_state_stable,false);
      }
      return true;
    });
    assert.equal(f.undoCount,1);
  }
  const f=rollbackGridWitnessFixture({fault:"stable-dirty"});
  await assert.rejects(apply(f.opts),e=>e.rolledBack&&!e.recoveryRequired&&
    e.nativeEvidence.rollback_snapshot_matches===true&&
    e.nativeEvidence.rollback_saved_matches===false&&e.nativeEvidence.rollback_saved_state_stable===true);
  assert.equal(f.undoCount,1);
});

test("rollback without a text-grid plan must not acquire drawing-grid readback APIs",async()=>{
  const f=pageBoxApplyFixture();f.opts.saveToDisk=false;f.opts.verifyStructure=()=>false;
  for(const key of ["GridOriginHorizontal","GridSpaceBetweenHorizontalLines"])
    Object.defineProperty(f.doc,key,{get(){assert.fail("unscoped drawing getter");}});
  const before=f.doc.WordOpenXML;
  await assert.rejects(apply(f.opts),e=>e.rolledBack&&!e.recoveryRequired&&
    e.nativeEvidence.rollback_property_readback_matches===true&&
    !Object.hasOwn(e.nativeEvidence,"rollback_drawing_grid_readback_matches"));
  assert.equal(f.doc.WordOpenXML,before);
  assert.equal(f.events.filter(e=>e==="undo").length,1);
});

// Source native/XML and current-stage Underline witnesses share the existing
// physical row/Undo plan. A one-glyph wrong write must never be authenticated
// by the previously captured source evidence.
for(const mode of ["mixed-packet","capability-off","source-getter-disagrees","stage-getter-unavailable",
    "stage-new-mixed","stage-unowned-edit","stage-unknown-unowned-edit","source-unowned-edit","packet-fault","unproved-build",
    "source-paraid-unavailable","source-story-unavailable","stage-story-unavailable","stage-record-unavailable","stage-record-level-unavailable","stage-record-empty","stage-record-foreign","font-options-off"])test(`local mixed Underline packet exact binding: ${mode}`,async()=>{
  const texts=Array(100).fill("ABCD"),f=documentFixture(texts,"plain",directFixtureDom());
  let inserted=0,compiled=0,sourceNative=0,stageNative=0,locale=1033,changed=false;
  const normal=f.styles.get(-1);
  Object.defineProperty(normal,"LanguageIDFarEast",{get:()=>locale,set:v=>{
    locale=v;
    if(mode==="stage-new-mixed"&&v===2052&&!changed){changed=true;f.fonts.get(1).Underline=1;}
  }});
  f.opts.plan.normal_language={source_locale:"en-US",source_lcid:1033,target_locale:"zh-CN",target_lcid:2052};
  f.opts.animation=undefined;f.opts.batchFontReadback=true;f.opts.writeFastPath=false;f.opts.mixedUnderlinePackets=mode!=="capability-off";
  f.opts.packetAuthorizedRows=[0];
  f.doc.Application.Build=mode==="unproved-build"?"12.1.0.99999":"12.1.0.30321";
  f.doc.Application.Options={ApplyFarEastFontsToAscii:true,ConvertHighAnsiToFarEast:mode!=="font-options-off"};
  f.doc.TrackRevisions=0;
  for(const key of ["Tables","InlineShapes","Lists","Bookmarks","Comments","Fields","Revisions","ContentControls"])f.doc[key]=coll([]);
  const rec=f.doc.Application.UndoRecord,nameGet=Object.getOwnPropertyDescriptor(rec,"CustomRecordName").get,
    levelGet=Object.getOwnPropertyDescriptor(rec,"CustomRecordLevel").get;
  Object.defineProperty(rec,"CustomRecordName",{get(){
    if(rec.IsRecordingCustomRecord&&!changed&&["stage-record-unavailable","stage-record-empty","stage-record-foreign"].includes(mode)){
      changed=true;return mode==="stage-record-unavailable"?undefined:mode==="stage-record-empty"?"":"outside record";
    }
    return nameGet.call(rec);
  }});
  Object.defineProperty(rec,"CustomRecordLevel",{get(){
    if(rec.IsRecordingCustomRecord&&!changed&&mode==="stage-record-level-unavailable"){changed=true;return null;}
    return levelGet.call(rec);
  }});
  for(let i=0;i<f.paragraphs.length;i++){
    const p=f.paragraphs[i],range=Object.getOwnPropertyDescriptor(p,"Range").get;
    Object.defineProperty(p,"ParaID",{get(){if(i===0&&locale===1033&&mode==="source-paraid-unavailable")throw Error("unsupported ParaID");return i+1;}});
    Object.defineProperty(p,"Range",{get:()=>({...range.call(p),StoryType:i===0&&locale===1033&&mode==="source-story-unavailable"?undefined:1})});
    f.body[i].format={Alignment:1};f.body[i].runs[0].font={Size:16,Bold:true,Underline:0};
  }
  for(const font of f.fonts.values()){font.Size=12;font.Bold=false;font.Underline=0;}
  f.fonts.get(2).Underline=f.fonts.get(3).Underline=1;
  const xml=()=>JSON.stringify({locale,rows:texts.map((str,i)=>Array.from(str,(c,j)=>{
    const font=f.fonts.get(i*5+j);return [c,font.Size,null,{val:font.Underline===0?"none":"single"}];
  })),paragraphProps:f.paragraphs.map(p=>[["jc",{val:String(p.Range.ParagraphFormat.Alignment)}]]),
  styleProps:[],paraIds:texts.map((_,i)=>(i+1).toString(16).padStart(8,"0").toUpperCase()),userEdit:f.model.userEdit||""});
  Object.defineProperty(f.doc,"WordOpenXML",{get:xml});
  // The shared fixture restores all paragraph and Font values; this test's
  // additional document-wide locale must be restored by that same Undo call.
  let undo=f.doc.Undo;Object.defineProperty(f.doc,"Undo",{get:()=>undo,set:fn=>{undo=count=>{const ok=fn(count);locale=1033;return ok;};}});
  const range=f.doc.Range.bind(f.doc);
  f.doc.Range=(start,end)=>{
    const result=range(start,end);
    if(result.Text.includes("\r"))return result;
    result.StoryType=1;result.WordOpenXML="<mark-free/>";
    if(mode==="stage-story-unavailable"&&locale===2052&&rec.IsRecordingCustomRecord&&end<=4&&!changed){changed=true;result.StoryType=undefined;}
    const bag=result.Font;
    result.Font=new Proxy(bag,{get(obj,key){
      if(key==="Underline"&&start>=0&&end<=4){
        if(locale===1033&&!f.doc.Application.UndoRecord.IsRecordingCustomRecord){
          sourceNative++;
          if(mode==="source-getter-disagrees"&&start===2&&end===4&&!changed){changed=true;return 0;}
          if(mode==="source-unowned-edit"&&!changed){changed=true;f.model.userEdit="outside source read";}
        }else if(locale===2052&&f.doc.Application.UndoRecord.IsRecordingCustomRecord){
          stageNative++;
          if(mode==="stage-getter-unavailable"&&!changed){changed=true;return undefined;}
          if(["stage-unowned-edit","stage-unknown-unowned-edit"].includes(mode)&&!changed){changed=true;f.model.userEdit="outside stage read";if(mode==="stage-unknown-unowned-edit")return undefined;}
        }
      }
      return obj[key];
    },set(obj,key,value){obj[key]=value;return true;}});
    result.InsertXML=packet=>{
      const spec=JSON.parse(packet);assert.equal(spec.start,start);assert.equal(spec.end,end);
      for(let at=start;at<end;at++){const font=f.fonts.get(at);font.Size=16;font.Bold=true;font.Underline=0;}
      if(mode==="packet-fault")f.fonts.get(end-1).Underline=1;
      inserted++;
    };
    return result;
  };
  f.opts.compilePackets=async({rows,stage,wordOpenXml,templateXml})=>{
    assert.equal(wordOpenXml,xml());assert.equal(templateXml,"<mark-free/>");assert.equal(stage,"body_base");
    compiled++;assert.equal(rows.length,1);assert.equal(rows[0].source_index,0);assert.equal(rows[0].para_id,"00000001");
    return [{index:0,host_paragraph_index:0,para_id:"00000001",xml:JSON.stringify({start:0,end:4})}];
  };
  const before=xml();
  if(mode==="packet-fault"){
    await assert.rejects(f.run(),e=>e.message==="WPS_NATIVE_READBACK_MISMATCH"&&e.rolledBack);
    assert.equal(inserted,1);assert.equal(f.events.filter(e=>e==="undo-ours").length,1);assert.equal(xml(),before);
  }else if(mode==="source-unowned-edit"){
    await assert.rejects(f.run(),/WPS_NATIVE_DOCUMENT_CHANGED/);assert.equal(inserted,0);assert.equal(compiled,0);assert.equal(f.events.filter(e=>e==="undo-ours").length,0);
  }else if(["stage-unowned-edit","stage-unknown-unowned-edit","stage-record-foreign"].includes(mode)){
    await assert.rejects(f.run(),e=>e.recoveryRequired&&e.nativeEvidence.ownership_lost);
    assert.equal(inserted,0);assert.equal(f.events.filter(e=>e==="undo-ours").length,0);
    if(mode!=="stage-record-foreign")assert.equal(f.model.userEdit,"outside stage read");
    if(mode==="stage-unknown-unowned-edit")assert.equal(compiled,0);
  }else{
    assert.equal((await f.run()).applied,true,mode);
    assert.equal(inserted,mode==="mixed-packet"?1:0,mode);assert.equal(compiled,inserted,mode);
    for(const font of f.fonts.values()){assert.equal(font.Size,16);assert.equal(font.Underline,0);}
    assert.equal(f.doc.Undo(1),true);assert.equal(xml(),before);
  }
  if(mode==="mixed-packet"){assert.ok(sourceNative>=2);assert.ok(stageNative>=2);}
});



// Full writer transaction regression for the ordinary preserved-packet final
// proof. The deterministic DOM/COM fixture is not a WPS performance witness.
function ordinaryPreservedPacketFixture(mode) {
  const W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main";
  const element = (localName, val) => ({
    nodeType:1, namespaceURI:W, localName, childNodes:[],
    attributes:[{namespaceURI:W,localName:"val",value:val}],
    getAttributeNS:(ns,key)=>ns===W&&key==="val"?val:null,
  });
  const BaseParser = directFixtureDom();
  class Parser extends BaseParser {
    parseFromString(xml) {
      const state=JSON.parse(xml), result=super.parseFromString(xml);
      const body=result.documentElement.childNodes[0].childNodes[0].childNodes[0].childNodes[0];
      for (const [i,p] of body.childNodes.entries()) {
        const runs=p.childNodes.filter(x=>x.localName==="r");
        for (const [j,r] of runs.entries()) {
          const font=state.fonts[i][j],pr=r.childNodes[0];
          pr.childNodes.push(element("b",font.Bold?"1":"0"));
          if (font.Italic!==null) pr.childNodes.push(element("i",font.Italic?"1":"0"));
        }
      }
      if(state.styleBi){
        const styles=result.documentElement.childNodes[1].childNodes[0].childNodes[0];
        const style=styles.childNodes[0];
        style.childNodes.push({nodeType:1,namespaceURI:W,localName:"rPr",attributes:[],
          childNodes:[element("szCs","24"),element("bCs","1")],getAttributeNS:()=>null});
      }
      return result;
    }
  }
  const texts=Array(100).fill("\u7532\u4e59"), f=documentFixture(texts,"plain",Parser);
  const receiptModes=["server-match","server-conflict","server-conflict-fault","server-missing"];
  const needsReceipt=receiptModes.includes(mode), styleBi=mode==="inherited";
  let final=false, readback=false, compileXml, structureXml, compiled=0, inserted=0, undoCount=0;
  const finalReads=[], serverChecks=[], packetChanges=[];
  Object.assign(f.opts,{animation:undefined, batchFontReadback:true, writeFastPath:false, packetAuthorizedRows:[0]});
  f.doc.Application.Build="12.1.0.30321";
  f.doc.Application.Options={ApplyFarEastFontsToAscii:true,ConvertHighAnsiToFarEast:true};
  for(const k of ["Tables","InlineShapes","Lists","Bookmarks","Comments","Fields","Revisions","ContentControls"]) f.doc[k]=coll([]);
  f.doc.TrackRevisions=0;
  for(const [i,p] of f.paragraphs.entries()) {
    p.ParaID=i+1;
    f.body[i].format={Alignment:1};
    f.body[i].runs[0].font=i===0?{Size:16,Bold:true,Italic:false,Color:0,Underline:0,...(styleBi?{SizeBi:12,BoldBi:true}:{})}:{Size:12};
    for(let j=0;j<2;j++) Object.assign(f.fonts.get(i*3+j),{
      Size:12,Bold:true,Italic:mode==="changed"&&i===0,Color:255,Underline:0,...(styleBi?{SizeBi:12,BoldBi:true}:{}),
    });
  }
  if(needsReceipt) f.body.at(-1).verify_source_layout=true;
  const rgb=value=>[value&255,(value>>8)&255,(value>>16)&255]
    .map(n=>n.toString(16).padStart(2,"0")).join("");
  const xml=()=>JSON.stringify({
    ...(styleBi?{styleProps:[],styleBi:true}:{}),
    rows:texts.map((t,i)=>Array.from(t,(ch,j)=>{
      const font=f.fonts.get(i*3+j);
      return [ch,font.Size,{val:rgb(font.Color)},{val:font.Underline===0?"none":"single"}];
    })),
    fonts:texts.map((t,i)=>Array.from(t,(_ch,j)=>{
      const font=f.fonts.get(i*3+j);
      return {
        Bold:final&&i===0&&mode==="server-conflict-fault"?true:font.Bold,
        Italic:final&&i===0&&mode==="unknown"?null:font.Italic,
      };
    })),
    paragraphProps:f.paragraphs.map(p=>[["jc",{val:p.Range.ParagraphFormat.Alignment===1?"center":"left"}]]),
    paraIds:f.paragraphs.map(p=>p.ParaID.toString(16).padStart(8,"0").toUpperCase()),
  });
  Object.defineProperty(f.doc,"WordOpenXML",{get:xml});
  const before=xml(), originalText=f.doc.Content.Text;
  const originalIds=f.paragraphs.map(p=>p.ParaID);
  const range=f.doc.Range.bind(f.doc);
  f.doc.Range=(start,end)=>{
    const r=range(start,end);
    if(!r.Text.includes("\r")) {
      r.Font=new Proxy(r.Font,{
        get(t,key){
          if(readback&&start<2&&["Size","Bold","Italic","Color","Underline","SizeBi","BoldBi"].includes(key)) finalReads.push([key,start,end]);
          const value=t[key];
          // The real 30321 fault: a mixed broad Underline getter falsely reports none.
          return mode==="late-underline"&&key==="Underline"&&value===9999999?0:value;
        },
        set(t,key,value){t[key]=value;return true;},
      });
      r.WordOpenXML="<mark-free/>";
      r.InsertXML=fragment=>{
        assert.equal(f.doc.Application.UndoRecord.IsRecordingCustomRecord,true);
        const spec=JSON.parse(fragment);
        assert.deepEqual([start,end],[0,2]);
        assert.equal(spec.text,texts[0]);
        for(const span of spec.spans) {
          for (const [key,value] of Object.entries(span.change)) {
            packetChanges.push(key);
            for(let at=start+span.start;at<start+span.end;at++) f.fonts.get(at)[key]=value;
          }
        }
        inserted++;
      };
    }
    return r;
  };
  f.opts.compilePackets=async({rows,stage,wordOpenXml,templateXml})=>{
    compiled++;
    assert.equal(stage,"body_base");
    assert.equal(wordOpenXml,xml());
    assert.equal(templateXml,"<mark-free/>");
    assert.equal(rows.length,1);
    const row=rows[0];
    assert.deepEqual([row.source_index,row.host_paragraph_index,row.para_id],[0,0,"00000001"]);
    assert.equal(row.text,texts[0]);
    compileXml=wordOpenXml;
    return [{index:0,host_paragraph_index:0,para_id:row.para_id,xml:JSON.stringify(row)}];
  };
  const record=f.doc.Application.UndoRecord, endRecord=record.EndCustomRecord;
  record.EndCustomRecord=()=>{
    endRecord();
    final=true;
    if(mode==="late-italic")f.fonts.get(1).Italic=true;
    if(mode==="late-underline")f.fonts.get(1).Underline=1;
    if(mode==="server-conflict-fault")for(let i=0;i<2;i++)f.fonts.get(i).Bold=false;
  };
  if(needsReceipt) f.opts.verifyStructure=async({wordOpenXml,packetLiteralRows,packetEffectiveBuild})=>{
    assert.equal(final,true);
    assert.equal(wordOpenXml,xml());
    assert.notEqual(wordOpenXml,compileXml);
    assert.equal(packetEffectiveBuild,"12.1.0.30321");
    assert.equal(packetLiteralRows.length,1);
    const row=packetLiteralRows[0];
    assert.deepEqual([row.source_index,row.para_id,row.text],[0,"00000001",texts[0]]);
    assert.equal(row.checks.length,1);
    assert.deepEqual([row.checks[0].key,row.checks[0].expected],["Bold",true]);
    serverChecks.push(...row.checks);
    structureXml=wordOpenXml;
    return {verified:true,packetLiteralValues:mode==="server-missing"?{}:{[row.checks[0].id]:mode==="server-match"}};
  };
  const note=f.opts.onCheckpoint;
  f.opts.onCheckpoint=e=>{
    note(e);
    if(e.checkpoint==="native_format_readback_started")readback=true;
  };
  const run=async()=>{
    // documentFixture captures the entire original state and installs one Undo.
    // Wrap that installation before the first packet compiler call.
    const compile=f.opts.compilePackets;
    f.opts.compilePackets=(request)=>{
      if(compiled===0){
        const undo=f.doc.Undo;
        f.doc.Undo=count=>{undoCount++;final=readback=false;return undo(count);};
      }
      return compile(request);
    };
    return f.run();
  };
  return {...f,before,xml,originalText,originalIds,run,finalReads,serverChecks,packetChanges,
    get compiled(){return compiled;},get inserted(){return inserted;},get undoCount(){return undoCount;},
    get compileXml(){return compileXml;},get structureXml(){return structureXml;}};
}
for(const mode of ["preserved","inherited","changed","unknown","server-match","server-missing","server-conflict",
                   "late-italic","late-underline","server-conflict-fault"]) {
  test("ordinary preserved packet: independent final transaction "+mode,async()=>{
    const f=ordinaryPreservedPacketFixture(mode);
    const fault=["late-italic","late-underline","server-conflict-fault"].includes(mode);
    if(fault){
      await assert.rejects(f.run(),e=>e.rolledBack&&!e.recoveryRequired&&
        ["WPS_NATIVE_READBACK_MISMATCH","WPS_NATIVE_PROPERTY_UNAVAILABLE"].includes(e.message)&&
        e.nativeEvidence.property_name===({"late-italic":"Italic","late-underline":"Underline","server-conflict-fault":"Bold"})[mode]);
      assert.equal(f.notes.some(e=>e.checkpoint==="live_readback_passed"),false);
    }else{
      assert.equal((await f.run()).applied,true);
      const proof=f.notes.find(e=>e.checkpoint==="live_readback_passed");
      assert.ok(proof.xml_readback_property_count>0);
      assert.equal(proof.xml_readback_property_count+proof.native_readback_property_count,proof.property_op_count);
      assert.notEqual(f.xml(),f.compileXml);
      if(mode==="server-conflict")assert.ok(proof.xml_readback_disagreement_count>=1);
      assert.equal(f.undoCount,0);
      assert.equal(f.doc.Undo(1),true);
    }
    assert.deepEqual([f.compiled,f.inserted,f.undoCount],[1,1,1]);
    assert.deepEqual([...f.packetChanges].sort(),mode==="changed"?["Color","Italic","Size"]:["Color","Size"]);
    assert.equal(f.model.callCount,0);
    assert.equal(f.xml(),f.before);
    assert.equal(f.doc.Content.Text,f.originalText);
    assert.deepEqual(f.paragraphs.map(p=>p.ParaID),f.originalIds);
    if(!fault){
      for(const key of ["Bold","Italic","Underline",...(mode==="inherited"?["SizeBi","BoldBi"]:[])]){
        if((key==="Italic"&&["changed","unknown"].includes(mode))||(key==="Bold"&&mode==="server-conflict"))continue;
        assert.ok(!f.finalReads.some(r=>r[0]===key),key);
      }
    }
    if(mode==="late-underline") {
      assert.deepEqual(f.finalReads.filter(r=>r[0]==="Underline"),[["Underline",0,1],["Underline",1,2]]);
    } else if(mode==="late-italic"||mode==="changed"||mode==="unknown") {
      assert.ok(f.finalReads.some(r=>r[0]==="Italic"),mode);
    } else if(mode==="server-conflict"||mode==="server-conflict-fault") {
      assert.ok(f.finalReads.some(r=>r[0]==="Bold"),mode);
    }

    if(mode.startsWith("server-"))assert.equal(f.serverChecks.length,1);
  });
}

// Tests expose only the already existing independent verifier, after the
// production application-only receipt. Do not bypass the actual command gate
// or falsely claim that the app-only request itself verified format values.
const specialOracleMarker='          note("live_application_passed", { change_count: writes, save_called: false,';
assert.equal(source.split(specialOracleMarker).length,2);
const specialOracleSource=source.replace(specialOracleMarker,`          window.DocxToolSpecialOracle=()=>{
            verifyBoundSnapshot(ownedXml,"test_bind_after_application");
            const result=verifyValue(batchProof || currentStyleReadback || ops.some(op=>op.commandControlUnderline) ? ownedXml : undefined);
            verifyBoundSnapshot(ownedXml,"test_finish_after_application");
            return result;
          };
${specialOracleMarker}`);
async function independentSpecialRejectsAndRestores(f,before,xml) {
  const applied=await f.run();assert.equal(applied.format_verification,"not_run");
  assert.ok(f.notes.some(e=>e.checkpoint==="command_plan_compiled"));
  assert.ok(!f.notes.some(e=>e.checkpoint==="live_readback_passed"));
  assert.throws(()=>f.win.DocxToolSpecialOracle(),/WPS_NATIVE_READBACK_MISMATCH/);
  // This isolated test copy is still ours and no user edit intervened.
  assert.equal(f.doc.Undo(1),true);
  assert.equal(f.events.filter(e=>e==="undo-ours").length,1);assert.equal(xml(),before);
}
function specialDom(){
  const Base=directFixtureDom(),base=new Base();
  return class {
    parseFromString(xml){
      const parsed=base.parseFromString(xml), root=parsed.documentElement;
      const body=root.childNodes[0].childNodes[0].childNodes[0].childNodes[0];
      for(const row of body.childNodes)for(const run of row.childNodes){
        if(run.localName!=="r")continue;
        for(const child of run.childNodes){
          if(child.localName!=="t")continue;
          const text=child.childNodes.map(t=>t.nodeValue).join("");
          if(text==="\v"||text==="\f"){
            child.localName="br";child.childNodes=[];
            const type=text==="\v"?"textWrapping":"page";
            child.attributes=[{namespaceURI:child.namespaceURI,localName:"type",value:type}];
            child.getAttributeNS=(ns,key)=>ns===child.namespaceURI&&key==="type"?type:null;
          }
        }
      }
      return parsed;
    }
  }
}
function specialFixture(mode="ok"){
  const text="A\vBC\fD",date="2026", f=commandFixture([text,"",date],"plain",specialDom(),specialOracleSource);
  f.opts.commandWrite=true;f.opts.formatVerification="not_run";f.opts.batchFontReadback=false;
  f.opts.verifyStructure=async()=>true;
  for(let i=0;i<f.paragraphs.length;i++)f.paragraphs[i].ParaID=i+1;
  if(mode==="wrong-native-id")f.paragraphs[0].ParaID=99;
  const row=f.body[0];
  row.verify_source_layout=true;
  const specs=[[0,1,{Size:16,Bold:true,Underline:0}],[1,2,{Size:16,Bold:false}],[2,4,{Size:16,Bold:false,Underline:0}],
    [4,5,{}],[5,6,{Size:18,Bold:false,Underline:1}]];
  row.runs=specs.map(([a,b,font])=>({start_utf16:a,end_utf16:b,text_sha256:hash(text.slice(a,b)),font}));
  const blank=f.body[1];blank.runs=[];blank.verify_contextual_spacing_off=true;
  const dated=f.body[2];dated.style_id="DCT-DateLine";dated.style_name="Docxtool Date Line";
  const ts={...f.styles.get("Docxtool Title"),NameLocal:"Docxtool Date Line"};
  f.styles.set(ts.NameLocal,ts);
  for(const font of f.fonts.values())font.Underline=0;
  const offsets=[0,text.length+1,text.length+2];
  const xmlIds=[1,2,3].map(x=>x.toString(16).padStart(8,"0"));
  const xml=()=>JSON.stringify({
    rows:f.model.texts.map((t,i)=>Array.from(t,(ch,j)=>{const font=f.fonts.get(offsets[i]+j);return [ch,font.Size,null,
      mode==="unknown-underline"&&i===0&&j===3?null:{val:font.Underline?"single":"none"}];})),
    paraIds:xmlIds.slice(),paragraphProps:[mode==="control-mark"?[["rPr",{}]]:null,mode==="empty-mark"?[["tabs",{}]]:null,null],
    liveState:f.paragraphs.map(p=>[p.Style.NameLocal,{...p.Range.ParagraphFormat}]),
    fonts:[...f.fonts.values()].map(font=>[font.Size,font.Bold,font.Underline])
  });
  Object.defineProperty(f.doc,"WordOpenXML",{get:xml});
  return {f,xml,offsets,xmlIds};
}
test("special command controls/empty/date: all planned visible direct ranges, old control getter, no control overlap or empty Font",async()=>{
  const {f,xml,offsets}=specialFixture();
  const before=xml();
  let controls=0,visibleDirectGets=0;const old=f.doc.Range;
  f.doc.Range=(a,b)=>{const r=old(a,b),isControl=a===1&&b===2;return {...r,Font:new Proxy(r.Font,{get(t,k){
    if(isControl&&["Size","Bold"].includes(k))controls++;
    if(a<6&&!isControl&&["Size","Bold"].includes(k))visibleDirectGets++;
    return t[k];
  }})};};
  const result=await f.run();assert.equal(result.format_verification,"not_run");
  assert.ok(controls>0);assert.equal(visibleDirectGets,0);
  for(const [a,b,k] of f.fontWrites){
    if(a<6){
      assert.equal(a<=4&&b>4,false,"no setter touches inner page break");
      if(a<=1&&b>1)assert.ok(a===1&&b===2&&["Bold","Size"].includes(k),"only explicitly planned standalone soft break");
    }
    assert.ok(!(a===offsets[1]&&b===offsets[1]+1),"blank has no font setter");
  }
  for(const [i,size,bold,underline] of [[0,16,true,0],[2,16,false,0],[3,16,false,0],[5,18,false,1]]){
    const font=f.fonts.get(i);assert.equal(font.Size,size);assert.equal(!!font.Bold,bold);assert.equal(font.Underline,underline);
  }
  assert.equal(f.doc.Content.Text,"A\vBC\fD\r\r2026\r");
  const note=f.notes.find(e=>e.checkpoint==="command_plan_compiled");
  assert.equal(note.paragraph_count,3);assert.ok(note.command_binding_count===2); // blank and date, not protected control.
  assert.doesNotThrow(()=>f.win.DocxToolSpecialOracle());
  assert.equal(f.doc.Undo(1),true);assert.equal(xml(),before);
});
test("special command source-bound native ParaID mismatch fails before edits",async()=>{
  const {f,xml}=specialFixture("wrong-native-id"),before=xml();
  await assert.rejects(f.run(),e=>e.message==="WPS_NATIVE_PARAGRAPH_CHANGED"&&!e.rolledBack);
  assert.equal(xml(),before);assert.ok(!f.events.some(e=>e==="undo-ours"));
});
test("special command unavailable native ParaID uses original writer for that row",async()=>{
  const {f}=specialFixture();delete f.paragraphs[0].ParaID;
  assert.equal((await f.run()).applied,true);
  const stats=f.notes.find(e=>e.checkpoint==="command_plan_compiled");
  assert.equal(stats.paragraph_count,2);assert.equal(stats.command_binding_count,2);
});
test("special command empty paragraph metadata denies command binding, preserving old path",async()=>{
  const {f}=specialFixture("empty-mark");
  assert.equal((await f.run()).applied,true);
  const stats=f.notes.find(e=>e.checkpoint==="command_plan_compiled");
  assert.equal(stats.command_binding_count,1);
  assert.equal(stats.paragraph_count,2);
});
test("special command protected layout structure fault restores once",async()=>{
  const {f,xml}=specialFixture(),before=xml();
  f.opts.verifyStructure=async()=>false;
  await assert.rejects(f.run(),e=>e.rolledBack&&e.message==="WPS_NATIVE_PRESERVATION_MISMATCH");
  assert.equal(f.events.filter(e=>e==="undo-ours").length,1);assert.equal(xml(),before);
});
test("special command late visible glyph mismatch fails the independent actual snapshot oracle",async()=>{
  const {f,xml}=specialFixture(),before=xml();
  const rec=f.doc.Application.UndoRecord,finish=rec.EndCustomRecord;
  rec.EndCustomRecord=()=>{finish();f.fonts.get(3).Size=11;};
  await independentSpecialRejectsAndRestores(f,before,xml);
});


test("special command protected mark on break row denies new visible commands",async()=>{
  const {f}=specialFixture("control-mark");
  assert.equal((await f.run()).applied,true);
  const stats=f.notes.find(e=>e.checkpoint==="command_plan_compiled");
  assert.equal(stats.command_binding_count,2);
  assert.equal(stats.paragraph_count,2);
});
test("special command unfamiliar valid control property falls back to original writer",async()=>{
  const {f}=specialFixture();
  f.fonts.get(1).Color=255;
  f.body[0].runs[1].font.Color=0; // valid old field, not qualified for special commands
  const applied=await f.run();assert.equal(applied.applied,true);
  const stats=f.notes.find(e=>e.checkpoint==="command_plan_compiled");
  assert.equal(stats.paragraph_count,2); // blank and date only, entire control row uses prior writer
  assert.equal(f.fonts.get(1).Color,0);
});
test("special command malformed control font key still rejects before any edits",async()=>{
  const {f,xml}=specialFixture(),before=xml(),initialEvents=f.events.length;
  f.body[0].runs[1].font.UnrecognizedFontKey=0;
  await assert.rejects(f.run(),e=>e.message==="WPS_NATIVE_PLAN_INVALID"&&!e.nativeEvidence.write_attempted&&!e.rolledBack);
  assert.equal(xml(),before);assert.equal(f.events.length,initialEvents);
});
test("special command changed XML ParaID in a no-packet document rejects then undoes once",async()=>{
  const {f,xml,xmlIds}=specialFixture(),before=xml();
  const record=f.doc.Application.UndoRecord,end=record.EndCustomRecord,start=record.StartCustomRecord;
  record.StartCustomRecord=label=>{start(label);const old=f.doc.Undo;f.doc.Undo=count=>{const x=old(count);xmlIds[0]="00000001";return x;};};
  record.EndCustomRecord=()=>{end();xmlIds[0]="FEEE0001";};
  await assert.rejects(f.run(),e=>e.rolledBack&&e.message==="WPS_NATIVE_PRESERVATION_MISMATCH");
  assert.equal(f.events.filter(e=>e==="undo-ours").length,1);assert.equal(xml(),before);
});

test("mixed Underline real regression: false homogeneous Getter cannot skip planned visible four digits",async()=>{
  // Exact same failing shape: first half no-underline, second half underlined;
  // turn the existing A–D protected fixture into a four-visible-glyph span
  // by testing a separate 4-digit fixture with an isolated trailing control.
  const text="1234\v",h=commandFixture([text,""],"plain",specialDom(),specialOracleSource);
  h.opts.commandWrite=true;h.opts.batchFontReadback=false;h.opts.verifyStructure=async()=>true;
  h.opts.formatVerification="not_run";
  for(let i=0;i<h.paragraphs.length;i++)h.paragraphs[i].ParaID=i+1;
  const row=h.body[0];row.verify_source_layout=true;
  row.runs=[
    {start_utf16:0,end_utf16:4,text_sha256:hash(text.slice(0,4)),font:{Size:16,Bold:false,Underline:0}},
    {start_utf16:4,end_utf16:5,text_sha256:hash("\v"),font:{Size:16,Bold:false}}
  ];
  h.body[1].runs=[];h.body[1].verify_contextual_spacing_off=true;
  for(let i=0;i<4;i++)h.fonts.get(i).Underline=i>=2?1:0;
  // Existing direct fixture can simulate exact actual XML (not expected).
  const doc=h.doc,old=doc.Range;
  Object.defineProperty(doc,"WordOpenXML",{get:()=>JSON.stringify({
    rows:h.model.texts.map((t,i)=>Array.from(t,(ch,j)=>{const f=h.fonts.get((i?text.length+1:0)+j);return [ch,f.Size,null,{val:f.Underline?"single":"none"}];})),
    paraIds:["00000001","00000002"],paragraphProps:[null,null],
    liveState:h.paragraphs.map(p=>[p.Style.NameLocal,{...p.Range.ParagraphFormat}]),
    fonts:[...h.fonts.values()].map(f=>[f.Size,f.Bold,f.Underline])
  })});
  doc.Range=(a,b)=>{
    const r=old(a,b);
    return {...r,Font:new Proxy(r.Font,{get(t,k){
      if(k==="Underline"&&a===0&&b===4)return 0;
      return t[k];
    }})};
  };
  const before=[...h.fonts.values()].map(f=>f.Underline);
  assert.equal((await h.run()).applied,true);
  assert.ok(h.fontWrites.some(([a,b,k])=>a===0&&b===4&&k==="Underline"));
  for(let i=0;i<4;i++)assert.equal(h.fonts.get(i).Underline,0);
  assert.equal(h.doc.Content.Text,"1234\v\r\r");
  assert.doesNotThrow(()=>h.win.DocxToolSpecialOracle());
  assert.equal(h.doc.Undo(1),true);
  assert.deepEqual([...h.fonts.values()].map(f=>f.Underline),before);
});
test("mixed Underline fresh explicit mismatch overrides false uniform native getter and undoes once",async()=>{
  const {f,xml}=specialFixture(),before=xml();
  f.body[0].runs[2].font.Underline=0;
  const range=f.doc.Range;
  f.doc.Range=(a,b)=>{
    const r=range(a,b);
    return {...r,Font:new Proxy(r.Font,{get(t,k){
      if(k==="Underline"&&a===2&&b===4)return 0;
      return t[k];
    }})};
  };
  const rec=f.doc.Application.UndoRecord,finish=rec.EndCustomRecord;
  rec.EndCustomRecord=()=>{finish();f.fonts.get(3).Underline=1;};
  await independentSpecialRejectsAndRestores(f,before,xml);
});

test("mixed Underline unknown fresh XML uses exact native glyph, not misleading hull",async()=>{
  for(const fault of [false,true]) {
    const {f,xml}=specialFixture("unknown-underline"),before=xml(),range=f.doc.Range;
    let nativeExactGlyphReads=0;
    f.doc.Range=(a,b)=>{const r=range(a,b);return {...r,Font:new Proxy(r.Font,{get(t,k){
      if(k==="Underline"&&a===2&&b===4)return 0;
      if(k==="Underline"&&a===3&&b===4)nativeExactGlyphReads++;
      return t[k];
    }})};};
    if(fault){
      const rec=f.doc.Application.UndoRecord,end=rec.EndCustomRecord;
      rec.EndCustomRecord=()=>{end();f.fonts.get(3).Underline=1;};
      await independentSpecialRejectsAndRestores(f,before,xml);
    }else{
      const result=await f.run();assert.equal(result.format_verification,"not_run");
      assert.doesNotThrow(()=>f.win.DocxToolSpecialOracle());
      assert.equal(f.doc.Undo(1),true);assert.equal(xml(),before);
    }
    assert.ok(nativeExactGlyphReads>0);
  }
});
function makeUnderlineCanary(origin, fault=null){
  const text="A7\v89\fZ";
  let inherited=origin==="inherited_theme";
  const Base=specialDom(),base=new Base(),W="http://schemas.openxmlformats.org/wordprocessingml/2006/main";
  const node=(name,children=[],attrs={})=>({nodeType:1,namespaceURI:W,localName:name,childNodes:children,
    attributes:Object.keys(attrs).map(localName=>({namespaceURI:W,localName,value:attrs[localName]})),
    getAttributeNS:(ns,key)=>ns===W&&Object.hasOwn(attrs,key)?attrs[key]:null});
  const Dom=class{
    parseFromString(xml){
      const parsed=base.parseFromString(xml);
      if(inherited){
        const styles=parsed.documentElement.childNodes[1].childNodes[0].childNodes[0];
        styles.childNodes.push(node("style",[node("name",[],{val:"Normal"}),node("rPr",[node("u",[],{val:"single",themeColor:"accent1"})])],{type:"paragraph",styleId:"Normal",default:"1"}));
      }
      return parsed;
    }
  };
  const f=commandFixture([text,""],"plain",Dom,specialOracleSource),r=f.body[0];
  f.opts.commandWrite=true;f.opts.batchFontReadback=false;f.opts.verifyStructure=async()=>true;
  for(let i=0;i<f.paragraphs.length;i++)f.paragraphs[i].ParaID=i+1;
  r.verify_source_layout=true;r.runs=[
    [0,1,{Size:16,Bold:true,Underline:0}],[1,2,{Size:16,Bold:false,Underline:0}],[2,3,{Size:16,Bold:false}],
    [3,5,{Size:16,Bold:false,Underline:0}],[5,6,{}],[6,7,{Size:16,Bold:false,Underline:0}]
  ].map(([a,b,font])=>({start_utf16:a,end_utf16:b,text_sha256:hash(text.slice(a,b)),font}));
  f.body[1].runs=[];f.body[1].verify_contextual_spacing_off=true;
  const visible=[0,1,3,4,6],marked=[1,3,4];
  for(const i of visible){
    f.fonts.get(i).Bold=i===0;
    f.fonts.get(i).Underline=(origin==="direct_mixed"&&marked.includes(i)||inherited)?1:0;
  }
  // Model actual source direct-vs-inherited serialization and original values.
  // The style-level underline above is not an oracle for the target.
  const wasWritten=i=>f.fontWrites.some(([a,b,key])=>a<=i&&i<b&&key==="Underline")&&!f.events.includes("undo-ours");
  const xml=()=>JSON.stringify({
    rows:f.model.texts.map((t,p)=>Array.from(t,(ch,j)=>{
      const font=f.fonts.get((p?text.length+1:0)+j);
      return [ch,font.Size,null,inherited&&visible.includes(j)&&!wasWritten(j)?null:{val:font.Underline?"single":"none"}];
    })),
    paraIds:["00000001","00000002"],paragraphProps:[null,null],
    liveState:f.paragraphs.map(p=>[p.Style.NameLocal,{...p.Range.ParagraphFormat}]),
    fonts:[...f.fonts.values()].map(font=>[font.Size,font.Bold,font.Underline])
  });
  Object.defineProperty(f.doc,"WordOpenXML",{get:xml});
  const range=f.doc.Range;
  f.doc.Range=(a,b)=>{const r=range(a,b);
    return {...r,Font:new Proxy(r.Font,{get(t,k){
      if(k==="Underline"&&a===3&&b===5)return 0; // real false-uniform failure
      return t[k];
    }})};};
  if(fault){
    const rec=f.doc.Application.UndoRecord,end=rec.EndCustomRecord;
    rec.EndCustomRecord=()=>{end();if(fault==="underline")f.fonts.get(4).Underline=1;else f.fonts.get(0).Bold=false;};
  }
  return {f,xml,text,visible};
}
for(const origin of ["plain","direct_mixed","inherited_theme"]){
  test("canary: same target and controls, old "+origin+" still sets explicit none and preserves first glyph",async()=>{
    const {f,xml,text,visible}=makeUnderlineCanary(origin),before=xml();
    const sourceFont=[...f.fonts.values()].map(x=>[x.Bold,x.Underline]);
    const result=await f.run();assert.equal(result.applied,true);
    const stats=f.notes.find(e=>e.checkpoint==="command_plan_compiled");
    assert.equal(stats.paragraph_count,2);assert.equal(stats.command_binding_count,1);
    for(const i of visible){assert.equal(f.fonts.get(i).Underline,0);assert.equal(!!f.fonts.get(i).Bold,i===0);}
    for(const [a,b,key] of f.fontWrites)if(key==="Underline")assert.doesNotMatch(text.slice(a,b),/[\v\f]/);
    assert.ok(f.fontWrites.some(([a,b,key])=>a===3&&b===5&&key==="Underline"));
    assert.equal(f.doc.Content.Text,text+"\r\r");
    assert.doesNotThrow(()=>f.win.DocxToolSpecialOracle());
    assert.equal(f.doc.Undo(1),true);
    assert.deepEqual([...f.fonts.values()].map(x=>[x.Bold,x.Underline]),sourceFont);
    assert.equal(xml(),before);assert.equal(f.events.filter(e=>e==="undo-ours").length,1);
  });
  for(const fault of ["underline","prefix"]){
    test("canary: independent verification rejects late "+fault+" for "+origin+" and restores exactly once",async()=>{
      const {f,xml}=makeUnderlineCanary(origin,fault),before=xml();
      await independentSpecialRejectsAndRestores(f,before,xml);
    });
  }
}

// One non-empty packet plus an explicitly admitted empty command row. The
// 100-row threshold allows real packet negotiation without altering gates.
for(const mode of ["ok","empty-id-fault","packet-id-fault","packet-metadata-fault"])test("command+packet finalized main-row proof: "+mode,async()=>{
  let ended=false,parses=0,packets=0;
  class Parser extends directFixtureDom(){
    parseFromString(xml){if(ended)parses++;return super.parseFromString(xml);}
  }
  const texts=[...Array(99).fill("甲"),""], f=commandFixture(texts,"plain",Parser);
  delete f.opts.animation;
  f.opts.plan.preserve_body_objects=true;
  f.doc.Application.Options={ApplyFarEastFontsToAscii:true,ConvertHighAnsiToFarEast:true};
  f.doc.TrackRevisions=0;
  for(const k of ["Tables","InlineShapes","Lists","Bookmarks","Comments","Fields","Revisions","ContentControls"])f.doc[k]=coll([]);
  const ids=texts.map((_,i)=>(i+1).toString(16).padStart(8,"0").toUpperCase());
  f.paragraphs.forEach((p,i)=>p.ParaID=i+1);
  for(const row of f.body){
    row.format={Alignment:1};
    if(row.text_length_utf16)row.runs[0].font={Size:16,Bold:true};
    else {row.runs=[];row.verify_contextual_spacing_off=true;}
  }
  if(mode==="packet-metadata-fault")f.fonts.get(0).Meta="zh-CN";
  const xml=()=>JSON.stringify({
    rows:texts.map((t,i)=>t?[[t,f.fonts.get(i*2).Size,null,null,null]]:[]),
    paraIds:ids.slice(),
    paragraphProps:f.paragraphs.map((p,i)=>i===99?null:[["jc",{val:String(p.Range.ParagraphFormat.Alignment)}]]),
    runMeta:texts.map((t,i)=>t?(f.fonts.get(i*2).Meta||null):null),
    actual:f.paragraphs.map(p=>[p.Style.NameLocal,{...p.Range.ParagraphFormat}]),
    values:[...f.fonts.values()].map(font=>[font.Size,font.Bold])
  });
  Object.defineProperty(f.doc,"WordOpenXML",{get:xml});
  const before=xml(),oldRange=f.doc.Range.bind(f.doc);
  f.doc.Range=(a,b)=>{
    const r=oldRange(a,b);
    if(a===0&&b===1){
      r.WordOpenXML="<mark-free/>";
      r.InsertXML=fragment=>{
        assert.equal(fragment,"<packet/>");
        f.fonts.get(0).Size=16;f.fonts.get(0).Bold=true;packets++;
        if(mode==="packet-metadata-fault")f.fonts.get(0).Meta="en-US";
      };
    }
    return r;
  };
  f.opts.packetAuthorizedRows=[0];
  f.opts.compilePackets=({rows})=>{
    assert.equal(rows.length,1);assert.equal(rows[0].source_index,0);
    return [{index:0,host_paragraph_index:0,para_id:ids[0],xml:"<packet/>"}];
  };
  const record=f.doc.Application.UndoRecord,start=record.StartCustomRecord,end=record.EndCustomRecord;
  record.StartCustomRecord=label=>{
    start(label);const old=f.doc.Undo;
    f.doc.Undo=count=>{const result=old(count);ids[0]="00000001";ids[99]="00000064";ended=false;return result;};
  };
  record.EndCustomRecord=()=>{
    end();
    if(mode==="packet-id-fault")ids[0]="0000AAAA";
    if(mode==="empty-id-fault")ids[99]="0000BBBB";
    ended=true;
  };
  if(mode==="ok"){
    assert.equal((await f.run()).applied,true);
    assert.equal(parses,1,"one parse of finalized ownedXml for both complete main-row and packet proofs");
    assert.ok(f.notes.some(e=>e.checkpoint==="command_plan_compiled"&&e.command_binding_count===100));
    assert.ok(f.doc.Undo(1));assert.equal(xml(),before);
  }else{
    await assert.rejects(f.run(),e=>e.rolledBack&&e.message==="WPS_NATIVE_PRESERVATION_MISMATCH"&&
      e.nativeEvidence.property_action===(mode==="packet-metadata-fault"?"verify_packet_preserved_metadata":"verify_command_para_ids"));
    assert.equal(f.events.filter(e=>e==="undo-ours").length,1);
    assert.equal(xml(),before);
  }
  assert.equal(packets,1);
  assert.equal(f.model.callCount,0);
});
