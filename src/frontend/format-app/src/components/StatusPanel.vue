<script setup>
import TaskProgress from './TaskProgress.vue';

defineProps({
  state: { type: Object, required: true },
});
const emit = defineEmits(['command']);

function send(name, payload) {
  emit('command', { name, payload });
}
</script>

<template>
  <div class="format-status-stack">
    <section id="formatTaskStatus" class="format-sidebar-card format-status-card" tabindex="-1" aria-labelledby="formatTaskStatusTitle">
      <div class="format-sidebar-card-head">
        <span class="format-sidebar-icon" aria-hidden="true">
          <svg viewBox="0 0 24 24" fill="none"><circle cx="12" cy="12" r="8.5"/><path d="M12 7.5v5l3.5 2"/></svg>
        </span>
        <h2 id="formatTaskStatusTitle">处理进度</h2>
      </div>

      <TaskProgress :progress="state.progress" :suppress-completed-message="state.result.visible && state.progress.phase === 'completed'" />

      <button v-if="state.result.retryDownload && state.progress.phase === 'failed'"
        class="btn btn-small btn-primary" type="button" :disabled="state.busy"
        @click="send('redownload')">重试下载</button>
      <div v-if="state.result.visible && state.progress.phase === 'completed'" class="format-completion-inline" role="status" aria-live="polite">
        <div class="format-completion-heading">
          <span class="format-completion-icon" aria-hidden="true">
            <svg viewBox="0 0 24 24" fill="none"><path d="m5 12 4.5 4.5L19 7"/></svg>
          </span>
          <div class="format-completion-copy">
            <strong>排版完成</strong>
            <span>文件已自动下载</span>
          </div>
        </div>
        <div class="format-action-row">
          <button class="btn btn-small btn-primary" type="button" @click="send('redownload')">重新下载</button>
          <button class="btn btn-small btn-secondary" type="button" @click="send('reset-upload')">处理下一个</button>
        </div>
      </div>
    </section>
  </div>
</template>
