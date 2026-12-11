<script setup lang="ts">
import { computed } from 'vue'
import { UiBadge, UiButton, UiCallout } from '@/components/ui'
import StatusBadge from '@/components/StatusBadge.vue'
import AgentUsageSummary from '@/components/domain/AgentUsageSummary.vue'
import ActiveExecutionLine from '@/components/domain/ActiveExecutionLine.vue'
import TaskDeliveryStop from '@/components/domain/TaskDeliveryStop.vue'
import { isAutomaticDeliveryTask, taskDeliveryState } from '@/lib/task-tracker/delivery'
import type { TrackerTask, TrackerTicket } from '@/lib/task-tracker/types'

const props = withDefaults(
  defineProps<{
    task: TrackerTask
    tickets: TrackerTicket[]
    completedCount: number
    readOnly?: boolean
  }>(),
  {
    readOnly: false,
  },
)

defineEmits<{
  (e: 'openTicket', ticket: TrackerTicket): void
}>()

const delivery = computed(() => taskDeliveryState(props.task))
const stoppedTicket = computed(
  () => props.tickets.find((row) => row.key === delivery.value?.ticketKey) ?? null,
)
</script>

<template>
  <div class="flex flex-wrap items-center gap-3 text-sm text-fg-muted">
    <StatusBadge
      :domain="delivery?.status === 'stopped' ? 'delivery' : 'tracker'"
      :status="delivery?.status === 'stopped' ? 'stopped' : task.status"
    />
    <UiBadge
      v-if="isAutomaticDeliveryTask(task)"
      tone="info"
    >
      Automated
    </UiBadge>
    <!-- With no execution, ActiveExecutionLine already shows the owner as the assignment. -->
    <span
      v-if="task.active_execution || task.agent_stats?.last_execution || !task.owner"
      aria-label="Task owner"
    >Owner <span class="text-fg-default">{{ task.owner ?? 'Unassigned' }}</span></span>
    <span>{{ completedCount }} of {{ tickets.length }} tickets complete</span>
  </div>
  <AgentUsageSummary
    v-if="!readOnly && isAutomaticDeliveryTask(task)"
    :metrics="task.agent_stats"
    :active="!!task.active_execution"
    compact
    aria-label="Task total usage"
    title="Task total usage"
  />
  <ActiveExecutionLine
    v-if="!readOnly"
    :item="task"
    :execution="task.active_execution"
    :last-execution="task.agent_stats?.last_execution"
    :owner="task.owner"
    detailed
    focusable
  />
  <UiCallout
    v-if="!readOnly && delivery?.status === 'stopped'"
    tone="warning"
    density="compact"
  >
    <details class="text-sm">
      <summary class="focus-ring flex cursor-pointer items-center gap-3 rounded-xs">
        <span class="min-w-0 flex-1 line-clamp-2 break-words text-fg-default">{{ delivery?.reason || 'No reason was recorded.' }}</span>
        <span class="shrink-0 text-fg-link">View details</span>
      </summary>
      <TaskDeliveryStop
        class="mt-3"
        :delivery="delivery"
        :tickets="tickets"
        detailed
      />
      <UiButton
        v-if="stoppedTicket"
        size="sm"
        variant="ghost"
        @click="$emit('openTicket', stoppedTicket)"
      >
        View ticket
      </UiButton>
    </details>
  </UiCallout>
</template>
