import { beforeEach, describe, expect, it } from 'vitest';
import { nextTick } from 'vue';
import { mount } from '@vue/test-utils';
import App from './App.vue';
import { publish, registerCommands, resetForTest } from './bridge.js';

const types = [
  { id: 'official', name: '公文排版', icon: '公' },
  { id: 'paper', name: '论文排版', icon: '论' },
];

function mountReady(patch = {}) {
  publish({ ready: true, types, selectedTypeId: 'official', canOpenSettings: true, ...patch });
  return mount(App);
}

describe('full-width online formatting tool', () => {
  beforeEach(() => {
    resetForTest();
    document.body.innerHTML = '<div id="formatActionsHost"></div><div id="formatStatusApp"></div>';
  });

  it('switches official/paper format without a sidebar or marketing hero', async () => {
    const calls = [];
    registerCommands({ 'select-type': value => calls.push(value) });
    const wrapper = mountReady();

    expect(wrapper.findAll('.format-type-tab')).toHaveLength(2);
    expect(wrapper.get('[data-format-type="official"]').attributes('aria-pressed')).toBe('true');
    expect(wrapper.get('.format-text-editor').exists()).toBe(true);
    expect(wrapper.find('.format-type-card').exists()).toBe(false);
    await wrapper.get('[data-format-type="paper"]').trigger('click');
    expect(calls).toEqual(['paper']);
    wrapper.unmount();
  });

  it('keeps paste text in memory and generates a DOCX for the existing upload controller', async () => {
    const files = [];
    registerCommands({
      'start-text-format': file => files.push(file),
      'open-settings': () => files.push('settings'),
    });
    const wrapper = mountReady();
    const textarea = wrapper.get('#pasteDocumentText');
    await textarea.setValue('关于开展工作的通知\n各单位：\n一、具体安排');

    const buttons = Array.from(document.querySelectorAll('#formatActionsHost button'));
    expect(buttons).toHaveLength(3);
    expect(buttons[2].disabled).toBe(false);
    buttons[0].click();
    buttons[2].click();

    expect(files[0]).toBe('settings');
    expect(files[1]).toBeInstanceOf(File);
    expect(files[1].name).toBe('粘贴文稿.docx');
    expect(files[1].size).toBeGreaterThan(200);
    expect(wrapper.text()).toContain('21 字符');
    wrapper.unmount();
  });

  it('switches to Word upload and forwards selected files unchanged', async () => {
    const calls = [];
    registerCommands({
      'select-file': file => calls.push(['select-file', file]),
      'start-format': () => calls.push(['start-format']),
    });
    const wrapper = mountReady();
    await wrapper.findAll('.format-input-tabs button')[1].trigger('click');
    expect(wrapper.find('#pasteDocumentText').exists()).toBe(false);
    expect(wrapper.get('.dropzone').attributes('aria-label')).toBe('上传 Word 文档');

    const file = new File(['docx'], '报告.docx', { type: 'application/vnd.openxmlformats-officedocument.wordprocessingml.document' });
    const picker = wrapper.get('.format-vue-file-input');
    Object.defineProperty(picker.element, 'files', { configurable: true, value: [file] });
    await picker.trigger('change');
    expect(calls).toEqual([['select-file', file]]);
    publish({ canStart: true, file: { label: '报告.docx' } });
    await nextTick();
    document.querySelectorAll('#formatActionsHost button')[2].click();
    expect(calls[1]).toEqual(['start-format']);
    wrapper.unmount();
  });

  it('disables input and actions while processing, and preserves completion tools', async () => {
    const calls = [];
    registerCommands({
      redownload: () => calls.push('redownload'),
      'reset-upload': () => calls.push('reset-upload'),
    });
    const wrapper = mountReady({
      busy: true, canStart: true,
      progress: { visible: true, phase: 'processing', message: '正在应用公文格式', activeStep: 3 },
    });
    expect(wrapper.get('.format-text-editor').attributes('disabled')).toBeDefined();
    expect(Array.from(document.querySelectorAll('#formatActionsHost button')).every(button => button.disabled)).toBe(true);
    let statusHost = document.getElementById('formatStatusApp');
    expect(statusHost.querySelectorAll('.mini-step')).toHaveLength(4);

    publish({ busy: false, progress: { visible: true, phase: 'completed', kind: 'done', activeStep: 4 }, result: { visible: true } });
    await nextTick();
    statusHost = document.getElementById('formatStatusApp');
    expect(statusHost.querySelector('.format-completion-inline')).not.toBeNull();
    const actions = statusHost.querySelectorAll('.format-completion-inline .format-action-row button');
    actions[0].click();
    actions[1].click();
    expect(calls).toEqual(['redownload', 'reset-upload']);
    wrapper.unmount();
  });

  it('waits for a valid paper template before allowing pasted-text formatting', async () => {
    const wrapper = mountReady({ selectedTypeId: 'paper', canFormatText: false });
    await wrapper.get('#pasteDocumentText').setValue('论文正文内容');
    expect(wrapper.text()).toContain('请选择论文模板或等待模板加载完成');
    let primary = document.querySelector('#formatActionsHost .btn-primary');
    expect(primary.disabled).toBe(true);
    publish({ canFormatText: true });
    await nextTick();
    primary = document.querySelector('#formatActionsHost .btn-primary');
    expect(primary.disabled).toBe(false);
    wrapper.unmount();
  });

  it('previews content locally without treating it as final server recognition', async () => {
    const wrapper = mountReady();
    await wrapper.get('#pasteDocumentText').setValue('主标题\n正文段落');
    const button = document.querySelector('[aria-controls="formatLocalPreview"]');
    const preview = document.getElementById('formatLocalPreview');
    expect(preview.style.display).toBe('none');
    button.click();
    await nextTick();
    expect(preview.textContent).toContain('主标题');
    expect(preview.textContent).toContain('正式识别以排版结果为准');
    expect(button.getAttribute('aria-expanded')).toBe('true');
    expect(document.activeElement).toBe(preview);
    preview.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
    await nextTick();
    expect(preview.style.display).toBe('none');
    expect(document.activeElement).toBe(button);
    wrapper.unmount();
  });
});
