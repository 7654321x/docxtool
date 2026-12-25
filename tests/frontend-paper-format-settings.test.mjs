import assert from "node:assert/strict";
import test from "node:test";
import { readFile } from "node:fs/promises";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import vm from "node:vm";

const root = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const script = await readFile(join(root, "src", "frontend", "site", "assets", "paper-format-settings-core.js"), "utf8");
const wpsScript = await readFile(join(root, "src", "apps", "wps", "paper", "paper-format-settings-ui.js"), "utf8");
const webAdapterScript = await readFile(join(root, "src", "frontend", "site", "assets", "paper-format-settings-web-adapter.js"), "utf8");
assert.doesNotMatch(script, /EDITABLE_GLOBAL|EDITABLE_HEADER|EDITABLE_PROPERTIES/);
assert.doesNotMatch(script, /localStorage|fetch\(/);

function makeElement(id) {
  const listeners = new Map();
  return {
    id,
    dataset: {},
    disabled: false,
    textContent: "",
    value: "",
    _innerHTML: "",
    listeners,
    classList: { toggle() {} },
    addEventListener(name, callback) { listeners.set(name, callback); },
    querySelectorAll(selector) {
      if (id === "paperSettingsToc" && selector === "button") return [];
      if (id === "paperSectionContent" && selector === "[data-paper-path]") return this.controls;
      if (id === "paperSectionContent" && selector === "[data-paper-language]") return this.languages;
      return [];
    },
    querySelector(selector) { return this.languages.find(item => selector.includes(item.dataset.paperLanguage)) || null; },
    focus() {},
    set innerHTML(value) {
      this._innerHTML = value;
      this._renderCount = (this._renderCount || 0) + 1;
      this.controls = [...value.matchAll(/<(input|select)\b([^>]*data-paper-path="([^"]+)"[^>]*)>([\s\S]*?)(?=<\/select>|<)/g)].map(match => {
        const element = makeElement(match[3]);
        element.dataset.paperPath = match[3];
        element.type = /type="checkbox"/.test(match[2]) ? 'checkbox' : match[1];
        element.checked = /\schecked\b/.test(match[2]);
        element.value = match[2].match(/value="([^"]*)"/)?.[1] || '';
        element.nextElementSibling = { textContent: '' };
        return element;
      });
      this.languages = [...value.matchAll(/data-paper-language="([^"]+)"/g)].map(match => {
        const element = makeElement(match[1]);
        element.dataset.paperLanguage = match[1];
        return element;
      });
    },
    get innerHTML() { return this._innerHTML; },
  };
}

function createEditor({ store = null, core = script } = {}) {
  const ids = ["paperTemplateSelect", "paperSettingsToc", "paperResetButton", "paperCurrentTemplate", "paperTemplateMeta", "paperSettingsState", "paperSettingsSaveHint", "paperSectionNumber", "paperSectionTitle", "paperSectionDescription", "paperSectionContent"];
  const elements = new Map(ids.map(id => [id, makeElement(id)]));
  let stored = "";
  const context = {
    JSON, Map, Object, Set, String,
    document: { getElementById(id) { return elements.get(id) || null; } },
    localStorage: { getItem() { return stored || null; }, setItem(_key, value) { stored = value; } },
  };
  if (store) context.DocxToolTemplateStore = store;
  context.globalThis = context;
  vm.runInNewContext(core, context);
  vm.runInNewContext(webAdapterScript, context);
  return {
    api: context.WebPaperFormatSettings, elements, saved: () => stored,
    section(name) { elements.get('paperSettingsToc').listeners.get('click')({target:{closest:()=>({dataset:{paperSection:name}})}}); },
    language(name) { const button=elements.get('paperSectionContent').languages.find(item=>item.dataset.paperLanguage===name); button.listeners.get('click')(); },
    change(path, value) {
      const input=elements.get('paperSectionContent').controls.find(item=>item.dataset.paperPath===path);
      assert.ok(input, `Rendered control missing: ${path}`);
      if(input.type==='checkbox')input.checked=value;else input.value=String(value);
      input.listeners.get('change')({currentTarget:input});
    },
    html() { return elements.get('paperSectionContent').innerHTML; },
    renderCount() { return elements.get('paperSectionContent')._renderCount || 0; },
  };
}

const baseTemplate = {
  template_id: "dynamic",
  name: "动态模板",
  version: "1.0",
  global_settings: { page_size: "A4", orientation: "纵向", custom_scalar: "模板值", header: { enabled: false } },
  heading_rules: [],
  style_rules: {
    "正文_段落": { module: "正文", properties: { font: "宋体", newly_supported: "新字段" }, extra: {} },
  },
};

test("paper editor derives global and style fields from canonical template details", async () => {
  const editor = createEditor();
  editor.api.setCatalog([{ id: "dynamic", name: "动态模板", version: "1.0", details: baseTemplate }], "dynamic");
  assert.equal(editor.elements.get("paperSectionContent").innerHTML, "");
  assert.equal(editor.renderCount(), 0);
  editor.api.open("dynamic");
  assert.ok(editor.renderCount() > 0);
  assert.match(editor.elements.get("paperSectionContent").innerHTML, /data-paper-path="global_settings\.custom_scalar"/);
  assert.equal((await editor.api.save()).template_id, "dynamic");
  assert.equal(editor.saved(), "");
});

test("paper editor closes after save and ordinary close without rendering hidden content", async () => {
  const editor = createEditor();
  editor.api.setCatalog([{ id: "dynamic", name: "动态模板", details: baseTemplate }], "dynamic");
  editor.api.open("dynamic");
  editor.change("global_settings.custom_scalar", "已保存");
  const saved = await editor.api.save();
  const afterSave = editor.renderCount();
  assert.equal(saved.global_settings.custom_scalar, "已保存");

  editor.api.setCatalog([
    { id: "dynamic", name: "动态模板", details: baseTemplate },
    { id: "updated", name: "更新模板", details: { ...baseTemplate, global_settings: { ...baseTemplate.global_settings, custom_scalar: "更新" } } },
  ], "updated");
  editor.api.select("updated", { notify: false });
  assert.equal(editor.renderCount(), afterSave);

  editor.api.open("updated");
  assert.ok(editor.renderCount() > afterSave);
  const afterReopen = editor.renderCount();
  editor.api.close();
  editor.api.setCatalog([{ id: "updated", name: "更新模板", details: baseTemplate }], "updated");
  editor.api.select("updated", { notify: false });
  assert.equal(editor.renderCount(), afterReopen);
});

test("web paper save waits for IndexedDB before reporting success and closing", async () => {
  const persisted = [];
  let saveCallbackCount = 0;
  const editor = createEditor({
    store: {
      async savePaperOverlays(overlays) { persisted.push(JSON.parse(JSON.stringify(overlays))); },
    },
  });
  editor.api.configure({ onSave() { saveCallbackCount += 1; } });
  editor.api.setCatalog([{ id: "dynamic", name: "动态模板", details: baseTemplate }], "dynamic");
  editor.api.open("dynamic");
  editor.change("global_settings.custom_scalar", "已持久化");

  const saved = await editor.api.save();
  assert.equal(saved.global_settings.custom_scalar, "已持久化");
  assert.equal(saveCallbackCount, 1);
  assert.equal(persisted.length, 1);
  assert.equal(persisted[0].dynamic.global_settings.custom_scalar, "已持久化");
  assert.equal(editor.elements.get("paperSettingsState").textContent, "设置已保存");
});

test("web paper save keeps the draft and modal state when IndexedDB rejects", async () => {
  let saveCallbackCount = 0;
  const editor = createEditor({
    store: {
      async savePaperOverlays() { throw new Error("IDB_WRITE_FAILED"); },
    },
  });
  editor.api.configure({ onSave() { saveCallbackCount += 1; } });
  editor.api.setCatalog([{ id: "dynamic", name: "动态模板", details: baseTemplate }], "dynamic");
  editor.api.open("dynamic");
  editor.change("global_settings.custom_scalar", "待重试修改");

  await assert.rejects(editor.api.save(), /IDB_WRITE_FAILED/);
  assert.equal(saveCallbackCount, 0);
  assert.equal(editor.api.currentConfig().global_settings.custom_scalar, "待重试修改");
  assert.match(editor.elements.get("paperSettingsState").textContent, /本地保存失败/);
  assert.match(editor.elements.get("paperSettingsSaveHint").textContent, /修改仍保留/);
});

test("paper editor cancel closes and rolls back the current draft", () => {
  const editor = createEditor();
  editor.api.setCatalog([{ id: "dynamic", name: "动态模板", details: baseTemplate }], "dynamic");
  editor.api.open("dynamic");
  editor.change("global_settings.custom_scalar", "未保存");
  const beforeCancel = editor.renderCount();
  editor.api.cancel();
  editor.api.setCatalog([{ id: "dynamic", name: "动态模板", details: baseTemplate }], "dynamic");
  assert.equal(editor.renderCount(), beforeCancel);
  editor.api.open("dynamic");
  assert.notEqual(editor.api.currentConfig().global_settings.custom_scalar, "未保存");
});

test("paper editor does not treat immutable heading rules as editable fields", () => {
  const editor = createEditor();
  const details = structuredClone(baseTemplate);
  details.heading_rules = [{ node: "一级标题", level: 1, include_in_toc: true }];
  editor.api.setCatalog([{ id: "dynamic", name: "动态模板", details }], "dynamic");
  editor.api.open("dynamic");
  assert.doesNotMatch(editor.elements.get("paperSectionContent").innerHTML, /heading_rules/);
});

test('shared tables include fourth-level headings without inventing unsupported fields', () => {
  const editor=createEditor();
  const details=structuredClone(baseTemplate);
  details.style_rules['四级标题']={module:'标题',inherit:'正文_段落',properties:{font_size:'小四',outline_level:4}};
  editor.api.setCatalog([{id:'dynamic',name:'动态模板',details}], 'dynamic');
  editor.api.open('dynamic');
  editor.section('body');
  assert.match(editor.html(), /<th scope="row">四级标题<\/th>/);
  assert.match(editor.html(), /aria-label="四级标题 · 字体"/);
  assert.match(editor.html(), /data-paper-path="style_rules\.四级标题\.properties\.font_size"/);
  assert.doesNotMatch(editor.html(), /data-paper-path="style_rules\.四级标题\.properties\.bold"/);
  assert.match(editor.html(), /paper-editor-missing/);
  assert.match(editor.html(), /更多设置/);
  assert.match(editor.html(), /style_rules\.四级标题\.properties\.newly_supported/);
  const numbering=editor.html().match(/data-paper-panel="numbering"[\s\S]*?<\/table>/)[0];
  assert.doesNotMatch(numbering, /<th scope="row">正文<\/th>/);
});

test("Web and WPS paper settings group active template fields with related controls", async () => {
  const details = JSON.parse(await readFile(join(root, "src", "apps", "paper", "resources", "templates", "xizheng.json"), "utf8"));
  for (const core of [script, wpsScript]) {
    const editor = createEditor({ core });
    editor.api.setCatalog([{ id: "xizheng", name: "模板", details }], "xizheng");
    editor.api.open("xizheng");
    const header = editor.html().match(/<h4>页眉<\/h4>[\s\S]*?<\/section>/)[0];
    const footer = editor.html().match(/<h4>页脚与页码<\/h4>[\s\S]*?<\/section>/)[0];
    assert.match(header, /global_settings\.header_distance/);
    assert.match(footer, /global_settings\.footer_distance/);
    assert.doesNotMatch(footer, /header_distance/);

    editor.section("references");
    const reference = editor.html().match(/data-paper-panel="paragraph"[\s\S]*?<\/table>/)[0];
    assert.match(reference, /data-paper-path="style_rules\.参考文献_条目\.extra\.hanging_indent"/);
    assert.match(reference, /data-paper-path="style_rules\.参考文献_条目\.properties\.text_indent_before"/);
    assert.doesNotMatch(reference, /paper-column-blank_before/);
    editor.change("style_rules.参考文献_条目.extra.hanging_indent", "2.5字符");
    assert.equal(editor.api.currentConfig().style_rules["参考文献_条目"].extra.hanging_indent, "2.5字符");

    editor.section("cover");
    const cover = editor.html().match(/data-paper-panel="paragraph"[\s\S]*?<\/table>/)[0];
    assert.match(cover, /data-paper-path="style_rules\.学校名称\.properties\.blank_before"/);
    assert.match(cover, /data-paper-path="style_rules\.论文题目\.properties\.blank_after"/);
    const overlay = await editor.api.save();
    assert.equal(overlay.style_rules["参考文献_条目"].extra.hanging_indent, "2.5字符");
    editor.api.cancel();
    editor.api.open("xizheng");
    assert.equal(editor.api.currentConfig().style_rules["参考文献_条目"].extra.hanging_indent, "2.5字符");
  }
});

test('paper editor renders extended format field labels in Chinese', () => {
  const editor=createEditor();
  const details=structuredClone(baseTemplate);
  details.style_rules['中文摘要_标题']={module:'摘要',properties:{},extra:{auto_page_break:true}};
  details.style_rules['中文摘要_关键词']={module:'摘要',properties:{prefix_label:'关键词：'}};
  details.style_rules['目录_总标题']={module:'目录',properties:{},extra:{show_page_numbers:true}};
  details.style_rules['参考文献_条目']={module:'参考文献',properties:{text_indent_before:'0字符'},extra:{restart_each_page:true}};
  details.style_rules['图片_标题']={module:'图表',properties:{numbering_format:'图{n}'},extra:{position:'下方',english_numbering_format:'Fig{n}',include_chapter_number:false}};
  details.style_rules['公式']={module:'公式',properties:{numbering_format:'({n})'},extra:{number_position:'右侧制表位',number_alignment:'右对齐',separator:'制表符'}};
  editor.api.setCatalog([{id:'dynamic',name:'动态模板',details}], 'dynamic');
  editor.api.open('dynamic');

  editor.section('abstract');
  assert.match(editor.html(), /自动分页/);
  assert.match(editor.html(), /前缀文字/);
  editor.section('toc');
  assert.match(editor.html(), /显示页码/);
  editor.section('references');
  assert.match(editor.html(), /文本前缩进/);
  assert.match(editor.html(), /每页重新编号/);
  editor.section('objects');
  assert.match(editor.html(), /位置/);
  assert.match(editor.html(), /英文编号格式/);
  assert.match(editor.html(), /包含章节编号/);
  assert.match(editor.html(), /编号位置/);
  assert.match(editor.html(), /编号对齐方式/);
  assert.match(editor.html(), /分隔符/);
  assert.doesNotMatch(editor.html(), /english numbering format|include chapter number|number position|number alignment/);
});

test('page fields pair in a stable order and empty header groups are omitted', () => {
  const editor=createEditor();
  const details=structuredClone(baseTemplate);
  details.global_settings={margin_right:'2cm',margin_top:'3cm',page_size:'A4',margin_bottom:'2cm',margin_left:'2cm',orientation:'纵向',custom_scalar:'保留'};
  editor.api.setCatalog([{id:'dynamic',name:'动态模板',details}], 'dynamic');
  editor.api.open('dynamic');
  const paths=[...editor.html().matchAll(/data-paper-path="global_settings\.([^"]+)"/g)].map(match=>match[1]);
  assert.deepEqual(paths,['page_size','orientation','margin_top','margin_bottom','margin_left','margin_right','custom_scalar']);
  assert.doesNotMatch(editor.html(), /<h4>页眉<\/h4>|paper-editor-table-head/);
});

test('inherited numeric edits stay numeric and drafts survive section and language switches', async () => {
  const editor=createEditor();
  const details=structuredClone(baseTemplate);
  details.style_rules['正文_段落'].properties.line_spacing=1.5;
  details.style_rules['正文_段落'].properties.bold=false;
  details.style_rules['四级标题']={module:'标题',inherit:'正文_段落',properties:{outline_level:4}};
  details.style_rules['中文摘要_正文']={module:'摘要',inherit:'正文_段落'};
  details.style_rules['英文摘要_正文']={module:'摘要',inherit:'正文_段落'};
  editor.api.setCatalog([{id:'dynamic',name:'动态模板',details}], 'dynamic');
  editor.api.open('dynamic');
  editor.section('body');
  editor.change('style_rules.四级标题.properties.line_spacing','2');
  editor.change('style_rules.四级标题.properties.bold',true);
  editor.section('abstract');
  editor.change('style_rules.中文摘要_正文.properties.line_spacing','1.8');
  editor.language('英文');
  editor.change('style_rules.英文摘要_正文.properties.line_spacing','1.6');
  editor.section('page');
  const saved=JSON.parse(JSON.stringify(await editor.api.save()));
  assert.deepEqual(saved,{template_id:'dynamic',style_rules:{
    '四级标题':{properties:{line_spacing:2,bold:true}},
    '中文摘要_正文':{properties:{line_spacing:1.8}},
    '英文摘要_正文':{properties:{line_spacing:1.6}},
  }});
  editor.api.open('dynamic');
  editor.section('body');
  editor.change('style_rules.四级标题.properties.line_spacing','3');
  editor.api.cancel();
  editor.api.open('dynamic');
  assert.deepEqual(JSON.parse(JSON.stringify(await editor.api.save())),saved);
  editor.api.open('dynamic');
  editor.elements.get('paperResetButton').listeners.get('click')();
  assert.deepEqual(JSON.parse(JSON.stringify(await editor.api.save())),{template_id:'dynamic'});
});

for(const id of ['science_general','xizheng']){
  test(`${id}: all inherited scalar fields remain reachable once within their module`,async()=>{
    const details=JSON.parse(await readFile(join(root,'src/apps/paper/resources/templates',id+'.json'),'utf8'));
    const editor=createEditor();
    editor.api.setCatalog([{id,name:details.name,details}],id);
    editor.api.open(id);
    function effective(name){const rule=details.style_rules[name];const parent=rule.inherit?effective(rule.inherit):{};return {properties:{...parent.properties,...rule.properties},extra:{...parent.extra,...rule.extra}};}
    const sections={cover:['封面'],abstract:['摘要'],toc:['目录'],body:['正文','标题'],references:['参考文献'],appendix:['附录'],objects:['图表','公式']};
    for(const [section,modules] of Object.entries(sections)){
      editor.section(section);
      const documents=[];
      if(section==='abstract'){
        editor.language('中文');documents.push(editor.html());
        editor.language('英文');documents.push(editor.html());
      }else documents.push(editor.html());
      const paths=documents.flatMap(html=>[...html.matchAll(/data-paper-path="([^"]+)"/g)].map(match=>match[1]));
      assert.equal(new Set(paths).size,paths.length,`${section}: duplicate controls`);
      for(const [name,rule] of Object.entries(details.style_rules)){
        if(!modules.includes(rule.module))continue;
        for(const [container,fields] of Object.entries(effective(name))){
          for(const [key,value] of Object.entries(fields)){
            if(value===null||['string','number','boolean'].includes(typeof value))assert.ok(paths.includes(`style_rules.${name}.${container}.${key}`),`${name}.${container}.${key}`);
          }
        }
      }
    }
  });
}
