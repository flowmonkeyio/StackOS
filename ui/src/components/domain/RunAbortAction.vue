<script setup lang="ts">
import { computed, inject, onBeforeUnmount, onBeforeUpdate } from 'vue'
import { UiButton, UiDropdownMenu, UiIcon } from '@/components/ui'
import type { DropdownItem, UiDropdownMenuProps } from '@/components/ui/UiDropdownMenu.vue'
import { canAbortRun, runAbortPageKey, useRunAbort, type RunAbortTarget } from '@/composables/useRunAbort'

const props = withDefaults(defineProps<{
  target: RunAbortTarget | null
  /** Row-owned reads report whether the refreshed projection was accepted. */
  refreshAfterAbort?: () => Promise<boolean>
  /** Used only when the original menu has retired and focus was lost. */
  restoreFocus?: () => void
  /** Board task actions share the same menu even when no run is available. */
  items?: DropdownItem[]
  label?: string
  triggerText?: string
  /** Footer consumers open inward; other consumers keep their existing placement. */
  placement?: UiDropdownMenuProps['placement']
}>(), { placement: 'bottom-end', items: () => [], label: undefined, triggerText: undefined, refreshAfterAbort: undefined, restoreFocus: undefined })
const emit = defineEmits<{ refresh: [] }>()
const { pending, show, reconcile, retire } = useRunAbort()
const page = inject(runAbortPageKey, null)
const current = () => props.target
onBeforeUpdate(() => reconcile(current))
onBeforeUnmount(() => retire(current))
const menuItems = computed<DropdownItem[]>(() => canAbortRun(props.target) ? [
  ...props.items,
  ...(props.items.length ? [{ key: 'before-abort', as: 'separator' as const }] : []),
  { key: 'abort', label: pending.value ? 'Aborting…' : 'Abort run', icon: 'circle-slash', tone: 'danger', disabled: pending.value, onSelect: select },
] : props.items)
function select() {
  show(current, props.refreshAfterAbort ?? (() => emit('refresh')), page, props.restoreFocus)
}
</script>

<template>
  <UiDropdownMenu
    v-if="menuItems.length"
    :items="menuItems"
    :placement="placement"
    :aria-label="label ?? 'Run actions'"
  >
    <template #trigger="{ toggle, open, menuId }">
      <UiButton
        data-dropdown-trigger
        :size="triggerText && placement === 'bottom-end' ? 'md' : 'sm'"
        :variant="triggerText ? 'secondary' : 'ghost'"
        :icon-only="!triggerText"
        :icon-right="triggerText ? (placement === 'top-end' ? 'chevron-up' : 'chevron-down') : undefined"
        aria-haspopup="menu"
        :aria-expanded="open"
        :aria-controls="open ? menuId : undefined"
        :aria-label="label ?? `Run actions for ${target?.title}`"
        :disabled="pending && !items.length"
        @click.stop="toggle"
      >
        <template v-if="triggerText">
          {{ triggerText }}
        </template>
        <UiIcon
          v-else
          name="more"
          class="h-4 w-4"
        />
      </UiButton>
    </template>
  </UiDropdownMenu>
</template>
