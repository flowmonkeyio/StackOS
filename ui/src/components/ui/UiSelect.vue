<!--
  UiSelect — custom listbox select styled to match UiInput.

  Use for short, bounded option sets. Options can be strings or
  { value, label, disabled?, group?, rightLabel?, rightMeta? } objects.
-->
<script setup lang="ts">
import {
  computed,
  inject,
  nextTick,
  onBeforeUnmount,
  onMounted,
  onUpdated,
  provide,
  ref,
  useAttrs,
  useId,
} from 'vue'
import type { ComputedRef } from 'vue'

import UiIcon from './UiIcon.vue'
import UiInput from './UiInput.vue'
import { closeOverlay, isTopOverlay, openOverlay, type OverlayEntry } from './overlayStack'

defineOptions({ inheritAttrs: false })

export type UiSelectTone = 'neutral' | 'info' | 'success' | 'warning' | 'danger' | 'accent'

export type UiSelectOption =
  | string
  | {
      value: string | number
      label: string
      disabled?: boolean
      group?: string
      rightLabel?: string
      rightMeta?: string
      rightTone?: UiSelectTone
      /** Additional search terms that do not duplicate the visible label. */
      searchText?: string
    }

export interface UiSelectProps {
  modelValue?: string | number | null
  options: UiSelectOption[]
  size?: 'sm' | 'md' | 'lg'
  placeholder?: string
  disabled?: boolean
  invalid?: boolean
  required?: boolean
  block?: boolean
  id?: string
  ariaDescribedby?: string
  searchable?: boolean
  /** Set false when values are internal identifiers that users should not search. */
  searchValue?: boolean
  /** Preferred width for long, multi-column results. Always clamped to the viewport. */
  menuMinWidth?: number
  /** Size a variable-height result list to whole options when it opens. */
  fitOptions?: boolean
  searchPlaceholder?: string
  emptyLabel?: string
}

interface NormalizedOption {
  value: string | number
  label: string
  disabled?: boolean
  group?: string
  rightLabel?: string
  rightMeta?: string
  rightTone?: UiSelectTone
  searchText?: string
}

const props = withDefaults(defineProps<UiSelectProps>(), {
  modelValue: null,
  size: 'md',
  placeholder: undefined,
  block: true,
  id: undefined,
  ariaDescribedby: undefined,
  searchable: false,
  searchValue: true,
  searchPlaceholder: 'Search',
  menuMinWidth: undefined,
  emptyLabel: 'No options found',
})

const emit = defineEmits<{
  (e: 'update:modelValue', value: string | number | null): void
  (e: 'change', value: string | number | null): void
}>()

const attrs = useAttrs()
const field = inject<{
  id: ComputedRef<string>
  describedBy: ComputedRef<string | undefined>
  invalid: ComputedRef<boolean>
  required: ComputedRef<boolean>
} | null>('uiFormField', null)
// The popup's search is independent of the enclosing field's validation.
provide('uiFormField', null)
const autoId = useId()
const rootRef = ref<HTMLDivElement | null>(null)
const buttonRef = ref<HTMLButtonElement | null>(null)
const menuRef = ref<HTMLDivElement | null>(null)
const listRef = ref<HTMLDivElement | null>(null)
defineExpose({ focus: () => buttonRef.value?.focus({ preventScroll: true }) })
let fittedHeight: number | null = null
const menuStyle = ref({ left: '0px', top: '0px', width: '0px', maxHeight: '288px', zIndex: 0 })
let overlayEntry: OverlayEntry | null = null
const open = ref(false)
const activeIndex = ref(0)
const searchQuery = ref('')

const controlId = computed(() => props.id ?? field?.id.value ?? `select-${autoId}`)
const listboxId = computed(() => `${controlId.value}-listbox`)
const menuId = computed(() => `${controlId.value}-menu`)
const searchInputId = computed(() => `${controlId.value}-search`)
const controlDescribedBy = computed(() => props.ariaDescribedby ?? field?.describedBy.value)
const controlInvalid = computed(() => props.invalid || field?.invalid.value)
const controlRequired = computed(() => props.required || field?.required.value)

const normalized = computed<NormalizedOption[]>(() =>
  props.options.map((option) =>
    typeof option === 'string' ? { value: option, label: option } : option,
  ),
)

const filteredNormalized = computed<NormalizedOption[]>(() => {
  const query = searchQuery.value.trim().toLowerCase()
  if (!query) return normalized.value
  return normalized.value.filter((option) => optionSearchText(option).includes(query))
})

const grouped = computed(() => {
  const groups = new Map<string | null, NormalizedOption[]>()
  for (const option of filteredNormalized.value) {
    const key = option.group ?? null
    if (!groups.has(key)) groups.set(key, [])
    groups.get(key)!.push(option)
  }
  return Array.from(groups.entries())
})

const selectedOption = computed(() =>
  normalized.value.find((option) => String(option.value) === String(props.modelValue ?? '')),
)

const selectedLabel = computed(() => selectedOption.value?.label ?? props.placeholder ?? 'Select')
const selectedIndex = computed(() =>
  normalized.value.findIndex((option) => String(option.value) === String(props.modelValue ?? '')),
)
const activeOptionId = computed(() => {
  if (!open.value) return undefined
  const option = normalized.value[activeIndex.value]
  if (!option || option.disabled || !filteredNormalized.value.includes(option)) return undefined
  return optionId(option)
})

const sizeClass = computed(
  () =>
    ({
      sm: 'min-h-8 text-sm pl-2.5 pr-8',
      md: 'min-h-[39px] text-[13.5px] pl-[13px] pr-9',
      lg: 'min-h-11 text-base pl-[13px] pr-9',
    })[props.size],
)

const RIGHT_TONE_CLASSES: Record<UiSelectTone, string> = {
  neutral: 'bg-neutral-subtle text-neutral-fg',
  info: 'bg-info-subtle text-info-fg',
  success: 'bg-success-subtle text-success-fg',
  warning: 'bg-warning-subtle text-warning-fg',
  danger: 'bg-danger-subtle text-danger-fg',
  accent: 'bg-accent-subtle text-accent-fg',
}

const RIGHT_CHIP_CLASS =
  'ui-select__right-chip inline-block min-w-0 max-w-[8.5rem] truncate rounded-xs px-1.5 py-0.5 text-2xs font-medium leading-none'

const RIGHT_META_CLASS =
  'ui-select__right-meta inline-block min-w-0 max-w-[8.5rem] truncate font-mono text-2xs font-medium leading-none'

function hasRightContent(option: NormalizedOption | undefined): boolean {
  return Boolean(option?.rightLabel || option?.rightMeta)
}

function rightToneClass(option: NormalizedOption): string {
  return RIGHT_TONE_CLASSES[option.rightTone ?? 'neutral']
}

function isSelected(option: NormalizedOption): boolean {
  return String(option.value) === String(props.modelValue ?? '')
}

function optionSearchText(option: NormalizedOption): string {
  const value = props.searchValue ? option.value : undefined
  return [option.label, value, option.group, option.rightLabel, option.rightMeta, option.searchText]
    .filter((part) => part !== undefined && part !== null)
    .join(' ')
    .toLowerCase()
}

function visibleIndexFor(option: NormalizedOption): number {
  return normalized.value.findIndex((candidate) => candidate.value === option.value)
}

function optionId(option: NormalizedOption): string {
  return `${listboxId.value}-option-${visibleIndexFor(option)}`
}

function visibleActiveOptions(): NormalizedOption[] {
  return filteredNormalized.value.filter((option) => !option.disabled)
}

function firstEnabledIndex(): number {
  const firstVisible = visibleActiveOptions()[0]
  return firstVisible ? visibleIndexFor(firstVisible) : 0
}

function setActiveFromSelection(): void {
  const selected = selectedIndex.value
  const selectedVisible =
    selected >= 0 &&
    !normalized.value[selected]?.disabled &&
    filteredNormalized.value.some((option) => option.value === normalized.value[selected]?.value)
  activeIndex.value = selectedVisible ? selected : firstEnabledIndex()
}

function searchInput() {
  return menuRef.value?.querySelector<HTMLInputElement>('input[aria-label="Search options"]')
}

function setOpen(next: boolean): void {
  if (next && props.disabled) return
  if (next === open.value) return
  open.value = next
  if (next) {
    fittedHeight = null
    overlayEntry = openOverlay(() => menuRef.value, false, buttonRef.value)
    searchQuery.value = ''
    setActiveFromSelection()
    void nextTick(async () => {
      placeMenu()
      await nextTick()
      if (props.fitOptions) await fitOpeningRows()
      scrollActiveIntoMenu()
      if (props.searchable && open.value) searchInput()?.focus({ preventScroll: true })
    })
  } else {
    closeOverlay(overlayEntry)
    overlayEntry = null
  }
}

function placeMenu(): void {
  if (!open.value || !buttonRef.value || !menuRef.value || !listRef.value) return
  const rect = buttonRef.value.getBoundingClientRect()
  const margin = 8
  const gap = 4
  const below = Math.max(0, window.innerHeight - rect.bottom - gap - margin)
  const above = Math.max(0, rect.top - gap - margin)
  const menuHeight = menuRef.value.getBoundingClientRect().height
  const overflow = listRef.value.scrollHeight - listRef.value.clientHeight
  const limit = props.fitOptions ? fittedHeight ?? window.innerHeight : 288
  const desired = Math.min(limit, menuHeight + overflow)
  const upwards = desired > below && above > below
  const maxHeight = Math.min(limit, upwards ? above : below)
  const height = Math.min(desired, maxHeight)
  const width = Math.min(Math.max(160, rect.width, props.menuMinWidth ?? 0), window.innerWidth - margin * 2)
  const next = {
    left: `${Math.max(margin, Math.min(rect.left, window.innerWidth - width - margin))}px`,
    top: `${Math.max(margin, upwards ? rect.top - gap - height : rect.bottom + gap)}px`,
    width: `${width}px`, maxHeight: `${maxHeight}px`, zIndex: overlayEntry!.layer + 1,
  }
  if (JSON.stringify(next) !== JSON.stringify(menuStyle.value)) menuStyle.value = next
}

// Use the same padded viewport for opening and keyboard travel. Keep subpixel
// heights: losing part of a row can introduce a scrollbar and rewrap the labels.
function optionViewport(list: HTMLElement) {
  const rect = list.getBoundingClientRect()
  const style = getComputedStyle(list)
  const top = rect.top + (parseFloat(style.borderTopWidth) || 0) + (parseFloat(style.paddingTop) || 0)
  const bottom = rect.bottom - (parseFloat(style.borderBottomWidth) || 0) - (parseFloat(style.paddingBottom) || 0)
  return { top, bottom, height: bottom - top }
}

// Measure only the neighbors that could fit at the final menu width. Keep the
// result stable while the user filters, scrolls or moves the active option.
async function fitOpeningRows() {
  const list = listRef.value
  const menu = menuRef.value
  const active = activeOptionId.value ? document.getElementById(activeOptionId.value) : null
  if (!list || !menu || !active || !list.clientHeight) return
  // At fractional zoom the last row and list can report slightly different
  // coordinates for the same edge. Never shrink an already fitting list.
  if (list.scrollHeight <= list.clientHeight) {
    fittedHeight = Math.ceil(menu.getBoundingClientRect().height)
    placeMenu()
    return
  }
  const bounds = optionViewport(list)
  const selected = active.getBoundingClientRect()
  if (!selected.height || selected.height > bounds.height) return
  const starts = [selected.top]
  for (let row = active.previousElementSibling; row; row = row.previousElementSibling) {
    const { top } = row.getBoundingClientRect()
    if (selected.bottom - top > bounds.height) break
    starts.push(top)
  }
  // Find the largest contiguous window containing the selection. A wrapped
  // row above it may take more room than several short rows below it.
  let before = starts.length - 1
  let after = 0
  let count = before + 1
  let top = starts[before]!
  let bottom = selected.bottom
  for (let row = active.nextElementSibling; row; row = row.nextElementSibling) {
    const end = row.getBoundingClientRect().bottom
    while (before >= 0 && end - starts[before]! > bounds.height) before--
    if (before < 0) break
    after++
    if (before + after + 1 > count) {
      count = before + after + 1
      top = starts[before]!
      bottom = end
    }
  }
  const scrollTop = list.scrollTop + top - bounds.top
  fittedHeight = Math.ceil(menu.getBoundingClientRect().height - bounds.height + bottom - top)
  placeMenu()
  await nextTick()
  list.scrollTop = scrollTop
}

// Scroll only the menu; scrollIntoView can also scroll the surrounding form.
function scrollActiveIntoMenu(): void {
  const menu = listRef.value
  const option = activeOptionId.value ? document.getElementById(activeOptionId.value) : null
  if (!menu || !option) return
  const bounds = optionViewport(menu)
  const item = option.getBoundingClientRect()
  if (item.top < bounds.top) menu.scrollTop -= bounds.top - item.top
  else if (item.bottom > bounds.bottom) menu.scrollTop += item.bottom - bounds.bottom
}

function moveActive(direction: 1 | -1): void {
  const options = visibleActiveOptions()
  if (options.length === 0) return
  const currentVisibleIndex = options.findIndex((option) => visibleIndexFor(option) === activeIndex.value)
  const current = currentVisibleIndex >= 0 ? currentVisibleIndex : 0
  const next = (current + direction + options.length) % options.length
  activeIndex.value = visibleIndexFor(options[next])
  void nextTick(scrollActiveIntoMenu)
}

function selectOption(option: NormalizedOption): void {
  if (option.disabled || props.disabled) return
  emit('update:modelValue', option.value)
  emit('change', option.value)
  setOpen(false)
}

function setSearchQuery(value: string | number | null): void {
  searchQuery.value = String(value ?? '')
  if (open.value) setActiveFromSelection()
  void nextTick(scrollActiveIntoMenu)
}

function selectActiveOption(): void {
  const option =
    filteredNormalized.value.find((candidate) => visibleIndexFor(candidate) === activeIndex.value) ??
    filteredNormalized.value.find((candidate) => !candidate.disabled)
  if (option) selectOption(option)
}

function onButtonKeydown(event: KeyboardEvent): void {
  if (event.key === 'ArrowDown') {
    event.preventDefault()
    if (!open.value) setOpen(true)
    else moveActive(1)
  } else if (event.key === 'ArrowUp') {
    event.preventDefault()
    if (!open.value) setOpen(true)
    else moveActive(-1)
  } else if (event.key === 'Enter' || event.key === ' ' || event.key === 'Spacebar') {
    event.preventDefault()
    if (!open.value) setOpen(true)
    else selectActiveOption()
  }
}

function onSearchKeydown(event: KeyboardEvent): void {
  if (event.key === 'ArrowDown') {
    event.preventDefault()
    moveActive(1)
  } else if (event.key === 'ArrowUp') {
    event.preventDefault()
    moveActive(-1)
  } else if (event.key === 'Enter') {
    event.preventDefault()
    selectActiveOption()
  }
}

function onMenuKeydown(event: KeyboardEvent): void {
  if (!open.value || !isTopOverlay(overlayEntry)) return
  if (event.key === 'Escape') {
    event.preventDefault()
    event.stopImmediatePropagation()
    setOpen(false)
  } else if (event.key === 'Tab') {
    // Restore the trigger synchronously before native Tab navigation and the
    // parent dialog's trap run, so a teleported search has logical tab order.
    setOpen(false)
  } else if (event.key === 'Home' || event.key === 'End') {
    if (event.target instanceof HTMLInputElement && event.target.value) return
    event.preventDefault()
    const option = event.key === 'Home' ? visibleActiveOptions()[0] : visibleActiveOptions().at(-1)
    if (option) activeIndex.value = visibleIndexFor(option)
    void nextTick(scrollActiveIntoMenu)
  }
}

function keepMenuFocus(event: MouseEvent): void {
  const control = props.searchable ? searchInput() : buttonRef.value
  if (!control || document.activeElement !== control || event.button !== 0) return
  const target = event.target
  if (!(target instanceof Element) || target.closest('input, button')) return
  const list = listRef.value
  // The native scrollbar and the gaps between options share the list as their target.
  if (list && target === list && list.offsetWidth > list.clientWidth) {
    const x = event.clientX - list.getBoundingClientRect().left - list.clientLeft
    if (x < 0 || x >= list.clientWidth) return
  }
  event.preventDefault()
}

function onPointerDown(event: PointerEvent): void {
  if (!open.value || !isTopOverlay(overlayEntry)) return
  const root = rootRef.value
  const target = event.target as Node
  if (root && !root.contains(target) && !menuRef.value?.contains(target)) {
    // Outside clicks keep their native focus destination.
    if (overlayEntry) overlayEntry.returnFocus = null
    setOpen(false)
  }
}

onMounted(() => {
  document.addEventListener('pointerdown', onPointerDown)
  document.addEventListener('keydown', onMenuKeydown, true)
  window.addEventListener('resize', placeMenu)
  document.addEventListener('scroll', placeMenu, true)
})
onUpdated(() => {
  if (props.disabled) setOpen(false)
  else placeMenu()
})
onBeforeUnmount(() => {
  closeOverlay(overlayEntry)
  document.removeEventListener('pointerdown', onPointerDown)
  document.removeEventListener('keydown', onMenuKeydown, true)
  window.removeEventListener('resize', placeMenu)
  document.removeEventListener('scroll', placeMenu, true)
})
</script>

<template>
  <div
    ref="rootRef"
    :aria-owns="open ? menuId : undefined"
    :class="['ui-select relative inline-block min-w-0 max-w-full align-middle', block && 'w-full']"
  >
    <button
      v-bind="attrs"
      :id="controlId"
      ref="buttonRef"
      type="button"
      role="combobox"
      aria-haspopup="listbox"
      :aria-expanded="open"
      :aria-controls="listboxId"
      :aria-activedescendant="!searchable ? activeOptionId : undefined"
      :aria-invalid="controlInvalid || undefined"
      :aria-describedby="controlDescribedBy"
      :aria-required="controlRequired || undefined"
      :disabled="disabled"
      :class="[
        'ui-select__button relative flex w-full min-w-0 items-center rounded-[11px] border bg-bg-surface text-left font-[460] leading-[1.45] tracking-[-.01em] text-fg-default transition-colors duration-fast focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-focus',
        controlInvalid ? 'border-danger' : open ? 'border-focus' : 'border-default enabled:hover:border-strong',
        open && 'outline-1 -outline-offset-1 outline-focus',
        disabled ? 'cursor-not-allowed opacity-55' : 'hover:bg-bg-surface-alt',
        sizeClass,
      ]"
      @click="setOpen(!open)"
      @keydown="onButtonKeydown"
    >
      <span
        class="min-w-0 flex-1 truncate"
        :class="!selectedOption && 'text-fg-disabled'"
      >
        <slot
          name="selected"
          :option="selectedOption"
          :label="selectedLabel"
        >
          {{ selectedLabel }}
        </slot>
      </span>
      <span
        v-if="hasRightContent(selectedOption)"
        class="pointer-events-none ml-2 flex min-w-0 max-w-[50%] shrink-0 items-center gap-1.5 overflow-hidden pr-3"
      >
        <span
          v-if="selectedOption?.rightLabel"
          :class="[RIGHT_CHIP_CLASS, rightToneClass(selectedOption)]"
        >
          {{ selectedOption.rightLabel }}
        </span>
        <span
          v-if="selectedOption?.rightMeta"
          :class="[RIGHT_META_CLASS, 'text-fg-muted']"
        >
          {{ selectedOption.rightMeta }}
        </span>
      </span>
      <span
        class="pointer-events-none absolute right-[11px] top-1/2 -translate-y-1/2"
        :class="disabled ? 'text-fg-disabled' : 'text-fg-subtle'"
        aria-hidden="true"
      >
        <UiIcon
          name="chevron-up-down"
          class="ui-select__icon"
        />
      </span>
    </button>

    <Teleport to="body">
      <div
        v-if="open && !disabled"
        :id="menuId"
        ref="menuRef"
        class="ui-select__menu fixed flex flex-col overflow-x-hidden overflow-y-hidden rounded-[14px] border border-subtle bg-bg-surface p-[5px] text-left text-[13px] font-[440] text-fg-default shadow-md"
        :style="menuStyle"
        @mousedown="keepMenuFocus"
      >
        <div
          v-if="searchable"
          class="ui-select__search shrink-0 bg-bg-surface px-[3px] pt-[5px] pb-[9px]"
        >
          <UiInput
            :id="searchInputId"
            :model-value="searchQuery"
            type="search"
            size="sm"
            :placeholder="searchPlaceholder"
            aria-label="Search options"
            role="combobox"
            aria-autocomplete="list"
            :aria-expanded="open"
            :aria-controls="listboxId"
            :aria-activedescendant="activeOptionId"
            clearable
            @update:model-value="setSearchQuery"
            @keydown="onSearchKeydown"
          >
            <template #prefix>
              <UiIcon
                name="search"
                class="ui-select__icon"
              />
            </template>
          </UiInput>
        </div>
        <div
          v-show="filteredNormalized.length > 0"
          :id="listboxId"
          ref="listRef"
          role="listbox"
          class="grid min-h-0 min-w-0 auto-rows-max grid-cols-[minmax(0,1fr)] content-start gap-0.5 overflow-x-hidden overflow-y-auto overscroll-contain"
          :aria-labelledby="controlId"
        >
          <template
            v-for="[group, groupOptions] in grouped"
            :key="group ?? '_none'"
          >
            <div
              v-if="group"
              class="truncate px-2.5 pt-[9px] pb-1 text-xs font-[540] text-fg-subtle"
            >
              {{ group }}
            </div>
            <button
              v-for="option in groupOptions"
              :id="optionId(option)"
              :key="option.value"
              type="button"
              role="option"
              tabindex="-1"
              :aria-selected="isSelected(option)"
              :title="$slots.option ? undefined : option.label"
              :disabled="option.disabled"
              :class="[
                'focus-ring-inset flex min-h-[35px] w-full min-w-0 items-center justify-between gap-2 overflow-hidden rounded-[9px] px-2.5 py-2 text-left text-[13.5px] leading-[1.4]',
                option.disabled
                  ? 'cursor-not-allowed text-fg-disabled'
                  : isSelected(option)
                    ? 'bg-accent-subtle text-accent-fg font-[575]'
                    : normalized[activeIndex]?.value === option.value
                      ? 'bg-[var(--hover)] text-fg-strong'
                      : 'text-fg-default',
              ]"
              @pointermove="!option.disabled && (activeIndex = visibleIndexFor(option))"
              @pointerdown.prevent
              @click="selectOption(option)"
            >
              <span class="block min-w-0 flex-1 whitespace-normal [overflow-wrap:anywhere]">
                <slot
                  name="option"
                  :option="option"
                  :selected="isSelected(option)"
                >
                  {{ option.label }}
                </slot>
              </span>
              <span class="ml-auto flex min-w-0 max-w-[50%] shrink-0 items-center gap-1.5 overflow-hidden">
                <span
                  v-if="option.rightLabel"
                  :class="[RIGHT_CHIP_CLASS, rightToneClass(option)]"
                >
                  {{ option.rightLabel }}
                </span>
                <span
                  v-if="option.rightMeta"
                  :class="[RIGHT_META_CLASS, isSelected(option) ? 'text-accent-fg' : 'text-fg-muted']"
                >
                  {{ option.rightMeta }}
                </span>
                <UiIcon
                  v-if="isSelected(option)"
                  name="check"
                  class="ui-select__icon shrink-0"
                />
              </span>
            </button>
          </template>
        </div>
        <p
          v-if="filteredNormalized.length === 0"
          role="status"
          class="px-2 py-3 text-sm text-fg-muted"
        >
          {{ emptyLabel }}
        </p>
      </div>
    </Teleport>
  </div>
</template>

<style scoped>
.ui-select__icon {
  width: 16px;
  height: 16px;
  flex: none;
  stroke-width: 2;
}
.ui-select__button .ui-select__icon { width: 17px; height: 17px; }
.ui-select__menu { box-shadow: var(--shadow); }
.ui-select__search :deep(.ui-input) {
  background: var(--soft);
  padding-inline: 10px;
  border: 0;
  border-radius: 9px;
  min-height: 37px;
}
@media (max-width: 740px), (pointer: coarse) {
  .ui-select__button { min-height: 39px; }
  [role="option"] { min-height: 40px; }
}
</style>
