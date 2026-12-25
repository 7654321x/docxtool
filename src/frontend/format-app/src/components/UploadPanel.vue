<script setup>
import { computed, nextTick, ref } from 'vue';
import { makeTextDocx, MAX_TEXT_CHARS, previewPlainText } from '../text-docx.js';

const props = defineProps({ state: { type: Object, required: true } });
const emit = defineEmits(['command']);
const input = ref(null);
const editor = ref(null);
const dropzone = ref(null);
const dragging = ref(false);
const inputMode = ref('paste');
const draft = ref('');
let submittedText = '';
const showPreview = ref(false);
const previewPanel = ref(null);
const previewButton = ref(null);
const editorError = ref('');

const wordCount = computed(() => draft.value.length);
const hasInput = computed(() => inputMode.value === 'paste' ? draft.value.length > 0 : !!props.state.file);
const canFormat = computed(() => !props.state.busy &&
  (inputMode.value === 'paste' ? (!!draft.value.trim() && props.state.canFormatText) : props.state.canStart));
const previewLines = computed(() => previewPlainText(draft.value));

function send(name, payload) { emit('command', { name, payload }); }

function switchMode(next) {
  if (props.state.busy || next === inputMode.value) return;
  editorError.value = '';
  showPreview.value = false;
  inputMode.value = next;
}

function chooseFile() {
  if (props.state.busy || !input.value) return;
  input.value.value = '';
  input.value.click();
}

function submitFile(file) {
  if (!file || props.state.busy) return;
  editorError.value = '';
  send('select-file', file);
}

function onDrop(event) {
  dragging.value = false;
  submitFile(event.dataTransfer?.files?.[0]);
}

async function start() {
  if (!canFormat.value) return;
  editorError.value = '';
  if (inputMode.value === 'upload') {
    send('start-format');
  } else {
    try {
      const file = makeTextDocx(draft.value, { maxSizeMb: props.state.maxUploadSizeMb });
      submittedText = draft.value;
      send('start-text-format', file);
    } catch (error) {
      editorError.value = error?.message || '文字生成 Word 失败，请检查输入内容';
      return;
    }
  }
  showPreview.value = false;
  await nextTick();
  document.getElementById('formatTaskStatus')?.focus();
}

function clearInput() {
  if (props.state.busy) return;
  editorError.value = '';
  showPreview.value = false;
  if (inputMode.value === 'paste') {
    draft.value = '';
    editor.value?.focus();
  } else {
    if (input.value) input.value.value = '';
    send('reset-upload');
    dropzone.value?.focus();
  }
}

function startNext() {
  // 只清掉已提交的原稿，不丢弃用户在下载结束后新输入的内容。
  if (draft.value === submittedText) draft.value = '';
  submittedText = '';
  editorError.value = '';
  showPreview.value = false;
  if (input.value) input.value.value = '';
  (inputMode.value === 'paste' ? editor : dropzone).value?.focus();
}
defineExpose({ startNext });

async function togglePreview() {
  showPreview.value = !showPreview.value;
  if (showPreview.value) {
    await nextTick();
    previewPanel.value?.focus();
  }
}

function closePreview() {
  showPreview.value = false;
  previewButton.value?.focus();
}
</script>

<template>
  <section class="format-upload-section" id="upload" aria-label="文档内容">
    <div class="format-input-header">
      <div class="format-input-tabs" role="group" aria-label="内容输入方式">
        <button type="button" :aria-pressed="inputMode === 'paste'"
          :class="{ active: inputMode === 'paste' }" :disabled="state.busy"
          @click="switchMode('paste')">粘贴文字</button>
        <button type="button" :aria-pressed="inputMode === 'upload'"
          :class="{ active: inputMode === 'upload' }" :disabled="state.busy"
          @click="switchMode('upload')">上传 Word</button>
      </div>
      <button type="button" class="format-clear" :disabled="state.busy || !hasInput"
        @click="clearInput">清空内容</button>
    </div>

    <template v-if="inputMode === 'paste'">
      <label class="format-vue-sr-only" for="pasteDocumentText">输入需要排版的文字</label>
      <textarea id="pasteDocumentText" ref="editor" v-model="draft" class="format-text-editor"
        :disabled="state.busy" :maxlength="MAX_TEXT_CHARS" spellcheck="false"
        placeholder="输入或粘贴需要排版的文字…&#10;&#10;例如：关于开展有关工作的通知"
        aria-describedby="formatTextHint" />
      <div id="formatTextHint" class="format-input-info">
        <span>{{ wordCount.toLocaleString() }} 字符</span>
        <span>请勿提交涉密内容</span>
      </div>
      <div v-if="state.selectedTypeId === 'paper'" class="format-editor-tip">
        纯文本论文仅保留段落和文字；公式、图表、封面等复杂结构请使用「上传 Word」。<span v-if="!state.canFormatText"> 请选择论文模板或等待模板加载完成。</span>
      </div>
    </template>
    <template v-else>
      <div ref="dropzone" class="dropzone" :class="{ drag: dragging, 'has-file': !!state.file }"
        role="button" tabindex="0" :aria-disabled="state.busy" aria-label="上传 Word 文档"
        @click="chooseFile" @keydown.enter.prevent="chooseFile" @keydown.space.prevent="chooseFile"
        @dragover.prevent="dragging = true" @dragleave="dragging = false" @drop.prevent="onDrop">
        <div class="upload-icon" aria-hidden="true">↥</div>
        <h3>{{ state.dropTitle }}</h3>
        <p>{{ state.dropDescription }}</p>
        <div class="upload-hint">
          <span class="pill">仅 .docx</span>
          <span class="pill">≤ {{ state.maxUploadSizeMb }} MB</span>
          <span class="pill">请勿上传涉密文件</span>
        </div>
        <input ref="input" class="format-vue-file-input" type="file" accept=".docx"
          tabindex="-1" aria-hidden="true" @change="submitFile($event.target.files?.[0])">
      </div>
      <div v-if="state.file" class="meta-info">{{ state.file.label }}</div>
    </template>

    <p v-if="editorError" class="format-editor-error" role="alert">{{ editorError }}</p>

    <Teleport to="#formatActionsHost">
      <div class="format-vue-primary-actions">
        <button type="button" class="btn btn-secondary" :disabled="!state.canOpenSettings || state.busy"
          @click="send('open-settings')">⚙ 格式设置</button>
        <button ref="previewButton" type="button" class="btn btn-secondary"
          :disabled="state.busy || inputMode !== 'paste' || (!showPreview && !draft.trim())"
          :aria-expanded="showPreview" aria-controls="formatLocalPreview"
          @click="togglePreview">{{ showPreview ? '关闭预览' : '内容预览' }}</button>
        <button type="button" class="btn btn-primary" :disabled="!canFormat"
          @click="start">{{ state.busy ? '正在处理…' : '开始排版并下载 DOCX' }}</button>
      </div>
      <section v-show="showPreview" id="formatLocalPreview" ref="previewPanel"
        class="format-local-preview" tabindex="-1" aria-labelledby="formatPreviewTitle"
        @keydown.esc.stop="closePreview">
        <template v-if="showPreview">
          <header class="format-preview-heading">
            <h2 id="formatPreviewTitle">内容预览</h2>
            <small>仅展示输入段落，正式识别以排版结果为准</small>
          </header>
          <div v-for="(line, index) in previewLines" :key="index" class="format-preview-line">
            {{ line || '　' }}
          </div>
          <p v-if="draft.split('\n').length > 160" class="format-preview-truncated">只显示前 160 行</p>
        </template>
      </section>
    </Teleport>
  </section>
</template>
