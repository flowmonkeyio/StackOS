<!--
  UiSidePanel — slide-in panel anchored to viewport edge.
  Use for: detail views (e.g. clicking a row in a list), filters,
  multi-step setup. NOT for navigation menus on desktop.
-->
<script setup lang="ts">
import { computed, useId } from 'vue';
import UiIcon from './UiIcon.vue';
import UiIconButton from './UiIconButton.vue';
import { overlayTransition } from './overlayStack';
import { useModalLayer } from './useModalLayer';

export interface UiSidePanelProps {
  /** Only for a panel whose open and close already traverse Vue Router history. */
  routeDialog?: boolean;
  modelValue: boolean;
  title?: string;
  description?: string;
  side?: 'right' | 'left';
  size?: 'sm' | 'md' | 'lg' | 'wide' | 'xl' | '2xl';
  /** Escape and browser Back can return one step without dismissing the drawer. */
  back?: () => void;
  /** When true, content scrolls within the panel; header/footer stay fixed. */
  scrollBody?: boolean;
  hideClose?: boolean;
  staticBackdrop?: boolean;
}

const props = withDefaults(defineProps<UiSidePanelProps>(), {
  back: undefined,
  title: undefined,
  description: undefined,
  side: 'right',
  size: 'md',
  scrollBody: true,
});

const emit = defineEmits<{
  (e: 'update:modelValue', v: boolean): void;
  (e: 'close'): void;
}>();

const sidePanelId = useId();
const {
  scrollable, body,
  opening, mounted, closed, onSubmit,
} = useModalLayer(() => props.back ? props.back() : close());
defineExpose({ body });

function close() {
  emit('update:modelValue', false);
  emit('close');
}

const sizePx = computed(() => ({
  sm: '320px',
  md: '480px',
  lg: '640px',
  wide: '700px',
  xl: '880px',
  '2xl': '1120px',
}[props.size]));
const titleId = computed(() => (props.title ? `ui-sidepanel-title-${sidePanelId}` : undefined));
const descriptionId = computed(() =>
  props.description ? `ui-sidepanel-desc-${sidePanelId}` : undefined
);
</script>

<template>
  <Teleport to="body">
    <transition
      name="ui-sidepanel-slide"
      appear
      v-bind="overlayTransition"
    >
      <div
        v-if="modelValue"
        ref="overlay"
        class="ui-sidepanel__overlay fixed inset-0 z-overlay bg-bg-overlay"
        @vue:before-mount="opening"
        @vue:mounted="mounted"
        @vue:before-unmount="closed"
        @click.self="!staticBackdrop && close()"
      >
        <aside
          ref="frame"
          role="dialog"
          tabindex="-1"
          aria-modal="true"
          :data-route-dialog="routeDialog ? '' : undefined"
          :aria-labelledby="titleId"
          :aria-describedby="descriptionId"
          :style="{ width: sizePx }"
          :class="[
            'ui-sidepanel fixed top-0 bottom-0 z-modal flex h-dvh max-h-dvh min-h-0 flex-col overflow-hidden bg-bg-surface shadow-xl max-w-full',
            side === 'right' ? 'right-0 ui-sidepanel--right' : 'left-0 ui-sidepanel--left',
          ]"
          @submit.capture="onSubmit"
        >
          <header
            class="ui-sidepanel__header flex shrink-0 items-start justify-between gap-2"
            :class="$slots.toolbar ? 'pb-0' : 'border-b border-subtle'"
          >
            <div class="min-w-0 flex-1">
              <slot
                name="header"
                :title-id="titleId"
                :description-id="descriptionId"
              >
                <h2
                  v-if="title"
                  :id="titleId"
                  class="ui-sidepanel__title text-fg-strong"
                >
                  {{ title }}
                </h2>
                <p
                  v-if="description"
                  :id="descriptionId"
                  class="text-[13px] text-fg-muted mt-1"
                >
                  {{ description }}
                </p>
              </slot>
            </div>
            <UiIconButton
              v-if="!hideClose"
              data-autofocus="fallback"
              aria-label="Close panel"
              size="md"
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
            v-if="$slots.toolbar"
            class="ui-sidepanel__toolbar shrink-0 border-b border-subtle bg-bg-surface"
          >
            <slot name="toolbar" />
          </div>
          <div
            ref="body"
            :role="scrollable ? 'region' : undefined"
            :aria-labelledby="scrollable ? titleId : undefined"
            :aria-label="scrollable && !titleId ? 'Dialog content' : undefined"
            :tabindex="scrollable ? 0 : undefined"
            :class="[
              'ui-sidepanel__body min-h-0 min-w-0 overscroll-contain flex-1',
              scrollBody && 'overflow-y-auto',
            ]"
          >
            <slot :close="close" />
          </div>
          <footer
            v-if="$slots.footer"
            class="ui-sidepanel__footer flex flex-wrap shrink-0 items-center justify-end gap-2.5 border-t border-subtle"
          >
            <slot
              name="footer"
              :close="close"
            />
          </footer>
        </aside>
      </div>
    </transition>
  </Teleport>
</template>
