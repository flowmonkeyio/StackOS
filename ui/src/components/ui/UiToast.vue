<script setup lang="ts">
import { computed } from 'vue';
import UiButton from './UiButton.vue';
import UiIcon from './UiIcon.vue';

export type ToastTone = 'info' | 'success' | 'warning' | 'danger' | 'neutral';

export interface UiToastProps {
  tone?: ToastTone;
  title: string;
  description?: string;
  annotation?: { label: string; detail: string };
  actionLabel?: string;
  /** Show dismiss button. */
  dismissible?: boolean;
}

const props = withDefaults(defineProps<UiToastProps>(), {
  tone: 'neutral',
  description: undefined,
  annotation: undefined,
  actionLabel: undefined,
  dismissible: true,
});

defineEmits<{
  (e: 'action'): void;
  (e: 'dismiss'): void;
}>();

const TOAST_TONE_STYLES = {
  info:    { icon: 'info',           iconClass: 'bg-info-subtle text-info-fg' },
  success: { icon: 'check-circle',   iconClass: 'bg-success-subtle text-success-fg' },
  warning: { icon: 'alert-triangle', iconClass: 'bg-warning-subtle text-warning-fg' },
  danger:  { icon: 'x-circle',       iconClass: 'bg-danger-subtle text-danger-fg' },
  neutral: { icon: 'info',           iconClass: 'bg-neutral-subtle text-neutral-fg' },
} as const;

const toneStyle = computed(() => TOAST_TONE_STYLES[props.tone]);
</script>

<template>
  <div
    :role="tone === 'danger' ? 'alert' : 'status'"
    :aria-live="tone === 'danger' ? 'assertive' : 'polite'"
    class="ui-toast pointer-events-auto grid w-full min-w-0 grid-cols-[auto_minmax(0,1fr)_auto] items-center gap-x-2.5 rounded-[16px] border border-border-default bg-bg-surface p-3 text-fg-default"
  >
    <span
      :class="['grid size-7 place-items-center self-start rounded-full', toneStyle.iconClass]"
      aria-hidden="true"
    >
      <UiIcon
        :name="toneStyle.icon"
        class="size-[18px]"
      />
    </span>
    <p class="text-base font-semibold leading-snug [overflow-wrap:anywhere]">
      {{ title }}
    </p>
    <button
      v-if="dismissible"
      type="button"
      class="focus-ring -m-0.5 grid size-8 place-items-center self-start rounded-full text-fg-muted hover:bg-bg-surface-alt hover:text-fg-default"
      :aria-label="`Dismiss ${title}`"
      @click="$emit('dismiss')"
    >
      <UiIcon
        name="close"
        class="size-4"
        aria-hidden="true"
      />
    </button>
    <p
      v-if="description"
      class="col-span-2 col-start-2 mt-1 whitespace-pre-line pr-2 text-sm leading-normal text-fg-muted [overflow-wrap:anywhere]"
    >
      {{ description }}
    </p>
    <div
      v-if="actionLabel || annotation"
      class="col-span-2 col-start-2 mt-2.5 flex flex-wrap items-center justify-between gap-2 pr-1"
    >
      <UiButton
        v-if="actionLabel"
        size="sm"
        icon-right="arrow-right"
        @click="$emit('action')"
      >
        {{ actionLabel }}
      </UiButton>
      <span
        v-if="annotation"
        class="cursor-help text-xs text-fg-subtle"
        :title="annotation.detail"
      >
        {{ annotation.label }}
        <span class="sr-only">{{ annotation.detail }}</span>
      </span>
    </div>
  </div>
</template>
