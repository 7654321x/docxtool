/* WPS-owned Official settings UI controller. Keep config semantics compatible with the backend contract. */
var globalObject = typeof globalThis !== "undefined" ? globalThis : (typeof window !== "undefined" ? window : this);
const DEFAULT_PRESET_ID='official_document';
const LOCAL_TEMPLATE_KEY='docxtool_custom_templates_v2';
let templateApiAvailable=false;
let currentPresetId=DEFAULT_PRESET_ID;
let templateStore=[
  {id:DEFAULT_PRESET_ID,name:'党政机关公文格式',type:'system',template_type:'system',is_system:true,is_default:true,description:'默认公文格式，适合通知、报告、请示、汇报等正式材料。'}
];
const fonts=['方正小标宋简体','方正大标宋简体','方正小标宋_GBK','方正仿宋_GBK','方正黑体_GBK','方正楷体_GBK','方正书宋_GBK','方正宋黑简体','黑体','楷体_GB2312','仿宋_GB2312','仿宋','宋体','新宋体','华文中宋','华文宋体','华文仿宋','华文楷体','华文细黑','微软雅黑','微软雅黑 Light','等线','等线 Light','思源宋体','思源黑体','Noto Serif CJK SC','Noto Sans CJK SC','Times New Roman','Arial','Calibri','Cambria','Georgia'];
const sizes=['初号','小初','一号','小一','二号','小二','三号','小三','四号','小四','五号','小五','六号','小六','七号','八号'];
const languages=['中文','阿拉伯数字','英文字母','中英文混排'];
const alignments=['居中','左对齐','右对齐','两端对齐'];
const indents=['0','1字符','1.5字符','2字符','2.5字符','3字符'];
const DEFAULT_STYLE_ROWS=[
  {key:'title',name:'主标题',font:'方正小标宋简体',size:'二号',bold:false,pattern:'无样式',language:'中文',indent:'0',align:'居中',leftIndent:'0字符',rightIndent:'0字符',spacingBefore:'0行',spacingAfter:'0行',pageBreakBefore:false},
  {key:'level1',name:'一级标题',font:'黑体',size:'三号',bold:false,pattern:'一、',language:'中文数字',indent:'2字符',align:'左对齐',leftIndent:'0字符',rightIndent:'0字符',spacingBefore:'0行',spacingAfter:'0行',pageBreakBefore:false},
  {key:'level2',name:'二级标题',font:'楷体_GB2312',size:'三号',bold:true,pattern:'（一）',language:'中文数字',indent:'2字符',align:'左对齐',leftIndent:'0字符',rightIndent:'0字符',spacingBefore:'0行',spacingAfter:'0行',pageBreakBefore:false},
  {key:'level3',name:'三级标题',font:'仿宋_GB2312',size:'三号',bold:true,pattern:'1.',language:'阿拉伯数字',indent:'2字符',align:'左对齐',leftIndent:'0字符',rightIndent:'0字符',spacingBefore:'0行',spacingAfter:'0行',pageBreakBefore:false},
  {key:'level4',name:'四级标题',font:'仿宋_GB2312',size:'三号',bold:false,pattern:'(1)',language:'阿拉伯数字',indent:'2字符',align:'左对齐',leftIndent:'0字符',rightIndent:'0字符',spacingBefore:'0行',spacingAfter:'0行',pageBreakBefore:false},
  {key:'body',name:'正文',font:'仿宋_GB2312',size:'三号',bold:false,pattern:'无样式',language:'无样式',indent:'2字符',align:'两端对齐',leftIndent:'0字符',rightIndent:'0字符',spacingBefore:'0行',spacingAfter:'0行',pageBreakBefore:false},
  {key:'number',name:'数字',font:'Times New Roman',size:'',bold:false,pattern:'无样式',language:'无样式',indent:'0',align:'左对齐',leftIndent:'0字符',rightIndent:'0字符',spacingBefore:'0行',spacingAfter:'0行',pageBreakBefore:false},
  {key:'letter',name:'字母',font:'Times New Roman',size:'',bold:false,pattern:'无样式',language:'无样式',indent:'0',align:'左对齐',leftIndent:'0字符',rightIndent:'0字符',spacingBefore:'0行',spacingAfter:'0行',pageBreakBefore:false},
  {key:'page_number',name:'页码设置',font:'宋体',size:'四号',bold:false,pattern:'— 1 —',language:'阿拉伯数字',indent:'0',align:'奇右|偶左',leftIndent:'0字符',rightIndent:'0字符',spacingBefore:'0行',spacingAfter:'0行',pageBreakBefore:false},
  {key:'superscript',name:'正文上标',font:'Times New Roman',size:'三号',bold:false,pattern:'[n]',language:'阿拉伯数字',indent:'0',align:'左对齐',leftIndent:'0字符',rightIndent:'0字符',spacingBefore:'0行',spacingAfter:'0行',pageBreakBefore:false},
  {key:'recipient',name:'主送对象',font:'仿宋_GB2312',size:'三号',bold:false,pattern:'无样式',language:'无样式',indent:'0',align:'左对齐',leftIndent:'0字符',rightIndent:'0字符',spacingBefore:'1行',spacingAfter:'0行',pageBreakBefore:false},
  {key:'date_line',name:'日期行',font:'楷体_GB2312',size:'三号',bold:true,pattern:'无样式',language:'无样式',indent:'0',align:'居中',leftIndent:'0字符',rightIndent:'0字符',spacingBefore:'1行',spacingAfter:'0行',pageBreakBefore:false},
  {key:'author',name:'作者行',font:'楷体_GB2312',size:'三号',bold:true,pattern:'无样式',language:'无样式',indent:'0',align:'居中',leftIndent:'0字符',rightIndent:'0字符',spacingBefore:'0行',spacingAfter:'0行',pageBreakBefore:false},
  {key:'role',name:'职务名称',font:'楷体_GB2312',size:'三号',bold:true,pattern:'无样式',language:'无样式',indent:'0',align:'居中',leftIndent:'0字符',rightIndent:'0字符',spacingBefore:'0行',spacingAfter:'0行',pageBreakBefore:false},
  {key:'centered_title',name:'居中小标题',font:'黑体',size:'三号',bold:false,pattern:'无样式',language:'无样式',indent:'0',align:'居中',leftIndent:'0字符',rightIndent:'0字符',spacingBefore:'0.5行',spacingAfter:'0.5行',pageBreakBefore:false},
  {key:'closing',name:'结束语',font:'黑体',size:'三号',bold:false,pattern:'无样式',language:'无样式',indent:'0',align:'居中',leftIndent:'0字符',rightIndent:'0字符',spacingBefore:'0行',spacingAfter:'0行',pageBreakBefore:false},
  {key:'glossary_item',name:'名词解释条目',font:'仿宋_GB2312',glossaryLabelFont:'黑体',size:'三号',bold:false,pattern:'无样式',language:'无样式',indent:'2字符',align:'两端对齐',leftIndent:'0字符',rightIndent:'0字符',spacingBefore:'0行',spacingAfter:'0行',pageBreakBefore:false},
  {key:'attachment_note',name:'附件说明',font:'仿宋_GB2312',size:'三号',bold:false,pattern:'无样式',language:'无样式',indent:'自动',align:'左对齐',leftIndent:'2字符',rightIndent:'0字符',spacingBefore:'1行',spacingAfter:'0行',pageBreakBefore:false},
  {key:'attachment_note_item',name:'附件说明续项',font:'仿宋_GB2312',size:'三号',bold:false,pattern:'无样式',language:'无样式',indent:'自动',align:'左对齐',leftIndent:'5字符',rightIndent:'0字符',spacingBefore:'0行',spacingAfter:'0行',pageBreakBefore:false},
  {key:'attachment_page_mark',name:'附件正文标记',font:'黑体',size:'三号',bold:false,pattern:'无样式',language:'无样式',indent:'0',align:'左对齐',leftIndent:'0字符',rightIndent:'0字符',spacingBefore:'0行',spacingAfter:'1行',pageBreakBefore:true},
  {key:'attachment_title',name:'附件正文标题',font:'方正小标宋简体',size:'二号',bold:false,pattern:'无样式',language:'无样式',indent:'0',align:'居中',leftIndent:'0字符',rightIndent:'0字符',spacingBefore:'1行',spacingAfter:'1行',pageBreakBefore:false},
  {key:'attachment_body',name:'附件正文',font:'仿宋_GB2312',size:'三号',bold:false,pattern:'无样式',language:'无样式',indent:'2字符',align:'两端对齐',leftIndent:'0字符',rightIndent:'0字符',spacingBefore:'0行',spacingAfter:'0行',pageBreakBefore:false},
  {key:'sign_org',name:'落款署名',font:'仿宋_GB2312',size:'三号',bold:false,pattern:'无样式',language:'无样式',indent:'0',align:'右对齐',leftIndent:'0字符',rightIndent:'自动',spacingBefore:'1行',spacingAfter:'0行',pageBreakBefore:false},
  {key:'sign_date',name:'落款日期',font:'仿宋_GB2312',size:'三号',bold:false,pattern:'无样式',language:'无样式',indent:'0',align:'右对齐',leftIndent:'0字符',rightIndent:'4字符',spacingBefore:'0行',spacingAfter:'0行',pageBreakBefore:false}
];
const styleRows=DEFAULT_STYLE_ROWS.map(row=>({...row}));
const STYLE_SECTION_INDEXES=Object.freeze({
  settingFrontMatter:[10,11,12,13],
  settingTitles:[0,1,2,3,4,5,14],
  settingSpecial:[15,16],
  settingAttachments:[17,18,19,20,21],
  settingSignatures:[22,23]
});
const STYLE_GROUPS=Object.freeze({
  font:{title:'字体与对齐',fields:['font','size','bold','align','lineSpacingPt']},
  paragraph:{title:'段落与间距',fields:['indent','leftIndent','rightIndent','spacingBefore','spacingAfter']},
  pagination:{title:'分页',fields:['pageBreakBefore']},
  numbering:{title:'编号',fields:['pattern']}
});
const selectedStyleGroupBySection={
  settingFrontMatter:'font',
  settingTitles:'font',
  settingSpecial:'font',
  settingAttachments:'font',
  settingSignatures:'font'
};
const NUMBERING_STYLE_INDEXES=new Set([1,2,3,4]);
const margins=[];for(let i=20;i<=40;i++)margins.push((i/10).toFixed(1).replace('.0','')+'cm');
const beforeAfter=['0行','0.25行','0.5行','0.75行','1行','1.5行','2行','3行'];
const paragraphIndents=['0字符','0.5字符','1字符','1.5字符','2字符','2.5字符','3字符','4字符','5字符'];
const CORE_FONT_SIZE_POINTS={'初号':42,'小初':36,'一号':26,'小一':24,'二号':22,'小二':18,'三号':16,'小三':15,'四号':14,'小四':12,'五号':10.5,'小五':9,'六号':7.5,'小六':6.5,'七号':5.5,'八号':5};
function pointSizeLabel(value){
  const points=Number(value);
  const entry=Object.entries(CORE_FONT_SIZE_POINTS).find(([,size])=>size===points);
  return entry?entry[0]:points+'pt';
}
function normalizePresetId(id){return id==='official'?DEFAULT_PRESET_ID:(id||DEFAULT_PRESET_ID)}
function templateType(tpl){return tpl?.template_type||tpl?.type||(tpl?.is_system?'system':'custom')}
function isCustomTemplate(tpl){return templateType(tpl)==='custom'&&!tpl?.is_system}
function asObject(value){if(!value)return null;if(typeof value==='object')return value;try{return JSON.parse(value)}catch(_){return null}}
function lineValue(value){return String(value||'0').replace(/行$/,'')}
function lineSpacingValid(value){
  const raw=String(value??'').trim();
  if(!/^\d+(?:\.\d{1,2})?$/.test(raw))return false;
  const points=Number(raw);
  return points>=1&&points<=200&&Math.abs(points*20-Math.round(points*20))<=1e-7;
}
function updateLineSpacingUI(){
  const input=document.getElementById('lineSpacing');
  if(!input)return;
  const raw=String(input.value??'').trim();
  const valid=lineSpacingValid(raw);
  input.setAttribute('aria-invalid',String(!valid));
}
function setLineSpacingValue(value){
  const input=document.getElementById('lineSpacing');
  if(!input)return;
  input.value=String(value??'').trim().replace(/磅$/,'');
  updateLineSpacingUI();
}
function collectLineSpacing(){
  const value=String(document.getElementById('lineSpacing')?.value??'').trim();
  if(!lineSpacingValid(value)){
    updateLineSpacingUI();
    throw new Error('固定行距应为 1—200 磅，最多两位小数，且以 0.05 磅为步进');
  }
  return Number(value);
}
function bindLineSpacingEvents(){
  const input=document.getElementById('lineSpacing');
  if(input&&!input.dataset.lineSpacingBound){
    input.addEventListener('input',updateLineSpacingUI);
    input.dataset.lineSpacingBound='true';
  }
}
function escapeHtml(value){return String(value??'').replace(/[&<>"']/g,char=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[char]))}
function fillSelect(id,items,value){const el=document.getElementById(id);if(!el)return;el.innerHTML=items.map(v=>`<option value="${escapeHtml(v)}">${escapeHtml(v)}</option>`).join('');if(value!==undefined&&value!==null)el.value=value}
function fillNullableSizeSelect(id,value=''){const el=document.getElementById(id);if(!el)return;el.innerHTML=`<option value="">不调整</option>`+sizes.map(v=>`<option value="${escapeHtml(v)}">${escapeHtml(v)}</option>`).join('');el.value=value||''}
function optionList(items,value){
  const choices=items.includes(value)?items:[...items,value];
  return choices.map(v=>`<option value="${escapeHtml(v)}" ${v===value?'selected':''}>${escapeHtml(v)}</option>`).join('');
}
function setProfileValue(id,value){
  const element=document.getElementById(id);
  if(!element||value==null)return;
  if(element.tagName==='SELECT')element.querySelector('option[data-profile-value]')?.remove();
  element.value=String(value);
  // 合法的已存值可能不在快捷选项里；原生 select 会把它静默变成空值。
  if(element.tagName==='SELECT'&&element.value!==String(value)){
    const option=document.createElement('option');
    option.dataset.profileValue='true';
    option.value=String(value);
    option.textContent=String(value);
    element.appendChild(option);
    element.value=option.value;
  }
}
function normalizeBracketPair(prefix,suffix){
  const p=(prefix||'').trim();
  const s=(suffix||'').trim();
  const pairs={'（':'）','(' : ')','〔':'〕','【':'】','[':']','《':'》','〈':'〉'};
  if(p&&s&&pairs[p]===s)return p+s;
  if(p||s)return `${p}${s}`;
  return '';
}
function isBracketPair(prefix,suffix){
  const p=(prefix||'').trim();
  const s=(suffix||'').trim();
  const pairs={'（':'）','(' : ')','〔':'〕','【':'】','[':']','《':'》','〈':'〉'};
  return !!(p&&s&&pairs[p]===s);
}
function buildNumberingLabel(numberType,prefix,suffix){
  const typeLabel=`（${numberType}）`;
  if(isBracketPair(prefix,suffix))return typeLabel;
  return `${prefix||''}${typeLabel}${suffix||''}`;
}
function parseNumberingFormat(pattern){
  const raw=(pattern||'').trim();
  const empty={
    raw:'无样式',
    normalized_pattern:'',
    number_type:'无样式',
    prefix:'',
    sample:'',
    suffix:'',
    symbol:'',
    format_label:'无样式',
    has_numbering:false
  };
  if(!raw||raw==='无样式'||raw==='无编号')return empty;

  const chinese='零〇一二三四五六七八九十百千万';
  const m=raw.match(new RegExp(`^([^${chinese}0-9A-Za-z]*)([${chinese}]+|[0-9]+|[A-Za-z]+)(.*)$`));
  if(!m){
    return {
      raw,
      normalized_pattern:raw,
      number_type:'自定义符号',
      prefix:'',
      sample:raw,
      suffix:'',
      symbol:'',
      format_label:`${raw}（自定义符号）`,
      has_numbering:true
    };
  }

  let number_type='自定义符号';
  if(new RegExp(`[${chinese}]`).test(m[2]))number_type='中文数字';
  else if(/[0-9]/.test(m[2]))number_type='阿拉伯数字';
  else if(/[A-Za-z]/.test(m[2]))number_type='英文字母';

  const prefix=m[1]||'';
  const sample=m[2]||'';
  const suffix=m[3]||'';
  const wrapper=normalizeBracketPair(prefix,suffix);
  let symbol='';
  if(wrapper==='（）')symbol='（）';
  else if(wrapper==='()')symbol='()';
  else if(wrapper)symbol=wrapper;
  else if(suffix)symbol=suffix;
  else if(prefix)symbol=prefix;

  const format_label=buildNumberingLabel(number_type,prefix,suffix);
  return {
    raw,
    normalized_pattern:raw,
    number_type,
    prefix,
    sample,
    suffix,
    symbol,
    format_label,
    has_numbering:true
  };
}
function cmNumber(value, fallback){const n=Number(String(value||'').replace(/cm$/,''));return Number.isFinite(n)?n:fallback}
function pageDistanceValid(value){
  const text=String(value??'').trim();
  return /^\d+(?:\.\d{1,2})?$/.test(text)&&Number(text)>=0&&Number(text)<=50;
}
function setPageDistance(id,value,fallback){
  const input=document.getElementById(id);
  if(!input)return;
  const numeric=Number(value??fallback);
  input.value=Number.isFinite(numeric)?numeric.toFixed(2):String(value??'');
  input.setAttribute('aria-invalid',String(!pageDistanceValid(input.value)));
}
function collectPageDistance(id,label){
  const input=document.getElementById(id);
  const raw=String(input?.value??'').trim();
  const valid=pageDistanceValid(raw);
  if(input)input.setAttribute('aria-invalid',String(!valid));
  if(!valid)throw new Error(label+'应为 0—50 厘米，最多保留两位小数');
  return Number(raw);
}
function bindPageDistanceEvents(){
  for(const id of ['headerTopCm','footerBottomCm']){
    const input=document.getElementById(id);
    if(!input||input.dataset.pageDistanceBound)continue;
    input.addEventListener('input',()=>input.setAttribute('aria-invalid',String(!pageDistanceValid(input.value))));
    input.dataset.pageDistanceBound='true';
  }
}
function indentNumber(value, fallback){const n=Number(String(value||'').replace(/字符$/,''));return Number.isFinite(n)?n:fallback}
function backendPattern(pattern,key){
  const raw=(pattern||'').trim();
  if(!raw||raw==='无样式'||raw==='无编号')return {pattern:'',lang:''};
  if(raw==='一、'||raw==='{a}、')return {pattern:'{a}、',lang:'中文'};
  if(raw==='（一）'||raw==='({一})'||raw==='（{b}）')return {pattern:'（{b}）',lang:'中文'};
  if(raw==='1.'||raw==='{c}.')return {pattern:'{c}.',lang:'阿拉伯数字'};
  if(raw==='(1)'||raw==='（1）'||raw==='（{d}）')return {pattern:'（{d}）',lang:'阿拉伯数字'};
  const info=parseNumberingFormat(raw);
  return {pattern:raw,lang:info.number_type==='无样式'?'':info.number_type};
}
function displayPattern(pattern){
  const raw=(pattern||'').trim();
  if(!raw)return '无样式';
  if(raw==='{a}、')return '一、';
  if(raw==='（{b}）')return '（一）';
  if(raw==='{c}.')return '1.';
  if(raw==='（{d}）')return '(1)';
  return raw;
}
function pageStyleLabel(value){
  return {dash:'— 1 —',plain:'1',number:'1',page:'1',cn:'第 1 页',chinese:'第 1 页',cn_total:'第 1 页 / 共 n 页',chinese_total:'第 1 页 / 共 n 页',page_numpages:'第 1 页 / 共 n 页'}[value]||'— 1 —';
}
function pageStyleValue(value){
  return {'— 1 —':'dash','1':'plain','第 1 页':'cn','第 1 页 / 共 n 页':'cn_total',number:'plain',page:'plain',chinese:'cn',chinese_total:'cn_total',page_numpages:'cn_total'}[value]||value||'dash';
}
function pagePositionLabel(value){
  return {outside:'奇右|偶左',center:'居中',centre:'居中',left:'左对齐',right:'右对齐'}[value]||'奇右|偶左';
}
function pagePositionValue(value){
  return {'奇右偶左':'outside','奇右|偶左':'outside','居中':'center','左对齐':'left','右对齐':'right',centre:'center'}[value]||value||'outside';
}
function gridAlignmentValue(value){
  if(value===false||value==='无')return '无网格';
  if(value===true||value==='文字对齐字符网格'||value==='指定行和字符网格')return '文字对齐字符网络';
  return value||'文字对齐字符网络';
}
function paperDimensions(value){
  if(value==='A3')return {paper_size:'A3',width_cm:29.7,height_cm:42.0};
  if(value==='Letter')return {paper_size:'Letter',width_cm:21.59,height_cm:27.94};
  if(value&&value!=='A4')return {};
  return {paper_size:'A4',width_cm:21.0,height_cm:29.7};
}
function paperSizeFromPage(page){
  const width=Number(page?.width_cm),height=Number(page?.height_cm);
  if(!width||!height)return page?.paper_size||page?.paper||'A4';
  if(width===21&&height===29.7)return 'A4';
  if(width===29.7&&height===42)return 'A3';
  if(width===21.59&&height===27.94)return 'Letter';
  return width+' × '+height+' cm';
}
function base64UrlJson(value){
  const bytes=new TextEncoder().encode(JSON.stringify(value));
  let binary='';
  const chunk=0x8000;
  for(let i=0;i<bytes.length;i+=chunk)binary+=String.fromCharCode(...bytes.subarray(i,i+chunk));
  return btoa(binary).replace(/\+/g,'-').replace(/\//g,'_').replace(/=+$/,'');
}
const CORE_FEATURE_DEFAULTS={
  punctuation:{enabled:true,mode:'safe',scope:{body:true,tables:false,headers:false,footers:false}},
  chinese_line_break:{enabled:false,scope:{body:true,tables:false,headers:false,footers:false}},
  classification:{enabled:true,minimum_auto_format_confidence:0.85},
  numbering:{enabled:true,mode:'safe'},
  page_number:{enabled:true,style:'dash',position:'outside',font_name:'宋体',font_size_pt:14,bold:false,first_page:true,section_numbering:'continue',offset_from_text_mm:7},
  table_format:{enabled:false,smart_alignment:false,header_repeat:false,header_bold:false,cell_margin_cm:null,width_pct:null},
  cleanup:{enabled:false,mode:'safe'}
};
const LETTERHEAD_DEFAULT={
  schema_version:1,enabled:false,document_direction:'downward',issuance_mode:'single',
  mark_display_mode:'agency_with_document',joint_mark_scope:'all_agencies',
  agencies:[{id:'agency-1',name:'',short_name:'',role:'sponsor',order:1}],
  document_number:{agency_code:'',year:null,sequence:null},signers:[],separator_style:'straight',
  auto_recognize:false,existing_policy:'preserve_external',replace_managed:false,layout_version:1,
  mark_font_name:'方正小标宋简体',mark_font_size_pt:42,mark_color:'FF0000',separator_color:'FF0000',
  document_number_font_name:'仿宋_GB2312',document_number_font_size_pt:16,signer_font_name:'楷体_GB2312',signer_font_size_pt:16
};
const SIGNATURE_BLOCK_DEFAULT={mode:'with_seal'};
let loadedConfig=null;
let signatureBlockMode=SIGNATURE_BLOCK_DEFAULT.mode;
let letterheadAgencies=clonePlain(LETTERHEAD_DEFAULT.agencies);
let letterheadSigners=[];
let letterheadAgencySerial=1;
let letterheadSignerSerial=0;
function clonePlain(value){return JSON.parse(JSON.stringify(value))}
function boolValue(value,fallback=false){
  if(value===undefined||value===null)return fallback;
  if(typeof value==='boolean')return value;
  if(typeof value==='number')return value!==0;
  const raw=String(value).trim().toLowerCase();
  if(['1','true','yes','on','启用','是'].includes(raw))return true;
  if(['0','false','no','off','禁用','否'].includes(raw))return false;
  return fallback;
}
function optionalSizeStyle(style,size){
  const next={...style};
  const value=String(size??'').trim();
  if(value)next.size=value;
  return next;
}
function migrateOptionalEmptySizeStyle(style,index){
  if(!style||typeof style!=='object'||Array.isArray(style))return style;
  const name=String(style.name||'').trim();
  const legacySlot=(index===6&&(!name||name==='数字'))||(index===7&&(!name||name==='字母'));
  if((name==='数字'||name==='字母'||legacySlot)&&style.size===''){
    const next={...style};
    delete next.size;
    return next;
  }
  return style;
}
function normalizeCoreFeatureOptions(value,defaults){
  const base=clonePlain(defaults);
  if(value&&typeof value==='object'&&!Array.isArray(value)){
    const merged={...base,...value};
    merged.enabled=boolValue(value.enabled,base.enabled);
    if(base.scope||value.scope)merged.scope={...(base.scope||{}),...(value.scope||{})};
    if(merged.offset_from_text_mm!==undefined){
      const n=Number(merged.offset_from_text_mm);
      merged.offset_from_text_mm=Number.isFinite(n)?n:base.offset_from_text_mm;
    }
    return merged;
  }
  if(value!==undefined)return {...base,enabled:boolValue(value,base.enabled)};
  return base;
}
function normalizeTransportConfig(config){
  const out={...(asObject(config)||{})};
  const canonicalPunctuation=typeof out.punctuation==='boolean'||Object.hasOwn(out.punctuation??{},'enabled');
  const rawPageNumber=asObject(out.page_number);
  const canonicalPageEnabled=!!rawPageNumber&&Object.hasOwn(rawPageNumber,'enabled');
  const rawFeatures=asObject(out.features)||{};
  const legacyPageEnabled=Object.hasOwn(rawFeatures,'page_number_enabled');
  if(Array.isArray(out.styles))out.styles=out.styles.map(migrateOptionalEmptySizeStyle);
  Object.keys(CORE_FEATURE_DEFAULTS).forEach(key=>{
    out[key]=normalizeCoreFeatureOptions(out[key],CORE_FEATURE_DEFAULTS[key]);
  });
  if(!canonicalPageEnabled&&legacyPageEnabled)out.page_number.enabled=boolValue(rawFeatures.page_number_enabled,true);
  if(!canonicalPunctuation&&Object.hasOwn(rawFeatures,'punctuation_enabled')){
    out.punctuation.enabled=boolValue(rawFeatures.punctuation_enabled,true);
  }
  out.features={...(out.features||{})};
  out.features.numbered_bold_enabled=boolValue(out.features.numbered_bold_enabled??out.features.special_bold,true);
  out.features.punctuation_enabled=boolValue(out.features.punctuation_enabled,true);
  const signature=asObject(out.signature_block);
  const signatureMode=signature&&['preserve','without_seal','with_seal'].includes(signature.mode)?signature.mode:'preserve';
  out.signature_block={...(signature||{}),mode:signatureMode};
  out.letterhead=normalizeLetterheadClient(out.letterhead);
  return out;
}
function defaultTransportConfig(){
  return normalizeTransportConfig({
    styles:[],
    page:{width_cm:21.0,height_cm:29.7,margin_top_cm:3.7,margin_bottom_cm:3.5,margin_left_cm:2.8,margin_right_cm:2.6,east_asia_language:"zh-CN",header_top_cm:1.5,footer_bottom_cm:2.5,lines_per_page:22,chars_per_line:28,line_spacing_pt:28,space_before_line:0,space_after_line:0,grid_alignment:'文字对齐字符网络'},
    features:{numbered_bold_enabled:true,punctuation_enabled:true},
    signature_block:clonePlain(SIGNATURE_BLOCK_DEFAULT)
  });
}
function normalizeLetterheadClient(value){
  const raw=value&&typeof value==='object'&&!Array.isArray(value)?value:{};
  const out={...clonePlain(LETTERHEAD_DEFAULT),...clonePlain(raw)};
  out.enabled=boolValue(raw.enabled,LETTERHEAD_DEFAULT.enabled);
  out.document_direction=['upward','downward','parallel'].includes(raw.document_direction)?raw.document_direction:LETTERHEAD_DEFAULT.document_direction;
  out.issuance_mode=['single','joint'].includes(raw.issuance_mode)?raw.issuance_mode:LETTERHEAD_DEFAULT.issuance_mode;
  out.mark_display_mode=['agency_with_document','agency_only'].includes(raw.mark_display_mode)?raw.mark_display_mode:LETTERHEAD_DEFAULT.mark_display_mode;
  out.joint_mark_scope=['all_agencies','sponsor_only'].includes(raw.joint_mark_scope)?raw.joint_mark_scope:LETTERHEAD_DEFAULT.joint_mark_scope;
  out.separator_style=raw.separator_style==='star'?'star':'straight';
  out.auto_recognize=boolValue(raw.auto_recognize,LETTERHEAD_DEFAULT.auto_recognize);
  out.existing_policy=raw.existing_policy==='preserve_external'?'preserve_external':LETTERHEAD_DEFAULT.existing_policy;
  out.replace_managed=boolValue(raw.replace_managed,LETTERHEAD_DEFAULT.replace_managed);
  out.layout_version=Number(raw.layout_version)||LETTERHEAD_DEFAULT.layout_version;
  const rawNumber=raw.document_number||{};
  out.document_number={
    ...clonePlain(rawNumber),
    agency_code:String(rawNumber.agency_code||''),
    year:Number(rawNumber.year)||null,
    sequence:Number(rawNumber.sequence)||null
  };
  const incoming=Array.isArray(raw.agencies)&&raw.agencies.length?raw.agencies:LETTERHEAD_DEFAULT.agencies;
  out.agencies=incoming.map((agency,index)=>({
    ...clonePlain(agency||{}),
    id:String(agency?.id||`agency-${index+1}`),
    name:String(agency?.name||''),
    short_name:String(agency?.short_name||''),
    role:agency?.role==='joint'?'joint':'sponsor',
    order:Number(agency?.order)||index+1
  }));
  if(!out.agencies.some(agency=>agency.role==='sponsor'))out.agencies[0].role='sponsor';
  out.agencies.sort((a,b)=>a.order-b.order);
  out.signers=(Array.isArray(raw.signers)?raw.signers:[]).map((signer,index)=>({
    ...clonePlain(signer||{}),
    id:String(signer?.id||`signer-${index+1}`),agency_id:String(signer?.agency_id||out.agencies[0]?.id||''),
    name:String(signer?.name||''),label:String(signer?.label||'签发人'),order:Number(signer?.order)||index+1
  }));
  return out;
}
function letterheadElement(id){return document.getElementById(id)}
function nextAgencyId(){letterheadAgencySerial+=1;return `agency-${letterheadAgencySerial}`}
function nextSignerId(){letterheadSignerSerial+=1;return `signer-${letterheadSignerSerial}`}
function setIssuanceMode(mode){
  const select=letterheadElement('letterheadIssuanceMode');if(select)select.value='single';
  const sponsor=letterheadAgencies.find(agency=>agency.role==='sponsor')||letterheadAgencies[0]||{id:nextAgencyId(),name:'',short_name:''};
  letterheadAgencies=[{...sponsor,role:'sponsor',order:1}];
  letterheadSigners=letterheadSigners.filter(signer=>signer.agency_id===sponsor.id);
  renderLetterhead();
}
function updateLetterheadAgency(id,field,value){
  const agency=letterheadAgencies.find(item=>item.id===id);if(!agency)return;
  agency[field]=value;renderLetterheadPreview();
  if(field==='name'&&letterheadElement('letterheadDirection')?.value==='upward')renderLetterheadSigners();
}
function setLetterheadSponsor(id){
  setIssuanceMode('single');
}
function addLetterheadAgency(){
  setIssuanceMode('single');
}
function removeLetterheadAgency(id){
  setIssuanceMode('single');
}
function moveLetterheadAgency(id,delta){
  setIssuanceMode('single');
}
function renderAgencyMoveActions(agency,index,joint){
  if(!joint||letterheadAgencies.length<2)return '';
  return `<button type="button" class="icon-btn" title="上移" onclick="moveLetterheadAgency('${escapeHtml(agency.id)}',-1)" ${index===0?'disabled':''}>上移</button><button type="button" class="icon-btn" title="下移" onclick="moveLetterheadAgency('${escapeHtml(agency.id)}',1)" ${index===letterheadAgencies.length-1?'disabled':''}>下移</button>`;
}
function addLetterheadSigner(agencyId){
  const count=letterheadSigners.filter(item=>item.agency_id===agencyId).length;
  if(count>=10)return;
  letterheadSigners.push({id:nextSignerId(),agency_id:agencyId,name:'',label:'签发人',order:count+1});renderLetterheadSigners();renderLetterheadPreview();
}
function updateLetterheadSigner(id,field,value){const signer=letterheadSigners.find(item=>item.id===id);if(signer){signer[field]=value;renderLetterheadPreview()}}
function removeLetterheadSigner(id){
  const signer=letterheadSigners.find(item=>item.id===id);if(!signer)return;
  const group=letterheadSigners.filter(item=>item.agency_id===signer.agency_id);if(group.length<=1)return;
  letterheadSigners=letterheadSigners.filter(item=>item.id!==id);
  letterheadSigners.filter(item=>item.agency_id===signer.agency_id).forEach((item,index)=>item.order=index+1);
  renderLetterheadSigners();renderLetterheadPreview();
}
function renderLetterheadAgencies(){
  const body=letterheadElement('letterheadAgencies');if(!body)return;
  const joint=false;
  body.innerHTML=letterheadAgencies.map((agency,index)=>`<div class="agency-row" data-agency-id="${escapeHtml(agency.id)}"><div class="field"><label>机关名称</label><input maxlength="80" value="${escapeHtml(agency.name)}" oninput="updateLetterheadAgency('${escapeHtml(agency.id)}','name',this.value)"></div><div class="field"><label>规范化简称（可选）</label><input maxlength="80" value="${escapeHtml(agency.short_name)}" oninput="updateLetterheadAgency('${escapeHtml(agency.id)}','short_name',this.value)"></div><div class="field"><label>机关角色</label><select onchange="if(this.value==='sponsor')setLetterheadSponsor('${escapeHtml(agency.id)}');else this.value='${agency.role}'" ${!joint?'disabled':''}><option value="sponsor" ${agency.role==='sponsor'?'selected':''}>主办机关</option><option value="joint" ${agency.role==='joint'?'selected':''}>联合机关</option></select></div><div class="row-actions">${renderAgencyMoveActions(agency,index,joint)}<button type="button" class="icon-btn" title="删除" onclick="removeLetterheadAgency('${escapeHtml(agency.id)}')" ${letterheadAgencies.length<=1?'disabled':''}>×</button></div></div>`).join('');
}
function renderLetterheadSigners(){
  const body=letterheadElement('letterheadSigners');if(!body)return;
  body.innerHTML=letterheadAgencies.map(agency=>{
    const group=letterheadSigners.filter(item=>item.agency_id===agency.id).sort((a,b)=>a.order-b.order);
    return `<div class="signer-group"><div class="signer-group-head"><strong>${escapeHtml(agency.name||'未填写机关名称')}</strong><button type="button" class="btn btn-secondary btn-small" onclick="addLetterheadSigner('${escapeHtml(agency.id)}')">＋ 添加签发人</button></div>${group.map(signer=>`<div class="signer-row"><input maxlength="30" value="${escapeHtml(signer.name)}" placeholder="签发人姓名" oninput="updateLetterheadSigner('${escapeHtml(signer.id)}','name',this.value)"><input maxlength="20" value="${escapeHtml(signer.label)}" oninput="updateLetterheadSigner('${escapeHtml(signer.id)}','label',this.value)"><button type="button" class="icon-btn" title="删除" onclick="removeLetterheadSigner('${escapeHtml(signer.id)}')" ${group.length<=1?'disabled':''}>×</button></div>`).join('')}</div>`;
  }).join('');
}
function ensureUpwardSigners(){
  letterheadAgencies.forEach(agency=>{if(!letterheadSigners.some(item=>item.agency_id===agency.id))addLetterheadSigner(agency.id)});
}
function renderLetterhead(){
  const enabled=!!letterheadElement('letterheadEnabled')?.checked;
  if(letterheadElement('letterheadFields'))letterheadElement('letterheadFields').hidden=!enabled;
  const joint=false;
  if(letterheadElement('letterheadJointScopeWrap'))letterheadElement('letterheadJointScopeWrap').hidden=!joint;
  if(letterheadElement('addAgencyBtn'))letterheadElement('addAgencyBtn').hidden=!joint;
  const upward=letterheadElement('letterheadDirection')?.value==='upward';
  if(letterheadElement('letterheadSignerSection'))letterheadElement('letterheadSignerSection').hidden=!upward;
  if(enabled&&upward)ensureUpwardSigners();
  renderLetterheadAgencies();renderLetterheadSigners();renderLetterheadPreview();
}
function letterheadPreflight(){
  const enabled=!!letterheadElement('letterheadEnabled')?.checked;
  if(!enabled)return {state:'off',message:'未启用模板预填。'};
  const names=letterheadAgencies.map(item=>String(item.name||'').trim());
  const code=String(letterheadElement('letterheadAgencyCode')?.value||'').trim();
  const yearText=String(letterheadElement('letterheadYear')?.value||'').trim();
  const sequenceText=String(letterheadElement('letterheadSequence')?.value||'').trim();
  const signers=letterheadSigners.filter(item=>String(item.name||'').trim());
  const anyValue=names.some(Boolean)||!!code||!!yearText||!!sequenceText||signers.length>0;
  if(!anyValue)return {state:'auto',message:'自动识别模式：在“添加版头”窗口确认当前文档的版头信息，未识别到的内容可手动填写。'};
  const problems=[];
  if(letterheadAgencies.length!==1)problems.push('当前界面只支持一个发文机关');
  if(names.some(name=>!name))problems.push('填写机关名称');
  if(!code)problems.push('填写机关代字');
  else if(/[〔〕第]/.test(code)||code.includes(String.fromCharCode(10))||code.includes(String.fromCharCode(13)))problems.push('机关代字不能含六角括号或“第”');
  if(!/^[0-9]{4}$/.test(yearText)||Number(yearText)<1900||Number(yearText)>2100)problems.push('年份需为 1900—2100 的四位数字');
  if(!/^[1-9][0-9]*$/.test(sequenceText)||Number(sequenceText)>999999)problems.push('顺序号需为 1—999999 的整数');
  if(letterheadElement('letterheadDirection')?.value==='upward'&&!signers.length)problems.push('上行文需填写签发人');
  if(problems.length)return {state:'review',message:'请补全版头信息：'+problems.join('；')+'。'};
  return {state:'ready',message:'模板信息已完整，可在“添加版头”窗口确认。'};
}
function renderLetterheadPreview(){
  const mark=letterheadElement('previewLetterheadMark');if(!mark)return;
  const joint=false;
  const sponsorOnly=joint&&letterheadElement('letterheadJointScope')?.value==='sponsor_only';
  let agencies=sponsorOnly?letterheadAgencies.slice(0,1):letterheadAgencies;
  const withDocument=letterheadElement('letterheadMarkDisplayMode')?.value!=='agency_only';
  let lines=agencies.map(item=>item.name||'发文机关名称');
  if(withDocument){if(lines.length===1&&!lines[0].endsWith('文件'))lines[0]+='文件';else if(lines.length>1)lines[Math.floor((lines.length-1)/2)]+='　文件'}
  const preflight=letterheadPreflight();
  const auto=preflight.state==='auto';
  mark.textContent=auto?'从源文档读取机关标志':lines.join('\n');
  if(mark.style){
    mark.style.fontFamily=letterheadElement('letterheadMarkFont')?.value||LETTERHEAD_DEFAULT.mark_font_name;
    mark.style.fontSize=(Number(letterheadElement('letterheadMarkSize')?.value||42)*0.65)+'px';
    mark.style.color='#'+(letterheadElement('letterheadMarkColor')?.value||LETTERHEAD_DEFAULT.mark_color);
  }
  const code=letterheadElement('letterheadAgencyCode')?.value||'机关代字';const year=letterheadElement('letterheadYear')?.value||'年份';const sequence=letterheadElement('letterheadSequence')?.value||'顺序号';
  const number=`${code}〔${year}〕${sequence}号`;letterheadElement('letterheadNumberPreview').value=auto?'':number;
  const numberNode=letterheadElement('previewDocumentNumber');numberNode.textContent=auto?'从源文档读取发文字号':number;
  if(numberNode.style){numberNode.style.fontFamily=letterheadElement('letterheadNumberFont')?.value||LETTERHEAD_DEFAULT.document_number_font_name;numberNode.style.fontSize=(Number(letterheadElement('letterheadNumberSize')?.value||16)*0.65)+'px';}
  const separatorNode=letterheadElement('previewLetterheadSeparator');if(separatorNode){const star=letterheadElement('letterheadSeparatorStyle')?.value==='star';separatorNode.textContent=star?'★':'';separatorNode.classList.toggle('star',star);
    if(separatorNode.style){const rgb='#'+(letterheadElement('letterheadSeparatorColor')?.value||LETTERHEAD_DEFAULT.separator_color);separatorNode.style.color=rgb;separatorNode.style.borderBottom='1px solid '+rgb;}
  }
  const signerNode=letterheadElement('previewSigners');const upward=letterheadElement('letterheadDirection')?.value==='upward';
  if(signerNode.style){signerNode.style.fontFamily=letterheadElement('letterheadSignerFont')?.value||LETTERHEAD_DEFAULT.signer_font_name;signerNode.style.fontSize=(Number(letterheadElement('letterheadSignerSize')?.value||16)*0.65)+'px';}
  const signerLabels=letterheadSigners.filter(item=>item.name).map(item=>`${item.label||'签发人'}：${item.name}`);const signerRows=[];
  for(let index=0;index<signerLabels.length;index+=2)signerRows.push(signerLabels.slice(index,index+2).join('　　'));
  signerNode.textContent=auto?'':upward?signerRows.join('\n'):'';letterheadElement('previewLetterheadMeta')?.classList.toggle('upward',upward);
  const status=letterheadElement('letterheadStatus');
  if(status){status.textContent=preflight.message;status.dataset.state=preflight.state;}
}
function collectLetterheadConfig(){
  const numberValue=id=>{const value=Number(letterheadElement(id)?.value);return Number.isInteger(value)&&value>0?value:null};
  const base=normalizeLetterheadClient(loadedConfig?.letterhead);
  return {
    ...base,
    schema_version:1,
    enabled:!!letterheadElement('letterheadEnabled')?.checked,
    document_direction:letterheadElement('letterheadDirection')?.value||base.document_direction,
    issuance_mode:base.issuance_mode,
    mark_display_mode:letterheadElement('letterheadMarkDisplayMode')?.value||base.mark_display_mode,
    joint_mark_scope:letterheadElement('letterheadJointScope')?.value||base.joint_mark_scope,
    agencies:letterheadAgencies.map((agency,index)=>({...agency,name:agency.name.trim(),short_name:agency.short_name.trim(),order:Number(agency.order)||index+1})),
    document_number:{...(base.document_number||{}),agency_code:(letterheadElement('letterheadAgencyCode')?.value||'').trim(),year:numberValue('letterheadYear'),sequence:numberValue('letterheadSequence')},
    signers:letterheadSigners.filter(signer=>signer.name.trim()).map(signer=>({...signer,name:signer.name.trim(),label:(signer.label||'签发人').trim()})),
    separator_style:letterheadElement('letterheadSeparatorStyle')?.value||base.separator_style,
    mark_font_name:letterheadElement('letterheadMarkFont')?.value.trim()||base.mark_font_name,
    mark_font_size_pt:Number(letterheadElement('letterheadMarkSize')?.value)||base.mark_font_size_pt,
    mark_color:letterheadElement('letterheadMarkColor')?.value||base.mark_color,
    separator_color:letterheadElement('letterheadSeparatorColor')?.value||base.separator_color,
    document_number_font_name:letterheadElement('letterheadNumberFont')?.value.trim()||base.document_number_font_name,
    document_number_font_size_pt:Number(letterheadElement('letterheadNumberSize')?.value)||base.document_number_font_size_pt,
    signer_font_name:letterheadElement('letterheadSignerFont')?.value.trim()||base.signer_font_name,
    signer_font_size_pt:Number(letterheadElement('letterheadSignerSize')?.value)||base.signer_font_size_pt
  };
}
function applyLetterheadConfig(value){
  const config=normalizeLetterheadClient(value);letterheadAgencies=clonePlain(config.agencies);letterheadSigners=clonePlain(config.signers);
  letterheadAgencySerial=Math.max(1,...letterheadAgencies.map(item=>Number(String(item.id).match(/(\d+)$/)?.[1])||0));letterheadSignerSerial=Math.max(0,...letterheadSigners.map(item=>Number(String(item.id).match(/(\d+)$/)?.[1])||0));
  const set=(id,value)=>{const element=letterheadElement(id);if(element)element.value=value??''};
  if(letterheadElement('letterheadEnabled'))letterheadElement('letterheadEnabled').checked=config.enabled;
  set('letterheadIssuanceMode',config.issuance_mode);set('letterheadDirection',config.document_direction);set('letterheadMarkDisplayMode',config.mark_display_mode);set('letterheadJointScope',config.joint_mark_scope);set('letterheadSeparatorStyle',config.separator_style||'straight');
  set('letterheadMarkFont',config.mark_font_name);set('letterheadMarkSize',config.mark_font_size_pt);set('letterheadMarkColor',config.mark_color);set('letterheadSeparatorColor',config.separator_color);
  set('letterheadNumberFont',config.document_number_font_name);set('letterheadNumberSize',config.document_number_font_size_pt);
  set('letterheadSignerFont',config.signer_font_name);set('letterheadSignerSize',config.signer_font_size_pt);
  set('letterheadAgencyCode',config.document_number.agency_code);set('letterheadYear',config.document_number.year);set('letterheadSequence',config.document_number.sequence);renderLetterhead();
}

const OFFICIAL_SETTING_SECTIONS=Object.freeze({
  settingGlobal:{number:'01',title:'页面与全局',description:''},
  settingFrontMatter:{number:'02',title:'文首信息',description:''},
  settingTitles:{number:'03',title:'标题与正文',description:''},
  settingSpecial:{number:'04',title:'特殊段落',description:''},
  settingAttachments:{number:'05',title:'附件',description:''},
  settingSignatures:{number:'06',title:'落款',description:''},
  settingFeatures:{number:'07',title:'功能开关',description:'标点、页码、序号等规范化处理开关。'}
});
const STYLE_UI_KIND='wps';
const STYLE_FIELD_LABELS=Object.freeze({
  font:'字体',glossaryLabelFont:'词条字体',size:'字号',bold:'加粗',indent:'首行缩进',align:'对齐方式',
  leftIndent:'文本之前',rightIndent:'文本之后',spacingBefore:'段前',spacingAfter:'段后',lineSpacingPt:'固定行距（磅）',
  pageBreakBefore:'段前分页',pattern:'编号 / 样式'
});
let currentOfficialSettingsSection='settingGlobal';

function styleDisplayName(index){
  if(index===12)return '作者 / 会议信息';
  return styleRows[index]?.name||DEFAULT_STYLE_ROWS[index]?.name||('样式 '+(index+1));
}
function unitLabel(value,unit,fallback){
  if(value===undefined||value===null||value==='')return fallback;
  const raw=String(value);
  return raw.endsWith(unit)?raw:(raw+unit);
}
function styleRowFromConfig(item,index){
  const fallback=DEFAULT_STYLE_ROWS[index]||DEFAULT_STYLE_ROWS[5];
  const row=item&&typeof item==='object'&&!Array.isArray(item)?item:{};
  const rawPattern=row.pattern??row.numbering_pattern??fallback.pattern;
  const pattern=displayPattern(rawPattern);
  const indentValue=row.indent??row.first_line_indent;
  const leftValue=row.left_indent??row.leftIndent;
  const rightValue=row.right_indent??row.rightIndent;
  const beforeValue=row.spacing_before??row.spacingBefore;
  const afterValue=row.spacing_after??row.spacingAfter;
  const align=row.align||row.alignment||fallback.align;
  // 旧编辑器误把页码位置列入段落对齐。保留旧引擎的实际排版效果，不改写原模板。
  const legacyPageAlign=index!==8&&['奇右偶左','奇右|偶左'].includes(align);
  return {
    ...fallback,
    name:index===10?'主送对象':(row.name||fallback.name),
    font:row.font||fallback.font,
    ...(index===16?{glossaryLabelFont:row.glossary_label_font||fallback.glossaryLabelFont}:{}),
    size:row.size!==undefined&&row.size!==null?row.size:fallback.size,
    bold:boolValue(row.bold,fallback.bold),
    pattern:pattern||'无样式',
    language:row.lang??row.language??fallback.language,
    indent:indentValue===0||indentValue==='0'?'0':unitLabel(indentValue,'字符',fallback.indent),
    align:legacyPageAlign?'左对齐':align,
    legacyPageAlign,
    leftIndent:unitLabel(leftValue,'字符',fallback.leftIndent),
    rightIndent:unitLabel(rightValue,'字符',fallback.rightIndent),
    spacingBefore:row.spacing_before_follow_global===true?'跟随全局':item&&beforeValue==null?'自动':unitLabel(beforeValue,'行',fallback.spacingBefore),
    spacingAfter:row.spacing_after_follow_global===true?'跟随全局':item&&afterValue==null?'自动':unitLabel(afterValue,'行',fallback.spacingAfter),
    lineSpacingPt:row.line_spacing_pt==null?'':String(row.line_spacing_pt),
    pageBreakBefore:boolValue(row.page_break_before,fallback.pageBreakBefore)
  };
}
function styleGroupIds(sectionId){
  const groups=['font','paragraph','pagination'];
  if(sectionId==='settingTitles')groups.push('numbering');
  return groups;
}
function styleFieldControl(index,field){
  const row=styleRows[index];
  const id='style_'+row.key+'_'+field;
  const label=STYLE_FIELD_LABELS[field]||field;
  const attrs='id="'+escapeHtml(id)+'" data-style-index="'+index+'" data-style-field="'+field+'" aria-label="'+escapeHtml(styleDisplayName(index))+escapeHtml(label)+'"';
  if(field==='font'||field==='glossaryLabelFont')return '<select class="matrix-control" '+attrs+'>'+optionList(fonts,row[field])+'</select>';
  if(field==='size')return '<select class="matrix-control" '+attrs+'>'+optionList(sizes,row.size||'三号')+'</select>';
  if(field==='bold')return '<label class="matrix-toggle"><input class="matrix-check" type="checkbox" '+attrs+' '+(row.bold?'checked':'')+'></label>';
  if(field==='indent'||field==='leftIndent'||field==='rightIndent'){
    const values=field==='indent'?indents:paragraphIndents;
    const choices=DEFAULT_STYLE_ROWS[index][field]==='自动'?['自动',...values]:values;
    return '<select class="matrix-control" '+attrs+'>'+optionList(choices,row[field])+'</select>';
  }
  if(field==='align')return '<select class="matrix-control" '+attrs+'>'+optionList(alignments,row.align)+'</select>';
  if(field==='spacingBefore'||field==='spacingAfter')return '<select class="matrix-control" '+attrs+'>'+optionList(['自动','跟随全局',...beforeAfter],row[field])+'</select>';
  if(field==='pageBreakBefore')return index===19?'':('<label class="matrix-toggle"><input class="matrix-check" type="checkbox" '+attrs+' '+(row.pageBreakBefore?'checked':'')+'></label>');
  if(field==='lineSpacingPt')return '<input class="matrix-control" type="number" min="1" max="200" step="0.05" inputmode="decimal" placeholder="跟随网格" title="最多两位小数，按0.05磅递增；留空跟随网格行距" '+attrs+' value="'+escapeHtml(row.lineSpacingPt??'')+'">';
  if(field==='pattern'){
    const info=parseNumberingFormat(row.pattern);
    return '<div class="numbering-field"><input class="matrix-control" '+attrs+' value="'+escapeHtml(row.pattern)+'" placeholder="如：一、"><output class="number-type-tag" data-number-type-for="'+index+'">'+escapeHtml(info.number_type)+'</output></div>';
  }
  return '';
}
function updateStyleState(event){
  const control=event.currentTarget;
  const index=Number(control.dataset.styleIndex);
  const field=control.dataset.styleField;
  const row=styleRows[index];
  if(!row||!field)return;
  row[field]=field==='bold'||field==='pageBreakBefore'?!!control.checked:control.value;
  if(field==='lineSpacingPt'){
    const raw=String(control.value??'').trim();
    control.setAttribute?.('aria-invalid',String(raw!==''&&!lineSpacingValid(raw)));
  }
  if(field==='pattern'){
    const output=control.parentElement?.querySelector?.('[data-number-type-for]');
    if(output)output.textContent=parseNumberingFormat(control.value).number_type;
  }
}
function styleRowMarkup(index,fields){
  const name=styleDisplayName(index);
  if(STYLE_UI_KIND==='wps'){
    const scope=index===5&&fields.includes('pageBreakBefore')?'<small>正文分页仅在一键排版时应用</small>':'';
    return '<div class="style-card-row" data-style-index="'+index+'"><div class="style-card-title"><strong>'+escapeHtml(name)+'</strong>'+scope+'</div><div class="style-card-fields">'+fields.map(field=>'<div class="field field--'+escapeHtml(field)+'"><label for="style_'+escapeHtml(styleRows[index].key)+'_'+escapeHtml(field)+'">'+escapeHtml(STYLE_FIELD_LABELS[field])+'</label>'+styleFieldControl(index,field)+'</div>').join('')+'</div></div>';
  }
  return '<tr class="style-card-row" data-style-index="'+index+'"><th scope="row" class="style-card-title"><strong>'+escapeHtml(name)+'</strong>'+'</th>'+fields.map(field=>'<td data-label="'+escapeHtml(STYLE_FIELD_LABELS[field])+'">'+styleFieldControl(index,field)+'</td>').join('')+'</tr>';
}
function renderStyleSection(sectionId){
  const host=document.querySelector?.('[data-style-section="'+sectionId+'"]');
  if(!host)return;
  const indexes=STYLE_SECTION_INDEXES[sectionId]||[];
  const groups=styleGroupIds(sectionId);
  let active=selectedStyleGroupBySection[sectionId]||groups[0];
  if(!groups.includes(active))active=groups[0];
  selectedStyleGroupBySection[sectionId]=active;
  const tabs=groups.map(groupId=>'<button type="button" data-official-style-group="'+groupId+'" data-official-style-section="'+sectionId+'" aria-pressed="'+(groupId===active)+'">'+escapeHtml(STYLE_GROUPS[groupId].title)+'</button>').join('');
  const fields=STYLE_GROUPS[active].fields;
  const visibleIndexes=active==='numbering'?indexes.filter(index=>NUMBERING_STYLE_INDEXES.has(index)):
    active==='pagination'?indexes.filter(index=>index!==19):indexes;
  let body='';
  if(STYLE_UI_KIND==='wps'){
    body='<div class="style-matrix-wrap style-group-'+active+'"><div class="style-matrix-header" aria-hidden="true"><span>样式</span>'+fields.map(field=>'<span>'+escapeHtml(STYLE_FIELD_LABELS[field])+'</span>').join('')+'</div><div class="style-card-list">'+visibleIndexes.map(index=>styleRowMarkup(index,fields)).join('')+'</div></div>';
  }else{
    body='<div class="official-matrix-panel style-group-'+active+'"><table class="official-style-matrix"><thead class="style-matrix-header"><tr><th scope="col">样式</th>'+fields.map(field=>'<th scope="col">'+escapeHtml(STYLE_FIELD_LABELS[field])+'</th>').join('')+'</tr></thead><tbody class="style-card-list">'+visibleIndexes.map(index=>styleRowMarkup(index,fields)).join('')+'</tbody></table></div>';
  }
  if(sectionId==='settingSpecial'&&active==='font'){
    body+='<div class="official-form-grid"><div class="field"><label for="style_glossary_item_glossaryLabelFont">名词解释条目 · 词条字体</label>'+styleFieldControl(16,'glossaryLabelFont')+'</div></div>';
  }
  host.innerHTML='<div class="official-style-groups" role="group" aria-label="'+escapeHtml(OFFICIAL_SETTING_SECTIONS[sectionId]?.title||'格式')+'属性分组">'+tabs+'</div>'+body;
  host.querySelectorAll?.('[data-official-style-group]').forEach(button=>button.addEventListener('click',()=>{
    selectedStyleGroupBySection[sectionId]=button.dataset.officialStyleGroup;
    renderStyleSection(sectionId);
    host.querySelector?.('[data-official-style-group="'+selectedStyleGroupBySection[sectionId]+'"]')?.focus?.();
  }));
  host.querySelectorAll?.('[data-style-field]').forEach(control=>{
    control.addEventListener(['pattern','lineSpacingPt'].includes(control.dataset.styleField)?'input':'change',updateStyleState);
  });
}
function renderStyleSections(){
  Object.keys(STYLE_SECTION_INDEXES).forEach(renderStyleSection);
}
function renderStyleMatrix(){
  renderStyleSections();
}
function selectOfficialSettingsSection(targetId){
  const meta=OFFICIAL_SETTING_SECTIONS[targetId];
  if(!meta)return false;
  currentOfficialSettingsSection=targetId;
  Array.from(document.querySelectorAll?.('[data-official-section]')||[]).forEach(section=>{section.hidden=section.id!==targetId});
  Array.from(document.querySelectorAll?.('.settings-toc a')||[]).forEach(link=>{
    const id=(link.getAttribute?.('href')||'').replace('#','');
    link.classList?.toggle('is-active',id===targetId);
    if(id===targetId)link.setAttribute?.('aria-current','page');else link.removeAttribute?.('aria-current');
  });
  const number=document.getElementById('officialSectionNumber');
  const title=document.getElementById('officialSectionTitle');
  const description=document.getElementById('officialSectionDescription');
  if(number)number.textContent=meta.number;
  if(title)title.textContent=meta.title;
  if(description){description.textContent=meta.description;description.hidden=!meta.description;}
  if(STYLE_SECTION_INDEXES[targetId])renderStyleSection(targetId);
  const scroll=document.querySelector?.('.official-editor-scroll');
  if(scroll)scroll.scrollTop=0;
  return true;
}
function bindEditorEvents(){
  bindLineSpacingEvents();
  bindPageDistanceEvents();
  const on=(id,event,handler)=>{const el=document.getElementById(id);if(el&&!el.dataset.coreBound){el.addEventListener(event,handler);el.dataset.coreBound='true'}};
  on('letterheadEnabled','change',renderLetterhead);
  ['letterheadDirection','letterheadMarkDisplayMode','letterheadSeparatorStyle'].forEach(id=>on(id,'change',renderLetterhead));
  ['letterheadAgencyCode','letterheadYear','letterheadSequence','letterheadMarkFont','letterheadMarkSize','letterheadMarkColor','letterheadSeparatorColor','letterheadNumberFont','letterheadNumberSize','letterheadSignerFont','letterheadSignerSize'].forEach(id=>on(id,'input',renderLetterheadPreview));
  const tocLinks=Array.from(document.querySelectorAll?.('.settings-toc a')||[]);
  tocLinks.forEach(link=>{
    if(link.dataset.coreBound)return;
    link.dataset.coreBound='true';
    link.addEventListener('click',event=>{
      event.preventDefault();
      const targetId=(link.getAttribute('href')||'').replace('#','');
      selectOfficialSettingsSection(targetId);
    });
  });
  selectOfficialSettingsSection(currentOfficialSettingsSection);
}
function syncGlobalStyleRowsFromControls(){
  const get=id=>document.getElementById(id)?.value;
  styleRows[6]={...styleRows[6],font:get('numberFont')||'Times New Roman',size:get('numberSize')||''};
  styleRows[7]={...styleRows[7],font:get('letterFont')||'Times New Roman',size:get('letterSize')||''};
  const pageStyle=pageStyleValue(get('pageStyle'));
  const pagePosition=pagePositionValue(get('pagePosition'));
  const pageNumber=loadedConfig?.page_number;
  const original=loadedConfig?.styles?.[8];
  // 导入模板可能另存了页码样式。只在用户编辑对应控件后同步该属性。
  const pageStyleRow=original?styleRowFromConfig(original,8):styleRows[8];
  styleRows[8]={
    ...pageStyleRow,
    font:original&&get('pageFont')===pageNumber.font_name?pageStyleRow.font:get('pageFont')||'宋体',
    size:original&&get('pageSize')===pointSizeLabel(pageNumber.font_size_pt)?pageStyleRow.size:get('pageSize')||'四号',
    pattern:original&&pageStyle===pageStyleValue(pageNumber.style)?pageStyleRow.pattern:pageStyleLabel(pageStyle),
    align:original&&pagePosition===pagePositionValue(pageNumber.position)?pageStyleRow.align:pagePositionLabel(pagePosition)
  };
  styleRows[9]={...styleRows[9],font:get('superscriptFont')||'Times New Roman',size:get('superscriptSize')||'三号'};
}
function initSettings(){
  document.getElementById('settingMode').value='smart';
  document.getElementById('outputSuffix').value='_排版文件';
  document.getElementById('numberingEnabled').checked=true;
  document.getElementById('pageNumberEnabled').checked=true;
  signatureBlockMode=SIGNATURE_BLOCK_DEFAULT.mode;
  const signatureMode=document.getElementById('signatureCenterUnderDate');
  if(signatureMode)signatureMode.checked=true;
  ['marginTop','marginBottom','marginLeft','marginRight'].forEach((id,i)=>fillSelect(id,margins,['3.7cm','3.5cm','2.8cm','2.6cm'][i]));
  setLineSpacingValue(28);setPageDistance('headerTopCm',1.5,1.5);setPageDistance('footerBottomCm',2.5,2.5);fillSelect('linesPerPage',Array.from({length:13},(_,i)=>String(18+i)),'22');fillSelect('charsPerLine',Array.from({length:12},(_,i)=>String(24+i)),'28');fillSelect('spaceBefore',beforeAfter,'0行');fillSelect('spaceAfter',beforeAfter,'0行');
  ['numberFont','letterFont','pageFont','superscriptFont'].forEach(id=>fillSelect(id,fonts,id==='pageFont'?'宋体':'Times New Roman'));
  fillNullableSizeSelect('numberSize','');
  fillNullableSizeSelect('letterSize','');
  fillSelect('pageSize',sizes,'四号');
  fillSelect('superscriptSize',sizes,'三号');
  document.getElementById('pageStyle').value='dash';
  document.getElementById('pagePosition').value='outside';
  renderStyleSections();
  applyLetterheadConfig(LETTERHEAD_DEFAULT);
  bindEditorEvents();
  selectOfficialSettingsSection(currentOfficialSettingsSection);
}
function styleConfigItem(row,index){
  const mapped=NUMBERING_STYLE_INDEXES.has(index)?backendPattern(row.pattern,row.key):null;
  const item={
    name:row.name,
    font:row.font,
    bold:!!row.bold,
    pattern:mapped?mapped.pattern:(row.pattern==='无样式'?'':row.pattern||''),
    lang:mapped?mapped.lang:(row.language==='无样式'?'':row.language||''),
    indent:indentNumber(row.indent,0),
    align:row.align||'左对齐',
    spacing_before:Number(lineValue(row.spacingBefore))||0,
    spacing_after:Number(lineValue(row.spacingAfter))||0,
    left_indent:indentNumber(row.leftIndent,0),
    right_indent:indentNumber(row.rightIndent,0),
    page_break_before:!!row.pageBreakBefore
  };
  const line=String(row.lineSpacingPt??'').trim();
  if(line&&!lineSpacingValid(line))throw new Error(row.name+'固定行距应为 1—200 磅，最多两位小数，且以 0.05 磅为步进');
  item.line_spacing_pt=line?Number(line):null;
  if(index===16)item.glossary_label_font=row.glossaryLabelFont;
  if(index===6||index===7)return optionalSizeStyle(item,row.size);
  item.size=row.size||'三号';
  return item;
}
function mergeStyleConfig(baseStyle,item,index){
  const merged={...(asObject(baseStyle)||{}),...item};
  if(typeof baseStyle?.size==='number'&&String(baseStyle.size)===item.size)merged.size=baseStyle.size;
  if((index===6||index===7)&&!Object.hasOwn(item,'size'))delete merged.size;
  // 自动布局通过缺省表达；用户明确选择的 0 仍是独立数值。
  for(const [field,key] of [['spacingBefore','spacing_before'],['spacingAfter','spacing_after']]){
    const mode=styleRows[index][field];
    if(mode==='跟随全局'||mode==='自动'){delete merged[key];delete merged[field];}
    if(mode==='跟随全局')merged[key+'_follow_global']=true;
    else delete merged[key+'_follow_global'];
  }
  if(styleRows[index].indent==='自动'){
    delete merged.indent;
    delete merged.first_line_indent;
  }
  if(styleRows[index].rightIndent==='自动'){
    delete merged.right_indent;
    delete merged.rightIndent;
  }
  return merged;
}
function collectConfig(){
  const get=id=>document.getElementById(id)?.value;
  const checked=id=>!!document.getElementById(id)?.checked;
  const base=clonePlain(loadedConfig||defaultTransportConfig());
  syncGlobalStyleRowsFromControls();
  const baseStyles=Array.isArray(base.styles)?base.styles:(Array.isArray(base.style_rules)?base.style_rules:[]);
  const styles=styleRows.map((row,index)=>mergeStyleConfig(baseStyles[index],styleConfigItem(row,index),index));
  styles.push(...baseStyles.slice(styleRows.length));
  const paper=paperDimensions(get('paperSize'));
  const grid=get('gridAlign')||'文字对齐字符网络';
  const storedGrid=base.page?.grid_alignment;
  const pageStyle=pageStyleValue(get('pageStyle'));
  const pagePosition=pagePositionValue(get('pagePosition'));
  const storedMode=base.processing_mode||base.mode||base.processing?.strategy||get('settingMode')||'smart';
  return normalizeTransportConfig({
    ...base,
    styles,
    page:{
      ...(asObject(base.page)||{}),
      ...paper,
      margin_top_cm:cmNumber(get('marginTop'),3.7),
      margin_bottom_cm:cmNumber(get('marginBottom'),3.5),
      margin_left_cm:cmNumber(get('marginLeft'),2.8),
      margin_right_cm:cmNumber(get('marginRight'),2.6),
      east_asia_language:get('eastAsiaLanguage')??'zh-CN',
      header_top_cm:collectPageDistance('headerTopCm','页眉上边距'),
      footer_bottom_cm:collectPageDistance('footerBottomCm','页脚下边距'),
      lines_per_page:Number(get('linesPerPage'))||22,
      chars_per_line:Number(get('charsPerLine'))||28,
      line_spacing_pt:collectLineSpacing(),
      space_before_line:Number(lineValue(get('spaceBefore')))||0,
      space_after_line:Number(lineValue(get('spaceAfter')))||0,
      grid_alignment:storedGrid!=null&&grid===gridAlignmentValue(storedGrid)?storedGrid:grid
    },
    mode:base.mode||storedMode,
    processing_mode:base.processing_mode||storedMode,
    features:{
      ...(asObject(base.features)||{}),
      numbered_bold_enabled:checked('specialBold'),
      key_value_follow_body:checked('keyValueFollowBody'),
      punctuation_enabled:checked('punctuationEnabled')
    },
    punctuation:{
      ...(asObject(base.punctuation)||{}),
      enabled:checked('punctuationEnabled'),
      mode:checked('punctuationSafeEnabled')?'safe':
        base.punctuation?.mode==='off'&&checked('punctuationEnabled')===base.punctuation.enabled?'off':'standard'
    },
    chinese_line_break:{
      ...(asObject(base.chinese_line_break)||{}),
      enabled:checked('chineseLineBreakEnabled')
    },
    numbering:{
      ...(asObject(base.numbering)||{}),
      enabled:checked('numberingEnabled')
    },
    page_number:{
      ...(asObject(base.page_number)||{}),
      enabled:checked('pageNumberEnabled'),
      style:pageStyle===pageStyleValue(base.page_number.style)?base.page_number.style:pageStyle,
      position:pagePosition===pagePositionValue(base.page_number.position)?base.page_number.position:pagePosition,
      font_name:get('pageFont')||'宋体',
      font_size_pt:CORE_FONT_SIZE_POINTS[get('pageSize')]??Number((get('pageSize')||'14').replace(/pt$/,'')),
      bold:document.getElementById('pageNumberBold')?.checked??base.page_number.bold
    },
    signature_block:{
      ...(asObject(base.signature_block)||{}),
      mode:(document.getElementById('signatureCenterUnderDate')?.checked??(signatureBlockMode==='with_seal'))
        ?'with_seal':signatureBlockMode==='with_seal'?'without_seal':signatureBlockMode
    },
    table_format:{
      ...(asObject(base.table_format)||{}),
      enabled:checked('tableFormatEnabled'),
      smart_alignment:checked('tableSmartAlignment'),
      header_repeat:checked('tableHeaderRepeat'),
      header_bold:checked('tableHeaderBold'),
      width_pct:get('tableWidthPct')?Number(get('tableWidthPct')):null,
      cell_margin_cm:get('tableCellMarginCm')?Number(get('tableCellMarginCm')):null
    },
    letterhead:collectLetterheadConfig(),
    output_suffix:(get('outputSuffix')||base.output_suffix||'_排版文件').trim()||'_排版文件'
  });
}

function normalizeConfig(config,tpl){
  const obj=asObject(config);
  if(!obj)return null;
  const out=normalizeTransportConfig(obj);
  out.schema_version=Number(out.schema_version)||1;
  out.preset_id=normalizePresetId(out.preset_id||tpl?.id);
  out.preset_name=out.preset_name||tpl?.name||'党政机关公文格式';
  out.template_type=out.template_type||templateType(tpl);
  out.mode=out.mode||out.processing_mode||'smart';
  out.processing_mode=out.processing_mode||out.mode;
  out.source=out.source||(tpl?.remote?'database':templateType(tpl)==='system'?'builtin':'custom');
  return out;
}
function normalizeTemplate(raw,remote=false){
  const id=normalizePresetId(raw?.id||raw?.preset_id);
  const type=raw?.template_type||raw?.type||(raw?.is_system?'system':'custom');
  const updatedAt=String(raw?.updated_at||raw?.updatedAt||'');
  const tpl={
    id,
    name:raw?.name||'未命名模板',
    type,
    template_type:type,
    is_system:!!raw?.is_system||type==='system',
    is_default:!!raw?.is_default||id===DEFAULT_PRESET_ID,
    base_preset_id:normalizePresetId(raw?.base_preset_id||DEFAULT_PRESET_ID),
    description:raw?.description||'',
    remote:raw?.remote!==undefined?!!raw.remote:remote,
    version:Number.isFinite(Number(raw?.version))?Number(raw.version):0,
    updated_at:updatedAt,
    visibility:raw?.visibility||'private',
    source:raw?.source||(type==='system'?'builtin':remote?'database':'custom'),
    syncState:raw?.syncState||raw?.sync_state||(type==='system'?'synced':'local'),
    baseVersion:Number.isFinite(Number(raw?.baseVersion))?Number(raw.baseVersion):Number(raw?.base_version)||0,
    deletedAt:String(raw?.deletedAt||raw?.deleted_at||''),
    conflictServer:raw?.conflictServer?clonePlain(raw.conflictServer):null,
    conflictCandidate:raw?.conflictCandidate?clonePlain(raw.conflictCandidate):null,
    systemOverride:!!raw?.systemOverride
  };
  const cfg=normalizeConfig(raw?.config_json||raw?.config,tpl);
  if(cfg)tpl.config=cfg;
  return tpl;
}
function mergeTemplate(tpl){
  const existing=templateStore.find(t=>t.id===tpl.id);
  if(existing)Object.assign(existing,tpl,{config:tpl.config||existing.config});
  else templateStore.push(tpl);
}

function applyConfigToForm(config,keepTemplate=true){
  const set=setProfileValue;
  const cfg=normalizeConfig(config,templateStore.find(t=>t.id===currentPresetId))||{};
  loadedConfig=clonePlain(cfg);
  if(keepTemplate!==false&&cfg.preset_id)currentPresetId=normalizePresetId(cfg.preset_id||currentPresetId);
  if(keepTemplate!==false&&cfg.preset_name)set('settingPresetName',cfg.preset_name);
  set('settingMode',cfg.processing_mode||cfg.mode||cfg.processing?.strategy||'smart');
  set('outputSuffix',cfg.output_suffix??'_排版文件');
  set('configSource',cfg.source);

  const sourceStyles=Array.isArray(cfg.styles)&&cfg.styles.length?cfg.styles:(Array.isArray(cfg.style_rules)?cfg.style_rules:[]);
  const incomingStyles=DEFAULT_STYLE_ROWS.map((fallback,index)=>styleRowFromConfig(sourceStyles[index],index));
  styleRows.splice(0,styleRows.length,...incomingStyles);

  const page=cfg.page||{};
  set('paperSize',paperSizeFromPage(page));
  const defaults=defaultTransportConfig().page;
  for(const side of ['top','bottom','left','right']){
    const key='margin_'+side;
    const value=page[key+'_cm']!=null?page[key+'_cm']+'cm':page[key]??defaults[key+'_cm']+'cm';
    set('margin'+side[0].toUpperCase()+side.slice(1),value);
  }
  set('eastAsiaLanguage',page.east_asia_language??'zh-CN');
  setPageDistance('headerTopCm',page.header_top_cm,1.5);
  setPageDistance('footerBottomCm',page.footer_bottom_cm,2.5);
  setLineSpacingValue(page.line_spacing_pt??page.line_spacing??defaults.line_spacing_pt);
  set('linesPerPage',page.lines_per_page??defaults.lines_per_page);
  set('charsPerLine',page.chars_per_line??defaults.chars_per_line);
  set('gridAlign',gridAlignmentValue(page.grid_alignment??page.grid_align));
  const before=page.space_before_line??page.space_before;
  const after=page.space_after_line??page.space_after;
  set('spaceBefore',before&&String(before).endsWith('行')?before:String(before||'0')+'行');
  set('spaceAfter',after&&String(after).endsWith('行')?after:String(after||'0')+'行');

  const g=cfg.global||{};
  for(const [index,key] of [[6,'number'],[7,'letter']]){
    const row=sourceStyles[index];
    set(key+'Font',row?.font??g[key]?.font??styleRows[index].font);
    // 已有数字或字母行省略字号代表“不调整”，不得用旧字段重新开启。
    set(key+'Size',row?styleRows[index].size:g[key]?.size??'');
  }
  set('superscriptFont',styleRows[9].font);
  set('superscriptSize',styleRows[9].size||'三号');

  const canonicalPn=cfg.page_number||{};
  const pn=g.page_number||{};
  set('pageFont',canonicalPn.font_name||pn.font||styleRows[8].font);
  set('pageSize',canonicalPn.font_size_pt===undefined?(pn.size||styleRows[8].size):pointSizeLabel(canonicalPn.font_size_pt));
  set('pageStyle',pageStyleValue(canonicalPn.style||pn.style||styleRows[8].pattern));
  set('pagePosition',pagePositionValue(canonicalPn.position||pn.position||styleRows[8].align));
  const pageBold=document.getElementById('pageNumberBold');
  if(pageBold)pageBold.checked=canonicalPn.bold??pn.bold??false;
  const pageEnabled=canonicalPn.enabled!==undefined?canonicalPn.enabled:(cfg.features||{}).page_number_enabled;
  if(document.getElementById('pageNumberEnabled')&&pageEnabled!==undefined)document.getElementById('pageNumberEnabled').checked=!!pageEnabled;

  signatureBlockMode=(cfg.signature_block||SIGNATURE_BLOCK_DEFAULT).mode;
  const signatureMode=document.getElementById('signatureCenterUnderDate');
  if(signatureMode)signatureMode.checked=signatureBlockMode==='with_seal';
  const coreFeatureMap={
    specialBold:cfg.features.numbered_bold_enabled,
    keyValueFollowBody:cfg.features.key_value_follow_body??false,
    numberingEnabled:cfg.numbering?.enabled,
    tableFormatEnabled:cfg.table_format?.enabled,
    tableSmartAlignment:cfg.table_format?.smart_alignment,
    tableHeaderRepeat:cfg.table_format?.header_repeat,
    tableHeaderBold:cfg.table_format?.header_bold,
    chineseLineBreakEnabled:cfg.chinese_line_break?.enabled
  };
  Object.keys(coreFeatureMap).forEach(id=>{
    const el=document.getElementById(id);
    const val=coreFeatureMap[id];
    if(el&&val!==undefined)el.checked=boolValue(val);
  });
  set('tableWidthPct',cfg.table_format?.width_pct??'');
  set('tableCellMarginCm',cfg.table_format?.cell_margin_cm??'');
  const puncCfg=cfg.punctuation&&typeof cfg.punctuation==='object'?cfg.punctuation:{};
  const hasCanonicalPunc=Object.prototype.hasOwnProperty.call(puncCfg,'enabled');
  const puncEnabled=hasCanonicalPunc?puncCfg.enabled:f.punctuation_enabled;
  if(document.getElementById('punctuationEnabled')&&puncEnabled!==undefined)document.getElementById('punctuationEnabled').checked=!!puncEnabled;
  const puncSafe=hasCanonicalPunc?(puncCfg.mode||'safe')==='safe':true;
  if(document.getElementById('punctuationSafeEnabled')&&puncSafe!==undefined)document.getElementById('punctuationSafeEnabled').checked=!!puncSafe;

  renderStyleSections();
  applyLetterheadConfig(cfg.letterhead);
  return {legacyPageAlignCount:incomingStyles.filter(row=>row.legacyPageAlign).length};
}
function resetDefaults(){
  styleRows.splice(0,styleRows.length,...DEFAULT_STYLE_ROWS.map(row=>({...row})));
  initSettings();
  applyConfigToForm(defaultTransportConfig(),false);
}

function saveSettings(){return collectConfig()}
async function loadOfficialFormatSettingsMarkup(){
  const host=document.getElementById('officialSettingsView');
  if(!host)throw new Error('OFFICIAL_FORMAT_SETTINGS_HOST_MISSING');
  if(host.dataset.officialSettingsLoaded==='true')return true;
  if(!host.textContent.trim())throw new Error('OFFICIAL_FORMAT_SETTINGS_STATIC_MISSING');
  host.dataset.officialSettingsLoaded='true';
  return true;
}
globalObject.OfficialFormatSettings=Object.freeze({load:loadOfficialFormatSettingsMarkup,init:initSettings,bindEditorEvents,collect:collectConfig,apply:applyConfigToForm,save:saveSettings,reset:resetDefaults});
globalObject.DocxToolOfficialSettingsCore = globalObject.OfficialFormatSettings;
