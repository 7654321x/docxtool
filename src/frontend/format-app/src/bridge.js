import { reactive } from 'vue';

const initialState = () => ({
  ready: false,
  types: [],
  selectedTypeId: 'official',
  selectedTypeName: '公文排版',
  selectedTypeTag: '正式文件',
  dropTitle: '拖拽 Word 到这里',
  dropDescription: '或点击选择本地 .docx 文件，确认设置后开始排版。',
  maxUploadSizeMb: 10,
  file: null,
  busy: false,
  canStart: false,
  canFormatText: true,
  canOpenSettings: true,
  progress: {
    visible: false,
    phase: 'idle',
    message: '',
    kind: '',
    activeStep: 0,
    stepLabels: ['上传文件', '读取文档结构', '应用当前格式', '生成下载文件'],
  },
  result: {
    visible: false,
    downloadName: '',
    retryDownload: false,
  },
});

export const state = reactive(initialState());

const handlers = new Map();

function assignPatch(target, patch) {
  for (const [key, value] of Object.entries(patch || {})) {
    if (
      value &&
      typeof value === 'object' &&
      !Array.isArray(value) &&
      target[key] &&
      typeof target[key] === 'object' &&
      !Array.isArray(target[key])
    ) {
      assignPatch(target[key], value);
    } else {
      target[key] = value;
    }
  }
}

export function publish(patch) {
  assignPatch(state, patch);
}

export function registerCommands(commands) {
  for (const [name, handler] of Object.entries(commands || {})) {
    if (typeof handler === 'function') handlers.set(name, handler);
  }
}

export function command(name, payload) {
  const handler = handlers.get(name);
  if (!handler) return undefined;
  return handler(payload);
}

export function resetForTest() {
  const fresh = initialState();
  for (const key of Object.keys(state)) delete state[key];
  assignPatch(state, fresh);
  handlers.clear();
}

export const bridge = { state, publish, registerCommands, command };

if (typeof globalThis !== 'undefined') {
  globalThis.DocxToolFormatShell = bridge;
  if (
    typeof globalThis.dispatchEvent === 'function' &&
    typeof globalThis.CustomEvent === 'function'
  ) {
    globalThis.dispatchEvent(new globalThis.CustomEvent('docxtool:format-shell-ready'));
  }
}
