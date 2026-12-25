/* WPS Official bootstrap: mount the WPS-owned markup before initializing its adapter. */
(function(){"use strict";
  const startedAt=Date.now();const mount=document.getElementById("officialSettingsMount");let stage="official.bootstrap.start";
  function step(event,message,fields){console.info("【公文设置】"+message+" | "+event,fields||{});}
  const stageLabels={"official.bootstrap.start":"启动公文设置窗口","official.markup.fetch.start":"读取格式设置界面","official.markup.fetch.completed":"界面请求已完成","official.markup.mount.completed":"格式设置界面已挂载","official.adapter.initialize.start":"正在初始化设置适配器","official.adapter.initialize.completed":"格式设置适配器初始化完成"};
  step(stage,stageLabels[stage]);
  function timedFetch(url,options,code){const controller=typeof AbortController==="function"?new AbortController():null;let timer;return Promise.race([fetch(url,{...(options||{}),signal:controller?.signal}),new Promise((_,reject)=>{timer=setTimeout(()=>{controller?.abort();reject(new Error(code));},8000);})]).finally(()=>clearTimeout(timer));}
  function fail(error){const reason=error instanceof TypeError?"当前界面请求未能完成；请检查服务响应和网络状态":error?.name==="AbortError"?"当前界面请求被中止；请核对超时和取消状态":"当前步骤未完成；检查相邻请求状态和适配器初始化日志";const code=typeof error?.message==="string" && /^WPS_[A-Z0-9_]{2,96}$/.test(error.message)?error.message:"WPS_OFFICIAL_BOOTSTRAP_FAILED";console.error("【公文设置】"+(stageLabels[stage]||"公文设置初始化")+"失败；"+reason+" | official.bootstrap.failed",{stage,error_code:code,error_type:error?.name||"Error",duration_ms:Date.now()-startedAt});const message=document.createElement("p");message.textContent="公文格式设置暂时无法完成，请关闭后重试。";const close=document.createElement("button");close.type="button";close.textContent="关闭";close.addEventListener("click",()=>{step("official.bootstrap.error.closed","用户关闭初始化失败的设置窗口");window.close();});mount?.replaceChildren(message,close);}
  if(!mount){fail(new Error("WPS_OFFICIAL_MOUNT_MISSING"));return;}
  stage="official.markup.fetch.start";step(stage,stageLabels[stage]);
  timedFetch("./official-format-settings-ui.html",{cache:"no-store"},"WPS_OFFICIAL_MARKUP_LOAD_TIMEOUT")
    .then(response=>{step("official.markup.fetch.response","设置界面请求已收到响应",{http_status:response.status});if(!response.ok)throw new Error("WPS_OFFICIAL_MARKUP_LOAD_FAILED");stage="official.markup.fetch.completed";step(stage,stageLabels[stage]);return response.text();})
    .then(markup=>{mount.innerHTML=markup;stage="official.markup.mount.completed";step(stage,stageLabels[stage]);stage="official.adapter.initialize.start";step(stage,stageLabels[stage]);const root=typeof globalThis!=="undefined"?globalThis:(typeof window!=="undefined"?window:this);if(!root.DocxToolOfficialSettingsWpsAdapter?.initialize)throw new Error("WPS_OFFICIAL_ADAPTER_MISSING");return root.DocxToolOfficialSettingsWpsAdapter.initialize();})
    .then(()=>{stage="official.adapter.initialize.completed";step(stage,stageLabels[stage],{duration_ms:Date.now()-startedAt});}).catch(fail);
}());
