<script setup lang="ts">
import { computed, ref } from 'vue'
import { UiButton, UiCheckbox, UiPopover } from '@/components/ui'
import type { TrackerStatus } from '@/lib/task-tracker/types'
import type { GraphBlockFilter } from './viewTypes'

const props = defineProps<{
  statusRows: Array<{ key: TrackerStatus; label: string; count: number }>
  statusFilters: TrackerStatus[]
  blockRows: Array<{ key: GraphBlockFilter; label: string; count: number }>
  blockFilters: GraphBlockFilter[]
}>()
const emit = defineEmits<{
  apply: [statuses: TrackerStatus[], blocks: GraphBlockFilter[]]
}>()
const open = ref(false)
const statuses = ref(new Set<TrackerStatus>())
const blocks = ref(new Set<GraphBlockFilter>())
const label = computed(() => {
  const selected = [
    ...props.statusRows.filter(item => props.statusFilters.includes(item.key)),
    ...props.blockRows.filter(item => props.blockFilters.includes(item.key)),
  ]
  return selected.length > 1 ? `${selected.length} filters` : selected[0]?.label ?? 'Filter tickets'
})

function start(value: boolean) {
  if (value) {
    statuses.value = new Set(props.statusFilters)
    blocks.value = new Set(props.blockFilters)
  }
  open.value = value
}

function apply(clear = false) {
  open.value = false
  emit('apply', clear ? [] : [...statuses.value], clear ? [] : [...blocks.value])
}
</script>

<template>
  <UiPopover
    :model-value="open"
    :width="310"
    aria-label="Filter tickets"
    @update:model-value="start"
  >
    <template #trigger="{ toggle }">
      <UiButton
        data-popover-trigger
        size="sm"
        icon-left="filter"
        :aria-expanded="open"
        @click="toggle"
      >
        {{ label }}
      </UiButton>
    </template>
    <form
      class="grid gap-3 p-3"
      @submit.prevent="apply()"
    >
      <fieldset class="grid gap-1">
        <legend class="mb-2 text-sm font-medium">
          Ticket status
        </legend>
        <div
          v-for="item in statusRows"
          :key="item.key"
          class="flex items-center justify-between text-sm"
        >
          <UiCheckbox
            :label="item.label"
            :model-value="statuses.has(item.key)"
            @change="$event ? statuses.add(item.key) : statuses.delete(item.key)"
          />
          <span class="text-fg-muted tabular-nums">{{ item.count }}</span>
        </div>
      </fieldset>
      <fieldset class="grid gap-1">
        <legend class="mb-2 text-sm font-medium">
          Dependencies
        </legend>
        <div
          v-for="item in blockRows"
          :key="item.key"
          class="flex items-center justify-between text-sm"
        >
          <UiCheckbox
            :label="item.label"
            :model-value="blocks.has(item.key)"
            @change="$event ? blocks.add(item.key) : blocks.delete(item.key)"
          />
          <span class="text-fg-muted tabular-nums">{{ item.count }}</span>
        </div>
      </fieldset>
      <p
        v-if="blocks.has('blocked')"
        class="text-xs text-fg-muted"
      >
        Immediate prerequisites stay visible.
      </p>
      <div class="flex flex-wrap justify-between gap-2">
        <UiButton
          size="sm"
          variant="ghost"
          @click="apply(true)"
        >
          Clear filters
        </UiButton>
        <UiButton
          type="submit"
          variant="primary"
        >
          Apply filters
        </UiButton>
      </div>
    </form>
  </UiPopover>
</template>
