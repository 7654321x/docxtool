/* WPS-owned Paper settings UI controller. Keep config semantics compatible with the backend contract. */
(function () {
  'use strict';

  const SECTIONS={
    page:{number:'01',title:'页面设置',description:'纸张、页边距、页眉、页脚与页码。'},
    cover:{number:'02',title:'封面',description:'学校名称、论文题目和封面字段。',modules:['封面']},
    abstract:{number:'03',title:'摘要',description:'中文摘要、英文摘要与关键词。',modules:['摘要']},
    toc:{number:'04',title:'目录',description:'目录标题、三级目录样式与页码显示。',modules:['目录']},
    body:{number:'05',title:'正文与标题',description:'正文以及一至四级标题的字体、段落与编号。'},
    references:{number:'06',title:'参考文献',description:'参考文献条目的字体、缩进与行距。',modules:['参考文献']},
    appendix:{number:'07',title:'附录',description:'附录标题、子标题与正文。',modules:['附录']},
    objects:{number:'08',title:'图表与公式',description:'图片、表格标题与公式编号。',modules:['图表','公式']}
  };
  const FONTS=['宋体','黑体','仿宋','楷体','Times New Roman','Cambria Math','Arial','Calibri'];
  const SIZES=['初号','小初','一号','小一','二号','小二','三号','小三','四号','小四','五号','小五','六号','小六','七号','八号'];
  const ALIGNMENTS=['左对齐','居中','右对齐','两端对齐'];
  const LABEL_OVERRIDES={
    page_size:'纸张',orientation:'页面方向',margin_top:'上边距',margin_bottom:'下边距',margin_left:'左边距',margin_right:'右边距',
    western_font:'西文字体',digit_font:'数字字体',formula_font:'公式字体',header_distance:'页眉距离',footer_distance:'页脚距离',
    page_number_font:'页码字体',page_number_font_size:'页码字号',page_number_alignment:'页码位置',enabled:'启用页眉',odd_text:'奇数页页眉',
    even_text:'偶数页页眉',odd_alignment:'奇数页对齐',even_alignment:'偶数页对齐',first_page:'首页不同',even_odd:'奇偶页不同',
    font:'字体',font_size:'字号',bold:'加粗',alignment:'对齐方式',first_line_indent:'首行缩进',left_indent:'左缩进',right_indent:'右缩进',hanging_indent:'悬挂缩进',
    line_spacing:'行距',space_before:'段前',space_after:'段后',blank_before:'上方留白',blank_after:'下方留白',numbering_format:'编号格式',
    numbering_type:'编号类型',outline_level:'大纲级别',leader:'制表符前导符',punctuation_fix_enabled:'标点规范化',
    auto_page_break:'自动分页',prefix_label:'前缀文字',show_page_numbers:'显示页码',text_indent_before:'文本前缩进',
    position:'位置',english_numbering_format:'英文编号格式',include_chapter_number:'包含章节编号',
    restart_each_page:'每页重新编号',restart_each_section:'每节重新编号',number_position:'编号位置',
    number_alignment:'编号对齐方式',separator:'分隔符'
  };
  // Presentation groups only: fields outside these columns remain editable in More settings.
  const FORMAT_GROUPS=[
    {id:'font',title:'字体与对齐',keys:['font','font_size','bold','alignment']},
    {id:'paragraph',title:'段落与间距',keys:['first_line_indent','left_indent','right_indent','text_indent_before','hanging_indent','space_before','space_after','blank_before','blank_after','line_spacing']},
    {id:'numbering',title:'编号',keys:['numbering_type','numbering_format','outline_level']}
  ];
  const clone=value=>value===undefined?undefined:JSON.parse(JSON.stringify(value));
  const same=(a,b)=>JSON.stringify(a)===JSON.stringify(b);
  const esc=value=>String(value??'').replace(/[&<>"']/g,char=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[char]));
  const node=id=>document.getElementById(id);
  const scalar=value=>value===null||['string','number','boolean'].includes(typeof value);
  let catalog=[];
  let currentId='';
  let openedId='';
  let editorOpen=false;
  let selectedSection='page';
  let selectedFormatGroup='font';
  let selectedLanguage='中文';
  let drafts=new Map();
  let overlays={};
  let callbacks={};

  function readOverlays(){
    try {
      if (typeof callbacks.readOverlays === 'function') return callbacks.readOverlays() || {};
      return {};
    } catch(_) { return {}; }
  }
  function writeOverlays(nextOverlays=overlays){
    if (typeof callbacks.writeOverlays === 'function') return callbacks.writeOverlays(nextOverlays);
  }
  function template(id=currentId){return catalog.find(item=>item.id===id)||null}
  function baseline(id=currentId){return clone(template(id)?.details||{})}
  function setPath(target,path,value){const parts=path.split('.');let cursor=target;for(let i=0;i<parts.length-1;i++){if(!cursor[parts[i]]||typeof cursor[parts[i]]!=='object')cursor[parts[i]]={};cursor=cursor[parts[i]]}cursor[parts[parts.length-1]]=value}
  function getPath(target,path){return path.split('.').reduce((value,key)=>value&&value[key],target)}
  function effectiveRule(config,name,seen=new Set()){
    const rule=config?.style_rules?.[name];if(!rule||seen.has(name))return rule||null;
    const next=new Set(seen);next.add(name);const parent=rule.inherit?effectiveRule(config,rule.inherit,next):null;
    return {...rule,properties:{...(parent?.properties||{}),...(rule.properties||{})},extra:{...(parent?.extra||{}),...(rule.extra||{})}};
  }
  function editableDescriptors(config){
    const result=[];const global=config?.global_settings||{};
    Object.entries(global).forEach(([key,value])=>{
      if(key==='header'&&value&&typeof value==='object')Object.entries(value).filter(([,item])=>scalar(item)).forEach(([child])=>result.push({path:`global_settings.header.${child}`,scope:'global'}));
      else if(scalar(value))result.push({path:`global_settings.${key}`,scope:'global'});
    });
    Object.keys(config?.style_rules||{}).forEach(name=>{
      const rule=effectiveRule(config,name)||{};
      Object.entries(rule.properties||{}).filter(([,value])=>scalar(value)).forEach(([key])=>result.push({path:`style_rules.${name}.properties.${key}`,scope:'style',name,container:'properties',key}));
      Object.entries(rule.extra||{}).filter(([,value])=>scalar(value)).forEach(([key])=>result.push({path:`style_rules.${name}.extra.${key}`,scope:'style',name,container:'extra',key}));
    });
    return result;
  }
  function descriptorValue(config,descriptor){
    if(descriptor.scope==='global')return getPath(config,descriptor.path);
    return effectiveRule(config,descriptor.name)?.[descriptor.container]?.[descriptor.key];
  }
  function applyOverlay(config,overlay){
    const result=clone(config);const allowed=new Map(editableDescriptors(config).map(item=>[item.path,item]));
    const apply=(path,value)=>{if(allowed.has(path))setPath(result,path,clone(value))};
    Object.entries(overlay?.global_settings||{}).forEach(([key,value])=>{if(key==='header')Object.entries(value||{}).forEach(([child,item])=>apply(`global_settings.header.${child}`,item));else apply(`global_settings.${key}`,value)});
    Object.entries(overlay?.style_rules||{}).forEach(([name,rule])=>{Object.entries(rule?.properties||{}).forEach(([key,value])=>apply(`style_rules.${name}.properties.${key}`,value));Object.entries(rule?.extra||{}).forEach(([key,value])=>apply(`style_rules.${name}.extra.${key}`,value))});
    return result;
  }
  function initialDraft(id){const base=baseline(id);const saved=overlays[id];return saved&&saved.template_id===id?applyOverlay(base,saved):base}
  function draft(){if(!drafts.has(currentId))drafts.set(currentId,initialDraft(currentId));return drafts.get(currentId)}
  function fieldLabel(key){return LABEL_OVERRIDES[key]||String(key).replace(/_/g,' ')}
  function options(values,current){const list=[...values];if(current!==undefined&&current!==null&&current!==''&&!list.some(value=>String(value)===String(current)))list.unshift(current);return list.map(value=>`<option value="${esc(value)}" ${String(value)===String(current)?'selected':''}>${esc(value)}</option>`).join('')}
  function fieldKind(key,value){if(typeof value==='boolean')return'checkbox';if(/(?:^|_)font$/.test(key))return'font';if(key.endsWith('font_size')||key==='font_size')return'font_size';if(key==='alignment'||key.endsWith('_alignment'))return'alignment';if(key==='orientation')return'orientation';if(key==='page_size')return'page_size';if(key==='numbering_type')return'numbering_type';if(key==='leader')return'leader';return'text'}
  function inputControl(path,key,value,context=''){
    const kind=fieldKind(key,value);
    const attrs=`data-paper-path="${esc(path)}" aria-label="${esc(context?`${context} · ${fieldLabel(key)}`:fieldLabel(key))}"`;
    if(kind==='checkbox')return`<span class="paper-editor-check"><input type="checkbox" ${attrs} ${value?'checked':''}><em>${value?'已启用':'未启用'}</em></span>`;
    let body='';
    if(kind==='font')body=`<select ${attrs}>${options(FONTS,value)}</select>`;
    else if(kind==='font_size')body=`<select ${attrs}>${options(SIZES,value)}</select>`;
    else if(kind==='alignment')body=`<select ${attrs}>${options(ALIGNMENTS,value)}</select>`;
    else if(kind==='orientation')body=`<select ${attrs}>${options(['纵向','横向'],value)}</select>`;
    else if(kind==='page_size')body=`<select ${attrs}>${options(['A4'],value)}</select>`;
    else if(kind==='numbering_type')body=`<select ${attrs}>${options(['中文','阿拉伯'],value)}</select>`;
    else if(kind==='leader')body=`<select ${attrs}>${options(['点线','空格'],value)}</select>`;
    else body=`<input ${attrs} value="${esc(value??'')}">`;
    return body;
  }
  function control(path,key,value,readonly=false,context=''){
    const wide=['odd_text','even_text','numbering_format','prefix_label'].includes(key)?' paper-editor-field-wide':'';
    const body=readonly?`<div class="paper-editor-readonly">${esc(value??'未配置')}</div>`:inputControl(path,key,value,context);
    return`<label class="paper-editor-field${wide}"><span>${esc(fieldLabel(key))}</span>${body}</label>`;
  }
  function group(title,content,note='',className=''){return content?`<section class="paper-editor-group ${className}"><div class="paper-editor-group-head"><h4>${esc(title)}</h4>${note?`<small>${esc(note)}</small>`:''}</div><div class="paper-editor-grid">${content}</div></section>`:''}
  function styleEntries(name){
    const rule=effectiveRule(draft(),name)||{};const result=[];
    Object.entries(rule.properties||{}).filter(([,value])=>scalar(value)).forEach(([key,value])=>result.push({key,value,path:`style_rules.${name}.properties.${key}`}));
    Object.entries(rule.extra||{}).filter(([,value])=>scalar(value)).forEach(([key,value])=>result.push({key,value,path:`style_rules.${name}.extra.${key}`}));
    return result;
  }
  function styleMatrix(names){
    const rows=names.map(name=>({name,entries:styleEntries(name)})).filter(row=>row.entries.length);
    if(!rows.length)return'<div class="paper-editor-empty">当前模板未配置该模块。</div>';
    const entryFor=(row,key)=>row.entries.find(entry=>entry.key===key);
    const groups=FORMAT_GROUPS.map(item=>({
      ...item,keys:item.keys.filter(key=>rows.some(row=>entryFor(row,key)))
    })).filter(item=>item.keys.length);
    if(!groups.some(item=>item.id===selectedFormatGroup))selectedFormatGroup=groups[0]?.id||'font';
    const tabs=groups.map(item=>`<button type="button" data-paper-format-group="${item.id}" aria-pressed="${item.id===selectedFormatGroup}">${item.id==='numbering'&&selectedSection==='body'?'标题编号':item.title}</button>`).join('');
    const matrices=groups.map(item=>{
      const visibleRows=item.id==='numbering'?rows.filter(row=>item.keys.some(key=>entryFor(row,key))):rows;
      const headings=item.keys.map(key=>`<th scope="col" class="paper-column-${key}">${esc(fieldLabel(key))}</th>`).join('');
      const body=visibleRows.map(row=>`<tr><th scope="row">${esc(row.name.replace(/_段落$/,''))}</th>${item.keys.map(key=>{
        const entry=entryFor(row,key);
        return`<td data-label="${esc(fieldLabel(key))}">${entry?inputControl(entry.path,key,entry.value,row.name):'<span class="paper-editor-missing" aria-label="当前模板未配置">—</span>'}</td>`;
      }).join('')}</tr>`).join('');
      return`<div class="paper-matrix-panel" data-paper-panel="${item.id}" ${item.id===selectedFormatGroup?'':'hidden'}><table class="paper-editor-matrix paper-matrix-${item.id}"><caption>${esc(SECTIONS[selectedSection].title)} · ${item.title}</caption><thead><tr><th scope="col">样式</th>${headings}</tr></thead><tbody>${body}</tbody></table></div>`;
    }).join('');
    const more=rows.map(row=>{
      const shown=new Set(groups.flatMap(item=>item.keys.map(key=>entryFor(row,key)?.path)));
      const remaining=row.entries.filter(entry=>!shown.has(entry.path));
      return remaining.length?`<details class="paper-editor-more"><summary>${esc(row.name.replace(/_段落$/,''))} · 更多设置</summary><div class="paper-editor-grid">${remaining.map(entry=>control(entry.path,entry.key,entry.value,false,row.name)).join('')}</div></details>`:'';
    }).join('');
    return`${tabs?`<div class="paper-editor-segments" role="group" aria-label="格式属性分组">${tabs}</div>`:''}${matrices}${more}`;
  }
  function globalControls(keys){const global=draft()?.global_settings||{};return keys.filter(key=>scalar(global[key])).map(key=>control(`global_settings.${key}`,key,global[key])).join('')}
  function renderPage(){
    const global=draft()?.global_settings||{};const header=global.header||{};
    const primaryPageKeys=['page_size','orientation','margin_top','margin_bottom','margin_left','margin_right'];
    const pageKeys=[...primaryPageKeys,...Object.keys(global).filter(key=>key.startsWith('margin_')&&!primaryPageKeys.includes(key))];
    const footerKeys=Object.keys(global).filter(key=>key==='footer_distance'||key.startsWith('page_number_'));
    const fontKeys=Object.keys(global).filter(key=>key.endsWith('_font')&&!key.startsWith('page_number_'));
    const claimed=new Set([...pageKeys,...footerKeys,...fontKeys,'header','header_distance']);
    const otherKeys=Object.keys(global).filter(key=>!claimed.has(key)&&scalar(global[key]));
    const headerControls=globalControls(['header_distance'])+Object.entries(header)
      .filter(([,value])=>scalar(value)).map(([key,value])=>control(`global_settings.header.${key}`,key,value)).join('');
    const blocks=[group('纸张与页边距',globalControls(pageKeys)),group('页眉',headerControls),group('页脚与页码',globalControls(footerKeys))];
    if(otherKeys.length)blocks.push(group('其他全局设置',globalControls(otherKeys),'字段来自当前论文模板'));
    return blocks.join('');
  }
  function moduleNames(modules){return Object.entries(draft()?.style_rules||{}).filter(([,rule])=>modules.includes(rule.module)).map(([name])=>name)}
  function renderModule(section){return styleMatrix(moduleNames(section.modules))}
  function renderAbstract(){
    const names=moduleNames(SECTIONS.abstract.modules);
    const languages=['中文','英文'].filter(language=>names.some(name=>name.startsWith(language)));
    if(!languages.includes(selectedLanguage))selectedLanguage=languages[0]||'中文';
    const tabs=languages.map(language=>`<button type="button" data-paper-language="${language}" aria-pressed="${language===selectedLanguage}">${language}摘要</button>`).join('');
    return`${tabs?`<div class="paper-editor-segments paper-editor-languages" role="group" aria-label="摘要语言">${tabs}</div>`:''}${styleMatrix(names.filter(name=>name.startsWith(selectedLanguage)||!['中文','英文'].some(language=>name.startsWith(language))))}`;
  }
  function renderBody(){
    const global=draft()?.global_settings||{};const fontKeys=Object.keys(global).filter(key=>key.endsWith('_font')&&!key.startsWith('page_number_'));
    const ordered=['正文_段落','一级标题','二级标题','三级标题','四级标题'];
    const names=[...ordered.filter(name=>draft()?.style_rules?.[name]),...moduleNames(['正文','标题']).filter(name=>!ordered.includes(name))];
    return group('全局字体',globalControls(fontKeys),'','paper-editor-global-fonts')+styleMatrix(names);
  }
  function renderToc(){const config=draft();const auto=(config.heading_rules||[]).some(rule=>rule.include_in_toc===true);const global=config.global_settings||{};return group('目录行为',[control('','自动生成目录',auto?'是':'否',true),control('','页码格式',[global.page_number_font,global.page_number_font_size,global.page_number_alignment].filter(Boolean).join(' · ')||'未配置',true)].join(''),'结构规则由模板固定')+renderModule(SECTIONS.toc)}
  function renderReferences(){return group('引用标准',control('','引用格式','模板未定义时不推测',true))+renderModule(SECTIONS.references)}
  function renderObjects(){
    const figures=moduleNames(['图表']);
    const formulas=moduleNames(['公式']).map(name=>group(name,styleEntries(name).map(entry=>control(entry.path,entry.key,entry.value,false,name)).join(''))).join('');
    return (figures.length?styleMatrix(figures):'')+formulas;
  }
  function renderSection(){
    if(!editorOpen)return;
    const section=SECTIONS[selectedSection];if(!section)return;
    const numNode=node('paperSectionNumber'),titleNode=node('paperSectionTitle'),descNode=node('paperSectionDescription');
    if(numNode)numNode.textContent=section.number;if(titleNode)titleNode.textContent=section.title;if(descNode)descNode.textContent=section.description;
    const tocNode=node('paperSettingsToc');
    if(tocNode)tocNode.querySelectorAll('button').forEach(button=>button.classList.toggle('is-active',button.dataset.paperSection===selectedSection));
    const html=selectedSection==='page'?renderPage():selectedSection==='body'?renderBody():selectedSection==='abstract'?renderAbstract():selectedSection==='toc'?renderToc():selectedSection==='references'?renderReferences():selectedSection==='objects'?renderObjects():renderModule(section);
    const host=node('paperSectionContent');host.innerHTML=html||'<div class="paper-editor-empty">当前模板未配置该模块。</div>';host.querySelectorAll('[data-paper-path]').forEach(input=>input.addEventListener('change',onFieldChange));
    host.querySelectorAll('[data-paper-format-group]').forEach(button=>button.addEventListener('click',()=>{
      selectedFormatGroup=button.dataset.paperFormatGroup;
      host.querySelectorAll('[data-paper-format-group]').forEach(item=>item.setAttribute('aria-pressed',String(item.dataset.paperFormatGroup===selectedFormatGroup)));
      host.querySelectorAll('[data-paper-panel]').forEach(panel=>{panel.hidden=panel.dataset.paperPanel!==selectedFormatGroup});
    }));
    host.querySelectorAll('[data-paper-language]').forEach(button=>button.addEventListener('click',()=>{
      selectedLanguage=button.dataset.paperLanguage;renderSection();
      host.querySelector(`[data-paper-language="${selectedLanguage}"]`)?.focus();
    }));
  }
  function onFieldChange(event){const input=event.currentTarget;const path=input.dataset.paperPath;const descriptor=editableDescriptors(baseline()).find(item=>item.path===path);const old=descriptor?descriptorValue(draft(),descriptor):getPath(draft(),path);let value=input.type==='checkbox'?input.checked:input.value;if(typeof old==='number'&&!Number.isNaN(Number(value)))value=Number(value);setPath(draft(),path,value);if(input.type==='checkbox')input.nextElementSibling.textContent=value?'已启用':'未启用';node('paperSettingsState').textContent='有未保存修改'}
  function select(id,{notify=true}={}){if(!template(id))return;currentId=id;const sel=node('paperTemplateSelect');if(sel)sel.value=id;if(editorOpen){renderHeader();renderSection()}if(notify&&callbacks.onTemplateChange)callbacks.onTemplateChange(id)}
  function renderHeader(){const item=template();const meta=node('paperTemplateMeta'),state=node('paperSettingsState'),hint=node('paperSettingsSaveHint');if(meta)meta.textContent=item?.version?('模板版本 '+item.version):'';if(state)state.textContent=item?'':'模板规则未提供';if(hint)hint.textContent=item?'仅保存修改项，下次论文排版生效。':'请选择论文模板。';}
  function setCatalog(templates,currentTemplateId){
    const nextCatalog=(templates||[]).map(item=>({...item,details:clone(item.details||{})}));
    const catalogChanged=!same(catalog,nextCatalog);
    catalog=nextCatalog;
    const selectNode=node('paperTemplateSelect');
    if(!selectNode)return catalogChanged;
    if(catalogChanged){
      selectNode.innerHTML=catalog.length?catalog.map(item=>`<option value="${esc(item.id)}">${esc(item.name)}</option>`).join(''):'<option value="">暂无可用论文模板</option>';
      selectNode.disabled=!catalog.length;
    }
    if(!selectNode.dataset.bound){
      selectNode.addEventListener('change',()=>select(selectNode.value));
      node('paperSettingsToc').addEventListener('click',event=>{
        const button=event.target.closest('button[data-paper-section]');
        if(!button||!editorOpen)return;
        selectedSection=button.dataset.paperSection;
        renderSection();
      });
      node('paperResetButton').addEventListener('click',()=>{
        if(!editorOpen)return;
        drafts.set(currentId,baseline());
        renderSection();
        node('paperSettingsState').textContent='已恢复模板默认，保存后生效';
      });
      selectNode.dataset.bound='true';
    }
    const nextId=catalog.find(item=>item.id===currentTemplateId)?.id||catalog[0]?.id||'';
    const selectionChanged=currentId!==nextId;
    currentId=nextId;
    if(selectNode.value!==currentId)selectNode.value=currentId;
    if(editorOpen)renderHeader();
    return catalogChanged||selectionChanged;
  }
  function buildOverlay(){
    const base=baseline(),value=draft();const overlay={template_id:currentId,global_settings:{},style_rules:{}};
    editableDescriptors(base).forEach(descriptor=>{const before=descriptorValue(base,descriptor),after=descriptorValue(value,descriptor);if(same(before,after))return;if(descriptor.scope==='global'){const parts=descriptor.path.split('.');if(parts[1]==='header')(overlay.global_settings.header||(overlay.global_settings.header={}))[parts[2]]=clone(after);else overlay.global_settings[parts[1]]=clone(after);return}const entry=overlay.style_rules[descriptor.name]||(overlay.style_rules[descriptor.name]={});(entry[descriptor.container]||(entry[descriptor.container]={}))[descriptor.key]=clone(after)});
    if(!Object.keys(overlay.global_settings).length)delete overlay.global_settings;if(!Object.keys(overlay.style_rules).length)delete overlay.style_rules;return overlay;
  }
  async function save(){
    if(!currentId)return null;
    const overlay=buildOverlay();
    const nextOverlays=clone(overlays);
    if(Object.keys(overlay).length===1)delete nextOverlays[currentId];else nextOverlays[currentId]=overlay;
    try{
      await writeOverlays(nextOverlays);
    }catch(error){
      const state=node('paperSettingsState'),hint=node('paperSettingsSaveHint');
      if(state)state.textContent='本地保存失败，修改仍保留，请重试';
      if(hint)hint.textContent='本地保存失败，当前修改仍保留在窗口中。';
      throw error;
    }
    overlays=nextOverlays;
    node('paperSettingsState').textContent='设置已保存';
    editorOpen=false;
    if(callbacks.onSave)callbacks.onSave(currentId,overlay);
    return overlay;
  }
  function currentConfig(){return currentId?clone(draft()):null}
  function reset(){if(!currentId)return null;drafts.set(currentId,baseline());if(editorOpen)renderSection();node('paperSettingsState').textContent='已恢复模板默认，保存后生效';return currentConfig()}
  function cancel(){const restore=openedId||currentId;editorOpen=false;drafts=new Map();if(callbacks.onCancel)callbacks.onCancel(restore)}
  function close(){editorOpen=false}
  function open(id){editorOpen=true;openedId=id;selectedSection='page';selectedFormatGroup='font';selectedLanguage='中文';if(template(id))select(id,{notify:false});else{currentId='';renderHeader();renderSection()}}
  function refresh(){if(editorOpen){renderHeader();renderSection()}}
  function submissionOverlay(id=currentId){return overlays[id]?clone(overlays[id]):null}
  async function load(){if(typeof callbacks.loadMarkup==='function')return callbacks.loadMarkup();const root=typeof globalThis!=='undefined'?globalThis:(typeof window!=='undefined'?window:this);if(typeof root.DocxToolPaperSettingsWebAdapter?.loadMarkup==='function')return root.DocxToolPaperSettingsWebAdapter.loadMarkup();}
  function configure(value){callbacks=value||{};overlays=readOverlays()}

  const root=typeof globalThis!=='undefined'?globalThis:(typeof window!=='undefined'?window:this);
  root.WebPaperFormatSettings=Object.freeze({load,configure,setCatalog,select,open,refresh,save,cancel,close,submissionOverlay,currentConfig,reset});
  root.DocxToolPaperSettingsCore=root.WebPaperFormatSettings;
}());
