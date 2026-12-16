<!--
  UiInput — text-like input. Use inside UiFormField for label/error/help.
  Supports size, prefix/suffix slots, invalid/disabled/readonly states.
-->
<script setup lang="ts">
import { computed, inject, ref, useAttrs } from 'vue'
import type { ComputedRef } from 'vue'

import UiIcon from './UiIcon.vue'

defineOptions({ inheritAttrs: false })

export interface UiInputProps {
  modelValue?: string | number | null
  type?: 'text' | 'email' | 'url' | 'tel' | 'search' | 'number' | 'password' | 'date'
  size?: 'sm' | 'md' | 'lg'
  placeholder?: string
  disabled?: boolean
  readonly?: boolean
  invalid?: boolean
  required?: boolean
  /** When true, shows a clear button when there's a value. */
  clearable?: boolean
  /** Stretch to fill parent. */
  block?: boolean
  id?: string
  /** ARIA — wired automatically by UiFormField. */
  ariaDescribedby?: string
}

const props = withDefaults(defineProps<UiInputProps>(), {
  modelValue: null,
  type: 'text',
  size: 'md',
  placeholder: undefined,
  block: true,
  clearable: undefined,
  id: undefined,
  ariaDescribedby: undefined,
})

const emit = defineEmits<{
  (e: 'update:modelValue', value: string | number | null): void
  (e: 'change', value: string | number | null): void
  (e: 'blur', ev: FocusEvent): void
  (e: 'focus', ev: FocusEvent): void
  (e: 'clear'): void
}>()

const input = ref<HTMLInputElement | null>(null)
const attrs = useAttrs()
const field = inject<{
  id: ComputedRef<string>
  describedBy: ComputedRef<string | undefined>
  invalid: ComputedRef<boolean>
  required: ComputedRef<boolean>
} | null>('uiFormField', null)

const controlId = computed(() => props.id ?? field?.id.value)
const controlDescribedBy = computed(() => props.ariaDescribedby ?? field?.describedBy.value)
const controlInvalid = computed(() => props.invalid || field?.invalid.value)
const controlRequired = computed(() => props.required || field?.required.value)

const sizeClass = computed(
  () =>
    ({
      sm: 'min-h-8 px-2.5 text-sm',
      md: 'min-h-[39px] px-3 text-[13px]',
      lg: 'min-h-11 px-3 text-base',
    })[props.size],
)

function onInput(ev: Event) {
  const target = ev.target as HTMLInputElement
  const value =
    props.type === 'number' ? (target.value === '' ? null : Number(target.value)) : target.value
  emit('update:modelValue', value)
}

function onChange(ev: Event) {
  const target = ev.target as HTMLInputElement
  const value =
    props.type === 'number' ? (target.value === '' ? null : Number(target.value)) : target.value
  emit('change', value)
}

function clear() {
  emit('update:modelValue', '')
  emit('clear')
  input.value?.focus({ preventScroll: true })
}
</script>

<template>
  <div
    :class="[
      'ui-input inline-flex min-w-0 max-w-full items-center font-[440] leading-[1.45] border text-fg-default transition-colors duration-fast focus-within:outline-2 focus-within:outline-offset-1 focus-within:outline-focus',
      type === 'search' ? 'rounded-[13px]' : 'rounded-[10px]',
      controlInvalid ? 'border-danger' : 'border-default hover:border-strong',
      disabled || readonly ? 'bg-bg-sunken' : 'bg-bg-surface',
      disabled && 'cursor-not-allowed opacity-55',
      block && 'w-full',
      sizeClass,
    ]"
  >
    <span
      v-if="$slots.prefix"
      class="ui-input__prefix flex items-center text-fg-subtle pr-1.5"
    >
      <slot name="prefix" />
    </span>
    <input
      v-bind="attrs"
      :id="controlId"
      ref="input"
      :type="type"
      :value="modelValue ?? ''"
      :placeholder="placeholder"
      :disabled="disabled"
      :readonly="readonly"
      :required="controlRequired"
      :aria-invalid="controlInvalid || undefined"
      :aria-describedby="controlDescribedBy"
      class="ui-input__field self-stretch flex-1 min-w-0 border-0 bg-transparent text-fg-default outline-none placeholder:text-fg-subtle disabled:cursor-not-allowed disabled:text-fg-disabled"
      @input="onInput"
      @change="onChange"
      @blur="$emit('blur', $event)"
      @focus="$emit('focus', $event)"
    >
    <button
      v-if="(clearable ?? type === 'search') && modelValue && !disabled && !readonly"
      type="button"
      class="ui-input__clear focus-ring-inset grid size-6 shrink-0 place-items-center -mr-1 text-fg-subtle hover:bg-bg-surface-alt hover:text-fg-default rounded-full"
      aria-label="Clear input"
      @mousedown.prevent
      @click="clear"
    >
      <UiIcon
        name="close"
        class="size-3.5"
      />
    </button>
    <span
      v-if="$slots.suffix"
      class="ui-input__suffix flex items-center text-fg-subtle pl-1.5"
    >
      <slot name="suffix" />
    </span>
  </div>
</template>

<style scoped>
.ui-input__field[type="search"]::-webkit-search-cancel-button,
.ui-input__field::-webkit-outer-spin-button,
.ui-input__field::-webkit-inner-spin-button {
  appearance: none;
}
.ui-input__field[type="number"] { appearance: textfield; }
@media (max-width: 740px), (pointer: coarse) {
  .ui-input { min-height: 39px; }
  .ui-input__clear { width: 32px; height: 32px; }
}
</style>
