<!--
  UiDropdownMenu — anchored menu of actions. Keyboard-navigable.
  Items can be commands, links, separators, or nested groups.
-->
<script setup lang="ts">
import { computed, ref, onMounted, onBeforeUnmount, useId, nextTick, onUpdated } from 'vue'

import { hasIcon } from './icons'
import UiIcon from './UiIcon.vue'
import { closeOverlay, isTopOverlay, openOverlay, overlayTransition, type OverlayEntry } from './overlayStack'

export interface DropdownItem {
  /** Stable key. */
  key: string
  label?: string
  /** Icon registry name. */
  icon?: string
  /** Right-aligned hint, e.g. "⌘K". */
  shortcut?: string
  /** When `as: 'link'`, navigate via href. */
  href?: string
  /** When `as: 'separator'`, ignore label. */
  as?: 'item' | 'link' | 'separator' | 'header'
  disabled?: boolean
  /** Tone — used for destructive items. */
  tone?: 'default' | 'danger'
  onSelect?: () => void
  /** Separate icon button beside this command, reached with ArrowRight. */
  secondary?: {
    label: string
    icon: string
    tone?: 'default' | 'danger'
    disabled?: boolean
    onSelect: () => void
  }
}

export interface UiDropdownMenuProps {
  items: DropdownItem[]
  placement?: 'bottom-start' | 'bottom-end' | 'top-start' | 'top-end'
  ariaLabel?: string
  /** Width — fits content by default. */
  width?: number | string
  /** Opt-in escape from a scrolling ancestor; default inline placement is unchanged. */
  portalTarget?: HTMLElement
}

const props = withDefaults(defineProps<UiDropdownMenuProps>(), {
  placement: 'bottom-start',
  ariaLabel: undefined,
  width: undefined,
  portalTarget: undefined,
})

const emit = defineEmits<{
  (e: 'select', item: DropdownItem): void
}>()

const open = ref(false)
const root = ref<HTMLElement | null>(null)
const panel = ref<HTMLElement | null>(null)
const activeIndex = ref(-1)
const secondaryActive = ref(false)
const menuId = `ui-menu-${useId()}`
const activeId = computed(() => activeIndex.value < 0 ? undefined
  : `${menuId}-item-${activeIndex.value}${secondaryActive.value ? '-secondary' : ''}`)
let overlayEntry: OverlayEntry | null = null
const portalStyle = ref<Record<string, string>>({})

function positionPortal() {
  if (!overlayEntry || !root.value || !panel.value) return
  const anchor = root.value.getBoundingClientRect()
  const bounds = panel.value.getBoundingClientRect()
  const width = Math.min(bounds.width, window.innerWidth - 24)
  const height = Math.min(bounds.height, window.innerHeight - 24)
  const end = props.placement.endsWith('end')
  const aboveSpace = anchor.top - 16
  const belowSpace = window.innerHeight - anchor.bottom - 16
  const above = props.placement.startsWith('top')
    ? aboveSpace >= height || aboveSpace > belowSpace
    : belowSpace < height && aboveSpace > belowSpace
  const next = {
    position: 'fixed', zIndex: String(overlayEntry.layer + 1),
    left: `${Math.max(12, Math.min(end ? anchor.right - width : anchor.left, window.innerWidth - width - 12))}px`,
    top: `${Math.max(12, Math.min(above ? anchor.top - height - 4 : anchor.bottom + 4, window.innerHeight - height - 12))}px`,
    maxWidth: 'calc(100vw - 24px)', maxHeight: 'calc(100dvh - 24px)', overflowY: 'auto',
  }
  if (JSON.stringify(next) !== JSON.stringify(portalStyle.value)) portalStyle.value = next
}

const focusableItems = computed(() =>
  props.items
    .map((item, i) => ({ item, i }))
    .filter(({ item }) => !item.disabled && item.as !== 'separator' && item.as !== 'header'),
)

function activate(index: number, secondary = false) {
  activeIndex.value = index
  secondaryActive.value = secondary
}

function setOpen(v: boolean) {
  if (open.value === v) return
  open.value = v
  if (v) {
    const trigger = root.value?.querySelector<HTMLElement>('[data-dropdown-trigger], button, a[href]')
    overlayEntry = openOverlay(() => panel.value, false, trigger)
    activate(focusableItems.value[0]?.i ?? -1)
    window.addEventListener('resize', positionPortal)
    window.addEventListener('scroll', positionPortal, true)
  } else {
    closeOverlay(overlayEntry)
    overlayEntry = null
    window.removeEventListener('resize', positionPortal)
    window.removeEventListener('scroll', positionPortal, true)
  }
}

function onTriggerClick() {
  setOpen(!open.value)
}

function move(delta: number) {
  if (!focusableItems.value.length) return
  const cur = focusableItems.value.findIndex(({ i }) => i === activeIndex.value)
  const next = (cur + delta + focusableItems.value.length) % focusableItems.value.length
  activate(focusableItems.value[next].i)
}

function scrollActive() {
  const menu = panel.value
  const item = activeId.value && document.getElementById(activeId.value)
  if (!menu || !item) return
  const top = menu.getBoundingClientRect().top + menu.clientTop
  const bottom = top + menu.clientHeight
  const bounds = item.getBoundingClientRect()
  if (bounds.top < top) menu.scrollTop -= top - bounds.top
  else if (bounds.bottom > bottom) menu.scrollTop += bounds.bottom - bottom
}

function select(item: DropdownItem, secondary = false) {
  if (item.disabled || item.as === 'separator' || item.as === 'header') return
  if (secondary && (!item.secondary || item.secondary.disabled)) return
  setOpen(false)
  if (secondary) return item.secondary?.onSelect()
  item.onSelect?.()
  emit('select', item)
}

function onKey(ev: KeyboardEvent) {
  if (!isTopOverlay(overlayEntry)) return
  if (ev.key === 'Escape') {
    setOpen(false)
    ev.preventDefault()
    ev.stopImmediatePropagation()
  } else if (ev.key === 'Tab') {
    setOpen(false)
  } else if (ev.key === 'ArrowDown') {
    move(1)
    ev.preventDefault()
  } else if (ev.key === 'ArrowUp') {
    move(-1)
    ev.preventDefault()
  } else if (ev.key === 'ArrowRight' || ev.key === 'ArrowLeft') {
    const item = props.items[activeIndex.value]
    if (!item?.secondary || item.disabled || item.secondary.disabled) return
    secondaryActive.value = ev.key === 'ArrowRight'
    ev.preventDefault()
  } else if (ev.key === 'Enter' || ev.key === ' ') {
    panel.value?.querySelector<HTMLElement>(`[id="${activeId.value}"]`)?.click()
    ev.preventDefault()
  } else if (ev.key === 'Home') {
    activate(focusableItems.value[0]?.i ?? -1)
    ev.preventDefault()
  } else if (ev.key === 'End') {
    activate(focusableItems.value.at(-1)?.i ?? -1)
    ev.preventDefault()
  } else return
  if (open.value) void nextTick(scrollActive)
}

function onDocClick(ev: MouseEvent) {
  if (overlayEntry && isTopOverlay(overlayEntry) && !root.value?.contains(ev.target as Node)
    && !panel.value?.contains(ev.target as Node)) {
    overlayEntry.returnFocus = null
    setOpen(false)
  }
}

onMounted(() => {
  document.addEventListener('keydown', onKey, true)
  document.addEventListener('mousedown', onDocClick)
})
onUpdated(positionPortal)
onBeforeUnmount(() => {
  closeOverlay(overlayEntry)
  document.removeEventListener('keydown', onKey, true)
  document.removeEventListener('mousedown', onDocClick)
  window.removeEventListener('resize', positionPortal)
  window.removeEventListener('scroll', positionPortal, true)
})

function onPanelMounted() {
  positionPortal()
  panel.value?.focus({ preventScroll: true })
}
</script>

<template>
  <div
    ref="root"
    class="ui-dropdown relative inline-block"
  >
    <slot
      name="trigger"
      :open="open"
      :toggle="onTriggerClick"
      :menu-id="menuId"
    />
    <Teleport
      :to="portalTarget ?? 'body'"
      :disabled="!portalTarget"
    >
      <transition
        v-bind="overlayTransition"
        enter-active-class="transition-opacity duration-fast ease-enter"
        enter-from-class="opacity-0"
        leave-active-class="transition-opacity duration-fast ease-exit"
        leave-to-class="opacity-0"
      >
        <div
          v-if="open"
          :id="menuId"
          ref="panel"
          tabindex="-1"
          role="menu"
          :aria-label="ariaLabel"
          :aria-activedescendant="activeId"
          :class="{ 'grid grid-cols-[minmax(0,1fr)_auto]': items.some(item => item.secondary) }"
          class="ui-dropdown__panel fixed z-dropdown min-w-[180px] w-max max-w-[calc(100vw-24px)] overscroll-contain rounded-[14px] border border-subtle bg-bg-surface p-[5px] shadow-md focus:outline-none"
          :style="[{ width: typeof width === 'number' ? width + 'px' : width }, portalStyle]"
          @vue:mounted="onPanelMounted"
        >
          <template
            v-for="(item, i) in items"
            :key="item.key"
          >
            <div
              v-if="item.as === 'separator'"
              role="separator"
              class="col-span-full my-1 -mx-1 border-t border-subtle"
            />
            <div
              v-else-if="item.as === 'header'"
              role="presentation"
              class="col-span-full text-xs font-[540] text-fg-subtle px-2.5 pt-2 pb-1"
            >
              {{ item.label }}
            </div>
            <component
              :is="item.as === 'link' ? 'a' : 'button'"
              v-else
              :id="`${menuId}-item-${i}`"
              :type="item.as === 'link' ? undefined : 'button'"
              :href="item.as === 'link' && !item.disabled ? item.href : undefined"
              role="menuitem"
              :tabindex="-1"
              :disabled="item.disabled || undefined"
              :aria-disabled="item.disabled || undefined"
              :class="[
                'ui-dropdown__item w-full flex items-center gap-2 rounded-[9px] px-2.5 py-2 min-h-[35px] text-[13.5px] font-[440] text-left transition-colors duration-fast ease-standard',
                !item.secondary && 'col-span-full',
                item.disabled
                  ? 'text-fg-disabled cursor-not-allowed'
                  : item.tone === 'danger'
                    ? 'text-danger-fg hover:bg-danger-subtle cursor-pointer'
                    : 'text-fg-default hover:bg-bg-surface-alt cursor-pointer',
                activeIndex === i
                  && !secondaryActive
                  && !item.disabled
                  && (item.tone === 'danger' ? 'bg-danger-subtle' : 'bg-bg-surface-alt'),
              ]"
              @click="select(item)"
              @pointermove="!item.disabled && activate(i)"
            >
              <span
                v-if="$slots.icon || hasIcon(item.icon)"
                :class="['shrink-0', item.tone !== 'danger' && !item.disabled && 'text-fg-muted']"
              >
                <slot
                  name="icon"
                  :item="item"
                >
                  <UiIcon
                    :name="item.icon"
                    class="ui-dropdown__icon h-4 w-4"
                  />
                </slot>
              </span>
              <span class="min-w-0 flex-1 [overflow-wrap:anywhere]">{{ item.label }}</span>
              <span
                v-if="item.shortcut"
                class="text-2xs text-fg-subtle font-mono"
              >{{
                item.shortcut
              }}</span>
            </component>
            <button
              v-if="item.secondary && item.as !== 'separator' && item.as !== 'header'"
              :id="`${menuId}-item-${i}-secondary`"
              type="button"
              role="menuitem"
              tabindex="-1"
              :title="item.secondary.label"
              :aria-label="item.secondary.label"
              :disabled="item.disabled || item.secondary.disabled"
              class="ui-dropdown__item inline-flex items-center justify-center min-w-[35px] min-h-[35px] rounded-[9px] text-fg-muted disabled:text-fg-disabled disabled:cursor-not-allowed"
              :class="[
                item.secondary.tone === 'danger' ? 'enabled:hover:text-danger-fg enabled:hover:bg-danger-subtle' : 'enabled:hover:bg-bg-surface-alt',
                activeIndex === i && secondaryActive && (item.secondary.tone === 'danger' ? 'text-danger-fg bg-danger-subtle' : 'bg-bg-surface-alt'),
              ]"
              @pointermove="!item.disabled && !item.secondary.disabled && activate(i, true)"
              @click="select(item, true)"
            >
              <UiIcon
                :name="item.secondary.icon"
                :size="16"
              />
            </button>
          </template>
        </div>
      </transition>
    </Teleport>
  </div>
</template>

<style scoped>
.ui-dropdown__panel { box-shadow: var(--shadow); }
@media (max-width: 740px), (pointer: coarse) {
  .ui-dropdown__item { min-height: 40px; }
}
</style>
