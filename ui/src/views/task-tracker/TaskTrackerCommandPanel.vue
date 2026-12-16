<script setup lang="ts">
import { UiBadge, UiButton, UiSelect, UiToolbar } from '@/components/ui'
import TrackerBoardFilterBar from './TrackerBoardFilterBar.vue'
import AgentUsageSummary from '@/components/domain/AgentUsageSummary.vue'
import RunAbortAction from '@/components/domain/RunAbortAction.vue'
import type { RunAbortTarget } from '@/composables/useRunAbort'
import UsageLiveIndicator from '@/components/domain/UsageLiveIndicator.vue'
import { computed, ref } from 'vue'
import { executionStatus } from '@/lib/task-tracker/execution'
import type { ActiveExecution } from '@/lib/task-tracker/types'
import type { TaskDeliveryState } from '@/lib/task-tracker/delivery'
import type { AgentStatsMetrics } from '@/lib/agentActivity'
import type { TrackerSelectOption, TrackerTaskSelectOption, ViewMode } from './viewTypes'
import type { BoardFilterClause, BoardFilterField, BoardFilterState } from './boardFilters'

const props = defineProps<{
  viewMode: ViewMode
  activeTaskKey: string
  taskOptions: TrackerTaskSelectOption[]
  workflowOptions: TrackerSelectOption[]
  assigneeOptions: TrackerSelectOption[]
  taskRowsCount: number
  tasksCount: number
  indexAvailable: boolean
  boardFilters: BoardFilterState
  taskAvailable: boolean
  taskId?: number
  taskStatus?: string
  completedCount?: number
  totalCount?: number
  activeExecution?: ActiveExecution | null
  taskAgentStats?: AgentStatsMetrics | null
  taskAutomated?: boolean
  taskDelivery?: TaskDeliveryState | null
  abortTarget?: RunAbortTarget | null
}>()
defineEmits<{
  (e: 'taskSelect', value: string | number | null): void
  (e: 'update:filter', value: BoardFilterClause): void
  (e: 'removeFilter', field: BoardFilterField): void
  (e: 'update:display', changes: Partial<Pick<BoardFilterState, 'completed' | 'hideEmptyColumns'>>): void
  (e: 'openTaskDetail'): void
  (e: 'clear'): void
  (e: 'refresh'): void
}>()
const state = computed(() => executionStatus(props.taskStatus ?? 'not-started', props.activeExecution, props.taskDelivery))
const picker = ref<InstanceType<typeof UiSelect>>()
defineExpose({ focusPicker: () => picker.value?.focus() })
</script>

<template>
  <UiToolbar
    aria-label="Work view controls"
    class="tracker-command-panel"
    :class="{ 'tracker-command-panel--graph': viewMode === 'graph' }"
    variant="plain"
  >
    <TrackerBoardFilterBar
      v-if="viewMode === 'board'"
      :filters="boardFilters"
      :workflow-options="workflowOptions"
      :assignee-options="assigneeOptions"
      :task-rows-count="taskRowsCount"
      :tasks-count="tasksCount"
      :index-available="indexAvailable"
      @update:filter="$emit('update:filter', $event)"
      @remove-filter="$emit('removeFilter', $event)"
      @update:display="$emit('update:display', $event)"
      @clear="$emit('clear')"
    >
      <slot />
    </TrackerBoardFilterBar>
    <div
      v-else
      class="tracker-command-panel__context"
    >
      <div class="tracker-command-panel__task">
        <UiSelect
          ref="picker"
          :model-value="activeTaskKey"
          :options="taskOptions"
          :menu-min-width="754"
          fit-options
          :disabled="!indexAvailable || !tasksCount"
          searchable
          search-placeholder="Search by title, number or status"
          placeholder="Select a task"
          aria-label="Selected task"
          @change="$emit('taskSelect', $event)"
        >
          <template #selected="{ label }">
            <span
              v-if="taskId"
              class="muted-number"
            >#{{ taskId }}</span>
            <strong :title="label">{{ label.replace(/^#\d+\s/, '') }}</strong>
          </template>
          <template #option="{ option }">
            <span class="tracker-command-panel__option">{{ option.label }}</span>
          </template>
        </UiSelect>
        <div
          v-if="taskAvailable"
          class="tracker-command-panel__progress"
          :title="taskDelivery?.reason ?? undefined"
        >
          <UiBadge
            v-if="taskAutomated"
            tone="info"
          >
            Automated
          </UiBadge>
          <UiBadge
            :tone="state.tone"
            dot
          >
            {{ state.label }}
          </UiBadge>
          <UsageLiveIndicator :active="!!activeExecution" />
          <span>{{ completedCount ?? 0 }}/{{ totalCount ?? 0 }} complete</span>
        </div>
      </div>
      <AgentUsageSummary
        v-if="taskAvailable && taskAutomated"
        class="tracker-command-panel__usage"
        :metrics="taskAgentStats"
        :active="!!activeExecution"
        compact
        aria-label="Lifetime task usage"
        title="Lifetime task usage"
      />
      <div class="task-buttons flex items-center gap-1">
        <UiButton
          variant="secondary"
          icon-left="file-text"
          :disabled="!taskAvailable"
          @click="$emit('openTaskDetail')"
        >
          Task details
        </UiButton>
        <RunAbortAction
          :target="abortTarget ?? null"
          @refresh="$emit('refresh')"
        />
      </div>
    </div>
  </UiToolbar>
</template>

<style scoped>
.tracker-command-panel { flex: none; flex-wrap: nowrap; min-width: 0; container-type: inline-size; }
.tracker-command-panel__context {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 14px 18px;
  width: 100%;
  padding: 14px 20px;
  border-radius: var(--radius);
  background: var(--panel);
}
.tracker-command-panel__task { display: grid; flex: 1 1 285px; min-width: 0; gap: 6px; }
.tracker-command-panel__task :deep(.ui-select__button) {
  min-height: 34px;
  margin-inline-start: -8px;
  width: calc(100% + 8px);
  border-color: transparent;
  padding: 2px 30px 2px 8px;
  background-color: transparent;
}
.tracker-command-panel__task :deep(.ui-select__button:hover) { color: var(--accent); }
.tracker-command-panel__task :deep(.ui-select__button > .truncate) { display: flex; align-items: baseline; gap: 8px; }
.tracker-command-panel__task strong {
  min-width: 0;
  font-size: 17px;
  line-height: 1.4;
  font-weight: 620;
  letter-spacing: -.025em;
  text-overflow: ellipsis;
  overflow: hidden;
}
.tracker-command-panel__task :deep(.ui-select__button > :has(.ui-select__right-chip)) { display: none; }
.muted-number, .tracker-command-panel__progress {
  font-size: 13px;
  font-variant-numeric: tabular-nums;
  color: var(--muted);
}
.tracker-command-panel__progress { display: flex; align-items: center; flex-wrap: wrap; gap: 6px 9px; }
.tracker-command-panel__option { font-size: 14px; }
.tracker-command-panel__usage { flex: 0 1 285px; min-width: 0; }
.task-buttons { margin-left: auto; }
@container (max-width: 805px) {
  .tracker-command-panel__context { gap: 12px; padding: 12px 16px; }
  .tracker-command-panel__task:has(+ .tracker-command-panel__usage) { flex-basis: 100%; }
}
@container (max-width: 545px) {
  .tracker-command-panel__task { flex-basis: 100%; }
  .tracker-command-panel__task strong { white-space: normal; overflow-wrap: anywhere; display: -webkit-box; -webkit-line-clamp: 3; -webkit-box-orient: vertical; }
  .task-buttons { width: 100%; }
  .task-buttons > :first-child { flex: 1; }
}
</style>

<style>
.ui-select__menu:has(.tracker-command-panel__option) {
  container-type: inline-size;
  [role="listbox"] { grid-auto-rows: max-content; padding-block: 4px; }
  [role="option"] { min-height: 48px; gap: 12px; padding: 10px; }
  .ui-select__right-chip { font-size: 12px; padding: 5px 9px; border-radius: 99px; }
  .ui-select__right-meta { font: inherit; font-size: 13px; font-variant-numeric: tabular-nums; }
  [role="option"] > :last-child { gap: 12px; }
  @container (max-width: 565px) {
    [role="option"] { min-height: 68px; flex-direction: column; gap: 6px; align-items: stretch; }
    [role="option"] > :first-child { flex: none; }
    [role="option"] > :last-child { max-width: 100%; margin: 0; }
    .ui-select__right-meta { margin-left: auto; }
  }
}
</style>
