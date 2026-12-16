<!--
  UiSegmentedControl — compact segmented choice control for status filters
  and short mode toggles. Sunken rail with a raised "pill" for the active
  segment.
-->
<script setup lang="ts">
import { hasIcon } from './icons'
import UiIcon from './UiIcon.vue'

export interface UiSegmentedOption {
  key: string | number
  label: string
  icon?: string
  disabled?: boolean
}

withDefaults(
  defineProps<{
    modelValue: string | number
    options: UiSegmentedOption[]
    label: string
    size?: 'sm' | 'md'
  }>(),
  {
    size: 'sm',
  },
)

const emit = defineEmits<{
  (e: 'update:modelValue', value: string | number): void
  (e: 'select', value: string | number): void
}>()

function selectOption(value: string | number): void {
  emit('update:modelValue', value)
  emit('select', value)
}
</script>

<template>
  <div
    role="tablist"
    :aria-label="label"
    class="ui-segmented-control inline-flex flex-wrap items-center max-w-full gap-0.5 rounded-[32px] bg-bg-sunken p-[3px]"
  >
    <button
      v-for="option in options"
      :key="option.key"
      type="button"
      role="tab"
      :aria-selected="modelValue === option.key"
      :disabled="option.disabled"
      :class="[
        'focus-ring inline-flex items-center gap-1.5 rounded-full font-[520] transition-colors duration-fast ease-standard disabled:cursor-not-allowed',
        size === 'sm' ? 'min-h-[30px] px-2.5 text-sm' : 'min-h-[34px] px-3 text-sm',
        modelValue === option.key
          ? ['bg-bg-surface', option.disabled ? 'text-fg-disabled' : 'text-fg-strong']
          : option.disabled
            ? 'text-fg-disabled'
            : 'text-fg-muted hover:text-fg-default hover:bg-bg-surface-alt',
      ]"
      @click="selectOption(option.key)"
    >
      <UiIcon
        v-if="hasIcon(option.icon)"
        :name="option.icon"
        class="ui-segmented-control__icon"
      />
      <span>{{ option.label }}</span>
    </button>
  </div>
</template>

<style scoped>
.ui-segmented-control__icon {
  width: 1.07em;
  height: 1.07em;
  flex: none;
  stroke-width: 1.8;
}
@media (max-width: 740px), (pointer: coarse) {
  .ui-segmented-control button { min-height: 36px; }
}
</style>
