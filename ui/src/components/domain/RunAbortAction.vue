<script setup lang="ts">
import { computed } from 'vue'
import { UiDropdownMenu, UiIcon, UiIconButton } from '@/components/ui'
import type { DropdownItem, UiDropdownMenuProps } from '@/components/ui/UiDropdownMenu.vue'
import { useRunAbort, type RunAbortTarget } from '@/composables/useRunAbort'

const props = withDefaults(defineProps<{
  target: RunAbortTarget | null
  /** Board task actions share the same menu even when no run is available. */
  items?: DropdownItem[]
  label?: string
  /** Footer consumers open inward; other consumers keep their existing placement. */
  placement?: UiDropdownMenuProps['placement']
}>(), { placement: 'bottom-end', items: () => [], label: undefined })
const emit = defineEmits<{ refresh: [] }>()
const { pending, show } = useRunAbort()
const available = computed(() => props.target && !['aborted', 'failed', 'complete', 'completed', 'skipped'].includes(props.target.status))
const menuItems = computed<DropdownItem[]>(() => available.value ? [
  ...props.items,
  { key: 'abort', label: pending.value ? 'Aborting…' : 'Abort run', tone: 'danger', disabled: pending.value, onSelect: select },
] : props.items)
function select() {
  if (!props.target || pending.value) return
  show(props.target, () => emit('refresh'))
}
</script>

<template>
  <UiDropdownMenu
    v-if="menuItems.length"
    :items="menuItems"
    :placement="placement"
    :aria-label="label ?? 'Run actions'"
  >
    <template #trigger="{ toggle }">
      <UiIconButton
        data-dropdown-trigger
        size="sm"
        :aria-label="label ?? `Run actions for ${target?.title}`"
        :disabled="pending && !items.length"
        @click.stop="toggle"
      >
        <UiIcon
          name="more"
          class="h-4 w-4"
        />
      </UiIconButton>
    </template>
  </UiDropdownMenu>
</template>
