<script setup>
defineProps({
  types: { type: Array, default: () => [] },
  selectedId: { type: String, default: 'official' },
  busy: { type: Boolean, default: false },
});
defineEmits(['select']);
</script>

<template>
  <div class="format-type-panel" role="group" aria-label="排版类型">
    <div class="format-type-grid">
      <span v-if="!types.length" class="format-type-state">正在加载排版类型…</span>
      <button
        v-for="type in types"
        :key="type.id"
        type="button"
        class="format-type-tab"
        :class="{ active: type.id === selectedId }"
        :data-format-type="type.id"
        :aria-pressed="type.id === selectedId"
        :disabled="busy"
        @click="$emit('select', type.id)"
      >
        <span class="format-type-tab-icon" aria-hidden="true">{{ type.icon || '文' }}</span>
        {{ type.name }}
      </button>
    </div>
  </div>
</template>
