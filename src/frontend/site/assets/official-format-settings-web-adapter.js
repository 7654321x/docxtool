(function (root) { "use strict"; root.DocxToolOfficialSettingsWebAdapter = { host: "web", editor: root.OfficialFormatSettings }; }(globalThis));

const templateStoreApi=()=>globalThis.DocxToolTemplateStore;
const templateSyncDirtyStates=new Set(['pending_create','pending_update','pending_delete','conflict','local']);
const DEFAULT_CUSTOM_TEMPLATE_NAME='自定义设置';
const TEMPLATE_STORAGE_UNAVAILABLE='TEMPLATE_STORAGE_UNAVAILABLE';
const LEGACY_AUTOCREATED_TEMPLATE_NAME='新的排版模板';
const LEGACY_AUTOCREATED_TEMPLATE_DESCRIPTION='基于当前格式设置新增，可继续修改字体、字号、页边距等规则。';
let remoteTemplatesPromise=null;
let remoteTemplatesNamespace='';
let officialLocalTemplatesReady=false;
let officialEditorInitialized=false;
let presetBeforeEditing='';
let canonicalSystemTemplate=null;
function newBuiltinSystemTemplate(){return {id:DEFAULT_PRESET_ID,name:'党政机关公文格式',type:'system',template_type:'system',is_system:true,is_default:true,description:'默认公文格式，适合通知、报告、请示、汇报等正式材料。',remote:false,systemOverride:false,syncState:'synced'};}
function reportLegacyMigrationFailure(){if(typeof status==='function')status('旧模板迁移暂时失败，原数据仍保留，可稍后重试','');}
function isWebHost(){return document.body?.dataset?.host!=='wps'}
function isLegacyAutocreatedTemplate(tpl){return String(tpl?.id||'').startsWith('custom_')&&String(tpl?.name||'')===LEGACY_AUTOCREATED_TEMPLATE_NAME&&String(tpl?.description||'')===LEGACY_AUTOCREATED_TEMPLATE_DESCRIPTION}
function isWorkspaceTemplate(tpl){return !!tpl&&tpl.id!=='custom'&&!isLegacyAutocreatedTemplate(tpl)&&(tpl.id===DEFAULT_PRESET_ID||tpl.is_system||tpl.isSystem||tpl.visibility!=='public')}
function isVisibleTemplate(tpl){return isWorkspaceTemplate(tpl)&&!tpl.deletedAt}
function nextCustomTemplateName(){
  const names=new Set(templateStore.filter(isVisibleTemplate).map(t=>String(t.name||'').trim()).filter(Boolean));
  if(!names.has(DEFAULT_CUSTOM_TEMPLATE_NAME))return DEFAULT_CUSTOM_TEMPLATE_NAME;
  let suffix=2;while(names.has(`${DEFAULT_CUSTOM_TEMPLATE_NAME}${suffix}`))suffix+=1;
  return `${DEFAULT_CUSTOM_TEMPLATE_NAME}${suffix}`;
}
function renderWebTemplateControls(preserveNameDraft){
  if(!isWebHost())return;
  const tpl=templateStore.find(item=>item.id===currentPresetId&&isVisibleTemplate(item));
  const custom=!!tpl&&isCustomTemplate(tpl);
  const nameField=document.getElementById('wpsTemplateNameField');
  const nameInput=document.getElementById('settingPresetName');
  const deleteButton=document.getElementById('wpsProfileDelete');
  if(nameField)nameField.hidden=!custom;
  if(nameInput){
    nameInput.readOnly=!custom;
    if(custom){
      const name=tpl.name||'';
      const editingName=preserveNameDraft&&nameInput.dataset.templateId===tpl.id&&nameInput.value!==nameInput.dataset.templateName;
      if(!editingName)nameInput.value=name;
      nameInput.dataset.templateId=tpl.id;
      nameInput.dataset.templateName=name;
    }else{
      delete nameInput.dataset.templateId;
      delete nameInput.dataset.templateName;
    }
  }
  if(deleteButton){deleteButton.hidden=false;deleteButton.disabled=!custom;}
}
function renderTemplateOptions({preserveNameDraft=false}={}){
  const visible=templateStore.filter(isVisibleTemplate);
  if(!visible.some(t=>t.id===currentPresetId))currentPresetId=DEFAULT_PRESET_ID;
  const options=visible.map(t=>`<option value="${escapeHtml(t.id)}">${escapeHtml(t.name)}</option>`).join('');
  ['templateSelect','homeTemplateSelect'].forEach(id=>{const el=document.getElementById(id);if(el){el.innerHTML=options;el.value=currentPresetId}});
  const conflict=templateStore.find(t=>t.id===currentPresetId&&t.syncState==='conflict'&&t.conflictServer);
  const actions=document.getElementById('templateConflictActions');
  if(actions){actions.hidden=!conflict;if(conflict)actions.dataset.templateId=conflict.id;}
  renderWebTemplateControls(preserveNameDraft);
}
function removeTemplateFromMemory(id){templateStore=templateStore.filter(item=>item.id!==id);if(currentPresetId===id){currentPresetId=DEFAULT_PRESET_ID;const fallback=templateStore.find(item=>item.id===DEFAULT_PRESET_ID);if(fallback?.config&&typeof applyConfigToForm==='function')applyConfigToForm(fallback.config,false)}}
async function loadLocalTemplates(){
  const store=templateStoreApi();if(!store)return false;
  try{await store.setNamespace(globalThis.DocxToolAccountNamespace||store.anonymousNamespace())}catch(_){reportLegacyMigrationFailure()}
  try{await store.migrateLegacy()}catch(_){reportLegacyMigrationFailure()}
  const rows=await store.listTemplates({includeDeleted:true});
  templateStore=[newBuiltinSystemTemplate()];
  canonicalSystemTemplate=null;
  rows.forEach(row=>{
    if(!isWorkspaceTemplate(row))return;
    if(row.deletedAt){removeTemplateFromMemory(row.id);return}
    const normalized=normalizeTemplate({...row,config_json:row.config},!!row.remote);
    if(normalized.id===DEFAULT_PRESET_ID&&!normalized.systemOverride)canonicalSystemTemplate=normalized;
    mergeTemplate(normalized);
  });
  const current=templateStore.find(item=>item.id===currentPresetId&&isVisibleTemplate(item));if(!current)currentPresetId=DEFAULT_PRESET_ID;
  officialLocalTemplatesReady=true;
  if(officialEditorInitialized){
    const selected=templateStore.find(item=>item.id===currentPresetId&&isVisibleTemplate(item));
    if(selected?.config&&typeof applyConfigToForm==='function')applyConfigToForm(selected.config,false);
    else if(selected?.id===DEFAULT_PRESET_ID)globalThis.OfficialFormatSettings?.reset?.();
  }
  renderTemplateOptions();return true;
}
async function persistLocalTemplates(){const store=templateStoreApi();if(!store)return false;for(const tpl of templateStore.filter(item=>isCustomTemplate(item)&&!item.deletedAt))await store.putTemplate(tpl);return true}
function normalizeServerChange(change){if(!change)return null;const raw=change.template||change.preset||change;return {...raw,config_json:raw.config_json??raw.config,remote:true,syncState:'synced'}}
async function applyServerTemplate(change,expectedNamespace=''){
  const store=templateStoreApi();if(!store||expectedNamespace&&store.namespace()!==expectedNamespace)return false;const operation=String(change?.operation||'upsert').toLowerCase();const raw=normalizeServerChange(change);const id=normalizePresetId(raw?.id||raw?.preset_id||change?.id);if(!id)return true;
  if(!isWorkspaceTemplate({...raw,id}))return true;
  const local=await store.getTemplate(id);
  if(expectedNamespace&&store.namespace()!==expectedNamespace)return false;
  if(id===DEFAULT_PRESET_ID&&operation!=='delete'&&!change?.deleted&&!change?.deleted_at){
    canonicalSystemTemplate=normalizeTemplate(raw,true);
    if(local?.systemOverride){
      mergeTemplate(normalizeTemplate({...local,config_json:local.config},false));
      return true;
    }
  }
  if(local?.conflictCandidate){
    const conflictServer=operation==='delete'||change?.deleted||change?.deleted_at
      ? {id,version:change.version||0,updated_at:change.updated_at||'',deleted:true}
      : normalizeTemplate(raw,true);
    await store.putTemplate({...local,conflictServer,conflictCandidate:local.conflictCandidate,syncState:'conflict'});
    return true;
  }
  if(operation==='delete'||change?.deleted||change?.deleted_at){
    if(local&&local.syncState==='pending_delete'&&Number(local.baseVersion||local.version||0)===Math.max(0,Number(change.version||0)-1)){
      await store.putTemplate({...local,version:Number(change.version||local.version||0),updatedAt:change.updated_at||local.updatedAt,updated_at:change.updated_at||local.updated_at,deletedAt:change.updated_at||new Date().toISOString(),syncState:'synced'});removeTemplateFromMemory(id);return true;
    }
    if(local&&templateSyncDirtyStates.has(local.syncState)){await store.putTemplate({...local,conflictServer:{id,version:change.version||0,deleted:true},conflictCandidate:local.conflictCandidate||null,syncState:'conflict'});return true}
    if(local)await store.putTemplate({...local,deletedAt:change.updated_at||new Date().toISOString(),syncState:'synced'});removeTemplateFromMemory(id);return true;
  }
  const incoming=normalizeTemplate(raw,true);
  if(local&&templateSyncDirtyStates.has(local.syncState)&&local.syncState!=='synced'){
    if(Number(local.version||0)===Number(incoming.version||0)&&JSON.stringify(local.config||{})===JSON.stringify(incoming.config||{})){if(expectedNamespace&&store.namespace()!==expectedNamespace)return false;await store.putTemplate({...incoming,syncState:'synced'});mergeTemplate(incoming);return true}
    if(expectedNamespace&&store.namespace()!==expectedNamespace)return false;await store.putTemplate({...local,conflictServer:incoming,syncState:'conflict'});return true;
  }
  if(expectedNamespace&&store.namespace()!==expectedNamespace)return false;
  await store.putTemplate({...incoming,syncState:'synced',remote:true});
  mergeTemplate(incoming);
  if(id===DEFAULT_PRESET_ID&&currentPresetId===DEFAULT_PRESET_ID&&officialEditorInitialized&&incoming.config)applyConfigToForm(incoming.config,false);
  return true;
}
async function applyServerTemplatePayload(payload,expectedNamespace=''){
  const store=templateStoreApi();const changes=Array.isArray(payload?.changes)?payload.changes:[];const legacy=Array.isArray(payload?.presets)?payload.presets:[];const incomingIds=new Set();
  for(const change of [...changes,...legacy.map(p=>({...p,operation:'upsert'}))]){if(expectedNamespace&&store.namespace()!==expectedNamespace)return false;const raw=normalizeServerChange(change);if(raw?.id)incomingIds.add(normalizePresetId(raw.id));if(!await applyServerTemplate(change,expectedNamespace))return false}
  if(payload?.full_sync){for(const row of await store.listTemplates({includeDeleted:true})){if(expectedNamespace&&store.namespace()!==expectedNamespace)return false;if(!isWorkspaceTemplate(row)||row.is_system||row.id===DEFAULT_PRESET_ID||templateSyncDirtyStates.has(row.syncState)||incomingIds.has(row.id))continue;if(!await applyServerTemplate({operation:'delete',id:row.id,updated_at:new Date().toISOString()},expectedNamespace))return false}}
  return true;
}
function requestTemplateMutation(path,method,payload){return requestJson(path+'?scope=personal',{method,body:JSON.stringify(payload)})}
async function markTemplateSynced(tpl,response){const store=templateStoreApi();const normalized=normalizeTemplate({...tpl,...response,config_json:response?.config_json??response?.config??tpl.config},true);const saved=await store.putTemplate({...normalized,remote:true,syncState:'synced',baseVersion:0});mergeTemplate(saved);return saved}
async function clearTemplateOutbox(id){const store=templateStoreApi();if(!store)return;for(const operation of await store.listOutbox()){if(operation.entityType==='template'&&operation.entityId===id)await store.removeOutbox(operation.operationId)}}
async function resolveTemplateConflict(id,strategy='server'){
  const store=templateStoreApi();
  if(!store)return false;
  if(!['server','copy'].includes(strategy))throw new Error('TEMPLATE_CONFLICT_STRATEGY_INVALID');
  const templateId=String(id||currentPresetId||'').trim();
  const local=await store.getTemplate(templateId);
  const server=local?.conflictServer;
  if(!local||!server)return false;
  const candidate=local.conflictCandidate||local;
  const localCopy={...candidate,config:JSON.parse(JSON.stringify(candidate.config||{})),name:candidate.name};
  await clearTemplateOutbox(templateId);
  if(server.deleted||server.deleted_at||server.deletedAt){
    await store.putTemplate({...local,version:Number(server.version||local.version||0),updatedAt:server.updated_at||server.updatedAt||local.updatedAt,updated_at:server.updated_at||server.updatedAt||local.updated_at,deletedAt:server.updated_at||server.updatedAt||new Date().toISOString(),conflictServer:null,conflictCandidate:null,syncState:'synced',baseVersion:0},{syncState:'synced',baseVersion:0});
    removeTemplateFromMemory(templateId);
  }else{
    const canonical=normalizeTemplate({...server,config_json:server.config_json??server.config,remote:true,conflictServer:null,syncState:'synced'},true);
    const saved=await store.putTemplate({...canonical,remote:true,conflictServer:null,conflictCandidate:null,syncState:'synced',baseVersion:0},{syncState:'synced',baseVersion:0});
    mergeTemplate(saved);
  }
  if(strategy==='copy'){
    const copy={...localCopy,id:makeLocalTemplateId(),name:`${String(localCopy.name||'本地模板').slice(0,72)}（本地副本）`,type:'custom',template_type:'custom',is_system:false,is_default:false,remote:false,version:0,baseVersion:0,conflictServer:null,conflictCandidate:null,deletedAt:'',syncState:'pending_create'};
    await store.putTemplate(copy,{syncState:'pending_create',baseVersion:0});
    await store.enqueueOutbox({entityType:'template',entityId:copy.id,operation:'create',baseVersion:0});
    mergeTemplate(copy);currentPresetId=copy.id;
    if(typeof applyConfigToForm==='function')applyConfigToForm(copy.config,false);
    status('已采用服务器版本，并保留本地修改为新模板副本','done');
  }else{
    currentPresetId=templateId;
    status(server.deleted?'已采用服务器删除结果':'已采用服务器版本','done');
  }
  renderTemplateOptions();
  return true;
}
async function flushTemplateOutbox(expectedNamespace=''){
  const store=templateStoreApi();if(!store)return false;
  for(const operation of await store.listOutbox()){
    if(expectedNamespace&&store.namespace()!==expectedNamespace)return false;
    if(operation.entityType!=='template')continue;const row=await store.getTemplate(operation.entityId);if(!row){await store.removeOutbox(operation.operationId);continue}
    if(!isWorkspaceTemplate(row))continue;
    try{
      let response;
      if(operation.operation==='create')response=await requestTemplateMutation('/presets','POST',{id:row.id,name:row.name,description:row.description,config_json:row.config});
      else if(operation.operation==='delete')response=await requestTemplateMutation(`/presets/${encodeURIComponent(row.id)}`,'DELETE',{base_version:operation.baseVersion||row.baseVersion||row.version||0});
      else response=await requestTemplateMutation(`/presets/${encodeURIComponent(row.id)}`,'PUT',{name:row.name,description:row.description,config_json:row.config,base_version:operation.baseVersion||row.baseVersion||row.version||0});
      if(expectedNamespace&&store.namespace()!==expectedNamespace)return false;
      await store.removeOutbox(operation.operationId);if(operation.operation==='delete'){await store.putTemplate({...row,version:Number(response?.version||row.version||0)+1,updatedAt:new Date().toISOString(),updated_at:new Date().toISOString(),deletedAt:row.deletedAt||new Date().toISOString(),syncState:'synced'} ,{syncState:'synced'});removeTemplateFromMemory(row.id);continue}await markTemplateSynced(row,response);
    }catch(error){
      if(expectedNamespace&&store.namespace()!==expectedNamespace)return false;
      if(operation.operation==='create'&&error?.status===409&&error?.payload?.error?.code==='TEMPLATE_ID_CONFLICT'){
        try{const existing=await requestJson(`/presets/${encodeURIComponent(row.id)}`);const existingConfig=existing?.config_json??existing?.config;const sameName=String(existing?.name||'')===String(row.name||'');const sameConfig=JSON.stringify(existingConfig||{})===JSON.stringify(row.config||{});if(isWorkspaceTemplate(existing)&&sameName&&sameConfig){await store.removeOutbox(operation.operationId);await markTemplateSynced(row,existing);continue}}catch(_){/* preserve the original create failure */}
      }
      await store.markOutboxAttempt(operation.operationId);const payload=error?.payload?.error||{};
      if(error?.status===409||payload?.code==='TEMPLATE_VERSION_CONFLICT'){const conflictRow={...row,conflictServer:payload.current||null,syncState:'conflict'};await store.putTemplate(conflictRow);await store.removeOutbox(operation.operationId);mergeTemplate(conflictRow);status('模板有新的服务器版本，请选择本地副本或重新编辑后保存','error');continue}
      throw error;
    }
  }
  renderTemplateOptions({preserveNameDraft:true});return true;
}
async function syncTemplates(){
  const syncNamespace=globalThis.DocxToolAccountNamespace||templateStoreApi()?.namespace?.()||'';
  if(remoteTemplatesPromise&&remoteTemplatesNamespace===syncNamespace)return remoteTemplatesPromise;
  remoteTemplatesNamespace=syncNamespace;
  remoteTemplatesPromise=(async()=>{const store=templateStoreApi();try{
    if(!store||store.namespace()!==syncNamespace)return false;
    const state=await store.getSyncState();const cursor=encodeURIComponent(state.cursor||'0');let data;
    try{data=await requestJson(`/presets/sync?scope=personal&cursor=${cursor}`)}catch(error){if(error?.status!==404)throw error;const legacy=await requestJson('/presets');data={full_sync:true,presets:legacy.presets||[],cursor:state.cursor||'0'}}
    if(store.namespace()!==syncNamespace)return false;
    if(!await applyServerTemplatePayload(data,syncNamespace)||store.namespace()!==syncNamespace)return false;await store.putSyncState({cursor:String(data.cursor||state.cursor||'0'),lastSyncAt:new Date().toISOString()});templateApiAvailable=true;renderTemplateOptions({preserveNameDraft:true});await flushTemplateOutbox(syncNamespace);return true;
  }catch(error){templateApiAvailable=false;status('模板暂时无法同步，已继续使用本地模板','');return false}finally{if(remoteTemplatesNamespace===syncNamespace){remoteTemplatesPromise=null;remoteTemplatesNamespace=''}}})();return remoteTemplatesPromise;
}
const loadRemoteTemplates=syncTemplates;
async function loadTemplateDetail(tpl){return tpl||null}
async function selectTemplate(id){const normalizedId=normalizePresetId(id);const tpl=templateStore.find(t=>t.id===normalizedId&&isVisibleTemplate(t));if(!tpl)return;currentPresetId=normalizedId;document.getElementById('settingPresetName').value=tpl.name;document.getElementById('configSource').value=tpl.remote?'database':(templateType(tpl)==='custom'?'custom':'builtin');openCurrentTemplate()}
function makeLocalTemplateId(){const uuid=globalThis.crypto?.randomUUID?.();return `custom_${uuid?uuid.replaceAll('-',''):Date.now().toString(36)+Math.random().toString(36).slice(2,10)}`}
function clearTemplateOperationError(){const errorRegion=document.getElementById('webTemplateOperationError');if(errorRegion){errorRegion.hidden=true;errorRegion.textContent=''}}
function showTemplateOperationError(operation,stage='unexpected',message=''){
  const messages={
    create:{outbox:'模板已保存在本机，但未能加入同步队列。请点击“保存设置”重试。',unexpected:'模板添加未完成，当前设置仍保留。请重试。'},
    save:{outbox:'模板已保存在本机，但同步队列写入失败。请再次点击“保存设置”重试。',unexpected:'模板保存未完成，设置草稿仍保留。请重试。'},
    reset:{unexpected:'恢复默认未完成，当前草稿仍保留。请重试。'},
    delete:{unexpected:'模板删除未完成，请重试。'}
  };
  const errorRegion=document.getElementById('webTemplateOperationError');
  if(!errorRegion)return false;
  errorRegion.textContent=message||messages[operation]?.[stage]||messages[operation]?.unexpected||'模板操作未完成，请重试。';
  errorRegion.hidden=false;
  return true;
}
async function writableTemplateStore(){
  const store=templateStoreApi();
  if(!await store.open())throw new Error(TEMPLATE_STORAGE_UNAVAILABLE);
  return store;
}
function showTemplateStorageError(operation,error){
  let message='';
  if(error?.message===TEMPLATE_STORAGE_UNAVAILABLE||error?.name==='SecurityError'){
    message='浏览器本地存储不可用，设置草稿仍保留。';
  }else if(error?.name==='QuotaExceededError'){
    message='浏览器存储空间不足，请释放空间后重试。';
  }
  showTemplateOperationError(operation,'unexpected',message);
}
function collectTemplateConfig(operation){
  try{return collectConfig()}
  catch(error){showTemplateOperationError(operation,'unexpected',error?.message);return null}
}
async function createTemplateFromName(name){
  clearTemplateOperationError();
  const cleanName=String(name||'').trim()||DEFAULT_CUSTOM_TEMPLATE_NAME;
  const base=collectTemplateConfig('create');
  if(!base)return false;
  const tpl={id:makeLocalTemplateId(),name:cleanName,type:'custom',template_type:'custom',is_system:false,is_default:false,base_preset_id:DEFAULT_PRESET_ID,description:'通过“添加模板”基于当前格式设置创建，可继续修改字体、字号、页边距等规则。',config:base,remote:false,syncState:'pending_create',version:0,baseVersion:0};
  let store;
  try{
    store=await writableTemplateStore();
    await store.putTemplate(tpl,{syncState:'pending_create',baseVersion:0});
  }catch(error){showTemplateStorageError('create',error);return false}
  mergeTemplate(tpl);currentPresetId=tpl.id;
  const nameInput=document.getElementById('settingPresetName');
  if(nameInput){nameInput.value=tpl.name;nameInput.readOnly=false}
  document.getElementById('configSource').value='custom';
  renderTemplateOptions();nameInput?.focus?.();nameInput?.select?.();
  try{await store.enqueueOutbox({entityType:'template',entityId:tpl.id,operation:'create',baseVersion:0})}catch(_){showTemplateOperationError('create','outbox');return false}
  status('已添加模板，可直接改名；联网后自动同步','done');void syncTemplates();return tpl;
}
async function createTemplateFromCurrent(){return createTemplateFromName(nextCustomTemplateName())}
async function persistCustomTemplate(tpl){
  const config=collectTemplateConfig('save');
  if(!config)return false;
  const input=document.getElementById('settingPresetName');
  let store,draft;
  try{
    draft={...tpl,name:input.value||tpl.name,config,description:'自定义模板，已保存当前格式设置。',syncState:tpl.version?'pending_update':'pending_create',baseVersion:Number(tpl.version||0)};
    store=await writableTemplateStore();
    await store.putTemplate(draft,{syncState:draft.syncState,baseVersion:draft.baseVersion});
  }catch(error){showTemplateStorageError('save',error);return false}
  mergeTemplate(draft);
  try{await store.enqueueOutbox({entityType:'template',entityId:draft.id,operation:draft.version?'update':'create',baseVersion:draft.baseVersion})}
  catch(_){renderTemplateOptions();showTemplateOperationError('save','outbox');return false}
  renderTemplateOptions();return true;
}
async function persistSystemTemplate(tpl){
  const config=collectTemplateConfig('save');
  if(!config)return false;
  let draft;
  try{
    draft={...newBuiltinSystemTemplate(),...tpl,id:DEFAULT_PRESET_ID,name:'党政机关公文格式',config,remote:false,systemOverride:true,syncState:'local_system_override',deletedAt:'',baseVersion:0};
    const store=await writableTemplateStore();
    await store.putTemplate(draft,{syncState:'local_system_override',baseVersion:0});
  }catch(error){showTemplateStorageError('save',error);return false}
  mergeTemplate(draft);
  currentPresetId=DEFAULT_PRESET_ID;
  const nameInput=document.getElementById('settingPresetName');if(nameInput){nameInput.value=draft.name;nameInput.readOnly=true}
  const source=document.getElementById('configSource');if(source)source.value='builtin';
  renderTemplateOptions();
  return true;
}
async function resetCurrentTemplate(){
  clearTemplateOperationError();
  const tpl=templateStore.find(item=>item.id===currentPresetId&&!item.deletedAt);
  if(!tpl)return false;
  if(tpl.id!==DEFAULT_PRESET_ID){
    globalThis.OfficialFormatSettings?.reset?.();
    const nameInput=document.getElementById('settingPresetName');if(nameInput){nameInput.value=tpl.name||'';nameInput.readOnly=false}
    renderTemplateOptions();
    status('已恢复系统默认格式到当前模板草稿，点击“保存设置”后生效','done');
    return true;
  }
  try{
    const store=await writableTemplateStore();
    if(!store?.removeTemplateLocal)throw new Error('TEMPLATE_LOCAL_REMOVE_UNAVAILABLE');
    await store.removeTemplateLocal(DEFAULT_PRESET_ID);
    const canonical=canonicalSystemTemplate?.config?{...canonicalSystemTemplate,systemOverride:false,syncState:'synced'}:null;
    if(canonical){
      await store.putTemplate(canonical,{syncState:'synced',baseVersion:0});
      mergeTemplate(canonical);
      applyConfigToForm(canonical.config,false);
    }else{
      globalThis.OfficialFormatSettings?.reset?.();
      const restored={...newBuiltinSystemTemplate(),config:collectConfig()};
      await store.putTemplate(restored,{syncState:'synced',baseVersion:0});
      mergeTemplate(restored);
    }
  }catch(error){showTemplateStorageError('reset',error);return false}
  currentPresetId=DEFAULT_PRESET_ID;
  const nameInput=document.getElementById('settingPresetName');if(nameInput){nameInput.value='党政机关公文格式';nameInput.readOnly=true}
  const source=document.getElementById('configSource');if(source)source.value='builtin';
  renderTemplateOptions();
  status('系统默认设置已恢复','done');
  return true;
}
async function saveCurrentTemplate(){
  clearTemplateOperationError();
  const tpl=templateStore.find(item=>item.id===currentPresetId);
  if(!tpl)return false;
  if(tpl.id===DEFAULT_PRESET_ID){
    if(!await persistSystemTemplate(tpl))return false;
    status('系统默认设置已保存到当前账号','done');
    return true;
  }
  if(!isCustomTemplate(tpl))return false;
  if(!await persistCustomTemplate(tpl))return false;
  status('当前模板已保存到本机，联网后自动同步','done');void syncTemplates();return true;
}
function confirmTemplateDeletion(name){
  const dialog=document.getElementById('templateDeleteDialog');
  if(dialog.open)return Promise.resolve(false);
  document.getElementById('templateDeleteName').textContent=name;
  dialog.showModal();
  return new Promise(resolve=>{
    dialog.addEventListener('close',()=>{
      const confirmed=dialog.returnValue==='delete';
      dialog.returnValue='';
      resolve(confirmed);
    },{once:true});
  });
}
async function deleteCurrentTemplate(){
  clearTemplateOperationError();
  const tpl=templateStore.find(item=>item.id===currentPresetId&&!item.deletedAt);
  if(!tpl||!isCustomTemplate(tpl)){showTemplateOperationError('delete','unexpected');return false}
  const store=templateStoreApi();
  const namespace=store?.namespace();
  if(!await confirmTemplateDeletion(tpl.name)||currentPresetId!==tpl.id||store?.namespace()!==namespace)return false;
  let deleted;
  try{
    const writableStore=await writableTemplateStore();
    deleted=await writableStore.deleteTemplate(tpl.id,{syncState:'pending_delete',baseVersion:Number(tpl.version||0)});
    if(!deleted)throw new Error('TEMPLATE_NOT_FOUND');
  }catch(error){showTemplateStorageError('delete',error);return false}
  const fallback=templateStore.find(item=>item.id===DEFAULT_PRESET_ID&&!item.deletedAt);
  removeTemplateFromMemory(tpl.id);
  currentPresetId=DEFAULT_PRESET_ID;
  if(fallback?.config)applyConfigToForm(fallback.config,false);
  const nameInput=document.getElementById('settingPresetName');
  if(nameInput)nameInput.value=fallback?.name||'党政机关公文格式';
  const source=document.getElementById('configSource');
  if(source)source.value='builtin';
  if(document.activeElement===document.getElementById('wpsProfileDelete'))document.getElementById('templateSelect')?.focus();
  renderTemplateOptions();
  status('模板已删除','done');
  void syncTemplates();
  return true;
}
async function saveSettings(){
  clearTemplateOperationError();
  const tpl=templateStore.find(item=>item.id===currentPresetId);
  if(tpl?.id===DEFAULT_PRESET_ID){
    if(!await persistSystemTemplate(tpl))return false;
  }else if(tpl&&isCustomTemplate(tpl)&&!await persistCustomTemplate(tpl))return false;
  renderTemplateOptions();closeSettings({saved:true});status('格式设置已保存','done');void syncTemplates();return true;
}
function beginOfficialEdit(){
  presetBeforeEditing=currentPresetId;
  return openCurrentTemplate();
}
function finishOfficialEdit(saved){
  if(!presetBeforeEditing)return;
  const previous=presetBeforeEditing;
  presetBeforeEditing='';
  if(saved)return;
  currentPresetId=templateStore.some(t=>t.id===previous&&isVisibleTemplate(t))?previous:DEFAULT_PRESET_ID;
  openCurrentTemplate();
}
function openCurrentTemplate(){
  const tpl=templateStore.find(item=>item.id===currentPresetId&&isVisibleTemplate(item));
  if(tpl?.config&&typeof applyConfigToForm==='function')applyConfigToForm(tpl.config,false);
  else if(tpl?.id===DEFAULT_PRESET_ID)globalThis.OfficialFormatSettings?.reset?.();
  const nameInput=document.getElementById('settingPresetName');
  if(nameInput&&tpl){nameInput.value=tpl.name||'';nameInput.readOnly=!isCustomTemplate(tpl)}
  renderTemplateOptions();
  return true;
}
globalThis.DocxToolOfficialSettingsWebAdapter={host:'web',editor:globalThis.OfficialFormatSettings,loadLocalTemplates,persistLocalTemplates,loadRemoteTemplates:syncTemplates,loadTemplateDetail,selectTemplate,createTemplateFromCurrent,saveCurrentTemplate,deleteCurrentTemplate,resetCurrentTemplate,saveSettings,resolveTemplateConflict,open:beginOfficialEdit,finishEdit:finishOfficialEdit,close:()=>globalThis.closeSettings?.()};
let webBound=false;
function bind(){if(webBound)return;const host=document.getElementById('officialSettingsView');if(!host)return;webBound=true;const report=operation=>_error=>showTemplateOperationError(operation);document.getElementById('templateSelect')?.addEventListener('change',e=>selectTemplate(e.target.value));host.querySelector('[data-action="create-template"]')?.addEventListener('click',()=>void createTemplateFromCurrent().catch(report('create')));document.getElementById('wpsProfileDelete')?.addEventListener('click',()=>void deleteCurrentTemplate().catch(report('delete')));host.querySelector('[data-action="reset"]')?.addEventListener('click',()=>void resetCurrentTemplate().catch(report('reset')));host.querySelectorAll('[data-action="cancel"]').forEach(button=>button.addEventListener('click',()=>globalThis.closeSettings?.()));host.querySelector('[data-action="save"]')?.addEventListener('click',()=>void saveSettings().catch(report('save')));host.querySelector('[data-action="resolve-template-server"]')?.addEventListener('click',()=>void resolveTemplateConflict(currentPresetId,'server'));host.querySelector('[data-action="resolve-template-copy"]')?.addEventListener('click',()=>void resolveTemplateConflict(currentPresetId,'copy'));const settingsModal=document.getElementById('settingsModal');if(settingsModal)settingsModal.addEventListener('click',e=>{if(e.target.id==='settingsModal')closeSettings()})}
async function initialize(){
  bind();
  await loadLocalTemplates();
  globalThis.OfficialFormatSettings?.init?.();
  officialEditorInitialized=true;
  const selected=templateStore.find(item=>item.id===currentPresetId&&isVisibleTemplate(item));
  if(selected?.config&&typeof applyConfigToForm==='function')applyConfigToForm(selected.config,false);
  renderTemplateOptions();
  void loadRemoteTemplates();
  return officialLocalTemplatesReady;
}
globalThis.DocxToolOfficialSettingsWebAdapter.initialize=initialize;
