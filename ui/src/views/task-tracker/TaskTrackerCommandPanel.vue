<script setup lang="ts">
import { UiBadge, UiButton, UiSelect, UiToolbar } from '@/components/ui'
import TrackerBoardFilterBar from './TrackerBoardFilterBar.vue'
import AgentUsageSummary from '@/components/domain/AgentUsageSummary.vue'
import TicketProgress from '@/components/domain/TicketProgress.vue'
import RunAbortAction from '@/components/domain/RunAbortAction.vue'
import type { RunAbortTarget } from '@/composables/useRunAbort'
import UsageLiveIndicator from '@/components/domain/UsageLiveIndicator.vue'
import { computed, ref } from 'vue'
import { executionStatus } from '@/lib/task-tracker/execution'
import type { ActiveExecution } from '@/lib/task-tracker/types'
import { deliveryControlStatus, type TaskDeliveryState } from '@/lib/task-tracker/delivery'
import type { DropdownItem } from '@/components/ui/UiDropdownMenu.vue'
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
  deliveryActions?: DropdownItem[]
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
          :block="false"
          :menu-min-width="754"
          fit-options
          :disabled="!indexAvailable || !tasksCount"
          searchable
          search-placeholder="Search by title, number or status"
          :placeholder="indexAvailable && tasksCount ? 'Select a task' : 'Tasks'"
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
            v-if="taskAutomated && !deliveryControlStatus(taskStatus ?? '', taskDelivery)"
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
          <span
            v-if="completedCount != null && totalCount != null"
            class="tracker-command-panel__completion"
          >
            <TicketProgress
              :completed="completedCount"
              :total="totalCount"
            />
            <span aria-hidden="true"> complete</span>
          </span>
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
          :items="deliveryActions"
          :label="deliveryActions?.length ? 'Task actions' : undefined"
          :trigger-text="deliveryActions?.length ? 'Actions' : undefined"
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
  gap: 10px 20px;
  width: 100%;
  padding: 12px var(--inset) 8px;
  border-radius: var(--graph-header-radius, var(--radius));
  background: var(--panel);
}
.tracker-command-panel__task {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  justify-items: start;
  gap: 4px;
  flex: 1 1 320px;
  min-width: 0;
}
.tracker-command-panel__task :deep(.ui-select__button) {
  min-height: 36px;
  margin-inline-start: -8px;
  width: calc(100% + 8px);
  border-color: transparent;
  padding: 3px 36px 3px 8px;
  background-color: transparent;
}
.tracker-command-panel__task :deep(.ui-select__button:is(:enabled:hover, [aria-expanded=true])) {
  background-color: var(--soft);
}
.tracker-command-panel__task :deep(.ui-select__button > [aria-hidden=true]) {
  display: grid;
  place-items: center;
  right: 5px;
  width: 24px;
  height: 24px;
  border-radius: var(--radius-full);
  background: var(--soft);
  color: var(--text);
}
.tracker-command-panel__task :deep(.ui-select__button:is(:enabled:hover, [aria-expanded=true]) > [aria-hidden=true]) {
  background: var(--hover);
}
.tracker-command-panel__task :deep(.ui-select__button > .truncate) { display: flex; align-items: baseline; gap: 8px; }
.tracker-command-panel__task strong {
  min-width: 0;
  font-size: 18px;
  line-height: 1.3;
  font-weight: 590;
  letter-spacing: -.025em;
  white-space: normal;
  overflow-wrap: anywhere;
  text-wrap: pretty;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}
.tracker-command-panel__task :deep(.ui-select__button > :has(.ui-select__right-chip)) { display: none; }
.muted-number, .tracker-command-panel__progress {
  font-size: 13px;
  font-variant-numeric: tabular-nums;
  color: var(--muted);
}
.muted-number { font-family: var(--font-mono); }
.tracker-command-panel__progress { display: flex; align-items: center; flex-wrap: wrap; gap: 6px 8px; min-width: 0; }
.tracker-command-panel__progress :deep(.usage-live-indicator-slot:empty) { display: none; }
.tracker-command-panel__completion { display: flex; align-items: center; gap: 4px; min-width: 0; }
.tracker-command-panel__completion :deep(.ticket-progress__track) { flex: none; width: clamp(64px, 8cqw, 112px); }
.tracker-command-panel__completion :deep(.ticket-progress__count) { min-width: 0; color: var(--text); font-weight: 550; }
.tracker-command-panel__option { font-size: 14px; }
.tracker-command-panel__usage { flex: 0 1 285px; min-width: 0; }
.task-buttons { margin-left: auto; }
@container (width > 900px) {
  .tracker-command-panel__context { flex-wrap: nowrap; }
  .task-buttons { flex: none; }
}
@container (min-width: 1060px) {
  .tracker-command-panel__task:has(+ .task-buttons) {
    grid-template-columns: minmax(0, 1fr) auto;
    gap: 16px;
    align-items: center;
  }
  .tracker-command-panel__progress { gap: 12px; }
}
@container (max-width: 900px) {
  .tracker-command-panel__context { gap: 8px 12px; padding-block: 8px; }
  .tracker-command-panel__task strong { font-size: 16px; }
  .tracker-command-panel__task:has(+ .tracker-command-panel__usage) { flex-basis: 100%; }
}
@container (min-width: 630px) and (max-width: 900px) {
  .tracker-command-panel__context:has(.tracker-command-panel__usage) {
    display: grid;
    grid-template-columns: minmax(0, 1fr) 236px;
    gap: 2px 12px;
  }
  .tracker-command-panel__task:has(+ .tracker-command-panel__usage) { display: contents; }
  .tracker-command-panel__task:has(+ .tracker-command-panel__usage) :deep(.ui-select) { justify-self: start; }
  .tracker-command-panel__usage { grid-area: 2 / 2; }
  .tracker-command-panel__usage + .task-buttons { grid-area: 1 / 2; }
}
@container (max-width: 545px) {
  .tracker-command-panel__task { flex-basis: 100%; }
  .tracker-command-panel__task strong { -webkit-line-clamp: 3; }
  .task-buttons { width: 100%; }
  .task-buttons > :first-child { flex: 1; }
  .tracker-command-panel__completion :deep(.ticket-progress__track) { width: 50px; }
}
</style>

<style>
.ui-select__menu:has(.tracker-command-panel__option) {
  container-type: inline-size;
  [role="listbox"] { margin-block: 4px; }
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
