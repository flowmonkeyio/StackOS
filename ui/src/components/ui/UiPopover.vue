<!--
  UiPopover — anchored panel for richer content (forms, mini-menus).
  Differs from UiTooltip: click-to-open, can contain interactive content.
-->
<script setup lang="ts">
import { computed, ref, onMounted, onBeforeUnmount, onUpdated } from 'vue';
import { closeOverlay, isTopOverlay, openOverlay, overlayTransition, overlayContains, type OverlayEntry } from './overlayStack';

export interface UiPopoverProps {
  modelValue?: boolean;
  placement?: 'bottom-start' | 'bottom-end' | 'top-start' | 'top-end' | 'bottom' | 'top';
  /** Close on outside click. Default true. */
  closeOnClickOutside?: boolean;
  /** Close on Escape. Default true. */
  closeOnEsc?: boolean;
  /** Width — fits trigger by default. */
  width?: number | string;
  ariaLabel?: string;
  /** Optional external trigger, for editors opened by a chip or row. */
  anchor?: HTMLElement | null;
  /** Stable fallback when a responsive/overflow trigger disappears. */
  returnFocus?: HTMLElement | null;
}

const props = withDefaults(defineProps<UiPopoverProps>(), {
  modelValue: undefined,
  placement: 'bottom-start',
  closeOnClickOutside: true,
  closeOnEsc: true,
  width: undefined,
  ariaLabel: undefined,
  anchor: undefined,
  returnFocus: undefined,
});

const emit = defineEmits<{ (e: 'update:modelValue', v: boolean): void }>();

const internalOpen = ref(!!props.modelValue);
const open = computed(() => (props.modelValue === undefined ? internalOpen.value : !!props.modelValue));

const root = ref<HTMLElement | null>(null);
const panel = ref<HTMLElement | null>(null);
const position = ref({ left: '0px', top: '0px' });
const layer = ref<number>();
let overlayEntry: OverlayEntry | null = null;
let resize: ResizeObserver | undefined;
let observedAnchor: HTMLElement | null = null;
const trigger = () => props.anchor?.isConnected ? props.anchor
  : props.returnFocus?.isConnected ? props.returnFocus
    : props.anchor ?? root.value?.querySelector<HTMLElement>('[data-popover-trigger]');
function syncReturnFocus() {
  if (overlayEntry) overlayEntry.returnFocus = (props.returnFocus?.isConnected ? props.returnFocus : trigger()) ?? null;
}
function place() {
  const reference = trigger();
  if (!open.value || !reference || !panel.value) return;
  // Slot content can resize without updating UiPopover. A responsive chip can
  // also move between the filter strip and its overflow menu while editing.
  if (resize && observedAnchor !== reference) {
    if (observedAnchor) resize.disconnect();
    resize.observe(reference, { box: 'border-box' });
    resize.observe(panel.value, { box: 'border-box' });
    resize.observe(document.documentElement);
    observedAnchor = reference;
  }
  const rect = reference.getBoundingClientRect();
  const bounds = panel.value.getBoundingClientRect();
  const viewportWidth = document.documentElement.clientWidth || window.innerWidth;
  const viewportHeight = document.documentElement.clientHeight || window.innerHeight;
  const margin = 8;
  const gap = 4;
  const width = bounds.width;
  const height = bounds.height;
  const below = rect.bottom + gap;
  const above = rect.top - gap - height;
  const wantsTop = props.placement.startsWith('top');
  let top = wantsTop ? above : below;
  if (!wantsTop && below + height > viewportHeight - margin && above >= margin) top = above;
  if (wantsTop && above < margin && below + height <= viewportHeight - margin) top = below;
  let left = props.placement.endsWith('end') ? rect.right - width
    : ['top', 'bottom'].includes(props.placement) ? rect.left + (rect.width - width) / 2 : rect.left;
  left = Math.max(margin, Math.min(left, viewportWidth - width - margin));
  top = Math.max(margin, Math.min(top, viewportHeight - height - margin));
  const next = { left: `${left}px`, top: `${top}px` };
  if (next.left !== position.value.left || next.top !== position.value.top) position.value = next;
}

function setOpen(v: boolean) {
  if (props.modelValue === undefined) internalOpen.value = v;
  emit('update:modelValue', v);
}
function toggle() { setOpen(!open.value); }

function onDocClick(ev: MouseEvent) {
  if (!open.value || !props.closeOnClickOutside) return;
  const target = ev.target as Node;
  if (root.value && !root.value.contains(target) && !trigger()?.contains(target) && !overlayContains(overlayEntry, target)) setOpen(false);
}
function onKey(ev: KeyboardEvent) {
  if (open.value && isTopOverlay(overlayEntry) && props.closeOnEsc && ev.key === 'Escape') {
    setOpen(false);
    ev.preventDefault();
    ev.stopImmediatePropagation();
  }
}

onMounted(() => {
  document.addEventListener('mousedown', onDocClick);
  document.addEventListener('keydown', onKey);
  window.addEventListener('resize', place);
  document.addEventListener('scroll', place, true);
});
onBeforeUnmount(() => {
  onPanelClosed();
  document.removeEventListener('mousedown', onDocClick);
  document.removeEventListener('keydown', onKey);
  window.removeEventListener('resize', place);
  document.removeEventListener('scroll', place, true);
});

function onPanelMounted() {
  overlayEntry = openOverlay(() => panel.value, false, trigger() ?? null);
  syncReturnFocus();
  layer.value = overlayEntry.layer + 1;
  if (typeof ResizeObserver !== 'undefined') resize = new ResizeObserver(place);
  place();
  panel.value?.focus({ preventScroll: true });
}
function onPanelClosed() {
  resize?.disconnect();
  resize = undefined;
  observedAnchor = null;
  syncReturnFocus();
  closeOverlay(overlayEntry);
  overlayEntry = null;
}
onUpdated(() => {
  syncReturnFocus();
  place();
});
</script>

<template>
  <div
    ref="root"
    class="ui-popover relative inline-block"
  >
    <slot
      name="trigger"
      :toggle="toggle"
      :open="open"
      :set-open="setOpen"
    />
    <transition
      v-bind="overlayTransition"
      enter-active-class="transition-opacity duration-fast ease-enter"
      enter-from-class="opacity-0"
      leave-active-class="transition-opacity duration-fast ease-exit"
      leave-to-class="opacity-0"
    >
      <div
        v-if="open"
        ref="panel"
        tabindex="-1"
        role="dialog"
        :aria-label="ariaLabel"
        :class="[
          'ui-popover__panel fixed z-popover rounded-[14px] border border-subtle bg-bg-surface shadow-md p-[5px] focus-ring overflow-y-auto overscroll-contain',
        ]"
        :style="{
          ...position,
          zIndex: layer,
          width: typeof width === 'number' ? width + 'px' : width,
          maxWidth: 'calc(100% - 16px)',
          maxHeight: 'calc(100% - 16px)',
        }"
        @vue:mounted="onPanelMounted"
        @vue:before-unmount="onPanelClosed"
      >
        <slot :set-open="setOpen" />
      </div>
    </transition>
  </div>
</template>
