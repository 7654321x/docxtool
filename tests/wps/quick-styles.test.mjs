import {
  QUICK_STYLES_SOURCE, assert, makeHostHarness, makeTaskpaneHarness,
  requestContext, test, vm,
} from "./support/wps-runtime-harness.mjs";
import { readFile } from "node:fs/promises";

const rules = [
  { font: "方正小标宋简体", size: "二号", bold: false, align: "居中", indent: 0 },
  { font: "黑体", size: "三号", bold: false, align: "左对齐", indent: 2 },
  { font: "楷体_GB2312", size: "三号", bold: true, align: "左对齐", indent: 2 },
  { font: "仿宋_GB2312", size: "三号", bold: true, align: "左对齐", indent: 2 },
  { font: "仿宋_GB2312", size: "三号", bold: false, align: "左对齐", indent: 2 },
  { font: "仿宋_GB2312", size: "三号", bold: false, align: "两端对齐", indent: 2 },
];
function config() {
  return { styles: JSON.parse(JSON.stringify(rules)), page: { line_spacing_pt: 28 } };
}
function collection() {
  const entries = new Map(["Normal", "Heading1", "Heading2", "Heading3", "Heading4"]
    .map((key) => [key, {
      BuiltIn: true, NameLocal: key, QuickStyle: false, Visibility: false,
      UnhideWhenUsed: false, Priority: 99,
      Font: { Name: "Calibri", NameAscii: "Calibri", NameFarEast: "宋体", Size: 12, Bold: false, ColorIndex: 2 },
      ParagraphFormat: {
        Alignment: 0, FirstLineIndent: 0, LeftIndent: 0, RightIndent: 0,
        CharacterUnitFirstLineIndent: 0, CharacterUnitLeftIndent: 0, CharacterUnitRightIndent: 0,
        SpaceBefore: 0, SpaceAfter: 0, LineSpacingRule: 0, LineSpacing: 24, PageBreakBefore: false,
      },
    }]));
  return { entries, Paragraphs: { Count: 0, Item() { throw new Error("NO_PARAGRAPH"); } }, Styles: { get Count() { return entries.size; }, Item(name) {
    if (typeof name === "number" && name > 0) return [...entries.values()][name - 1];
    return entries.get(name);
  } } };
}
function module(overrides = {}) {
  const context = { setTimeout, ...overrides };
  context.window = context;
  vm.runInNewContext(QUICK_STYLES_SOURCE, context, { filename: "quick_styles.js" });
  return context.DocxToolQuickStyles;
}

test("native styles use independent line spacing and grid fallback", async () => {
  const doc = collection();
  const current = config();
  current.page.line_spacing_pt = 28.05;
  current.styles[5].line_spacing_pt = 24.05;
  current.styles[1].line_spacing_pt = 32.55;
  await module().update(doc, current);
  assert.equal(doc.entries.get("Normal").ParagraphFormat.LineSpacing, 24.05);
  assert.equal(doc.entries.get("Heading1").ParagraphFormat.LineSpacing, 32.55);
  assert.equal(doc.entries.get("Heading2").ParagraphFormat.LineSpacing, 28.05);
  const changed = config();
  changed.styles[5].line_spacing_pt = 26;
  assert.notEqual(module().fingerprint(current), module().fingerprint(changed));
});

test("sync converts only legacy page positions to paragraph left and accepts editor and imported sizes", async () => {
  const cfg = config();
  const expected = [["七号", 5.5], ["八号", 5], ["11.5pt", 11.5], ["15磅", 15], [13, 13]];
  for (let index = 1; index <= 5; index++) cfg.styles[index].size = expected[index - 1][0];
  cfg.styles[1].align = "奇右偶左";
  cfg.styles[5].align = "奇右|偶左";
  const original = structuredClone(cfg);
  const doc = collection();
  const events = [];
  await module().update(doc, cfg, (event, detail) => events.push({ event, detail }));
  assert.deepEqual(cfg, original);
  for (let index = 1; index <= 5; index++) {
    const style = doc.entries.get(index === 5 ? "Normal" : "Heading" + index);
    assert.equal(style.Font.Size, expected[index - 1][1]);
    assert.equal(style.ParagraphFormat.Alignment, 0);
  }
  assert.equal(events.filter(e => e.event === "quick_styles.alignment.normalized").length, 2);
  cfg.styles[2].align = "unknown";
  await assert.rejects(module().update(doc, cfg), /WPS_QUICK_STYLES_CONFIG_INVALID/);
});

test("PageBreakBefore is fingerprinted and synced for headings only, including false and WPS numeric flags", async () => {
  const cfg = config();
  const doc = collection();
  const api = module();
  const before = api.fingerprint(cfg);
  cfg.styles[5].page_break_before = true;
  assert.equal(api.fingerprint(cfg), before);
  cfg.styles[1].page_break_before = true;
  assert.notEqual(api.fingerprint(cfg), before);
  const values = [true, false, "false", 1, true];
  for (let index = 1; index <= 5; index++) cfg.styles[index].page_break_before = values[index - 1];
  for (const style of doc.entries.values()) {
    let flag = style.NameLocal === "Normal" ? 0 : -1;
    Object.defineProperty(style.ParagraphFormat, "PageBreakBefore", {
      get() { return flag; }, set(value) { flag = value ? -1 : 0; },
    });
  }
  const events = [];
  await api.update(doc, cfg, (event, detail) => events.push({ event, detail }));
  assert.deepEqual([...doc.entries.values()].map(style => style.ParagraphFormat.PageBreakBefore), [0, -1, 0, 0, -1]);
  const checks = events.filter(e => e.event === "quick_styles.pagination.checked");
  assert.equal(checks.length, 4);
  assert.ok(checks.every(e => e.detail.readback_ok));
  assert.equal((await api.update(doc, cfg)).change_count, 0);
});

test("Host sync defers body pagination to native paragraph writes without changing Normal or derived user styles", async () => {
  for (const enabled of [false, true]) {
    const doc = collection();
    const base = doc.entries.get("Normal").ParagraphFormat;
    Object.defineProperty(base, "PageBreakBefore", {
      get() { return !enabled; }, set() { throw new Error("NORMAL_PAGINATION_WRITE"); },
    });
    const custom = { BuiltIn: false, NameLocal: "User", ParagraphFormat: Object.create(base) };
    const harness = makeHostHarness({ paragraphSpecs: [{ text: "用户段落", start: 0, end: 5, style: custom }] });
    harness.document.Styles = doc.Styles;
    const cfg = config();
    cfg.styles[5].page_break_before = enabled;
    cfg.styles[1].page_break_before = true;
    await harness.runtime.runCommand("sync_quick_styles", {
      ...requestContext("sync_quick_styles", "pagination-manual"), format_config: cfg,
    });
    assert.equal(doc.entries.get("Heading1").ParagraphFormat.PageBreakBefore, true);
    assert.equal(custom.ParagraphFormat.PageBreakBefore, !enabled);
    assert.equal(harness.document.Paragraphs.Item(1).Style, custom);
    const deferred = harness.logs.find(e => e.event === "quick_styles.pagination.deferred");
    assert.equal(deferred.details.write_mode, "direct_paragraph");
    assert.equal(deferred.details.expected_value, enabled);
  }
});

test("pagination preflight refuses unreadable values and a failed readback rolls back previous styles", async () => {
  const cfg = config();
  cfg.styles[1].page_break_before = true;
  cfg.styles[4].page_break_before = true;
  for (const invalid of [undefined, null, 9999999]) {
    const doc = collection();
    doc.entries.get("Heading4").ParagraphFormat.PageBreakBefore = invalid;
    await assert.rejects(module().update(doc, cfg), /WPS_QUICK_STYLES_UNAVAILABLE/);
    assert.equal(doc.entries.get("Normal").ParagraphFormat.PageBreakBefore, false);
    assert.equal(doc.entries.get("Normal").Font.Size, 12);
  }
  const doc = collection();
  Object.defineProperty(doc.entries.get("Heading4").ParagraphFormat, "PageBreakBefore", {
    get() { return 0; }, set() {},
  });
  const events = [];
  await assert.rejects(module().update(doc, cfg, (event, detail) => events.push({ event, detail })), /WPS_QUICK_STYLES_WRITE_FAILED/);
  assert.equal(doc.entries.get("Heading1").ParagraphFormat.PageBreakBefore, false);
  assert.equal(doc.entries.get("Normal").Font.Size, 12);
  assert.equal(events.find(e => e.event === "quick_styles.field.failed").detail.field_name, "PageBreakBefore");
  assert.equal(events.find(e => e.event === "quick_styles.rollback.completed").detail.rollback_failed, false);
});

test("ignored pagination rollback cannot report complete recovery", async () => {
  const cfg = config();
  const doc = collection();
  cfg.styles[1].page_break_before = true;
  cfg.styles[2].page_break_before = true;
  let applied = false;
  Object.defineProperty(doc.entries.get("Heading1").ParagraphFormat, "PageBreakBefore", {
    get() { return applied; }, set(value) { if (value) applied = true; },
  });
  Object.defineProperty(doc.entries.get("Heading2").ParagraphFormat, "PageBreakBefore", {
    get() { return 0; }, set(value) { if (value) throw new Error("COM_WRITE_FAILED"); },
  });
  await assert.rejects(module().update(doc, cfg), /WPS_QUICK_STYLES_ROLLBACK_FAILED/);
});

test("invalid global or per-style precision fails before mutating native styles", async () => {
  for (const invalid of ["global", "style"]) {
    const doc = collection();
    const current = config();
    if (invalid === "global") current.page.line_spacing_pt = 28.03;
    else current.styles[1].line_spacing_pt = 32.03;
    await assert.rejects(() => module().update(doc, current), /WPS_QUICK_STYLES_CONFIG_INVALID/);
    assert.equal(doc.entries.get("Normal").Font.Size, 12);
    assert.equal(doc.entries.get("Heading1").Font.Size, 12);
  }
});

test("WPS line spacing readback rejects host rounding and rolls back", async () => {
  const doc = collection();
  const current = config();
  current.styles[1].line_spacing_pt = 32.55;
  const normal = doc.entries.get("Normal").ParagraphFormat;
  const heading = doc.entries.get("Heading1").ParagraphFormat;
  let stored = 24;
  Object.defineProperty(heading, "LineSpacing", {
    get() { return stored; },
    set(value) { stored = value === 24 ? 24 : value - 0.01; },
  });
  await assert.rejects(() => module().update(doc, current), /WPS_QUICK_STYLES_WRITE_FAILED/);
  assert.equal(normal.LineSpacing, 24);
  assert.equal(heading.LineSpacing, 24);
});

test("line spacing write failure rolls back earlier native styles", async () => {
  const doc = collection();
  const current = config();
  current.styles[5].line_spacing_pt = 24;
  current.styles[1].line_spacing_pt = 32;
  doc.entries.get("Normal").ParagraphFormat.LineSpacing = 20;
  const target = doc.entries.get("Heading1").ParagraphFormat;
  Object.defineProperty(target, "LineSpacing", {
    get() { return 24; }, set(value) { if (value !== 24) throw new Error("HOST_REJECTED"); },
  });
  await assert.rejects(() => module().update(doc, current), /WPS_QUICK_STYLES_WRITE_FAILED/);
  assert.equal(doc.entries.get("Normal").ParagraphFormat.LineSpacing, 20);
  assert.equal(doc.entries.get("Normal").ParagraphFormat.LineSpacingRule, 0);
});

const indentFields = [
  ["CharacterUnitFirstLineIndent", "indent", "FirstLineIndent"],
  ["CharacterUnitLeftIndent", "left_indent", "LeftIndent"],
  ["CharacterUnitRightIndent", "right_indent", "RightIndent"],
];

function coupleIndentPoints(doc) {
  for (const style of doc.entries.values()) {
    if (!style.ParagraphFormat) continue;
    for (const [chars, , points] of indentFields) {
      Object.defineProperty(style.ParagraphFormat, points, {
        get() { return this[chars] * 15.8; },
        set(_) { throw new Error("POINT_INDENTS_MUST_NOT_BE_WRITTEN"); },
      });
    }
  }
}

test("character indents preserve zero and fractional profile units despite different derived points", async () => {
  const doc = collection();
  coupleIndentPoints(doc);
  const current = config();
  current.styles[5] = { ...current.styles[5], indent: 2, left_indent: 1.25, right_indent: 0.5 };
  current.styles[4].indent = 0;
  doc.entries.get("Heading4").ParagraphFormat.CharacterUnitFirstLineIndent = 1;
  const events = [];
  (await module().update(doc, current, (event, detail) => events.push({ event, detail })));
  const body = doc.entries.get("Normal").ParagraphFormat;
  assert.equal(body.CharacterUnitFirstLineIndent, 2);
  assert.equal(body.CharacterUnitLeftIndent, 1.25);
  assert.equal(body.CharacterUnitRightIndent, 0.5);
  assert.equal(body.FirstLineIndent, 31.6);
  assert.equal(doc.entries.get("Heading4").ParagraphFormat.CharacterUnitFirstLineIndent, 0);
  assert.equal(events.filter(({ event }) => event === "quick_styles.indent.checked").length, 15);
  const checked = events.find(({ detail }) => detail.style_key === "body" && detail.field_name === "CharacterUnitFirstLineIndent");
  assert.equal(checked.detail.unit, "characters");
  assert.equal(checked.detail.observed_indent_pt, 31.6);
  assert.equal(checked.detail.readback_ok, true);
  assert.equal((await module().update(doc, current)).change_count, 0);
});

for (const invalid of [undefined, null, NaN, Infinity, "2", "throws"]) {
  test(`unavailable character indent (${String(invalid)}) on the last style fails before all mutations`, async () => {
    const doc = collection();
    const target = doc.entries.get("Heading4").ParagraphFormat;
    Object.defineProperty(target, "CharacterUnitRightIndent", {
      get() { if (invalid === "throws") throw new Error("private-source-name"); return invalid; },
    });
    const events = [];
    await assert.rejects(async () => (await module().update(doc, config(), (event, detail) => events.push({ event, detail }))), /WPS_QUICK_STYLES_UNAVAILABLE/);
    assert.equal(doc.entries.get("Normal").Font.Size, 12);
    assert.equal(doc.entries.get("Normal").Font.ColorIndex, 2);
    assert.equal(events.some(({ event }) => event === "quick_styles.style.before"), false);
    assert.equal(events.find(({ event }) => event === "quick_styles.field.failed").detail.field_name, "CharacterUnitRightIndent");
    assert.equal(JSON.stringify(events).includes("private-source-name"), false);
  });
}

for (const [field, configKey] of indentFields) {
  for (const behavior of ["ignored", "throws"]) {
    test(`${field}: ${behavior} writes restore earlier character indents and style fields`, async () => {
      const doc = collection();
      const current = config();
      current.styles[2][configKey] = 1;
      const body = doc.entries.get("Normal").ParagraphFormat;
      body.CharacterUnitLeftIndent = 0.75;
      const target = doc.entries.get("Heading2").ParagraphFormat;
      Object.defineProperty(target, field, {
        get() { return 0; }, set(value) { if (behavior === "throws" && value !== 0) throw new Error("HOST_REJECTED"); },
      });
      const events = [];
      await assert.rejects(async () => (await module().update(doc, current, (event, detail) => events.push({ event, detail }))), /WPS_QUICK_STYLES_WRITE_FAILED/);
      assert.equal(body.CharacterUnitFirstLineIndent, 0);
      assert.equal(body.CharacterUnitLeftIndent, 0.75);
      assert.equal(doc.entries.get("Normal").Font.Size, 12);
      assert.equal(doc.entries.get("Heading1").ParagraphFormat.CharacterUnitFirstLineIndent, 0);
      assert.equal(events.find(({ event }) => event === "quick_styles.field.failed").detail.field_name, field);
      assert.equal(events.find(({ event }) => event === "quick_styles.apply.failed").detail.rollback_failed, false);
    });
  }
}

for (const [observed, passes] of [[2.004, true], [2.006, false], [null, false]]) {
  test(`character readback ${observed} uses its own tolerance even if point readback equals 32`, async () => {
    const doc = collection();
    const paragraph = doc.entries.get("Normal").ParagraphFormat;
    let value = 0;
    Object.defineProperty(paragraph, "CharacterUnitFirstLineIndent", {
      get() { return value; }, set(next) { value = next === 2 ? observed : next; },
    });
    paragraph.FirstLineIndent = 32;
    if (passes) assert.equal((await module().update(doc, config())).style_count, 5);
    else {
      await assert.rejects(async () => (await module().update(doc, config())), /WPS_QUICK_STYLES_WRITE_FAILED/);
      assert.equal(value, 0);
    }
  });
}

test("quick styles follow active official profile without changing document content", async () => {
  const document = { ...collection(), text: "原文保持不变" };
  const current = config();
  current.styles[1] = { ...current.styles[1], font: "楷体_GB2312", size: "小二", bold: true, align: "居中", indent: 1.5, spacing_before: 1, spacing_after: 0.5 };
  const result = (await module().update(document, current));
  assert.equal(result.style_count, 5);
  assert.equal(document.entries.get("Normal").Font.NameFarEast, "仿宋_GB2312");
  const heading = document.entries.get("Heading1");
  assert.equal(heading.Font.NameFarEast, "楷体_GB2312");
  assert.equal(heading.Font.NameAscii, "Times New Roman");
  assert.equal(heading.Font.Name, "Calibri");
  assert.equal(heading.Font.Size, 18);
  assert.equal(heading.Font.Bold, true);
  for (const style of document.entries.values()) assert.equal(style.Font.ColorIndex, 1);
  assert.equal(heading.ParagraphFormat.Alignment, 1);
  assert.equal(heading.ParagraphFormat.CharacterUnitFirstLineIndent, 1.5);
  assert.equal(heading.ParagraphFormat.SpaceBefore, 28);
  assert.equal(heading.ParagraphFormat.SpaceAfter, 14);
  assert.equal(heading.ParagraphFormat.LineSpacingRule, 4);
  assert.equal(document.text, "原文保持不变");
  assert.equal(result.gallery_complete, true);
  assert.equal(heading.QuickStyle, true);
  assert.equal(heading.Visibility, true);
  assert.equal(heading.UnhideWhenUsed, true);
  assert.equal(heading.Priority, 2);
  assert.equal(document.entries.get("Normal").Priority, 1);
  assert.equal((await module().update(document, current)).change_count, 0);
});

test("native style synchronization leaves legacy and user gallery styles unchanged", async () => {
  const doc = collection();
  const legacy = {
    BuiltIn: false, NameLocal: "Docxtool Role Name", QuickStyle: true,
    Visibility: true, UnhideWhenUsed: true, Priority: 5,
  };
  const user = {
    BuiltIn: false, NameLocal: "用户自定义标题", QuickStyle: true,
    Visibility: true, UnhideWhenUsed: true, Priority: 6,
  };
  doc.entries.set("DCT-RoleName", legacy);
  doc.entries.set("CustomHeading", user);
  const result = (await module().update(doc, config()));
  assert.equal(result.gallery_complete, true);
  assert.equal(result.hidden_style_count, 0);
  assert.equal(legacy.QuickStyle, true);
  assert.equal(legacy.Visibility, true);
  assert.equal(legacy.UnhideWhenUsed, true);
  assert.equal(legacy.Priority, 5);
  assert.equal(user.QuickStyle, true);
  assert.equal(user.Visibility, true);
  assert.equal(doc.entries.has("DCT-RoleName"), true);
  assert.equal((await module().update(doc, config())).change_count, 0);
});

test("missing or read-only gallery properties report PARTIAL instead of claiming success", async () => {
  const doc = collection();
  delete doc.entries.get("Heading1").QuickStyle;
  const result = (await module().update(doc, config()));
  assert.equal(doc.entries.get("Heading1").Font.NameFarEast, "黑体");
  assert.equal(result.gallery_complete, false);
  assert.ok(result.gallery_warning_count > 0);
});

test("WPS style diagnostics show builtin lookup and before/after readback without paragraph text", async () => {
  const doc = { ...collection(), text: "机密正文不得写日志" };
  const events = [];
  const result = (await module().update(doc, config(), (event, detail) => events.push({ event, detail })));
  assert.equal(result.style_count, 5);
  assert.equal(events.filter((record) => record.event === "quick_styles.style.before").length, 5);
  assert.equal(events.filter((record) => record.event === "quick_styles.style.after").length, 5);
  assert.equal(events.filter((record) => record.event === "quick_styles.style.lookup" && record.detail.lookup_success).length, 5);
  const before = events.find((record) => record.event === "quick_styles.style.before" && record.detail.style_key === "body");
  const after = events.find((record) => record.event === "quick_styles.style.after" && record.detail.style_key === "body");
  assert.equal(before.detail.expected_font, "仿宋_GB2312");
  assert.equal(before.detail.observed_font, "宋体");
  assert.equal(before.detail.expected_color_index, 1);
  assert.equal(before.detail.observed_color_index, 2);
  assert.equal(after.detail.observed_font, "仿宋_GB2312");
  assert.equal(after.detail.observed_size_pt, 16);
  assert.equal(after.detail.observed_color_index, 1);
  assert.equal(after.detail.readback_ok, true);
  assert.equal(JSON.stringify(events).includes("机密正文"), false);
});

test("WPS style diagnostics report precise field readback failures and rollback", async () => {
  const doc = collection();
  const font = doc.entries.get("Normal").Font;
  Object.defineProperty(font, "NameFarEast", {
    configurable: true, get() { return "宋体"; }, set(_) { /* Simulate ignored WPS write. */ },
  });
  const events = [];
  await assert.rejects(async () => (await module().update(doc, config(), (event, detail) => events.push({ event, detail }))), /WPS_QUICK_STYLES_WRITE_FAILED/);
  const field = events.find((record) => record.event === "quick_styles.field.failed");
  assert.equal(field.detail.style_key, "body");
  assert.equal(field.detail.field_name, "NameFarEast");
  assert.equal(field.detail.failure_reason, "readback_mismatch");
  assert.equal(field.detail.observed_value, "宋体");
  const end = events.find((record) => record.event === "quick_styles.apply.failed");
  assert.equal(end.detail.style_key, "body");
  assert.equal(end.detail.rollback_failed, false);
  assert.equal(end.detail.error_code, "WPS_QUICK_STYLES_WRITE_FAILED");
});

test("style diagnostics are best-effort and cannot break WPS formatting", async () => {
  const doc = collection();
  const result = (await module().update(doc, config(), () => { throw new Error("DIAGNOSTIC_TRANSPORT_FAILED"); }));
  assert.equal(result.style_count, 5);
  assert.equal(doc.entries.get("Normal").Font.Size, 16);
});

test("ignored native heading color writes fail with field evidence and restore previous styles", async () => {
  const doc = collection();
  Object.defineProperty(doc.entries.get("Heading2").Font, "ColorIndex", {
    get() { return 2; }, set(_) {},
  });
  const events = [];
  await assert.rejects(async () => (await module().update(doc, config(), (event, detail) => events.push({ event, detail }))), /WPS_QUICK_STYLES_WRITE_FAILED/);
  const field = events.find((record) => record.event === "quick_styles.field.failed");
  assert.equal(field.detail.field_name, "ColorIndex");
  assert.equal(field.detail.expected_value, 1);
  assert.equal(field.detail.observed_value, 2);
  assert.equal(doc.entries.get("Normal").Font.ColorIndex, 2);
  assert.equal(doc.entries.get("Heading1").Font.ColorIndex, 2);
  assert.equal(doc.entries.get("Normal").Font.Size, 12);
});

function legacyStyles(styles) {
  return ["Body", "Heading 1", "Heading 2", "Heading 3", "Heading 4"].map((name, index) => {
    const style = {
      NameLocal: `Docxtool ${name}`, BuiltIn: false,
      QuickStyle: true, Visibility: true, UnhideWhenUsed: true, Priority: 1,
    };
    styles.entries.set(`legacy-${index}`, style);
    return style;
  });
}

test("native synchronization migrates only the five known legacy paragraph styles and is idempotent", async () => {
  const doc = collection();
  const oldStyles = legacyStyles(doc);
  const others = [
    { NameLocal: "Docxtool Role Name", BuiltIn: false },
    { NameLocal: "用户标题", BuiltIn: false },
    { NameLocal: "Docxtool Body Custom", BuiltIn: false },
    { NameLocal: "Docxtool Body", BuiltIn: true },
    { NameLocal: "Docxtool Body" },
  ];
  const paragraphs = [...oldStyles, ...others].map((Style, index) => ({ Style, Range: { Text: `原文${index}\r` } }));
  const originalText = paragraphs.map((item) => item.Range.Text);
  doc.Paragraphs = { Count: paragraphs.length, Item(index) { return paragraphs[index - 1]; } };
  const events = [];
  const result = (await module().update(doc, config(), (event, detail) => events.push({ event, detail })));
  assert.equal(result.migrated_paragraph_count, 5);
  assert.equal(result.scanned_paragraph_count, 10);
  for (let index = 0; index < 5; index += 1) {
    const name = index === 0 ? "Normal" : `Heading${index}`;
    assert.equal(paragraphs[index].Style, doc.entries.get(name));
    assert.equal(paragraphs[index].Style.Font.ColorIndex, 1);
  }
  for (let index = 0; index < others.length; index += 1) assert.equal(paragraphs[index + 5].Style, others[index]);
  assert.deepEqual(paragraphs.map((item) => item.Range.Text), originalText);
  const repeat = (await module().update(doc, config()));
  assert.equal(repeat.migrated_paragraph_count, 0);
  assert.equal(repeat.change_count, 0);
  assert.equal(JSON.stringify(events).includes("原文"), false);
  assert.equal(JSON.stringify(events).includes("Docxtool Body"), false);
});

test("ignored paragraph binding writes restore earlier paragraphs and all native style changes", async () => {
  const doc = collection();
  const oldStyles = legacyStyles(doc);
  let firstStyle = oldStyles[0];
  const first = {};
  Object.defineProperty(first, "Style", {
    get() { return new Proxy(firstStyle, {}); }, set(value) { firstStyle = value; },
  });
  const second = {};
  Object.defineProperty(second, "Style", { get() { return oldStyles[1]; }, set(_) {} });
  doc.Paragraphs = { Count: 2, Item(index) { return [first, second][index - 1]; } };
  const events = [];
  await assert.rejects(async () => (await module().update(doc, config(), (event, detail) => events.push({ event, detail }))), /WPS_QUICK_STYLES_WRITE_FAILED/);
  assert.equal(first.Style.NameLocal, oldStyles[0].NameLocal);
  assert.equal(second.Style, oldStyles[1]);
  assert.equal(doc.entries.get("Normal").Font.Size, 12);
  assert.equal(doc.entries.get("Heading1").Font.ColorIndex, 2);
  const failed = events.find((record) => record.event === "quick_styles.paragraph.failed");
  assert.equal(failed.detail.host_paragraph_index, 1);
  assert.equal(failed.detail.failure_reason, "readback_mismatch");
  assert.equal(events.find((record) => record.event === "quick_styles.apply.failed").detail.rollback_failed, false);
});

test("unreadable paragraph binding fails before any native style or paragraph is written", async () => {
  const doc = collection();
  const oldStyles = legacyStyles(doc);
  const first = { Style: oldStyles[0] };
  const second = { get Style() { throw new Error("private-source-name"); } };
  doc.Paragraphs = { Count: 2, Item(index) { return [first, second][index - 1]; } };
  const events = [];
  await assert.rejects(async () => (await module().update(doc, config(), (event, detail) => events.push({ event, detail }))), /WPS_QUICK_STYLES_UNAVAILABLE/);
  assert.equal(first.Style, oldStyles[0]);
  assert.equal(doc.entries.get("Normal").Font.Size, 12);
  assert.equal(events.some((record) => record.event === "quick_styles.style.before"), false);
  assert.equal(JSON.stringify(events).includes("private-source-name"), false);
});

test("explicit native-style sync migrates only legacy body and heading paragraphs", async () => {
  const styles = collection();
  coupleIndentPoints(styles);
  const oldStyles = legacyStyles(styles);
  const harness = makeHostHarness({
    paragraphSpecs: oldStyles.map((style, index) => ({
      text: `保留原文${index}`, start: index * 8, end: index * 8 + 8, style,
    })),
  });
  harness.document.Styles = styles.Styles;
  const selection = harness.application.Selection;
  let saved = false;
  harness.document.Save = () => { saved = true; };
  let active = harness.document;
  Object.defineProperty(harness.application, "ActiveDocument", {
    get() { return new Proxy(active, {}); }, set(value) { active = value; },
  });
  await harness.runtime.runCommand("sync_quick_styles", {
    ...requestContext("sync_quick_styles", "legacy-manual"), format_config: config(),
  });
  for (let index = 0; index < 5; index += 1) {
    assert.equal(harness.document.Paragraphs.Item(index + 1).Style,
      styles.entries.get(index === 0 ? "Normal" : `Heading${index}`));
  }
  assert.equal(saved, false);
  assert.equal(harness.application.Selection, selection);
  assert.equal(harness.apiCalls.some(({ path }) =>
    path.startsWith("/v1/recognize") || path.startsWith("/v1/format/prepare")), false);
  const completed = harness.logs.find(({ event }) => event === "quick_styles.apply.completed");
  assert.equal(completed.details.migrated_paragraph_count, 5);
  assert.equal(completed.details.scanned_paragraph_count, 5);
  assert.equal(styles.entries.get("Normal").ParagraphFormat.CharacterUnitFirstLineIndent, 2);
  assert.equal(styles.entries.get("Normal").ParagraphFormat.FirstLineIndent, 31.6);
  const checked = harness.logs.find(({ event, details }) =>
    event === "quick_styles.indent.checked" && details.style_key === "body");
  assert.equal(checked.details.unit, "characters");
  assert.equal(checked.details.observed_indent_pt, 31.6);
});

test("quick styles respect the separate Western font in the active profile", async () => {
  const document = collection();
  const current = config();
  current.styles[7] = { font: "Arial" };
  (await module().update(document, current));
  assert.equal(document.entries.get("Normal").Font.NameAscii, "Arial");
  assert.equal(document.entries.get("Normal").Font.NameFarEast, "仿宋_GB2312");
});

test("heading1 accepts Times New Roman via NameAscii even when WPS Font.Name reads Calibri", async () => {
  const document = collection();
  // Real log: heading1 Font.Name setter reads Calibri after Times New Roman.
  // It is a different WPS font channel, not proof that the ASCII font failed.
  const font = document.entries.get("Heading1").Font;
  Object.defineProperty(font, "Name", {
    get() { return "Calibri"; },
    set(_) { throw new Error("GENERIC_NAME_MUST_NOT_BE_WRITTEN"); },
  });
  const events = [];
  const result = await module().update(document, config(), (event, detail) => events.push({ event, detail }));
  assert.equal(result.style_count, 5);
  assert.equal(font.Name, "Calibri");
  assert.equal(font.NameAscii, "Times New Roman");
  assert.equal(font.NameFarEast, "黑体");
  assert.equal(events.some(({ event }) => event === "quick_styles.field.failed"), false);
  assert.equal(events.find(({ event, detail }) => event === "quick_styles.style.after"
    && detail.style_key === "heading1").detail.readback_ok, true);
});

for (const failure of ["ignored", "throws"]) {
  test(`heading1 NameAscii ${failure} write fails strictly and rolls back prior changes`, async () => {
    const document = collection();
    const font = document.entries.get("Heading1").Font;
    Object.defineProperty(font, "Name", { get() { return "Calibri"; },
      set(_) { throw new Error("GENERIC_NAME_MUST_NOT_BE_WRITTEN"); } });
    Object.defineProperty(font, "NameAscii", {
      get() { return "Calibri"; },
      set(value) { if (failure === "throws" && value !== "Calibri") throw new Error("WPS_REJECTED_ASCII"); },
    });
    const events = [];
    await assert.rejects(module().update(document, config(),
      (event, detail) => events.push({ event, detail })), /WPS_QUICK_STYLES_WRITE_FAILED/);
    const field = events.find(({ event, detail }) =>
      event === "quick_styles.field.failed" && detail.field_name === "NameAscii");
    assert.equal(field.detail.style_key, "heading1");
    assert.equal(field.detail.expected_value, "Times New Roman");
    assert.equal(field.detail.observed_value, "Calibri");
    assert.equal(field.detail.failure_reason, failure === "ignored" ? "readback_mismatch" : "write_or_readback_exception");
    const rollback = events.find(({ event }) => event === "quick_styles.rollback.completed");
    assert.ok(rollback.detail.rollback_count > 0);
    assert.equal(rollback.detail.rollback_failed, false);
    assert.equal(document.entries.get("Normal").Font.NameAscii, "Calibri");
    assert.equal(document.entries.get("Normal").Font.NameFarEast, "宋体");
    assert.equal(document.entries.get("Normal").Font.Size, 12);
    assert.equal(document.entries.get("Heading1").Font.NameAscii, "Calibri");
    assert.equal(document.entries.get("Heading1").Font.NameFarEast, "宋体");
    assert.equal(events.find(({ event }) => event === "quick_styles.apply.failed").detail.error_code,
      "WPS_QUICK_STYLES_WRITE_FAILED");
  });
}

test("unavailable NameAscii on a later style rejects before any mutation", async () => {
  const document = collection();
  delete document.entries.get("Heading4").Font.NameAscii;
  const events = [];
  await assert.rejects(module().update(document, config(),
    (event, detail) => events.push({ event, detail })), /WPS_QUICK_STYLES_UNAVAILABLE/);
  const field = events.find(({ event }) => event === "quick_styles.field.failed");
  assert.equal(field.detail.style_key, "heading4");
  assert.equal(field.detail.field_name, "NameAscii");
  assert.equal(field.detail.failure_reason, "property_unavailable");
  assert.equal(document.entries.get("Normal").Font.NameAscii, "Calibri");
  assert.equal(document.entries.get("Normal").Font.Size, 12);
  assert.equal(events.some(({ event }) => event === "quick_styles.style.before"), false);
});

test("later WPS font setter changing NameAscii is detected and rolled back", async () => {
  const document = collection();
  const font = document.entries.get("Heading1").Font;
  let western = "Calibri";
  let size = 12;
  Object.defineProperties(font, {
    NameAscii: { get() { return western; }, set(value) { western = value; } },
    Size: {
      get() { return size; },
      set(value) {
        size = value;
        if (value === 16) western = "Calibri";
      },
    },
  });
  const events = [];
  await assert.rejects(module().update(document, config(),
    (event, detail) => events.push({ event, detail })), /WPS_QUICK_STYLES_WRITE_FAILED/);
  const failed = events.find(({ event, detail }) => event === "quick_styles.field.failed"
    && detail.style_key === "heading1" && detail.field_name === "NameAscii");
  assert.equal(failed.detail.failure_reason, "readback_mismatch");
  assert.equal(failed.detail.observed_value, "Calibri");
  assert.equal(document.entries.get("Normal").Font.NameAscii, "Calibri");
  assert.equal(document.entries.get("Normal").Font.Size, 12);
  assert.equal(font.NameAscii, "Calibri");
  assert.equal(events.find(({ event }) => event === "quick_styles.rollback.completed").detail.rollback_failed, false);
});

test("quick styles prefer locale-independent built-in IDs and reject custom name lookalikes", async () => {
  const document = collection();
  const ids = new Map([[-1, "Normal"], [-2, "Heading1"], [-3, "Heading2"], [-4, "Heading3"], [-5, "Heading4"]]);
  document.Styles.Item = (name) => ids.has(name)
    ? document.entries.get(ids.get(name))
    : { BuiltIn: false, Font: {}, ParagraphFormat: {} };
  assert.equal((await module().update(document, config())).style_count, 5);
  assert.equal(document.entries.get("Heading1").Font.NameFarEast, "黑体");
  document.Styles.Item = () => ({ BuiltIn: false, Font: {}, ParagraphFormat: {} });
  await assert.rejects(async () => (await module().update(document, config())), /WPS_QUICK_STYLES_UNAVAILABLE/);
});

test("quick styles restore earlier properties when a host setter fails", async () => {
  const document = collection();
  const invalid = document.entries.get("Heading2").Font;
  let failed = false;
  let previous = invalid.Size;
  Object.defineProperty(invalid, "Size", {
    get() { return previous; },
    set(value) {
      if (!failed) { failed = true; throw new Error("HOST_WRITE_REJECTED"); }
      previous = value;
    },
  });
  const saved = document.entries.get("Normal").Font.NameAscii;
  await assert.rejects(async () => (await module().update(document, config())), /WPS_QUICK_STYLES_WRITE_FAILED/);
  assert.equal(document.entries.get("Normal").Font.NameAscii, saved);
  assert.equal(document.entries.get("Heading1").Font.NameAscii, "Calibri");
});

test("quick style command reuses WPS Host without starting recognition or replacing documents", async () => {
  const harness = makeHostHarness();
  const styles = collection();
  harness.document.Styles = styles.Styles;
  const originalSave = harness.document.Save;
  let saved = false;
  harness.document.Save = () => { saved = true; originalSave(); };
  await harness.runtime.runCommand("sync_quick_styles", {
    ...requestContext("sync_quick_styles", "req-sync"),
    format_config: config(),
  });
  assert.equal(styles.entries.get("Heading1").Font.NameFarEast, "黑体");
  assert.equal(harness.runtime.getStateSnapshot().stage, "quick_styles_completed");
  assert.equal(saved, false);
  assert.equal(harness.apiCalls.some(({ path }) => path.startsWith("/v1/recognize") || path.startsWith("/v1/format/prepare")), false);
});

test("Host writes useful safe quick-style field diagnostics to the existing log endpoint", async () => {
  const harness = makeHostHarness();
  const styles = collection();
  harness.document.Styles = styles.Styles;
  await harness.runtime.runCommand("sync_quick_styles", {
    ...requestContext("sync_quick_styles", "request-diagnostic"),
    format_config: config(),
  });
  const before = harness.logs.find((item) =>
    item.event === "quick_styles.style.before" && item.details.style_key === "body");
  const after = harness.logs.find((item) =>
    item.event === "quick_styles.style.after" && item.details.style_key === "body");
  assert.equal(before.details.source, "manual");
  assert.equal(before.details.expected_font, "仿宋_GB2312");
  assert.equal(before.details.observed_font, "宋体");
  assert.equal(after.details.observed_size_pt, 16);
  assert.equal(after.details.readback_ok, true);
  assert.equal(harness.logs.some((item) => item.event === "quick_styles.profile.loaded"), false);
  const event = harness.logs.find((item) => item.event === "quick_styles.apply.completed");
  assert.equal(event.details.style_count, 5);
  assert.ok(event.details.change_count > 0);
  assert.equal(event.details.matched_style_count, 0);
  assert.equal(event.details.failed_style_count, 0);
  const gallery = harness.logs.find((item) => item.event === "quick_styles.gallery.checked"
    && item.details.style_key === "body" && item.details.field_name === "Priority");
  assert.equal(gallery.details.expected_value, 1);
  assert.equal(gallery.details.observed_value, 1);
  assert.equal(gallery.details.readback_ok, true);
});

test("manual sync explicitly reports partial gallery capability without masking format success", async () => {
  const harness = makeHostHarness();
  const styles = collection();
  delete styles.entries.get("Normal").Visibility;
  harness.document.Styles = styles.Styles;
  await harness.runtime.runCommand("sync_quick_styles", {
    ...requestContext("sync_quick_styles", "req-gallery-partial"),
    format_config: config(),
  });
  assert.equal(harness.runtime.getStateSnapshot().stage, "quick_styles_completed");
  assert.equal(harness.runtime.getStateSnapshot().quick_styles_auto_sync.status, "PARTIAL");
  assert.equal(styles.entries.get("Normal").Font.Size, 16);
});

test("WPS startup reaches READY without loading profiles or touching native styles", async () => {
  const styles = collection();
  const harness = makeHostHarness({
    routeOverride: ({ path }) => path === "/v1/format/profiles/active"
      ? { ok: false, status: 503, payload: { ok: false, error_code: "PROFILE_UNAVAILABLE" } }
      : null,
  });
  harness.document.Styles = styles.Styles;
  harness.document.ReadOnly = true;
  harness.runtime.start();
  await harness.waitForBridgeReady();
  const state = harness.runtime.getStateSnapshot();
  assert.equal(state.status, "READY");
  assert.equal(state.host_ready, true);
  assert.equal(state.quick_styles_auto_sync, null);
  assert.equal(harness.startupProfileCalls.length, 0);
  assert.equal(styles.entries.get("Normal").Font.Size, 12);
  assert.equal(styles.entries.get("Heading1").Font.NameFarEast, "宋体");
  assert.equal(harness.events().some((event) => event.startsWith("quick_styles.")), false);
  assert.ok(harness.events().includes("host.start.completed"));
  harness.runtime.start();
  assert.equal(harness.startupProfileCalls.length, 0);
});

test("panel_ready keeps its lifecycle but never requests a profile or mutates styles", async () => {
  const harness = makeHostHarness({
    routeOverride: ({ path }) => path === "/v1/format/profiles/active"
      ? { ok: false, status: 503, payload: { ok: false, error_code: "PROFILE_UNAVAILABLE" } }
      : null,
  });
  const styles = collection();
  harness.document.Styles = styles.Styles;
  harness.runtime.start();
  await harness.waitForBridgeReady();
  harness.runtime.handleRibbonAction("panel");
  await harness.runtime.runCommand("panel_ready", requestContext("panel_ready", "panel-without-style-sync"));
  assert.equal(harness.runtime.getStateSnapshot().active_request.request_status, "PASS");
  assert.equal(harness.startupProfileCalls.length, 0);
  assert.equal(styles.entries.get("Normal").Font.Size, 12);
  assert.equal(harness.events().some((event) => event.startsWith("quick_styles.")), false);
  assert.ok(harness.events().includes("panel_ready.completed"));
});

test("startup and panel_ready do not trigger legacy paragraph migration in a large document", async () => {
  const harness = makeHostHarness();
  const styles = collection();
  harness.document.Styles = styles.Styles;
  const paragraphs = harness.document.Paragraphs;
  Object.defineProperty(paragraphs, "Count", {
    configurable: true,
    get() { throw new Error("FULL_PARAGRAPH_SCAN_MUST_NOT_RUN_DURING_STARTUP"); },
  });
  harness.runtime.start();
  await harness.waitForBridgeReady();
  harness.runtime.handleRibbonAction("panel");
  await harness.runtime.runCommand("panel_ready", requestContext("panel_ready", "no-full-scan"));
  assert.equal(harness.runtime.getStateSnapshot().host_ready, true);
  assert.equal(harness.runtime.getStateSnapshot().active_request.request_status, "PASS");
  assert.equal(harness.startupProfileCalls.length, 0);
  assert.equal(styles.entries.get("Normal").Font.Size, 12);
});

test("gallery diagnostics cover only native styles and leave unrelated broken properties alone", async () => {
  const doc = collection();
  const flags = { QuickStyle: true, Visibility: true, UnhideWhenUsed: true, Priority: 1 };
  doc.entries.set("legacy", { ...flags, BuiltIn: false, NameLocal: "Docxtool Heading" });
  const broken = { ...flags, BuiltIn: false, NameLocal: "Docxtool Body" };
  Object.defineProperty(broken, "Visibility", { get() { return true; }, set(_) {} });
  doc.entries.set("broken", broken);
  doc.entries.set("builtin", { ...flags, BuiltIn: true, NameLocal: "Docxtool Builtin" });
  doc.entries.set("unknown", { ...flags, NameLocal: "Docxtool Unknown" });
  doc.entries.set("user", { ...flags, BuiltIn: false, NameLocal: "Docxtoolish User" });
  const events = [];
  const result = (await module().update(doc, config(), (event, detail) => events.push({ event, detail })));
  assert.equal(result.gallery_complete, true);
  assert.equal(result.matched_style_count, 0);
  assert.equal(result.hidden_style_count, 0);
  assert.equal(result.failed_style_count, 0);
  assert.equal(events.some((record) => record.event === "quick_styles.gallery.failed"), false);
  assert.equal(events.filter((record) => record.event === "quick_styles.gallery.checked").length, 20);
  const priority = events.find((record) => record.event === "quick_styles.gallery.checked"
    && record.detail.style_key === "body" && record.detail.field_name === "Priority");
  assert.equal(priority.detail.expected_value, 1);
  assert.equal(priority.detail.observed_value, 1);
  assert.equal(priority.detail.readback_ok, true);
  for (const key of ["legacy", "broken", "builtin", "unknown", "user"]) assert.equal(doc.entries.get(key).QuickStyle, true);
  assert.equal(doc.entries.size, 10);
});

test("panel_ready does not touch WPS document lifecycle or style work", async () => {
  const styles = collection();
  const harness = makeHostHarness();
  harness.document.Styles = styles.Styles;
  harness.application.Documents.Add = () => { throw new Error("DOCUMENT_ADD_FORBIDDEN"); };
  harness.runtime.start();
  await harness.waitForBridgeReady();
  harness.runtime.handleRibbonAction("panel");
  const lifecycleBefore = harness.documentLifecycleCalls.length;
  const oldPath = harness.document.FullName;
  await harness.runtime.runCommand("panel_ready", requestContext("panel_ready", "no-document-or-style-work"));
  assert.equal(harness.runtime.getStateSnapshot().active_request.request_status, "PASS");
  assert.equal(harness.document.FullName, oldPath);
  assert.deepEqual(harness.documentLifecycleCalls.slice(lifecycleBefore), []);
  assert.equal(harness.startupProfileCalls.length, 0);
  assert.equal(styles.entries.get("Normal").Font.Size, 12);
  assert.equal(harness.events().some((event) => event.startsWith("quick_styles.")), false);
});

for (const mode of ["read_failed", "write_failed", "readback_failed"]) {
  test(`gallery ${mode} preserves formatting and reports PARTIAL with the actual boundary`, async () => {
    const doc = collection();
    let writing = false;
    Object.defineProperty(doc.entries.get("Normal"), "QuickStyle", {
      get() {
        if (mode === "read_failed" || (mode === "readback_failed" && writing)) throw new Error("UNSUPPORTED");
        return false;
      },
      set(value) {
        if (mode === "write_failed") throw new Error("READ_ONLY");
        writing = value;
      },
    });
    const events = [];
    const result = (await module().update(doc, config(), (event, detail) => events.push({ event, detail })));
    assert.equal(result.gallery_complete, false);
    assert.equal(doc.entries.get("Normal").Font.Size, 16);
    const failed = events.find((record) => record.event === "quick_styles.gallery.failed");
    assert.equal(failed.detail.failure_reason, mode);
    assert.equal(failed.detail.expected_value, true);
    if (mode === "readback_failed") assert.equal(failed.detail.observed_value, null);
    assert.equal(failed.detail.rollback_failed, mode === "write_failed");
    assert.equal(events.find((record) => record.event === "quick_styles.apply.completed").detail.readback_ok, false);
  });
}

test("TaskPane native-style failure keeps the restored manual button available", async () => {
  const harness = makeTaskpaneHarness({
    host_ready: true,
    status: "READY",
    updated_at: "1",
    quick_styles_auto_sync: { status: "FAIL", error_code: "WPS_QUICK_STYLES_UNAVAILABLE" },
  });
  await harness.flushAsync(40);
  assert.match(harness.elements.get("warnings").textContent, /同步未完成/);
  assert.match(harness.elements.get("warnings").textContent, /点击「同步WPS样式」/);
  assert.equal(harness.elements.has("sync_quick_styles"), true);
});

test("closing format settings synchronizes WPS built-in styles after profile changes", async () => {
  const harness = makeTaskpaneHarness({ host_ready: true, status: "READY", updated_at: "1" });
  await harness.flushAsync(30);
  const before = harness.getActiveFormatConfig();
  harness.context.Application.ShowDialog = () => {
    const changed = JSON.parse(JSON.stringify(before));
    changed.styles[1].font = "楷体_GB2312";
    harness.setActiveFormatConfig(changed);
  };
  harness.click("format_settings");
  await harness.flushAsync(90);
  const sync = harness.commandRequests.filter(({ command }) => command === "sync_quick_styles");
  assert.equal(sync.length, 1);
  assert.equal(sync[0].format_config.styles[1].font, "楷体_GB2312");
  assert.equal(harness.bridgeCalls.filter(({ path }) => path === "/v1/format/profiles/active").length, 1);
});

test("changing the Western letter font also triggers automatic style synchronization", async () => {
  const harness = makeTaskpaneHarness({ host_ready: true, status: "READY", updated_at: "1" });
  await harness.flushAsync(30);
  harness.context.Application.ShowDialog = () => {
    const changed = harness.getActiveFormatConfig();
    changed.styles[7].font = "Arial";
    harness.setActiveFormatConfig(changed);
  };
  harness.click("format_settings");
  await harness.flushAsync(90);
  assert.equal(harness.commandRequests.filter(({ command }) => command === "sync_quick_styles").length, 1);
});

test("TaskPane shows manual sync after panel_ready, without startup auto-sync", async () => {
  const html = await readFile(new URL("../../src/apps/wps/taskpane.html", import.meta.url), "utf8");
  assert.match(html, /id="sync_quick_styles"[^>]*>.*同步WPS样式/);
  assert.doesNotMatch(html, /id="health"|本机检测/);
  const harness = makeTaskpaneHarness({ host_ready: true, status: "READY", updated_at: "1" });
  await harness.flushAsync(30);
  harness.dispatchWindowEvent("load");
  harness.flushTimeouts();
  await harness.flushAsync(30);
  const panelRequest = harness.commandRequests.find(({ command }) => command === "panel_ready");
  assert.ok(panelRequest);
  harness.pushState({
    host_ready: true, status: "READY",
    active_request: { request_id: panelRequest.request_id, command: "panel_ready", request_status: "PASS" },
  });
  await harness.flushAsync(30);
  assert.equal(harness.elements.has("sync_quick_styles"), true);
  assert.equal(harness.elements.get("sync_quick_styles").disabled, false);
  assert.equal(harness.elements.get("clear_preview").disabled, false);
  harness.click("clear_preview");
  await harness.flushAsync(90);
  const commands = harness.commandRequests.filter(({ command }) => command === "clear_preview");
  assert.equal(commands.length, 1);
  assert.equal(harness.commandRequests.some(({ command }) => command === "sync_quick_styles"), false);
});

test("manual style sync button submits current profile once and waits for Host result", async () => {
  const harness = makeTaskpaneHarness({ host_ready: true, status: "READY", updated_at: "1" });
  await harness.flushAsync(30);
  harness.dispatchWindowEvent("load");
  harness.flushTimeouts();
  await harness.flushAsync(30);
  const panel = harness.commandRequests.find(({ command }) => command === "panel_ready");
  assert.ok(panel);
  assert.equal(harness.elements.get("sync_quick_styles").disabled, true);
  harness.pushState({
    host_ready: true, status: "READY",
    active_request: { request_id: panel.request_id, command: "panel_ready", request_status: "PASS" },
  });
  await harness.flushAsync(30);
  const changed = harness.getActiveFormatConfig();
  changed.styles[1].font = "楷体_GB2312";
  harness.setActiveFormatConfig(changed);
  harness.click("sync_quick_styles");
  await harness.flushAsync(70);
  const syncs = harness.commandRequests.filter(({ command }) => command === "sync_quick_styles");
  assert.equal(syncs.length, 1);
  assert.equal(syncs[0].format_config.styles[1].font, "楷体_GB2312");
  assert.equal(harness.elements.get("sync_quick_styles").disabled, true);
  assert.doesNotMatch(harness.elements.get("message").textContent, /已同步成功/);
  harness.pushState({
    host_ready: true, status: "PASS", message: "WPS 内置正文及标题快捷样式已同步。",
    active_request: { request_id: syncs[0].request_id, command: "sync_quick_styles", request_status: "PASS" },
  });
  await harness.flushAsync(30);
  assert.equal(harness.elements.get("sync_quick_styles").disabled, false);
  assert.match(harness.elements.get("message").textContent, /已同步/);
});

test("rapid manual sync clicks during an unresolved profile request never enqueue duplicate jobs", async () => {
  const harness = makeTaskpaneHarness(
    { host_ready: true, status: "READY", updated_at: "1" },
    { hangFormatInitialize: true },
  );
  await harness.flushAsync(30);
  harness.click("sync_quick_styles");
  await harness.flushAsync(15);
  assert.equal(harness.elements.get("sync_quick_styles").disabled, true);
  harness.click("sync_quick_styles");
  await harness.flushAsync(15);
  assert.equal(harness.commandRequests.filter(({ command }) => command === "sync_quick_styles").length, 0);
  const blocked = harness.logs.find(({ event, details }) =>
    event === "taskpane.request.blocked.busy" && details.command === "sync_quick_styles");
  assert.equal(blocked.details.reason, "preparing_request");
});

test("manual style-sync profile errors release the preparing lock and surface a real error", async () => {
  const harness = makeTaskpaneHarness(
    { host_ready: true, status: "READY", updated_at: "1" },
    { invalidJsonPath: "/v1/format/profiles/active" },
  );
  await harness.flushAsync(30);
  harness.dispatchWindowEvent("load");
  harness.flushTimeouts();
  await harness.flushAsync(30);
  const panel = harness.commandRequests.find(({ command }) => command === "panel_ready");
  harness.pushState({ host_ready: true, status: "READY",
    active_request: { request_id: panel.request_id, command: "panel_ready", request_status: "PASS" } });
  await harness.flushAsync(30);
  harness.click("sync_quick_styles");
  await harness.flushAsync(70);
  assert.equal(harness.commandRequests.filter(({ command }) => command === "sync_quick_styles").length, 0);
  assert.equal(harness.elements.get("sync_quick_styles").disabled, false);
  assert.match(harness.elements.get("message").textContent, /同步请求失败/);
  assert.ok(harness.events().includes("taskpane.request.prepare.failed"));
  harness.click("sync_quick_styles");
  await harness.flushAsync(40);
  assert.equal(harness.events().filter((event) => event === "taskpane.request.prepare.failed").length, 2);
});

test("unchanged styles and unrelated page edits still synchronize native styles", async () => {
  const harness = makeTaskpaneHarness({ host_ready: true, status: "READY", updated_at: "1" });
  await harness.flushAsync(30);
  harness.context.Application.ShowDialog = () => {
    const changed = harness.getActiveFormatConfig();
    changed.page.margin_top_cm = 4.5;
    harness.setActiveFormatConfig(changed);
  };
  harness.click("format_settings");
  await harness.flushAsync(90);
  assert.equal(harness.commandRequests.filter(({ command }) => command === "sync_quick_styles").length, 1);
});


test("native lookup succeeds without reading the full style count or numeric items", async () => {
  const doc = collection();
  const lookups = [];
  Object.defineProperty(doc.Styles, "Count", { get() { throw new Error("FULL_SCAN_FORBIDDEN"); } });
  const original = doc.Styles.Item;
  doc.Styles.Item = (key) => {
    lookups.push(key);
    if (typeof key === "number" && key > 0) throw new Error("NUMERIC_ENUMERATION_FORBIDDEN");
    return original(key);
  };
  const events = [];
  const result = await module().update(doc, config(), (event) => events.push(event));
  assert.equal(result.style_count, 5);
  assert.equal(result.gallery_complete, true);
  assert.deepEqual(lookups, [-1, "正文", "Normal", -2, "标题 1", "heading 1", "Heading1",
    -3, "标题 2", "heading 2", "Heading2", -4, "标题 3", "heading 3", "Heading3",
    -5, "标题 4", "heading 4", "Heading4"]);
  assert.equal(events.some(event => event.startsWith("quick_styles.gallery.scan.")), false);
});

test("gallery logs enter the property setter before a native write blocks or throws", async () => {
  const doc = collection();
  const events = [];
  const heading = doc.entries.get("Heading4");
  const writeCheckpoints = [];
  Object.defineProperty(heading, "Priority", { get() { return 99; }, set() {
    writeCheckpoints.push(events.at(-1));
    throw new TypeError("private-user-path");
  } });
  const result = (await module().update(doc, config(), (event, detail) => events.push({ event, detail })));
  assert.equal(result.gallery_complete, false);
  assert.deepEqual(writeCheckpoints.map(({ event, detail }) => [event, detail.field_name, detail.stage]), [
    ["quick_styles.gallery.operation.start", "Priority", "property_write"],
    ["quick_styles.gallery.operation.start", "Priority", "property_rollback"],
  ]);
  const failed = events.find(({ event, detail }) => event === "quick_styles.gallery.failed" && detail.style_key === "heading4");
  assert.equal(failed.detail.stage, "property_write");
  assert.equal(failed.detail.failure_reason, "write_failed");
  assert.equal(failed.detail.rollback_failed, true);
  assert.equal(failed.detail.error_type, "TypeError");
  assert.ok(events.some(({ event }) => event === "quick_styles.apply.completed"));
  assert.equal(JSON.stringify(events).includes("private-user-path"), false);
});

test("native ID lookup needs exactly five items even in a 548-style collection", async () => {
  const doc = collection();
  const ids = ["Normal", "Heading1", "Heading2", "Heading3", "Heading4"];
  for (let i = 0; i < 543; i++) doc.entries.set(`other-${i}`, { get BuiltIn() { throw new Error("UNRELATED_STYLE_READ"); } });
  const lookups = [];
  doc.Styles.Item = key => { lookups.push(key); return doc.entries.get(ids[-key - 1]); };
  const result = await module().update(doc, config());
  assert.deepEqual(lookups, [-1, -2, -3, -4, -5]);
  assert.equal(result.style_count, 5);
  assert.equal(result.gallery_complete, true);
});

test("paragraph scanning checkpoints are batched and preserve read-before-write", async () => {
  const doc = collection();
  const normal = doc.entries.get("Normal");
  const events = [];
  doc.Paragraphs = { get Count() {
    assert.equal(events.at(-1).event, "quick_styles.collection.read.start");
    assert.equal(events.at(-1).detail.field_name, "Count");
    return 201;
  }, Item() {
    assert.equal(normal.Font.Size, 12);
    return { Style: normal };
  } };
  const result = (await module().update(doc, config(), (event, detail) => events.push({ event, detail })));
  assert.equal(result.scanned_paragraph_count, 201);
  assert.deepEqual(events.filter(({ event }) => event === "quick_styles.paragraphs.scan.progress").map(({ detail }) => detail.host_paragraph_index), [0, 100, 200]);
  assert.ok(events.find(({ event }) => event === "quick_styles.apply.completed").detail.duration_ms >= 0);
});

test("large paragraph migration yields to UI timers without scanning or hiding any of 548 styles", async () => {
  const doc = collection();
  for (let i = 0; i < 543; i++) doc.entries.set(`custom-${i}`, {
    BuiltIn: false, NameLocal: i < 36 ? `Docxtool hidden ${i}` : `User style ${i}`,
    QuickStyle: true, Visibility: true, UnhideWhenUsed: true, Priority: 1,
  });
  let scanned = 0;
  let heartbeatAt = null;
  doc.Paragraphs = { Count: 548, Item() { scanned++; return { Style: doc.entries.get("Normal") }; } };
  const result = await module().update(doc, config(), event => {
    if (event === "quick_styles.paragraphs.scan.start") setTimeout(() => { heartbeatAt = scanned; }, 0);
  });
  assert.ok(heartbeatAt > 0 && heartbeatAt < 548, `timer ran at ${heartbeatAt}`);
  assert.equal(scanned, 548);
  assert.equal(result.hidden_style_count, 0);
  assert.equal(result.gallery_complete, true);
  for (let i = 0; i < 543; i++) {
    const style = doc.entries.get(`custom-${i}`);
    assert.deepEqual([style.QuickStyle, style.Visibility, style.UnhideWhenUsed, style.Priority], [true, true, true, 1]);
  }
});

test("already correct gallery properties need only one native read, changed properties still read back", async () => {
  const doc = collection();
  let reads = 0;
  let writes = 0;
  Object.defineProperty(doc.entries.get("Normal"), "QuickStyle", {
    get() { reads++; return true; }, set() { writes++; },
  });
  await module().update(doc, config());
  assert.equal(reads, 1);
  assert.equal(writes, 0);
});

test("a failure after several async migration batches restores paragraphs and native styles", async () => {
  const doc = collection();
  const old = legacyStyles(doc)[0];
  const paragraphs = Array.from({ length: 50 }, () => ({ Style: old }));
  Object.defineProperty(paragraphs[30], "Style", { get() { return old; }, set() {} });
  doc.Paragraphs = { Count: paragraphs.length, Item(index) { return paragraphs[index - 1]; } };
  const events = [];
  await assert.rejects(module().update(doc, config(), (event, detail) => events.push({ event, detail })), /WPS_QUICK_STYLES_WRITE_FAILED/);
  assert.equal(doc.entries.get("Normal").Font.Size, 12);
  assert.equal(doc.entries.get("Heading4").Priority, 99);
  assert.ok(paragraphs.every(paragraph => paragraph.Style === old));
  assert.equal(events.find(({ event }) => event === "quick_styles.rollback.completed").detail.rollback_failed, false);
});

for (const source of ["manual"]) {
  for (const change of ["document_changed", "document_closed", "host_invalidated"]) {
    test(`${source}: ${change} after native writes stops all further writes and never reports success`, async () => {
      const harness = makeHostHarness({ routeOverride: ({ path }) => path === "/v1/format/profiles/active"
        ? { payload: { ok: true, data: { active_profile: { format_config: config() } } } } : null });
      const doc = collection();
      harness.document.Styles = doc.Styles;
      let stoppedAt = 0;
      let writes = 0;
      let writesAtCancel;
      let size = 12;
      Object.defineProperty(doc.entries.get("Normal").Font, "Size", {
        get() { return size; }, set(value) { writes++; size = value; },
      });
      const other = collection();
      const originalTimeout = harness.context.setTimeout;
      harness.context.setTimeout = (callback, ...args) => {
        if (writes > 0 && !stoppedAt) {
          stoppedAt = writes;
          writesAtCancel = writes;
          if (change === "host_invalidated") harness.context.DocxToolHostRuntime = {};
          else harness.application.ActiveDocument = change === "document_closed" ? null
            : { ...harness.document, FullName: "D:\\other.docx", Styles: other.Styles };
        }
        return originalTimeout(callback, ...args);
      };
      if (source === "startup") {
        harness.runtime.start();
        await harness.flushAsync(600);
        if (change === "host_invalidated") {
          assert.equal(harness.runtime.getBridgeReady(), false);
          assert.equal(harness.events().includes("host.start.completed"), false);
        } else {
          await harness.waitForBridgeReady();
          assert.equal(harness.runtime.getStateSnapshot().quick_styles_auto_sync.status, "SKIPPED");
        }
      } else {
        const command = source === "manual" ? "sync_quick_styles" : "panel_ready";
        const execution = harness.runtime.runCommand(command, { ...requestContext(command, `${source}-${change}`), format_config: config() });
        if (source === "manual" || change === "host_invalidated") await assert.rejects(execution, /WPS_QUICK_STYLES_CANCELLED/);
        else await execution;
      }
      assert.ok(stoppedAt > 0);
      assert.equal(writes, writesAtCancel);
      assert.equal(other.entries.get("Normal").Font.Size, 12);
      assert.equal(harness.events().includes("quick_styles.gallery.scan.completed"), false);
      assert.equal(harness.events().includes("quick_styles.apply.completed"), false);
      assert.equal(harness.events().includes("quick_styles.apply.cancelled"), true);
      if (change === "host_invalidated") assert.equal(harness.events().includes("host.command.completed"), false);
    });
  }
}
