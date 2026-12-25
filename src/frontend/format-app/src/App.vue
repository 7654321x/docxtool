<script setup>
import { ref } from 'vue';
import { state, command } from './bridge.js';
import FormatTypeSelector from './components/FormatTypeSelector.vue';
import StatusPanel from './components/StatusPanel.vue';
import UploadPanel from './components/UploadPanel.vue';
const uploadPanel = ref(null);
function handleStatusCommand({ name, payload }) {
  if (name === 'reset-upload') uploadPanel.value?.startNext();
  command(name, payload);
}
</script>

<template>
  <template v-if="state.ready">
    <FormatTypeSelector
      :types="state.types"
      :selected-id="state.selectedTypeId"
      :busy="state.busy"
      @select="command('select-type', $event)"
    />
    <UploadPanel ref="uploadPanel" :state="state" @command="({ name, payload }) => command(name, payload)" />
    <Teleport to="#formatStatusApp">
      <StatusPanel v-if="state.progress.visible || state.result.visible" :state="state" @command="handleStatusCommand" />
    </Teleport>
  </template>
  <div v-else class="format-vue-loading" role="status">正在加载在线排版工作区…</div>
</template>
