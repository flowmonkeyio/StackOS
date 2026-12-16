<script setup lang="ts">
import { computed, ref } from 'vue'
import { UiButton } from '@/components/ui'
import InspectableDetailDrawer from '@/components/InspectableDetailDrawer.vue'
import type { TrackerTask, TrackerTicket } from '@/lib/task-tracker/types'
import TrackerTicketDetailContent from './TrackerTicketDetailContent.vue'

const props = defineProps<{
  modelValue: boolean
  ticket: TrackerTicket | null
  tickets?: TrackerTicket[]
  parentTask?: TrackerTask | null
  title: string
  description?: string
  loading?: boolean
  error?: string | null
}>()

const emit = defineEmits<{
  (e: 'update:modelValue', value: boolean): void
  (e: 'retry'): void
}>()

// Browsing related tickets in the drawer leaves the selected graph node or edge intact.
const relatedKey = ref('')
const rows = computed(() => props.tickets?.filter(row => row.task_key === props.ticket?.task_key) ?? [])
const selected = computed(() => rows.value.find(row => row.key === relatedKey.value) ?? props.ticket)
const position = computed(() => rows.value.findIndex(row => row.key === selected.value?.key))
function inspect(row: TrackerTicket | undefined) {
  if (row) relatedKey.value = row.key
}
function close() {
  relatedKey.value = ''
  emit('update:modelValue', false)
}
</script>

<template>
  <InspectableDetailDrawer
    :model-value="modelValue"
    :title="selected?.title ?? title"
    :description="selected ? `Ticket #${selected.id} · ${selected.key}` : description"
    size="lg"
    :has-detail="Boolean(ticket || loading || error)"
    empty-title="No ticket selected"
    empty-description="Pick a ticket from the graph."
    @update:model-value="!$event && close()"
  >
    <TrackerTicketDetailContent
      :key="selected?.key"
      :ticket="selected"
      :tickets="rows"
      :parent-task="parentTask"
      :error="error"
      :loading="loading"
      @open="inspect"
      @retry="$emit('retry')"
    />
    <template #footer>
      <UiButton
        variant="secondary"
        size="sm"
        @click="close"
      >
        Close
      </UiButton>
      <template v-if="position >= 0">
        <UiButton
          variant="secondary"
          size="sm"
          aria-label="Previous ticket"
          icon-left="chevron-left"
          :disabled="position === 0"
          @click="inspect(rows[position - 1])"
        >
          Previous
        </UiButton>
        <UiButton
          variant="primary"
          size="sm"
          aria-label="Next ticket"
          icon-right="chevron-right"
          :disabled="position >= rows.length - 1"
          @click="inspect(rows[position + 1])"
        >
          Next
        </UiButton>
      </template>
    </template>
  </InspectableDetailDrawer>
</template>
