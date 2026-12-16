<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onBeforeUpdate, ref, useId } from 'vue'
import { calendarDate, displayDay } from './calendarDay'
import { closeOverlay, isTopOverlay, openOverlay, overlayTransition, type OverlayEntry } from './overlayStack'
import UiButton from './UiButton.vue'
import UiIcon from './UiIcon.vue'
import UiIconButton from './UiIconButton.vue'

const props = defineProps<{
  value: string
  min: string
  max: string
  label?: string
  disabled: boolean
}>()
const emit = defineEmits<{ select: [value: string] }>()
const id = `calendar-${useId()}`
const trigger = ref<HTMLButtonElement | null>(null)
const panel = ref<HTMLElement | null>(null)
const visible = ref(false)
const cursor = ref(new Date())
const today = ref('')
const monthFormat = new Intl.DateTimeFormat('en-US', { month: 'long', year: 'numeric', timeZone: 'UTC' })
const dayFormat = new Intl.DateTimeFormat('en-US', { dateStyle: 'full', timeZone: 'UTC' })
let entry: OverlayEntry | null = null
let openedFor = ''
let visibility: IntersectionObserver | undefined

const minimum = computed(() => calendarDate(props.min)!)
const maximum = computed(() => calendarDate(props.max)!)
const inRange = (date: Date) => date >= minimum.value && date <= maximum.value
const clamp = (date: Date) => date < minimum.value ? minimum.value : date > maximum.value ? maximum.value : date
const iso = (date: Date) => date.toISOString().slice(0, 10)

function shiftMonth(delta: number) {
  const next = new Date(cursor.value)
  const day = next.getUTCDate()
  next.setUTCMonth(next.getUTCMonth() + delta + 1, 0)
  next.setUTCDate(Math.min(day, next.getUTCDate()))
  return clamp(next)
}
const previous = computed(() => shiftMonth(-1))
const next = computed(() => shiftMonth(1))

const days = computed(() => {
  const start = new Date(cursor.value)
  start.setUTCDate(1)
  start.setUTCDate(1 - start.getUTCDay())
  return Array.from({ length: 42 }, (_, index) => {
    const day = new Date(start)
    day.setUTCDate(start.getUTCDate() + index)
    const year = day.getUTCFullYear()
    if (year < 1 || year > 9999) return null
    return {
      value: iso(day), label: dayFormat.format(day), number: day.getUTCDate(),
      other: day.getUTCMonth() !== cursor.value.getUTCMonth(), disabled: !inRange(day),
    }
  })
})

function place() {
  const node = panel.value
  const anchor = trigger.value?.parentElement
  if (!node || !anchor || !entry) return
  const rect = anchor.getBoundingClientRect()
  const viewport = window.visualViewport
  const left = viewport?.offsetLeft ?? 0
  const top = viewport?.offsetTop ?? 0
  const width = viewport?.width ?? (document.documentElement.clientWidth || window.innerWidth)
  const height = viewport?.height ?? window.innerHeight
  if (rect.width && rect.height && (
    rect.bottom <= top || rect.top >= top + height || rect.right <= left || rect.left >= left + width
  )) return dismiss()
  const gap = 6
  const below = Math.max(0, top + height - rect.bottom - gap - 8)
  const above = Math.max(0, rect.top - top - gap - 8)
  const menuWidth = Math.min(318, width - 20)
  node.style.width = `${menuWidth}px`
  // Use a stable six-week height when choosing sides. Measuring an already
  // compacted calendar here could make it flip back and forth on scroll.
  const up = below < 405 && above > below
  const space = Math.min(height - 16, up ? above : below)
  node.classList.toggle('compact', space < 325)
  node.style.setProperty('--calendar-space', `${space}px`)
  node.style.left = `${Math.max(left + 10, Math.min(rect.left, left + width - menuWidth - 10))}px`
  node.style.top = `${Math.max(top + 8, Math.min(up ? rect.top - gap - node.offsetHeight : rect.bottom + gap, top + height - node.offsetHeight - 8))}px`
  node.style.zIndex = String(entry.layer + 1)
}

function focusDay() {
  const menu = panel.value
  const button = menu?.querySelector<HTMLElement>('button[tabindex="0"]')
  if (!menu || !button || !isTopOverlay(entry)) return
  button.focus({ preventScroll: true })
  // Keep the surrounding form and page stationary even on short viewports.
  const item = button.getBoundingClientRect()
  const bounds = menu.getBoundingClientRect()
  if (item.top < bounds.top + 4) menu.scrollTop += item.top - bounds.top - 4
  else if (item.bottom > bounds.bottom - 4) menu.scrollTop += item.bottom - bounds.bottom + 4
}
function move(date: Date) {
  cursor.value = clamp(date)
  void nextTick(focusDay)
}
function close() {
  if (!visible.value) return
  visible.value = false
  visibility?.disconnect()
  visibility = undefined
  document.removeEventListener('pointerdown', outside)
  document.removeEventListener('keydown', keydown, true)
  document.removeEventListener('scroll', place, true)
  window.removeEventListener('resize', place)
  window.visualViewport?.removeEventListener('resize', place)
  window.visualViewport?.removeEventListener('scroll', place)
  closeOverlay(entry)
  entry = null
}
function dismiss() {
  // Don't drag a scrolled-away field back into view or steal pointer focus.
  if (entry) entry.returnFocus = null
  close()
}
function choose(day: string) {
  if (!isTopOverlay(entry) || props.disabled || day < props.min || day > props.max) return
  close()
  emit('select', day)
}
function outside(event: PointerEvent) {
  if (!isTopOverlay(entry) || !entry) return
  const target = event.target as Node
  if (panel.value?.contains(target) || trigger.value?.contains(target)) return
  dismiss()
}
function keydown(event: KeyboardEvent) {
  if (!isTopOverlay(entry)) return
  // Restore the logical opener before Tab continues in a parent dialog.
  if (event.key === 'Tab') return close()
  const day = new Date(cursor.value)
  const deltas: Record<string, number> = {
    ArrowRight: 1, ArrowLeft: -1, ArrowUp: -7, ArrowDown: 7,
    Home: -day.getUTCDay(), End: 6 - day.getUTCDay(),
  }
  if (event.key === 'Escape') close()
  else if (event.key === 'PageUp') move(previous.value)
  else if (event.key === 'PageDown') move(next.value)
  else if (event.key === 'Home' && event.ctrlKey) move(calendarDate(today.value)!)
  else if (Object.hasOwn(deltas, event.key)) {
    day.setUTCDate(day.getUTCDate() + deltas[event.key])
    move(day)
  } else return
  event.preventDefault()
  event.stopImmediatePropagation()
}
function open(opener: HTMLElement | null = trigger.value) {
  if (visible.value) return close()
  if (props.disabled || trigger.value?.matches(':disabled') || props.min > props.max) return
  const now = new Date()
  today.value = iso(new Date(now.getTime() - now.getTimezoneOffset() * 60_000))
  openedFor = props.value
  cursor.value = clamp(calendarDate(props.value) ?? calendarDate(today.value)!)
  visible.value = true
  entry = openOverlay(() => panel.value, false, opener)
  if (typeof IntersectionObserver !== 'undefined' && trigger.value?.isConnected) {
    // Intersection includes clipping by scrollable forms inside the viewport.
    const current = entry
    visibility = new IntersectionObserver(entries => {
      if (current === entry && entries.at(-1)?.isIntersecting === false) dismiss()
    })
    visibility.observe(trigger.value)
  }
  document.addEventListener('pointerdown', outside)
  document.addEventListener('keydown', keydown, true)
  document.addEventListener('scroll', place, true)
  window.addEventListener('resize', place)
  window.visualViewport?.addEventListener('resize', place)
  window.visualViewport?.addEventListener('scroll', place)
  void nextTick(() => {
    place()
    focusDay()
  })
}
defineExpose({ open })
onBeforeUpdate(() => {
  if (props.disabled || openedFor !== props.value || !inRange(cursor.value)) close()
})
onBeforeUnmount(close)
</script>

<template>
  <button
    ref="trigger"
    type="button"
    class="ui-calendar-trigger focus-ring-inset grid size-[30px] shrink-0 place-items-center rounded-full text-fg-muted enabled:hover:bg-bg-surface-alt enabled:hover:text-fg-default disabled:cursor-not-allowed"
    aria-haspopup="dialog"
    :aria-label="`Choose date${label ? ' for ' + label : ''}, ${displayDay(value) || 'none selected'}`"
    :aria-controls="visible ? id : undefined"
    :aria-expanded="visible"
    :disabled="disabled || min > max"
    @click="open()"
    @keydown.down.prevent="open()"
  >
    <UiIcon
      name="calendar"
      class="size-[18px]"
    />
  </button>
  <Teleport to="body">
    <Transition
      v-bind="overlayTransition"
      enter-active-class="transition-opacity duration-fast ease-enter"
      enter-from-class="opacity-0"
      leave-active-class="transition-opacity duration-fast ease-exit"
      leave-to-class="opacity-0"
    >
      <div
        v-if="visible"
        :id="id"
        ref="panel"
        role="dialog"
        aria-label="Choose a date"
        class="ui-calendar fixed overflow-y-auto overscroll-contain rounded-[17px] border border-subtle bg-bg-surface p-[13px] text-fg-default shadow-md"
      >
        <div class="flex items-center justify-between px-1">
          <UiIconButton
            aria-label="Previous month"
            size="sm"
            :disabled="previous.getUTCMonth() === cursor.getUTCMonth()"
            @click="move(previous)"
          >
            <UiIcon name="chevron-left" />
          </UiIconButton>
          <strong
            class="text-[15px] font-[570]"
            aria-live="polite"
          >{{ monthFormat.format(cursor) }}</strong>
          <UiIconButton
            aria-label="Next month"
            size="sm"
            :disabled="next.getUTCMonth() === cursor.getUTCMonth()"
            @click="move(next)"
          >
            <UiIcon name="chevron-right" />
          </UiIconButton>
        </div>
        <div class="ui-calendar__grid grid grid-cols-7 gap-0.5 py-[9px]">
          <small
            v-for="weekday in ['Su', 'Mo', 'Tu', 'We', 'Th', 'Fr', 'Sa']"
            :key="weekday"
            class="py-[5px] text-center text-[11px] font-[530] text-fg-muted"
            aria-hidden="true"
          >{{ weekday }}</small>
          <template
            v-for="(day, index) in days"
            :key="day?.value ?? index"
          >
            <button
              v-if="day"
              type="button"
              class="ui-calendar__day focus-ring aspect-square w-full rounded-full text-[13px] font-[470] tabular-nums"
              :class="{ other: day.other }"
              :aria-label="day.label"
              :aria-pressed="day.value === value"
              :aria-current="day.value === today ? 'date' : undefined"
              :disabled="day.disabled"
              :tabindex="day.value === iso(cursor) ? 0 : -1"
              @click="choose(day.value)"
            >
              {{ day.number }}
            </button>
            <span v-else />
          </template>
        </div>
        <div class="ui-calendar__footer flex items-center justify-between border-t border-subtle px-1 pt-2.5">
          <UiButton
            variant="link"
            :disabled="today < min || today > max"
            @click="choose(today)"
          >
            Today
          </UiButton>
          <UiButton
            size="sm"
            @click="close"
          >
            Cancel
          </UiButton>
        </div>
      </div>
    </Transition>
  </Teleport>
</template>

<style scoped>
.ui-calendar-trigger { width: 34px; font-size: 18px; }
@media (max-width: 740px), (pointer: coarse) {
  .ui-calendar-trigger { height: 36px; }
}
.ui-calendar { max-height: var(--calendar-space); }
.ui-calendar__day {
  justify-self: center;
  width: min(100%, max(24px, (var(--calendar-space) - 172px) / 6));
}
.ui-calendar.compact { padding-block: 7px; }
.compact .ui-calendar__grid { padding-block: 2px; row-gap: 1px; }
.compact small { padding-block: 0; }
.compact .ui-calendar__day { width: min(100%, max(24px, (var(--calendar-space) - 122px) / 6)); }
.compact .ui-calendar__footer { padding-top: 4px; }
.ui-calendar__day.other { color: var(--faint); }
.ui-calendar__day:disabled { color: var(--faint); opacity: .5; cursor: not-allowed; }
.ui-calendar__day:enabled:hover { background: var(--hover); }
.ui-calendar__day[aria-current="date"] {
  color: var(--accent);
  font-weight: 685;
  background: var(--accent-bg);
}
.ui-calendar__day[aria-pressed="true"]:enabled {
  color: var(--on-button);
  background: var(--button);
  font-weight: 610;
}
.ui-calendar__day:focus-visible { outline-offset: 0; }
</style>
