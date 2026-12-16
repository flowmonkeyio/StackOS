<!--
  UiDialog — modal dialog. Centered, focus-trapped, scroll-locked.

  Always:
    - title (accessible name)
    - explicit close button
    - footer with primary / secondary actions

  For yes/no confirmations, use UiConfirmDialog.
-->
<script setup lang="ts">
import { computed, useId } from 'vue';
import UiIcon from './UiIcon.vue';
import UiIconButton from './UiIconButton.vue';
import { overlayTransition } from './overlayStack';
import { useModalLayer } from './useModalLayer';

export interface UiDialogProps {
  /** Only for a dialog whose open and close already traverse Vue Router history. */
  routeDialog?: boolean;
  modelValue: boolean;
  title?: string;
  description?: string;
  /** Accessible description supplied by content in a body slot. */
  describedBy?: string;
  size?: 'sm' | 'md' | 'lg' | 'xl';
  /** Hide the X. Use only when dismiss requires explicit user action. */
  hideClose?: boolean;
  /** Disable backdrop click-to-close. */
  staticBackdrop?: boolean;
  /** Disable Escape-to-close. */
  noEscape?: boolean;
  /** Wider, scrollable body for forms. */
  scrollBody?: boolean;
  /** Stable viewport-bounded frame for reading and editing detail content. */
  layout?: 'default' | 'detail';
  /** Optional bounded height for a detail flow; ordinary dialogs keep their size. */
  detailHeight?: string;
}

const props = withDefaults(defineProps<UiDialogProps>(), {
  title: undefined,
  description: undefined,
  describedBy: undefined,
  size: 'md',
  scrollBody: true,
  layout: 'default',
  detailHeight: undefined,
});

const emit = defineEmits<{
  (e: 'update:modelValue', v: boolean): void;
  (e: 'close'): void;
}>();

const dialogId = useId();
const {
  frame: dialogRef, body: bodyRef, scrollable,
  opening, mounted, closed, onSubmit,
} = useModalLayer(close, () => !props.noEscape, () =>
  props.layout === 'default' && (props.size === 'sm' || props.size === 'md')
);

function close() {
  emit('update:modelValue', false);
  emit('close');
}

const sizeClass = computed(() => ({
  sm: 'max-w-[424px]',
  md: 'max-w-[540px]',
  lg: 'max-w-[700px]',
  xl: 'max-w-[900px]',
}[props.size]));

const titleId = computed(() => (props.title ? `ui-dialog-title-${dialogId}` : undefined));
const descriptionId = computed(() =>
  props.description ? `ui-dialog-desc-${dialogId}` : undefined
);
function focusTitle() {
  dialogRef.value?.querySelector<HTMLElement>('.ui-dialog__title')?.focus({ preventScroll: true });
}
defineExpose({ body: bodyRef, focusTitle });
</script>

<template>
  <Teleport to="body">
    <transition
      name="ui-dialog-slide"
      appear
      v-bind="overlayTransition"
    >
      <div
        v-if="modelValue"
        ref="overlay"
        class="ui-dialog__overlay fixed inset-0 z-overlay bg-bg-overlay flex items-center justify-center p-3"
        @vue:before-mount="opening"
        @vue:mounted="mounted"
        @vue:before-unmount="closed"
        @click.self="!staticBackdrop && close()"
      >
        <div
          ref="frame"
          role="dialog"
          tabindex="-1"
          aria-modal="true"
          :data-route-dialog="routeDialog ? '' : undefined"
          :aria-labelledby="titleId"
          :aria-describedby="describedBy ?? ($slots.header ? undefined : descriptionId)"
          :style="layout === 'detail' && detailHeight ? { '--ui-dialog-detail-height': detailHeight } : undefined"
          :class="[
            'ui-dialog z-modal w-full min-w-0 overflow-hidden rounded-[21px] bg-bg-surface shadow-xl flex flex-col max-h-[calc(100dvh-48px)]',
            sizeClass,
            layout === 'detail' && 'ui-dialog--detail',
          ]"
          @submit.capture="onSubmit"
        >
          <header
            v-if="title || $slots.header || !hideClose"
            class="ui-dialog__header flex shrink-0 items-start justify-between gap-2 border-b border-subtle"
          >
            <div
              :id="$slots.header ? titleId : undefined"
              class="min-w-0"
            >
              <slot name="header">
                <h2
                  v-if="title"
                  :id="titleId"
                  class="ui-dialog__title text-fg-strong"
                  tabindex="-1"
                  :title="title"
                >
                  {{ title }}
                </h2>
                <p
                  v-if="description"
                  :id="descriptionId"
                  class="text-[13px] text-fg-muted mt-1 break-words"
                >
                  {{ description }}
                </p>
              </slot>
            </div>
            <UiIconButton
              v-if="!hideClose"
              data-autofocus="fallback"
              aria-label="Close dialog"
              size="md"
              class="shrink-0"
              variant="ghost"
              @click="close"
            >
              <UiIcon
                name="close"
                class="h-4 w-4"
                aria-hidden="true"
              />
            </UiIconButton>
          </header>
          <div
            ref="body"
            :role="scrollable ? 'region' : undefined"
            :aria-labelledby="scrollable ? titleId : undefined"
            :aria-label="scrollable && !titleId ? 'Dialog content' : undefined"
            :tabindex="scrollable ? 0 : undefined"
            :class="[
              'ui-dialog__body min-h-0 min-w-0 overscroll-contain',
              scrollBody && 'overflow-y-auto',
            ]"
          >
            <slot />
          </div>
          <footer
            v-if="$slots.footer"
            class="ui-dialog__footer flex flex-wrap shrink-0 items-center justify-end gap-2.5 border-t border-subtle"
          >
            <slot
              name="footer"
              :close="close"
            />
          </footer>
        </div>
      </div>
    </transition>
  </Teleport>
</template>
