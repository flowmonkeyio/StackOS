<!--
  UiEmptyState — for zero-data states. Should always include guidance and
  ideally one primary action.
-->
<script setup lang="ts">
import { computed } from 'vue';
import { hasIcon } from './icons';
import UiIcon from './UiIcon.vue';

const props = defineProps<{
  title: string;
  description?: string;
  /** Icon registry name — rendered in the ring; slot[icon] overrides. */
  icon?: string;
  /** Compact (inline) variant — for empty table rows, inside cards. */
  size?: 'sm' | 'md' | 'lg';
  /** Supply a full-width surface when not already inside a panel. */
  framed?: boolean;
}>();

const fallbackIcon = computed(() => (hasIcon(props.icon) ? props.icon : 'info'));
</script>

<template>
  <div
    :class="[
      'ui-empty-state flex flex-col items-center text-center mx-auto',
      size === 'sm' ? 'py-6 gap-2' : size === 'lg' ? 'py-16 gap-4' : 'min-h-[275px] py-7 justify-center gap-3',
      framed ? 'w-full rounded-[var(--radius)] bg-bg-surface px-[var(--inset)]'
      : size === 'sm' ? 'max-w-sm' : size === 'lg' ? 'max-w-md' : 'max-w-lg px-7',
    ]"
  >
    <div
      v-if="$slots.icon || icon"
      :class="[
        'ui-empty-state__icon flex items-center justify-center text-fg-link',
        size === 'sm' ? 'h-9 w-9 text-lg' : size === 'lg' ? 'h-12 w-12 text-2xl' : 'h-10 w-10 text-xl',
      ]"
    >
      <slot name="icon">
        <UiIcon
          :name="fallbackIcon"
          :class="size === 'sm' ? 'h-4 w-4' : size === 'lg' ? 'h-6 w-6' : 'h-5 w-5'"
          aria-hidden="true"
        />
      </slot>
    </div>
    <div class="flex min-w-0 max-w-full flex-col gap-2 [overflow-wrap:anywhere]">
      <p class="t-h3 text-fg-strong">
        {{ title }}
      </p>
      <p
        v-if="description"
        class="text-sm text-fg-muted max-w-[50ch] text-pretty"
      >
        {{ description }}
      </p>
    </div>
    <div
      v-if="$slots.actions"
      class="flex flex-wrap justify-center gap-2 mt-1"
    >
      <slot name="actions" />
    </div>
  </div>
</template>
