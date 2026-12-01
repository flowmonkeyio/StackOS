<script setup lang="ts">
import { computed, provide, reactive, ref } from 'vue'
import { onBeforeRouteLeave, onBeforeRouteUpdate, useRoute, useRouter, type LocationQuery, type LocationQueryRaw } from 'vue-router'
import ProjectPageHeader from '@/components/domain/ProjectPageHeader.vue'
import DeliveryCapacityControl from './home/DeliveryCapacityControl.vue'
import { UiButton, UiCallout, UiEmptyState, UiLoadingState, UiPageShell, UiSegmentedControl } from '@/components/ui'
import { callOperation } from '@/lib/operations'
import { patchUsageSnapshot, patchUsageAfter, usageCheckpoint } from '@/lib/usageUpdates'
import type { UsageProjection } from '@/lib/usageUpdates'
import { resolveStatus } from '@/design/status'
import type { TrackerSnapshot, TrackerTask, TrackerTicket } from '@/lib/task-tracker/types'
import { isAutomaticDeliveryTask, taskDeliveryState } from '@/lib/task-tracker/delivery'
import { useProjectRouteScope } from '@/composables/useProjectRouteScope'
import { usageFeedKey } from '@/composables/useUsageFeed'
import { useProjectScopedLoader } from '@/composables/useProjectScopedLoader'
import TaskTrackerCommandPanel from './task-tracker/TaskTrackerCommandPanel.vue'
import TrackerBoardPanel from './task-tracker/TrackerBoardPanel.vue'
import RunAbortDialog from '@/components/domain/RunAbortDialog.vue'
import { taskRunAbortTarget } from '@/composables/useRunAbort'
import TrackerGraphPanel from './task-tracker/TrackerGraphPanel.vue'
import TrackerTaskDetailDialog from './task-tracker/TrackerTaskDetailDialog.vue'
import TrackerTicketDetailPanel from './task-tracker/TrackerTicketDetailPanel.vue'
import TrackerWarningSummary from './task-tracker/TrackerWarningSummary.vue'
import { useTrackerExecutionContexts } from './task-tracker/useTrackerExecutionContexts'
import { useTrackerGraphSession } from './task-tracker/useTrackerGraphSession'
import { useTaskActivity } from './task-tracker/useTaskActivity'
import { useTaskResults } from './task-tracker/useTaskResults'
import { useStackOsResourcesStore } from '@/stores/stackosResources'
import type { LibrarySource } from '@/lib/librarySources'
import type { ViewMode } from './task-tracker/viewTypes'
import { buildAssigneeOptions, buildTaskProgressRows, buildWorkflowOptions, groupTicketsByTask, mergeFocusedTrackerSnapshot, projectBoardRows } from './task-tracker/viewModel'
import { boardFiltersFromEntry, clearBoardFilters, readBoardFilters, removeBoardFilter, saveBoardFilters, updateBoardDisplay, updateBoardFilter } from './task-tracker/boardFilters'
import type { BoardFilterClause, BoardFilterField, BoardFilterState } from './task-tracker/boardFilters'
import { useTaskBoardEdits } from './task-tracker/useTaskBoardEdits'
import { currentFocusedDetail } from './task-tracker/detailUtils'
import { defaultBoardFilters } from './task-tracker/boardFilters'
import { useAuthStore } from '@/stores/auth'
import { ApiError } from '@/lib/client'

const props = defineProps<{ readOnlyBoard?: boolean }>()
const auth = useAuthStore()
const sessionIdentity = JSON.stringify([auth.environmentId, auth.userId, auth.csrfToken])
const route = useRoute()
const router = useRouter()
const { projectId } = useProjectRouteScope(route)
const viewProjectId = projectId.value
const viewPath = route.path
const snapshot = ref<TrackerSnapshot | null>(null)
const loading = ref(false)
const error = ref<string | null>(null)
const mapTaskStorageKey = `stackos:work-map-task:${projectId.value}`
const mapTaskKey = ref(props.readOnlyBoard ? '' : queryText(route.query.task) || rememberedMapTask())
const viewMode = computed<ViewMode>(() => !props.readOnlyBoard && route.query.view === 'graph' ? 'graph' : 'board')
const boardFilters = ref(props.readOnlyBoard ? defaultBoardFilters() : readBoardFilters(viewProjectId))
const viewOptions = [{ key: 'board', label: 'Board' }, { key: 'graph', label: 'Graph' }]
const detailTaskKey = computed(() => props.readOnlyBoard
  ? Object.keys(route.query).length === 1 && !route.hash && typeof route.query.detail === 'string' && route.query.detail.trim() ? route.query.detail : ''
  : queryText(route.query.detail))
const detailTicketKey = computed(() => props.readOnlyBoard ? '' : queryText(route.query.ticket))
const detailSnapshot = ref<TrackerSnapshot | null>(null)
let retainedDetail: TrackerSnapshot | null = null
const detailLoading = ref(false)
const detailError = ref<string | null>(null)
const taskDialog = ref<{ confirmLeave: () => boolean; syncTask: (task: TrackerTask | null) => void; prepareInspection: (ticketKey: string) => void } | null>(null)
const detailTask = computed(() => detailSnapshot.value?.tasks.find((task) => task.key === detailTaskKey.value) ?? null)
const detailTickets = computed(() => detailSnapshot.value?.tickets.filter((ticket) => ticket.task_key === detailTaskKey.value) ?? [])
const detailTicket = computed(() => detailTickets.value.find((ticket) => ticket.key === detailTicketKey.value) ?? null)
const inspectionTaskKey = computed(() => detailTask.value?.project_id === projectId.value ? detailTask.value.key : '')
const activity = reactive(useTaskActivity({ projectId, taskKey: inspectionTaskKey }))
const results = reactive(useTaskResults({ projectId, taskKey: inspectionTaskKey }))
const resultResources = useStackOsResourcesStore()
function inspectResult(source: LibrarySource): void {
  if (props.readOnlyBoard) return
  if (source.source_kind === 'resource_record') void resultResources.refreshSchemas(projectId.value)
}
const tasks = computed(() => snapshot.value?.tasks ?? [])
const ticketsByTask = computed(() => groupTicketsByTask(snapshot.value?.tickets ?? []))
const allTaskRows = computed(() => buildTaskProgressRows(tasks.value, ticketsByTask.value, { search: '', status: 'all', workflow: '', assignee: '' }))
const taskRows = computed(() => projectBoardRows(allTaskRows.value, boardFilters.value))
const boardEdits = useTaskBoardEdits({ rows: taskRows, projectId, currentScope: () => !props.readOnlyBoard && currentScope(), refresh: async (minRevision) => {
  if (!await load({ restartStream: false, quiet: true, minRevision })) throw new Error('Could not refresh the board.')
} })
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
const graphDetailTask = computed(() => detailSnapshot.value?.tasks.find(task => task.key === graphSelectedTicket.value?.task_key) ?? null)
const graphDetailTicket = computed(() => detailSnapshot.value?.tickets.find(ticket => ticket.key === graphSelectedTicket.value?.key && ticket.task_key === graphSelectedTicket.value?.task_key) ?? null)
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
  if (props.readOnlyBoard) return
  contextExpanded = open
  if (open && detailTask.value) void contexts.load(detailTask.value, true)
}
const {
  contexts: taskContexts, artifacts: taskContextArtifacts, pageInfo: taskContextPageInfo,
  artifactPageInfo: taskContextArtifactPageInfo, loading: taskContextLoading, error: taskContextError,
} = contexts
let loadSequence = 0
let detailSequence = 0
let alive = true
type LoadOptions = { refocus?: boolean; restartStream?: boolean; quiet?: boolean; minRevision?: number; taskKeys?: string[]; metricsOnly?: boolean }
interface LoadRequest { options: LoadOptions; obtainedRevision?: number; metricsInvalidated?: boolean; promise: Promise<boolean>; resolve: (result: boolean) => void }
let activeLoad: LoadRequest | null = null
let trailingLoad: LoadRequest | null = null
let loadController: AbortController | null = null
let requiredIndexRevision = 0
let boardMetricKeys: string[] = []
let metricRefresh: number | null = null
let receivedUsageBaseline = false
let metricGeneration = 0
type PendingDetailMetrics = {
  taskKey: string
  tasks: Map<string, { rev: number; item: TrackerTask }>
  tickets: Map<string, { rev: number; item: TrackerTicket }>
}
const pendingDetailMetrics = new Set<PendingDetailMetrics>()
function setBoardMetricDemand(keys: string[]): void {
  if (viewMode.value !== 'board' || JSON.stringify(keys) === JSON.stringify(boardMetricKeys)) return
  boardMetricKeys = keys
  if (viewMode.value === 'board') { metricGeneration++; scheduleMetricRefresh() }
}
function setGraphMetricDemand(keys: string[]): void {
  graph.setMetricDemand(keys)
  if (viewMode.value === 'graph') scheduleMetricRefresh()
}
function scheduleMetricRefresh(): void {
  if (metricRefresh !== null || !currentScope()) return
  // Join reveal/resize/filter and stream bursts in one settling window.
  metricRefresh = window.setTimeout(() => {
    metricRefresh = null
    if (!currentScope()) return
    if (viewMode.value === 'board') void load({ quiet: true, restartStream: false, metricsOnly: true })
    else {
      void loadMap(false, undefined, true)
      if (detailTaskKey.value && detailTaskKey.value !== mapTaskKey.value) void load({ quiet: true, restartStream: false, metricsOnly: true })
    }
  }, 32)
}
function patchDetailMetrics(next: TrackerSnapshot): void {
  if (props.readOnlyBoard) return
  const demand = next.metric_demand
  if (next.projection === 'ui' && !demand) return
  const updates = {
    tasks: next.tasks.filter(task => !demand || demand.task_keys.includes(task.key)),
    tickets: next.tickets.filter(ticket => !demand || demand.ticket_keys.includes(ticket.key)),
  }
  patchUsageSnapshot(detailSnapshot.value, updates)
  patchUsageSnapshot(retainedDetail, updates)
  for (const pending of pendingDetailMetrics) {
    for (const item of updates.tasks) if (item.key === pending.taskKey) pending.tasks.set(item.key, { rev: next.tracker.rev, item })
    for (const item of updates.tickets) if (item.task_key === pending.taskKey) pending.tickets.set(item.key, { rev: next.tracker.rev, item })
  }
}
async function withCurrentDetailMetrics(taskKey: string, read: () => Promise<TrackerSnapshot>): Promise<TrackerSnapshot> {
  // Lightweight stream frames invalidate demand without carrying metrics.
  // Retain only patches accepted while this primary read is pending, so its
  // full content cannot roll current usage (including explicit nulls) backward.
  const pending: PendingDetailMetrics = { taskKey, tasks: new Map(), tickets: new Map() }
  pendingDetailMetrics.add(pending)
  try {
    const next = await read()
    patchUsageSnapshot(next, {
      tasks: [...pending.tasks.values()].filter(update => update.rev >= next.tracker.rev).map(update => update.item),
      tickets: [...pending.tickets.values()].filter(update => update.rev >= next.tracker.rev).map(update => update.item),
    })
    return next
  } finally { pendingDetailMetrics.delete(pending) }
}
function refreshUsage(next?: UsageProjection): void {
  if (props.readOnlyBoard) return
  if (!currentScope() || !next) return
  if (next.projection === 'ui') {
    const scope = next.projects?.find(scope => scope.project_id === projectId.value)
    if (!scope || next.scope_complete !== true || next.project_id !== projectId.value || next.scope !== 'project') {
      error.value = 'Live work scope is unavailable. Use Refresh to retry.'
      return
    }
    const initial = !receivedUsageBaseline
    receivedUsageBaseline = true
    if (!initial) {
      metricGeneration++
      graph.invalidateMetrics()
    }
    if (scope.rev > (snapshot.value?.tracker.rev ?? -1)) {
      void load({ quiet: true, restartStream: false, minRevision: scope.rev })
    }
    if (!initial) {
      scheduleMetricRefresh()
    }
    return
  }
  patchUsageSnapshot(snapshot.value, next)
  patchUsageSnapshot(detailSnapshot.value, next)
  graph.patchUsage(next)
}

function currentScope(): boolean {
  return alive && projectId.value === viewProjectId && route.path === viewPath
    && (!props.readOnlyBoard || (auth.ready && JSON.stringify([auth.environmentId, auth.userId, auth.csrfToken]) === sessionIdentity))
}

function load(options: LoadOptions = {}): Promise<boolean> {
  if (!projectId.value || !currentScope()) return Promise.resolve(false)
  if (!options.metricsOnly && options.minRevision === undefined) retainedDetail = null
  if (!options.metricsOnly && !options.quiet) graph.invalidateMetrics()
  if (options.minRevision !== undefined) requiredIndexRevision = Math.max(requiredIndexRevision, options.minRevision)
  if (options.minRevision !== undefined && snapshot.value && snapshot.value.tracker.rev >= options.minRevision) {
    if (!options.metricsOnly) void refreshInspection(loadSequence, detailTaskKey.value, options.refocus, options.taskKeys, options.minRevision)
    return Promise.resolve(true)
  }
  // A failed read does not erase an accepted revision. Manual retry must
  // obtain it before dropping settled optimistic state.
  if (requiredIndexRevision > (snapshot.value?.tracker.rev ?? 0)) options = { ...options, minRevision: requiredIndexRevision }
  if (activeLoad) {
    // A known revision can reuse the obtained response, even if its read
    // began before the save/event. Only an older response needs another read.
    if (options.minRevision !== undefined) {
      activeLoad.options.minRevision = Math.max(activeLoad.options.minRevision ?? 0, options.minRevision)
      activeLoad.options.taskKeys = activeLoad.options.taskKeys && options.taskKeys
        ? [...new Set([...activeLoad.options.taskKeys, ...options.taskKeys])] : undefined
      if (!options.quiet) loading.value = true
      return activeLoad.promise
    }
    // Unversioned invalidations and explicit refresh still request latest data.
    if (!trailingLoad) trailingLoad = loadRequest(options)
    else trailingLoad.options = {
      refocus: trailingLoad.options.refocus || options.refocus,
      restartStream: trailingLoad.options.restartStream !== false || options.restartStream !== false,
      quiet: trailingLoad.options.quiet === true && options.quiet === true,
      metricsOnly: trailingLoad.options.metricsOnly === true && options.metricsOnly === true,
    }
    return trailingLoad.promise
  }
  const request = loadRequest(options)
  void runLoad(request)
  return request.promise
}

function loadRequest(options: LoadOptions): LoadRequest {
  let resolve!: (result: boolean) => void
  const promise = new Promise<boolean>(done => { resolve = done })
  return { options, promise, resolve }
}

async function runLoad(request: LoadRequest): Promise<void> {
  activeLoad = request
  let result = false
  try {
    result = await loadOnce(request)
    let previousRevision = -1
    while (result && (request.metricsInvalidated || (request.options.minRevision !== undefined && (snapshot.value?.tracker.rev ?? -1) < request.options.minRevision))) {
      // A changed demand/usage generation requires a current read, even if
      // its tracker revision is unchanged. Only a usable response can prove
      // that the server made no progress toward the required revision.
      if (!request.metricsInvalidated && (request.obtainedRevision ?? -1) <= previousRevision) {
        error.value = 'The board response is older than the saved change. Use Refresh to retry.'
        result = false
        break
      }
      previousRevision = request.obtainedRevision ?? -1
      result = await loadOnce(request)
    }
  } finally {
    activeLoad = null
    const next = trailingLoad
    trailingLoad = null
    request.resolve(result)
    // Resolve each batch independently so continuing live activity cannot
    // keep an acknowledged edit waiting for the stream to become quiet.
    if (next) {
      if (currentScope()) void runLoad(next)
      else next.resolve(false)
    }
  }
}

async function loadOnce(request: LoadRequest): Promise<boolean> {
  const options = request.options
  const sequence = ++loadSequence
  const usageVersion = props.readOnlyBoard ? 0 : usageCheckpoint()
  const requestedMetrics = metricGeneration
  const controller = new AbortController()
  loadController = controller
  const timeout = setTimeout(() => controller.abort(new DOMException('Refresh timed out', 'TimeoutError')), 15000)
  if (!options.quiet || !snapshot.value) loading.value = true
  try {
    const next = await callOperation<TrackerSnapshot>('tracker.get', {
      project_id: projectId.value, task_index_only: true, include_graph: false,
      projection: 'ui', metric_demand: {
        task_keys: [...new Set([...(!props.readOnlyBoard && detailTaskKey.value ? [detailTaskKey.value] : []), ...(viewMode.value === 'board' ? boardMetricKeys : [])])].slice(0, 199),
        ticket_keys: detailTicketKey.value ? [detailTicketKey.value] : [],
      },
    }, { signal: controller.signal })
    if (controller.signal.aborted || !currentScope() || sequence !== loadSequence) return false
    if (next.tracker.project_id !== projectId.value || next.tasks.some(task => task.project_id !== projectId.value)) throw new Error('The board response scope did not match the requested project.')
    if (next.tracker.rev < (snapshot.value?.tracker.rev ?? 0)) throw new Error('The board response is older than the current view. Use Refresh to retry.')
    request.obtainedRevision = next.tracker.rev
    request.metricsInvalidated = requestedMetrics !== metricGeneration
    if (request.metricsInvalidated) return true
    // Do not publish a response known to predate the accepted mutation, or
    // refresh focused readers from it. runLoad obtains the required revision.
    if (options.minRevision !== undefined && next.tracker.rev < options.minRevision) return true
    if (!props.readOnlyBoard) patchUsageAfter(next, projectId.value, usageVersion)
    snapshot.value = next
    error.value = null
    patchDetailMetrics(next)
    boardEdits.reconcile()
    if (viewMode.value === 'graph') mapTaskKey.value = resolveMapTaskKey()
    else if (!props.readOnlyBoard && !queryText(route.query.task)) mapTaskKey.value = validRememberedMapTask()
    // Start the stream while this accepted request still owns the current scope.
    // Awaited map/detail work must never restart a stream after scope disposal.
    if (!props.readOnlyBoard && options.restartStream !== false && !mapNeedsCanonicalRoute()) graph.restartStatusStream()
    const detailKey = currentDetailTaskKey()
    // Focused readers own their loading/error state. A slow inspector must
    // not hold the project refresh queue or a completed Board edit open.
    if (!props.readOnlyBoard && !options.metricsOnly) void refreshInspection(sequence, detailKey, options.refocus, options.taskKeys, options.minRevision)
    if (props.readOnlyBoard && detailKey && !options.metricsOnly) void loadDetail(detailKey)
    return currentScope() && sequence === loadSequence
  } catch (cause) {
    if (currentScope() && sequence === loadSequence) {
      if (props.readOnlyBoard && cause instanceof ApiError && [401, 403, 404].includes(cause.status)) {
        snapshot.value = null
        detailSequence++
        detailSnapshot.value = null
        detailLoading.value = false
        detailError.value = 'The selected task is unavailable. Use Refresh to retry.'
      }
      error.value = props.readOnlyBoard ? 'Work is unavailable. Any displayed snapshot is stale. Use Refresh to retry.'
        : cause instanceof Error ? cause.message : 'Could not load work.'
    }
    return false
  } finally {
    clearTimeout(timeout)
    if (loadController === controller) loadController = null
    if (currentScope() && sequence === loadSequence) loading.value = false
  }
}

async function refreshInspection(sequence: number, detailKey: string, refocus?: boolean, taskKeys?: string[], minRevision?: number): Promise<void> {
  try {
    if (viewMode.value === 'graph' && (!taskKeys?.length || taskKeys.includes(mapTaskKey.value))) await loadMap(refocus, minRevision)
    if (!currentScope() || sequence !== loadSequence) return
    if (detailKey && currentDetailTaskKey() === detailKey && (!taskKeys?.length || taskKeys.includes(detailKey))) await loadDetail(detailKey, minRevision)
  } catch (cause) {
    if (currentScope() && sequence === loadSequence) error.value = cause instanceof Error ? cause.message : 'Could not refresh task details.'
  }
}

async function loadMap(refocus?: boolean, minRevision?: number, force = false): Promise<void> {
  if (!currentScope() || !activeTaskRow.value || viewMode.value !== 'graph') return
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
    patchDetailMetrics(focused)
    snapshot.value = mergeFocusedTrackerSnapshot(snapshot.value, focused)
  }
}

let detailRead: { taskKey: string; promise: Promise<void> } | null = null
async function loadDetail(taskKey: string, minRevision?: number): Promise<void> {
  if (props.readOnlyBoard) return readDetail(taskKey)
  if (minRevision === undefined && detailRead?.taskKey === taskKey) return detailRead.promise
  const covered = () => detailSnapshot.value?.tasks[0]?.key === taskKey && detailSnapshot.value.tracker.rev >= minRevision!
  if (minRevision !== undefined) {
    if (covered()) return
    while (detailRead?.taskKey === taskKey) {
      await detailRead.promise
      if (!currentScope() || currentDetailTaskKey() !== taskKey || covered()) return
    }
  }
  const read = { taskKey, promise: readDetail(taskKey, minRevision) }
  detailRead = read
  try { await read.promise } finally { if (detailRead === read) detailRead = null }
}

async function readDetail(taskKey: string, minRevision?: number): Promise<void> {
  if (!currentScope() || currentDetailTaskKey() !== taskKey) return
  const sequence = ++detailSequence
  const usageVersion = props.readOnlyBoard ? 0 : usageCheckpoint()
  detailLoading.value = true
  detailError.value = null
  if (detailSnapshot.value?.tasks[0]?.key !== taskKey) {
    detailSnapshot.value = null
    taskDialog.value?.syncTask?.(null)
    results.reset()
    activity.reset()
    void contexts.load(null)
  }
  try {
    if (props.readOnlyBoard) {
      const next = await callOperation<TrackerSnapshot>('tracker.get', {
        project_id: projectId.value, task_key: taskKey, task_index_only: false,
        projection: 'ui', include_graph: false, metric_demand: { task_keys: [], ticket_keys: [] },
      })
      if (!currentScope() || sequence !== detailSequence || currentDetailTaskKey() !== taskKey) return
      const task = next.tasks[0]
      if (next.projection !== 'ui' || next.tracker.project_id !== projectId.value
        || next.tasks.length !== 1 || !task || task.project_id !== projectId.value || task.key !== taskKey
        || next.tickets.some(ticket => ticket.project_id !== projectId.value || ticket.task_id !== task.id || ticket.task_key !== taskKey)) {
        detailSnapshot.value = null
        throw new Error('The selected task is unavailable. Use Refresh to retry.')
      }
      detailSnapshot.value = next
      return
    }
    const requiredRevision = Math.max(snapshot.value?.tracker.rev ?? 0, minRevision ?? 0)
    const next = await withCurrentDetailMetrics(taskKey, async () => currentFocusedDetail(retainedDetail, projectId.value, taskKey, requiredRevision) ?? currentFocusedDetail(
      graph.graphSnapshot.value, projectId.value, taskKey,
      requiredRevision,
    ) ?? await callOperation<TrackerSnapshot>('tracker.get', {
      project_id: projectId.value, task_key: taskKey, include_graph: false,
    }))
    if (!currentScope() || sequence !== detailSequence || currentDetailTaskKey() !== taskKey) return
    if (minRevision !== undefined && next.tracker.rev < minRevision) throw new Error('Task details are older than the change. Use Refresh to retry.')
    patchUsageAfter(next, projectId.value, usageVersion)
    const task = next.tasks.find((item) => item.key === taskKey)
    if (!task) throw new Error('This task is no longer available in this project.')
    if (!currentFocusedDetail(next, projectId.value, taskKey, 0)) throw new Error('The response did not contain full details for this task.')
    if (graphInspectorVisible.value && !next.tickets.some(ticket => ticket.key === graphSelectedTicket.value?.key && ticket.task_key === taskKey)) throw new Error('This ticket is no longer available in this task.')
    detailSnapshot.value = next
    retainedDetail = next
    if (snapshot.value) snapshot.value = mergeFocusedTrackerSnapshot(snapshot.value, next)
    if (detailTaskKey.value === taskKey) {
      taskDialog.value?.syncTask?.(task)
      void contexts.load(task, contextExpanded)
      void results.refresh()
      void activity.refresh()
    }
  } catch (cause) {
    if (currentScope() && sequence === detailSequence && currentDetailTaskKey() === taskKey) {
      if (props.readOnlyBoard) {
        const refused = cause instanceof ApiError && [401, 403, 404].includes(cause.status)
        if (refused) detailSnapshot.value = null
        detailError.value = refused ? 'The selected task is unavailable. Use Refresh to retry.'
          : 'Task details are unavailable. Any displayed snapshot is stale. Use Refresh to retry.'
      } else detailError.value = cause instanceof Error ? cause.message : 'Could not load task details.'
    }
  } finally {
    if (currentScope() && sequence === detailSequence) detailLoading.value = false
  }
}

async function refreshTaskContent(taskKey: string): Promise<TrackerTask> {
  const usageVersion = usageCheckpoint()
  const focused = await withCurrentDetailMetrics(taskKey, async () => {
    const [loaded, detail] = await Promise.all([
      load({ quiet: true, restartStream: false, metricsOnly: true }),
      callOperation<TrackerSnapshot>('tracker.get', {
        project_id: projectId.value, task_key: taskKey, include_graph: false,
      }),
    ])
    if (!loaded) throw new Error('Could not refresh the board.')
    return detail
  })
  patchUsageAfter(focused, projectId.value, usageVersion)
  const task = focused.tasks.find((item) => item.key === taskKey)
  if (!task) throw new Error('This task is no longer available in this project.')
  if (currentScope() && detailTaskKey.value === taskKey) {
    detailSequence += 1
    loading.value = false
    detailLoading.value = false
    error.value = null
    detailError.value = null
    if (snapshot.value) snapshot.value = mergeFocusedTrackerSnapshot(snapshot.value, focused)
    detailSnapshot.value = focused
    retainedDetail = focused
    taskDialog.value?.syncTask?.(task)
  }
  return task
}

onBeforeRouteUpdate((to, from) => {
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
onBeforeRouteLeave(() => taskDialog.value?.confirmLeave?.() ?? true)

function navigate(changes: LocationQueryRaw, replace = false): void {
  if (props.readOnlyBoard) {
    if (!currentScope() || Object.keys(changes).some(key => !['detail', 'ticket'].includes(key)) || changes.ticket != null) return
    const detail = changes.detail
    if (detail != null && (typeof detail !== 'string' || !detail.trim())) return
    void router[replace ? 'replace' : 'push']({ query: detail ? { detail } : {} })
    return
  }
  const query: LocationQueryRaw = { ...route.query, ...changes }
  for (const [key, value] of Object.entries(query)) if (value === '' || value == null) delete query[key]
  void router[replace ? 'replace' : 'push']({ query })
}
function setViewMode(mode: ViewMode): void {
  if (mode === viewMode.value) return
  navigate({ view: mode === 'graph' ? 'graph' : undefined, task: mode === 'graph' ? queryText(route.query.task) || undefined : undefined, detail: undefined, ticket: undefined })
}
function selectMapTask(value: string | number | null): void {
  navigate({ task: String(value ?? ''), detail: undefined, ticket: undefined })
}
function openTaskDetail(taskKey: string): void { navigate({ detail: taskKey, ticket: undefined }) }
function openTicket(ticket: TrackerTicket): void { if (!props.readOnlyBoard) navigate({ detail: ticket.task_key, ticket: ticket.key }) }
function viewDependencies(taskKey: string): void {
  navigate({ view: 'graph', task: taskKey, detail: undefined, ticket: undefined })
}
function clearFilters(): void {
  setBoardFilters(clearBoardFilters(boardFilters.value))
}
function updateFilter(clause: BoardFilterClause): void {
  setBoardFilters(updateBoardFilter(boardFilters.value, clause))
}
function removeFilter(field: BoardFilterField): void {
  setBoardFilters(removeBoardFilter(boardFilters.value, field))
}
function updateDisplay(changes: Partial<Pick<BoardFilterState, 'completed' | 'hideEmptyColumns'>>): void {
  setBoardFilters(updateBoardDisplay(boardFilters.value, changes))
}
function setBoardFilters(state: BoardFilterState): void {
  if (!currentScope()) return
  boardFilters.value = state
  if (!props.readOnlyBoard) saveBoardFilters(viewProjectId, state)
}
function consumeBoardEntry(): void {
  if (props.readOnlyBoard) return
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
  return currentScope() && ['view', 'task', 'detail', 'ticket'].every(key => queryText(route.query[key]) === queryText(query[key]))
}
const removeRouteListener = router.afterEach(async (to, from, failure) => {
  if (props.readOnlyBoard) {
    if (failure || to.path !== from.path || !currentScope()) return
    if (to.query.detail !== from.query.detail) {
      detailSequence++
      detailSnapshot.value = null
      detailError.value = null
      detailLoading.value = false
      if (detailTaskKey.value) void loadDetail(detailTaskKey.value)
    }
    return
  }
  if (failure || to.path !== from.path || !currentScope()) return
  consumeBoardEntry()
  if (!snapshot.value) return
  const mapChanged = to.query.view !== from.query.view || to.query.task !== from.query.task
  const previousMapTaskKey = mapTaskKey.value
  if (viewMode.value === 'graph' && mapChanged) {
    mapTaskKey.value = resolveMapTaskKey()
  }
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
      detailSequence += 1
      detailSnapshot.value = null
      contextExpanded = false
      taskDialog.value?.syncTask?.(null)
      detailError.value = null
      detailLoading.value = false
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
    for (const pending of pendingDetailMetrics) { pending.tasks.clear(); pending.tickets.clear() }
    pendingDetailMetrics.clear()
    if (metricRefresh !== null) window.clearTimeout(metricRefresh)
    loadController?.abort()
    trailingLoad?.resolve(false)
    trailingLoad = null
    loading.value = false
    boardEdits.stop()
    loadSequence += 1
    detailSequence += 1
    detailSnapshot.value = null
    detailError.value = null
    detailLoading.value = false
    results.reset()
    activity.reset()
    void contexts.load(null)
    graph.stopStatusStream()
    removeRouteListener()
  },
})
</script>

<template>
  <UiPageShell
    class="tracker-page-shell"
    :inert="detailTaskKey || detailTicketKey ? true : undefined"
    :aria-hidden="detailTaskKey || detailTicketKey ? true : undefined"
  >
    <RunAbortDialog v-if="!readOnlyBoard" />
    <ProjectPageHeader
      :project-id="projectId"
      title="Work"
      :description="readOnlyBoard ? 'Read-only snapshot. Refresh to see current work.' : 'What agents are building, what’s blocked, and how work gets verified.'"
      :breadcrumbs="[{ label: 'Work' }]"
    >
      <template #actions>
        <DeliveryCapacityControl
          v-if="!readOnlyBoard"
          :key="projectId"
          :project-id="projectId"
        />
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
          v-if="!readOnlyBoard"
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
        :read-only="readOnlyBoard"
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
    <TrackerTaskDetailDialog
      ref="taskDialog"
      :read-only="readOnlyBoard"
      :model-value="Boolean(detailTaskKey || detailTicketKey)"
      :task="detailTask"
      :tickets="detailTickets"
      :loading="detailLoading"
      :error="detailError"
      :ticket-key="detailTicketKey"
      :ticket="detailTicket"
      :can-go-back="Boolean(detailTaskKey)"
      :ticket-error="!detailLoading && !detailTicket ? detailError ?? 'This ticket is no longer available in the selected task.' : null"
      :refresh-content="readOnlyBoard ? null : refreshTaskContent"
      :contexts="taskContexts"
      :context-artifacts="taskContextArtifacts"
      :context-page-info="taskContextPageInfo"
      :context-artifact-page-info="taskContextArtifactPageInfo"
      :context-loading="taskContextLoading"
      :context-artifacts-loading="contexts.artifactsLoading.value"
      :context-error="taskContextError"
      :activity="activity"
      :results="results"
      :result-resources="resultResources.resources"
      :result-schema-loading="resultResources.schemaLoading"
      :result-schema-error="resultResources.schemaError"
      @context-demand="setContextDemand"
      @update:model-value="!$event && navigate({ detail: undefined, ticket: undefined })"
      @view-dependencies="viewDependencies"
      @open-ticket="openTicket"
      @back-to-task="navigate({ ticket: undefined })"
      @retry="loadDetail(detailTaskKey)"
      @more-results="!readOnlyBoard && results.more()"
      @retry-results="!readOnlyBoard && results.retry()"
      @more-history="!readOnlyBoard && activity.more()"
      @retry-history="!readOnlyBoard && activity.retry()"
      @inspect-result="inspectResult"
    />
    <TrackerTicketDetailPanel
      v-if="!readOnlyBoard"
      :model-value="graphInspectorVisible"
      :ticket="graphDetailTicket"
      :parent-task="graphDetailTask"
      :loading="detailLoading"
      :error="detailError"
      :title="graphSelectedTicket?.title ?? 'Ticket details'"
      :description="graphSelectedTicket?.key"
      @update:model-value="graphDetailPanelOpen = $event"
      @retry="openGraphDetail"
    />
  </UiPageShell>
</template>

<style scoped>
.tracker-page-shell { display: flex; height: calc(100dvh - 48px); min-height: 540px; flex-direction: column; }
.tracker-board-workspace { display: flex; flex: 1 1 auto; min-height: 0; flex-direction: column; }
.tracker-page-shell > :deep(.tracker-flow-shell) { min-height: 360px; }
</style>
