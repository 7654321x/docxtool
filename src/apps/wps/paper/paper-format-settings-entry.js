(function () {
  "use strict";
  const dialog = window.DocxToolPaperSettingsDialog;
  if (!dialog || typeof dialog.initialize !== "function") throw new Error("WPS_PAPER_SETTINGS_MODULE_MISSING");
  const mount = document.getElementById("paperSettingsMount");
  const ready = mount ? fetch("./paper-format-settings-ui.html", {cache: "no-store"}).then((response) => {
    if (!response.ok) throw new Error("WPS_PAPER_MARKUP_LOAD_FAILED");
    return response.text();
  }).then((markup) => {
    mount.innerHTML = markup;
    const slot = document.createElement("section");
    slot.id = "paperHostLifecycle";
    slot.innerHTML = '<header class="dialog-header wps-only"><div><h1>论文格式设置</h1><p class="dialog-subtitle">模板按当前身份保存在本机；“设为当前模板”仅切换以后使用的模板，不会立即排版文档。</p></div><button id="dialog_close" class="icon-button" type="button" aria-label="关闭论文格式设置">×</button></header><div class="paper-lifecycle-toolbar"><label>当前模板<select id="paper_profile_select"></select></label><input id="paper_profile_name" placeholder="保存时填写自定义模板名称"><button id="paper_profile_new" type="button">新建</button><button id="paper_profile_delete" type="button">删除</button><button id="paper_profile_activate" type="button">设为当前模板</button><button id="paper_settings_save" type="button">保存</button><button id="paper_settings_save_apply" type="button">保存并设为当前模板</button><button id="paper_profile_default" type="button">恢复默认值（需保存）</button><button id="paper_settings_cancel" type="button">取消</button><p id="paper_dialog_error"></p></div>';
    mount.prepend(slot);
    document.getElementById("dialog_close")?.addEventListener("click", () => {
      dialog.closeWindow();
    });
    document.getElementById("paper_profile_select")?.addEventListener("change", (e) => {
      void dialog.selectProfile(e.target.value).catch(dialog.showFailure);
    });
    document.getElementById("paper_profile_new")?.addEventListener("click", () => {
      void dialog.newProfile().catch(dialog.showFailure);
    });
    document.getElementById("paper_profile_delete")?.addEventListener("click", () => {
      void dialog.deleteProfile().catch(dialog.showFailure);
    });
    document.getElementById("paper_profile_activate")?.addEventListener("click", () => {
      void dialog.activateProfile().catch(dialog.showFailure);
    });
    document.getElementById("paper_settings_save")?.addEventListener("click", () => {
      void dialog.saveProfile().catch(dialog.showFailure);
    });
    document.getElementById("paper_settings_save_apply")?.addEventListener("click", () => {
      void dialog.saveAndApply().catch(dialog.showFailure);
    });
    document.getElementById("paper_profile_default")?.addEventListener("click", () => {
      void dialog.restoreDefault().catch(dialog.showFailure);
    });
    document.getElementById("paper_settings_cancel")?.addEventListener("click", () => {
      dialog.closeWindow();
    });
  }) : Promise.resolve();
  void ready.then(() => dialog.initialize()).catch((error) => {
    dialog.showFailure(error);
  });
}());
