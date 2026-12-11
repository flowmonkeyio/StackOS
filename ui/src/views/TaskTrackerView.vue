<script setup lang="ts">
import { computed, provide, reactive, ref } from 'vue'
import { onBeforeRouteLeave, onBeforeRouteUpdate, useRoute, useRouter, type LocationQuery, type LocationQueryRaw } from 'vue-router'
import ProjectPageHeader from '@/components/domain/ProjectPageHeader.vue'
import RunAbortDialog from '@/components/domain/RunAbortDialog.vue'
import { UiButton, UiCallout, UiEmptyState, UiLoadingState, UiPageShell, UiSegmentedControl } from '@/components/ui'
import { useProjectRouteScope } from '@/composables/useProjectRouteScope'
import { useProjectScopedLoader } from '@/composables/useProjectScopedLoader'
import { taskRunAbortTarget, useRunAbort } from '@/composables/useRunAbort'
import { usageFeedKey } from '@/composables/useUsageFeed'
import { resolveStatus } from '@/design/status'
import { callOperation } from '@/lib/operations'
import { parseCatalogueWorkQuery } from '@/lib/task-tracker/catalogueQuery'
import { isAutomaticDeliveryTask, taskDeliveryState } from '@/lib/task-tracker/delivery'
import type { TrackerSnapshot, TrackerTask, TrackerTicket } from '@/lib/task-tracker/types'
import { useAuthStore } from '@/stores/auth'
import DeliveryCapacityControl from './home/DeliveryCapacityControl.vue'
import { boardFiltersFromEntry, clearBoardFilters, defaultBoardFilters, readBoardFilters, removeBoardFilter, saveBoardFilters, updateBoardDisplay, updateBoardFilter } from './task-tracker/boardFilters'
import type { BoardFilterClause, BoardFilterField, BoardFilterState } from './task-tracker/boardFilters'
import TaskTrackerCommandPanel from './task-tracker/TaskTrackerCommandPanel.vue'
import TrackerBoardPanel from './task-tracker/TrackerBoardPanel.vue'
import TrackerGraphPanel from './task-tracker/TrackerGraphPanel.vue'
import TrackerViewDialogs from './task-tracker/TrackerViewDialogs.vue'
import TrackerWarningSummary from './task-tracker/TrackerWarningSummary.vue'
import { useServerWorkControls } from './task-tracker/useServerWorkControls'
import { useTaskActivity } from './task-tracker/useTaskActivity'
import { useTaskBoardEdits } from './task-tracker/useTaskBoardEdits'
import { useTaskResults } from './task-tracker/useTaskResults'
import { useTrackerExecutionContexts } from './task-tracker/useTrackerExecutionContexts'
import { useTrackerGraphSession } from './task-tracker/useTrackerGraphSession'
import { useTrackerViewDetail } from './task-tracker/useTrackerViewDetail'
import { useTrackerViewLoader } from './task-tracker/useTrackerViewLoader'
import { buildAssigneeOptions, buildTaskProgressRows, buildWorkflowOptions, groupTicketsByTask, mergeFocusedTrackerSnapshot, projectBoardRows } from './task-tracker/viewModel'
import type { ViewMode } from './task-tracker/viewTypes'

const props = defineProps<{ readOnlyBoard?: boolean; catalogueMode?: boolean }>()
const auth = useAuthStore()
const runAbort = useRunAbort()
const isReadOnly = computed(() => Boolean(props.readOnlyBoard))
const isCatalogue = computed(() => Boolean(props.catalogueMode || props.readOnlyBoard || auth.clientMode === 'desktop-catalogue'))
const isServerMode = computed(() => auth.mode === 'server' || isCatalogue.value)
const serverWorkEnabled = computed(() => !isReadOnly.value && isServerMode.value)
const sessionIdentity = JSON.stringify([auth.environmentId, auth.userId, auth.csrfToken])
const currentSessionKey = computed(() => JSON.stringify([auth.environmentId, auth.userId, auth.csrfToken, auth.hasActiveSession]))
const route = useRoute()
const router = useRouter()
const { projectId } = useProjectRouteScope(route)
const viewProjectId = projectId.value
const viewPath = route.path
let alive = true

function currentScope(): boolean {
  return alive && projectId.value === viewProjectId && route.path === viewPath
    && (!isServerMode.value || (auth.hasActiveSession && JSON.stringify([auth.environmentId, auth.userId, auth.csrfToken]) === sessionIdentity))
}

const mapTaskStorageKey = `stackos:work-map-task:${projectId.value}`
const mapTaskKey = ref(isCatalogue.value ? '' : queryText(route.query.task) || rememberedMapTask())
const viewMode = computed<ViewMode>(() => !isCatalogue.value && route.query.view === 'graph' ? 'graph' : 'board')
const boardFilters = ref(isCatalogue.value ? defaultBoardFilters() : readBoardFilters(viewProjectId))
const viewOptions = [{ key: 'board', label: 'Board' }, { key: 'graph', label: 'Graph' }]
const catalogueQuery = computed(() => parseCatalogueWorkQuery(route.query, route.hash))
const detailTaskKey = computed(() => isReadOnly.value
  ? (catalogueQuery.value && !catalogueQuery.value.ticket ? catalogueQuery.value.detail : '')
  : isCatalogue.value
    ? (catalogueQuery.value?.detail ?? '')
    : queryText(route.query.detail))
const detailTicketKey = computed(() => isReadOnly.value
  ? ''
  : isCatalogue.value
    ? (catalogueQuery.value?.ticket ?? '')
    : queryText(route.query.ticket))
const createTaskOpen = ref(false)
const taskDialog = ref<{ confirmLeave: () => boolean; syncTask: (task: TrackerTask | null) => void; prepareInspection: (ticketKey: string) => void } | null>(null)

const loader = useTrackerViewLoader({
  projectId, isCatalogue, isServerMode, viewMode, detailTaskKey, detailTicketKey, mapTaskKey,
  currentScope, currentDetailTaskKey,
  readIndex: (metricDemand, signal) => callOperation<TrackerSnapshot>('tracker.get', {
    project_id: projectId.value, task_index_only: true, include_graph: false,
    projection: 'ui', metric_demand: metricDemand,
  }, { signal }),
  clearRetainedDetail: () => detail.clearRetainedDetail(),
  invalidateGraphMetrics: () => graph.invalidateMetrics(),
  setGraphMetricDemandKeys: (keys) => graph.setMetricDemand(keys),
  patchDetailMetrics: (next) => detail.patchDetailMetrics(next),
  patchDetailUsage: (next) => detail.patchDetailUsage(next),
  patchGraphUsage: (next) => graph.patchUsage(next),
  onSnapshotAccepted: (loadOptions) => {
    boardEdits.reconcile()
    if (viewMode.value === 'graph') mapTaskKey.value = resolveMapTaskKey()
    else if (!isCatalogue.value && !queryText(route.query.task)) mapTaskKey.value = validRememberedMapTask()
    // Start the stream while this accepted request still owns the current scope.
    // Awaited map/detail work must never restart a stream after scope disposal.
    if (!isCatalogue.value && loadOptions.restartStream !== false && !mapNeedsCanonicalRoute()) graph.restartStatusStream()
  },
  onScopeRefused: () => {
    detail.resetDetail({ clearRetained: true, error: 'The selected task is unavailable. Use Refresh to retry.' })
    results.reset()
    activity.reset()
    serverWork.reset()
    createTaskOpen.value = false
  },
  loadMap,
  loadDetail: (taskKey, minRevision) => detail.loadDetail(taskKey, minRevision),
})
const { snapshot, loading, error, load, setBoardMetricDemand, setGraphMetricDemand, refreshUsage } = loader

const detail = useTrackerViewDetail({
  projectId, viewProjectId, isReadOnly, isCatalogue, isServerMode, detailTaskKey, detailTicketKey, snapshot,
  graphSnapshot: () => graph.graphSnapshot.value,
  graphInspectorVisible: () => graphInspectorVisible.value,
  graphSelectedTicket: () => graphSelectedTicket.value,
  currentScope, currentDetailTaskKey,
  loadMetricsOnly: () => load({ quiet: true, restartStream: false, metricsOnly: true }),
  onContentRefreshed: () => loader.clearLoadStatus(),
  onSyncTask: (task) => taskDialog.value?.syncTask?.(task),
  onSwitchTask: () => {
    taskDialog.value?.syncTask?.(null)
    serverWork.syncTask('')
    results.reset()
    activity.reset()
    void contexts.load(null)
  },
  onTaskLoaded: (task) => {
    taskDialog.value?.syncTask?.(task)
    serverWork.syncTask(task.key)
    if (!isServerMode.value) void contexts.load(task, contextExpanded)
    void results.refresh()
    void activity.refresh()
    if (serverWorkEnabled.value) void serverWork.refreshComputers()
  },
  onDetailRefused: () => {
    results.reset()
    activity.reset()
    serverWork.syncTask('')
  },
})
const { detailSnapshot, detailLoading, detailError, detailTask, detailTickets, detailTicket, loadDetail, refreshTaskContent } = detail

const inspectionTaskKey = computed(() => detailTask.value?.project_id === projectId.value ? detailTask.value.key : '')
const activity = reactive(useTaskActivity({ projectId, taskKey: inspectionTaskKey }))
const results = reactive(useTaskResults({ projectId, taskKey: inspectionTaskKey }))
const tasks = computed(() => snapshot.value?.tasks ?? [])
const ticketsByTask = computed(() => groupTicketsByTask(snapshot.value?.tickets ?? []))
const allTaskRows = computed(() => buildTaskProgressRows(tasks.value, ticketsByTask.value, { search: '', status: 'all', workflow: '', assignee: '' }))
const taskRows = computed(() => projectBoardRows(allTaskRows.value, boardFilters.value))
const boardEdits = useTaskBoardEdits({ rows: taskRows, projectId, currentScope: () => !isReadOnly.value && currentScope(), refresh: async (minRevision) => {
  if (!await load({ restartStream: false, quiet: true, minRevision })) throw new Error('Could not refresh the board.')
} })
const serverWork = useServerWorkControls({
  projectId,
  enabled: () => serverWorkEnabled.value,
  serverMode: () => serverWorkEnabled.value,
  catalogueMode: () => isCatalogue.value,
  currentScope,
  refreshBoard: () => load({ restartStream: false, quiet: false }),
  refreshTaskDetail: async (taskKey) => {
    if (currentScope() && detailTaskKey.value === taskKey) await loadDetail(taskKey)
  },
  hasTaskKey: (taskKey) => tasks.value.some((task) => task.key === taskKey),
})
const unsubscribeAuth = auth.$subscribe(() => {
  if (isServerMode.value && !currentScope()) serverWork.reset()
}, { flush: 'sync' })
function openCreateTask(): void {
  if (!serverWorkEnabled.value || !currentScope()) return
  serverWork.clearCreateFeedback()
  createTaskOpen.value = true
}

const activeTaskRow = computed(() => allTaskRows.value.find((row) => row.key === mapTaskKey.value) ?? null)
const taskSelectOptions = computed(() => allTaskRows.value.map((row) => ({
  value: row.key, label: `#${row.id} ${row.task.title}`,
  rightLabel: resolveStatus('tracker', row.task.status).label,
  rightMeta: `${row.completedCount}/${row.totalCount} complete`,
  rightTone: resolveStatus('tracker', row.task.status).tone,
})))
const workflowOptions = computed(() => buildWorkflowOptions(tasks.value))
const assigneeOptions = computed(() => buildAssigneeOptions(tasks.value, snapshot.value?.tickets ?? []))
const liveTaskKey = computed(() => viewMode.value === 'graph' ? mapTaskKey.value : '')
const graph = useTrackerGraphSession({
  projectId, activeTaskKey: mapTaskKey, liveTaskKey, activeTaskRow, snapshot, routeError: error,
  reload: async (options) => { if (!await load(options)) throw new Error(error.value ?? 'Could not refresh work.') },
  refreshUsage,
})
provide(usageFeedKey, computed(() => ({ ...graph.feedState.value,
  status: graph.feedState.value.status === 'live' && (!snapshot.value || error.value || graph.liveError.value || graph.metricError.value)
    ? 'reconnecting' as const : graph.feedState.value.status,
})))
const {
  loading: graphLoading, graphDataAvailable, statusFilters: graphStatusFilters, blockFilters: graphBlockFilters,
  viewport: graphViewport, refocusKey: graphRefocusKey, liveError, statusRows: graphStatusRows, blockRows: graphBlockRows,
  filtersActive: graphFiltersActive, selectedTicket: graphSelectedTicket, flowRenderKey, flow, fitOnInit: graphFitOnInit,
  focusNodeIds: graphFocusNodeIds, primaryFocusNodeId: primaryGraphFocusNodeId, ticketStatLabel: graphTicketStatLabel,
  edgeStatLabel: graphEdgeStatLabel, selectedEdge: graphSelectedEdge, selectionLabel: graphSelectionLabel,
  selectionVisible: graphSelectionVisible, selectionStats: graphSelectionStats,
  detailPanelOpen: graphDetailPanelOpen,
} = graph
const graphInspectorVisible = computed(() => viewMode.value === 'graph' && graphDetailPanelOpen.value && !detailTaskKey.value && !detailTicketKey.value)
const graphDetailTask = computed(() => detailSnapshot.value?.tasks.find((task) => task.key === graphSelectedTicket.value?.task_key) ?? null)
const graphDetailTicket = computed(() => detailSnapshot.value?.tickets.find((ticket) => ticket.key === graphSelectedTicket.value?.key && ticket.task_key === graphSelectedTicket.value?.task_key) ?? null)
function currentDetailTaskKey(): string {
  return detailTaskKey.value || (graphInspectorVisible.value ? graphSelectedTicket.value?.task_key ?? '' : '')
}
function openGraphDetail(): void {
  graph.openSelectedDetail()
  const taskKey = currentDetailTaskKey()
  if (taskKey) void loadDetail(taskKey)
}
const graphPending = computed(() => graphLoading.value && !graphDataAvailable.value)
const contexts = useTrackerExecutionContexts({ projectId })
let contextExpanded = false
function setContextDemand(open: boolean): void {
  if (isServerMode.value) return
  contextExpanded = open
  if (open && detailTask.value) void contexts.load(detailTask.value, true)
}

async function loadMap(refocus?: boolean, minRevision?: number, force = false): Promise<void> {
  if (isCatalogue.value || !currentScope() || !activeTaskRow.value || viewMode.value !== 'graph') return
  const taskKey = mapTaskKey.value
  try { window.sessionStorage.setItem(mapTaskStorageKey, mapTaskKey.value) } catch { /* Storage may be unavailable. */ }
  if (queryText(route.query.task) !== mapTaskKey.value) {
    await router.replace({ query: { ...route.query, task: mapTaskKey.value } })
    return
  }
  const restored = graph.restoreViewport()
  const focused = await graph.loadFocusedGraph(taskKey, { refocus: refocus ?? !restored, minRevision, force })
  if (!currentScope() || viewMode.value !== 'graph' || mapTaskKey.value !== taskKey || queryText(route.query.task) !== taskKey) return
  if (focused && snapshot.value) {
    detail.patchDetailMetrics(focused)
    snapshot.value = mergeFocusedTrackerSnapshot(snapshot.value, focused)
  }
}

onBeforeRouteUpdate((to, from) => {
  if (!currentScope()) return true
  const sameTask = to.path === from.path && Boolean(from.query.detail)
    && ['detail', 'view', 'task'].every((key) => to.query[key] === from.query[key])
  if (sameTask && to.query.ticket !== from.query.ticket) {
    taskDialog.value?.prepareInspection?.(queryText(to.query.ticket))
    return true
  }
  if (to.path !== from.path || ['detail', 'ticket', 'view', 'task'].some((key) => to.query[key] !== from.query[key])) {
    return taskDialog.value?.confirmLeave?.() ?? true
  }
  return true
})
onBeforeRouteLeave(() => !currentScope() || (taskDialog.value?.confirmLeave?.() ?? true))

function navigate(changes: LocationQueryRaw, replace = false): void {
  if (isCatalogue.value) {
    if (!currentScope() || Object.keys(changes).some((key) => !['detail', 'ticket'].includes(key))) return
    if (isReadOnly.value && changes.ticket != null) return
    const next: LocationQueryRaw = {
      ...(detailTaskKey.value ? { detail: detailTaskKey.value } : {}),
      ...(detailTicketKey.value ? { ticket: detailTicketKey.value } : {}),
      ...changes,
    }
    for (const [key, value] of Object.entries(next)) if (value === '' || value == null) delete next[key]
    if (!next.detail) delete next.ticket
    const parsed = parseCatalogueWorkQuery(next, '')
    if (!parsed || (isReadOnly.value && parsed.ticket)) return
    const query: LocationQueryRaw = parsed.detail
      ? parsed.ticket ? { detail: parsed.detail, ticket: parsed.ticket } : { detail: parsed.detail }
      : {}
    void router[replace ? 'replace' : 'push']({ query })
    return
  }
  const query: LocationQueryRaw = { ...route.query, ...changes }
  for (const [key, value] of Object.entries(query)) if (value === '' || value == null) delete query[key]
  void router[replace ? 'replace' : 'push']({ query })
}
function setViewMode(mode: ViewMode): void {
  if (isCatalogue.value || mode === viewMode.value) return
  navigate({ view: mode === 'graph' ? 'graph' : undefined, task: mode === 'graph' ? queryText(route.query.task) || undefined : undefined, detail: undefined, ticket: undefined })
}
function selectMapTask(value: string | number | null): void {
  if (isCatalogue.value) return
  navigate({ task: String(value ?? ''), detail: undefined, ticket: undefined })
}
function openTaskDetail(taskKey: string): void { navigate({ detail: taskKey, ticket: undefined }) }
function openTicket(ticket: TrackerTicket): void { if (!isReadOnly.value) navigate({ detail: ticket.task_key, ticket: ticket.key }) }
function viewDependencies(taskKey: string): void {
  if (isCatalogue.value) return
  navigate({ view: 'graph', task: taskKey, detail: undefined, ticket: undefined })
}
function clearFilters(): void { setBoardFilters(clearBoardFilters(boardFilters.value)) }
function updateFilter(clause: BoardFilterClause): void { setBoardFilters(updateBoardFilter(boardFilters.value, clause)) }
function removeFilter(field: BoardFilterField): void { setBoardFilters(removeBoardFilter(boardFilters.value, field)) }
function updateDisplay(changes: Partial<Pick<BoardFilterState, 'completed' | 'hideEmptyColumns'>>): void {
  setBoardFilters(updateBoardDisplay(boardFilters.value, changes))
}
function setBoardFilters(state: BoardFilterState): void {
  if (!currentScope()) return
  boardFilters.value = state
  if (!isCatalogue.value) saveBoardFilters(viewProjectId, state)
}
function consumeBoardEntry(): void {
  if (isCatalogue.value) return
  if (!currentScope() || !('work_entry' in route.query)) return
  const state = boardFiltersFromEntry(route.query.work_entry)
  if (state) setBoardFilters(state)
  navigate({ work_entry: undefined }, true)
}
function queryText(value: unknown): string { return typeof value === 'string' ? value : '' }
function rememberedMapTask(): string {
  try { return window.sessionStorage.getItem(mapTaskStorageKey) ?? '' } catch { return '' }
}
function validRememberedMapTask(): string {
  const remembered = rememberedMapTask()
  if (!remembered || allTaskRows.value.some((row) => row.key === remembered)) return remembered
  try { window.sessionStorage.removeItem(mapTaskStorageKey) } catch { /* Storage may be unavailable. */ }
  return ''
}
function resolveMapTaskKey(): string {
  // Only called after the project index is accepted; the URL always stays authoritative.
  return queryText(route.query.task) || validRememberedMapTask() || allTaskRows.value[0]?.key || ''
}
function mapNeedsCanonicalRoute(): boolean {
  return viewMode.value === 'graph' && Boolean(activeTaskRow.value) && queryText(route.query.task) !== mapTaskKey.value
}
function isCurrentNavigation(query: LocationQuery): boolean {
  // Consuming the entry intent replaces the route without changing its inspection target.
  return currentScope() && ['view', 'task', 'detail', 'ticket'].every((key) => queryText(route.query[key]) === queryText(query[key]))
}
const removeRouteListener = router.afterEach(async (to, from, failure) => {
  if (isCatalogue.value) {
    if (failure || to.path !== from.path || !currentScope()) return
    if (to.query.detail !== from.query.detail) {
      detail.resetDetail({ clearRetained: true })
      taskDialog.value?.syncTask?.(null)
      serverWork.syncTask('')
      results.reset()
      activity.reset()
      if (detailTaskKey.value) void loadDetail(detailTaskKey.value)
    }
    return
  }
  if (failure || to.path !== from.path || !currentScope()) return
  consumeBoardEntry()
  if (!snapshot.value) return
  const mapChanged = to.query.view !== from.query.view || to.query.task !== from.query.task
  const previousMapTaskKey = mapTaskKey.value
  if (viewMode.value === 'graph' && mapChanged) mapTaskKey.value = resolveMapTaskKey()
  if (mapTaskKey.value !== previousMapTaskKey) graph.clearFocus()
  if (to.query.detail && to.query.detail !== from.query.detail) graphDetailPanelOpen.value = false
  if (mapChanged && !mapNeedsCanonicalRoute()) graph.restartStatusStream()
  if (viewMode.value === 'graph' && mapChanged) {
    await loadMap()
    if (!isCurrentNavigation(to.query)) return
  }
  if (viewMode.value === 'board' && from.query.view === 'graph') {
    await load({ restartStream: false, quiet: true, metricsOnly: true })
    if (!isCurrentNavigation(to.query)) return
  }
  if (to.query.detail !== from.query.detail) {
    if (detailTaskKey.value) await loadDetail(detailTaskKey.value)
    else {
      detail.resetDetail()
      contextExpanded = false
      taskDialog.value?.syncTask?.(null)
      serverWork.syncTask('')
      results.reset()
      activity.reset()
      void contexts.load(null)
    }
  }
})
consumeBoardEntry()
useProjectScopedLoader({
  projectId, load: () => load(),
  onScopeExit: () => {
    alive = false
    loader.dispose()
    boardEdits.stop()
    detail.resetDetail({ clearPendingMetrics: true, clearRetained: true })
    createTaskOpen.value = false
    results.reset()
    activity.reset()
    serverWork.reset()
    if (isServerMode.value && runAbort.selected.value?.projectId === viewProjectId) runAbort.reset()
    void contexts.load(null)
    graph.stopStatusStream()
    unsubscribeAuth()
    removeRouteListener()
  },
})
</script>

<template>
  <UiPageShell
    class="tracker-page-shell"
    :inert="detailTaskKey || detailTicketKey || createTaskOpen ? true : undefined"
    :aria-hidden="detailTaskKey || detailTicketKey || createTaskOpen ? true : undefined"
  >
    <RunAbortDialog v-if="!isReadOnly" />
    <ProjectPageHeader
      :project-id="projectId"
      title="Work"
      :description="isReadOnly ? 'Read-only snapshot. Refresh to see current work.' : isCatalogue ? 'Server work snapshot. Refresh to see the latest state.' : 'What agents are building, what’s blocked, and how work gets verified.'"
      :breadcrumbs="[{ label: 'Work' }]"
    >
      <template #actions>
        <DeliveryCapacityControl
          v-if="!isServerMode"
          :key="projectId"
          :project-id="projectId"
        />
        <UiButton
          v-if="serverWorkEnabled"
          variant="primary"
          size="sm"
          icon-left="plus"
          :disabled="!snapshot || serverWork.creating.value"
          @click="openCreateTask"
        >
          New task
        </UiButton>
        <UiButton
          variant="secondary"
          size="sm"
          icon-left="refresh"
          :loading="loading"
          @click="load({ refocus: false })"
        >
          Refresh
        </UiButton>
        <UiSegmentedControl
          v-if="!isCatalogue"
          :model-value="viewMode"
          label="Work view"
          :options="viewOptions"
          @select="setViewMode(String($event) as ViewMode)"
        />
      </template>
    </ProjectPageHeader>
    <UiCallout
      v-if="error"
      tone="danger"
    >
      {{ error }}
    </UiCallout>
    <UiCallout
      v-if="liveError"
      tone="warning"
    >
      {{ liveError }}
    </UiCallout>
    <TaskTrackerCommandPanel
      :active-task-key="mapTaskKey"
      :task-options="taskSelectOptions"
      :view-mode="viewMode"
      :board-filters="boardFilters"
      :workflow-options="workflowOptions"
      :assignee-options="assigneeOptions"
      :task-rows-count="taskRows.length"
      :tasks-count="tasks.length"
      :index-available="Boolean(snapshot)"
      :task-available="Boolean(activeTaskRow)"
      :task-id="activeTaskRow?.id"
      :task-status="activeTaskRow?.task.status"
      :completed-count="activeTaskRow?.completedCount"
      :total-count="activeTaskRow?.totalCount"
      :active-execution="activeTaskRow?.task.active_execution"
      :task-agent-stats="activeTaskRow?.task.agent_stats"
      :task-automated="isAutomaticDeliveryTask(activeTaskRow?.task)"
      :task-delivery="taskDeliveryState(activeTaskRow?.task)"
      :abort-target="taskRunAbortTarget(activeTaskRow?.task)"
      @refresh="load()"
      @task-select="selectMapTask"
      @update:filter="updateFilter($event)"
      @remove-filter="removeFilter"
      @update:display="updateDisplay"
      @clear="clearFilters"
      @open-task-detail="openTaskDetail(mapTaskKey)"
    />
    <UiLoadingState
      v-if="loading && !snapshot"
      label="Loading work…"
    />
    <div
      v-show="viewMode === 'board' && Boolean(snapshot)"
      class="tracker-board-workspace"
    >
      <p
        v-if="tasks.length === 0"
        class="text-sm text-fg-muted"
      >
        No tasks yet. Work tracked by agents will appear here.
      </p>
      <p
        v-else-if="taskRows.length === 0"
        class="text-sm text-fg-muted"
      >
        No tasks match these filters.
      </p>
      <TrackerBoardPanel
        :read-only="isReadOnly"
        :graph-disabled="isCatalogue"
        metric-demand-enabled
        :metrics-active="viewMode === 'board'"
        :rows="boardEdits.rows.value"
        :edit-pending="boardEdits.pending.value"
        :edit-pending-columns="boardEdits.pendingColumns.value"
        :edit-error="boardEdits.error.value"
        :interaction-key="`${route.path}:${JSON.stringify(boardFilters)}:${viewMode}`"
        :hide-empty-columns="boardFilters.hideEmptyColumns"
        :selected-task-key="detailTaskKey"
        @open-task="openTaskDetail"
        @open-graph="viewDependencies"
        @refresh="load()"
        @move="boardEdits.move"
        @priority="boardEdits.priority($event.taskKey, $event.priority)"
        @place="boardEdits.place($event.taskKey, $event.boardColumn)"
        @metric-demand="setBoardMetricDemand"
      />
    </div>
    <template v-if="viewMode === 'graph' && snapshot">
      <UiEmptyState
        v-if="!activeTaskRow"
        :title="mapTaskKey ? 'Task unavailable' : tasks.length ? 'Choose a task' : 'No tasks yet'"
        :description="mapTaskKey ? 'The selected task is no longer available in this project. Choose another task.' : 'Select a task to see its tickets and dependencies.'"
      />
      <template v-else>
        <TrackerWarningSummary :warnings="flow.warnings" />
        <TrackerGraphPanel
          :flow="flow"
          :loading="graphPending"
          :flow-id="`tracker-flow-${projectId}`"
          :flow-render-key="flowRenderKey"
          :graph-fit-on-init="graphFitOnInit"
          :focus-node-ids="graphFocusNodeIds"
          :primary-focus-node-id="primaryGraphFocusNodeId"
          :refocus-key="graphRefocusKey"
          :initial-viewport="graphViewport"
          :active-task-title="activeTaskRow.task.title"
          :active-task-available="true"
          :ticket-stat-label="graphTicketStatLabel"
          :edge-stat-label="graphEdgeStatLabel"
          :status-rows="graphStatusRows"
          :status-filters="graphStatusFilters"
          :block-rows="graphBlockRows"
          :block-filters="graphBlockFilters"
          :filters-active="graphFiltersActive"
          :selection-visible="graphSelectionVisible"
          :selection-label="graphSelectionLabel"
          :selected-ticket="graphSelectedTicket"
          :selected-edge-label="graphSelectedEdge?.label ?? null"
          :selection-stats="graphSelectionStats"
          @metric-demand="setGraphMetricDemand"
          @toggle-status="graph.toggleStatus"
          @toggle-block="graph.toggleBlock"
          @clear-filters="graph.clearFilters"
          @open-task-detail="openTaskDetail(mapTaskKey)"
          @node-click="graph.onNodeClick"
          @edge-click="graph.onEdgeClick"
          @pane-click="graph.onCanvasClick"
          @graph-canvas-click="graph.onCanvasClick"
          @open-selected-detail="openGraphDetail"
          @clear-graph-focus="graph.clearFocus"
          @viewport-change-end="graph.onViewportChange"
          @viewport-ready="graph.onViewportReady"
        />
      </template>
    </template>
    <TrackerViewDialogs
      ref="taskDialog"
      :project-id="projectId"
      :is-read-only="isReadOnly"
      :is-catalogue="isCatalogue"
      :server-work-enabled="serverWorkEnabled"
      :create-task-open="createTaskOpen"
      :detail-task-key="detailTaskKey"
      :detail-ticket-key="detailTicketKey"
      :detail-task="detailTask"
      :detail-tickets="detailTickets"
      :detail-ticket="detailTicket"
      :detail-loading="detailLoading"
      :detail-error="detailError"
      :refresh-content="isReadOnly ? null : refreshTaskContent"
      :contexts="contexts"
      :activity="activity"
      :results="results"
      :server-work="serverWork"
      :session-key="currentSessionKey"
      :graph-inspector-visible="graphInspectorVisible"
      :graph-detail-ticket="graphDetailTicket"
      :graph-detail-task="graphDetailTask"
      :graph-selected-ticket="graphSelectedTicket"
      @update:create-task-open="createTaskOpen = $event"
      @update:selected-connection-id="serverWork.selectedConnectionId.value = $event"
      @update:graph-detail-panel-open="graphDetailPanelOpen = $event"
      @close-detail="navigate({ detail: undefined, ticket: undefined })"
      @context-demand="setContextDemand"
      @view-dependencies="viewDependencies"
      @open-ticket="openTicket"
      @back-to-task="navigate({ ticket: undefined })"
      @retry-detail="loadDetail(detailTaskKey)"
      @retry-graph-detail="openGraphDetail"
    />
  </UiPageShell>
</template>

<style scoped>
.tracker-page-shell { display: flex; height: calc(100dvh - 48px); min-height: 540px; flex-direction: column; }
.tracker-board-workspace { display: flex; flex: 1 1 auto; min-height: 0; flex-direction: column; }
.tracker-page-shell > :deep(.tracker-flow-shell) { min-height: 360px; }
</style>
