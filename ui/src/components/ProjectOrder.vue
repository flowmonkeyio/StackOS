<script setup lang="ts">
import { computed, nextTick, onUpdated, ref } from 'vue'
import UiDropdownMenu, { type DropdownItem } from '@/components/ui/UiDropdownMenu.vue'
import UiIcon from '@/components/ui/UiIcon.vue'
import UiReorderHandle from '@/components/ui/UiReorderHandle.vue'
import UiReorderList from '@/components/ui/UiReorderList.vue'
import type { ReorderHandleBindings, ReorderMove } from '@/components/ui/verticalReorder'
import type { Project } from '@/stores/projects'

const props = defineProps<{
  items: Project[]
  ordered: boolean
  disabled?: boolean
  picker?: boolean
  portalTarget?: HTMLElement
}>()
const emit = defineEmits<{
  rename: [id: number]
  delete: [id: number]
  move: [move: ReorderMove]
}>()
const canMove = computed(() => props.ordered && !props.disabled && props.items.length > 1)
const list = ref<{ $el: HTMLElement } | null>(null)
const menuTarget = computed(() => props.portalTarget ?? document.body)
const shortcuts: Record<string, string> = { ArrowUp: 'up', ArrowDown: 'down', Home: 'top', End: 'bottom' }

function actions(project: Project, handle: ReorderHandleBindings): DropdownItem[] {
  const moves = props.ordered ? ['top', 'up', 'down'].map(key => handle.items.find(item => item.key === key)!) : []
  return [
    { key: 'rename', label: 'Rename project…', icon: 'edit', disabled: props.disabled, onSelect: () => emit('rename', project.id) },
    ...(moves.length ? [{ key: 'move-divider', as: 'separator' as const }, ...moves] : []),
    { key: 'delete-divider', as: 'separator' },
    { key: 'delete', label: 'Delete project…', icon: 'trash', tone: 'danger', disabled: props.disabled, onSelect: () => emit('delete', project.id) },
  ]
}

function shortcut(event: KeyboardEvent, handle: ReorderHandleBindings) {
  const action = shortcuts[event.key]
  if (!event.altKey || !action || !canMove.value || event.defaultPrevented) return
  event.preventDefault()
  event.stopPropagation()
  const option = handle.items.find(item => item.key === action)
  if (!option?.disabled) option?.onSelect?.()
}

// UiReorderList returns focus to the grip after persistence. Keep repeated
// arrow presses on the moved row, including when it reaches a boundary.
let pendingFocus: { id: string; step?: string } | null = null
function move(intent: ReorderMove) {
  if (!canMove.value) return
  pendingFocus = { id: intent.itemKey, step: (document.activeElement as HTMLElement | null)?.dataset.step }
  emit('move', intent)
  restore()
}
function restore() {
  void nextTick(() => {
    if (!pendingFocus || props.disabled) return
    const { id, step } = pendingFocus
    pendingFocus = null
    const row = list.value?.$el.querySelector('[data-reorder-key="' + id + '"]') as HTMLElement | null
    if (!row) return
    if (step) {
      const target = row.querySelector<HTMLButtonElement>('[data-step="' + step + '"]:enabled')
        ?? row.querySelector<HTMLButtonElement>('[data-step]:enabled')
      target?.focus({ preventScroll: true })
    }
    if (!props.picker) row.scrollIntoView?.({ block: 'nearest', inline: 'nearest' })
  })
}
onUpdated(() => { if (pendingFocus) restore() })
</script>

<template>
  <UiReorderList
    ref="list"
    class="project-order overflow-x-hidden overflow-y-auto"
    :class="{ picker, editable: ordered && items.length > 1 }"
    :items="items"
    :item-key="(p: Project) => String(p.id)"
    :item-label="(p: Project) => p.name"
    :item-version="(p: Project) => String(p.is_active)"
    :scope-key="picker ? 'project-switcher' : 'project-directory'"
    :disabled="!canMove"
    @move="move"
  >
    <template #default="{ item, handle }">
      <div
        class="ordered-row"
        @keydown="shortcut($event, handle)"
      >
        <UiReorderHandle
          v-if="ordered && items.length > 1"
          v-bind="handle"
          :portal-target="menuTarget"
          class="project-grip"
          title="Drag or use Alt with Up, Down, Home or End"
        />
        <slot :project="item" />
        <UiDropdownMenu
          :items="actions(item, handle)"
          :portal-target="menuTarget"
          placement="bottom-end"
          :aria-label="`Actions for ${item.name}`"
        >
          <template #trigger="{ toggle, open }">
            <button
              type="button"
              data-dropdown-trigger
              class="row-action focus-ring-inset"
              :aria-label="`Actions for ${item.name}`"
              :aria-expanded="open"
              aria-haspopup="menu"
              :disabled="disabled"
              @click="toggle"
            >
              <UiIcon
                name="more"
                class="size-5"
              />
            </button>
          </template>
        </UiDropdownMenu>
        <div
          v-if="ordered && items.length > 1"
          class="order-steps"
        >
          <button
            v-for="step in handle.items.slice(0, 2)"
            :key="step.key"
            type="button"
            class="row-action focus-ring-inset"
            :data-step="step.key"
            :disabled="step.disabled"
            :aria-label="`Move ${item.name} ${step.key}`"
            :title="`${step.label} · Alt + ${step.key === 'up' ? 'Up' : 'Down'}`"
            @click="step.onSelect?.()"
          >
            <UiIcon
              :name="step.key === 'up' ? 'chevron-up' : 'chevron-down'"
              class="size-4"
            />
          </button>
        </div>
      </div>
    </template>
  </UiReorderList>
</template>

<style scoped>
.project-order { --reorder-gap: 0px; min-width: 0; }
.project-order:not(.picker) { overflow: visible; }
.ordered-row { display: grid; align-items: center; grid-template-columns: minmax(0, 1fr) 34px; gap: 6px; padding-inline: var(--inset); }
.editable .ordered-row { grid-template-columns: 28px minmax(0, 1fr) 34px 62px; padding-inline: 6px 12px; }
.project-order:not(.picker) .ordered-row { border-top: 1px solid var(--line); }
.ordered-row:hover { background: color-mix(in srgb, var(--soft) 75%, transparent); }
.project-grip { color: var(--faint); justify-self: center; }
.project-grip, .project-grip :deep(.ui-reorder-handle__button) { width: 28px; height: 44px; }
.project-grip :deep(.ui-reorder-handle__dots) { top: calc(50% - 8px); left: calc(50% - 11px); }
.project-grip :deep(.ui-reorder-handle__dots:last-child) { left: calc(50% - 5px); }
.row-action { display: grid; place-items: center; width: 32px; height: 34px; border-radius: 10px; color: var(--muted); }
.project-grip :deep(button:hover:enabled), .row-action:hover:enabled { background: var(--hover); color: var(--text); }
.row-action:disabled { color: var(--line-strong); }
.order-steps { display: flex; align-items: center; gap: 2px; }
.order-steps .row-action { width: 30px; height: 32px; }
.picker { margin-inline: -6px; }
.picker .ordered-row { border-radius: 13px; gap: 2px; padding-inline: 2px; }
.picker.editable .ordered-row { grid-template-columns: 28px minmax(0,1fr) 32px 30px; }
.picker .ordered-row:has([aria-current=true]) { background: var(--soft); }
.picker .order-steps { flex-direction: column; gap: 0; }
.picker .order-steps .row-action { height: 28px; }
@container (max-width: 1040px) {
  .project-order:not(.picker) .ordered-row { align-items: start; padding-block: 13px; }
}
@container (max-width: 570px) {
  .project-order.editable:not(.picker) .ordered-row { grid-template-columns: 28px minmax(0, 1fr) 32px 32px; padding-inline: 3px 7px; gap: 3px; }
  .project-order:not(.picker) .order-steps { flex-direction: column; }
}
@media (pointer: coarse) {
  .ordered-row .order-steps .row-action, .ordered-row .row-action { min-height: 36px; }
}
</style>
