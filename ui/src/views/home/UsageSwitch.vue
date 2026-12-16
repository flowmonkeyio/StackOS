<script setup lang="ts" generic="T extends string">
import { UiButton, UiButtonGroup } from '@/components/ui'

defineProps<{ label: string; value: T; options: ReadonlyArray<{ key: T; label: string }> }>()
defineEmits<{ change: [choice: T] }>()
</script>

<template>
  <UiButtonGroup
    :aria-label="label"
    :attached="false"
    class="usage-switch"
  >
    <UiButton
      v-for="option in options"
      :key="option.key"
      :variant="value === option.key ? 'primary' : 'ghost'"
      :aria-pressed="value === option.key"
      size="sm"
      @click="$emit('change', option.key)"
    >
      {{ option.label }}
    </UiButton>
  </UiButtonGroup>
</template>

<style scoped>
.usage-switch { padding: 4px; gap: 1px; background: var(--soft); border-radius: var(--radius-full); }
.usage-switch button { min-width: 0; min-height: 31px; font-weight: 460; line-height: 1.45; font-size: 12.5px; padding: 6px 12px; color: var(--muted); }
.usage-switch button[aria-pressed=true] { background: var(--active-ink); color: var(--nav-ink); }
@media (max-width: 1530px) {
  .usage-switch button { padding-inline: 10px; font-size: 12px; }
}
@media (max-width: 1310px) {
  .usage-switch button { padding-inline: 8px; }
}
@media (max-width: 760px), (pointer: coarse) {
  .usage-switch button { min-height: 36px; font-size: 11px; }
}
</style>
