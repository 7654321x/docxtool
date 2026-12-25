// @vitest-environment node
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { runInContext } from 'node:vm';
import { JSDOM } from 'jsdom';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

// Exercise the shipped Web entry and its Vue bridge without a running server.
const read = path => readFileSync(resolve(import.meta.dirname, '../../site', path), 'utf8');
let win;
const get = id => win.document.getElementById(id);
const start = () => win.document.querySelector('#formatActionsHost .btn-primary');
const typeText = value => {
  const input = get('pasteDocumentText');
  input.value = value;
  input.dispatchEvent(new win.Event('input', { bubbles: true }));
};
const json = value => ({ ok: true, status: 200, json: async () => value });

beforeEach(async () => {
  const dom = new JSDOM(read('format.html'), {
    url: 'https://example.invalid/format?type=paper', runScripts: 'outside-only', pretendToBeVisual: true,
  });
  win = dom.window;
  Object.assign(win, { TextEncoder, TextDecoder, structuredClone, requestIdleCallback() {} });
  win.fetch = async url => json(url.endsWith('/paper/templates')
    ? { templates: [{ id: 'xizheng', name: '论文模板' }] }
    : { data: {}, changes: [] });
  const run = file => runInContext(read('assets/' + file), dom.getInternalVMContext(), { filename: file });
  const append = win.document.head.appendChild.bind(win.document.head);
  win.document.head.appendChild = el => {
    append(el);
    if (el.src) run(el.src.split('/assets/')[1].split('?')[0]);
    el.onload?.();
    return el;
  };
  ['template-store.js', 'format-vue.js', 'format.js'].forEach(run);
  await vi.waitFor(() => expect(get('paperRuleTemplateSelect')?.value).toBe('xizheng'));
});
afterEach(() => win.close());

it('enables the first paper template, caps download retries and uses the same result without uploading again', async () => {
  typeText('本地合成文稿');
  await vi.waitFor(() => expect(start().disabled).toBe(false));
  win.document.querySelector('[data-format-type="official"]').click();
  await vi.waitFor(() => expect(start().disabled).toBe(false));
  const requests = { upload: 0, status: 0, download: 0 };
  const taskId = '5043ee4c-5092-4293-a7f9-b567635dae63';
  const fetch = win.fetch;
  win.fetch = async (url, options) => {
    if (url.endsWith('/upload')) {
      requests.upload++;
      return json({ task_id: taskId, status: 'queued' });
    }
    if (url.includes('/status/' + taskId)) {
      requests.status++;
      return json({ status: requests.status > 1 ? 'failed' : 'done' });
    }
    if (url.endsWith('/download/' + taskId)) {
      if (++requests.download <= 3) throw new TypeError('connection reset');
      return {
        ok: true, headers: { get: () => 'application/vnd.openxmlformats-officedocument.wordprocessingml.document' },
        blob: async () => new win.Blob(['sample']),
      };
    }
    return fetch(url, options);
  };
  const timer = win.setTimeout.bind(win);
  win.setTimeout = callback => timer(callback, 0);
  win.URL.createObjectURL = () => 'blob:test';
  win.URL.revokeObjectURL = vi.fn();
  win.HTMLAnchorElement.prototype.click = vi.fn();
  const action = label => [...get('formatStatusApp').querySelectorAll('button')].find(b => b.textContent === label);
  start().click();
  await vi.waitFor(() => expect(action('重试下载')?.disabled).toBe(false));
  expect(requests).toEqual({ upload: 1, status: 1, download: 3 });
  action('重试下载').click();
  await vi.waitFor(() => expect(action('处理下一个')).toBeDefined());
  expect(requests).toEqual({ upload: 1, status: 1, download: 4 });
  action('处理下一个').click();
  await vi.waitFor(() => expect(get('pasteDocumentText').value).toBe(''));
  expect(win.URL.revokeObjectURL).toHaveBeenCalledWith('blob:test');
});

it('keeps custom values on selection and restores the system template after cancelling or switching', async () => {
  win.document.querySelector('[data-format-type="official"]').click();
  const paperSummary = win.paperRuleSummary({ font_size_pt: 13.5 });
  await win.ensureOfficialSettingsReady();
  expect(win.paperRuleSummary({ font_size_pt: 13.5 })).toEqual(paperSummary);
  const editor = win.DocxToolOfficialSettingsWebAdapter;
  const template = win.safeCollectConfig();
  const original = template.page.margin_top_cm;
  const custom = {
    margin_top_cm: 2.54, lines_per_page: 17, chars_per_line: 43, space_before_line: 1.25,
    line_spacing_pt: 27.5, width_cm: 19.5, height_cm: 25.5,
  };
  Object.assign(template.page, custom, { line_spacing: 31 });
  template.page_number.font_size_pt = 13.5;
  await win.DocxToolTemplateStore.putTemplate({
    id: 'custom_probe', name: '自选参数', type: 'custom', template_type: 'custom',
    config: template, version: 1, visibility: 'private', syncState: 'synced',
  });
  await editor.loadLocalTemplates();
  await editor.selectTemplate('custom_probe');
  expect(win.safeCollectConfig().page).toMatchObject(custom);
  expect(win.safeCollectConfig().page_number.font_size_pt).toBe(13.5);
  editor.open();
  get('marginTop').value = '2.1cm';
  editor.finishEdit(false);
  expect(win.safeCollectConfig().page).toMatchObject(custom);
  await editor.selectTemplate('official_document');
  expect(win.safeCollectConfig().page.margin_top_cm).toBe(original);
});
