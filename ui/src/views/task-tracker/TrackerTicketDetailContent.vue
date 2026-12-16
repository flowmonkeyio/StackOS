<script setup lang="ts">
import { computed } from 'vue'

import {
  UiBadge,
  UiButton,
  UiCallout,
  UiLoadingState,
  UiJsonBlock,
  UiMetadataStrip,
} from '@/components/ui'
import StatusBadge from '@/components/StatusBadge.vue'
import AgentUsageSummary from '@/components/domain/AgentUsageSummary.vue'
import ActiveExecutionLine from '@/components/domain/ActiveExecutionLine.vue'
import TaskDeliveryStop from '@/components/domain/TaskDeliveryStop.vue'
import { formatDateTime, sanitizeForDisplay } from '@/lib/stackos/json'
import { isAutomaticDeliveryTask, taskDeliveryState } from '@/lib/task-tracker/delivery'
import type { TrackerTask, TrackerTicket } from '@/lib/task-tracker/types'

import { isGraphBlockedTicket } from './viewModel'
import { hasJsonObject } from './detailUtils'

const props = defineProps<{
  ticket: TrackerTicket | null
  parentTask?: TrackerTask | null
  tickets?: TrackerTicket[]
  backToTask?: boolean
  busy?: boolean
  loading?: boolean
  error?: string | null
}>()

defineEmits<{ open: [ticket: TrackerTicket]; back: []; retry: [] }>()
const siblings = computed(() => props.tickets?.filter(item => item.task_key === props.ticket?.task_key) ?? [])
const position = computed(() => siblings.value.findIndex(item => item.key === props.ticket?.key))
const relations = computed(() => {
  const ticket = props.ticket
  if (!ticket) return []
  const rows = new Map(siblings.value.map(item => [item.key, item]))
  const groups = [
    { label: 'Depends on', keys: ticket.dependency_keys },
    { label: 'Blocked by', keys: ticket.blocked_by },
    { label: 'Next tickets', keys: siblings.value.filter(item => item.dependency_keys.includes(ticket.key)).map(item => item.key) },
  ]
  return groups.filter(group => group.keys.length).map(group => ({
    label: group.label === 'Next tickets' && group.keys.length === 1 ? 'Next ticket' : group.label,
    links: group.keys.map(key => ({ key, row: rows.get(key) })),
  }))
})
const delivery = computed(() => props.parentTask?.key === props.ticket?.task_key ? taskDeliveryState(props.parentTask) : null)

const ticketFacts = computed(() => {
  const ticket = props.ticket
  if (!ticket) return []
  return [
    { label: 'Task', value: ticket.task_key, mono: true },
    { label: 'Assignee', value: ticket.assignee ?? '-' },
    { label: 'Priority', value: ticket.priority_key, mono: true },
    { label: 'Lane', value: ticket.lane_key, mono: true },
    { label: 'Kind', value: ticket.kind, mono: true },
    { label: 'Source', value: ticket.source_kind, mono: true },
    { label: 'Updated', value: formatDateTime(ticket.updated_at) },
  ]
})

const ticketTraceFacts = computed(() => {
  const ticket = props.ticket
  if (!ticket) return []
  return [
    { label: 'Run plan', value: ticket.run_plan_id ?? '-' },
    { label: 'Run', value: ticket.run_id ?? '-' },
    { label: 'Step', value: ticket.run_plan_step_id ?? '-' },
    { label: 'Parent', value: ticket.parent_ticket_key ?? '-' },
    { label: 'Created', value: formatDateTime(ticket.created_at) },
    { label: 'Claimed', value: ticket.claimed_at ? formatDateTime(ticket.claimed_at) : '-' },
    { label: 'Completed', value: ticket.completed_at ? formatDateTime(ticket.completed_at) : '-' },
  ]
})

const hasTicketJson = computed(() => {
  const ticket = props.ticket
  if (!ticket) return false
  return [
    ticket.completion_evidence_json,
    ticket.source_json,
    ticket.context_json,
    ticket.metadata_json,
  ].some(hasJsonObject)
})

const isWorkflowLinked = computed(() => {
  const ticket = props.ticket
  if (!ticket) return false
  return Boolean(ticket.run_plan_id || ticket.run_plan_step_id || ticket.run_id)
})

function countLabel(count: number, label: string) {
  return `${count} ${label}${count === 1 ? '' : 's'}`
}
</script>

<template>
  <UiLoadingState
    v-if="loading"
    :inline="Boolean(ticket)"
    :label="ticket ? 'Updating ticket details…' : 'Loading ticket details…'"
  />
  <UiCallout
    v-if="error"
    :tone="ticket ? 'warning' : 'danger'"
  >
    {{ error }}
    <UiButton
      variant="secondary"
      size="sm"
      :loading="loading"
      @click="$emit('retry')"
    >
      Retry
    </UiButton>
  </UiCallout>
  <div
    v-if="ticket"
    class="ticket-view min-w-0 space-y-5 [overflow-wrap:anywhere]"
  >
    <div class="flex flex-wrap items-center gap-2">
      <StatusBadge
        domain="tracker"
        :status="ticket.status"
      />
      <UiBadge
        v-if="isGraphBlockedTicket(ticket)"
        tone="warning"
      >
        Blocked
      </UiBadge>
      <UiBadge
        v-if="isWorkflowLinked"
        tone="accent"
      >
        Run plan linked
      </UiBadge>
      <span
        v-if="position >= 0"
        class="ml-auto text-sm text-fg-muted"
      >Ticket {{ position + 1 }} of {{ siblings.length }}</span>
    </div>
    <TaskDeliveryStop
      v-if="delivery?.ticketKey === ticket.key"
      :delivery="delivery"
      :tickets="siblings.length ? siblings : [ticket]"
      detailed
    />
    <UiCallout
      v-if="isGraphBlockedTicket(ticket)"
      tone="warning"
      density="compact"
    >
      {{ ticket.blocker_reason || 'Waiting for a prerequisite.' }}
    </UiCallout>
    <section
      v-if="ticket.outcome"
      class="ticket-view__outcome"
    >
      <h3>Outcome</h3>
      <p class="whitespace-pre-wrap">
        {{ ticket.outcome }}
      </p>
    </section>
    <section v-if="ticket.goal">
      <h3>{{ ticket.active_execution ? 'Current step' : 'Summary' }}</h3>
      <p>{{ ticket.goal }}</p>
    </section>
    <AgentUsageSummary
      v-if="parentTask?.key === ticket.task_key && isAutomaticDeliveryTask(parentTask)"
      :metrics="ticket.agent_stats"
      :active="!!ticket.active_execution"
      compact
      aria-label="Ticket total usage"
      title="Ticket total usage"
    />
    <ActiveExecutionLine
      v-if="ticket.active_execution || ticket.work_duration?.total_seconds != null"
      :item="ticket"
      :execution="ticket.active_execution"
      :owner="ticket.assignee"
      detailed
      focusable
    />
    <section>
      <h3>Relationships</h3>
      <dl>
        <dt>Task</dt>
        <dd>
          <UiButton
            v-if="parentTask && backToTask"
            variant="link"
            :disabled="busy"
            @click="$emit('back')"
          >
            #{{ parentTask.id }} · {{ parentTask.title }}
          </UiButton>
          <span v-else-if="parentTask">#{{ parentTask.id }} · {{ parentTask.title }}</span>
          <span v-else>{{ ticket.task_key }}</span>
        </dd>
        <template v-if="ticket.run_plan_id">
          <dt>Run plan</dt>
          <dd>#{{ ticket.run_plan_id }}</dd>
        </template>
        <template
          v-for="group in relations"
          :key="group.label"
        >
          <dt>{{ group.label }}</dt>
          <dd class="grid gap-1">
            <template
              v-for="link in group.links"
              :key="link.key"
            >
              <UiButton
                v-if="link.row"
                variant="link"
                icon-right="chevron-right"
                :disabled="busy"
                :title="link.key"
                @click="$emit('open', link.row)"
              >
                {{ link.row.title }}
              </UiButton>
              <span v-else>{{ link.key }}</span>
            </template>
          </dd>
        </template>
        <template v-if="ticket.reference_count || ticket.link_count">
          <dt>Related</dt>
          <dd>{{ countLabel(ticket.reference_count, 'reference') }} · {{ countLabel(ticket.link_count, 'link') }}</dd>
        </template>
        <template v-if="!ticket.outcome">
          <dt>Outcome</dt>
          <dd>No outcome recorded yet.</dd>
        </template>
      </dl>
    </section>
    <details
      v-if="ticket.definition_of_done_json.length || ticket.expected_changes_json.length || ticket.allowed_paths_json.length || ticket.constraints_json.length"
    >
      <summary class="focus-ring">
        Definition of done and constraints
      </summary>
      <section
        v-if="ticket.definition_of_done_json.length || ticket.expected_changes_json.length"
        class="grid gap-4 py-3"
      >
        <div
          v-if="ticket.definition_of_done_json.length"
          class="space-y-2"
        >
          <h3 class="t-h3 text-fg-strong">
            Definition of done
          </h3>
          <ul class="grid gap-1.5 text-sm leading-5 text-fg-default">
            <li
              v-for="item in ticket.definition_of_done_json"
              :key="item"
              class="rounded-sm bg-bg-surface-alt px-2 py-1"
            >
              {{ item }}
            </li>
          </ul>
        </div>
        <div
          v-if="ticket.expected_changes_json.length"
          class="space-y-2"
        >
          <h3 class="t-h3 text-fg-strong">
            Expected changes
          </h3>
          <ul class="grid gap-1.5 text-sm leading-5 text-fg-default">
            <li
              v-for="item in ticket.expected_changes_json"
              :key="item"
              class="rounded-sm bg-bg-surface-alt px-2 py-1"
            >
              {{ item }}
            </li>
          </ul>
        </div>
      </section>

      <section
        v-if="ticket.allowed_paths_json.length || ticket.constraints_json.length"
        class="grid gap-4 py-3"
      >
        <div
          v-if="ticket.allowed_paths_json.length"
          class="space-y-2"
        >
          <h3 class="t-h3 text-fg-strong">
            Allowed paths
          </h3>
          <ul class="grid gap-1.5 text-xs leading-5 text-fg-default">
            <li
              v-for="item in ticket.allowed_paths_json"
              :key="item"
              class="break-all rounded-sm bg-bg-surface-alt px-2 py-1 font-mono"
            >
              {{ item }}
            </li>
          </ul>
        </div>
        <div
          v-if="ticket.constraints_json.length"
          class="space-y-2"
        >
          <h3 class="t-h3 text-fg-strong">
            Constraints
          </h3>
          <ul class="grid gap-1.5 text-sm leading-5 text-fg-default">
            <li
              v-for="item in ticket.constraints_json"
              :key="item"
              class="rounded-sm bg-bg-surface-alt px-2 py-1"
            >
              {{ item }}
            </li>
          </ul>
        </div>
      </section>
    </details>
    <details>
      <summary class="focus-ring">
        Technical details
      </summary>
      <UiMetadataStrip
        :items="ticketFacts"
        aria-label="Ticket core metadata"
      />
      <details class="rounded-sm border border-subtle bg-bg-surface px-2.5 py-1.5">
        <summary class="focus-ring cursor-pointer rounded-xs text-xs font-medium text-fg-muted">
          Trace
        </summary>
        <UiMetadataStrip
          class="mt-2"
          :items="ticketTraceFacts"
          aria-label="Ticket trace metadata"
        />
      </details>
      <p v-if="ticket.dependency_keys.length">
        Dependency keys · {{ ticket.dependency_keys.join(', ') }}
      </p>
      <p v-if="ticket.blocked_by.length">
        Blocked by · {{ ticket.blocked_by.join(', ') }}
      </p>
    </details>
    <details v-if="hasTicketJson">
      <summary class="focus-ring cursor-pointer rounded-xs text-xs font-medium text-fg-muted">
        Raw metadata
      </summary>
      <div class="mt-3 space-y-4">
        <div
          v-if="hasJsonObject(ticket.completion_evidence_json)"
          class="space-y-2"
        >
          <p class="text-xs font-medium text-fg-muted">
            Completion evidence
          </p>
          <UiJsonBlock
            :data="sanitizeForDisplay(ticket.completion_evidence_json)"
            density="compact"
            max-height="16rem"
            wrap
          />
        </div>
        <div
          v-if="hasJsonObject(ticket.source_json)"
          class="space-y-2"
        >
          <p class="text-xs font-medium text-fg-muted">
            Source
          </p>
          <UiJsonBlock
            :data="sanitizeForDisplay(ticket.source_json)"
            density="compact"
            max-height="16rem"
            wrap
          />
        </div>
        <div
          v-if="hasJsonObject(ticket.context_json)"
          class="space-y-2"
        >
          <p class="text-xs font-medium text-fg-muted">
            Context
          </p>
          <UiJsonBlock
            :data="sanitizeForDisplay(ticket.context_json)"
            density="compact"
            max-height="16rem"
            wrap
          />
        </div>
        <div
          v-if="hasJsonObject(ticket.metadata_json)"
          class="space-y-2"
        >
          <p class="text-xs font-medium text-fg-muted">
            Metadata
          </p>
          <UiJsonBlock
            :data="sanitizeForDisplay(ticket.metadata_json)"
            density="compact"
            max-height="16rem"
            wrap
          />
        </div>
      </div>
    </details>
  </div>
</template>

<style scoped>
.ticket-view h3 { font-size: 16px; line-height: 1.35; font-weight: 590; letter-spacing: -.02em; color: var(--text); }
.ticket-view p { margin-top: 8px; font-size: 14px; line-height: 1.58; }
.ticket-view__outcome { padding: 14px 16px; border-radius: 16px; background: var(--soft); }
.ticket-view section > dl { display: grid; grid-template-columns: minmax(75px, 23%) minmax(0, 1fr); gap: 12px; align-items: baseline; margin-top: 14px; font-size: 13.5px; }
.ticket-view dt { color: var(--muted); }
.ticket-view dd { margin: 0; }
.ticket-view dd :deep(.ui-button) { justify-content: flex-start; padding: 0; text-align: left; font-size: 13.5px; white-space: normal; }
.ticket-view dd :deep(.ui-button__label) { white-space: normal; overflow-wrap: anywhere; }
.ticket-view > details { border-top: 1px solid var(--line); padding-top: 10px; }
.ticket-view > details + details { margin-top: 10px; }
.ticket-view > details > summary { cursor: pointer; font-size: 14px; font-weight: 545; color: var(--text); line-height: 2; border-radius: var(--radius-sm); }
.ticket-view > details[open] > summary { margin-bottom: 10px; }
</style>
