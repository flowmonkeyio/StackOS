<!--
  UiSwitch — boolean toggle. Use only when state takes effect immediately
  (e.g. enable/disable a feature). Otherwise prefer UiCheckbox.
-->
<script setup lang="ts">
import { computed } from 'vue'

export interface UiSwitchProps {
  modelValue?: boolean
  disabled?: boolean
  size?: 'sm' | 'md'
  id?: string
  ariaLabel?: string
  ariaLabelledby?: string
}

const props = withDefaults(defineProps<UiSwitchProps>(), {
  size: 'md',
  id: undefined,
  ariaLabel: undefined,
  ariaLabelledby: undefined,
})

const emit = defineEmits<{
  (e: 'update:modelValue', value: boolean): void
  (e: 'change', value: boolean): void
}>()

const dims = computed(() =>
  props.size === 'sm'
    ? { track: 'w-8 h-[18px]', thumb: 'w-3.5 h-3.5', translate: 'translate-x-3' }
    : { track: 'w-[34px] h-5', thumb: 'w-3.5 h-3.5', translate: 'translate-x-3.5' },
)

const trackStateClass = computed(() => {
  return [
    props.modelValue ? 'bg-fg-link' : 'bg-fg-subtle',
    props.disabled && 'cursor-not-allowed opacity-55',
  ]
})

function toggle() {
  if (props.disabled) return
  emit('update:modelValue', !props.modelValue)
  emit('change', !props.modelValue)
}
</script>

<template>
  <button
    :id="id"
    type="button"
    role="switch"
    :aria-checked="!!modelValue"
    :aria-label="ariaLabel"
    :aria-labelledby="ariaLabelledby"
    :disabled="disabled"
    :class="[
      'ui-switch focus-ring inline-flex shrink-0 items-center rounded-full transition-colors duration-fast ease-standard',
      dims.track,
      trackStateClass,
    ]"
    @click="toggle"
  >
    <span
      aria-hidden="true"
      :class="[
        'ui-switch__thumb pointer-events-none ml-[3px] inline-block rounded-full bg-bg-surface transition-transform duration-fast ease-standard',
        dims.thumb,
        modelValue ? dims.translate : 'translate-x-0',
      ]"
    />
  </button>
</template>

<style scoped>
.ui-switch {
  position: relative;
}
.ui-switch::before {
  content: '';
  position: absolute;
  inset: -4px;
}
</style>
