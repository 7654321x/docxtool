import assert from "node:assert/strict";
import test from "node:test";
import { readFile } from "node:fs/promises";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import vm from "node:vm";

const __dirname = dirname(fileURLToPath(import.meta.url));
const root = resolve(__dirname, "..");
const html = await readFile(join(root, "src", "frontend", "site", "format.html"), "utf8");
assert.ok(
  /<script src="\/assets\/format\.js\?v=[0-9a-f]{16}" defer><\/script>/.test(html),
  "format.html should load the extracted formatting script",
);
const formatScript = await readFile(join(root, "src", "frontend", "site", "assets", "format.js"), "utf8");
assert.ok(formatScript.trim().length > 0, "format.js should contain the formatting script");
const officialScript = await readFile(join(root, "src", "frontend", "site", "assets", "official-format-settings-core.js"), "utf8");
const officialWebAdapter = await readFile(join(root, "src", "frontend", "site", "assets", "official-format-settings-web-adapter.js"), "utf8");
const officialHtml = await readFile(join(root, "src", "frontend", "site", "assets", "official-format-settings.html"), "utf8");
const officialCss = await readFile(join(root, "src", "frontend", "site", "assets", "official-format-settings.css"), "utf8");
const formatCss = await readFile(join(root, "src", "frontend", "site", "assets", "format.css"), "utf8");
const paperCore = await readFile(join(root, "src", "frontend", "site", "assets", "paper-format-settings-core.js"), "utf8");
const paperWebAdapter = await readFile(join(root, "src", "frontend", "site", "assets", "paper-format-settings-web-adapter.js"), "utf8");
const paperHtml = await readFile(join(root, "src", "frontend", "site", "assets", "paper-format-settings.html"), "utf8");
const settingsHtml = html;

const toolCss = await readFile(join(root, "src", "frontend", "site", "assets", "format-tool.css"), "utf8");
const siteCss = await readFile(join(root, "src", "frontend", "site", "assets", "site.css"), "utf8");
const downloadCss = await readFile(join(root, "src", "frontend", "site", "assets", "download.css"), "utf8");
const vueUpload = await readFile(join(root, "src", "frontend", "format-app", "src", "components", "UploadPanel.vue"), "utf8");
const vueTypes = await readFile(join(root, "src", "frontend", "format-app", "src", "components", "FormatTypeSelector.vue"), "utf8");

for (const [label, receipt, expectedReason] of [
  ["broken JSON", () => Promise.reject(new SyntaxError()), "invalid_json"],
  ["missing task id", async () => ({}), "invalid_task_id"],
  ["valid task id", async () => ({ task_id: "5043ee4c-5092-4293-a7f9-b567635dae63" }), null],
]) {
  test("Web upload handles " + label + " without using stale progress", async () => {
    const source = formatScript.slice(formatScript.indexOf("async function upload(f)"), formatScript.indexOf("function triggerDownload"));
    const urls = [];
    const phases = [];
    const warnings = [];
    const context = vm.createContext({
      uploadInProgress: false, maxUploadSizeMb: 10, document_type: "official",
      publishShell() {}, updateFormatContext() {}, renderFormatTypes() {},
      setTaskPhase(phase) { phases.push(phase); },
      ensureOfficialSettingsReady: async () => {}, safeCollectConfig: () => ({}),
      getWebDeviceId() {}, templateStore: [], currentPresetId: "", normalizePresetId: x => x,
      document: { getElementById: () => null }, templateType: () => "builtin", base64UrlJson: () => "e30",
      console: { warn: (...args) => warnings.push(args) }, warnSuffix: () => "", friendlyError: x => x,
      api: x => x, setTimeout: callback => callback(),
      async fetch(url) {
        urls.push(url);
        if (url === "/upload") return { ok: true, status: 200, json: receipt };
        return { ok: true, json: async () => ({ status: "failed", message: "intentional test terminal state" }) };
      },
    });
    await vm.runInContext(source + ' ;upload({name: "sample.docx", size: 100})', context);
    assert.equal(context.uploadInProgress, false);
    assert.equal(phases.at(-1), "failed");
    if (expectedReason) {
      assert.deepEqual(urls, ["/upload"]);
      assert.equal(warnings[0][0], "[WEB][upload] web.upload.receipt.invalid");
      assert.equal(warnings[0][1].reason, expectedReason);
      assert.equal(phases.includes("queued"), false);
    } else {
      assert.ok(urls[1]?.startsWith("/v2/status/5043ee4c-5092-4293-a7f9-b567635dae63?"));
      assert.equal(warnings.length, 0);
    }
  });
}

test("Full-width workspace keeps settings as a modal and moves actions to the compact footer", () => {
  assert.match(html, /class="format-fullwidth-container"/);
  assert.match(html, /id="formatActionsHost"/);
  assert.match(html, /id="homeTemplateSelect"/);
  assert.match(html, /id="paperRuleTemplateSelect"/);
  assert.match(html, /id="settingsModal" role="dialog"/);
  assert.doesNotMatch(html, /class="page-hero format-hero"/);
  assert.match(html, /format-tool\.css\?v=/);
  assert.match(toolCss, /\.format-workspace\{display:flex;flex-direction:column/);
  assert.match(toolCss, /\.format-upload-section\{display:flex;flex-direction:column/);
  assert.match(toolCss, /\.format-text-editor\{display:block;width:100%/);
  assert.match(toolCss, /@media\(max-width:640px\)/);
});

test("Formatting home shares the download page palette without shrinking the editor", () => {
  assert.match(html, /class="format-brand-group">\s*<a class="brand"[\s\S]*?<\/a>\s*<h1 id="format-page-title">在线排版<\/h1>/);
  assert.match(vueUpload, /上传 Word<\/button>\s*<\/div>/);
  assert.doesNotMatch(vueUpload, /class="format-input-description"/);
  assert.match(siteCss, /--primary:#174c43;--primary-hover:#236458/);
  assert.match(downloadCss, /\.download-page\{background:var\(--bg\)\}/);
  assert.match(toolCss, /\.format-shell\{[^}]*background:var\(--bg\)\}/);
  assert.match(toolCss, /\.format-shell \.site-header>\.container\{width:var\(--workspace-width\)/);
  assert.match(toolCss, /--workspace-width:min\(1360px,calc\(100% - 48px\)\)/);
  assert.match(toolCss, /\.format-type-tab\.active\{[^}]*background:var\(--primary-bg\)/);
  assert.match(siteCss, /\.btn\{[^}]*background:var\(--primary\)/);
  assert.doesNotMatch(toolCss, /\.format-vue-primary-actions \.btn-primary\{[^}]*background:/);
  assert.match(toolCss, /\.format-text-editor:focus\{[^}]*border-color:var\(--primary\)/);
  assert.doesNotMatch(toolCss, /#1758ec|#175bf2|#1a58e7|#eaf1ff/);
  assert.match(toolCss, /@media\(max-width:900px\)/);
  assert.match(toolCss, /@media\(max-width:640px\)/);
  assert.match(toolCss, /@media\(prefers-reduced-motion:reduce\)/);
});

test("Formatting UI provides document type choices, paste/upload modes and preserved settings", () => {
  assert.match(vueTypes, /:aria-pressed="type.id === selectedId"/);
  assert.match(vueTypes, /class="format-type-tab"/);
  assert.match(vueUpload, /粘贴文字/);
  assert.match(vueUpload, /上传 Word/);
  assert.match(vueUpload, /start-text-format/);
  assert.match(vueUpload, /send\('open-settings'\)/);
  assert.match(vueUpload, /Teleport to="#formatActionsHost"/);
  assert.match(officialHtml, /id="templateSelect"/);
  assert.match(settingsHtml, /id="paperSettingsView"/);
});

test("Official Web table dimensions use a responsive two-column row", () => {
  const tableRow = officialHtml.match(/<div class="table-dimensions-grid">([\s\S]*?)<\/div>\s*<\/div>\s*<\/section>/);
  assert.ok(tableRow, "table dimensions must share the same row");
  assert.match(tableRow[1], /<label for="tableWidthPct">表格宽度<\/label>/);
  assert.match(tableRow[1], /<label for="tableCellMarginCm">单元格内边距<\/label>/);
  assert.match(officialCss, /\.official-settings-root \.table-dimensions-grid\s*\{[^}]*grid-template-columns:repeat\(2,minmax\(0,1fr\)\)/s);
  assert.match(officialCss, /@media\s*\(max-width:620px\)\s*\{[^}]*\.official-settings-root \.table-dimensions-grid\s*\{grid-template-columns:minmax\(0,1fr\)\}/s);
});

test("Official Web template add flow uses real custom templates without legacy placeholders", () => {
  assert.doesNotMatch(officialScript, /id:'custom',name:'自定义设置'/);
  assert.match(officialWebAdapter, /DEFAULT_CUSTOM_TEMPLATE_NAME='自定义设置'/);
  assert.match(officialWebAdapter, /function nextCustomTemplateName\(\)/);
  assert.match(officialWebAdapter, /suffix\+=1/);
  assert.doesNotMatch(officialWebAdapter, /openTemplateCreateDialog|templateCreateModal|trim\(\)\|\|\'新的排版模板\'/);
  assert.doesNotMatch(formatScript, /templateCreateModal|closeTemplateCreateDialog/);
  assert.match(officialHtml, /data-action="create-template">＋ 添加模板<\/button>/);
  assert.doesNotMatch(officialHtml, /data-action="save-(?:new-)?template"/);
  assert.match(officialHtml, /id="wpsProfileDelete"[^>]*data-action="delete-template"[^>]*disabled/);
  assert.doesNotMatch(officialHtml.match(/<button id="wpsProfileDelete"[^>]*>/)?.[0] || "", /\shidden(?:\s|>)/);
  assert.match(officialHtml, /data-action="save">保存设置<\/button>/);
  assert.doesNotMatch(officialWebAdapter, /querySelector\('\[data-action="save-template"\]'\)/);
  assert.match(officialWebAdapter, /deleteButton\.hidden=false;deleteButton\.disabled=!custom/);
  assert.doesNotMatch(settingsHtml, /data-action="save-(?:new-)?template"/);
  assert.match(settingsHtml, /data-action="delete-template"/);
  assert.doesNotMatch(settingsHtml, /id="templateCreateModal"|value="新的排版模板"/);
});

test("Official Web template operation errors have an accessible Web-only dialog region", () => {
  assert.match(officialHtml, /id="webTemplateOperationError"[^>]*role="alert"[^>]*aria-live="assertive"[^>]*hidden/);
  assert.match(officialCss, /body:not\(\[data-host="wps"\]\) \.web-only-inline:not\(\[hidden\]\)/);
  assert.match(officialCss, /\.web-only-inline\s*\{\s*display:\s*none !important/);
  assert.match(officialCss, /\.official-settings-root > \.template-operation-error:not\(\[hidden\]\)/);
  assert.match(officialWebAdapter, /function showTemplateOperationError\(operation,stage='unexpected',message=''\)/);
  assert.doesNotMatch(officialWebAdapter, /status\(error\?\.message\|\|/);
});

test("Official Web embeds WPS-named page header/footer margin controls", () => {
  const embedded = html.split("<!-- DOCXTOOL_EMBED_OFFICIAL_SETTINGS_START -->")[1]
    .split("<!-- DOCXTOOL_EMBED_OFFICIAL_SETTINGS_END -->")[0].trim();
  assert.equal(embedded, officialHtml.trim());
  assert.match(officialHtml, /<label for="headerTopCm">页眉上边距（厘米）<\/label><input id="headerTopCm" type="number"[^>]*value="1.50"/);
  assert.match(officialHtml, /<label for="footerBottomCm">页脚下边距（厘米）<\/label><input id="footerBottomCm" type="number"[^>]*value="2.50"/);
  assert.match(officialScript, /header_top_cm:collectPageDistance\('headerTopCm'/);
  assert.match(officialScript, /footer_bottom_cm:collectPageDistance\('footerBottomCm'/);
  assert.match(officialScript, /setPageDistance\('headerTopCm',page.header_top_cm,1.5\)/);
  assert.match(officialScript, /setPageDistance\('footerBottomCm',page.footer_bottom_cm,2.5\)/);
});

test("Official Web page layout keeps margins first and like settings in three rows", () => {
  const markup=officialHtml.split('class="official-form-grid official-form-grid-4 page-layout-grid">')[1];
  assert.ok(markup);
  const actual=[...markup.matchAll(/^\s*<div class="field[^"]*"><label for="([^"]+)"/gm)].slice(0,11).map(x=>x[1]);
  assert.deepEqual(actual,["marginTop","marginBottom","marginLeft","marginRight","paperSize","lineSpacing","linesPerPage","charsPerLine","gridAlign","spaceBefore","spaceAfter"]);
  assert.match(officialCss,/#settingGlobal \.official-form-grid-4\.page-layout-grid\{\s*grid-template-columns:repeat\(4,minmax\(0,1fr\)\)/);
  assert.match(officialCss,/#settingGlobal \.page-layout-grid \.line-spacing-field\{\s*grid-column:auto/);
  assert.match(officialCss,/#settingGlobal \.page-layout-grid \.page-grid-wide\{\s*grid-column:span 2/);
});

test("Official Web fixed line spacing supports compact decimal entry without shortcut controls", () => {
  const embedded = html.split("<!-- DOCXTOOL_EMBED_OFFICIAL_SETTINGS_START -->")[1]
    .split("<!-- DOCXTOOL_EMBED_OFFICIAL_SETTINGS_END -->")[0].trim();
  assert.equal(embedded, officialHtml.trim(), "Web entry must embed the canonical Official settings");
  assert.match(officialHtml, /<label for="lineSpacing">网格行距（磅）<\/label>/);
  assert.match(officialHtml, /class="line-spacing-input-row"><input id="lineSpacing"[^>]*><\/div>/);
  assert.match(officialHtml, /id="lineSpacing" type="number" min="1" max="200" step="0\.05"/);
  assert.match(officialCss, /\.line-spacing-input-row input\{\s*width:100%/);
  assert.match(html, /id="lineSpacing" type="number" min="1" max="200" step="0\.05"/);
  assert.doesNotMatch(officialHtml, /lineSpacingPreset|line-spacing-presets|lineSpacingHint/);
  assert.doesNotMatch(html, /lineSpacingPreset|line-spacing-presets|lineSpacingHint/);
  assert.doesNotMatch(officialScript, /LINE_SPACING_PRESETS|lineSpacingPreset|lineSpacingHint/);
  assert.match(officialScript, /function collectLineSpacing\(/);
  assert.match(officialScript, /line_spacing_pt:collectLineSpacing\(\)/);
  assert.match(officialScript, /setLineSpacingValue\(page\.line_spacing_pt\?\?page\.line_spacing\?\?defaults\.line_spacing_pt\)/);
  assert.doesNotMatch(officialScript, /lineSpacings=\[\]/);
  assert.doesNotMatch(officialCss, /line-spacing-presets|line-spacing-hint/);
  assert.match(officialHtml, /id="lineSpacing"[^>]*title="最多两位小数，按0.05磅递增，范围 1—200 磅"/);
});

test("Official Web uses seven structure menus and paper-like style property groups", () => {
  assert.match(officialHtml, /class="settings-workspace official-editor-layout"/);
  assert.doesNotMatch(officialHtml, /id="officialSectionNumber"/);
  assert.match(officialHtml, /id="officialSectionTitle">页面与全局</);
  const sections = [
    ["settingGlobal", "01", "页面与全局"],
    ["settingFrontMatter", "02", "文首信息"],
    ["settingTitles", "03", "标题与正文"],
    ["settingSpecial", "04", "特殊段落"],
    ["settingAttachments", "05", "附件"],
    ["settingSignatures", "06", "落款"],
    ["settingFeatures", "07", "功能开关"],
  ];
  for (const [section, number, label] of sections) {
    assert.match(officialHtml, new RegExp(`href="#${section}"><span>${number}<\\/span>${label}`));
    assert.match(officialHtml, new RegExp(`id="${section}"[^>]*data-official-section`));
  }
  assert.match(officialHtml, /id="settingLetterhead"/);
  assert.match(officialHtml, /id="letterheadStatus" role="status" aria-live="polite"/);
  assert.match(officialScript, /function letterheadPreflight\(/);
  assert.match(officialScript, /自动识别模式/);
  assert.match(officialScript, /手动生成尚未就绪/);
  assert.match(officialCss, /letterhead-status\[data-state="review"\]/);
  assert.doesNotMatch(officialHtml, /id="settingLetterhead"[^>]*data-official-section/);
  const frontMatterStart = officialHtml.indexOf('id="settingFrontMatter"');
  const titlesStart = officialHtml.indexOf('id="settingTitles"');
  const letterheadStart = officialHtml.indexOf('id="settingLetterhead"');
  const frontMatterEnd = officialHtml.indexOf("</section>", frontMatterStart);
  assert.ok(frontMatterStart < titlesStart);
  assert.ok(frontMatterStart < letterheadStart && letterheadStart < frontMatterEnd);
  assert.doesNotMatch(officialHtml, /id="officialSectionDescription"/);
  assert.doesNotMatch(officialHtml, /纸张、页边距、公文网格和段落间距。|统一页码字体、字号、样式与位置。|设置数字、英文字母和正文上标的字体与字号。/);
  assert.doesNotMatch(officialScript, /function styleDescription\(/);
  assert.match(officialScript, /description\.hidden=!meta\.description/);
  for (const section of ["settingTitles", "settingFrontMatter", "settingSpecial", "settingAttachments", "settingSignatures"]) {
    assert.match(officialHtml, new RegExp(`data-style-section="${section}"`));
  }
  assert.match(officialHtml, /for="superscriptFont"/);
  assert.match(officialHtml, /for="superscriptSize"/);
  assert.match(officialScript, /const DEFAULT_STYLE_ROWS=\[/);
  assert.match(officialScript, /settingTitles:\[0,1,2,3,4,5,14\]/);
  assert.match(officialScript, /settingFrontMatter:\[10,11,12,13\]/);
  assert.match(officialScript, /settingAttachments:\[17,18,19,20,21\]/);
  assert.match(officialScript, /font:\{title:'字体与对齐'/);
  assert.match(officialScript, /paragraph:\{title:'段落与间距'/);
  assert.match(officialScript, /font:\{title:'字体与对齐',fields:\['font','size','bold','align','lineSpacingPt'\]\}/);
  assert.match(officialScript, /paragraph:\{title:'段落与间距',fields:\['indent','leftIndent','rightIndent','spacingBefore','spacingAfter'\]\}/);
  assert.doesNotMatch(officialScript, /title:'行距设置'/);
  assert.match(officialScript, /settingTitles:'font'/);
  assert.match(officialScript, /step="0\.05"/);
  assert.match(officialScript, /leftIndent:'文本之前'/);
  assert.match(officialScript, /rightIndent:'文本之后'/);
  assert.match(officialScript, /spacingBefore:'段前'/);
  assert.match(officialScript, /spacingAfter:'段后'/);
  assert.match(officialScript, /function mergeStyleConfig\(baseStyle,item,index\)/);
  assert.match(officialScript, /const styles=styleRows\.map\(\(row,index\)=>mergeStyleConfig\(baseStyles\[index\],styleConfigItem\(row,index\),index\)\)/);
  assert.doesNotMatch(officialScript, /slice\(0,6\)/);
  assert.match(officialScript, /if\(index===12\)return '作者 \/ 会议信息'/);
  assert.match(officialScript, /renderStyleSection\(sectionId\)/);
  assert.match(officialCss, /\.official-style-groups/);
  assert.match(officialCss, /\.official-style-matrix/);
  assert.match(officialCss, /\.official-form-grid-3/);
  assert.match(formatCss, /#settingsModal \.settings\{[^}]*width:min\(1080px,calc\(100vw - 64px\)\);height:min\(720px,calc\(100vh - 80px\)\)/);
  assert.doesNotMatch(formatCss, /backdrop-filter:blur\((?:8|10)px\)/);
});
assert.match(html, /data-official-settings-static="true"/);
assert.match(html, /DOCXTOOL_EMBED_OFFICIAL_SETTINGS_START/);
assert.match(html, /DOCXTOOL_EMBED_PAPER_SETTINGS_START/);
assert.equal((html.match(/id="templateConflictActions"/g) || []).length, 1);
assert.equal((html.match(/id="paperConflictActions"/g) || []).length, 1);
for (const action of ["resolve-template-server", "resolve-template-copy"]) assert.match(officialHtml, new RegExp(`data-action="${action}"`));

test("Web paragraph settings round trip explicit zero, automatic, and global spacing", () => {
  const context=vm.createContext({});
  const output=vm.runInContext(officialScript + `
    const old={font:'宋体',align:'奇右偶左',spacing_before:0,spacing_after_follow_global:true,spacing_after:3};
    const row=styleRowFromConfig(old,2);
    const first=mergeStyleConfig(old,styleConfigItem(row,2),2);
    const next=mergeStyleConfig(first,styleConfigItem({...row,spacingAfter:'自动',spacingBefore:'跟随全局'},2),2);
    const restored=styleRowFromConfig(next,2);
    JSON.stringify({first,next,restored,alignmentMarkup:styleFieldControl(2,'align'),
       label:styleConfigItem(styleRowFromConfig({glossary_label_font:'宋体'},16),16).glossary_label_font,
       automaticSignature:mergeStyleConfig({right_indent:2},styleConfigItem({...styleRowFromConfig({},22)},22),22)})
  `,context);
  const result=JSON.parse(output);
  assert.equal(result.first.align,"左对齐");
  assert.equal(result.first.spacing_before,0);
  assert.equal(result.first.spacing_after_follow_global,true);
  assert.equal(Object.hasOwn(result.first,"spacing_after"),false);
  assert.equal(result.restored.spacingBefore,"跟随全局");
  assert.equal(result.restored.spacingAfter,"自动");
  assert.equal(Object.hasOwn(result.next,"spacing_after_follow_global"),false);
  assert.equal(Object.hasOwn(result.automaticSignature,"right_indent"),false);
  assert.equal(result.label,"宋体");
  assert.doesNotMatch(result.alignmentMarkup,/奇右偶左/);
});

test("Web letterhead typography is read from controls and serialized with the active template", () => {
  for(const id of ["letterheadMarkFont","letterheadMarkSize","letterheadMarkColor","letterheadNumberFont",
    "letterheadNumberSize","letterheadSignerFont","letterheadSignerSize","letterheadSeparatorColor"]){
    assert.ok(html.includes('id="'+id+'"'));
    assert.ok(officialHtml.includes('id="'+id+'"'));
  }
  const controls={
    letterheadMarkFont:{value:"宋体"},letterheadMarkSize:{value:"38.5",validity:{valid:true}},
    letterheadMarkColor:{value:"C00000"},letterheadSeparatorColor:{value:"B22222"},
    letterheadNumberSize:{value:"18",validity:{valid:true}}
  };
  const context=vm.createContext({document:{getElementById:id=>controls[id]??null}});
  const saved=JSON.parse(vm.runInContext(officialScript+';JSON.stringify(collectLetterheadConfig())',context));
  assert.equal(saved.mark_font_name,"宋体");
  assert.equal(saved.mark_font_size_pt,38.5);
  assert.equal(saved.mark_color,"C00000");
  assert.equal(saved.separator_color,"B22222");
  assert.equal(saved.document_number_font_size_pt,18);
});
