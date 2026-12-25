<script setup>
const props = defineProps({
  progress: { type: Object, required: true },
  suppressCompletedMessage: { type: Boolean, default: false },
});

const shortLabels = ['上传', '识别', '排版', '下载'];

const phaseStep = {
  idle: 0,
  uploading: 1,
  queued: 2,
  processing: 3,
  exporting: 4,
  completed: 4,
  failed: 0,
};

function stepClass(index) {
  const active = Math.max(1, Number(props.progress.activeStep || phaseStep[props.progress.phase] || 0));
  return {
    active: index === active,
    done: index < active,
  };
}
</script>

<template>
  <div class="progress-area">
    <ol class="stepper" aria-label="排版处理进度">
      <li
        v-for="(label, idx) in progress.stepLabels"
        :key="label + idx"
        class="mini-step"
        :class="stepClass(idx + 1)"
        :aria-label="`${idx + 1}. ${label}`"
      >
        <i aria-hidden="true">{{ idx + 1 }}</i><span aria-hidden="true">{{ shortLabels[idx] }}</span>
      </li>
    </ol>
    <div v-if="progress.message && !(suppressCompletedMessage && progress.phase === 'completed')" class="status-msg" :class="progress.kind" aria-live="polite">{{ progress.message }}</div>
  </div>
</template>
