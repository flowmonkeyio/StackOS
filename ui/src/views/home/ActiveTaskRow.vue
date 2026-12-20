<script setup lang="ts">
import { computed, ref } from 'vue'
import type { SchemaActiveTaskOut } from '@/api'
import AgentUsageSummary from '@/components/domain/AgentUsageSummary.vue'
import ActiveExecutionLine from '@/components/domain/ActiveExecutionLine.vue'
import TicketProgress from '@/components/domain/TicketProgress.vue'
import WorkTime from '@/components/domain/WorkTime.vue'
import { UiBadge, UiButton, UiIcon, UiIconButton, UiSidePanel } from '@/components/ui'
import TaskPriorityBadge from '@/views/task-tracker/TaskPriorityBadge.vue'
import { deliveryControlStatus, isAutomaticDeliveryTask } from '@/lib/task-tracker/delivery'
import { homeTaskState } from './activeTaskFilters'

const props = defineProps<{ task: SchemaActiveTaskOut; global?: boolean }>()
const automated = computed(() => isAutomaticDeliveryTask(props.task))
const state = computed(() => homeTaskState(props.task))
const subtitle = computed(() => state.value.reason
  || (!props.task.active_execution && props.task.ticket_summary?.blocked_by_titles?.length
    ? `Blocked by: ${props.task.ticket_summary.blocked_by_titles.join(', ')}` : props.task.goal))
const progress = computed(() => {
  const summary = props.task.ticket_summary
  if (!summary?.status_counts) return null
  return { done: summary.status_counts.complete ?? 0, total: summary.total_count }
})
const destination = computed(() => `/projects/${props.task.project_id}/tasks?view=graph&task=${encodeURIComponent(props.task.key)}`)
const assigned = computed(() => props.task.active_execution || (automated.value && props.task.agent_stats?.last_execution) || props.task.owner)
const preview = ref(false)
</script>

<template>
  <li
    class="active-task-row"
    :class="{ 'active-task-row--automated': automated }"
  >
    <div class="active-task-row__identity">
      <RouterLink
        :to="destination"
        class="active-task-row__link focus-ring-inset"
      >
        <span class="sr-only">Open task graph </span>
        <span
          class="active-task-row__title"
          :title="task.title"
        >{{ task.title }}</span>
        <span class="sr-only">{{ global ? task.project.name + ' · ' : '' }}{{ subtitle }}</span>
      </RouterLink>
      <span class="active-task-row__facts">
        <TaskPriorityBadge :priority="task.priority_key" />
        <span class="active-task-row__source">
          <span
            v-if="global"
            class="active-task-row__project"
            :title="task.project.name"
          >{{ task.project.name }}</span>
          <span class="active-task-row__id">#{{ task.id }}</span>
        </span>
        <span
          v-if="automated && !deliveryControlStatus(task.status, task.delivery)"
          class="active-task-row__automated"
        >Automated</span>
      </span>
      <span
        class="active-task-row__goal"
        :class="{ 'text-warning-fg': state.reason && (state.scope === 'stopped' || state.scope === 'failed') }"
        :title="subtitle"
      >{{ subtitle }}</span>
    </div>
    <ActiveExecutionLine
      v-if="assigned"
      :execution="task.active_execution"
      :last-execution="automated ? task.agent_stats?.last_execution : null"
      :owner="task.owner"
      class="active-task-row__execution"
      focusable
    />
    <span
      v-else
      class="active-task-row__execution text-fg-muted"
    >
      <UiIcon
        name="user"
        :size="17"
      />Unassigned
    </span>
    <TicketProgress
      v-if="progress"
      class="ticket-data"
      :completed="progress.done"
      :total="progress.total"
    />
    <span
      v-else
      class="ticket-data text-fg-muted"
    >N/A<span class="sr-only"> tickets unavailable</span></span>
    <div class="task-meta">
      <UiBadge
        class="task-state"
        :tone="state.badge.tone"
        dot
        variant="outline"
      >
        {{ state.badge.label }}
      </UiBadge>
      <WorkTime
        class="task-time"
        :item="task"
        :execution="task.active_execution"
      />
    </div>
    <UiIconButton
      size="sm"
      class="task-preview"
      :aria-label="'More about ' + task.title"
      @click="preview = true"
    >
      <UiIcon
        name="more"
        :size="19"
      />
    </UiIconButton>
    <AgentUsageSummary
      v-if="automated"
      class="active-task-row__usage"
      :metrics="task.agent_stats"
      :active="!!task.active_execution"
      compact
      inline
    />
    <UiSidePanel
      v-if="preview"
      v-model="preview"
      :title="task.title"
      :description="task.project.name + ' · #' + task.id"
    >
      <div class="grid gap-4">
        <div class="flex items-center gap-3">
          <UiBadge
            :tone="state.badge.tone"
            dot
          >
            {{ state.badge.label }}
          </UiBadge>
          <TaskPriorityBadge :priority="task.priority_key" />
        </div>
        <p v-if="task.goal">
          {{ task.goal }}
        </p>
        <p
          v-if="subtitle && subtitle !== task.goal"
          class="text-warning-fg"
        >
          {{ subtitle }}
        </p>
        <ActiveExecutionLine
          v-if="assigned"
          :item="task"
          :execution="task.active_execution"
          :last-execution="automated ? task.agent_stats?.last_execution : null"
          :owner="task.owner"
          detailed
        />
        <p v-else>
          Unassigned
        </p>
        <p v-if="progress">
          {{ progress.done }} of {{ progress.total }} tickets complete
        </p>
        <AgentUsageSummary
          v-if="automated"
          :metrics="task.agent_stats"
          :active="!!task.active_execution"
          compact
        />
      </div>
      <template #footer>
        <RouterLink
          v-slot="{ href, navigate }"
          :to="`/projects/${task.project_id}/tasks?detail=${encodeURIComponent(task.key)}`"
          custom
        >
          <UiButton
            :href="href"
            @click="navigate"
          >Task details</UiButton>
        </RouterLink>
        <RouterLink
          v-slot="{ href, navigate }"
          :to="destination"
          custom
        >
          <UiButton
            :href="href"
            variant="primary"
            icon-right="arrow-right"
            @click="navigate"
          >Open graph</UiButton>
        </RouterLink>
      </template>
    </UiSidePanel>
  </li>
</template>

<style scoped>
.active-task-row {
  position: relative;
  display: grid;
  grid-template-columns: var(--task-columns);
  gap: 6px var(--task-gap);
  align-items: center;
  padding: 11px var(--task-pad);
  color: var(--text);
  font-size: 13px;
  border-top: 1px solid var(--line);
  font-variant-numeric: tabular-nums;
}
.active-task-row:has(.active-task-row__link:hover) { background: var(--soft); }
.active-task-row__identity, .active-task-row__link { display: grid; min-width: 0; }
.active-task-row__identity { row-gap: 5px; }
.active-task-row__link { color: var(--text); text-decoration: none; line-height: 1.4; }
.active-task-row__link::after { content: ''; position: absolute; inset: 0; }
.active-task-row__link:focus-visible::after { outline: 2px solid var(--focus); outline-offset: -3px; border-radius: 10px; }
.active-task-row__title { overflow-wrap: anywhere; text-wrap: balance; font-size: 13.5px; font-weight: 540; line-height: 1.38; letter-spacing: -.01em; }
/* Keep the full title and facts free to wrap. Stop reasons have one line and a full preview in More. */
.active-task-row--automated .active-task-row__identity { grid-template-rows: auto auto 16px; row-gap: 3px; }
.active-task-row__goal { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-size: 11.5px; line-height: 16px; }
.active-task-row__goal:not(.text-warning-fg) { position: absolute; width: 1px; height: 1px; clip-path: inset(50%); overflow: hidden; }
.active-task-row__facts { display: flex; flex-wrap: wrap; min-width: 0; gap: 4px 9px; align-items: baseline; color: var(--muted); font-size: 12px; line-height: 1.45; }
.active-task-row__facts :deep(.ui-badge) {
  padding: 1px 6px;
  background: color-mix(in srgb, currentColor 10%, transparent);
  border-radius: var(--radius-xs);
  font-size: 11px;
  line-height: 1.42;
  font-weight: 550;
}
.active-task-row__source { display: flex; gap: 9px; align-items: last baseline; min-width: 0; overflow-wrap: anywhere; }
.active-task-row__project { min-width: 0; font-weight: 490; text-wrap: pretty; }
.active-task-row__id { display: flex; align-items: center; gap: 9px; flex: none; }
.active-task-row__project + .active-task-row__id { max-width: max(8ch, 75%); }
.active-task-row__project + .active-task-row__id::before {
  content: '';
  flex: none;
  width: 2px;
  height: 2px;
  border-radius: var(--radius-full);
  background: currentColor;
  opacity: .75;
}
/* Current, Last and assigned identities keep their position when the live indicator leaves. */
.active-task-row__execution {
  position: relative;
  display: grid;
  grid-template-columns: 19px minmax(0, 1fr);
  grid-template-rows: 32px 16px;
  align-items: start;
  width: 100%;
  font-size: 12px;
  line-height: 16px;
  gap: 2px 6px;
}
.active-task-row__execution :deep(.active-execution-line__logo) { width: 19px; height: 19px; }
.active-task-row__execution :deep(.active-execution-line__activity) { grid-column: 2; margin: 0; min-width: 0; justify-items: start; }
.active-task-row__execution :deep(.ui-tooltip__bubble) { max-width: min(290px, 63cqw); }
.ticket-data { font-weight: 540; }
.task-meta { display: contents; }
.task-time { width: auto; justify-content: flex-start; }
.task-state { justify-self: start; border: 0; padding-inline: 0; }
.task-preview { position: relative; }
.active-task-row__usage { grid-column: 1 / -1; max-width: 540px; position: relative; }
/* Give all three inline counts room for a value such as 987.65M, with equal trace widths. */
@container (width > 330px) {
  .active-task-row__usage :deep(.agent-usage-summary__metric dd) { grid-template-columns: 9ch minmax(0, 1fr); }
}
@container active-tasks (max-width: 825px) {
  .active-task-row { font-size: 12px; }
  .active-task-row__title { font-size: 13px; }
}
@container active-tasks (max-width: 599px) {
  .active-task-row__identity { grid-area: 1 / 1; }
  .ticket-data { grid-area: 1 / 2; text-align: right; }
  .task-preview { grid-area: 1 / 3; }
  .active-task-row__execution { grid-area: 2 / 1 / 3 / -1; grid-template-columns: 19px minmax(0, 1fr) 82px; grid-template-rows: 32px; }
  .active-task-row__execution :deep(.active-execution-line__activity) { grid-area: 1 / 3; justify-items: end; }
  .task-meta { grid-area: 3 / 1 / 4 / -1; display: grid; grid-template-columns: 100px minmax(0, 1fr); align-items: center; gap: 8px; }
}
@container active-tasks (max-width: 340px) {
  .active-task-row__facts, .active-task-row__source, .active-task-row__id { column-gap: 6px; }
  .active-task-row__usage { gap: 6px; }
}
</style>
