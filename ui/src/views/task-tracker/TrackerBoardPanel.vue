<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, onUpdated, ref } from 'vue'
import { useVisibleMetricDemand } from './useVisibleMetricDemand'
import { UiBadge, UiDropdownMenu, UiIcon, UiReorderList, UiReorderHandle } from '@/components/ui'
import type { DropdownItem } from '@/components/ui/UiDropdownMenu.vue'
import { boardColumnStatus } from '@/design/status'
import AgentUsageSummary from '@/components/domain/AgentUsageSummary.vue'
import ActiveExecutionLine from '@/components/domain/ActiveExecutionLine.vue'
import RunAbortAction from '@/components/domain/RunAbortAction.vue'
import { taskRunAbortTarget } from '@/composables/useRunAbort'
import type { BoardColumn } from '@/lib/task-tracker/types'
import { isTerminalTrackerStatus } from '@/lib/task-tracker/status'
import { canPlaceTask, type BoardPlacement } from './useTaskBoardEdits'
import { isAutomaticDeliveryTask, taskDeliveryState } from '@/lib/task-tracker/delivery'
import { activeExecutionTitle, executionStatus } from '@/lib/task-tracker/execution'
import { sanitizeForDisplay } from '@/lib/stackos/json'
import { humanLabel } from '@/views/library/viewModel'
import type { TaskProgressRow } from './viewTypes'
import TaskPriorityBadge from './TaskPriorityBadge.vue'
import { taskPriorities, type TaskPriority } from './taskPriority'
import type { BoardMove } from './useTaskBoardEdits'

const props = withDefaults(defineProps<{
  rows: TaskProgressRow[]; selectedTaskKey?: string; hideEmptyColumns?: boolean
  editPending?: boolean; editPendingColumns?: string[]; editError?: string | null; interactionKey?: string
  metricsActive?: boolean
  metricDemandEnabled?: boolean
}>(), { metricsActive: true, selectedTaskKey: undefined, editPendingColumns: undefined, editError: null, interactionKey: undefined })
const emit = defineEmits<{
  (e: 'openTask', key: string): void; (e: 'refresh'): void
  (e: 'openGraph', key: string): void
  (e: 'move', move: BoardMove): void
  (e: 'priority', edit: { taskKey: string; priority: TaskPriority }): void
  (e: 'place', edit: { taskKey: string; boardColumn: BoardPlacement }): void
  (e: 'metricDemand', keys: string[]): void
  (e: 'navigation', state: { previous: boolean; next: boolean }): void
}>()
const root = ref<HTMLElement | null>(null)
const demand = useVisibleMetricDemand(root, '[data-task-key]', node => node.dataset.taskKey,
  keys => emit('metricDemand', keys), () => props.metricsActive !== false)
const demanded = computed(() => new Set(demand.keys.value))
const columns = computed(() => (Object.keys(boardColumnStatus) as BoardColumn[]).map((status) => ({
  status,
  rows: props.rows.filter((row) => row.task.board_column === status),
})).filter(column => !props.hideEmptyColumns || column.rows.length))

let resize: ResizeObserver | undefined
let step = 0
let previous = false, next = false
function measure() {
  const board = root.value
  if (!board?.clientWidth || !props.metricsActive) return
  const lanes = board.querySelectorAll<HTMLElement>('.tracker-board__column')
  const width = lanes[0] && lanes[1] ? lanes[1].offsetLeft - lanes[0].offsetLeft : 0
  if (width && step && step !== width) board.scrollLeft = Math.round(board.scrollLeft / step) * width
  step = width
  const canBack = board.scrollLeft > 2
  const canNext = board.scrollLeft + board.clientWidth + 2 < board.scrollWidth
  if (canBack === previous && canNext === next) return
  previous = canBack
  next = canNext
  emit('navigation', { previous, next })
}
function moveBy(direction: number) {
  const board = root.value
  if (!board || !step) return
  board.scrollLeft = (Math.round(board.scrollLeft / step) + direction) * step
  measure()
}
function focusInPlace(event: MouseEvent) {
  if (event.currentTarget instanceof HTMLElement) event.currentTarget.focus({ preventScroll: true })
}
onMounted(() => {
  if (root.value && typeof ResizeObserver !== 'undefined') {
    resize = new ResizeObserver(measure)
    resize.observe(root.value)
  }
  measure()
})
onUpdated(measure)
onBeforeUnmount(() => resize?.disconnect())
defineExpose({ moveBy, focusBoard: () => root.value?.focus({ preventScroll: true }) })

function state(row: TaskProgressRow) {
  return executionStatus(row.task.status, isTerminalTrackerStatus(row.task.status) ? null : row.task.active_execution,
    isTerminalTrackerStatus(row.task.status) ? null : taskDeliveryState(row.task))
}
function subtitle(row: TaskProgressRow): string {
  if (row.task.status === 'deferred') {
    const scope = row.task.metadata_json?.delivery_scope
    if (scope && typeof scope === 'object' && 'resume_condition' in scope && typeof scope.resume_condition === 'string') return `Resume when: ${sanitizeForDisplay(scope.resume_condition)}`
  }
  const reason = isTerminalTrackerStatus(row.task.status) ? null : taskDeliveryState(row.task)?.reason
  const summary = reason || row.task.goal
  if (summary) return String(sanitizeForDisplay(summary))
  const template = row.task.source_json?.template_key
  return row.task.source_kind === 'workflow' && typeof template === 'string'
    ? humanLabel(template.split('.').at(-1) ?? '') : ''
}
function blocker(row: TaskProgressRow): string | null {
  if (row.task.active_execution) return null
  const titles = row.blockedByTitles
  return titles.length ? `Blocked by: ${titles.join(', ')}` : null
}

function columnPending(status: string): boolean {
  return props.editPendingColumns?.includes(status) ?? Boolean(props.editPending)
}
const rowKey = (row: TaskProgressRow) => row.key
const rowLabel = (row: TaskProgressRow) => `task #${row.id}`
// Titles, usage, heartbeats and their updated_at values do not change drag eligibility.
const rowVersion = (row: TaskProgressRow) => JSON.stringify([row.task.project_id, row.task.tracker_id, row.task.status, row.task.board_column, row.task.lane_key, row.task.order_index, row.task.priority_key])
function priorityItems(row: TaskProgressRow) {
  const items: DropdownItem[] = taskPriorities.map(priority => ({ key: priority, label: priority.toUpperCase(), disabled: columnPending(row.task.board_column!) || row.task.priority_key === priority,
    onSelect: () => emit('priority', { taskKey: row.key, priority }) }))
  if (canPlaceTask(row.task)) {
    const boardColumn = row.task.board_column === 'backlog' ? 'todo' : 'backlog'
    items.push({ key: 'place', label: `Move to ${boardColumnStatus[boardColumn].label}`, disabled: columnPending(row.task.board_column!),
      onSelect: () => emit('place', { taskKey: row.key, boardColumn }) })
  }
  return [...items, { key: 'details', label: 'Task details', disabled: false, onSelect: () => emit('openTask', row.key) }]
}
function taskActions(row: TaskProgressRow, moves: DropdownItem[]): DropdownItem[] {
  return [
    { key: 'task', label: 'Task details', icon: 'file-text', onSelect: () => emit('openTask', row.key) },
    { key: 'graph', label: 'View graph', icon: 'git-branch', onSelect: () => emit('openGraph', row.key) },
    {
      key: 'priority', label: 'Change priority', disabled: columnPending(row.task.board_column!),
      onSelect: () => {
        const card = [...root.value?.querySelectorAll<HTMLElement>('[data-task-key]') ?? []].find(el => el.dataset.taskKey === row.key)
        card?.querySelector<HTMLButtonElement>('.tracker-board__priority')?.click()
      },
    },
    ...priorityItems(row).filter(item => item.key === 'place'),
    ...moves,
  ]
}
</script>

<template>
  <p
    v-if="editError"
    class="tracker-board__message text-danger-fg"
    role="alert"
  >
    {{ editError }}
  </p>
  <section
    ref="root"
    class="tracker-board focus-ring"
    aria-label="Task board"
    tabindex="0"
    @scroll.passive="measure"
  >
    <span
      class="sr-only"
      role="status"
    >{{ editPending ? 'Saving task…' : '' }}</span>
    <section
      v-for="column in columns"
      :key="column.status"
      class="tracker-board__column"
      :aria-label="boardColumnStatus[column.status].label"
    >
      <header class="tracker-board__heading">
        <UiIcon
          :name="boardColumnStatus[column.status].icon"
          class="h-4 w-4 shrink-0"
          :style="{ color: `var(--color-${boardColumnStatus[column.status].tone}-fg)` }"
        />
        <h2 class="text-sm font-medium text-fg-strong">
          {{ boardColumnStatus[column.status].label }}
        </h2>
        <span class="text-xs tabular-nums text-fg-muted">{{ column.rows.length }}</span>
      </header>
      <UiReorderList
        class="tracker-board__cards"
        :items="column.rows"
        :item-key="rowKey"
        :item-label="rowLabel"
        :item-version="rowVersion"
        :scope-key="`${interactionKey}:${column.status}`"
        :disabled="columnPending(column.status)"
        @move="$emit('move', { taskKey: $event.itemKey, anchorKey: $event.anchorKey, placement: $event.placement })"
      >
        <template #default="{ item: row, handle }">
          <div
            class="tracker-board__card-wrap"
            :data-task-key="row.key"
          >
            <div
              class="tracker-board__card"
              :class="{ 'tracker-board__card--selected': selectedTaskKey === row.key, 'tracker-board__card--blocked': blocker(row) }"
              :title="row.task.active_execution ? activeExecutionTitle(row.task.active_execution) : undefined"
              :aria-busy="columnPending(column.status) || undefined"
            >
              <span class="tracker-board__identity tracker-board__identity--header">
                <UiReorderHandle v-bind="handle" />
                <span class="tabular-nums">#{{ row.id }}</span>
                <UiDropdownMenu
                  :items="priorityItems(row)"
                  :aria-label="`Priority for task #${row.id}`"
                >
                  <template #trigger="{ toggle, open }">
                    <button
                      type="button"
                      class="tracker-board__priority focus-ring"
                      data-dropdown-trigger
                      :disabled="columnPending(column.status)"
                      :aria-expanded="open"
                      aria-haspopup="menu"
                      :aria-label="`Change priority for task #${row.id}: ${row.task.priority_key.toUpperCase()}`"
                      @click="toggle"
                    >
                      <TaskPriorityBadge :priority="row.task.priority_key" />
                    </button>
                  </template>
                </UiDropdownMenu>
                <UiBadge
                  v-if="isAutomaticDeliveryTask(row.task)"
                  class="tracker-board__automated"
                  title="Automated"
                  aria-label="Automated task delivery"
                  tone="info"
                >
                  Auto
                </UiBadge>
                <UiBadge
                  class="tracker-board__state"
                  :tone="state(row).tone"
                  :title="state(row).label"
                  :aria-label="state(row).label"
                  :dot="true"
                  variant="outline"
                >{{ state(row).label }}</UiBadge>
                <RunAbortAction
                  class="tracker-board__actions"
                  :target="taskRunAbortTarget(row.task)"
                  :label="`Task actions for ${row.task.title}`"
                  :items="taskActions(row, handle.items)"
                  @refresh="$emit('refresh')"
                />
              </span>
              <div class="tracker-board__body">
                <button
                  type="button"
                  class="tracker-board__open focus-ring"
                  :aria-label="`Open graph for task #${row.id}: ${row.task.title}`"
                  :aria-description="row.task.active_execution ? activeExecutionTitle(row.task.active_execution) : undefined"
                  @mousedown.left.prevent="focusInPlace"
                  @click="$emit('openGraph', row.key)"
                >
                  <span
                    class="tracker-board__title"
                    :title="row.task.title"
                  >{{ row.task.title }}</span>
                </button>
                <span
                  class="tracker-board__subtitle"
                  :title="subtitle(row)"
                >{{ subtitle(row) }}</span>
                <span
                  v-if="row.totalCount > 0"
                  class="tracker-board__progress"
                  :title="`${row.completedCount} of ${row.totalCount} tickets complete`"
                >
                  <span
                    class="tracker-board__track"
                    aria-hidden="true"
                  >
                    <i
                      v-for="n in Math.min(row.totalCount, 18)"
                      :key="n"
                      :style="{ '--part': Math.min(1, Math.max(0, row.completedCount * Math.min(row.totalCount, 18) / row.totalCount - n + 1)) * 100 + '%' }"
                    />
                  </span>
                  <span>{{ row.completedCount }}/{{ row.totalCount }}</span>
                </span>
                <div
                  v-if="isAutomaticDeliveryTask(row.task)"
                  class="tracker-board__usage"
                >
                  <AgentUsageSummary
                    v-if="metricsActive !== false && (!metricDemandEnabled || demanded.has(row.key))"
                    :metrics="row.task.agent_stats"
                    :active="!!row.task.active_execution"
                    compact
                    title="Lifetime task usage"
                  />
                </div>
                <span class="tracker-board__meta">
                  <span
                    v-if="!row.task.owner && !row.task.active_execution && !row.task.agent_stats?.last_execution"
                    class="text-xs text-fg-muted"
                  >Work time</span>
                  <ActiveExecutionLine
                    :metrics-active="metricsActive && (!metricDemandEnabled || demanded.has(row.key))"
                    :item="row.task"
                    :execution="row.task.active_execution"
                    :last-execution="isAutomaticDeliveryTask(row.task) ? row.task.agent_stats?.last_execution : null"
                    :owner="row.task.owner"
                    class="tracker-board__execution"
                  />
                </span>
                <span
                  v-if="blocker(row)"
                  class="tracker-board__blocked"
                  :title="blocker(row)!"
                >{{ blocker(row) }}</span>
              </div>
            </div>
          </div>
        </template>
        <template #empty>
          <p
            v-if="!column.rows.length"
            class="tracker-board__empty"
          >
            No tasks
          </p>
        </template>
      </UiReorderList>
    </section>
  </section>
</template>

<style scoped>
.tracker-board {
  position: relative;
  display: grid;
  grid-auto-flow: column;
  grid-auto-columns: calc((100% - 32px) / 3);
  grid-template-rows: minmax(0, 1fr);
  gap: 16px;
  flex: 1 1 0;
  min-width: 0;
  min-height: 0;
  overflow-x: auto;
  overflow-y: hidden;
  overflow-anchor: none;
  overscroll-behavior-x: contain;
}
@container (min-width: 1450px) {
  .tracker-board { grid-auto-columns: calc((100% - 48px) / 4); }
}
@container (max-width: 955px) {
  .tracker-board { grid-auto-columns: calc((100% - 16px) / 2); }
}
@container (max-width: 646px) {
  .tracker-board { grid-auto-columns: 100%; }
}
.tracker-board__message { font-size: 13px; }
.tracker-board__column { min-width: 0; min-height: 0; display: flex; flex-direction: column; }
.tracker-board__heading { display: flex; flex: none; align-items: center; gap: 8px; padding: 8px 8px 13px; }
.tracker-board__heading h2 { font-size: 15px; font-weight: 565; }
.tracker-board__heading span { color: var(--muted); font-size: 13px; }
.tracker-board__cards { --reorder-gap: 14px; flex: 1 1 0; padding: 3px 3px 16px; scrollbar-width: thin; scrollbar-gutter: stable; overflow-anchor: none; }
.tracker-board__card-wrap { position: relative; min-width: 0; }
.tracker-board__card {
  display: flex;
  flex-direction: column;
  min-height: 224px;
  gap: 8px;
  padding: 12px 15px 0;
  background: var(--panel);
  border-radius: var(--radius);
  box-shadow: inset 0 0 0 1px transparent;
}
.tracker-board__card:has(.tracker-board__open:hover) { box-shadow: inset 0 0 0 1px var(--color-border-strong); }
.tracker-board__card--selected { box-shadow: inset 0 0 0 1px var(--color-border-focus); }
.tracker-board__identity { display: flex; flex-wrap: wrap; min-width: 0; align-items: center; gap: 5px; color: var(--muted); font-size: 12px; }
.tracker-board__identity :deep(.ui-dropdown) { display: inline-flex; align-items: center; flex: none; }
.tracker-board__identity :deep(.ui-reorder-handle) { height: 28px; margin-left: -5px; }
.tracker-board__identity :deep(.ui-reorder-handle__button) { height: 28px; width: 24px; }
.tracker-board__identity :deep(.ui-reorder-handle__dots) { top: 6px; left: 1px; }
.tracker-board__identity :deep(.ui-reorder-handle__dots:last-child) { left: 7px; }
.tracker-board__priority { display: inline-flex; align-items: center; justify-content: center; min-width: 28px; min-height: 28px; flex: none; border-radius: var(--radius-xs); }
.tracker-board__priority:disabled { cursor: wait; }
.tracker-board__actions { margin-right: -5px; }
.tracker-board__state { margin-left: auto; flex: none; }
.tracker-board__identity :deep(.ui-badge) { font-size: 11px; padding-inline: 6px; }
.tracker-board__body { position: relative; display: flex; flex: 1; flex-direction: column; min-width: 0; gap: 9px; }
.tracker-board__open { min-height: 24px; text-align: left; border-radius: var(--radius-sm); }
/* The whole body is clickable without nesting usage or execution controls in a button. */
.tracker-board__open::after { content: ''; position: absolute; inset: 0 -14px; cursor: pointer; }
.tracker-board__title { display: block; color: var(--color-fg-strong); font-size: 16px; font-weight: 595; line-height: 1.35; letter-spacing: -.018em; overflow-wrap: anywhere; }
.tracker-board__subtitle { color: var(--muted); font-size: 13px; line-height: 1.4; display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; overflow-wrap: anywhere; }
.tracker-board__usage { min-height: 54px; }
.tracker-board__subtitle:empty { display: none; }
.tracker-board__progress { display: flex; flex-wrap: wrap; align-items: center; gap: 10px; margin-top: auto; font-size: 13px; color: var(--muted); font-variant-numeric: tabular-nums; overflow-wrap: anywhere; }
.tracker-board__track { display: flex; gap: 3px; flex: 1 1 105px; }
.tracker-board__track i { flex: 1; height: 9px; background: var(--line); border-radius: 3px; overflow: hidden; }
.tracker-board__track i::before { content: ''; display: block; height: 100%; width: var(--part); background: var(--orange); }
.tracker-board__meta { min-height: 56px; display: flex; min-width: 0; align-items: center; margin-top: auto; padding-block: 8px; border-top: 1px solid var(--line); }
.tracker-board__progress ~ .tracker-board__meta { margin-top: 0; }
.tracker-board__execution { flex: 1 1 auto; }
.tracker-board__blocked { overflow-wrap: anywhere; padding: 7px 10px; margin-bottom: 12px; border-radius: var(--radius-sm); background: var(--color-warning-subtle); color: var(--color-warning-fg); font-size: 12px; line-height: 1.45; }
.tracker-board__empty { padding: 16px 4px; color: var(--muted); font-size: 13px; text-align: center; }
</style>
