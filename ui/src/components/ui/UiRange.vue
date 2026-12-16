<!--
  UiRange — numeric range slider with optional value display.
-->
<script setup lang="ts">
import { computed, inject } from 'vue';
import type { ComputedRef } from 'vue';

export interface UiRangeProps {
  modelValue?: number;
  min?: number;
  max?: number;
  step?: number;
  disabled?: boolean;
  showValue?: boolean;
  /** Function to format the displayed value. */
  format?: (v: number) => string;
  id?: string;
  ariaLabel?: string;
}

const props = withDefaults(defineProps<UiRangeProps>(), {
  modelValue: 0,
  min: 0,
  max: 100,
  step: 1,
  showValue: true,
  format: undefined,
  id: undefined,
  ariaLabel: undefined,
});

defineEmits<{ (e: 'update:modelValue', value: number): void }>();

const field = inject<{
  id: ComputedRef<string>
  describedBy: ComputedRef<string | undefined>
} | null>('uiFormField', null);

const controlId = computed(() => props.id ?? field?.id.value);
const controlDescribedBy = computed(() => field?.describedBy.value);

const percent = computed(() => {
  const range = props.max - props.min;
  if (range <= 0) return 0;
  return ((props.modelValue - props.min) / range) * 100;
});

const display = computed(() =>
  props.format ? props.format(props.modelValue) : String(props.modelValue)
);
</script>

<template>
  <div class="ui-range flex items-center gap-3">
    <input
      :id="controlId"
      type="range"
      :value="modelValue"
      :min="min"
      :max="max"
      :step="step"
      :disabled="disabled"
      :aria-label="ariaLabel"
      :aria-describedby="controlDescribedBy"
      :class="[
        'ui-range__input min-w-0 flex-1 appearance-none bg-transparent focus-ring',
        disabled && 'opacity-60 cursor-not-allowed',
      ]"
      :style="{ '--range-percent': percent + '%' }"
      @input="(ev) => $emit('update:modelValue', Number((ev.target as HTMLInputElement).value))"
    >
    <span
      v-if="showValue"
      class="ui-range__value text-sm text-fg-muted tabular-nums min-w-[2.5rem] text-right"
    >
      {{ display }}
    </span>
  </div>
</template>

<style scoped>
.ui-range__input {
  height: 32px;
}
.ui-range__input::-webkit-slider-runnable-track {
  height: 5px;
  border-radius: 9999px;
  background: linear-gradient(
    to right,
    var(--color-accent-primary) 0%,
    var(--color-accent-primary) var(--range-percent),
    var(--line-strong) var(--range-percent),
    var(--line-strong) 100%
  );
}
.ui-range__input::-webkit-slider-thumb {
  -webkit-appearance: none;
  appearance: none;
  width: 17px;
  height: 17px;
  border-radius: 9999px;
  background: var(--accent);
  border: 3px solid var(--panel);
  margin-top: -6px;
  cursor: pointer;
  box-shadow: var(--shadow-sm);
}
.ui-range__input::-moz-range-track {
  height: 5px;
  border-radius: 9999px;
  background: var(--line-strong);
}
.ui-range__input::-moz-range-progress {
  height: 5px;
  border-radius: 9999px;
  background: var(--color-accent-primary);
}
.ui-range__input::-moz-range-thumb {
  width: 17px;
  height: 17px;
  border-radius: 9999px;
  background: var(--accent);
  border: 3px solid var(--panel);
  cursor: pointer;
}
</style>
