<!--
  UiProgressBar — determinate or indeterminate horizontal bar.
-->
<script setup lang="ts">
import { computed } from 'vue';

export interface UiProgressBarProps {
  /** Current value, 0..max. Omit (or pass null) for indeterminate. */
  value?: number | null;
  max?: number;
  /** Tone of the fill. */
  tone?: 'accent' | 'info' | 'success' | 'warning' | 'danger';
  size?: 'xs' | 'sm' | 'md';
  /** Show a numeric label alongside. */
  showLabel?: boolean;
  /** Custom label format. */
  format?: (v: number, max: number) => string;
  ariaLabel?: string;
}

const props = withDefaults(defineProps<UiProgressBarProps>(), {
  value: null,
  max: 100,
  tone: 'accent',
  size: 'sm',
  format: undefined,
  ariaLabel: 'Progress',
});

const indeterminate = computed(() => props.value == null);
const percent = computed(() => indeterminate.value ? 0 : Math.max(0, Math.min(100, (props.value! / props.max) * 100)));

const heightClass = computed(() => ({ xs: 'h-1', sm: 'h-1.5', md: 'h-2' }[props.size]));
const fillBg = computed(() => ({
  accent:  'ui-progressbar__accent',
  info:    'bg-info',
  success: 'bg-success',
  warning: 'bg-warning',
  danger:  'bg-danger',
}[props.tone]));
</script>

<template>
  <div class="ui-progressbar flex items-center gap-2">
    <div
      role="progressbar"
      :aria-valuemin="0"
      :aria-valuemax="max"
      :aria-valuenow="indeterminate ? undefined : value!"
      :aria-label="ariaLabel"
      :class="['relative flex-1 overflow-hidden rounded-full bg-bg-sunken', heightClass]"
    >
      <div
        v-if="!indeterminate"
        :class="['absolute inset-0 origin-left rounded-full transition-transform duration-slow ease-standard', fillBg]"
        :style="{ transform: `scaleX(${percent / 100})` }"
      />
      <div
        v-else
        :class="['absolute inset-y-0 left-0 w-1/3 rounded-full ui-progressbar__indeterminate', fillBg]"
      />
    </div>
    <span
      v-if="showLabel"
      class="text-xs tabular-nums text-fg-muted shrink-0"
    >
      {{ indeterminate ? '…' : format ? format(value!, max) : `${Math.round(percent)}%` }}
    </span>
  </div>
</template>

<style scoped>
.ui-progressbar__accent { background: var(--pattern), var(--orange); }
.ui-progressbar__indeterminate {
  animation: ui-progress-slide 1.4s var(--easing-standard) infinite;
}
/* Transform-only sweep — the bar is 1/3 of the track, so translating by
   -100%..300% of its own width spans the full track edge-to-edge. */
@keyframes ui-progress-slide {
  0%   { transform: translateX(-100%); }
  100% { transform: translateX(300%); }
}
</style>
