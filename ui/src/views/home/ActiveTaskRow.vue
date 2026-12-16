<script setup lang="ts">
import { computed, ref } from 'vue'
import type { SchemaActiveTaskOut } from '@/api'
import AgentUsageSummary from '@/components/domain/AgentUsageSummary.vue'
import ActiveExecutionLine from '@/components/domain/ActiveExecutionLine.vue'
import WorkTime from '@/components/domain/WorkTime.vue'
import { UiBadge, UiButton, UiIcon, UiIconButton, UiSidePanel } from '@/components/ui'
import TaskPriorityBadge from '@/views/task-tracker/TaskPriorityBadge.vue'
import { isAutomaticDeliveryTask, taskDeliveryState } from '@/lib/task-tracker/delivery'
import { executionStatus } from '@/lib/task-tracker/execution'

const props = defineProps<{ task: SchemaActiveTaskOut; global?: boolean }>()
const automated = computed(() => isAutomaticDeliveryTask(props.task))
const delivery = computed(() => taskDeliveryState(props.task))
const state = computed(() => executionStatus(props.task.status, props.task.active_execution, delivery.value))
const subtitle = computed(() => delivery.value?.reason
  || (!props.task.active_execution && props.task.ticket_summary?.blocked_by_titles?.length
    ? `Blocked by: ${props.task.ticket_summary.blocked_by_titles.join(', ')}` : props.task.goal))
const progress = computed(() => {
  const summary = props.task.ticket_summary
  if (!summary?.status_counts) return null
  const done = summary.status_counts.complete ?? 0
  const total = summary.total_count
  // Show one segment per ticket when possible. Large tasks keep the exact
  // fraction in the label and proportional fill in a bounded track.
  return { done, total, segments: Math.min(total, 18) }
})
const destination = computed(() => `/projects/${props.task.project_id}/tasks?view=graph&task=${encodeURIComponent(props.task.key)}`)
const assigned = computed(() => props.task.active_execution || (automated.value && props.task.agent_stats?.last_execution) || props.task.owner)
const preview = ref(false)
</script>

<template>
  <li class="active-task-row">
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
        <span
          v-if="global"
          class="active-task-row__project"
          :title="task.project.name"
        >{{ task.project.name }}</span>
        <span>#{{ task.id }}</span>
        <TaskPriorityBadge :priority="task.priority_key" />
        <span v-if="automated">Automated</span>
      </span>
      <span
        class="active-task-row__goal"
        :class="{ 'text-warning-fg': delivery?.reason }"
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
    <div
      v-if="progress"
      class="ticket-data"
      :title="`${progress.done} of ${progress.total} tickets complete`"
    >
      <span
        v-if="progress.total"
        class="ticket-meter"
        aria-hidden="true"
      >
        <i
          v-for="n in progress.segments"
          :key="n"
          :class="{ done: n * progress.total <= progress.done * progress.segments }"
          :style="{ '--part': Math.min(1, Math.max(0, progress.done * progress.segments / progress.total - n + 1)) * 100 + '%' }"
        />
      </span>
      <span>{{ progress.done }}<span class="text-fg-muted">/{{ progress.total }}</span><span class="sr-only"> tickets complete</span></span>
    </div>
    <span
      v-else
      class="ticket-data text-fg-muted"
    >N/A<span class="sr-only"> tickets unavailable</span></span>
    <div class="task-meta">
      <UiBadge
        class="task-state"
        :tone="state.tone"
        dot
        variant="outline"
      >
        {{ state.label }}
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
            :tone="state.tone"
            dot
          >
            {{ state.label }}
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
.active-task-row__link { color: var(--text); text-decoration: none; line-height: 1.4; }
.active-task-row__link::after { content: ''; position: absolute; inset: 0; }
.active-task-row__link:focus-visible::after { outline: 2px solid var(--focus); outline-offset: -3px; border-radius: 10px; }
.active-task-row__goal { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.active-task-row__title { overflow-wrap: anywhere; font-size: 13.5px; font-weight: 540; letter-spacing: -.012em; }
.active-task-row__project, .active-task-row__goal, .active-task-row__facts { color: var(--muted); font-size: 11.5px; }
.active-task-row__project { min-width: 0; overflow-wrap: anywhere; }
.active-task-row__goal:not(.text-warning-fg) { position: absolute; width: 1px; height: 1px; clip-path: inset(50%); }
.active-task-row__facts { display: flex; flex-wrap: wrap; min-width: 0; gap: 2px 7px; align-items: center; }
.active-task-row__facts > :not(.active-task-row__project) { flex: none; }
.active-task-row__facts :deep(.ui-badge) { padding: 0; background: transparent; font-size: inherit; }
.active-task-row__execution { position: relative; display: grid; grid-template-columns: auto minmax(0, 1fr); width: 100%; font-size: 12px; gap: 3px 6px; }
.active-task-row__execution :deep(.active-execution-line__logo) { width: 19px; height: 19px; }
.active-task-row__execution :deep(.active-execution-line__activity) { grid-column: 2; margin: 0; min-width: 0; justify-items: start; }
.active-task-row__execution :deep(.ui-tooltip__bubble) { max-width: min(290px, 63cqw); }
.ticket-data, .ticket-meter { display: flex; align-items: center; gap: 8px; }
.ticket-data { font-weight: 540; flex-wrap: wrap; }
.ticket-meter { width: clamp(59px, 9cqw, 106px); gap: 1.5px; }
.ticket-meter i { flex: 1; height: 15px; border-radius: 2.5px; background: var(--chart-lite); overflow: hidden; }
.ticket-meter i::before { display: block; content: ''; width: var(--part); height: 100%; background: var(--chart-tickets); }
.task-meta { display: contents; }
.task-time { width: auto; justify-content: flex-start; }
.task-state { justify-self: start; border: 0; padding-inline: 0; }
.task-preview { position: relative; }
.active-task-row__usage { grid-column: 1 / 4; max-width: 540px; position: relative; }
@container active-tasks (max-width: 825px) {
  .active-task-row { font-size: 12px; }
  .active-task-row__title { font-size: 13px; }
  .ticket-data { gap: 5px; }
  .ticket-meter { width: 59px; }
}
@container active-tasks (max-width: 599px) {
  .active-task-row__facts { flex-wrap: wrap; gap: 2px 6px; }
  .active-task-row__identity { grid-area: 1 / 1 / 2 / 3; }
  .active-task-row__execution { grid-area: 2 / 1 / 3 / 3; }
  .task-meta { grid-area: 3 / 1 / 4 / 3; display: flex; flex-wrap: wrap; align-items: center; gap: 2px 10px; }
  .ticket-data { grid-area: 1 / 3 / 4 / 4; display: grid; justify-items: end; }
  .ticket-meter { width: 54px; gap: 1px; }
  .ticket-meter i { height: 11px; }
  .task-preview { grid-area: 1 / 4 / 4 / 5; }
  .active-task-row__usage { grid-column: 1 / -1; }
}
@container active-tasks (max-width: 340px) {
  .active-task-row { padding-inline: 7px; }
}
</style>
