<!--
  UiInput — text-like input. Use inside UiFormField for label/error/help.
  Supports size, prefix/suffix slots, invalid/disabled/readonly states.
-->
<script setup lang="ts">
import { computed, inject, nextTick, onBeforeUnmount, onBeforeUpdate, onMounted, onUpdated, ref, useAttrs, useId } from 'vue'
import type { ComputedRef } from 'vue'

import UiIcon from './UiIcon.vue'
import UiDateCalendar from './UiDateCalendar.vue'
import { calendarDate, displayDay, parseDay } from './calendarDay'
import { canFocusControl } from './overlayStack'
import { revealInvalidControl } from './useModalLayer'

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
  min?: string | number
  max?: string | number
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
  min: undefined,
  max: undefined,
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
  label: ComputedRef<string | undefined>
  describedBy: ComputedRef<string | undefined>
  invalid: ComputedRef<boolean>
  required: ComputedRef<boolean>
  setInputError: (message: string) => void
} | null>('uiFormField', null)

const controlId = computed(() => props.id ?? field?.id.value)
const controlDescribedBy = computed(() => [
  props.ariaDescribedby ?? field?.describedBy.value,
  warning.value ? field?.describedBy.value ?? warningId : null,
].filter((id, index, ids) => id && ids.indexOf(id) === index).join(' ') || undefined)
const controlInvalid = computed(() => props.invalid || field?.invalid.value || !!warning.value)
const controlRequired = computed(() => props.required || field?.required.value)

const sizeClass = computed(
  () =>
    ({
      sm: 'min-h-8 px-2.5 text-sm',
      md: 'min-h-[39px] px-3 text-[13px]',
      lg: 'min-h-11 px-3 text-base',
    })[props.size],
)

const calendar = ref<InstanceType<typeof UiDateCalendar> | null>(null)
const warningId = `date-${useId()}-warning`
const dateDraft = ref<string | null>(null)
const touched = ref(false)
const dateValue = computed(() => String(props.modelValue ?? ''))
const earliest = computed(() => calendarDate(String(props.min)) ? String(props.min) : '0001-01-01')
const latest = computed(() => calendarDate(String(props.max)) ? String(props.max) : '9999-12-31')
const dateError = computed(() => {
  if (props.type !== 'date') return ''
  const value = dateDraft.value === null ? dateValue.value : parseDay(dateDraft.value)
  if (!value) return controlRequired.value ? 'Enter a date.' : ''
  if (!calendarDate(value)) return /^\d{4}-\d{2}-\d{2}$/.test(value) ? 'Invalid date.' : 'Use MM/DD/YYYY.'
  if (value < earliest.value) return `Enter ${displayDay(earliest.value)} or later.`
  if (value > latest.value) return `Enter ${displayDay(latest.value)} or earlier.`
  return ''
})
const warning = computed(() => touched.value ? dateError.value : '')

function resetDate() {
  dateDraft.value = null
  touched.value = false
}

// Preserve an unfinished edit across refreshes of the same value.
let previous = props.modelValue
let previousType = props.type
onBeforeUpdate(() => {
  if (previous !== props.modelValue || previousType !== props.type) {
    if (previousType === 'date') field?.setInputError('')
    resetDate()
    previous = props.modelValue
    previousType = props.type
  }
})
function syncValidity() {
  if (props.type !== 'date') return
  input.value?.setCustomValidity(dateError.value)
  field?.setInputError(warning.value)
}
function onInvalid(event: Event) {
  if (props.type !== 'date') return
  event.preventDefault()
  touched.value = true
  const target = input.value
  if (!target) return
  const form = target.form
  if (!form) {
    if (canFocusControl(target)) target.focus({ preventScroll: true })
    return
  }
  // Native validation notifies every invalid input. Show all messages but
  // only reveal the first control, after its associated remedy has rendered.
  void nextTick(() => {
    if (!target.isConnected || !canFocusControl(target)) return
    if (form.querySelector('input:invalid, textarea:invalid, select:invalid') !== target) return
    revealInvalidControl(target, target.closest('.ui-sidepanel__body, .ui-dialog__body, .ui-popover__panel'))
  })
}
onMounted(syncValidity)
onUpdated(syncValidity)
onBeforeUnmount(() => {
  if (props.type === 'date') field?.setInputError('')
})

function selectDate(value: string) {
  if (props.readonly || props.disabled || input.value?.matches(':disabled')) return
  resetDate()
  if (value === dateValue.value) return
  emit('update:modelValue', value)
  emit('change', value)
}
function commitDate() {
  if (dateDraft.value === null) return
  touched.value = true
  if (!dateError.value) selectDate(parseDay(dateDraft.value))
}
function dateKey(event: KeyboardEvent) {
  if (props.type !== 'date' || props.disabled || props.readonly || event.isComposing) return
  if (event.key === 'ArrowDown') {
    event.preventDefault()
    if (dateDraft.value === null) calendar.value?.open(input.value)
    else {
      // Finish typing before the portal takes focus and causes a native blur.
      commitDate()
      void nextTick(() => calendar.value?.open(input.value))
    }
  } else if (event.key === 'Enter' && dateDraft.value !== null) {
    event.preventDefault()
    commitDate()
  } else if (event.key === 'Escape' && dateDraft.value !== null) {
    event.preventDefault()
    event.stopPropagation()
    resetDate()
  }
}

function onInput(ev: Event) {
  const target = ev.target as HTMLInputElement
  if (props.type === 'date') {
    if (!props.readonly && !target.matches(':disabled')) {
      dateDraft.value = target.value
      touched.value = false
      syncValidity()
    }
    return
  }
  const value =
    props.type === 'number' ? (target.value === '' ? null : Number(target.value)) : target.value
  emit('update:modelValue', value)
}

function onChange(ev: Event) {
  if (props.type === 'date') return commitDate()
  const target = ev.target as HTMLInputElement
  const value =
    props.type === 'number' ? (target.value === '' ? null : Number(target.value)) : target.value
  emit('change', value)
}

function clear() {
  if (props.type === 'date') selectDate('')
  else emit('update:modelValue', '')
  emit('clear')
  input.value?.focus({ preventScroll: true })
}
</script>

<template>
  <div
    :class="[
      'ui-input inline-flex min-w-0 max-w-full items-center font-[440] leading-[1.45] border text-fg-default transition-colors duration-fast focus-within:outline-2 focus-within:outline-offset-1 focus-within:outline-focus',
      type === 'search' ? 'rounded-[13px]' : 'rounded-[10px]',
      type === 'date' && 'ui-input--date flex-wrap',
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
      :key="type === 'date' ? 'date' : 'plain'"
      :type="type === 'date' ? 'text' : type"
      :min="min"
      :max="max"
      :value="type === 'date' ? dateDraft ?? displayDay(dateValue) : modelValue ?? ''"
      :placeholder="placeholder ?? (type === 'date' ? 'MM/DD/YYYY' : undefined)"
      :disabled="disabled"
      :readonly="readonly"
      :required="controlRequired"
      :aria-invalid="controlInvalid || undefined"
      :aria-describedby="controlDescribedBy"
      class="ui-input__field self-stretch flex-1 min-w-0 border-0 bg-transparent text-fg-default outline-none placeholder:text-fg-subtle disabled:cursor-not-allowed disabled:text-fg-disabled"
      @input="onInput"
      @change="onChange"
      @keydown="dateKey"
      @invalid="onInvalid"
      @blur="commitDate(); $emit('blur', $event)"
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
    <UiDateCalendar
      v-if="type === 'date'"
      ref="calendar"
      :value="dateValue"
      :min="earliest"
      :max="latest"
      :label="field?.label.value"
      :disabled="disabled || readonly"
      @select="selectDate"
    />
    <span
      v-if="$slots.suffix"
      class="ui-input__suffix flex items-center text-fg-subtle pl-1.5"
    >
      <slot name="suffix" />
    </span>
    <span
      v-if="warning && !field"
      :id="warningId"
      class="basis-full pb-1 text-xs text-danger-fg"
      role="alert"
    >{{ warning }}</span>
  </div>
</template>

<style scoped>
.ui-input__field[type="search"]::-webkit-search-cancel-button,
.ui-input__field::-webkit-outer-spin-button,
.ui-input__field::-webkit-inner-spin-button {
  appearance: none;
}
.ui-input__field[type="number"] { appearance: textfield; }
.ui-input--date {
  padding-inline: 10px 2px;
  font-variant-numeric: tabular-nums;
  letter-spacing: 0;
}
.ui-input--date .ui-input__field { min-height: 30px; }
@media (max-width: 480px) {
  .ui-input--date { padding-inline-start: 8px; font-size: 12px; }
}
@media (max-width: 740px), (pointer: coarse) {
  .ui-input { min-height: 39px; }
  .ui-input__clear { width: 32px; height: 32px; }
}
</style>
