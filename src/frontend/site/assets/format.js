const FRONTEND_ASSET_VERSION='f2a77062a7c87856';
function versionedAssetUrl(url){
  const separator=String(url).includes('?')?'&':'?';
  return `${url}${separator}v=${encodeURIComponent(FRONTEND_ASSET_VERSION)}`;
}
function currentFormatShell(){return globalThis.DocxToolFormatShell||null}
function getWebDeviceId(){
  const namespace=String(globalThis.DocxToolTemplateStore?.anonymousNamespace?.()||'');
  const match=/^anonymous:(device_[A-Za-z0-9_-]{8,64})$/.exec(namespace);
  return match?.[1]||'';
}
function publishShell(patch){currentFormatShell()?.publish?.(patch)}
let shellProgress={visible:false,phase:'idle',message:'',kind:'',activeStep:0};
let settingsButtonLoading=false;
let document_type='official';
let formatTypes=[];
const SETTINGS_STYLESHEET_URLS=[
  versionedAssetUrl('/assets/official-format-settings.css'),
  versionedAssetUrl('/assets/paper-format-settings.css')
];
const OFFICIAL_SETTINGS_SCRIPT_URLS=[
  versionedAssetUrl('/assets/official-format-settings-core.js'),
  versionedAssetUrl('/assets/official-format-settings-web-adapter.js')
];
const PAPER_SETTINGS_SCRIPT_URLS=[
  versionedAssetUrl('/assets/paper-format-settings-core.js'),
  versionedAssetUrl('/assets/paper-format-settings-web-adapter.js')
];
const PAPER_TEMPLATES_URL='/api/paper/templates';
const API_PREFIX = '/api';
function base64UrlJson(value){
  const bytes=new TextEncoder().encode(JSON.stringify(value));
  let binary='';
  for(const byte of bytes)binary+=String.fromCharCode(byte);
  return btoa(binary).replace(/\+/g,'-').replace(/\//g,'_').replace(/=+$/,'');
}
let lastDownloadUrl='',lastDownloadName='',pendingDownload=null;
let adminCsrfToken='';
let userCsrfToken='',currentUser=null,authMode='login';
let currentAccountNamespace=globalThis.DocxToolTemplateStore?.anonymousNamespace?.()||'anonymous:pending';
globalThis.DocxToolAccountNamespace=currentAccountNamespace;
const localSyncDirtyStates=new Set(['pending_create','pending_update','pending_delete','conflict','local']);
let paperTemplates=[];
let currentPaperTemplateId='';
let paperTemplatesLoading=false;
let paperCatalogRefreshPromise=null;
let currentPaperSettings=null;
let paperSettingsDraftTemplateId='';
let paperSettingsNavInitialized=false;
let uploadInProgress=false;
let pendingFile=null;
let displayedFile=null;
let settingsContentState='idle';
let settingsReadyMode='';
let settingsLoadingMode='';
let settingsLoadToken=0;
let backgroundSyncBound=false;
let cursorSyncPromise=null,cursorSyncNamespace='',backgroundSyncTimer=null,backgroundSyncDebounceTimer=null,lastBackgroundSyncAt=0;
let officialSettingsScriptsPromise=null,paperSettingsScriptsPromise=null;
const settingsStylesheetPromises=new Map();
const settingsScriptPromises=new Map();
const BACKGROUND_SYNC_FRESH_MS=60*1000;
const BACKGROUND_SYNC_DEBOUNCE_MS=400;
const FONT_SIZE_POINTS={初号:42,小初:36,一号:26,小一:24,二号:22,小二:18,三号:16,小三:15,四号:14,小四:12,五号:10.5,小五:9,六号:7.5,小六:6.5,七号:5.5,八号:5};
function pointSizeLabel(value,fallback='四号'){const entry=Object.entries(FONT_SIZE_POINTS).find(([,points])=>Number(points)===Number(value));return entry?entry[0]:fallback}
function api(path){return API_PREFIX+path}
function logBrowserFailure(event,message,error,httpStatus){
  const candidate=error&&typeof error.name==='string'?error.name:'Error';
  const errorType=/^[A-Za-z][A-Za-z0-9]{0,39}$/.test(candidate)?candidate:'Error';
  const statusCode=Number.isInteger(httpStatus)?httpStatus:(Number.isInteger(error?.status)?error.status:null);
  const details={event,error_type:errorType};
  if(statusCode>=100&&statusCode<=599)details.http_status=statusCode;
  globalThis.console?.warn?.(`[一键排版工具] ${message} | ${event}`,details);
}
function escapeHtml(value){return String(value??'').replace(/[&<>"']/g,ch=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[ch]))}
function loadSettingsStylesheet(url){
  if(settingsStylesheetPromises.has(url))return settingsStylesheetPromises.get(url);
  if(!document?.head?.appendChild||typeof document?.createElement!=='function')return Promise.resolve(true);
  const promise=new Promise((resolve,reject)=>{
    const link=document.createElement('link');
    link.rel='stylesheet';
    link.href=url;
    link.dataset.settingsStylesheet='true';
    link.onload=()=>resolve(true);
    link.onerror=()=>{link.remove?.();reject(new Error('SETTINGS_STYLESHEET_LOAD_FAILED'))};
    document.head.appendChild(link);
  }).catch(error=>{settingsStylesheetPromises.delete(url);throw error});
  settingsStylesheetPromises.set(url,promise);
  return promise;
}
function ensureSettingsStylesReady(mode=settingsModeKey()){
  const urls=mode==='paper'?[SETTINGS_STYLESHEET_URLS[1]]:[SETTINGS_STYLESHEET_URLS[0]];
  return Promise.all(urls.map(loadSettingsStylesheet));
}
function loadSettingsScript(url){
  if(settingsScriptPromises.has(url))return settingsScriptPromises.get(url);
  if(!document?.head?.appendChild||typeof document?.createElement!=='function')return Promise.resolve(true);
  const promise=new Promise((resolve,reject)=>{
    const script=document.createElement('script');
    script.src=url;
    script.async=false;
    script.dataset.settingsScript='true';
    script.onload=()=>resolve(true);
    script.onerror=()=>{script.remove?.();reject(new Error('SETTINGS_SCRIPT_LOAD_FAILED'))};
    document.head.appendChild(script);
  }).catch(error=>{settingsScriptPromises.delete(url);throw error});
  settingsScriptPromises.set(url,promise);
  return promise;
}
function loadSettingsScriptChain(urls){
  return urls.reduce((promise,url)=>promise.then(()=>loadSettingsScript(url)),Promise.resolve(true));
}
function officialSettingsScriptsAvailable(){
  return !!globalThis.DocxToolOfficialSettingsWebAdapter?.initialize
    && (!!globalThis.OfficialFormatSettings||typeof globalThis.loadOfficialFormatSettingsMarkup==='function');
}
function paperSettingsScriptsAvailable(){
  const adapter=globalThis.DocxToolPaperSettingsWebAdapter||globalThis.WebPaperFormatSettings;
  return !!adapter?.load;
}
function ensureOfficialSettingsScriptsReady(){
  if(officialSettingsScriptsAvailable())return Promise.resolve(true);
  if(!officialSettingsScriptsPromise){
    officialSettingsScriptsPromise=loadSettingsScriptChain(OFFICIAL_SETTINGS_SCRIPT_URLS).then(()=>{
      if(!officialSettingsScriptsAvailable())throw new Error('OFFICIAL_SETTINGS_SCRIPTS_UNAVAILABLE');
      return true;
    }).catch(error=>{officialSettingsScriptsPromise=null;throw error});
  }
  return officialSettingsScriptsPromise;
}
function ensurePaperSettingsScriptsReady(){
  if(paperSettingsScriptsAvailable())return Promise.resolve(true);
  if(!paperSettingsScriptsPromise){
    paperSettingsScriptsPromise=loadSettingsScriptChain(PAPER_SETTINGS_SCRIPT_URLS).then(()=>{
      if(!paperSettingsScriptsAvailable())throw new Error('PAPER_SETTINGS_SCRIPTS_UNAVAILABLE');
      return true;
    }).catch(error=>{paperSettingsScriptsPromise=null;throw error});
  }
  return paperSettingsScriptsPromise;
}
function warmSettingsResources(){
  // Keep optional editor assets off the critical path, especially on slow links.
  const connection=globalThis.navigator?.connection;
  if(connection?.saveData||/^(slow-2g|2g)$/i.test(String(connection?.effectiveType||'')))return;
  const load=()=>{
    const mode=settingsModeKey();
    void Promise.allSettled([
      ensureSettingsStylesReady(mode),
      mode==='paper'?ensurePaperSettingsScriptsReady():ensureOfficialSettingsScriptsReady()
    ]);
  };
  if(typeof globalThis.requestIdleCallback==='function')globalThis.requestIdleCallback(load,{timeout:1500});
  else globalThis.setTimeout?.(load,800);
}
function currentFormatType(){return formatTypes.find(type=>type.id===document_type)||null}
function formatTypeName(){return currentFormatType()?.name||'公文排版'}
function isPaperMode(){return document_type==='paper'}
function processingTypeLabel(){return currentFormatType()?.processing_label||'当前格式'}
function updateFormatContext(){
  const type=currentFormatType();
  const paper=isPaperMode();
  const paperTemplate=paperTemplates.find(item=>item.id===currentPaperTemplateId);
  const page=document.querySelector?.('[data-format-page]');
  if(page)page.dataset.documentType=document_type;
  const note=document.getElementById('formatUploadRule');
  if(note)note.textContent=type?.upload_label||`${formatTypeName()}规则`;
  const officialPanel=document.getElementById('officialRulePanel');
  if(officialPanel)officialPanel.hidden=paper;
  const paperPanel=document.getElementById('paperRulePanel');
  if(paperPanel)paperPanel.hidden=!paper;
  const paperSelect=document.getElementById('paperTemplateSelect');
  if(paperSelect)paperSelect.disabled=paperTemplatesLoading||!paperTemplates.length||uploadInProgress;
  const paperRuleSelect=document.getElementById('paperRuleTemplateSelect');
  if(paperRuleSelect){
    paperRuleSelect.disabled=paperTemplatesLoading||!paperTemplates.length||uploadInProgress;
    if(currentPaperTemplateId)paperRuleSelect.value=currentPaperTemplateId;
  }
  const paperDescription=document.getElementById('paperTemplateDescription');
  if(paperDescription)paperDescription.textContent=paperTemplate?.description||'请选择论文模板。';

  const file=displayedFile?{
    name:String(displayedFile.name||''),
    size:Number(displayedFile.size)||0,
    label:`已选择${paper?'论文':''}：${String(displayedFile.name||'')}（${sizeLabel(Number(displayedFile.size)||0)}）`
  }:null;
  publishShell({
    ready:true,
    types:formatTypes,
    selectedTypeId:document_type,
    selectedTypeName:type?.name||'公文排版',
    selectedTypeTag:type?.tag||'智能排版',
    dropTitle:file?.name||'拖拽 Word 到这里',
    dropDescription:file
      ?`已选择文件 · ${sizeLabel(file.size)}。${uploadInProgress?'正在排版，请稍候。':'点击或拖入其他文件可重新选择。'}`
      :'或点击选择本地 .docx 文件，确认设置后开始排版。',
    maxUploadSizeMb,
    file,
    busy:uploadInProgress,
    canOpenSettings:!uploadInProgress&&!settingsButtonLoading,
    canFormatText:!uploadInProgress&&!(paper&&(paperTemplatesLoading||!currentPaperTemplateId)),
    canStart:!!pendingFile&&!uploadInProgress&&!(paper&&(paperTemplatesLoading||!currentPaperTemplateId)),
    progress:{
      stepLabels:[
        paper?'上传论文':'上传文件',
        paper?'识别论文结构':'读取文档结构',
        paper?'应用论文模板':`应用${processingTypeLabel()}`,
        paper?'生成排版文件':'生成下载文件'
      ]
    }
  });
  renderPaperSettings();
  updateSettingsModalView();
}
function renderFormatTypes(){publishShell({types:formatTypes});updateFormatContext()}
async function selectDocumentType(id,{scroll=true}={}){
  if(uploadInProgress)return;
  const type=formatTypes.find(item=>item.id===String(id));
  if(!type)return;
  status('');
  document_type=type.id;
  if(isPaperMode()){
    void ensurePaperSettingsReady().catch(()=>status('论文格式设置加载失败，请稍后重试','error'));
    if(!paperTemplates.length&&!paperTemplatesLoading)void loadPaperTemplates();
  }
  updateFormatContext();
  if(scroll)document.getElementById('upload')?.scrollIntoView({behavior:'smooth',block:'start'});
}
function loadEmbeddedFormatTypes(){
  try{
    const node=document.getElementById('formatTypesData');
    if(!node?.textContent?.trim())return false;
    const data=JSON.parse(node.textContent);
    const loaded=Array.isArray(data?.types)?data.types.map(type=>({
      id:String(type?.id||'').trim(),name:String(type?.name||'').trim(),description:String(type?.description||'').trim(),
      action:String(type?.action||'进入排版').trim(),tag:String(type?.tag||'智能排版').trim(),icon:String(type?.icon||'文').trim(),
      processing_label:String(type?.processing_label||'当前格式').trim(),upload_label:String(type?.upload_label||'').trim(),preset_id:String(type?.preset_id||'').trim()
    })).filter(type=>type.id&&type.name&&type.description):[];
    if(!loaded.length)return false;
    const requested=typeof URLSearchParams==='function'?new URLSearchParams(window.location?.search||'').get('type'):'';
    const currentChosen=document_type;
    formatTypes=loaded;
    if(requested&&formatTypes.some(type=>type.id===requested))document_type=requested;
    else if(currentChosen&&formatTypes.some(type=>type.id===currentChosen))document_type=currentChosen;
    else document_type=formatTypes[0].id;
    return true;
  }catch(_){
    return false;
  }
}

function applyPaperTemplateCatalog(data){
  const loaded=Array.isArray(data?.templates)?data.templates.map(template=>({
    id:String(template?.id||'').trim(),name:String(template?.name||'').trim(),
    description:String(template?.description||'内置论文格式模板，可用于在线论文排版。').trim(),
    version:String(template?.details?.version||template?.version||'').trim(),
    details:template?.details&&typeof template.details==='object'?template.details:{},
    settings:buildPaperDisplayModel(template?.details||template)
  })).filter(template=>template.id&&template.name):[];
  if(!loaded.length)return false;
  paperTemplates=loaded;
  const requested=currentPaperTemplateId,defaultId=String(data?.default_template_id||'').trim();
  currentPaperTemplateId=loaded.some(template=>template.id===requested)?requested:(loaded.some(template=>template.id===defaultId)?defaultId:loaded[0].id);
  renderPaperTemplateOptions();
  updateFormatContext();
  return true;
}
async function refreshPaperTemplateCatalog(){
  if(paperCatalogRefreshPromise)return paperCatalogRefreshPromise;
  paperCatalogRefreshPromise=(async()=>{
    try{
      const response=await fetch(PAPER_TEMPLATES_URL,{credentials:'same-origin'});
      if(!response.ok){const error=new Error('HTTP response');error.status=response.status;throw error}
      const data=await response.json();
      if(!applyPaperTemplateCatalog(data))throw new Error('PAPER_TEMPLATES_EMPTY');
      await globalThis.DocxToolTemplateStore?.putPaperCatalog?.(data);
      return true;
    }catch(error){
      logBrowserFailure('web.paper.template_catalog.refresh.failed','论文模板目录刷新失败，继续使用可用的本地模板',error);
      if(!paperTemplates.length){renderPaperTemplateOptions();status('论文模板加载失败，请刷新页面重试','error')}
      return false;
    }finally{
      paperCatalogRefreshPromise=null;
    }
  })();
  return paperCatalogRefreshPromise;
}
async function loadPaperTemplates(){
  if(paperTemplatesLoading)return false;
  const store=globalThis.DocxToolTemplateStore;
  paperTemplatesLoading=true;updateFormatContext();
  try{
    if(!store)return await refreshPaperTemplateCatalog();
    const cached=await store.getPaperCatalog?.();
    if(cached)applyPaperTemplateCatalog(cached);
    return !!paperTemplates.length;
  }finally{
    paperTemplatesLoading=false;updateFormatContext();
    if(store)void refreshPaperTemplateCatalog();
  }
}

function syncPaperTemplateSelect(select){
  if(!select)return;
  if(!paperTemplates.length){
    select.innerHTML='<option value="">暂无可用论文模板</option>';
    select.disabled=true;
    return;
  }
  select.innerHTML=paperTemplates.map(template=>`<option value="${escapeHtml(template.id)}">${escapeHtml(template.name)}</option>`).join('');
  select.value=currentPaperTemplateId;
  select.disabled=paperTemplatesLoading||uploadInProgress;
}
function renderPaperTemplateOptions(){
  syncPaperTemplateSelect(document.getElementById('paperRuleTemplateSelect'));
  if(globalThis.WebPaperFormatSettings){
    const changed=globalThis.WebPaperFormatSettings.setCatalog(paperTemplates,currentPaperTemplateId);
    if(changed&&document.getElementById('settingsModal')?.classList?.contains('open')){
      globalThis.WebPaperFormatSettings.refresh?.();
    }
    return;
  }
  syncPaperTemplateSelect(document.getElementById('paperTemplateSelect'));
  const description=document.getElementById('paperTemplateDescription');
  const selected=paperTemplates.find(template=>template.id===currentPaperTemplateId);
  if(description)description.textContent=selected?.description||'请选择论文模板。';
  renderPaperSettings();
}

function selectPaperTemplate(id){
  if(uploadInProgress)return;
  const selected=paperTemplates.find(template=>template.id===String(id));
  if(!selected)return;
  currentPaperTemplateId=selected.id;
  if(globalThis.WebPaperFormatSettings)globalThis.WebPaperFormatSettings.select(selected.id,{notify:false});
  renderPaperTemplateOptions();
  updateFormatContext();
}

function paperObject(value){
  if(!value)return null;
  if(typeof value==='object')return value;
  try{return JSON.parse(value)}catch(_){return null}
}
function paperPick(source,keys){
  const object=paperObject(source)||{};
  for(const key of keys){
    const value=object[key];
    if(value!==undefined&&value!==null&&String(value)!=='')return value;
  }
  return null;
}
function paperRule(collection,names){
  const list=paperObject(collection);
  if(Array.isArray(list))return list.find(item=>names.includes(item?.key)||names.includes(item?.name)||names.includes(item?.node)||names.includes(item?.id))||null;
  if(!list)return null;
  for(const name of names){if(list[name])return list[name]}
  return null;
}
function paperRuleProperties(rule){
  const object=paperObject(rule)||{};
  return paperObject(object.properties)||object;
}
function paperEffectiveRule(collection,name,seen=new Set()){
  const rule=paperRule(collection,[name]);
  if(!rule)return null;
  const key=String(name||'');
  if(seen.has(key))return rule;
  const nextSeen=new Set(seen);nextSeen.add(key);
  const inherit=paperPick(rule,['inherit']);
  const parent=inherit?paperEffectiveRule(collection,String(inherit),nextSeen):null;
  return {
    ...rule,
    properties:{...(parent?.properties||{}),...paperRuleProperties(rule)},
    extra:{...(parent?.extra||{}),...(paperObject(rule.extra)||{})}
  };
}
function paperRuleSummary(rule){
  if(!rule)return null;
  const props=paperRuleProperties(rule);
  const fontSize=paperPick(props,['font_size','font_size_pt','size']);
  const lineSpacing=paperPick(props,['line_spacing','line_spacing_multiple','line_spacing_pt']);
  const parts=[
    paperPick(props,['font','font_name']),
    typeof fontSize==='number'?pointSizeLabel(fontSize):fontSize,
    typeof lineSpacing==='number'?`${lineSpacing}倍`:lineSpacing,
    paperPick(props,['alignment','align'])
  ].filter(value=>value!==null);
  const bold=paperBooleanValue(paperPick(props,['bold','is_bold']));
  if(bold!==null)parts.push(bold?'加粗':'常规');
  const pattern=paperPick(props,['numbering_format','pattern'])||paperPick(rule,['numbering_format','pattern']);
  if(pattern)parts.push(pattern);
  return parts.length?parts.join(' · '):null;
}
function paperBooleanValue(value){
  if(typeof value==='boolean')return value;
  if(typeof value==='number'&&Number.isFinite(value))return value!==0;
  const normalized=String(value??'').trim().toLowerCase();
  if(['true','1','yes','y','是','启用','开启','已启用'].includes(normalized))return true;
  if(['false','0','no','n','否','禁用','关闭','未启用'].includes(normalized))return false;
  return null;
}
function normalizePaperTemplateSettings(raw){
  const object=paperObject(raw)||{};
  const source=paperObject(object.settings)||paperObject(object.paper_settings)||paperObject(object.paper_config)||paperObject(object.template_config)||paperObject(object.defaults)||paperObject(object.format_config)||paperObject(object.config_json)||paperObject(object.config)||object;
  const global=paperObject(source.global_settings)||paperObject(source.page_settings)||paperObject(source.page)||source;
  const styleRules=paperObject(source.style_rules)||paperObject(source.styles);
  const body=paperEffectiveRule(styleRules,'正文_段落')||paperEffectiveRule(styleRules,'正文')||paperObject(source.body)||paperObject(source.body_format);
  const headingNames=[['一级标题','heading1','heading_1'],['二级标题','heading2','heading_2'],['三级标题','heading3','heading_3']];
  const headings=headingNames.map(names=>paperEffectiveRule(styleRules,names[0])||paperEffectiveRule(styleRules,names[1])||paperEffectiveRule(styleRules,names[2])||paperRule(source.headings,names));
  const toc=paperObject(source.toc)||paperObject(source.directory)||paperObject(source.toc_settings);
  const references=paperObject(source.references)||paperObject(source.reference)||paperObject(source.bibliography)||paperObject(source.reference_settings);
  const headingRules=Array.isArray(source.heading_rules)?source.heading_rules:[];
  const tocHeadingRules=headingRules.filter(rule=>paperBooleanValue(paperPick(rule,['include_in_toc','includeInToc','toc']))===true);
  const tocTitle=paperEffectiveRule(styleRules,'目录_一级标题');
  const referenceRule=paperEffectiveRule(styleRules,'参考文献_条目');
  const header=paperObject(global.header);
  const figureRule=paperEffectiveRule(styleRules,'图片_标题');
  const tableRule=paperEffectiveRule(styleRules,'表格_标题');
  const formulaRule=paperEffectiveRule(styleRules,'公式');
  const footnoteRule=paperEffectiveRule(styleRules,'脚注');
  const explicitAutoToc=paperPick(toc,['auto_generate','auto_generate_toc','automatic','enabled'])??paperPick(source,['auto_generate_toc','automatic_toc']);
  const explicitUpdatePages=paperPick(toc,['update_page_numbers','update_pages','refresh_page_numbers'])??paperPick(source,['update_page_numbers','update_pages']);
  const settings={
    paper_size:paperPick(global,['page_size','paper_size','paper']),
    orientation:paperPick(global,['orientation','page_orientation']),
    margin_top:paperPick(global,['margin_top','margin_top_cm']),
    margin_bottom:paperPick(global,['margin_bottom','margin_bottom_cm']),
    margin_left:paperPick(global,['margin_left','margin_left_cm']),
    margin_right:paperPick(global,['margin_right','margin_right_cm']),
    page_number_alignment:paperPick(global,['page_number_alignment','page_number_position']),
    body_font:paperPick(paperRuleProperties(body),['font','font_name']),
    body_size:paperPick(paperRuleProperties(body),['font_size','font_size_pt','size']),
    body_line_spacing:paperPick(paperRuleProperties(body),['line_spacing','line_spacing_multiple','line_spacing_pt']),
    body_first_line_indent:paperPick(paperRuleProperties(body),['first_line_indent','indent']),
    body_alignment:paperPick(paperRuleProperties(body),['alignment','align']),
    heading_1:paperRuleSummary(headings[0]),
    heading_2:paperRuleSummary(headings[1]),
    heading_3:paperRuleSummary(headings[2]),
    auto_toc:explicitAutoToc??(tocHeadingRules.length?true:null),
    update_page_numbers:explicitUpdatePages,
    toc_leader:paperPick(paperRuleProperties(tocTitle),['leader','toc_leader']),
    toc_level:paperPick(toc,['level','levels','toc_level'])??(tocHeadingRules.length?Math.max(...tocHeadingRules.map(rule=>Number(paperPick(rule,['toc_level','level']))||0)):null),
    reference_format:paperPick(references,['format','style','citation_style','standard'])||paperPick(source,['reference_format','citation_style','bibliography_style']),
    reference_hanging_indent:paperPick(paperObject(referenceRule?.extra),['hanging_indent','hanging_indent_chars'])||paperPick(paperRuleProperties(referenceRule),['hanging_indent','hanging_indent_chars']),
    reference_line_spacing:paperPick(paperRuleProperties(referenceRule),['line_spacing','line_spacing_multiple','line_spacing_pt']),
    header_enabled:paperPick(header,['enabled']),
    header_distance:paperPick(global,['header_distance']),
    footer_distance:paperPick(global,['footer_distance']),
    figure_numbering:paperPick(paperRuleProperties(figureRule),['numbering_format','pattern']),
    table_numbering:paperPick(paperRuleProperties(tableRule),['numbering_format','pattern']),
    formula_numbering:paperPick(paperRuleProperties(formulaRule),['numbering_format','pattern']),
    footnote_format:paperRuleSummary(footnoteRule)
  };
  return Object.values(settings).some(value=>value!==null&&value!==undefined&&value!=='')?settings:null;
}
function buildPaperDisplayModel(raw){return normalizePaperTemplateSettings(raw)}
function paperSettingText(value,key=''){
  if(value===null||value===undefined||value==='')return'未配置';
  if(typeof value==='boolean')return value?'已启用':'未启用';
  if(typeof value==='number'&&/^margin_/.test(key))return`${value}cm`;
  if(typeof value==='number'&&key==='body_line_spacing')return`${value}倍`;
  if(typeof value==='number'&&key==='body_size')return pointSizeLabel(value);
  if(typeof value==='number'&&key==='toc_level')return`${value}级`;
  if(typeof value==='number')return`${value}${value<=3?'倍':''}`;
  return String(value);
}
function renderPaperSettings(){
  const selected=paperTemplates.find(template=>template.id===currentPaperTemplateId);
  currentPaperSettings=selected?.settings||null;
  const templateName=selected?.name||'当前论文模板';
  const modalName=document.getElementById('paperModalTemplateName');
  if(modalName){if('value' in modalName)modalName.value=templateName;else modalName.textContent=templateName}
  const templateValue=document.getElementById('paperTemplateSettingValue');
  if(templateValue)templateValue.textContent=templateName;
  const templateMeta=document.getElementById('paperTemplateMeta');
  if(templateMeta)templateMeta.textContent=selected?.version?`模板版本 ${selected.version}`:'模板未提供版本信息';
  const state=document.getElementById('paperSettingsState');
  if(state)state.textContent=currentPaperSettings?'模板规则已加载':'模板规则未提供';
  const values=currentPaperSettings||{};
  document.querySelectorAll?.('[data-paper-setting]').forEach(element=>{
    const key=element.dataset?.paperSetting;
    element.textContent=paperSettingText(values[key],key);
  });
  const checks=[['paperAutoToc','paperAutoTocState','auto_toc'],['paperUpdatePageNumbers','paperUpdatePageNumbersState','update_page_numbers']];
  checks.forEach(([id,stateId,key])=>{
    const input=document.getElementById(id),label=document.getElementById(stateId);
    const value=values[key];
    if(!input)return;
    const booleanValue=paperBooleanValue(value);
    const known=booleanValue!==null;
    input.checked=known&&booleanValue===true;
    input.indeterminate=!known;
    input.disabled=true;
    if(label)label.textContent=known?paperSettingText(booleanValue,key):'未配置';
  });
  const hint=document.getElementById('paperSettingsSaveHint');
  if(hint)hint.textContent=selected?'':'请选择论文模板。';
}
async function ensurePresetMutationSession(){
  await ensureUserSessionReady();
}

async function requestJson(path,options={}){
  if(options.method&&options.method!=='GET'&&options.method!=='HEAD'&&(path.startsWith('/presets')||path.startsWith('/paper/overlays'))){
    await ensurePresetMutationSession();
  }
  const init={...options,headers:{...(options.headers||{})}};
  if(init.body&&!init.headers['Content-Type'])init.headers['Content-Type']='application/json';
  init.credentials='same-origin';
  if(init.method&&init.method!=='GET'&&init.method!=='HEAD'&&(userCsrfToken||adminCsrfToken)&&!init.headers['X-CSRF-Token']){
    init.headers['X-CSRF-Token']=userCsrfToken||adminCsrfToken;
  }
  const resp=await fetch(api(path),init);
  if(!resp.ok){
    let err={};
    try{err=await resp.json()}catch(_){}
    const failure=new Error(err.error?.message||err.error||resp.statusText||'request failed');
    failure.status=resp.status;
    failure.payload=err;
    throw failure;
  }
  return resp.json();
}
let paperOverlaySyncPromise=null;
let paperOverlaySyncNamespace='';
async function flushPaperOverlayOutbox(expectedNamespace=''){
  const store=globalThis.DocxToolTemplateStore;if(!store)return false;
  for(const operation of await store.listOutbox()){
    if(expectedNamespace&&store.namespace()!==expectedNamespace)return false;
    if(operation.entityType!=='paper_overlay')continue;
    const rows=await store.listPaperOverlayRows({includeDeleted:true});const row=rows.find(item=>item.templateId===operation.entityId);
    if(!row){await store.removeOutbox(operation.operationId);continue}
    try{
      let response;
      if(operation.operation==='delete')response=await requestJson(`/paper/overlays/${encodeURIComponent(row.templateId)}`,{method:'DELETE',body:JSON.stringify({base_version:operation.baseVersion||row.baseVersion||row.version||0})});
      else response=await requestJson(`/paper/overlays/${encodeURIComponent(row.templateId)}`,{method:'PUT',body:JSON.stringify({overlay:row.overlay,base_version:operation.baseVersion||row.baseVersion||row.version||0})});
      if(expectedNamespace&&store.namespace()!==expectedNamespace)return false;
      await store.removeOutbox(operation.operationId);
      if(operation.operation==='delete'){
        const canonicalVersion=Number(response?.version ?? row.version ?? 0)||0;
        const canonicalUpdatedAt=String(response?.updated_at||row.updatedAt||new Date().toISOString());
        await store.putPaperOverlay(row.templateId,row.overlay,{syncState:'synced',deletedAt:canonicalUpdatedAt,updatedAt:canonicalUpdatedAt,version:canonicalVersion,baseVersion:canonicalVersion,conflictServer:null,conflictCandidate:null,enqueue:false});
      }
      else await store.putPaperOverlay(row.templateId,row.overlay,{syncState:'synced',version:response?.version||row.version+1,updatedAt:response?.updated_at||row.updatedAt,baseVersion:0,enqueue:false});
    }catch(error){
      if(expectedNamespace&&store.namespace()!==expectedNamespace)return false;
      await store.markOutboxAttempt(operation.operationId);const conflict=error?.payload?.error;
      if(error?.status===409||conflict?.code==='PAPER_OVERLAY_VERSION_CONFLICT'){await store.putPaperOverlay(row.templateId,row.overlay,{syncState:'conflict',version:row.version,updatedAt:row.updatedAt,baseVersion:row.baseVersion,conflictServer:conflict?.current||null,conflictCandidate:row.conflictCandidate||null,enqueue:false});await store.removeOutbox(operation.operationId);renderPaperConflictActions(row.templateId);status('论文格式设置存在新的服务器版本，请选择恢复服务器版本或保留本地并重试','error');continue}
      throw error;
    }
  }
  return true;
}
async function renderPaperConflictActions(templateId=currentPaperTemplateId){
  const actions=document.getElementById('paperConflictActions');
  if(!actions)return false;
  const store=globalThis.DocxToolTemplateStore;
  const rows=store?await store.listPaperOverlayRows({includeDeleted:true}):[];
  const row=rows.find(item=>item.templateId===String(templateId||''));
  const visible=!!(row&&row.syncState==='conflict'&&row.conflictServer);
  actions.hidden=!visible;
  if(visible)actions.dataset.templateId=row.templateId;
  return visible;
}
async function clearPaperOverlayOutbox(templateId){
  const store=globalThis.DocxToolTemplateStore;if(!store)return;
  for(const operation of await store.listOutbox()){
    if(operation.entityType==='paper_overlay'&&operation.entityId===String(templateId||''))await store.removeOutbox(operation.operationId);
  }
}
async function resolvePaperOverlayConflict(templateId=currentPaperTemplateId,strategy='server'){
  if(!['server','rebase'].includes(strategy))throw new Error('PAPER_OVERLAY_CONFLICT_STRATEGY_INVALID');
  const store=globalThis.DocxToolTemplateStore;
  if(!store)return false;
  const id=String(templateId||currentPaperTemplateId||'').trim();
  const row=(await store.listPaperOverlayRows({includeDeleted:true})).find(item=>item.templateId===id);
  const server=row?.conflictServer;
  if(!row||!server)return false;
  const candidate=row.conflictCandidate||row;
  const localOverlay=candidate.overlay||row.overlay||{template_id:id};
  const localDeleted=Boolean(candidate.deletedAt);
  const serverVersion=Number(server.version||0);
  await clearPaperOverlayOutbox(id);
  if(strategy==='server'){
    const canonicalUpdatedAt=server.updated_at||server.updatedAt||row.updatedAt||new Date().toISOString();
    await store.putPaperOverlay(id,server.deleted?localOverlay:(server.overlay||{template_id:id}),{syncState:'synced',version:serverVersion,updatedAt:canonicalUpdatedAt,deletedAt:server.deleted?canonicalUpdatedAt:'',baseVersion:serverVersion,conflictServer:null,conflictCandidate:null,enqueue:false});
    status(server.deleted?'已恢复服务器删除结果':'已恢复服务器版本','done');
  }else{
    await store.putPaperOverlay(id,localOverlay,{syncState:localDeleted?'pending_delete':'pending_update',version:serverVersion,updatedAt:candidate.updatedAt||row.updatedAt,deletedAt:localDeleted?(candidate.deletedAt||new Date().toISOString()):'',baseVersion:serverVersion,conflictServer:null,conflictCandidate:null,enqueue:true});
    const synced=await flushPaperOverlayOutbox(store.namespace());
    if(!synced)return false;
    status('已保留本地修改并重新同步','done');
  }
  await globalThis.DocxToolPaperSettingsWebAdapter?.loadLocalOverlays?.();
  await renderPaperConflictActions(id);
  globalThis.WebPaperFormatSettings?.refresh?.();
  return true;
}
globalThis.resolvePaperOverlayConflict=resolvePaperOverlayConflict;
async function syncPaperOverlays(){
  const store=globalThis.DocxToolTemplateStore;const syncNamespace=globalThis.DocxToolAccountNamespace||store?.namespace?.()||'';
  if(paperOverlaySyncPromise&&paperOverlaySyncNamespace===syncNamespace)return paperOverlaySyncPromise;
  paperOverlaySyncNamespace=syncNamespace;
  paperOverlaySyncPromise=(async()=>{try{
    if(!store||store.namespace()!==syncNamespace)return false;const state=await store.getSyncState();const data=await requestJson(`/paper/overlays/sync?cursor=${encodeURIComponent(state.paperCursor||'0')}`);if(store.namespace()!==syncNamespace)return false;const rows=await store.listPaperOverlayRows({includeDeleted:true});const changes=Array.isArray(data?.changes)?data.changes:[];const incomingIds=new Set();
    for(const change of changes){if(store.namespace()!==syncNamespace)return false;const id=String(change?.template_id||'').trim();if(!id)continue;incomingIds.add(id);const local=rows.find(row=>row.templateId===id);const dirty=local&&localSyncDirtyStates.has(local.syncState)&&local.syncState!=='synced';
      if(local?.conflictCandidate||dirty){const same=change.operation!=='delete'&&!change.deleted&&JSON.stringify(local.overlay||{})===JSON.stringify(change.overlay||{})&&Number(local.version||0)===Number(change.version||0);const conflictServer={template_id:id,overlay:change.overlay||{},version:change.version,updated_at:change.updated_at,deleted:change.operation==='delete'||!!change.deleted};if(local.conflictCandidate||!same){await store.putPaperOverlay(id,local.overlay,{syncState:'conflict',version:local.version,updatedAt:local.updatedAt,baseVersion:local.baseVersion,conflictServer,conflictCandidate:local.conflictCandidate||null,enqueue:false});renderPaperConflictActions(id)}else await store.putPaperOverlay(id,change.overlay||local.overlay,{syncState:'synced',version:change.version,updatedAt:change.updated_at,deletedAt:'',conflictServer:null,conflictCandidate:null,enqueue:false});continue}
      if(change.operation==='delete'||change.deleted)await store.putPaperOverlay(id,local?.overlay||{template_id:id},{syncState:'synced',version:change.version,updatedAt:change.updated_at,deletedAt:change.updated_at,enqueue:false});
      else await store.putPaperOverlay(id,change.overlay||{template_id:id},{syncState:'synced',version:change.version,updatedAt:change.updated_at,deletedAt:'',enqueue:false});
    }
    if(data?.full_sync){for(const row of rows){if(store.namespace()!==syncNamespace)return false;if(row.deletedAt||row.conflictCandidate||localSyncDirtyStates.has(row.syncState)||incomingIds.has(row.templateId))continue;await store.putPaperOverlay(row.templateId,row.overlay,{syncState:'synced',version:row.version,updatedAt:row.updatedAt,deletedAt:new Date().toISOString(),enqueue:false})}}
    await store.putSyncState({paperCursor:String(data?.cursor||state.paperCursor||'0'),lastSyncAt:new Date().toISOString()});await globalThis.DocxToolPaperSettingsWebAdapter?.loadLocalOverlays?.();await flushPaperOverlayOutbox(syncNamespace);return true;
  }catch(error){logBrowserFailure('web.paper.overlay.sync.failed','论文模板覆盖项后台同步失败，稍后将重试',error);return false}finally{if(paperOverlaySyncNamespace===syncNamespace){paperOverlaySyncPromise=null;paperOverlaySyncNamespace=''}}})();return paperOverlaySyncPromise;
}
async function syncLocalFirstCursors(){
  const store=globalThis.DocxToolTemplateStore;
  const syncNamespace=globalThis.DocxToolAccountNamespace||store?.namespace?.()||'';
  if(!syncNamespace)return false;
  if(cursorSyncPromise&&cursorSyncNamespace===syncNamespace)return cursorSyncPromise;
  cursorSyncNamespace=syncNamespace;
  cursorSyncPromise=(async()=>{
    const results=await Promise.allSettled([
      globalThis.DocxToolOfficialSettingsWebAdapter?.loadRemoteTemplates?.(),
      syncPaperOverlays(),
    ]);
    return results.some(result=>result.status==='fulfilled'&&result.value!==false);
  })().finally(()=>{
    if(cursorSyncNamespace===syncNamespace){cursorSyncPromise=null;cursorSyncNamespace='';}
  });
  return cursorSyncPromise;
}
function renderAuth(){
  const authName=document.getElementById('authName');
  const authButton=document.getElementById('authButton');
  const logoutButton=document.getElementById('logoutButton');
  if(authName)authName.textContent=currentUser?(currentUser.display_name||currentUser.username):'';
  if(authButton)authButton.hidden=!!currentUser;
  if(logoutButton)logoutButton.hidden=!currentUser;
}
let modalPreviousFocus = null;
let maxUploadSizeMb = 10;

function trapModalFocus(modal, event) {
  if (event.key !== 'Tab') return;
  const focusables = Array.from(modal.querySelectorAll('button:not([disabled]), [href], input:not([disabled]):not([type="hidden"]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])')).filter(el => el.offsetParent !== null);
  if (!focusables.length) return;
  const first = focusables[0];
  const last = focusables[focusables.length - 1];
  const activeInside = typeof modal.contains === 'function' ? modal.contains(document.activeElement) : true;
  if (!activeInside) {
    event.preventDefault();
    (event.shiftKey ? last : first).focus();
    return;
  }
  if (event.shiftKey && document.activeElement === first) {
    event.preventDefault();
    last.focus();
  } else if (!event.shiftKey && document.activeElement === last) {
    event.preventDefault();
    first.focus();
  }
}

function activeModalDescriptor() {
  const auth = document.getElementById('authModal');
  if (auth?.classList?.contains('open')) return { root: auth, close: () => closeAuth() };
  const settings = document.getElementById('settingsModal');
  if (settings?.classList?.contains('open')) {
    return { root: settings.querySelector?.('.settings') || settings, close: () => closeSettings() };
  }
  return null;
}

async function loadClientConfig() {
  try {
    const resp = await fetch(api('/client-config'));
    if (!resp.ok) {
      logBrowserFailure('web.client_config.load.failed','客户端配置读取失败，继续使用默认上传限制',null,resp.status);
    } else {
      const data = await resp.json();
      if (typeof data?.max_upload_size_mb === 'number') {
        maxUploadSizeMb = data.max_upload_size_mb;
      }
    }
  } catch (error) {
    logBrowserFailure('web.client_config.load.failed','客户端配置读取失败，继续使用默认上传限制',error);
  }
  publishShell({maxUploadSizeMb});
}

function openAuth(){
  modalPreviousFocus = document.activeElement;
  void ensureUserSessionReady();
  document.getElementById('authModal').classList.add('open');
  document.body.style.overflow='hidden';
  document.getElementById('authConfirmPassword').value='';
  setAuthMode('login');
  requestAnimationFrame(()=>document.getElementById('authUsername').focus());
}
function closeAuth(event){
  if(event&&event.target!==event.currentTarget&&!event.target.closest?.('.auth-close'))return;
  const modal = document.getElementById('authModal');
  if(!modal||!modal.classList.contains('open'))return;
  modal.classList.remove('open');
  document.body.style.overflow='';
  document.getElementById('authError').textContent='';
  document.getElementById('authPassword').value='';
  document.getElementById('authConfirmPassword').value='';
  if(modalPreviousFocus&&typeof modalPreviousFocus.focus==='function'){
    modalPreviousFocus.focus();
    modalPreviousFocus=null;
  }
}
function setAuthMode(mode){
  authMode=mode;
  const registering=mode==='register';
  document.getElementById('authTitle').textContent=registering?'创建账户':'登录账户';
  document.getElementById('authSubmit').textContent=registering?'创建账户':'登录';
  document.getElementById('authSwitchText').textContent=registering?'已有账号？':'还没有账号？';
  document.getElementById('authSwitchButton').textContent=registering?'返回登录':'创建账号';
  document.getElementById('authConfirmField').hidden=!registering;
  document.getElementById('authRememberField').hidden=registering;
  document.getElementById('authConfirmPassword').required=registering;
  document.getElementById('authPassword').autocomplete=registering?'new-password':'current-password';
  document.getElementById('authError').textContent='';
}
function toggleAuthMode(){setAuthMode(authMode==='login'?'register':'login');document.getElementById('authUsername').focus()}
function toggleAuthPassword(inputId,button){
  const input=document.getElementById(inputId);const showing=input.type==='text';
  input.type=showing?'password':'text';
  button.textContent=showing?'◉':'◎';
  button.setAttribute('aria-label',showing?'显示密码':'隐藏密码');
  input.focus();
}
async function refreshUserSession(){
  const previousNamespace=currentAccountNamespace;
  try{
    const response=await requestJson('/auth/me');
    const data=response.data||{};
    currentUser=data.authenticated?data.user:null;
    userCsrfToken=data.csrf_token||'';
    const namespace=data.account_namespace||data.namespace||(currentUser?`user:${currentUser.id}`:currentAccountNamespace);
    currentAccountNamespace=String(namespace||currentAccountNamespace);
    globalThis.DocxToolAccountNamespace=currentAccountNamespace;
    if(currentAccountNamespace!==previousNamespace&&globalThis.DocxToolTemplateStore){
      const shouldMigrate=previousNamespace.startsWith('anonymous:');
      await switchAccountNamespace(currentAccountNamespace,{migrateFrom:shouldMigrate?previousNamespace:''});
    }
  }catch(err){
    currentUser=null;
    userCsrfToken='';
    renderAuth();
    throw err;
  }
  renderAuth();
}
async function switchAccountNamespace(nextNamespace,{migrateFrom=''}={}){
  const store=globalThis.DocxToolTemplateStore;
  const next=String(nextNamespace||'').trim()||store?.anonymousNamespace?.()||'anonymous:pending';
  if(store){
    if(migrateFrom&&migrateFrom!==next)await store.migrateNamespace(migrateFrom,next);
    await store.setNamespace(next);
  }
  currentAccountNamespace=next;globalThis.DocxToolAccountNamespace=next;
  await globalThis.DocxToolOfficialSettingsWebAdapter?.loadLocalTemplates?.();
  await globalThis.DocxToolPaperSettingsWebAdapter?.loadLocalOverlays?.();
  if(typeof renderTemplateOptions==='function')renderTemplateOptions();
  renderPaperTemplateOptions();
  if(paperSettingsPromise)void syncPaperOverlays();
}
async function submitAuth(event){
  event.preventDefault();const button=document.getElementById('authSubmit');const error=document.getElementById('authError');button.disabled=true;error.textContent='';
  const password=document.getElementById('authPassword').value;
  if(authMode==='register'&&password!==document.getElementById('authConfirmPassword').value){error.textContent='两次输入的密码不一致';button.disabled=false;document.getElementById('authConfirmPassword').focus();return}
  const rememberMe=authMode==='login'&&document.getElementById('authRemember').checked;
  try{const response=await requestJson('/auth/'+authMode,{method:'POST',body:JSON.stringify({username:document.getElementById('authUsername').value,password,remember_me:rememberMe})});const previousNamespace=currentAccountNamespace;currentUser=response.data.user;userCsrfToken=response.data.csrf_token||'';const migrateFrom=previousNamespace.startsWith('anonymous:')?previousNamespace:'';await switchAccountNamespace(`user:${currentUser.id}`,{migrateFrom});closeAuth();renderAuth();void globalThis.DocxToolOfficialSettingsWebAdapter?.loadRemoteTemplates?.()}catch(e){error.textContent=e.message||'请求失败'}finally{button.disabled=false}
}
async function logoutUser(){
  try{await requestJson('/auth/logout',{method:'POST',body:'{}'})}catch(e){status(e.message||'退出失败','error');return}
  currentUser=null;userCsrfToken='';userSessionPromise=null;
  try{await refreshUserSession()}catch(_){currentAccountNamespace=globalThis.DocxToolTemplateStore?.anonymousNamespace?.()||'anonymous:pending'}
  await switchAccountNamespace(currentAccountNamespace);renderAuth();void globalThis.DocxToolOfficialSettingsWebAdapter?.loadRemoteTemplates?.();
}
async function refreshAdminSession(){
  try{
    const data=await requestJson('/admin/session');
    adminCsrfToken=data?.csrf_token||'';
  }catch(_){
    adminCsrfToken='';
  }
}
function setPaperSettingsNav(targetId){
  const nav=document.getElementById('paperSettingsToc');
  if(!nav)return;
  nav.querySelectorAll?.('a').forEach(link=>{
    const href=link.getAttribute?.('href')||'';
    link.classList.toggle('is-active',href==='#'+targetId);
  });
}
function initPaperSettingsNavigation(){
  if(paperSettingsNavInitialized)return;
  const nav=document.getElementById('paperSettingsToc');
  if(!nav)return;
  paperSettingsNavInitialized=true;
  nav.addEventListener('click',event=>{
    const link=event.target?.closest?.('a');
    if(!link)return;
    const href=link.getAttribute?.('href')||'';
    if(!href.startsWith('#paperSetting'))return;
    event.preventDefault();
    const target=document.getElementById(href.slice(1));
    if(target)target.scrollIntoView?.({behavior:'smooth',block:'start'});
    setPaperSettingsNav(href.slice(1));
  });
}
function closeSettingsDialog(){
  settingsLoadToken+=1;
  settingsLoadingMode='';
  setSettingsButtonLoading(false);
  globalThis.WebPaperFormatSettings?.close?.();
  const modal=document.getElementById('settingsModal');
  if(modal&&modal.classList.contains('open')){
    modal.classList.remove('open');
    document.body.style.overflow='';
    if(modalPreviousFocus&&typeof modalPreviousFocus.focus==='function'){
      modalPreviousFocus.focus();
      modalPreviousFocus=null;
    }
  }
  setSettingsContentState('idle');
}
function closeSettings({saved=false}={}){
  if(!isPaperMode())globalThis.DocxToolOfficialSettingsWebAdapter?.finishEdit?.(saved);
  globalThis.WebPaperFormatSettings?.close?.();
  if(isPaperMode()&&paperSettingsDraftTemplateId){
    if(paperSettingsDraftTemplateId!==currentPaperTemplateId){
      currentPaperTemplateId=paperSettingsDraftTemplateId;
      renderPaperTemplateOptions();
      updateFormatContext();
    }
    paperSettingsDraftTemplateId='';
  }
  closeSettingsDialog();
}
function cancelPaperSettings(){
  if(globalThis.WebPaperFormatSettings)return globalThis.WebPaperFormatSettings.cancel();
  closeSettings();
}
async function savePaperSettings(){
  if(globalThis.WebPaperFormatSettings){
    try{
      const overlay=await globalThis.WebPaperFormatSettings.save();
      if(overlay===null){status('请选择论文模板后再保存','error');return}
      return overlay;
    }catch(error){
      const message='论文格式设置本地保存失败，当前修改仍保留，请重试';
      const state=document.getElementById('paperSettingsState');
      const hint=document.getElementById('paperSettingsSaveHint');
      if(state)state.textContent=message;
      if(hint)hint.textContent='本地保存失败，当前修改仍保留在窗口中。';
      status(message,'error');
      return null;
    }
  }
  if(!currentPaperTemplateId){status('请选择论文模板后再保存','error');return}
  const selected=paperTemplates.find(template=>template.id===currentPaperTemplateId);
  paperSettingsDraftTemplateId='';
  closeSettingsDialog();
  updateFormatContext();
  status(`论文格式设置已保存，将使用${selected?.name||'当前模板'}进行下一次排版`,'done');
}
function settingsModeKey(mode=document_type){return mode==='paper'?'paper':'official'}
function setSettingsContentState(state,mode=settingsLoadingMode,message=''){
  settingsContentState=state;
  if(state==='ready')settingsReadyMode=settingsModeKey(mode);
  else settingsReadyMode='';
  const currentMode=settingsModeKey();
  const ready=state==='ready'&&settingsReadyMode===currentMode;
  const loading=document.getElementById('settingsLoadingView');
  const loadingMessage=document.getElementById('settingsLoadingMessage');
  const error=document.getElementById('settingsErrorView');
  const errorMessage=document.getElementById('settingsErrorMessage');
  const retry=document.getElementById('settingsRetryButton');
  const modal=document.getElementById('settingsModal');
  if(loading){
    loading.hidden=state!=='loading';
    loading.setAttribute?.('aria-busy',String(state==='loading'));
  }
  if(loadingMessage&&state==='loading')loadingMessage.textContent=currentMode==='paper'?'正在加载论文格式设置…':'正在加载格式设置…';
  if(error){error.hidden=state!=='error'}
  if(errorMessage&&state==='error')errorMessage.textContent=message||'格式设置加载失败，请稍后重试。';
  if(retry)retry.disabled=state==='loading';
  if(modal)modal.setAttribute?.('aria-busy',String(state==='loading'));
  updateSettingsModalView(ready);
}
function updateSettingsModalView(readyOverride=null){
  const paper=isPaperMode();
  const ready=readyOverride===null
    ? settingsContentState==='ready'&&settingsReadyMode===settingsModeKey()
    : readyOverride;
  const settingsModal=document.getElementById('settingsModal');
  const settings=settingsModal?.querySelector?.('.settings');
  if(settings)settings.classList.toggle('paper-settings-mode',paper);
  const paperView=document.getElementById('paperSettingsView');
  const officialView=document.getElementById('officialSettingsView');
  if(paperView)paperView.hidden=!ready||!paper;
  if(officialView)officialView.hidden=!ready||paper;
  const title=document.getElementById('settingsTitle');
  if(title)title.textContent=paper?'论文格式设置':'格式设置';
}
function setSettingsButtonLoading(loading){
  settingsButtonLoading=Boolean(loading);
  publishShell({canOpenSettings:!uploadInProgress&&!settingsButtonLoading});
}
let officialSettingsPromise = null;
function ensureOfficialSettingsReady() {
  if (!officialSettingsPromise) {
    officialSettingsPromise=Promise.resolve().then(async()=>{
      await ensureOfficialSettingsScriptsReady();
      if(typeof loadOfficialFormatSettingsMarkup==='function')await loadOfficialFormatSettingsMarkup();
      const adapter=globalThis.DocxToolOfficialSettingsWebAdapter;
      if(!adapter?.initialize)throw new Error('OFFICIAL_FORMAT_SETTINGS_ADAPTER_MISSING');
      await ensureUserSessionReady().catch(()=>null);
      await adapter.initialize();
    }).catch(error=>{
      officialSettingsPromise=null;
      throw error;
    });
  }
  return officialSettingsPromise;
}
let paperSettingsPromise = null;
function ensurePaperSettingsReady() {
  if (!paperSettingsPromise) {
    paperSettingsPromise=Promise.resolve().then(async()=>{
      await ensurePaperSettingsScriptsReady();
      const adapter=globalThis.DocxToolPaperSettingsWebAdapter||globalThis.WebPaperFormatSettings;
      if(!adapter?.load)throw new Error('PAPER_FORMAT_SETTINGS_ADAPTER_MISSING');
      await adapter.load();
      await adapter.loadLocalOverlays?.();
      await configurePaperFormatSettings();
      await renderPaperConflictActions(currentPaperTemplateId);
      void syncPaperOverlays();
    }).catch(error=>{
      paperSettingsPromise=null;
      throw error;
    });
  }
  return paperSettingsPromise;
}

let userSessionPromise = null;
function ensureUserSessionReady(){
  if(!userSessionPromise){
    userSessionPromise=refreshUserSession().catch(err => {
      userSessionPromise = null;
      throw err;
    });
  }
  return userSessionPromise;
}

function ensureSettingsForMode(mode){return settingsModeKey(mode)==='paper'?ensurePaperSettingsReady():ensureOfficialSettingsReady()}
async function ensureSettingsForCurrentMode(){
  try{
    await ensureSettingsForMode(settingsModeKey());
    return true;
  }catch(_){
    status(
      isPaperMode()
        ? '论文格式设置加载失败，请稍后重试'
        : '格式设置加载失败，请稍后重试',
      'error'
    );
    return false;
  }
}
function yieldToPaint(){
  return new Promise(resolve=>{
    const afterYield=()=>setTimeout(resolve,0);
    const afterFrame=()=>{
      if(typeof globalThis.scheduler?.yield==='function'){
        Promise.resolve(globalThis.scheduler.yield()).then(afterYield,afterYield);
      }else afterYield();
    };
    if(typeof globalThis.requestAnimationFrame==='function')globalThis.requestAnimationFrame(afterFrame);
    else afterFrame();
  });
}
function settingsLoadErrorMessage(mode){
  return settingsModeKey(mode)==='paper'
    ? '论文格式设置加载失败，请检查网络后重试。'
    : '格式设置加载失败，请检查网络后重试。';
}
function settingsLoadIsActive(token,mode){
  const modal=document.getElementById('settingsModal');
  return token===settingsLoadToken&&settingsLoadingMode===settingsModeKey(mode)&&modal?.classList?.contains?.('open');
}
async function initializeSettingsModal(mode,token){
  try{
    await yieldToPaint();
    if(!settingsLoadIsActive(token,mode))return false;
    await Promise.all([ensureSettingsStylesReady(mode),ensureSettingsForMode(mode)]);
    if(!settingsLoadIsActive(token,mode))return false;
    setSettingsContentState('ready',mode);
    renderPaperTemplateOptions();
    updateSettingsModalView();
    if(settingsModeKey(mode)==='paper'){
      paperSettingsDraftTemplateId=currentPaperTemplateId;
      if(globalThis.WebPaperFormatSettings)globalThis.WebPaperFormatSettings.open(currentPaperTemplateId);
      else{initPaperSettingsNavigation();setPaperSettingsNav('paperSettingTemplate')}
    }else{
      globalThis.DocxToolOfficialSettingsWebAdapter?.open?.();
    }
    const modal=document.getElementById('settingsModal');
    const first=modal?.querySelector?.('button:not([disabled]), select:not([disabled]), input:not([disabled])');
    const closeButton=modal?.querySelector?.('.settings-head .close');
    if(document.activeElement===closeButton||!document.activeElement)requestAnimationFrame(()=>first?.focus());
    return true;
  }catch(error){
    if(settingsLoadIsActive(token,mode)){
      setSettingsContentState('error',mode,settingsLoadErrorMessage(mode));
    }
    return false;
  }finally{
    if(token===settingsLoadToken)setSettingsButtonLoading(false);
  }
}
function openSettings(){
  if(settingsButtonLoading)return Promise.resolve(false);
  const modal=document.getElementById('settingsModal');
  if(!modal)return Promise.resolve(false);
  const mode=settingsModeKey();
  settingsLoadingMode=mode;
  const token=++settingsLoadToken;
  modalPreviousFocus=document.activeElement;
  setSettingsButtonLoading(true);
  setSettingsContentState('loading',mode);
  updateSettingsModalView();
  modal.classList.add('open');
  document.body.style.overflow='hidden';
  modal.querySelector?.('.settings-head .close')?.focus?.();
  return initializeSettingsModal(mode,token);
}
function retrySettingsLoad(){
  const modal=document.getElementById('settingsModal');
  if(!modal?.classList?.contains?.('open'))return openSettings();
  const mode=settingsLoadingMode||settingsModeKey();
  const token=++settingsLoadToken;
  settingsLoadingMode=settingsModeKey(mode);
  setSettingsButtonLoading(true);
  setSettingsContentState('loading',mode);
  updateSettingsModalView();
  return initializeSettingsModal(mode,token);
}
async function configurePaperFormatSettings(){
  if(!globalThis.WebPaperFormatSettings)return;
  const conflictActions=document.getElementById('paperConflictActions');
  if(conflictActions&&!conflictActions.dataset.bound){
    conflictActions.dataset.bound='true';
    conflictActions.querySelector('[data-action="restore-paper-server"]')?.addEventListener('click',()=>void resolvePaperOverlayConflict(conflictActions.dataset.templateId||currentPaperTemplateId,'server'));
    conflictActions.querySelector('[data-action="rebase-paper-local"]')?.addEventListener('click',()=>void resolvePaperOverlayConflict(conflictActions.dataset.templateId||currentPaperTemplateId,'rebase'));
  }
  await globalThis.WebPaperFormatSettings.configure({
    onTemplateChange(id){
      currentPaperTemplateId=id;
      updateFormatContext();
    },
    onSave(id){
      currentPaperTemplateId=id;
      paperSettingsDraftTemplateId='';
      closeSettingsDialog();
      updateFormatContext();
      const selected=paperTemplates.find(template=>template.id===id);
      status(`论文格式设置已保存，将使用${selected?.name||'当前模板'}进行下一次排版`,'done');
    },
    onCancel(id){
      if(id)currentPaperTemplateId=id;
      paperSettingsDraftTemplateId='';
      closeSettingsDialog();
      updateFormatContext();
    }
  });
}
function publishProgress(){publishShell({progress:{...shellProgress}})}
function status(text,cls){
  const notice=document.getElementById('formatRuleNotice');
  if(!notice)return;
  const message=String(text||'').trim();
  notice.textContent=message;
  notice.hidden=!message;
  notice.classList.toggle('done',cls==='done');
  notice.classList.toggle('error',cls==='error');
}
function sizeLabel(bytes){const kb=bytes/1024;return kb>=1024?(kb/1024).toFixed(1)+' MB':kb.toFixed(1)+' KB'}
function setTaskPhase(phase,text='',kind=''){
  const steps={idle:0,uploading:1,queued:2,processing:3,exporting:4,completed:4,failed:0};
  const normalized=Object.prototype.hasOwnProperty.call(steps,phase)?phase:'processing';
  shellProgress={visible:normalized!=='idle',phase:normalized,message:String(text||''),kind:kind||'',activeStep:steps[normalized]};
  publishProgress();
}
function resetTaskProgress(){shellProgress={visible:false,phase:'idle',message:'',kind:'',activeStep:0};publishProgress()}
function fieldLabel(field){
  const raw=String(field||'').trim();
  const m=raw.match(/^styles\[(\d+)\]\.size$/);
  if(m){
    if(m[1]==='6')return'数字字号';
    if(m[1]==='7')return'字母字号';
  }
  return raw;
}
function sentence(text){
  const raw=String(text||'配置不完整').trim();
  return /[。！？.!?]$/.test(raw)?raw:raw+'。';
}
function configErrorMessage(text,detail={}){
  let field=detail.field||'';
  let reason=detail.reason||text||'配置不完整';
  if(!field&&typeof reason==='string'){
    const m=reason.match(/^([^:：]+):\s*(.+)$/);
    if(m){field=m[1];reason=m[2]}
  }
  if(field){
    const label=fieldLabel(field);
    const separator=/^[A-Za-z0-9_[\].]+$/.test(label)?' ':'';
    return '格式设置无效：'+label+separator+sentence(reason);
  }
  return '格式设置无效：'+sentence(reason);
}
function friendlyError(text,code,detail={}){if(code==='PROXY_REQUIRED')return'当前请求缺少前端代理校验，请通过 Cloudflare Pages 前端页面或同源 /api 代理访问。';if(code==='UNAUTHORIZED'||code==='CSRF_INVALID')return'管理员会话已失效，请重新登录后再试。';if(code==='FORMAT_CONFIG_INVALID')return configErrorMessage(text,detail);if(code==='FORMAT_CONFIG_TOO_LARGE')return'格式设置内容过大，请减少自定义规则后再上传。';if(code==='PAPER_FORMAT_CONFIG_INVALID')return'论文格式设置无效，请检查后重试。';if(code==='PAPER_FORMAT_CONFIG_TOO_LARGE')return'论文格式设置内容过大，请减少修改项后重试。';if(code==='PAPER_TEMPLATE_REQUIRED')return'请选择论文模板后再开始排版。';if(code==='PAPER_TEMPLATE_NOT_FOUND'||code==='PAPER_TEMPLATE_INVALID')return'所选论文模板不可用，请重新选择。';if(code==='PAPER_FORMAT_CONFIG_FORBIDDEN'||code==='PAPER_OFFICIAL_OPTIONS_FORBIDDEN'||code==='PAPER_OPTIONS_FORBIDDEN')return'论文排版请求参数无效，请重新选择论文模板后再试。';if(code==='PAPER_IMPORT_FAILED')return'暂时无法识别该文档的论文结构，请检查文件内容后重试。';if(code==='PAPER_RENDER_FAILED'||code==='PAPER_TASK_FAILED')return'论文排版失败，请稍后重试。';if(!text)return'处理失败，请检查文档是否损坏或包含特殊对象。';if(text.includes('too large')||text.includes('过大'))return'文件过大，请压缩到 10MB 以内后重试。';if(text.includes('format')||text.includes('docx'))return'文件格式不支持，请上传 .docx 文件。';if(text.includes('network')||text.includes('网络'))return'网络异常，请检查网络后重新上传。';return text}
function warnSuffix(task){const list=Array.isArray(task?.compatibility_warnings)?task.compatibility_warnings.filter(Boolean):[];return list.length?'；'+list.join('；'):''}
function safeCollectConfig(){try{const config=collectConfig();config.document_type=document_type;return config}catch(e){const err=new Error(e?.message||'配置生成失败');err.code='FORMAT_CONFIG_INVALID';err.reason=err.message;throw err}}
function selectFile(file){
  if(uploadInProgress||!file)return;
  displayedFile=null;
  pendingFile=null;
  pendingDownload=null;
  publishShell({result:{visible:false,retryDownload:false,downloadName:''}});
  const name=String(file.name||'');
  if(!name.toLowerCase().endsWith('.docx')){
    setTaskPhase('failed','请上传 .docx 文件','error');
    updateFormatContext();
    return;
  }
  if(Number(file.size)>maxUploadSizeMb*1024*1024){
    setTaskPhase('failed',`文件过大，请小于 ${maxUploadSizeMb} MB`,'error');
    updateFormatContext();
    return;
  }
  pendingFile=file;
  displayedFile=file;
  resetTaskProgress();
  updateFormatContext();
}
function startFormatting(){
  if(uploadInProgress)return;
  if(!pendingFile){
    setTaskPhase('failed','请先选择 .docx 文件','error');
    updateFormatContext();
    return;
  }
  if(isPaperMode()&&!currentPaperTemplateId){
    setTaskPhase('failed','请选择论文模板后再开始排版','error');
    updateFormatContext();
    return;
  }
  return upload(pendingFile);
}
async function upload(f){
  if(!f||uploadInProgress)return;
  publishShell({result:{visible:false,retryDownload:false,downloadName:''}});
  if(!f.name.toLowerCase().endsWith('.docx')){setTaskPhase('failed','请上传 .docx 文件','error');return}
  if(f.size>maxUploadSizeMb*1024*1024){setTaskPhase('failed',`文件过大，请小于 ${maxUploadSizeMb} MB`,'error');return}
  const mode=document_type;
  uploadInProgress=true;
  updateFormatContext();
  try{
    const paper=mode==='paper';
    if(paper&&!currentPaperTemplateId){setTaskPhase('failed','请选择论文模板后再开始排版','error');return}
    setTaskPhase('uploading',paper?'论文上传中':'文件上传中');
    let resp,config=null;
    if(paper){
      try{
        await ensurePaperSettingsReady();
      }catch(_){
        setTaskPhase('failed','论文格式设置加载失败，请稍后重试','error');
        return;
      }
    }else{
      try{
        await ensureOfficialSettingsReady();
      }catch(_){
        setTaskPhase('failed','格式设置加载失败，请稍后重试','error');
        return;
      }
      try{config=safeCollectConfig()}catch(e){setTaskPhase('failed',friendlyError(e.message,e.code,e),'error');return}
    }
    try{
      let headers={
        'Content-Type':'application/octet-stream',
        'X-Filename':encodeURIComponent(f.name)
      };
      const webDeviceId=getWebDeviceId();
      if(webDeviceId)headers['X-DocxTool-Web-Device-ID']=webDeviceId;
      if(paper){
        headers['X-Format-Mode']='paper';
        headers['X-Paper-Template-Id']=currentPaperTemplateId;
        const overlay=globalThis.WebPaperFormatSettings?.submissionOverlay(currentPaperTemplateId);
        if(overlay){
          headers['X-Paper-Format-Config']=base64UrlJson(overlay);
          headers['X-Paper-Format-Config-Encoding']='base64url-json';
        }
      }else{
        const tpl=templateStore.find(t=>t.id===currentPresetId)||templateStore[0];
        const presetName=document.getElementById('settingPresetName')?.value||tpl?.name||'党政机关公文格式';
        const processingMode=document.getElementById('settingMode')?.value||'smart';
        headers={
          ...headers,
          'X-Preset-Id':normalizePresetId(currentPresetId),
          'X-Preset-Name':encodeURIComponent(presetName),
          'X-Template-Type':templateType(tpl)==='custom'?'custom':'builtin',
          'X-Processing-Mode':processingMode,
          'X-Format-Config':base64UrlJson(config),
          'X-Format-Config-Encoding':'base64url-json'
        };
      }
      resp=await fetch(api('/upload'),{method:'PUT',headers,body:f});
    }catch(e){setTaskPhase('failed','网络异常，请检查网络后重试','error');return}
    if(!resp.ok){let e={};try{e=await resp.json()}catch(_){}setTaskPhase('failed',friendlyError(e.error||'服务器异常',e.code,e),'error');return}
    let task;
    let receiptIssue='';
    try{
      task=await resp.json();
      if(typeof task?.task_id!=='string'||!/^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i.test(task.task_id)){
        receiptIssue='invalid_task_id';
      }
    }catch(_){receiptIssue='invalid_json'}
    if(receiptIssue){
      console.warn('[WEB][upload] web.upload.receipt.invalid',{reason:receiptIssue,http_status:resp.status});
      setTaskPhase('failed','未能确认上传结果，排版任务可能已提交。','error');
      return;
    }
    const task_id=task.task_id;
    setTaskPhase('queued',(task.message||(paper?'论文任务排队中':'排队中'))+warnSuffix(task));
    let consecutiveStatusFailures=0;
    let statusDelayMs=150;
    let knownStatus=String(task.status||'queued');
    let knownPhase=String(task.phase||'queued');
    while(true){
      await new Promise(r=>setTimeout(r,statusDelayMs));
      try{
        const statusUrl=api('/v2/status/'+task_id)+`?wait_ms=5000&known_status=${encodeURIComponent(knownStatus)}&known_phase=${encodeURIComponent(knownPhase)}`;
        const r=await fetch(statusUrl);
        if(!r.ok)throw new Error('TASK_STATUS_HTTP_'+r.status);
        const t=await r.json();
        consecutiveStatusFailures=0;
        statusDelayMs=150;
        knownStatus=String(t.status||'');
        knownPhase=String(t.phase||'');
        if(t.status==='queued'){
          setTaskPhase('queued',(t.message||(paper?'论文任务排队中':`排队中，前方还有 ${t.queue_ahead||0} 个任务`))+warnSuffix(t));
          continue;
        }
        if(t.status==='processing'){
          const phase=['processing','exporting'].includes(t.phase)?t.phase:'processing';
          const phaseText=phase==='exporting'
            ?(paper?'正在生成论文排版文件':'正在生成下载文件')
            :(t.message||(paper?'正在识别并排版论文':`正在应用${processingTypeLabel()}`));
          setTaskPhase(phase,phaseText+warnSuffix(t));
          continue;
        }
        if(t.status==='done'){
          setTaskPhase('exporting',(paper?'论文排版完成，正在下载':'排版完成，正在下载')+warnSuffix(t));
          const name=f.name.replace(/\.docx$/i,(paper?'_论文排版':(config?.output_suffix||'_排版'))+'.docx');
          pendingDownload={taskId:task_id,name};
          break;
        }
        if(['error','failed','timeout','interrupted','expired'].includes(t.status)){setTaskPhase('failed',friendlyError(t.error||t.message||('任务已'+t.status),t.error_code||t.code,t),'error');return}
        setTaskPhase('failed','任务状态异常，请重新上传','error');return
      }catch(_){
        consecutiveStatusFailures+=1;
        statusDelayMs=Math.min(3000,statusDelayMs+500);
        if(consecutiveStatusFailures>=3){setTaskPhase('failed','状态查询连续失败，请检查网络后重试','error');return}
      }
    }
    // 下载与状态查询分别计数，不再用 done 状态清零下载失败次数。
    await downloadResult(pendingDownload);
  }finally{
    uploadInProgress=false;
    renderFormatTypes();
  }
}
async function downloadResult({taskId,name}){
  for(let attempt=1;attempt<=3;attempt++){
    try{
      const response=await fetch(api('/download/'+taskId),{signal:globalThis.AbortSignal?.timeout?.(60000)});
      if(!response.ok){
        let detail={};
        try{detail=await response.json()}catch(_){}
        logBrowserFailure('web.download.failed','下载请求失败',null,response.status);
        setTaskPhase('failed',friendlyError(detail.error||'下载失败',detail.code,detail),'error');
        if(response.status>=500)publishShell({result:{retryDownload:true}});
        return;
      }
      const type=String(response.headers.get('content-type')||'').split(';',1)[0].trim().toLowerCase();
      if(type!=='application/vnd.openxmlformats-officedocument.wordprocessingml.document'){
        logBrowserFailure('web.download.type.invalid','服务器未返回 DOCX 文件',null,response.status);
        setTaskPhase('failed','下载失败：服务器未返回 DOCX 文件','error');
        return;
      }
      const blob=await response.blob();
      if(lastDownloadUrl)URL.revokeObjectURL(lastDownloadUrl);
      lastDownloadUrl=URL.createObjectURL(blob);
      lastDownloadName=name;
      triggerDownload(lastDownloadUrl,name);
      pendingDownload=null;
      pendingFile=null;
      displayedFile=null;
      setTaskPhase('completed','下载完成','done');
      publishShell({result:{visible:true,retryDownload:false,downloadName:name}});
      return;
    }catch(error){
      logBrowserFailure('web.download.interrupted','文件下载中断（第 '+attempt+' 次）',error);
      if(attempt<3)await new Promise(resolve=>setTimeout(resolve,500*attempt));
    }
  }
  setTaskPhase('failed','排版已完成，文件下载中断。请重试下载，无需重新排版。','error');
  publishShell({result:{retryDownload:true}});
}
function triggerDownload(url,name){const a=document.createElement('a');a.href=url;a.download=name;a.click()}
async function redownload(){
  if(uploadInProgress)return;
  if(!pendingDownload){
    if(lastDownloadUrl)triggerDownload(lastDownloadUrl,lastDownloadName);
    return;
  }
  uploadInProgress=true;
  updateFormatContext();
  setTaskPhase('exporting','正在重新下载');
  try{await downloadResult(pendingDownload)}
  finally{uploadInProgress=false;updateFormatContext()}
}
function resetUpload(){
  if(uploadInProgress)return;
  pendingFile=null;displayedFile=null;pendingDownload=null;
  if(lastDownloadUrl)URL.revokeObjectURL(lastDownloadUrl);
  lastDownloadUrl='';lastDownloadName='';
  publishShell({result:{visible:false,retryDownload:false,downloadName:''}});
  resetTaskProgress();
  renderFormatTypes();
}

let formatActionsBound=false;
function registerFormatShellCommands(){
  const shell=currentFormatShell();
  if(!shell?.registerCommands)return false;
  shell.registerCommands({
    'select-type':id=>selectDocumentType(id,{scroll:false}),
    'select-file':file=>selectFile(file),
    'start-text-format':file=>{
      selectFile(file);
      if(pendingFile===file)return startFormatting();
      return undefined;
    },
    'open-settings':()=>openSettings(),
    'start-format':()=>startFormatting(),
    redownload:()=>redownload(),
    'reset-upload':()=>resetUpload()
  });
  return true;
}
function bindFormatActions(){
  if(formatActionsBound)return;
  formatActionsBound=true;
  registerFormatShellCommands();
  globalThis.addEventListener?.('docxtool:format-shell-ready',()=>{
    registerFormatShellCommands();
    updateFormatContext();
  });
  document.addEventListener('click',event=>{
    const trigger=event.target?.closest?.('[data-action]');
    if(!trigger)return;
    const action=String(trigger.dataset?.action||'');
    if(action==='close-auth'){event.preventDefault();closeAuth();return}
    if(action==='toggle-password'){event.preventDefault();toggleAuthPassword(trigger.dataset?.target||'',trigger);return}
    if(action==='toggle-auth-mode'){event.preventDefault();toggleAuthMode();return}
    if(action==='close-settings'){event.preventDefault();closeSettings();return}
    if(action==='retry-settings'){event.preventDefault();retrySettingsLoad();return}
    if(action==='cancel-paper-settings'){event.preventDefault();cancelPaperSettings();return}
    if(action==='save-paper-settings'){event.preventDefault();void savePaperSettings();return}
  });
  document.addEventListener('change',event=>{
    const target=event.target;
    if(target?.dataset?.action==='template-select'){selectTemplate(target.value);return}
    if(target?.dataset?.action==='paper-template-select'){selectPaperTemplate(target.value);return}
  });
  document.getElementById('authForm')?.addEventListener('submit',submitAuth);
  const authModal=document.getElementById('authModal');
  authModal?.addEventListener('click',event=>{if(event.target===authModal)closeAuth()});
  const settingsModal=document.getElementById('settingsModal');
  settingsModal?.addEventListener('click',event=>{if(event.target===settingsModal)closeSettings()});
}

function scheduleBackgroundSync({force=false}={}){
  if(!force&&lastBackgroundSyncAt&&Date.now()-lastBackgroundSyncAt<BACKGROUND_SYNC_FRESH_MS)return;
  if(backgroundSyncDebounceTimer)clearTimeout(backgroundSyncDebounceTimer);
  backgroundSyncDebounceTimer=setTimeout(()=>{
    backgroundSyncDebounceTimer=null;
    if(!force&&lastBackgroundSyncAt&&Date.now()-lastBackgroundSyncAt<BACKGROUND_SYNC_FRESH_MS)return;
    syncLocalFirstCursors().then(synced=>{if(synced)lastBackgroundSyncAt=Date.now()}).catch(error=>{logBrowserFailure('web.background_sync.failed','后台模板同步流程意外中断',error)});
  },BACKGROUND_SYNC_DEBOUNCE_MS);
}
function bindBackgroundSync(){
  if(backgroundSyncBound)return;
  backgroundSyncBound=true;
  if(typeof window==='undefined'||typeof window.addEventListener!=='function')return;
  window.addEventListener('online',()=>scheduleBackgroundSync({force:true}));
  window.addEventListener('focus',()=>scheduleBackgroundSync());
  if(typeof document!=='undefined'&&typeof document.addEventListener==='function'){
    document.addEventListener('visibilitychange',()=>{
      if(document.visibilityState==='visible')scheduleBackgroundSync();
    });
  }
  if(typeof window.setInterval==='function')backgroundSyncTimer=window.setInterval(()=>scheduleBackgroundSync(),5*60*1000);
}
function bootstrapCritical(){
  loadEmbeddedFormatTypes();
  bindFormatActions();
  renderFormatTypes();
  bindBackgroundSync();
}
async function bootstrapBackground(){
  warmSettingsResources();
  const work=[loadClientConfig(),ensureUserSessionReady().catch(()=>null)];
  if(!isPaperMode())work.push(ensureOfficialSettingsReady());
  if(isPaperMode()&&!paperTemplates.length&&!paperTemplatesLoading)work.push(loadPaperTemplates());
  await Promise.allSettled(work);
  if(paperSettingsPromise)void syncPaperOverlays();
}
function bootstrap(){
  bootstrapCritical();
  void bootstrapBackground();
}
document.addEventListener('keydown',event=>{
  if(document.getElementById('templateDeleteDialog')?.open)return;
  const activeModal=activeModalDescriptor();
  if(!activeModal)return;
  if(event.key==='Escape'){
    event.preventDefault();
    activeModal.close();
  }else if(event.key==='Tab'){
    trapModalFocus(activeModal.root,event);
  }
});
bootstrap();
