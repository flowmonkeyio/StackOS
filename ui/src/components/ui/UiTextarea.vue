<!--
  UiTextarea — multiline text. Pair with UiFormField.
-->
<script setup lang="ts">
import { computed, inject, onBeforeUnmount, onMounted, onUpdated, ref, useAttrs } from 'vue'
import type { ComputedRef } from 'vue'

defineOptions({ inheritAttrs: false })

export interface UiTextareaProps {
  modelValue?: string | null
  rows?: number
  size?: 'sm' | 'md' | 'lg'
  placeholder?: string
  disabled?: boolean
  readonly?: boolean
  invalid?: boolean
  required?: boolean
  resize?: 'none' | 'vertical' | 'horizontal' | 'both'
  /** Auto-grow up to maxRows. */
  autoResize?: boolean
  maxRows?: number
  id?: string
  ariaDescribedby?: string
}

const props = withDefaults(defineProps<UiTextareaProps>(), {
  modelValue: '',
  rows: 3,
  autoResize: true,
  size: 'md',
  placeholder: undefined,
  resize: 'none',
  maxRows: undefined,
  id: undefined,
  ariaDescribedby: undefined,
})

const emit = defineEmits<{
  (e: 'update:modelValue', value: string): void
  (e: 'blur', ev: FocusEvent): void
  (e: 'focus', ev: FocusEvent): void
}>()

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
      sm: 'text-sm px-2.5 py-[9px]',
      md: 'text-[13px] px-3 py-[9px]',
      lg: 'text-base px-3 py-[9px]',
    })[props.size],
)

const area = ref<HTMLTextAreaElement | null>(null)
const nativeFit = typeof CSS !== 'undefined' && CSS.supports?.('field-sizing', 'content')
let observer: ResizeObserver | undefined
let fittedValue: string | undefined
let fittedWidth = 0

function fit() {
  const el = area.value
  if (!el || nativeFit) return
  if (!props.autoResize) {
    el.style.height = ''
    fittedValue = undefined
    return
  }
  if (el.value === fittedValue && el.offsetWidth === fittedWidth) return
  fittedWidth = el.offsetWidth
  fittedValue = el.value
  const scroller = el.closest('.ui-dialog__body, .ui-sidepanel__body, #cs-main') ?? document.scrollingElement
  const top = scroller?.scrollTop
  el.style.height = '1px'
  el.style.height = `${el.scrollHeight + 2}px`
  if (scroller && top !== undefined) scroller.scrollTop = top
}

onMounted(() => {
  if (nativeFit || !area.value) return
  fit()
  if (typeof ResizeObserver !== 'undefined') {
    observer = new ResizeObserver(fit)
    observer.observe(area.value)
  }
})
onUpdated(fit)
onBeforeUnmount(() => observer?.disconnect())

function onInput(ev: Event) {
  fit()
  emit('update:modelValue', (ev.target as HTMLTextAreaElement).value)
}
</script>

<template>
  <textarea
    v-bind="attrs"
    :id="controlId"
    ref="area"
    :rows="rows"
    :value="modelValue ?? ''"
    :placeholder="placeholder"
    :disabled="disabled"
    :readonly="readonly"
    :required="controlRequired"
    :aria-invalid="controlInvalid || undefined"
    :aria-describedby="controlDescribedBy"
    :class="[
      'ui-textarea block w-full min-w-0 rounded-[10px] border font-[440] leading-[1.45] text-fg-default placeholder:text-fg-subtle transition-colors duration-fast focus:outline-2 focus:outline-offset-1 focus:outline-focus',
      controlInvalid ? 'border-danger' : 'border-default hover:border-strong',
      disabled || readonly ? 'bg-bg-sunken' : 'bg-bg-surface',
      disabled && 'cursor-not-allowed opacity-55',
      sizeClass,
    ]"
    :style="{
      resize,
      fieldSizing: autoResize ? 'content' : undefined,
      minHeight: autoResize ? `max(80px, ${rows}lh + 20px)` : undefined,
      maxHeight: autoResize && maxRows ? `calc(${maxRows}lh + 20px)` : undefined,
    }"
    @input="onInput"
    @blur="$emit('blur', $event)"
    @focus="$emit('focus', $event)"
  />
</template>
